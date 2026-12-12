"""LLM claim judge (``llm-judge-v2``): interface, prompt and fail-closed parsing.

``llm-judge-v1`` (commit 1fe7e85) is superseded; it was never run against a
model. Not run in this repository either: no LLM endpoint is configured for
research and no paid API may be used without approval (docs/research/phase3).
Tests drive it with a fake client. Design (v2 changes after review V7-04):

* one claim per call, evidence numbered exactly as cited, Chinese prompt;
* hard request cap: system prompt + user prompt never exceed
  ``max_prompt_chars``. Evidence is cut evenly; when even a minimal excerpt of
  every item does not fit, the items that do not fit are left out and
  recorded; a claim that does not fit on its own is not sent (``judge_error``);
* the model must answer JSON with a label, the evidence number and a verbatim
  quote. The number must be a real integer (``true`` is rejected) naming an
  evidence item that was actually sent, and the quote must occur in the
  excerpt that was sent, not in the full document. Otherwise a SUPPORTED or
  CONTRADICTED label is downgraded to NOT_SUPPORTED (``ungrounded_quote``);
* a quote that matches proves only that the quoted words exist in the
  evidence the model saw. It does **not** prove that they entail the claim:
  the label remains the model's judgement and is reported as such;
* budget per request: every :meth:`LLMClaimJudge.session` has its own call
  budget, so one request cannot exhaust another's. Claims beyond it are
  NOT_SUPPORTED (``budget_exhausted``); timeouts, client errors and malformed
  output are NOT_SUPPORTED (``judge_error``). Every failure mode rejects; none
  accepts.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.rag.verification.base import ClaimVerdictLabel

SYSTEM_PROMPT = (
    "你是政策文件事实核查员。只根据给出的证据判断陈述是否成立，不使用任何外部知识。"
    "判断标准：supported = 证据明确陈述了该内容（允许同义改写、单位换算）；"
    "contradicted = 证据陈述了相反内容或不同的数值、主体、时间、条件；"
    "not_supported = 证据既未陈述也未否定该内容，或只能推测。"
    "只输出一个 JSON 对象："
    '{"label": "supported|contradicted|not_supported", "evidence": 证据编号或null, '
    '"quote": "从该证据中逐字摘录的依据，不超过80字", "reason": "一句话理由"}'
)


class LLMJudgeClient(Protocol):
    """Minimal text-completion client; implementations wrap a provider SDK."""

    model_name: str

    async def complete(self, *, system: str, user: str, max_tokens: int) -> str: ...


@dataclass(frozen=True, slots=True)
class JudgeBudget:
    max_calls: int = 8
    max_prompt_chars: int = 6000
    max_output_tokens: int = 300
    timeout_s: float = 20.0


@dataclass(frozen=True, slots=True)
class JudgeVerdict:
    label: ClaimVerdictLabel
    check: str
    detail: str


@dataclass(frozen=True, slots=True)
class JudgePrompt:
    """The user prompt and, per evidence number, the excerpt actually sent."""

    user: str
    excerpts: tuple[str, ...]  # "" for an item left out of the prompt
    left_out: tuple[int, ...]  # 1-based numbers of the items left out

    @property
    def total_chars(self) -> int:
        return len(SYSTEM_PROMPT) + len(self.user)


_HEADER = "证据：\n"
MIN_EXCERPT = 40


def _footer(claim: str) -> str:
    return f"\n\n待核查陈述：{claim}\n\n请输出 JSON。"


def _block(index: int, text: str) -> str:
    return f"[{index}] {text}"


def build_prompt(claim: str, evidence_texts: Sequence[str], max_chars: int) -> JudgePrompt | None:
    """Numbered evidence then the claim, within ``max_chars`` including the system prompt.

    Returns ``None`` when the system prompt, the claim and one minimal excerpt
    cannot fit: such a request is never sent.
    """

    fixed = len(SYSTEM_PROMPT) + len(_HEADER) + len(_footer(claim))
    room = max_chars - fixed
    count = len(evidence_texts)
    # Overhead of each block: "[n] " plus the newline that joins it to the next.
    overhead = [len(_block(index, "")) + 1 for index in range(1, count + 1)]
    kept = count
    while kept and sum(overhead[:kept]) + kept * MIN_EXCERPT > room:
        kept -= 1
    if kept == 0:
        return None
    share = (room - sum(overhead[:kept])) // kept
    excerpts = [text[:share] for text in evidence_texts[:kept]] + [""] * (count - kept)
    blocks = [_block(index, excerpts[index - 1]) for index in range(1, kept + 1)]
    user = _HEADER + "\n".join(blocks) + _footer(claim)
    prompt = JudgePrompt(user, tuple(excerpts), tuple(range(kept + 1, count + 1)))
    return prompt if prompt.total_chars <= max_chars else None


_JSON = re.compile(r"\{.*\}", re.DOTALL)
_SPACE = re.compile(r"\s+")


def parse_verdict(raw: str, sent_excerpts: Sequence[str]) -> JudgeVerdict:
    """Parse the model's JSON; quotes are checked against ``sent_excerpts`` only.

    ``sent_excerpts`` must be :attr:`JudgePrompt.excerpts`, the text the model
    actually saw, not the full evidence documents.
    """

    match = _JSON.search(raw)
    if match is None:
        return JudgeVerdict(ClaimVerdictLabel.NOT_SUPPORTED, "judge_error", "no JSON object")
    try:
        payload = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        return JudgeVerdict(ClaimVerdictLabel.NOT_SUPPORTED, "judge_error", f"bad JSON: {exc}")
    if not isinstance(payload, dict):
        return JudgeVerdict(ClaimVerdictLabel.NOT_SUPPORTED, "judge_error", "JSON is not an object")
    try:
        label = ClaimVerdictLabel(str(payload.get("label", "")).strip())
    except ValueError:
        return JudgeVerdict(
            ClaimVerdictLabel.NOT_SUPPORTED, "judge_error", f"unknown label {payload.get('label')}"
        )
    reason = str(payload.get("reason", ""))[:200]
    if label is ClaimVerdictLabel.NOT_SUPPORTED:
        return JudgeVerdict(label, "llm_judge", reason)
    quote = _SPACE.sub("", str(payload.get("quote") or ""))
    index = payload.get("evidence")
    # bool is a subclass of int: "evidence": true must not read as evidence 1.
    if (
        type(index) is not int
        or not 1 <= index <= len(sent_excerpts)
        or not sent_excerpts[index - 1]
        or len(quote) < 4
    ):
        return JudgeVerdict(
            ClaimVerdictLabel.NOT_SUPPORTED,
            "ungrounded_quote",
            "missing or invalid evidence number, or no quote",
        )
    if quote not in _SPACE.sub("", sent_excerpts[index - 1]):
        return JudgeVerdict(
            ClaimVerdictLabel.NOT_SUPPORTED,
            "ungrounded_quote",
            f"quote not found in the excerpt of evidence [{index}] that was sent",
        )
    # The quote exists in what the model saw; that is not proof of entailment.
    return JudgeVerdict(label, "llm_judge", f"[{index}] {quote[:80]} | {reason}")


@dataclass(slots=True)
class JudgeSession:
    """Call budget of one verification request."""

    max_calls: int
    calls: int = 0

    def take(self) -> bool:
        if self.calls >= self.max_calls:
            return False
        self.calls += 1
        return True


class LLMClaimJudge:
    """Second-stage judge for single claims. Holds no state between requests."""

    def __init__(self, client: LLMJudgeClient, budget: JudgeBudget | None = None) -> None:
        self.client = client
        self.budget = budget or JudgeBudget()
        self.name = f"llm-judge-v2:{client.model_name}"

    def session(self) -> JudgeSession:
        return JudgeSession(self.budget.max_calls)

    async def judge(
        self,
        claim: str,
        evidence_texts: Sequence[str],
        session: JudgeSession | None = None,
    ) -> JudgeVerdict:
        session = session if session is not None else self.session()
        prompt = build_prompt(claim, evidence_texts, self.budget.max_prompt_chars)
        if prompt is None:
            return JudgeVerdict(
                ClaimVerdictLabel.NOT_SUPPORTED,
                "judge_error",
                f"request does not fit in {self.budget.max_prompt_chars} characters",
            )
        if not session.take():
            return JudgeVerdict(
                ClaimVerdictLabel.NOT_SUPPORTED,
                "budget_exhausted",
                f"more than {session.max_calls} judge calls in this request",
            )
        try:
            raw = await asyncio.wait_for(
                self.client.complete(
                    system=SYSTEM_PROMPT,
                    user=prompt.user,
                    max_tokens=self.budget.max_output_tokens,
                ),
                timeout=self.budget.timeout_s,
            )
        except Exception as exc:  # fail closed on any client error
            return JudgeVerdict(
                ClaimVerdictLabel.NOT_SUPPORTED, "judge_error", f"{type(exc).__name__}: {exc}"[:200]
            )
        verdict = parse_verdict(raw, prompt.excerpts)
        if prompt.left_out:
            return JudgeVerdict(
                verdict.label,
                verdict.check,
                f"{verdict.detail} | evidence left out of the prompt: {list(prompt.left_out)}",
            )
        return verdict

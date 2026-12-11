"""LLM claim judge (``llm-judge-v1``): interface, prompt and fail-closed parsing.

Not run in this repository: no LLM endpoint is configured for research and no
paid API may be used without approval (docs/research/phase3). Tests drive it
with a fake client. Design choices:

* one claim per call, evidence numbered exactly as cited, Chinese prompt;
* the model must answer JSON with a label, the evidence number and a verbatim
  quote; a SUPPORTED or CONTRADICTED label whose quote is not found in that
  evidence item is downgraded to NOT_SUPPORTED (``ungrounded_quote``), so the
  judge cannot accept on an invented justification;
* hard budget: at most ``max_calls`` calls and ``max_prompt_chars`` characters
  per prompt; claims beyond the budget are NOT_SUPPORTED (``budget_exhausted``);
  timeouts and malformed output are NOT_SUPPORTED (``judge_error``). Every
  failure mode rejects; none accepts.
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


def build_prompt(claim: str, evidence_texts: Sequence[str], max_chars: int) -> str:
    """Numbered evidence then the claim; evidence is cut evenly to fit ``max_chars``."""

    room = max(200, max_chars - len(claim) - 80)
    share = max(100, room // max(1, len(evidence_texts)))
    blocks = [f"[{index}] {text[:share]}" for index, text in enumerate(evidence_texts, 1)]
    return "证据：\n" + "\n".join(blocks) + f"\n\n待核查陈述：{claim}\n\n请输出 JSON。"


_JSON = re.compile(r"\{.*\}", re.DOTALL)
_SPACE = re.compile(r"\s+")


def parse_verdict(raw: str, evidence_texts: Sequence[str]) -> JudgeVerdict:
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
    if not isinstance(index, int) or not 1 <= index <= len(evidence_texts) or len(quote) < 4:
        return JudgeVerdict(
            ClaimVerdictLabel.NOT_SUPPORTED, "ungrounded_quote", "missing evidence number or quote"
        )
    if quote not in _SPACE.sub("", evidence_texts[index - 1]):
        return JudgeVerdict(
            ClaimVerdictLabel.NOT_SUPPORTED,
            "ungrounded_quote",
            f"quote not found in evidence [{index}]",
        )
    return JudgeVerdict(label, "llm_judge", f"[{index}] {quote[:80]} | {reason}")


class LLMClaimJudge:
    """Second-stage judge for single claims. Stateful only through its budget."""

    def __init__(self, client: LLMJudgeClient, budget: JudgeBudget | None = None) -> None:
        self.client = client
        self.budget = budget or JudgeBudget()
        self.name = f"llm-judge-v1:{client.model_name}"
        self.calls = 0

    def reset(self) -> None:
        self.calls = 0

    async def judge(self, claim: str, evidence_texts: Sequence[str]) -> JudgeVerdict:
        if self.calls >= self.budget.max_calls:
            return JudgeVerdict(
                ClaimVerdictLabel.NOT_SUPPORTED,
                "budget_exhausted",
                f"more than {self.budget.max_calls} judge calls",
            )
        self.calls += 1
        prompt = build_prompt(claim, evidence_texts, self.budget.max_prompt_chars)
        try:
            raw = await asyncio.wait_for(
                self.client.complete(
                    system=SYSTEM_PROMPT, user=prompt, max_tokens=self.budget.max_output_tokens
                ),
                timeout=self.budget.timeout_s,
            )
        except Exception as exc:  # fail closed on any client error
            return JudgeVerdict(
                ClaimVerdictLabel.NOT_SUPPORTED, "judge_error", f"{type(exc).__name__}: {exc}"[:200]
            )
        return parse_verdict(raw, evidence_texts)

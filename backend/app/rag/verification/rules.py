"""Offline prototype claim checks (``rules-v0``).

Targeted error detectors for three failure modes the lexical validator cannot
see (docs/v2/TECHNICAL_AUDIT.md, E-02): changed numbers (including Chinese
numerals), flipped negation / permission polarity, and swapped
actor-action bindings.

They are *error detectors*, not support verifiers: a claim that passes every
check is not thereby supported. They are designed to be layered on top of a
support verifier (see ``CompositeAnswerVerifier``) and are only run in shadow
mode until a labelled verification set shows they help (EXPERIMENT_DESIGN E5).
Known blind spots are documented in docs/v2/DECISION_LOG.md.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from app.rag.verification.base import Claim, ClaimVerdict, ClaimVerdictLabel

# --------------------------------------------------------------------------- #
# Claim / clause splitting
# --------------------------------------------------------------------------- #
_CLAIM_SEPARATOR = re.compile(r"[。！？!?；;\n]+")
_CLAUSE_SEPARATOR = re.compile(r"[，,。！？!?；;：:\n]+")
_UUID_NOTE = re.compile(
    r"[（(]\s*(?:依据|引用|来源)[^）)]{0,8}[0-9a-f]{8}-[0-9a-f-]{27}[^）)]*[）)]", re.IGNORECASE
)


def split_claims(answer: str) -> tuple[Claim, ...]:
    cleaned = _UUID_NOTE.sub(" ", answer)
    parts = [part.strip(" ，,：:") for part in _CLAIM_SEPARATOR.split(cleaned)]
    return tuple(Claim(index, part) for index, part in enumerate(item for item in parts if item))


# The helpers below are pure functions of their text argument and are called
# once per (claim, evidence) pair with the same evidence texts. Memoizing them
# (immutable results only) removed the dominant cost of the checks; see
# scripts/perf/shadow_verifier_latency.py. Bounded caches: inputs are request
# data, so an unbounded cache would grow with traffic.
_CACHE_SIZE = 4096


@lru_cache(maxsize=_CACHE_SIZE)
def _clauses(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in _CLAUSE_SEPARATOR.split(text) if part.strip())


# --------------------------------------------------------------------------- #
# Numbers
# --------------------------------------------------------------------------- #
_CN_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CN_SMALL_UNITS = {"十": 10, "百": 100, "千": 1000}
_CN_BIG_UNITS = {"万": 10_000, "亿": 100_000_000}
_CN_NUMERAL = "零〇一二两三四五六七八九十百千万亿"
# Unit -> (unit class, scale). Longer spellings first so alternation prefers them.
_UNITS: dict[str, tuple[str, float]] = {
    "个百分点": ("pct_point", 1),
    "百分点": ("pct_point", 1),
    "平方米": ("area_m2", 1),
    "千瓦": ("kw", 1),
    "个月": ("duration_month", 1),
    "小时": ("duration_hour", 1),
    "亿元": ("cny", 100_000_000),
    "万元": ("cny", 10_000),
    "元": ("cny", 1),
    "%": ("pct", 1),
    "％": ("pct", 1),
    "年": ("year", 1),
    "月": ("month", 1),
    "周": ("duration_week", 1),
    "天": ("duration_day", 1),
    "日": ("day", 1),
    "倍": ("times", 1),
    "期": ("installment", 1),
    "次": ("count_times", 1),
    "批": ("batch", 1),
    "户": ("household", 1),
    "人": ("person", 1),
    "名": ("person", 1),
    "家": ("organisation", 1),
    "项": ("item", 1),
    "条": ("article", 1),
    "件": ("piece", 1),
    "台": ("machine", 1),
    "套": ("set", 1),
    "个": ("count", 1),
    "岁": ("age", 1),
    "吨": ("ton", 1),
}
_UNIT_PATTERN = "|".join(re.escape(unit) for unit in sorted(_UNITS, key=len, reverse=True))
_ARABIC_MENTION = re.compile(
    rf"(?<![\d.第])(?P<num>\d+(?:\.\d+)?)\s*(?P<mult>[万亿千](?!瓦))?\s*(?P<unit>{_UNIT_PATTERN})"
)
_CN_MENTION = re.compile(
    rf"(?<![第\d{_CN_NUMERAL}])(?P<num>[{_CN_NUMERAL}]+(?:点[{_CN_NUMERAL}]+)?)"
    rf"(?P<half>个半)?\s*(?P<unit>{_UNIT_PATTERN})"
)
_CN_PERCENT = re.compile(rf"百分之(?P<num>[{_CN_NUMERAL}]+(?:点[{_CN_NUMERAL}]+)?)")
_CN_TENTHS = re.compile(r"(?P<num>[一二两三四五六七八九])成(?![立为功本员果绩交不])")


@dataclass(frozen=True, slots=True)
class NumericMention:
    value: float
    unit: str
    surface: str


def parse_chinese_number(text: str) -> float | None:
    """Parse a Chinese numeral such as 三千亿, 一百二十, 两, 十五, 一点五."""

    if not text:
        return None
    if "点" in text:
        integer, _, fraction = text.partition("点")
        whole = parse_chinese_number(integer) if integer else 0.0
        if whole is None or not fraction or any(char not in _CN_DIGITS for char in fraction):
            return None
        return whole + float("0." + "".join(str(_CN_DIGITS[char]) for char in fraction))
    if text[0] not in _CN_DIGITS and text[0] != "十":
        return None
    total = 0.0
    section = 0.0
    number = 0.0
    seen = False
    for char in text:
        if char in _CN_DIGITS:
            number = _CN_DIGITS[char]
            seen = True
        elif char in _CN_SMALL_UNITS:
            section += (number if number else 1) * _CN_SMALL_UNITS[char]
            number = 0
            seen = True
        elif char == "亿":
            total = (total + section + number) * _CN_BIG_UNITS[char]
            section = 0
            number = 0
        elif char == "万":
            total += (section + number) * _CN_BIG_UNITS[char]
            section = 0
            number = 0
        else:
            return None
    return total + section + number if seen else None


@lru_cache(maxsize=_CACHE_SIZE)
def numeric_mentions(text: str) -> tuple[NumericMention, ...]:
    mentions: list[NumericMention] = []
    for match in _ARABIC_MENTION.finditer(text):
        value = float(match.group("num"))
        mult = match.group("mult")
        if mult:
            value *= {"千": 1000, "万": 10_000, "亿": 100_000_000}[mult]
        mentions.append(_mention(value, match.group("unit"), match.group(0)))
    for match in _CN_MENTION.finditer(text):
        parsed = parse_chinese_number(match.group("num"))
        if parsed is None:
            continue
        if match.group("half"):
            parsed += 0.5
        mentions.append(_mention(parsed, match.group("unit"), match.group(0)))
    for match in _CN_PERCENT.finditer(text):
        raw = match.group("num")
        parsed = 100.0 if raw == "百" else parse_chinese_number(raw)
        if parsed is not None:
            mentions.append(NumericMention(parsed, "pct", match.group(0)))
    for match in _CN_TENTHS.finditer(text):
        parsed = parse_chinese_number(match.group("num"))
        if parsed is not None:
            mentions.append(NumericMention(parsed * 10, "pct", match.group(0)))
    return tuple(mentions)


def _mention(value: float, unit: str, surface: str) -> NumericMention:
    unit_class, scale = _UNITS[unit]
    value *= scale
    if unit_class == "year" and value >= 1900:
        unit_class = "calendar_year"
    elif unit_class == "year":
        unit_class = "duration_year"
    return NumericMention(value, unit_class, surface.strip())


def _same_value(left: float, right: float) -> bool:
    return abs(left - right) <= 1e-9 * max(1.0, abs(left), abs(right))


class NumericConsistencyCheck:
    """Every quantity in the claim must occur, with the same unit class and
    value, in the cited evidence or the question."""

    name = "numeric_consistency"

    def check(
        self, claim: Claim, evidence_texts: Sequence[str], query: str = ""
    ) -> ClaimVerdict | None:
        claimed = numeric_mentions(claim.text)
        if not claimed:
            return None
        reference = [
            mention for text in (*evidence_texts, query) for mention in numeric_mentions(text)
        ]
        missing = [
            mention
            for mention in claimed
            if not any(
                ref.unit == mention.unit and _same_value(ref.value, mention.value)
                for ref in reference
            )
        ]
        if not missing:
            return None
        conflicting = [
            mention for mention in missing if any(ref.unit == mention.unit for ref in reference)
        ]
        return ClaimVerdict(
            claim,
            ClaimVerdictLabel.CONTRADICTED if conflicting else ClaimVerdictLabel.NOT_SUPPORTED,
            self.name,
            ", ".join(mention.surface for mention in missing),
        )


# --------------------------------------------------------------------------- #
# Negation / permission polarity
# --------------------------------------------------------------------------- #
# Bound expressions contain 不 but do not negate the predicate.
_BOUND_EXPRESSIONS = re.compile(
    r"不超过|不低于|不少于|不高于|不足|不大于|不小于|不迟于|不早于"
    r"|不断|不仅|不同|不但|不论|不管|不久|不少|未来"
)
_NEGATION_CUES = (
    "不得",
    "不予",
    "不能",
    "不可",
    "不应",
    "不必",
    "无需",
    "无须",
    "不需要",
    "不需",
    "禁止",
    "严禁",
    "不允许",
    "不纳入",
    "不适用",
    "不属于",
    "不再",
    "没有",
    "未",
    "不",
)
_POSITIVE_CUES = (
    "可以",
    "可",
    "允许",
    "应当",
    "应于",
    "应",
    "须",
    "必须",
    "需要",
    "需",
    "同样",
    "也",
)
_CJK = re.compile(r"[\u4e00-\u9fff]")


def _polarity(clause: str) -> int:
    text = _BOUND_EXPRESSIONS.sub("", clause)
    count = 0
    for cue in _NEGATION_CUES:
        occurrences = text.count(cue)
        if occurrences:
            count += occurrences
            text = text.replace(cue, " ")
    return count % 2


@lru_cache(maxsize=_CACHE_SIZE * 4)
def _content_bigrams(clause: str) -> frozenset[str]:
    text = _BOUND_EXPRESSIONS.sub(" ", clause)
    for cue in (*_NEGATION_CUES, *_POSITIVE_CUES):
        text = text.replace(cue, " ")
    chars = [char if _CJK.match(char) else " " for char in text]
    joined = "".join(chars)
    return frozenset(
        joined[index : index + 2]
        for index in range(len(joined) - 1)
        if " " not in joined[index : index + 2]
    )


class NegationPolarityCheck:
    """A claim clause that restates an evidence clause must keep its polarity
    (可以 vs 不得, 适用 vs 不适用, 需要 vs 无需)."""

    name = "negation_polarity"
    minimum_shared = 3
    minimum_ratio = 0.6

    def check(
        self, claim: Claim, evidence_texts: Sequence[str], query: str = ""
    ) -> ClaimVerdict | None:
        del query
        evidence_clauses = [clause for text in evidence_texts for clause in _clauses(text)]
        for clause in _clauses(claim.text):
            claim_bigrams = _content_bigrams(clause)
            if len(claim_bigrams) < self.minimum_shared:
                continue
            best: tuple[float, str] | None = None
            for evidence_clause in evidence_clauses:
                shared = claim_bigrams & _content_bigrams(evidence_clause)
                if len(shared) < self.minimum_shared:
                    continue
                ratio = len(shared) / len(claim_bigrams)
                if best is None or ratio > best[0]:
                    best = (ratio, evidence_clause)
            if best is None or best[0] < self.minimum_ratio:
                continue
            if _polarity(clause) != _polarity(best[1]):
                return ClaimVerdict(
                    claim,
                    ClaimVerdictLabel.CONTRADICTED,
                    self.name,
                    f"{clause} <> {best[1]}",
                )
        return None


# --------------------------------------------------------------------------- #
# Actor-action binding
# --------------------------------------------------------------------------- #
_ORG_SUFFIX = r"(?:委员会|厅|局|委|部|办|署|中心|政府|部门|机构|单位)"
_ACTION_VERBS = (
    "组织实施",
    "负责",
    "牵头",
    "配合",
    "审核",
    "初审",
    "审查",
    "拨付",
    "发放",
    "受理",
    "兑付",
    "推荐",
    "管理",
)
_BINDING = re.compile(
    rf"(?P<org>[^，,。；;、\s由经与和及会同]{{2,20}}?{_ORG_SUFFIX})"
    rf"(?:会同[^，,。；;]{{0,30}}?)?"
    rf"(?:统一|具体|共同|分别|按规定|依法)?"
    rf"(?P<verb>{'|'.join(_ACTION_VERBS)})"
    rf"(?P<object>[^，,。；;、]{{0,6}})"
)


@lru_cache(maxsize=_CACHE_SIZE)
def _bindings(text: str) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for match in _BINDING.finditer(text):
        org = re.sub(r"^(?:各地|各级)", "", match.group("org"))
        action = (match.group("verb") + match.group("object"))[:4]
        found.append((org, action))
    return tuple(found)


def _same_actor(left: str, right: str) -> bool:
    return left == right or left in right or right in left


class ActorBindingCheck:
    """If the evidence binds an action (负责初审, 审核, 拨付 …) to one actor, the
    claim must not bind the same action to a different actor."""

    name = "actor_binding"

    def check(
        self, claim: Claim, evidence_texts: Sequence[str], query: str = ""
    ) -> ClaimVerdict | None:
        del query
        evidence_bindings = [binding for text in evidence_texts for binding in _bindings(text)]
        for org, action in _bindings(claim.text):
            actors = [
                evidence_org
                for evidence_org, evidence_action in evidence_bindings
                if evidence_action == action
            ]
            if actors and not any(_same_actor(org, actor) for actor in actors):
                return ClaimVerdict(
                    claim,
                    ClaimVerdictLabel.CONTRADICTED,
                    self.name,
                    f"{org}{action} <> {'/'.join(actors)}{action}",
                )
        return None


DEFAULT_RULE_CHECKS = (NumericConsistencyCheck(), NegationPolarityCheck(), ActorBindingCheck())

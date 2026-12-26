"""Deterministic semantic normalisation for claim verification (``claims-rules-v2``).

Each function turns Chinese policy text into comparable facts:

* :func:`normalise_numbers` - thousands separators (ASCII or full-width comma) and
  full-width digits are rewritten before any clause splitting, so a number is
  never cut at its separator (v2, review V7-02).
* :func:`quantities` - numbers with unit class, scale and comparator
  (不超过 / 不低于 / 以上 / 以内 ...), Arabic and Chinese numerals, 百分之X,
  X分之Y, X成, ratios such as 4:3:3 and ranges (3至5万元). ``工作日`` and
  calendar ``日/天`` are different unit classes. Since v2 a bound word
  (最高 / 最低 / 不超过 ...) anywhere earlier in the same clause, up to the
  previous value, sets the comparator; strict words (低于 / 超过 / 不足 / 满)
  still have to touch the number.
* :func:`quantity_relation` - entails / contradicts / unknown between a
  claimed and a stated quantity: exact values, upper and lower bounds and
  ranges are compared as sets of admissible values (v2).
* :func:`dates` - absolute and year-less dates in the usual formats;
  :func:`date_relation` is directional: a claim may be less precise than the
  evidence, never more (v2).
* :func:`canonical_requirements` - rewrites double negations of the form
  未经/非经 X 不得 Y into a positive requirement and 未经 X 也可以 Y into a
  waiver, so a parity-based polarity check is not fooled by them.
* :func:`exceptions` - 除 X 外 / 但 X 除外 / X 不适用 / 不适用于 X exclusions;
  for the last two the general rule is the text before the exclusion (v2).
* :func:`negation_scope` - partial (并非所有 X 都) vs total (X 均不) negation.
* :func:`directed_relations` - agent -> recipient relations (A 向 B 报送,
  A 拨付至 B) so a swapped direction is visible (v2).
* :func:`condition_conjuncts` - the conjoined conditions of a restrictive
  clause (缴纳社保且完成登记的毕业生), so a dropped condition is visible (v2).
* :func:`qualifiers` - hedging qualifiers (原则上, 一般情况下 ...).
* :func:`modality`, :func:`condition_strength`, :func:`universal_quantifier`,
  :func:`restrictive_modifiers` - permission vs obligation, necessary vs
  sufficient conditions and over-generalisation cues.
* :func:`role_bindings` - actor -> duty bindings (由X负责解释, X负责初审 ...).
* :func:`exclusive_entities` - members of closed, mutually exclusive sets
  (degree, administrative level, batch, first vs repeated recognition,
  provincial-level regions ...).
* :func:`content_bigrams` - content-word character bigrams with cue words,
  numbers and function characters removed, after a small domain synonym map.

All functions are pure and conservative: when a pattern is not recognised they
return nothing rather than guess. Known blind spots are listed in
docs/research/phase3/VERIFICATION_RESEARCH.md.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

from app.rag.verification.rules import parse_chinese_number

_CACHE = 4096
CN_NUM = "零〇一二两三四五六七八九十百千万亿"
_NUM = rf"(?:\d+(?:,\d{{3}})*(?:\.\d+)?|[{CN_NUM}]+(?:点[{CN_NUM}]+)?)"

_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９．", "0123456789.")
# 1-3 leading digits, then groups of exactly three after a comma (ASCII or
# full-width). A run that does not fit this shape (12,34) is left alone.
_GROUPED = re.compile(r"(?<![\d.])\d{1,3}(?:[,，]\d{3})+(?![\d])")


def normalise_numbers(text: str) -> str:
    """Full-width digits to ASCII and thousands separators removed.

    ``每人补助1,000元`` (ASCII or full-width comma) becomes ``每人补助1000元``.
    Applied to claims and evidence before clause splitting. A comma between
    digit groups of three is always read as a separator; an enumeration
    written as 100,200,300 is therefore misread (documented limitation).
    """

    text = text.translate(_FULLWIDTH_DIGITS)
    return _GROUPED.sub(lambda match: re.sub(r"[,，]", "", match.group(0)), text)


# --------------------------------------------------------------------------- #
# Quantities
# --------------------------------------------------------------------------- #
# unit -> (unit class, scale). Longer spellings first in the alternation.
UNITS: dict[str, tuple[str, float]] = {
    "个工作日": ("duration_workday", 1),
    "工作日": ("duration_workday", 1),
    "个自然日": ("duration_day", 1),
    "自然日": ("duration_day", 1),
    "个百分点": ("pct_point", 1),
    "百分点": ("pct_point", 1),
    "平方米": ("area_m2", 1),
    "个小时": ("duration_hour", 1),
    "小时": ("duration_hour", 1),
    "个月": ("duration_month", 1),
    "周岁": ("age", 1),
    "千瓦": ("kw", 1),
    "亿元": ("cny", 100_000_000),
    "万元": ("cny", 10_000),
    "元": ("cny", 1),
    "%": ("ratio", 0.01),
    "％": ("ratio", 0.01),
    "岁": ("age", 1),
    "年": ("duration_year", 1),
    "天": ("duration_day", 1),
    "日": ("duration_day", 1),
    "周": ("duration_week", 1),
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
    "吨": ("ton", 1),
}
_UNIT_ALT = "|".join(re.escape(unit) for unit in sorted(UNITS, key=len, reverse=True))
_QUANTITY = re.compile(
    rf"(?<![\d.第:：{CN_NUM}])(?P<num>{_NUM})\s*(?P<mult>[万亿千](?![瓦元]))?\s*"
    rf"(?P<half>个半)?\s*(?P<unit>{_UNIT_ALT})"
)
_PERCENT_CN = re.compile(rf"百分之(?P<num>[{CN_NUM}]+(?:点[{CN_NUM}]+)?|\d+(?:\.\d+)?)")
_FRACTION = re.compile(rf"(?P<den>[{CN_NUM}]+|\d+)分之(?P<num>[{CN_NUM}]+|\d+)")
_TENTHS = re.compile(r"(?<![一-鿿])(?P<num>[一二两三四五六七八九])成(?![立为功本员果绩交不])")
_RATIO_TUPLE = re.compile(r"(?<![\d.])(\d+(?:[:：]\d+){1,4})(?![\d.])")
_RANGE = re.compile(
    rf"(?<![\d.第:：{CN_NUM}])(?P<a>{_NUM})\s*(?P<amult>[万亿千](?![瓦元]))?\s*(?P<aunit>{_UNIT_ALT})?"
    rf"\s*(?:至|到|~|～|－|—|-)\s*"
    rf"(?P<b>{_NUM})\s*(?P<bmult>[万亿千](?![瓦元]))?\s*(?P<bunit>{_UNIT_ALT})"
)
_VALUE_LIKE = re.compile(rf"(?:{_NUM})\s*[万亿千]?\s*(?:{_UNIT_ALT})|百分之|\d+(?:\.\d+)?")
_MULT = {"千": 1000, "万": 10_000, "亿": 100_000_000}
# Comparators. Bound words (最高 / 最低 / 不超过 ...) are read anywhere earlier
# in the clause, up to the previous value; strict words (低于 / 超过 / 不足 / 满)
# only when they touch the number, because 收入低于平均水平的家庭 is a
# condition on another quantity, not a bound on the one that follows.
_BOUND_CUE = re.compile(
    r"(?P<le>不[得能可应宜]?(?:超过|高于|多于|大于|超出)|上限|封顶|最高(?!人民|法院|检察)|最多|至多|最长)"
    r"|(?P<ge>不[得能可应宜]?(?:低于|少于|小于)|下限|至少|最低|最少|起码)"
    r"|(?P<lt>不足|不满|未满|未达到?|低于|少于|小于)"
    r"|(?P<gt>超过|高于|多于|大于)"
    r"|(?P<ge_adjacent>满)"
)
_CLAUSE_BOUNDARY = re.compile(r"[，,；;。：:、\n]")
_AFTER_LE = re.compile(r"^\s*(?:以下|以内|之内|内)")
_AFTER_GE = re.compile(r"^\s*(?:以上|及以上)")
_CUE_COMPARATOR = {"le": "<=", "ge": ">=", "lt": "<", "gt": ">", "ge_adjacent": ">="}
_STRICT_CUES = frozenset({"lt", "gt", "ge_adjacent"})


@dataclass(frozen=True, slots=True)
class Quantity:
    value: float  # the value, or the lower end of a range
    unit: str
    comparator: str  # "=", "<=", ">=", "<", ">", "range"
    surface: str
    start: int
    end: int
    high: float | None = None  # upper end of a range


def _to_number(raw: str) -> float | None:
    raw = raw.replace(",", "")
    try:
        return float(raw)
    except ValueError:
        return parse_chinese_number(raw)


def _segment_floor(text: str, start: int) -> int:
    """Start of the text that may hold this number's bound word.

    The segment ends at the previous clause boundary or the previous value,
    whichever is closer, so 年龄不超过35周岁的毕业生给予5000元 does not give
    the 5000元 the bound of the 35周岁.
    """

    floor = 0
    for match in _CLAUSE_BOUNDARY.finditer(text, 0, start):
        floor = match.end()
    for match in _VALUE_LIKE.finditer(text, floor, start):
        floor = max(floor, match.end())
    return floor


def _comparator(text: str, start: int, end: int) -> str:
    segment = text[_segment_floor(text, start) : start]
    chosen: str | None = None
    for match in _BOUND_CUE.finditer(segment):
        kind = match.lastgroup or ""
        if kind in _STRICT_CUES and segment[match.end() :].strip():
            continue  # a strict word that does not touch the number
        chosen = kind
    if chosen is not None:
        return _CUE_COMPARATOR[chosen]
    after = text[end : end + 3]
    if _AFTER_LE.match(after):
        return "<="
    if _AFTER_GE.match(after):
        return ">="
    return "="


def _date_spans(text: str) -> list[tuple[int, int]]:
    return [(match.start(), match.end()) for match in _DATE.finditer(text)]


@lru_cache(maxsize=_CACHE)
def quantities(text: str) -> tuple[Quantity, ...]:
    """Quantities in ``text``; numbers inside dates are not quantities."""

    masked = _DATE.sub(lambda match: "＃" * len(match.group(0)), text)
    masked = _TIME_OF_DAY.sub(lambda match: "＃" * len(match.group(0)), masked)
    found: list[Quantity] = []
    taken: list[tuple[int, int]] = []
    for match in _PERCENT_CN.finditer(masked):
        value = 100.0 if match.group("num") == "百" else _to_number(match.group("num"))
        if value is not None:
            found.append(
                Quantity(
                    value * 0.01,
                    "ratio",
                    _comparator(masked, match.start(), match.end()),
                    match.group(0),
                    match.start(),
                    match.end(),
                )
            )
            taken.append((match.start(), match.end()))
    for match in _FRACTION.finditer(masked):
        if any(start <= match.start() < end for start, end in taken):
            continue
        denominator = _to_number(match.group("den"))
        numerator = _to_number(match.group("num"))
        if denominator and numerator is not None:
            found.append(
                Quantity(
                    numerator / denominator,
                    "ratio",
                    _comparator(masked, match.start(), match.end()),
                    match.group(0),
                    match.start(),
                    match.end(),
                )
            )
            taken.append((match.start(), match.end()))
    for match in _TENTHS.finditer(masked):
        value = _to_number(match.group("num"))
        if value is not None:
            found.append(
                Quantity(
                    value / 10,
                    "ratio",
                    _comparator(masked, match.start(), match.end()),
                    match.group(0),
                    match.start(),
                    match.end(),
                )
            )
            taken.append((match.start(), match.end()))
    for match in _RATIO_TUPLE.finditer(masked):
        parts = re.split(r"[:：]", match.group(1))
        normalised = ":".join(str(int(part)) for part in parts)
        found.append(
            Quantity(
                float(len(parts)),
                f"ratio_tuple:{normalised}",
                "=",
                match.group(0),
                match.start(),
                match.end(),
            )
        )
        taken.append((match.start(), match.end()))
    for match in _RANGE.finditer(masked):
        if any(start <= match.start() < end for start, end in taken):
            continue
        low, high = _to_number(match.group("a")), _to_number(match.group("b"))
        b_unit = match.group("bunit")
        a_unit = match.group("aunit")
        if low is None or high is None:
            continue
        unit_class, scale = UNITS[b_unit]
        if a_unit is not None and UNITS[a_unit][0] != unit_class:
            continue  # 3年至5万元 is not a range
        if match.group("bmult"):
            high *= _MULT[match.group("bmult")]
        high *= scale
        if match.group("amult"):
            low *= _MULT[match.group("amult")]
            # 3万至5万元: the multiplier replaces the scale of 万元; the base is 元.
            low *= UNITS[a_unit][1] if a_unit else 1
        else:
            low *= UNITS[a_unit][1] if a_unit else scale
        if unit_class == "duration_year" and high >= 1900:
            continue
        if low > high:
            continue
        found.append(
            Quantity(
                low,
                unit_class,
                "range",
                match.group(0),
                match.start(),
                match.end(),
                high=high,
            )
        )
        taken.append((match.start(), match.end()))
    for match in _QUANTITY.finditer(masked):
        if any(start <= match.start() < end for start, end in taken):
            continue
        value = _to_number(match.group("num"))
        if value is None:
            continue
        unit = match.group("unit")
        unit_class, scale = UNITS[unit]
        mult = match.group("mult")
        if mult:
            value *= _MULT[mult]
        if match.group("half"):
            value += 0.5
        if unit_class == "duration_year" and value >= 1900:
            continue  # a year written without 月/日 is a date, not a duration
        comparator = _comparator(masked, match.start(), match.end())
        following = masked[match.end() : match.end() + 1]
        if (
            match.group("num") == "一"
            and comparator == "="
            and following
            and re.match(r"[\u4e00-\u9fff]", following)
        ):
            # 一个县 / 一年最多 / 一次性: attributive "one/per", not a stated quantity.
            continue
        found.append(
            Quantity(
                value * scale,
                unit_class,
                comparator,
                match.group(0),
                match.start(),
                match.end(),
            )
        )
    return tuple(sorted(found, key=lambda quantity: quantity.start))


def same_value(left: float, right: float) -> bool:
    return abs(left - right) <= 1e-9 * max(1.0, abs(left), abs(right))


_OPPOSITE = {("<=", ">="), (">=", "<="), ("<", ">"), (">", "<"), ("<=", ">"), (">=", "<")}
_OPPOSITE |= {(right, left) for left, right in _OPPOSITE}


def comparators_conflict(claim: str, evidence: str) -> bool:
    """True when the two bounds point in opposite directions (不超过 vs 不低于)."""

    return (claim, evidence) in _OPPOSITE


_INF = float("inf")


def _interval(quantity: Quantity) -> tuple[float, bool, float, bool]:
    """Admissible values as (low, low_closed, high, high_closed)."""

    value, comparator = quantity.value, quantity.comparator
    if comparator == "range":
        return value, True, quantity.high if quantity.high is not None else value, True
    return {
        "=": (value, True, value, True),
        "<=": (-_INF, False, value, True),
        "<": (-_INF, False, value, False),
        ">=": (value, True, _INF, False),
        ">": (value, False, _INF, False),
    }[comparator]


def _disjoint(left: Quantity, right: Quantity) -> bool:
    a_low, a_low_closed, a_high, a_high_closed = _interval(left)
    b_low, b_low_closed, b_high, b_high_closed = _interval(right)

    def before(high: float, high_closed: bool, low: float, low_closed: bool) -> bool:
        if abs(high) != _INF and abs(low) != _INF and same_value(high, low):
            return not (high_closed and low_closed)
        return high < low

    return before(a_high, a_high_closed, b_low, b_low_closed) or before(
        b_high, b_high_closed, a_low, a_low_closed
    )


def quantity_relation(claim: Quantity, evidence: Quantity) -> str:
    """``"entails"``, ``"contradicts"`` or ``"unknown"`` for one claimed value.

    Both quantities must have the same unit; otherwise the answer is unknown.
    A stated bound is read as a fact about the bound itself (最高5000元 states
    that the cap is 5000元), so:

    * same shape (exact/exact, cap/cap, floor/floor, range/range): equal values
      entail, different values contradict;
    * no common admissible value (exact 6000 vs cap 5000, floor 6000 vs cap
      5000, exact outside a range): contradicts;
    * a cap and a floor at the same value (不超过X vs 不低于X): contradicts;
    * an inclusive bound claimed for a stated exact value at the same value
      (不超过5000元 vs 5000元), or a range end claimed as the matching bound
      (最高5万元 vs 3至5万元): entails;
    * everything else (an exact value claimed for a stated bound or range, a
      looser or tighter bound, strict vs inclusive): unknown.
    """

    if claim.unit != evidence.unit:
        return "unknown"
    if claim.unit.startswith("ratio_tuple"):
        return "entails"
    shape_c, shape_e = claim.comparator, evidence.comparator
    if shape_c == shape_e:
        same = same_value(claim.value, evidence.value)
        if shape_c == "range":
            same = same and same_value(claim.high or 0.0, evidence.high or 0.0)
        return "entails" if same else "contradicts"
    if _disjoint(claim, evidence):
        return "contradicts"
    if comparators_conflict(shape_c, shape_e) and same_value(claim.value, evidence.value):
        return "contradicts"
    if shape_e == "=" and shape_c in {"<=", ">="} and same_value(claim.value, evidence.value):
        return "entails"
    if shape_e == "range" and evidence.high is not None:
        if shape_c == "<=" and same_value(claim.value, evidence.high):
            return "entails"
        if shape_c == ">=" and same_value(claim.value, evidence.value):
            return "entails"
    return "unknown"


# --------------------------------------------------------------------------- #
# Dates
# --------------------------------------------------------------------------- #
_DATE = re.compile(
    r"(?P<y>(?:19|20)\d{2})\s*(?:年|[-/.])\s*(?P<m>\d{1,2})\s*(?:月|[-/.])\s*(?:(?P<d>\d{1,2})\s*日?)?"
    r"|(?P<y2>(?:19|20)\d{2})年(?![\d度])"
    r"|(?<!\d)(?<!\d年)(?P<m3>\d{1,2})月(?P<d3>\d{1,2})日"
)


@dataclass(frozen=True, slots=True)
class DateMention:
    year: int | None
    month: int | None
    day: int | None
    surface: str
    start: int
    end: int

    def key(self) -> tuple[int | None, int | None, int | None]:
        return (self.year, self.month, self.day)

    def matches(self, other: DateMention) -> bool:
        """Equal on every component both sides state (symmetric; v1 semantics)."""

        pairs = ((self.year, other.year), (self.month, other.month), (self.day, other.day))
        stated = [(left, right) for left, right in pairs if left is not None and right is not None]
        return bool(stated) and all(left == right for left, right in stated)


def date_relation(claim: DateMention, evidence: DateMention) -> str:
    """Directional comparison of a claimed date with a stated one.

    ``"contradicts"`` if a component both state differs; ``"unknown"`` if the
    claim states a component the evidence does not (2027年5月1日 claimed,
    5月1日 or 2027年5月 stated) or nothing is comparable; ``"entails"`` if the
    evidence states every component the claim states (the claim may be less
    precise: 2027年5月 claimed, 2027年5月15日 stated).
    """

    pairs = ((claim.year, evidence.year), (claim.month, evidence.month), (claim.day, evidence.day))
    if any(c is not None and e is not None and c != e for c, e in pairs):
        return "contradicts"
    if any(c is not None and e is None for c, e in pairs):
        return "unknown"
    if not any(c is not None and e is not None for c, e in pairs):
        return "unknown"
    return "entails"


@lru_cache(maxsize=_CACHE)
def dates(text: str) -> tuple[DateMention, ...]:
    found: list[DateMention] = []
    for match in _DATE.finditer(text):
        if match.group("y"):
            month = int(match.group("m"))
            if not 1 <= month <= 12:
                continue
            day = int(match.group("d")) if match.group("d") else None
            found.append(
                DateMention(
                    int(match.group("y")), month, day, match.group(0), match.start(), match.end()
                )
            )
        elif match.group("y2"):
            found.append(
                DateMention(
                    int(match.group("y2")), None, None, match.group(0), match.start(), match.end()
                )
            )
        else:
            found.append(
                DateMention(
                    None,
                    int(match.group("m3")),
                    int(match.group("d3")),
                    match.group(0),
                    match.start(),
                    match.end(),
                )
            )
    return tuple(found)


# --------------------------------------------------------------------------- #
# Polarity, double negation, exceptions
# --------------------------------------------------------------------------- #
_PROHIBIT = r"(?:均|一律|也|都)?(?:不得|不能|不可|不准|不予|禁止|严禁)"
_PERMIT = r"(?:也|仍|照样|同样|均|都)?(?:可以|可|能够|能|允许|准予)"
_WITHOUT = r"(?:未经|非经|不经|没有经过|未经过|未取得|没有取得|不取得)"
_REQUIRE_NEG = re.compile(rf"{_WITHOUT}(?P<x>[^，,。；;]{{1,14}}?)(?:的)?[，,]?\s*{_PROHIBIT}")
# A waiver needs an explicit connector (也/仍/照样 ...) or a comma before the
# permission verb, so 能 inside 节能 is never read as "can".
_WAIVE = re.compile(
    rf"{_WITHOUT}(?P<x>[^，,。；;]{{1,14}}?)(?:的)?"
    r"(?:[，,]?\s*(?:也|仍|照样|同样|均|都)|[，,]\s*)(?:可以|可|能够|能|允许|准予)"
)
_REQUIRE_POS = re.compile(
    r"(?:必须|须|需要|需|应当|应)(?:先|事先|预先)?(?:经过|经|取得)(?P<x>[^，,。；;]{1,14}?)"
    r"(?:后)?(?:才能|方可|才可以|才可|，|。|$)"
)


@lru_cache(maxsize=_CACHE)
def canonical_requirements(text: str) -> str:
    """Rewrite double negations so parity reflects meaning.

    未经批准, 不得变更  -> 须经批准方可 变更   (positive requirement)
    非经审查不得开工    -> 须经审查方可 开工
    必须经过审查才能开工 -> 须经审查方可 开工
    未经批准也可以变更  -> 无须批准即可 变更   (waiver: negative)
    """

    def norm(value: str) -> str:
        return re.sub(r"^(?:先|过)", "", value.strip())

    rewritten = _REQUIRE_NEG.sub(lambda m: f"须经{norm(m.group('x'))}方可", text)
    rewritten = _WAIVE.sub(lambda m: f"无须{norm(m.group('x'))}即可", rewritten)
    rewritten = _REQUIRE_POS.sub(lambda m: f"须经{norm(m.group('x'))}方可", rewritten)
    return rewritten


# Bound expressions contain 不 but do not negate the predicate.
BOUND_EXPRESSIONS = re.compile(
    r"不[得能可应宜]?(?:超过|低于|少于|高于|大于|小于|多于|迟于|早于)"
    r"|不足|不满|不断|不仅|不同|不但|不论|不管|不久|不少|未来|不定期"
    # Lexicalised negatives name a category; they do not negate the predicate.
    r"|不合格|不良|不动产|不正当|未成年|非营利|非公有|非物质|非法"
)
NEGATION_CUES = (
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
    "非",
)


@lru_cache(maxsize=_CACHE)
def polarity(clause: str) -> int:
    """0 = affirmative, 1 = negated (parity of negation cues after canonicalisation)."""

    text = BOUND_EXPRESSIONS.sub(" ", canonical_requirements(clause))
    count = 0
    for cue in NEGATION_CUES:
        occurrences = text.count(cue)
        if occurrences:
            count += occurrences
            text = text.replace(cue, " ")
    return count % 2


_TRAILING_EXCLUSION = re.compile(r"(?P<rest>[^。；;]*?)[，,]\s*但(?P<x>[^，,。；;]{2,24}?)除外")
_EXCLUSION_BOUNDARY = re.compile(r"[。；;]")
_EXCEPT_PATTERNS = (
    re.compile(r"除(?:了)?(?P<x>[^，,。；;]{2,24}?)(?:以|之)?外[，,]?(?P<rest>[^。；;]*)"),
    _TRAILING_EXCLUSION,
    # X 不适用 / 不在此列: the rule it is excluded from is the text before it.
    re.compile(
        r"(?P<x>[^，,。；;]{2,24}?)(?:则|均|也)?不(?:适用|在此列|包括在内)(?![于])(?P<rest>)"
    ),
    # (本办法 / 上述政策) 不适用于 X.
    re.compile(r"不(?:适用于|包括|含)(?P<x>[^，,。；;]{2,24})(?P<rest>)"),
)
_RULE_SUBJECT = re.compile(r"^(?:本|该|上述|以上|此)(?:办法|规定|政策|细则|通知|条款|措施|条)$")


@dataclass(frozen=True, slots=True)
class Exclusion:
    excluded: str
    predicate: str


def _candidate_exclusions(text: str) -> Iterator[re.Pattern[str]]:
    # Each guard is necessary, never sufficient. Preserve pattern order and
    # scan the whole input so predicates can still start before the marker.
    leading, trailing, subject, object_rule = _EXCEPT_PATTERNS
    if "除" in text and "外" in text:
        yield leading
        if "但" in text and "除外" in text:
            yield trailing
    if "不" in text:
        if any(word in text for word in ("不适用", "不在此列", "不包括在内")):
            yield subject
        if any(word in text for word in ("不适用于", "不包括", "不含")):
            yield object_rule


def _exclusion_matches(pattern: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
    if pattern is not _TRAILING_EXCLUSION:
        yield from pattern.finditer(text)
        return
    # The leading predicate accepts *any* prefix up to the separator. If a
    # match fails here, no later suffix of this sentence can succeed either.
    # After a match, resume at its exact end, including for chained exceptions.
    start = 0
    while start < len(text):
        if match := pattern.match(text, start):
            yield match
            start = match.end()
        elif boundary := _EXCLUSION_BOUNDARY.search(text, start):
            start = boundary.end()
        else:
            break


@lru_cache(maxsize=_CACHE)
def exceptions(text: str) -> tuple[Exclusion, ...]:
    """Exclusions with the general rule they are excluded from.

    For 除 X 外 Y and Y + 但 X 除外 the rule is Y. For X 不适用 and 不适用于 X
    (v2) the rule is the text before the exclusion in the same sentence
    (企业可享受减免 + 小微企业不适用 -> 企业可享受减免); a bare subject such as
    本办法 is dropped. An empty rule means it lies outside the sentence.
    """

    found = []
    for pattern in _candidate_exclusions(text):
        for match in _exclusion_matches(pattern, text):
            excluded = re.sub(r"^(?:涉及|对|被)", "", match.group("x").strip())
            excluded = re.sub(r"(?:则|均|也)$", "", excluded)
            rule = match.group("rest").strip(" ，,")
            if not rule:
                before = text[: match.start()].strip(" ，,")
                before = re.split(r"[。；;]", before)[-1].strip(" ，,")
                rule = "" if _RULE_SUBJECT.match(before) else before
            if excluded:
                found.append(Exclusion(excluded, rule))
    return tuple(found)


_PARTIAL_NEGATION = re.compile(
    r"(?:不是|并非|并不是|未必|不一定)(?:所有|全部|每个|每一|一切|任何|凡是?)"
    r"|(?:并不|不)(?:都|全|均)(?=[\u4e00-\u9fff])"
)
_TOTAL_NEGATION = re.compile(
    r"(?:所有|全部|一切|任何|凡是?)[^，,。；;]{0,16}?(?:都|均|一律)(?:不|未|无须|无需|禁止)"
    r"|(?:都|均|一律|一概)(?:不|未|无须|无需|禁止)"
)


def negation_scope(clause: str) -> str | None:
    """``"partial"`` (并非所有企业都可以), ``"total"`` (所有企业都不能) or None.

    Parity of negation cues cannot tell these apart; the scope can.
    """

    if _PARTIAL_NEGATION.search(clause):
        return "partial"
    if _TOTAL_NEGATION.search(clause):
        return "total"
    return None


_QUALIFIER = re.compile(
    r"原则上|一般情况下|一般应|一般不|通常情况下|通常|视情况|酌情|暂按|暂定|试行期间"
)


def qualifiers(clause: str) -> tuple[str, ...]:
    """Hedging qualifiers; dropping one makes a claim stronger than the evidence."""

    return tuple(match.group(0) for match in _QUALIFIER.finditer(clause))


# --------------------------------------------------------------------------- #
# Modality, condition strength, quantifiers
# --------------------------------------------------------------------------- #
_OBLIGATION = re.compile(r"必须|应当|务必|一律|强制|须(?!经)|应(?![用急对])")
# 可(以)获得 / 可享受 describe what a beneficiary receives, not a discretionary
# permission, so they are not read as permission.
_PERMISSION = re.compile(
    r"(?:可以|可(?![能见行持]))(?![获享领得])|自愿|鼓励|允许|准予|支持(?=[^，。]{0,6}(?:企业|单位|地区))"
)


def modality(clause: str) -> str | None:
    """'obligation', 'permission' or None. Negated obligations are not modelled."""

    text = canonical_requirements(clause)
    text = re.sub(r"须经[^，,。；;]{1,14}方可", " ", text)
    if _OBLIGATION.search(text):
        return "obligation"
    if _PERMISSION.search(text):
        return "permission"
    return None


# 人才 / 英才 / 天才 ... contain 才 without the "only then" sense (人才可获得).
_CAI = r"(?<![人英天口奇干秀专俊贤])才"
_NECESSARY = re.compile(
    rf"只有[^，。；;]{{1,30}}才|方可|{_CAI}(?:能|可)|须经[^，,。；;]{{1,14}}方可|前提"
    # A prohibition for the complement states a necessary condition (v2):
    # 非本市注册企业不得申报 / 不符合条件的不予受理.
    r"|(?:非|未|不具备|没有|不满足|不符合)[^，,。；;]{1,20}?(?:的)?[，,]?\s*"
    r"(?:均|一律|也)?(?:不得|不予|不能|不可)"
)
_SUFFICIENT = re.compile(
    r"只要[^，。；;]{1,30}(?:就|即|便)|就一定|一定能|必然|自动(?:获得|享受|纳入|取得)"
    r"|(?:即可|就能|就可以|便可|即能)(?:获得|享受|领取|申请|取得|纳入)"
)
_WAIVER = re.compile(r"无须[^，,。；;]{1,14}即可")


def condition_strength(clause: str) -> str | None:
    """``"sufficient"`` (只要 X 就 / X 即可获得), ``"necessary"`` (只有 X 才 / 方可) or None.

    A waiver (无须批准即可变更, after canonicalisation) is neither.
    """

    text = _WAIVER.sub(" ", canonical_requirements(clause))
    if _SUFFICIENT.search(text):
        return "sufficient"
    if _NECESSARY.search(text):
        return "necessary"
    return None


_CONDITION_SEGMENTS = (
    # 缴纳社保且完成登记的毕业生 (可申请 / 给予 ...): a restrictive relative clause.
    re.compile(
        r"(?:^|[，,])(?:对|对于|凡|凡是)?(?P<cond>[^，,。；;]{2,40}?)的"
        r"(?P<head>[^，,。；;的]{1,10}?)(?=[，,]?(?:均|也|都)?(?:可以|可|方可|才能|应当|应|须|需|"
        r"给予|享受|获得|按|予以|申请|领取))"
    ),
    # 如 / 若 / 凡 / 只要 X + comma + Y: a conditional clause.
    re.compile(r"(?:如|若|如果|凡|只要|只有)(?P<cond>[^，,。；;]{2,40}?)(?:的|者|时)?[，,]"),
)
_CONJUNCT_SPLIT = re.compile(r"且|并且|同时|并(?![列入非不且])|以及|及")


def condition_conjuncts(text: str) -> tuple[tuple[str, ...], ...]:
    """Conjoined conditions of each restrictive or conditional clause (two or more)."""

    found: list[tuple[str, ...]] = []
    for pattern in _CONDITION_SEGMENTS:
        for match in pattern.finditer(text):
            parts = tuple(
                part.strip(" ，,")
                for part in _CONJUNCT_SPLIT.split(match.group("cond"))
                if len(part.strip(" ，,")) >= 2
            )
            if len(parts) >= 2:
                found.append(parts)
    return tuple(found)


_UNIVERSAL = re.compile(r"所有|全部|一切|任何|凡是|一律|(?<![各])均可|都可|都能|都将|都应")
_RESTRICTIVE = re.compile(
    r"符合条件的?|有条件的|经认定的?|经审核|经批准的|满足[^，。]{1,12}条件|符合[^，。]{1,12}(?:要求|标准)"
    r"|首次|新认定|重点|试点"
)


def universal_quantifier(clause: str) -> bool:
    return bool(_UNIVERSAL.search(clause))


def restrictive_modifiers(clause: str) -> tuple[str, ...]:
    return tuple(match.group(0) for match in _RESTRICTIVE.finditer(clause))


# --------------------------------------------------------------------------- #
# Roles
# --------------------------------------------------------------------------- #
_ROLE_VERBS = (
    "组织实施",
    "监督指导",
    "负责解释",
    "归口和解释",
    "归口",
    "解释",
    "负责",
    "牵头",
    "承担",
    "审核",
    "初审",
    "审查",
    "复核",
    "拨付",
    "发放",
    "受理",
    "认定",
    "公布",
    "推荐",
    "管理",
)
_ACTOR = (
    r"(?P<actor>[一-鿿A-Za-z（）()]{2,18}?"
    r"(?:委员会|厅|局|委|部门|部|办|署|中心|政府|机构|单位|学会|协会))"
)
_ADVERB = r"(?:统一|具体|共同|分别|按规定|依法|直接|负责)?"
_ROLE_VERB = re.compile("|".join(_ROLE_VERBS))
_ROLE_PATTERNS = (
    re.compile(rf"由{_ACTOR}{_ADVERB}(?P<verb>{_ROLE_VERB.pattern})"),
    re.compile(rf"{_ACTOR}{_ADVERB}(?P<verb>{_ROLE_VERB.pattern})(?P<object>[^，,。；;、]{{0,6}})"),
)
_ACTOR_PREFIX = re.compile(r"^(?:由|经|对|是|为|并|且|和|与|及|各地|各级|本办法|本细则|本规定)+")
# 须经 X 审核 / 应当经 X 审核: X is the actor (经济 / 经信 are part of a name).
_ACTOR_SPLIT = re.compile(r"由|经(?![济信贸营费办])")


@dataclass(frozen=True, slots=True)
class RoleBinding:
    actor: str
    duty: str


def _duty(verb: str, obj: str) -> str:
    verb = verb.replace("负责解释", "解释").replace("归口和解释", "解释")
    if verb == "负责":
        return obj.strip() or "负责"
    return verb


def same_duty(left: str, right: str) -> bool:
    """负责资金拨付 / 资金拨付 / 拨付 name the same duty."""

    if left == right:
        return True
    shorter, longer = sorted((left, right), key=len)
    return len(shorter) >= 2 and shorter in longer


@lru_cache(maxsize=_CACHE)
def role_bindings(text: str) -> tuple[RoleBinding, ...]:
    if not _ROLE_VERB.search(text):
        return ()
    found: list[RoleBinding] = []
    seen: set[tuple[str, str]] = set()
    for pattern in _ROLE_PATTERNS:
        for match in pattern.finditer(text):
            actor = _ACTOR_PREFIX.sub("", _ACTOR_SPLIT.split(match.group("actor"))[-1])
            obj = match.groupdict().get("object") or ""
            duty = _duty(match.group("verb"), obj)
            if len(actor) < 2 or (actor, duty) in seen:
                continue
            seen.add((actor, duty))
            found.append(RoleBinding(actor, duty))
    return tuple(found)


def same_actor(left: str, right: str) -> bool:
    return left == right or left in right or right in left


_TRANSFER_VERBS = (
    "报送|提交|申报|申请|提出|报告|报备|备案|拨付|发放|支付|缴纳|反馈|推荐|移交|转交|下达|出具|提供|"
    "退还|返还|划拨|转拨"
)
_PARTY = r"[一-鿿A-Za-z（）()]{2,18}?"
_RELATION_PATTERNS = (
    # A 向 B 报送 X
    re.compile(rf"(?P<a>{_PARTY})向(?P<b>{_PARTY})(?P<v>{_TRANSFER_VERBS})"),
    # A 拨付 (X) 至 / 给 / 到 B
    re.compile(
        rf"(?P<a>{_PARTY})(?P<v>{_TRANSFER_VERBS})(?:[^，,。；;至给到向]{{0,8}}?)(?:至|给|到)(?P<b>{_PARTY})"
        r"(?=[，,。；;]|$|的|账户|手中)"
    ),
)
_PARTY_PREFIX = re.compile(r"^(?:由|经|并|且|再|后|然后|同时|另外|此外)+")
_PARTY_SUFFIX = re.compile(
    r"(?:应当|应|须|需|必须|可以|可|均|统一|按规定|及时|负责|直接|依法|按时|每年|每月)+$"
)


@dataclass(frozen=True, slots=True)
class DirectedRelation:
    agent: str
    verb: str
    recipient: str


@lru_cache(maxsize=_CACHE)
def directed_relations(text: str) -> tuple[DirectedRelation, ...]:
    """Agent -> recipient relations within a clause (企业向财政部门报送材料)."""

    found: list[DirectedRelation] = []
    for clause in re.split(r"[，,。；;]", text):
        # Both transfer directions require an explicit directional marker.
        if not any(marker in clause for marker in "向至给到"):
            continue
        for pattern in _RELATION_PATTERNS:
            for match in pattern.finditer(clause):
                agent = re.split(r"将|把", _PARTY_PREFIX.sub("", match.group("a")))[0]
                agent = _PARTY_SUFFIX.sub("", agent)
                recipient = _PARTY_SUFFIX.sub("", match.group("b"))
                if len(agent) >= 2 and len(recipient) >= 2 and agent != recipient:
                    relation = DirectedRelation(agent, match.group("v"), recipient)
                    if relation not in found:
                        found.append(relation)
    return tuple(found)


# --------------------------------------------------------------------------- #
# Closed sets of mutually exclusive entities
# --------------------------------------------------------------------------- #
_PROVINCES = (
    "北京|天津|上海|重庆|河北|山西|辽宁|吉林|黑龙江|江苏|浙江|安徽|福建|江西|山东|河南|湖北|湖南"
    "|广东|海南|四川|贵州|云南|陕西|甘肃|青海|台湾|内蒙古|广西|西藏|宁夏|新疆|香港|澳门"
)
_CITIES = (
    "成都|绵阳|德阳|宜宾|泸州|南充|乐山|自贡|攀枝花|广州|深圳|杭州|南京|武汉|西安|郑州|长沙"
    "|合肥|济南|青岛|沈阳|大连|厦门|苏州|宁波|昆明|贵阳|南宁|福州|石家庄|太原|哈尔滨|长春"
)
EXCLUSIVE_SETS: dict[str, re.Pattern[str]] = {
    "degree": re.compile(r"博士|硕士|学士|本科|专科|高中"),
    "admin_level": re.compile(r"国家级|省级|市级|县级|区级|乡镇级"),
    "batch": re.compile(r"第[一二三四五六七八九十\d]+批"),
    "recognition": re.compile(r"首次|重新|再次|复核"),
    "grade": re.compile(r"初级|中级|高级|特级"),
    "rating": re.compile(r"优秀|良好|合格|不合格|基本合格"),
    "payment": re.compile(r"一次性|分期|分[一二两三四五六七八九十\d]+(?:年|期|次|批)"),
    "region": re.compile(rf"(?:{_PROVINCES})(?:省|市|自治区)?|(?:{_CITIES})市?"),
}


@lru_cache(maxsize=_CACHE)
def exclusive_entities(text: str) -> dict[str, frozenset[str]]:
    found: dict[str, frozenset[str]] = {}
    for name, pattern in EXCLUSIVE_SETS.items():
        members = {
            re.sub(r"(?:省|市|自治区)$", "", match.group(0)) for match in pattern.finditer(text)
        }
        if name == "rating" and "不合格" in members:
            # 不合格 contains 合格; keep the longer one only.
            members.discard("合格")
        if members:
            found[name] = frozenset(members)
    return found


# --------------------------------------------------------------------------- #
# Content bigrams for alignment and support
# --------------------------------------------------------------------------- #
# A deliberately small, general policy-domain synonym map (not item-specific).
SYNONYMS: tuple[tuple[str, str], ...] = (
    ("领取", "获得"),
    ("领到", "获得"),
    ("拿到", "获得"),
    ("享受", "获得"),
    ("给予", "获得"),
    ("可获得", "获得"),  # before 可获, or 可获得 becomes 获得得 (v1.1 fix)
    ("可获", "获得"),
    ("奖金", "奖励"),
    ("补贴", "补助"),
    ("资助", "补助"),
    ("实施", "施行"),
    ("执行", "施行"),
    ("生效", "施行"),
    ("截至", "截止"),
    ("提交", "报送"),
    ("等次", "结果"),
    ("开始施行", "起施行"),
    ("开始实施", "起施行"),
    ("起实施", "起施行"),
    # Deadline phrasings: 截止时间为 X / X 前完成 / X 之前提交.
    ("截止时间为", "截止"),
    ("截止日期为", "截止"),
    ("之前完成", "截止"),
    ("前完成", "截止"),
    ("之前提交", "截止"),
    ("前提交", "截止"),
    ("营收", "营业收入"),
)
_BOUND_WORDS = re.compile(
    r"最高(?!人民|法院|检察)|最低|最多|最少|至多|至少|上限|下限|封顶"
    r"|不[得能可应宜]?(?:超过|高于|多于|大于|低于|少于|小于)|及以上|以上|以下|以内"
)
_TIME_OF_DAY = re.compile(r"\d{1,2}(?:[:：]\d{2}|点(?:\d{1,2}分)?|时)")
_DATE_PREPOSITION = re.compile(r"[从自](?=\s*\d)")
_CUE_WORDS = tuple(
    sorted(
        {
            *NEGATION_CUES,
            "可以",
            "可",
            "能够",
            "能",
            "允许",
            "应当",
            "应",
            "须",
            "必须",
            "需要",
            "需",
            "均",
            "都",
            "也",
            "所有",
            "全部",
            "一律",
            "只有",
            "只要",
            "才能",
            "方可",
            "就",
            "一定",
            "根据",
            "按照",
            "按",
            "对",
            "将",
            "被",
            "由",
            "为",
            "是",
            "在",
        },
        key=len,
        reverse=True,
    )
)
_FUNCTION_CHARS = re.compile(r"[的了和与及或等其之该本此所以而且并、]")
_CJK_RUN = re.compile(r"[一-鿿]+")
_LATIN = re.compile(r"[A-Za-z][A-Za-z0-9]+")
# A one- to three-letter label attached to a CJK word (A办法, B类) is kept with
# its next character, so "A办法" and "B办法" do not align to each other.
_LABEL = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{1,3})(?=([\u4e00-\u9fff]))")


def apply_synonyms(text: str) -> str:
    for source, target in SYNONYMS:
        text = text.replace(source, target)
    return text


@lru_cache(maxsize=_CACHE * 4)
def content_bigrams(text: str) -> frozenset[str]:
    """Content-word bigrams plus value tokens (``#cny=200000``, ``@2024-3-1``)."""

    tokens: set[str] = set()
    for quantity in quantities(text):
        high = f"-{quantity.high:g}" if quantity.high is not None else ""
        tokens.add(f"#{quantity.unit}={quantity.value:g}{high}")
    for date in dates(text):
        tokens.add(f"@{date.year}-{date.month}-{date.day}")
    stripped = _DATE_PREPOSITION.sub(" ", _TIME_OF_DAY.sub(" ", text))
    stripped = _DATE.sub(" ", stripped)
    stripped = _RANGE.sub(" ", stripped)
    stripped = _QUANTITY.sub(" ", stripped)
    stripped = _PERCENT_CN.sub(" ", stripped)
    stripped = re.sub(r"[\d.:：%％]+", " ", stripped)
    # v2: bound words are carried by the quantity's comparator, not by content.
    stripped = _BOUND_WORDS.sub(" ", stripped)
    stripped = apply_synonyms(canonical_requirements(stripped))
    stripped = re.sub(r"须经|方可|无须|即可", " ", stripped)
    for cue in _CUE_WORDS:
        stripped = stripped.replace(cue, " ")
    stripped = _FUNCTION_CHARS.sub(" ", stripped)
    for run in _CJK_RUN.findall(stripped):
        tokens.update(run[index : index + 2] for index in range(len(run) - 1))
    tokens.update(token.lower() for token in _LATIN.findall(text))
    tokens.update(f"{label.lower()}{char}" for label, char in _LABEL.findall(text))
    return frozenset(tokens)


def is_value_token(token: str) -> bool:
    return token[:1] in {"#", "@"}


def topical(tokens: frozenset[str]) -> frozenset[str]:
    """``tokens`` without value tokens: used to align text before values are compared."""

    return frozenset(token for token in tokens if not is_value_token(token))


def recall(claim: frozenset[str], evidence: frozenset[str]) -> float:
    if not claim:
        return 1.0
    return len(claim & evidence) / len(claim)

"""Rule-based extraction of policy facts and relations with evidence spans.

``PolicyFactExtractor.extract`` reads one document (a notice, a normative
document or an interpretation page) and returns a :class:`PolicyRecord` for
its *subject policy* (``policy-facts-v2``):

subject          the policy the text is about: the 《title》 introduced with
                 "以下简称", else the 《title》 in the page title, else the title
document_number  文号 bound to the subject (header of a notice, or 《subject》 + 文号 in brackets)
issuers          header "X关于…的通知", signature "X 2025年6月13日", or
                 "X印发/制定/出台了《subject》"
signed_on        the date of the signature block (成文日期)
issued_on        "DATE X印发/颁布/出台《subject》" (印发)
released_on      "DATE X发布《subject》" (发布)
promulgated_on   "DATE X公布《subject》" (公布)
page_published   the "发布时间" header of a web page - never used as any of the above
effective_on     a definite "自DATE起施行/实施/执行" about the subject;
                 "自印发/发布/公布之日起施行" -> derived only from a stated date of the
                 *same* event (never from the signature date)
proposed_effective_on / conditional_effective_on
                 "拟自…"/drafts and "经…批准后/待…后 自…" - never treated as in effect
validity_period  "有效期N年M个月" with full units; ``validity_years`` only for whole years
expires_on       "有效期至DATE" (stated); a window derived from effective date and period
                 is ``validity_window`` with its counting convention, never an exact date
admin_level      from the issuers' names (national / provincial / municipal)
jurisdiction     region named by the issuers or the 文号 prefix (derived)
interpreter      "由X(负责)解释"
scope            "适用于X"; ``scope_exclusions`` from "不适用于X" / "X不适用本办法" / "X除外"
precedence_rule  "与…不一致的 ... 以X为准" (governs provisions, never metadata)
relations        repeals (modelled: modality act/reported/conditional, whole/partial,
                 own date, condition, transition clauses), based_on, revises, legal_basis

A date, period or scope is bound only to a self-reference, an identified subject
title, or a topic-free clause of the policy. References to an attachment, an
earlier version, or another document cannot supply its facts. An unresolved
anaphor or a numbered namesake of an unnumbered subject is not a self-reference.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from enum import Enum, auto
from typing import Literal

from app.policy_intelligence.identity import document_number_key
from app.policy_intelligence.models import (
    EffectModality,
    Evidence,
    FactStatus,
    PolicyFact,
    PolicyRecord,
    PolicyRelation,
    RelationKind,
    RepealScope,
    TargetIdentity,
)

CJK = "一-鿿"
_CN_DIGIT = "〇零一二三四五六七八九"
_CN_SMALL = r"(?:[一二三]?十[一二三四五六七八九]?|[一二三四五六七八九])"


def date_pattern(tag: str = "", *, iso: bool = False) -> str:
    """A date regex whose group names carry ``tag`` (patterns may hold several dates)."""

    arabic = rf"(?P<y{tag}>\d{{4}})\s*年\s*(?P<m{tag}>\d{{1,2}})\s*月\s*(?P<d{tag}>\d{{1,2}})\s*日"
    chinese = (
        rf"(?P<cy{tag}>[{_CN_DIGIT}]{{4}})年(?P<cm{tag}>{_CN_SMALL})月(?P<cd{tag}>{_CN_SMALL})日"
    )
    numeric = rf"|(?P<iy{tag}>\d{{4}})-(?P<im{tag}>\d{{1,2}})-(?P<id{tag}>\d{{1,2}})" if iso else ""
    return rf"(?:{arabic}|{chinese}{numeric})"


DATE = date_pattern()
ISO = r"(?P<iy>\d{4})-(?P<im>\d{1,2})-(?P<id>\d{1,2})"
_DATE = re.compile(DATE)
_TITLE = re.compile(r"《(?P<t>[^《》]{2,80})》")
_ALIAS = re.compile(
    r"《(?P<t>[^《》]{2,80})》\s*[（(]"
    r"(?P<paren>[^（）()]{0,80}?以下(?:简称|统称)[^（）()]{0,30})[）)]"
)
# A 文号 as written. Besides the tortoise-shell brackets (U+3014/U+3015) the year
# may stand in square, lenticular (U+3010/U+3011) or round brackets or their
# full-width forms, with a space here and there; ``identity.normalize_document_number`` folds
# these variants for comparison, the raw text is kept (round 6).
_GAP = r"[ \u3000]?"
_NUMBER = re.compile(
    rf"[{CJK}]{{1,12}}{_GAP}[〔\[［【(（\ufe5d]{_GAP}\d{{4}}{_GAP}[〕\]］】)）\ufe5e]{_GAP}\d+{_GAP}号"
    rf"|[{CJK}]{{2,14}}令第{_GAP}\d+{_GAP}号"
    r"|[DＤ][BＢ]\d+[/／][TＴ]\s?\d+[-－]\d{4}"
)
DOCUMENT_NUMBER = _NUMBER
_JOINER = re.compile(r"(?<=[会厅室局府行心院部委署司办）)])(?:和|会同|联合|牵头)")
_ORG_SUFFIX = (
    r"(?:委员会|办公厅|办公室|总局|政府|银行|分行|中心|分院|部|厅|局|委|署|司|办)(?![法理])"
)
_ORG = rf"[{CJK}（）()]{{2,30}}?{_ORG_SUFFIX}"
_ORG_NOTE = r"(?:[（(][^（）()]{1,12}[）)])?"  # a bracketed alias after a body name
_ORG_LIST = rf"{_ORG}{_ORG_NOTE}(?:\s*[、和与及]?\s*{_ORG}{_ORG_NOTE}){{0,24}}"
_EFFECTIVE = re.compile(
    rf"(?:(?:自|于|将于|从)\s*{date_pattern('a', iso=True)}\s*(?:起)?"
    rf"|{date_pattern('b', iso=True)}\s*起)"
    r"\s*(?:正式)?(?:开始)?(?P<verb>施行|实施|执行|生效|试行)"
    rf"|(?P<label>施行|实施|生效)(?:日期|时间)\s*(?:为|是|：|:)\s*{date_pattern('c', iso=True)}"
)
_EFFECTIVE_ON_ISSUE = re.compile(r"自(?P<event>印发|发布|公布)之日起(?:施行|实施|执行|生效)")
_EVENT_FIELD = {
    "印发": "issued_on",
    "颁布": "issued_on",
    "出台": "issued_on",
    "发布": "released_on",
    "公布": "promulgated_on",
}
# effect modality: cues in the clause before an effect or repeal statement
_PROPOSED_CUE = re.compile(r"拟|计划于|预计|暂定")
_DRAFT = re.compile(r"征求意见稿|草案|送审稿|讨论稿")
_CONDITION_CUE = re.compile(
    r"(?P<c>经[^。；，,]{1,30}?(?:批准|同意|审定|审议通过|备案)后"
    r"|待[^。；]{1,40}?后|(?:如|若(?!干)|一旦)[^。；，,《》]{1,30}?(?:的|时|后)(?=[，,])"
    r"|满足[^。；]{1,30}?(?:后|时)"
    r"|在[^。；]{1,30}?(?:条件下|前提下))"
)
_SELF_REFERENCE = re.compile(
    r"^(?:本|该|此|这一|新|修订后的|新修订的)?(?:实施)?"
    r"(?:办法|规定|细则|通知|方案|标准|意见|条例|决定|公告|指南|措施|规范|制度|计划|规划|准则"
    r"|规则|文件|政策|规程|目录|清单)?$"
)
# "…的通知 本办法自…": an explicit 本/该/此 reference closing the clause prefix
_EXPLICIT_SELF = re.compile(
    r"(?:^|的通知|的决定|的公告|如下|全文)本(?:实施)?(?:办法|规定|细则|通知|方案|标准|意见"
    r"|条例|决定|公告|指南|措施|规范|制度|计划|规划|准则|规则|文件|政策|规程|目录|清单)$"
)
_SELF_START = re.compile(
    r"^本(?:实施)?(?:办法|规定|细则|通知|方案|标准|意见|条例|决定|公告|指南|措施|规范"
    r"|制度|计划|规划|准则|规则|文件|政策|规程|目录|清单)"
)
# a clause opening with another document or version: 相关配套细则, 修订前的办法, 原办法
_OTHER_DOCUMENT = re.compile(
    rf"^[{CJK}]{{0,10}}?(?:办法|规定|细则|通知|方案|标准|意见|条例|决定|公告|指南|措施|规范"
    r"|制度|规则|文件|政策|规程)"
)
_CLAUSE_NOISE = re.compile(
    r"第[一二三四五六七八九十百零〇\d]+条|\s+|[“”\"'（）()]|(?:将|并|且|均|统一|正式|拟|计划|预计|于|暂定)+$"
)
_BRACKETED = re.compile(r"[（(][^（）()]{0,40}[）)]")
# Round 7 (review): binding a clause to its subject.
# any 《…》, one character or more: a short title is still another document's
_ANY_TITLE = re.compile(r"《(?P<t>[^《》]{1,80})》")
_CLAUSE_EDGE = re.compile(
    r"《[^《》]{1,80}》|[（(][^（）()]{0,80}[）)]|(?P<edge>[，,：:\n。；！？])"
)
# a qualifier before a title that names a former or repealed version of it
_FORMER_BEFORE = re.compile(r"(?:原|旧|原来的?|修订前的?|(?:已|被)?废止的)\s*$")
# a clause naming its topic only by an anaphor: the referent is the nearest title
_ANAPHOR = re.compile(r"^(?:该|此|上述|前述|上列|所述|这一|这个|这份)")
# a clause about an attachment speaks about that attachment, not the subject
_ATTACHMENT = re.compile(r"^附件")
_BRACKET_NUMBER = re.compile(r"^\s*[（(](?P<n>[^（）()]{1,80})[）)]")
_SCOPE_EXCLUDED = re.compile(
    r"(?:不|不再)适用于(?P<x>[^。；;，,]{2,40})"
    r"|(?P<y>[^。；;，,：:《》\s]{2,30}?)不适用本(?:办法|规定|细则|方案|标准|意见|条例|通知)"
    r"|(?:[，,]\s*)(?:但|其中)?(?P<z>[^但。；;，,]{2,30}?)除外"
)
_PROVINCES = {
    "北京": "北京",
    "天津": "天津",
    "上海": "上海",
    "重庆": "重庆",
    "河北": "河北",
    "山西": "山西",
    "辽宁": "辽宁",
    "吉林": "吉林",
    "黑龙江": "黑龙江",
    "江苏": "江苏",
    "浙江": "浙江",
    "安徽": "安徽",
    "福建": "福建",
    "江西": "江西",
    "山东": "山东",
    "河南": "河南",
    "湖北": "湖北",
    "湖南": "湖南",
    "广东": "广东",
    "海南": "海南",
    "四川": "四川",
    "贵州": "贵州",
    "云南": "云南",
    "陕西": "陕西",
    "甘肃": "甘肃",
    "青海": "青海",
    "内蒙古": "内蒙古",
    "广西": "广西",
    "西藏": "西藏",
    "宁夏": "宁夏",
    "新疆": "新疆",
    "成都": "四川",
}
_NUMBER_PREFIX = {
    "川": "四川",
    "渝": "重庆",
    "黔": "贵州",
    "滇": "云南",
    "云": "云南",
    "粤": "广东",
    "京": "北京",
    "沪": "上海",
    "津": "天津",
    "冀": "河北",
    "晋": "山西",
    "辽": "辽宁",
    "吉": "吉林",
    "黑": "黑龙江",
    "苏": "江苏",
    "浙": "浙江",
    "皖": "安徽",
    "闽": "福建",
    "赣": "江西",
    "鲁": "山东",
    "豫": "河南",
    "鄂": "湖北",
    "湘": "湖南",
    "琼": "海南",
    "陕": "陕西",
    "甘": "甘肃",
    "青": "青海",
    "蒙": "内蒙古",
    "桂": "广西",
    "藏": "西藏",
    "宁": "宁夏",
    "新": "新疆",
    "DB51": "四川",
    "DB50": "重庆",
}
_VERSION = re.compile(
    r"[（(](?P<v>试行|暂行|征求意见稿|\d{4}年(?:修订)?版|修订版|\d{4}年本)[）)]|(?P<w>暂行)"
)
_NUM = r"\d{1,3}|[一二两三四五六七八九十]{1,3}"
_VALIDITY = re.compile(
    rf"有效期(?:为|是)?\s*(?:(?P<y>{_NUM})\s*年(?P<half>半)?)?\s*(?:零)?"
    rf"(?:(?P<m>{_NUM})\s*个(?:月)?)?"
)
_VALID_UNTIL = re.compile(rf"有效期(?:至|到)\s*{DATE}")
_PAGE_PUBLISHED = re.compile(rf"发布时间[：:]\s*{ISO}")
_SIGNATURE_DATE = re.compile(rf"{DATE}(?=\s*(?:$|[{CJK}《]|（))")
_NARRATIVE_ISSUE = re.compile(
    rf"{DATE}\s*[，,]?\s*(?P<issuer>{_ORG_LIST})?\s*"
    rf"(?:等[\d一二三四五六七八九十]+(?:个)?部门(?:[（(][^）)]{{0,6}}[）)])?)?"
    rf"(?:联合|正式)?(?:公告)?(?P<verb>颁布|印发|发布|出台|公布)了?[^。《]{{0,24}}《(?P<t>[^《》]{{2,80}})》"
)
_ISSUER_VERB = re.compile(
    rf"(?P<issuer>{_ORG_LIST})(?:[^，。《》]{{0,24}}?)"
    rf"(?:联合)?(?:印发|制定|出台|修订|颁布|发布)了?(?:[^。《]{{0,6}})《(?P<t>[^《》]{{2,80}})》"
)
_HEADER_NOTICE = re.compile(r"关于(?:联合)?印发\s*《(?P<t>[^《》]{2,80})》")
_INTRODUCER = re.compile(r"(?:制定|印发|出台|颁布|发布|修订)了?[^。《]{0,24}$")
_LEAD_NOTICE = re.compile(r"(?:等[\d一二三四五六七八九十]+(?:个)?部门)?关于")
_SUBJECT_NOTICE = re.compile(
    r"(?:关于印发\s*|(?:制定|编制|起草|修订)了?)《(?P<t>[^《》]{2,80})》(?:的通知|[，,]?\s*现(?:予|将其)?印发)"
    r"|《(?P<t2>[^《》]{2,80})》[^。《]{0,20}?现(?:予|将其)?印发给你们"
)
_INTERPRETER = re.compile(rf"由(?P<x>{_ORG})(?:负责)?(?:归口和|归口)?解释|(?P<y>{_ORG})负责解释")
_SCOPE = re.compile(r"(?<![不再])适用于(?P<x>[^。；;]{2,60})")
_PRECEDENCE = re.compile(
    r"(?:与|同)(?P<other>[^。]{0,40}?)(?:规定)?不一致的[^。]{0,10}?以(?P<winner>[^。，,]{2,40}?)为准"
)
_PARTS = (
    r"第[一二三四五六七八九十百零〇\d]+[条款项](?:[、和及至]第?[一二三四五六七八九十百零〇\d]+[条款项])*"
    r"|中[^。；《》]{0,40}?(?:的规定|的条款|的内容|有关规定|相关规定)|(?:的)?(?:有关|相关)(?:规定|条款)"
)
_REPEAL = re.compile(
    r"(?:原)?《(?P<t>[^《》]{2,80})》\s*(?:[（(](?P<paren>[^（）()]{0,80})[）)])?\s*"
    rf"(?P<parts>{_PARTS})?\s*(?:(?:已经?)?(?:自|从|于){date_pattern('r')}起?\s*)?"
    r"(?:同时|即行|自行|一并|相应)?(?:予以)?(?P<verb>废止|失效|停止执行)"
)
_REPEAL_DATE_BEFORE = re.compile(rf"(?:自|从|于){date_pattern('p')}起?\s*[，,]?\s*(?:原)?$")
_INTERPRETATION = re.compile(r"解读|答记者问|问答")
_REPORT_CUE = re.compile(r"已于|已经|已被|据悉|日前|此前已|业已")
_TRANSITION = re.compile(
    r"仍(?:按|依照|按照|适用|执行)|继续(?:执行|适用|有效)|过渡期|此前已[^。]{0,30}?的"
)
_BASED_ON = re.compile(
    r"在[^。]{0,24}?《(?P<t>[^《》]{2,80})》\s*(?:[（(](?P<paren>[^（）()]{0,80})[）)])?"
    r"[^。]{0,24}?基础上"
)
_REVISES = re.compile(r"(?:修订了|新修订的|修订后的)\s*《(?P<t>[^《》]{2,80})》")
_BASIS = re.compile(
    r"(?:根据|依据|按照|贯彻落实)[^。《，,；;]{0,30}?《(?P<t>[^《》]{2,80})》"
    r"\s*(?:[（(](?P<paren>[^（）()]{0,80})[）)])?"
)
_CN_DIGITS = dict(zip("一二两三四五六七八九", (1, 2, 2, 3, 4, 5, 6, 7, 8, 9), strict=True))
_CN_DIGITS["零"] = 0
_PROVINCIAL = re.compile(r"省|自治区|^(?:北京|上海|天津|重庆)市|^[^部]{2,8}厅$|四川|兵团")
_MUNICIPAL = re.compile(r"(?<!城)市(?!场)|州(?:人民)?政府|成都")
_NATIONAL = re.compile(
    r"^(?:国务院|中共中央|全国|国家|中国|海关总署)|部(?:办公厅)?$|总局$|总署$|国资委"
)


def normalize_title(title: str) -> str:
    text = re.sub(r"\s+", "", title.strip("《》"))
    return text.replace("(", "（").replace(")", "）").replace("—", "-").replace("－", "-")


def relation_key(relation: PolicyRelation) -> tuple[object, ...]:
    """What makes two statements in one document the same relation (round 6).

    Kind, normalised target title, normalised target 文号, target identity, the
    repealed parts, modality, scope, effective date, condition and version. Two
    statements differing in any of these are two relations (another version,
    another article, another condition); statements equal in all are one relation
    with several pieces of evidence.
    """

    parts = re.sub(r"\s+", "", relation.parts) if relation.parts else None
    return (
        relation.kind,
        normalize_title(relation.target_title),
        document_number_key(relation.target_number),
        relation.target_identity,
        parts,
        relation.modality,
        relation.scope,
        relation.effective_from,
        relation.condition,
        relation.target_version,
    )


_CN_VALUE = {ch: (0 if ch in "〇零" else "一二三四五六七八九".index(ch) + 1) for ch in _CN_DIGIT}


def _cn_small(text: str) -> int:
    """一 .. 三十一 written with 十."""

    if "十" not in text:
        return _CN_VALUE.get(text, 0)
    tens, _, ones = text.partition("十")
    return (_CN_VALUE[tens] if tens else 1) * 10 + (_CN_VALUE[ones] if ones else 0)


def _date(match: re.Match[str]) -> date | None:
    groups = {name: value for name, value in match.groupdict().items() if value is not None}
    try:
        for name, value in groups.items():
            kind = re.match(r"(c|i)?y(\w*)$", name)
            if kind is None:
                continue
            prefix, tag = kind.group(1) or "", kind.group(2)
            month, day = groups[f"{prefix}m{tag}"], groups[f"{prefix}d{tag}"]
            if prefix == "c":
                year = int("".join(str(_CN_VALUE[ch]) for ch in value))
                return date(year, _cn_small(month), _cn_small(day))
            return date(int(value), int(month), int(day))
    except (ValueError, KeyError):
        return None
    return None


def parse_calendar_date(value: str) -> date | None:
    """Parse one explicit calendar date with the same rules as policy extraction."""
    match = re.fullmatch(date_pattern(iso=True), value.strip())
    return _date(match) if match else None


def add_years_minus_one_day(start: date, years: int) -> date:
    """``start`` plus ``years`` years minus one day (one counting convention)."""

    return add_period_minus_one_day(start, years, 0)


def add_period(start: date, years: int, months: int) -> date:
    """``start`` moved by ``years`` years and ``months`` months (day clipped to month end)."""

    total = start.month - 1 + months + 12 * years
    year, month = start.year + total // 12, total % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def add_period_minus_one_day(start: date, years: int, months: int) -> date:
    """Nominal last day of a period that counts the start day (start + period - 1 day).

    This is one counting convention, not a rule stated by the documents; callers
    must treat dates near it as uncertain (see ``temporal.VALIDITY_MARGIN_DAYS``).
    """

    return date.fromordinal(add_period(start, years, months).toordinal() - 1)


def cn_number(text: str) -> int | None:
    """1-99 written in Arabic or Chinese numerals (十二, 二十, 两)."""

    if text.isdigit():
        return int(text)
    values = {**_CN_DIGITS, "十": 10}
    if any(ch not in values for ch in text):
        return None
    if "十" not in text:
        return values[text] if len(text) == 1 else None
    tens, _, ones = text.partition("十")
    if len(tens) > 1 or len(ones) > 1:
        return None
    return (values[tens] if tens else 1) * 10 + (values[ones] if ones else 0)


def jurisdiction(issuers: list[str], number: str | None) -> str | None:
    """Region named by the issuing bodies or the 文号 prefix; national bodies give 全国."""

    for name in issuers:
        for prefix, region in _PROVINCES.items():
            if name.startswith(prefix):
                return region
    key = document_number_key(number)
    if key:
        for prefix, region in sorted(_NUMBER_PREFIX.items(), key=lambda kv: -len(kv[0])):
            if key.startswith(prefix):
                return region
    if issuers and _NATIONAL.search(issuers[0]):
        return "全国"
    return None


def _issuers(raw: str) -> list[str]:
    """Split an issuer list; "财 政 部" style spaced signatures are re-joined."""

    found: list[str] = []
    pending = ""
    for token in re.split(r"[\s、与及]+", raw.strip()):
        if not token:
            continue
        if len(token) == 1:
            pending += token
            if re.search(rf"{_ORG_SUFFIX}$", pending):
                found.append(pending)
                pending = ""
            continue
        pending = ""
        # "和" joins two bodies only right after a complete body name
        # "和/会同/联合" join two bodies only right after a complete body name
        found.extend(part for part in re.split(_JOINER, token) if part)
    names = [re.sub(r"[（(][^）)]*$|等[^、]*$", "", name) for name in found]
    return [
        name
        for name in names
        if len(name) >= 2 and re.search(rf"{_ORG_SUFFIX}$", re.sub(r"[（(][^）)]*[）)]$", "", name))
    ]


def _issuer_prefix(text: str, end: int) -> tuple[int, list[str]] | None:
    """Issuing bodies written right before ``end`` (a 关于印发 header or a signature date).

    Takes the longest run of whitespace- or 、-separated tokens before ``end``
    that parses completely as body names; returns its start offset and names.
    """

    window_start = max(0, end - 240)
    segment = re.split(r"[。：:；;！？，,》）)\]】\n]", text[window_start:end])[-1]
    offset = end - len(segment)
    boundaries = [0] + [m.end() for m in re.finditer(r"[\s、]+", segment)]
    for boundary in boundaries:
        tail = segment[boundary:].strip()
        if not tail:
            return None
        names = _issuers(tail)
        compact = _JOINER.sub("", re.sub(r"[\s、]", "", tail))
        if names and "".join(names) == compact:
            return offset + boundary, names
    return None


def _level(issuer: str) -> str | None:
    if _PROVINCIAL.search(issuer):
        return "provincial"
    if _MUNICIPAL.search(issuer):
        return "municipal"
    if _NATIONAL.search(issuer):
        return "national"
    return None


def _admin_level(issuers: list[str]) -> str | None:
    """Administrative level of the lead (first-named) issuer."""

    return _level(issuers[0]) if issuers else None


class _SubjectBinding(Enum):
    SELF = auto()
    OTHER = auto()
    UNKNOWN = auto()


class PolicyFactExtractor:
    name = "policy-facts-v2"

    def extract(
        self, document_id: str, text: str, *, title: str = "", kind: str | None = None
    ) -> PolicyRecord:
        match: re.Match[str] | None
        subject, aliases = self._subject(text, title)
        record = PolicyRecord(document_id, subject)
        mentions = {normalize_title(subject), *aliases}
        draft = bool(_DRAFT.search(title or "") or _DRAFT.search(text[:120]))

        def evidence(match: re.Match[str], start: int | None = None) -> Evidence:
            begin = match.start() if start is None else start
            return Evidence(document_id, begin, match.end(), text[begin : match.end()])

        def put(
            name: str,
            value: object,
            ev: Evidence,
            rule: str,
            note: str | None = None,
            attributes: dict[str, object] | None = None,
        ) -> None:
            if name not in record.facts:
                record.facts[name] = PolicyFact(
                    name, value, FactStatus.STATED, (ev,), rule, note, attributes or {}
                )

        def settle(
            name: str,
            found: list[tuple[date, Evidence, str, dict[str, object]]],
            note: str | None = None,
            *,
            unresolved: list[tuple[date, Evidence, str, dict[str, object]]] | None = None,
        ) -> None:
            """One value from all of the subject's statements of ``name``, or none.

            Agreeing statements give the value (with the first one's evidence);
            statements that disagree give ``{name}_conflict`` and no value, so no
            date is silently picked (round 7).
            """

            values = {value for value, _, _, _ in found}
            uncertain = unresolved if unresolved is not None else []
            candidates = values | {value for value, _, _, _ in uncertain}
            if len(values) == 1 and len(candidates) == 1:
                value, ev, rule, attributes = found[0]
                put(name, value, ev, rule, note, attributes)
            elif values and len(candidates) > 1:
                record.facts[f"{name}_conflict"] = PolicyFact(
                    f"{name}_conflict",
                    sorted(value.isoformat() for value in candidates),
                    FactStatus.UNKNOWN,
                    tuple(ev for _, ev, _, _ in [*found, *uncertain]),
                    "statements_disagree",
                    note
                    or f"the subject's statements of {name} give different dates; none is chosen",
                )

        def sentence_start(position: int) -> int:
            return max(text.rfind(mark, 0, position) for mark in "。；！？\n") + 1

        def hard_sentence_start(position: int) -> int:
            # A line break alone does not end a sentence: "《乙办法》\n自…起施行"
            # is one statement about 乙办法 (round 7).
            return max(text.rfind(mark, 0, position) for mark in "。；！？") + 1

        repealed_numbers = {
            key
            for found in _REPEAL.finditer(text)
            if (paren := _NUMBER.search(found.group("paren") or ""))
            and (key := document_number_key(paren.group(0)))
        }

        def cited_number(after: str) -> re.Match[str] | None:
            if bracket := _BRACKET_NUMBER.match(after):
                return _NUMBER.search(bracket.group("n"))
            return _NUMBER.match(after.lstrip())

        def title_binding(before: str, title: re.Match[str], after: str) -> _SubjectBinding:
            if (
                normalize_title(title.group("t")) not in mentions
                or _FORMER_BEFORE.search(before)
                or _ATTACHMENT.match(before.lstrip())
            ):
                return _SubjectBinding.OTHER
            if found := cited_number(after):
                key = document_number_key(found.group(0))
                if key is not None:
                    own = document_number_key(record.value("document_number"))
                    if key in repealed_numbers:
                        return _SubjectBinding.OTHER
                    if key == own:
                        return _SubjectBinding.SELF
                    if own is not None:
                        return _SubjectBinding.OTHER
                    return _SubjectBinding.UNKNOWN
            return _SubjectBinding.SELF

        def clause_topic(segment: str) -> _SubjectBinding | Literal["anaphor"] | None:
            """Return the named topic, an anaphor, or None for no topic."""

            titles = list(_ANY_TITLE.finditer(segment))
            if titles:
                last = titles[-1]
                binding = title_binding(segment[: last.start()], last, segment[last.end() :])
                if binding is not _SubjectBinding.SELF:
                    return binding
                segment = segment[last.end() :]
            rest = _BRACKETED.sub("", segment)
            rest = _CLAUSE_NOISE.sub("", _CLAUSE_NOISE.sub("", rest))
            if _ATTACHMENT.match(rest):
                return _SubjectBinding.OTHER
            if not titles and _ANAPHOR.match(rest):
                return "anaphor"
            if _EXPLICIT_SELF.search(rest) or _SELF_START.match(rest):
                return _SubjectBinding.SELF
            if rest and _SELF_REFERENCE.match(rest):
                return _SubjectBinding.SELF
            if (titles and rest == "的通知") or normalize_title(rest) in mentions:
                return _SubjectBinding.SELF
            if _OTHER_DOCUMENT.match(rest):
                return _SubjectBinding.OTHER
            return _SubjectBinding.SELF if titles else None

        def clauses(start: int, end: int) -> list[tuple[int, str]]:
            parts = []
            for match in _CLAUSE_EDGE.finditer(text, start, end):
                if match.lastgroup == "edge":
                    parts.append((start, text[start : match.start()]))
                    start = match.end()
            parts.append((start, text[start:end]))
            return parts

        def referent_binding(position: int) -> _SubjectBinding:
            """Look for an antecedent in this sentence or the preceding one."""

            start = hard_sentence_start(position)
            floor = hard_sentence_start(start - 1) if start > 0 else 0
            for _, segment in reversed(clauses(floor, position)):
                topic = clause_topic(segment)
                if isinstance(topic, _SubjectBinding):
                    return topic
            return _SubjectBinding.UNKNOWN

        def subject_binding(position: int) -> _SubjectBinding:
            """Bind a clause to the nearest topic, retaining unresolved references."""
            for begin, segment in reversed(clauses(hard_sentence_start(position), position)):
                topic = clause_topic(segment)
                if topic == "anaphor":
                    return referent_binding(begin)
                if topic is not None:
                    return topic
            # A policy's own bare clauses can omit a subject. This fallback
            # is reached only when there was no title, topic or anaphor.
            return _SubjectBinding.SELF

        def modality(position: int) -> tuple[EffectModality, str | None]:
            clause = text[sentence_start(position) : position]
            if draft or _PROPOSED_CUE.search(clause):
                return EffectModality.PROPOSED, None
            if condition := _CONDITION_CUE.search(clause):
                return EffectModality.CONDITIONAL, condition.group("c")
            return EffectModality.DEFINITE, None

        # 文号
        head_title = _ANY_TITLE.match(text, len(text) - len(text.lstrip()))
        if (
            head_title
            and normalize_title(head_title.group("t")) in mentions
            and (bracket := _BRACKET_NUMBER.match(text[head_title.end() :]))
            and (number := _NUMBER.search(bracket.group("n")))
        ):
            end = head_title.end() + bracket.end()
            ev = Evidence(document_id, head_title.start(), end, text[head_title.start() : end])
            put("document_number", number.group(0), ev, "title_paren_number")
        if kind in {"administrative_notice", "normative_document", None}:
            for header in _NUMBER.finditer(text[:200]):
                before = text[: header.start()]
                suffix = text[header.end() :].split("\n", 1)[0].strip()
                leading = not before.strip() and (
                    header.end() == len(text) or text[header.end()].isspace()
                )
                separate_line = not before.rsplit("\n", 1)[-1].strip() and not suffix
                follows_title = separate_line and normalize_title(before) in mentions
                notice = _HEADER_NOTICE.search(before)
                follows_notice = (
                    notice is not None
                    and normalize_title(notice.group("t")) in mentions
                    and before[notice.end() :].strip() == "的通知"
                )
                if not (leading or follows_title or follows_notice):
                    continue
                put(
                    "document_number",
                    header.group(0),
                    evidence(header),
                    "header_number",
                )
                break

        # issuers and dates of the issuing events
        for match in _HEADER_NOTICE.finditer(text[:600]):
            if normalize_title(match.group("t")) in mentions:
                if found := _issuer_prefix(text, match.start()):
                    begin, issuers = found
                    put(
                        "issuers",
                        issuers,
                        evidence(match, begin),
                        "notice_header_issuer",
                    )
                break
        if (match := _LEAD_NOTICE.search(text, 0, 240)) and (
            found := _issuer_prefix(text, match.start())
        ):
            begin, issuers = found
            if not text[:begin].strip():  # the text opens with "X关于…"
                put("issuers", issuers, evidence(match, begin), "lead_header_issuer")
        signatures = [
            (found, match)
            for match in _SIGNATURE_DATE.finditer(text)
            if (found := _issuer_prefix(text, match.start())) is not None
        ]
        if signatures and kind != "interpretation":
            (begin, issuers), last = signatures[-1]
            if (signed := _date(last)) is not None:
                put(
                    "signed_on",
                    signed,
                    evidence(last, begin),
                    "signature_date",
                    "成文日期 in the signature block; not the 印发, 发布 or 公布 date",
                    {"event": "成文"},
                )
                put("issuers", issuers, evidence(last, begin), "signature_issuer")
        events: dict[str, list[tuple[date, Evidence, str, dict[str, object]]]] = {}
        uncertain_events: dict[str, list[tuple[date, Evidence, str, dict[str, object]]]] = {}
        for match in _NARRATIVE_ISSUE.finditer(text):
            named = _ANY_TITLE.search(text, match.start("t") - 1)
            if named is None:
                continue
            binding = title_binding(
                text[match.start() : named.start()],
                named,
                text[named.end() : named.end() + 90],
            )
            if binding is _SubjectBinding.OTHER:
                continue
            if issued := _date(match):
                verb = match.group("verb")
                collection = events if binding is _SubjectBinding.SELF else uncertain_events
                collection.setdefault(_EVENT_FIELD[verb], []).append(
                    (issued, evidence(match), "narrative_issue_date", {"event": verb})
                )
                if binding is _SubjectBinding.SELF and match.group("issuer"):
                    put(
                        "issuers",
                        _issuers(match.group("issuer")),
                        evidence(match),
                        "narrative",
                    )
        for field, statements in events.items():
            uncertain = uncertain_events.get(field)
            note = "the title is shared with an unconfirmed version" if uncertain else None
            settle(field, statements, note, unresolved=uncertain)
        for field, statements in uncertain_events.items():
            name = f"{field}_subject_unresolved"
            record.facts[name] = PolicyFact(
                name,
                sorted({value.isoformat() for value, _, _, _ in statements}),
                FactStatus.UNKNOWN,
                tuple(ev for _, ev, _, _ in statements),
                "numbered_namesake",
                "the event names a numbered version but the subject's number is unknown",
            )
        for match in _ISSUER_VERB.finditer(text):
            if normalize_title(match.group("t")) in mentions:
                issuers = _issuers(match.group("issuer"))
                if issuers:
                    put("issuers", issuers, evidence(match), "issuer_verb")
                break
        if (match := _PAGE_PUBLISHED.search(text)) and (published := _date(match)):
            put(
                "page_published",
                published,
                evidence(match),
                "page_header",
                "publication time of the web page, not the issue date of the policy",
            )

        # effect: definite, proposed or conditional
        # Every explicit statement is read (round 7): definite ones must agree, and a
        # proposed or conditional one never hides a later definite one.
        explicit: dict[EffectModality, list[tuple[date, Evidence, str, dict[str, object]]]] = {}
        for match in _EFFECTIVE.finditer(text):
            if (
                subject_binding(match.start()) is _SubjectBinding.SELF
                and (effective := _date(match)) is not None
            ):
                verb = match.group("verb") or match.group("label")
                mode, condition = modality(match.end())
                attributes: dict[str, object] = {"modality": mode.value, "verb": verb}
                if condition:
                    attributes["condition"] = condition
                explicit.setdefault(mode, []).append(
                    (effective, evidence(match), f"effective_{verb}", attributes)
                )
        definite = explicit.get(EffectModality.DEFINITE, [])
        if len({value for value, _, _, _ in definite}) == 1:
            value, ev, rule, attributes = definite[0]
            put("effective_on", value, ev, rule, attributes=attributes)
        elif not definite:
            for mode, name in (
                (EffectModality.PROPOSED, "proposed_effective_on"),
                (EffectModality.CONDITIONAL, "conditional_effective_on"),
            ):
                if candidates := explicit.get(mode):
                    value, ev, rule, attributes = candidates[0]
                    put(name, value, ev, rule, attributes=attributes)
                    break
        # 自印发/发布/公布之日起施行 (round 7). Every such clause is read, and its
        # subject is decided before any fact is written: a clause of another
        # document is skipped entirely and the search goes on. Only the subject's
        # own 印发/发布/公布 event (bound to it through the title) dates a clause;
        # the 成文 date is a different event. A proposed or conditional clause
        # never yields a definite date. When the subject's definite statements
        # give different dates, no effective date is chosen.
        derived: list[tuple[date, tuple[Evidence, ...], str]] = []
        undated: re.Match[str] | None = None
        for match in _EFFECTIVE_ON_ISSUE.finditer(text):
            if subject_binding(match.start()) is not _SubjectBinding.SELF:
                continue
            event = match.group("event")
            mode, condition = modality(match.end())
            if mode is not EffectModality.DEFINITE:
                attributes = {"event": event, "modality": mode.value}
                if condition:
                    attributes["condition"] = condition
                put(
                    "effective_rule",
                    match.group(0),
                    evidence(match),
                    "effective_on_event",
                    f"a {mode.value} statement; no definite effective date is derived",
                    attributes,
                )
                continue
            event_fact = record.get(_EVENT_FIELD[event])
            if event_fact is None:
                undated = undated or match
                continue
            derived.append((event_fact.value, (evidence(match), *event_fact.evidence), event))
        stated = record.get("effective_on")
        dates = (
            {value for value, _, _ in derived}
            | ({stated.value} if stated else set())
            | {value for value, _, _, _ in definite}
        )
        if len(dates) > 1:
            record.facts.pop("effective_on", None)
            premises = tuple(
                item
                for group in (
                    [*(ev for _, ev, _, _ in definite)],
                    *(ev for _, ev, _ in derived),
                )
                for item in group
            )
            record.facts["effective_on_conflict"] = PolicyFact(
                "effective_on_conflict",
                sorted(value.isoformat() for value in dates),
                FactStatus.UNKNOWN,
                premises,
                "effective_statements_disagree",
                "the subject's own effect statements give different dates; none is chosen",
            )
        elif stated is None and derived:
            value, premises, event = derived[0]
            record.facts["effective_on"] = PolicyFact(
                "effective_on",
                value,
                FactStatus.DERIVED,
                premises,
                "effective_on_event_date",
                f"自{event}之日起施行: effective date = the stated {event} date",
                {"modality": EffectModality.DEFINITE.value, "event": event},
            )
        elif stated is None and undated is not None:
            event = undated.group("event")
            put(
                "effective_rule",
                undated.group(0),
                evidence(undated),
                "effective_on_event",
                f"the {event} date is not stated; the 成文 date is a different event",
                {"event": event},
            )
        periods: list[tuple[tuple[int, int], Evidence]] = []
        for match in _VALIDITY.finditer(text):
            raw_years, raw_months = match.group("y"), match.group("m")
            if (
                not (raw_years or raw_months)
                or subject_binding(match.start()) is not _SubjectBinding.SELF
            ):
                continue
            years = cn_number(raw_years) if raw_years else 0
            months = cn_number(raw_months) if raw_months else 0
            if years is None or months is None:
                continue
            months += 6 if match.group("half") else 0
            years, months = years + months // 12, months % 12
            periods.append(((years, months), evidence(match)))
        durations = {duration for duration, _ in periods}
        period_evidence = tuple(ev for _, ev in periods)
        if len(durations) == 1:
            (years, months), _ = periods[0]
            record.facts["validity_period"] = PolicyFact(
                "validity_period",
                {"years": years, "months": months},
                FactStatus.STATED,
                period_evidence,
                "validity_period",
                attributes={"raw": period_evidence[0].quote},
            )
            if months == 0:
                record.facts["validity_years"] = PolicyFact(
                    "validity_years",
                    years,
                    FactStatus.STATED,
                    period_evidence,
                    "validity_years",
                )
        elif durations:
            record.facts["validity_period_conflict"] = PolicyFact(
                "validity_period_conflict",
                [{"years": years, "months": months} for years, months in sorted(durations)],
                FactStatus.UNKNOWN,
                period_evidence,
                "statements_disagree",
                "the subject's validity periods disagree; none is chosen",
            )
        settle(
            "expires_on",
            [
                (until, evidence(match), "valid_until", {})
                for match in _VALID_UNTIL.finditer(text)
                if subject_binding(match.start()) is _SubjectBinding.SELF
                and (until := _date(match))
            ],
        )
        effective_fact = record.get("effective_on")
        period_fact = record.get("validity_period")
        if (
            "expires_on" not in record.facts
            and "expires_on_conflict" not in record.facts
            and effective_fact
            and period_fact
        ):
            years, months = period_fact.value["years"], period_fact.value["months"]
            record.facts["validity_window"] = PolicyFact(
                "validity_window",
                {
                    "from": effective_fact.value,
                    "years": years,
                    "months": months,
                    "nominal_end": add_period_minus_one_day(effective_fact.value, years, months),
                },
                FactStatus.DERIVED,
                effective_fact.evidence + period_fact.evidence,
                "effective_plus_period",
                "推算：生效日加有效期；原文未写明到期日，期间计算规则亦未写明",
                {"convention": "start day counted (start + period - 1 day); not verified"},
            )

        # level, jurisdiction, interpreter, scope
        issuers_fact = record.get("issuers")
        if issuers_fact is not None and (level := _admin_level(issuers_fact.value)):
            record.facts["admin_level"] = PolicyFact(
                "admin_level",
                level,
                FactStatus.DERIVED,
                issuers_fact.evidence,
                "issuer_names",
                "level of the issuing bodies, read from their names",
            )
        number_fact = record.get("document_number")
        region = jurisdiction(
            [] if issuers_fact is None else issuers_fact.value,
            None if number_fact is None else number_fact.value,
        )
        if region is not None:
            premises = tuple(
                item
                for fact in (issuers_fact, number_fact)
                if fact is not None
                for item in fact.evidence
            )
            record.facts["jurisdiction"] = PolicyFact(
                "jurisdiction",
                region,
                FactStatus.DERIVED,
                premises,
                "issuer_or_number_region",
                "region named by the issuing bodies or the 文号 prefix",
            )
        if match := _INTERPRETER.search(text):
            put(
                "interpreter",
                match.group("x") or match.group("y"),
                evidence(match),
                "interpreter",
            )
        for match in _SCOPE.finditer(text):
            if subject_binding(match.start()) is _SubjectBinding.SELF:
                put("scope", match.group("x").strip(), evidence(match), "applies_to")
                break
        excluded = [
            (match, (match.group("x") or match.group("y") or match.group("z")).strip())
            for match in _SCOPE_EXCLUDED.finditer(text)
        ]
        if excluded:
            record.facts["scope_exclusions"] = PolicyFact(
                "scope_exclusions",
                [value for _, value in excluded],
                FactStatus.STATED,
                tuple(evidence(match) for match, _ in excluded),
                "scope_exclusion",
                "negated or excepted scope; never part of ``scope``",
            )
        if match := _PRECEDENCE.search(text):
            put(
                "precedence_rule",
                {"other": match.group("other").strip(), "prevails": match.group("winner")},
                evidence(match),
                "explicit_precedence",
                "governs conflicting provisions; it does not settle document metadata",
            )

        # relations
        reported = kind == "interpretation" or bool(_INTERPRETATION.search(f"{title}|{text[:60]}"))
        self._relations(record, text, mentions, evidence, reported=reported, draft=draft)
        issuers_value = tuple(issuers_fact.value) if issuers_fact is not None else ()
        record.relations = [replace(item, issuers=issuers_value) for item in record.relations]
        return record

    # ------------------------------------------------------------------ #
    @staticmethod
    def _subject(text: str, title: str) -> tuple[str, set[str]]:
        """Pick the subject policy and its short names.

        Order: the 《title》 in the page title; the 《title》 that an issuing verb
        introduces with "以下简称"; the 《title》 of "关于印发《T》的通知" or
        "制定了《T》 ... 现印发"; the first "以下简称" title; the page title.
        A predecessor named with "以下简称" (e.g. 《暂行办法》) is not the subject.
        """

        aliases: dict[str, set[str]] = {}
        introduced: list[str] = []
        for match in _ALIAS.finditer(text):
            name = normalize_title(match.group("t"))
            short = re.search(
                r"以下(?:简称|统称)\s*(?:《(?P<a>[^》]+)》|(?P<b>[^，,、）)]{2,12}))",
                match.group("paren"),
            )
            if short:
                aliases.setdefault(name, set()).add(
                    normalize_title(short.group("a") or short.group("b"))
                )
            if _INTRODUCER.search(text[: match.start()]):
                introduced.append(match.group("t"))
        candidates: list[str] = []
        if in_title := _TITLE.search(title or ""):
            candidates.append(in_title.group("t"))
        candidates.extend(introduced)
        if notice := _SUBJECT_NOTICE.search(text):
            candidates.append(notice.group("t") or notice.group("t2"))
        candidates.extend(match.group("t") for match in _ALIAS.finditer(text))
        if candidates:
            subject = candidates[0]
            return subject, aliases.get(normalize_title(subject), set())
        cleaned = re.sub(r"^(?:文字解读|视频解读|解读)\s*[|｜]\s*", "", title or "").strip()
        return cleaned or text[:30], set()

    @staticmethod
    def _relations(
        record: PolicyRecord,
        text: str,
        mentions: set[str],
        evidence: Callable[[re.Match[str]], Evidence],
        *,
        reported: bool = False,
        draft: bool = False,
    ) -> None:
        def number(paren: str | None) -> str | None:
            found = _NUMBER.search(paren or "")
            return found.group(0) if found else None

        def sentence_bounds(start: int, end: int) -> tuple[int, int]:
            begin = max(text.rfind(mark, 0, start) for mark in "。；！？\n") + 1
            ends = [found for mark in "。；！？\n" if (found := text.find(mark, end)) != -1]
            return begin, (min(ends) + 1 if ends else len(text))

        def repeal(match: re.Match[str]) -> PolicyRelation:
            begin, finish = sentence_bounds(match.start(), match.end())
            before = text[begin : match.start()]
            clause = text[begin : match.end()]
            condition = _CONDITION_CUE.search(clause)
            if reported or _REPORT_CUE.search(clause):
                modality = EffectModality.REPORTED
            elif draft or _PROPOSED_CUE.search(before):
                modality = EffectModality.PROPOSED
            elif condition:
                modality = EffectModality.CONDITIONAL
            else:
                modality = EffectModality.DEFINITE
            when = _date(match)
            if when is None and (prior := _REPEAL_DATE_BEFORE.search(before)):
                when = _date(prior)
            # transition clauses: the repeal sentence and the one after it
            _, following = sentence_bounds(finish, finish)
            transition = tuple(
                Evidence(record.document_id, found.start(), found.end(), found.group(0))
                for found in _TRANSITION.finditer(text, begin, following)
            )
            parts = match.group("parts")
            version = _VERSION.search(match.group("t"))
            return PolicyRelation(
                RelationKind.REPEALS,
                record.subject,
                match.group("t"),
                number(match.group("paren")),
                evidence(match),
                modality=modality,
                scope=RepealScope.PARTIAL if parts else RepealScope.WHOLE,
                parts=parts.strip() if parts else None,
                effective_from=when,
                condition=(
                    condition.group("c")
                    if modality is EffectModality.CONDITIONAL and condition
                    else None
                ),
                transition=transition,
                target_version=(version.group("v") or version.group("w")) if version else None,
            )

        # Round 6: the identity of a target is decided first; only a relation that is
        # actually kept enters the de-duplication index, keyed on everything that
        # makes it a different statement. A dropped self-reference therefore cannot
        # hide a later repeal of another version, and two versions of one title stay
        # two relations. A repeated statement adds its evidence to the kept relation.
        kept: dict[tuple[object, ...], int] = {}
        own_number = document_number_key(record.value("document_number"))
        patterns = (
            (RelationKind.REPEALS, _REPEAL),
            (RelationKind.BASED_ON, _BASED_ON),
            (RelationKind.REVISES, _REVISES),
            (RelationKind.LEGAL_BASIS, _BASIS),
        )
        for kind, pattern in patterns:
            for match in pattern.finditer(text):
                target = match.group("t")
                target_number = number(match.groupdict().get("paren"))
                identity = TargetIdentity.NAMED
                same_title = normalize_title(target) in mentions
                if same_title:
                    # P9-02/03-R: compare 文号 (normalised) before calling a same-titled
                    # target the subject itself. Different numbers: an earlier (or
                    # other) version. A number on one side only: cannot be told apart;
                    # a repeal is kept as unresolved, never applied to either by guess.
                    target_key = document_number_key(target_number)
                    if own_number is not None and target_key is not None:
                        identity = (
                            TargetIdentity.DISTINCT_VERSION
                            if target_key != own_number
                            else TargetIdentity.NAMED
                        )
                    elif kind is RelationKind.REPEALS and (
                        own_number or target_key or match.group(0).startswith("原")
                    ):
                        # "原《T》" names a former version explicitly, but not which one
                        identity = TargetIdentity.UNRESOLVED
                if same_title and identity is TargetIdentity.NAMED:
                    if kind is RelationKind.REVISES and "revised_version" not in record.facts:
                        record.facts["revised_version"] = PolicyFact(
                            "revised_version",
                            True,
                            FactStatus.STATED,
                            (evidence(match),),
                            "revision_statement",
                            "the text calls the subject a revised version; the earlier"
                            " version is repealed only where a repeal is stated",
                        )
                    continue  # a policy does not repeal or rest on itself
                if kind is RelationKind.REPEALS:
                    relation = replace(repeal(match), target_identity=identity)
                else:
                    relation = PolicyRelation(
                        kind,
                        record.subject,
                        target,
                        target_number,
                        evidence(match),
                        target_identity=identity,
                    )
                key = relation_key(relation)
                if key in kept:
                    index = kept[key]
                    first = record.relations[index]
                    spans = {first.evidence, *first.corroborating}
                    corroborating = first.corroborating
                    if relation.evidence not in spans:
                        corroborating = (*corroborating, relation.evidence)
                    # the repeated statement's transition clauses are kept as well
                    transition = first.transition + tuple(
                        clause for clause in relation.transition if clause not in first.transition
                    )
                    record.relations[index] = replace(
                        first, corroborating=corroborating, transition=transition
                    )
                    continue
                kept[key] = len(record.relations)
                record.relations.append(relation)

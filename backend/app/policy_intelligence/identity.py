"""Which records speak about the same policy.

A title alone does not identify a policy: provinces and cities publish
same-named measures ("城市生活污水处理设施运营管理办法" in 四川 and in 重庆), and
a 文号 names one document of one issuer. Records with the same title are
grouped into *identities*; two records belong to different identities when

* both carry a 文号 and the numbers differ, or
* both have a known jurisdiction and the jurisdictions differ.

A record that carries neither (an interpretation page, a text without header)
joins the identity only when the title has exactly one; otherwise it stays
*ambiguous* and is not merged, compared or linked to any of them.

文号 are compared through :func:`normalize_document_number` (round 6): the same
number written with full-width characters, extra spaces or another bracket around
the year is one number; the raw string is kept for display and evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.policy_intelligence.models import PolicyRecord

NATIONAL = "全国"

# Full-width ASCII forms (U+FF01..U+FF5E) to their ASCII counterparts:
# digits, Latin letters, slash, hyphen and the round and square brackets.
_HALF_WIDTH = str.maketrans({chr(code): chr(code - 0xFEE0) for code in range(0xFF01, 0xFF5F)})
# A bracket pair around a four-digit year. Only this position is rewritten; any
# other bracket in the string is left as it is.
_YEAR_BRACKETS = re.compile(r"[〔\[【(\ufe5d]\s*([0-9]{4})\s*[〕\]】)\ufe5e]")
_SPACE = re.compile(r"\s+")


def _drop_space(match: re.Match[str]) -> str:
    """Whitespace goes, except between two digits: "1 2号" is not "12号"."""

    text = match.string
    start, end = match.span()
    between_digits = start > 0 and end < len(text) and text[start - 1].isdigit()
    return " " if between_digits and text[end].isdigit() else ""


def normalize_document_number(value: str) -> str:
    """The comparison form of a 文号; conservative by design.

    Only differences that do not change which document is meant are removed:

    * full-width digits, letters and ASCII punctuation become half-width;
    * whitespace (including the ideographic space) is dropped, except a run
      between two digits, which becomes one space ("1 2号" is not "12号");
    * the bracket around the year - tortoise-shell (U+3014/U+3015), small
      tortoise-shell (U+FE5D/U+FE5E), square, lenticular (U+3010/U+3011), round,
      and the full-width forms - becomes the tortoise-shell pair.

    The issuer abbreviation, the year, the serial number, the order number
    (令第N号) and the standard code (DB51/T N-YYYY) are kept character for
    character, so numbers of different years, serials, issuers or regions stay
    different. Leading zeros, traditional characters and other spellings are not
    folded. The raw value remains the one shown and cited.
    """

    text = _SPACE.sub(_drop_space, value.translate(_HALF_WIDTH))
    return _YEAR_BRACKETS.sub(r"〔\1〕", text)


def document_number_key(value: object) -> str | None:
    """:func:`normalize_document_number` of a string; ``None`` for anything else."""

    return normalize_document_number(value) if isinstance(value, str) and value.strip() else None


def same_document_number(left: object, right: object) -> bool:
    """Both are 文号 and they name the same document."""

    key = document_number_key(left)
    return key is not None and key == document_number_key(right)


# --------------------------------------------------------------------------- #
# 文号 mentions in free text (round 7).
#
# Contract of :func:`document_number_mentions`:
#
# * A mention is found by its body - the year bracket, serial and 号 (or 令第N号,
#   or a DB../T standard code) - in the query itself, with its character span.
#   The query is never compacted first: whitespace and punctuation stay the
#   boundaries they are. Only full-width forms are folded, one character for
#   one, so every position still points into the original text.
# * The issuer is the run of ideographs directly before the body, after whole
#   natural-language words from :data:`QUERY_MODIFIERS` (请查阅, 最新, 此前,
#   关于, ...) are taken off its left end. The modifier list describes the query
#   language, not issuers: no table of region or issuer abbreviations is
#   consulted, so a prefix nobody listed (蓉, 甲乙) is simply part of the issuer
#   and the number stays a different number.
# * The issuer's left edge must be a boundary the query itself shows: the start
#   of the text, the end of the previous mention, clause punctuation or an
#   opening bracket/quote, or whitespace with only such a boundary or modifier
#   words before it. Anything else directly before the run - another ideograph
#   across a space ("川 财预"), a Latin letter or digit, a dot, dash,
#   closing bracket or invisible character - might belong to the issuer, so
#   the mention is ``ambiguous``.
# * A one-character modifier or conjunction directly before the issuer (原, 即,
#   是, 该, 和, 与, ...) is a boundary nobody can confirm: the character may as
#   well start the issuer (原平, 即墨, 和田). Such a mention is ``ambiguous``,
#   except after a conjunction when what follows repeats the previous mention's
#   issuer ("财预...5号和财预...6号"), the one case the query itself settles.
# * Only the mention (issuer + body) is passed to normalize_document_number;
#   it is compared with other numbers by full key equality, never by substring.
# * When the issuer cannot be delimited - nothing before the body, a run
#   longer than an issuer abbreviation is, or an edge as above - the mention is
#   ``ambiguous``: it has no key and is never scored as an exact number match.
# * Everything between the left edge and the body is the issuer: "财政部财预"
#   is one issuer, not 财政部 + 财预, because the query alone cannot tell a full
#   name from an abbreviation that contains 部/厅 (工信厅科函, 人社部发). The key
#   then differs from 财预..., so the error, if any, is a missed match, never a
#   match on another issuer's number.
# * Recognition does not depend on any knowledge base.
#
# Limits: numbers without a year bracket (or in brackets the body pattern does not list),
# serials with leading zeros written differently, and unlisted words before the
# issuer are not delimited; they give a longer issuer or an ambiguous mention and
# hence no exact match. An ambiguous mention can still be found through the title
# or the fuzzy match.

QUERY_MODIFIERS = tuple(
    sorted(
        {
            "请查阅", "查阅", "请查询", "查询", "请查看", "查看", "请问", "请", "关于", "根据",
            "依据", "按照", "依照", "参照", "执行", "适用", "引用", "对照", "现行", "最新",
            "此前", "之前", "以前", "先前", "原来", "原", "现在", "目前", "的", "即", "是否",
            "是", "印发", "发布", "废止", "修订", "替代", "取代", "这个", "那个", "这份", "该",
            "知道", "了解", "一下",
        },
        key=len,
        reverse=True,
    )
)  # fmt: skip
# Conjunctions separate two mentions ("...5号和川财预..."); they are only a
# boundary right after the previous mention, never inside an issuer name.
_CONJUNCTIONS = ("以及", "和", "与", "及", "或")
_MAX_ISSUER = {"bracket": 8, "order": 16}
# Ideographs of every block (CJK, extensions A-H, compatibility, ideographic zero): any of them
# can be part of an issuer, so none of them is ever an issuer boundary.
_CJK = re.compile("[\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003134f]")
# Characters the issuer may start right after (after full-width folding).
# Dots and dashes can join parts of an identifier, even when spaced.
_HARD_EDGE = frozenset(",;:!?([{<\"'。、；：《〈「『【〔“‘")
_GAP = " \u3000"
_MENTION_BODY = re.compile(
    r"(?P<bracket>[〔\[【(\ufe5d][ \u3000]*[0-9]{4}[ \u3000]*[〕\]】)\ufe5e]"
    r"[ \u3000]*[0-9]+(?:[ \u3000]+[0-9]+)*[ \u3000]*号)"
    r"|(?P<order>令[ \u3000]*第[ \u3000]*[0-9]+[ \u3000]*号)"
    r"|(?P<standard>(?<![A-Za-z0-9])DB[ \u3000]*[0-9]+[ \u3000]*/[ \u3000]*T[ \u3000]*[0-9]+"
    r"[ \u3000]*-[ \u3000]*[0-9]{4}(?![0-9]))"
)


@dataclass(frozen=True)
class NumberMention:
    """One 文号 found in a query: its span in the original text and its identity."""

    start: int
    end: int
    raw: str
    issuer: str
    status: str  # "exact" or "ambiguous"
    key: str | None  # normalised number; None when ambiguous
    reason: str | None = None


def _strip_modifiers(run: str, cut: int) -> tuple[int, str | None]:
    """Take whole modifier words off ``run`` from ``cut``; the last word taken."""

    last = None
    while True:
        modifier = next((m for m in QUERY_MODIFIERS if run.startswith(m, cut)), None)
        if modifier is None:
            return cut, last
        cut += len(modifier)
        last = modifier


def _clean_edge(text: str, start: int, floor: int) -> bool:
    """The issuer run starting at ``start`` has a boundary the query shows."""

    if start == floor or text[start - 1] in _HARD_EDGE:
        return True
    if not text[start - 1].isspace():
        return False
    left = start
    while left > floor and text[left - 1].isspace():
        left -= 1
    if left == floor or text[left - 1] in _HARD_EDGE:
        return True
    word = left
    while word > floor and _CJK.match(text[word - 1]):
        word -= 1
    if word == left:
        return False  # a Latin word, digit or symbol across the space
    run = text[word:left]
    cut, _ = _strip_modifiers(run, 0)
    # Only modifier words across the space ("请查阅 财预"), themselves at a boundary.
    return cut == len(run) and _clean_edge(text, word, floor)


def _issuer_bounds(
    text: str, end: int, floor: int, kind: str, previous_issuer: str | None
) -> tuple[int, str | None]:
    """Left edge of the issuer ending at ``end``, or a reason it cannot be told."""

    start = end
    while start > floor and _CJK.match(text[start - 1]):
        start -= 1
    run = text[start:end]
    cut = 0
    conjunction = None
    if start == floor and floor > 0:
        conjunction = next((c for c in _CONJUNCTIONS if run.startswith(c)), None)
        cut = len(conjunction) if conjunction else 0
    # Modifiers are taken off the left end only, whole word by whole word
    # (longest first): 请查阅 + 最新 + 财预. A modifier-like character inside the
    # issuer (工信厅原函) is never a boundary.
    cut, modifier = _strip_modifiers(run, cut)
    issuer = run[cut:]
    if not issuer:
        return end, "no issuer before the number"
    if len(issuer) > _MAX_ISSUER[kind]:
        return start + cut, "the issuer's left boundary cannot be told from the query"
    if not _clean_edge(text, start, floor):
        return start + cut, "the character before the issuer may belong to it"
    if modifier is not None and len(modifier) == 1:
        return start + cut, f"the one-character word {modifier!r} may start the issuer"
    if (
        modifier is None
        and conjunction is not None
        and len(conjunction) == 1
        and issuer != previous_issuer
    ):
        return start + cut, f"the conjunction {conjunction!r} may start the issuer"
    return start + cut, None


def document_number_mentions(text: str) -> list[NumberMention]:
    """Every 文号 in ``text``, delimited as the module notes describe."""

    folded = text.translate(_HALF_WIDTH)  # one character for one: positions hold
    mentions: list[NumberMention] = []
    floor = 0
    previous_issuer: str | None = None
    for body in _MENTION_BODY.finditer(folded):
        kind = body.lastgroup or "bracket"
        if kind == "standard":
            start, end = body.span()
            raw = text[start:end]
            has_edge = _clean_edge(folded, start, floor)
            mentions.append(
                NumberMention(
                    start,
                    end,
                    raw,
                    "",
                    "exact" if has_edge else "ambiguous",
                    normalize_document_number(raw) if has_edge else None,
                    (None if has_edge else "the character before the standard may belong to it"),
                )
            )
            floor = end
            previous_issuer = None
            continue
        issuer_end = body.start()
        if kind == "bracket":
            gap = 0
            while issuer_end > floor and gap < 2 and folded[issuer_end - 1] in _GAP:
                issuer_end -= 1
                gap += 1
        start, reason = _issuer_bounds(folded, issuer_end, floor, kind, previous_issuer)
        issuer = folded[start:issuer_end]
        raw = text[start : body.end()]
        tail = folded[issuer_end : body.end()]
        mentions.append(
            NumberMention(
                start=start,
                end=body.end(),
                raw=raw,
                issuer=text[start:issuer_end],
                status="ambiguous" if reason else "exact",
                key=None if reason else normalize_document_number(issuer + tail),
                reason=reason,
            )
        )
        floor = body.end()
        previous_issuer = None if reason else issuer
    return mentions


def _number(record: PolicyRecord) -> str | None:
    return document_number_key(record.value("document_number"))


def _raw_number(record: PolicyRecord) -> str | None:
    value = record.value("document_number")
    return value if isinstance(value, str) else None


def _region(record: PolicyRecord) -> str | None:
    value = record.value("jurisdiction")
    return value if isinstance(value, str) else None


def compatible(left: PolicyRecord, right: PolicyRecord) -> bool:
    """``left`` and ``right`` may be the same policy (no identity field disagrees)."""

    numbers = (_number(left), _number(right))
    if None not in numbers and numbers[0] != numbers[1]:
        return False
    regions = (_region(left), _region(right))
    return None in regions or regions[0] == regions[1]


@dataclass
class Identity:
    """Records that may be one policy, and the fields that identify it."""

    records: list[PolicyRecord] = field(default_factory=list)

    @property
    def number(self) -> str | None:
        """The 文号 as first written by a member (for display and queries)."""

        return next((n for record in self.records if (n := _raw_number(record))), None)

    @property
    def number_key(self) -> str | None:
        return document_number_key(self.number)

    @property
    def jurisdiction(self) -> str | None:
        return next((r for record in self.records if (r := _region(record))), None)

    def label(self) -> str:
        parts = [part for part in (self.jurisdiction, self.number) if part]
        return "、".join(parts) if parts else "无文号、无地区"

    def matches(self, *, number: str | None, jurisdiction: str | None) -> bool:
        key = document_number_key(number)
        if key is not None and self.number_key is not None and self.number_key != key:
            return False
        if key is not None and self.number_key is None:
            return False
        return jurisdiction is None or self.jurisdiction in {None, jurisdiction}


def cluster(records: list[PolicyRecord]) -> tuple[list[Identity], list[PolicyRecord]]:
    """Identities of same-titled ``records`` and the records that fit more than one."""

    keyed = [record for record in records if _number(record) or _region(record)]
    bare = [record for record in records if not (_number(record) or _region(record))]
    identities: list[Identity] = []
    for record in keyed:
        for identity in identities:
            if all(compatible(record, member) for member in identity.records):
                identity.records.append(record)
                break
        else:
            identities.append(Identity([record]))
    if len(identities) <= 1:
        if bare:
            if not identities:
                identities.append(Identity())
            identities[0].records.extend(bare)
        return identities, []
    return identities, bare

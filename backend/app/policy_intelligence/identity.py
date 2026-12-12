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

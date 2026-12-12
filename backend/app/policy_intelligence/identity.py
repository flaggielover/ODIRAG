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
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.policy_intelligence.models import PolicyRecord

NATIONAL = "全国"


def _number(record: PolicyRecord) -> str | None:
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
        return next((n for record in self.records if (n := _number(record))), None)

    @property
    def jurisdiction(self) -> str | None:
        return next((r for record in self.records if (r := _region(record))), None)

    def label(self) -> str:
        parts = [part for part in (self.jurisdiction, self.number) if part]
        return "、".join(parts) if parts else "无文号、无地区"

    def matches(self, *, number: str | None, jurisdiction: str | None) -> bool:
        if number is not None and self.number is not None and self.number != number:
            return False
        if number is not None and self.number is None:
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

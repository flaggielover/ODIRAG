"""Recognize contradictions between an issued heading and its catalogue number."""

import re
from typing import NamedTuple

from app.policy_intelligence.identity import document_number_key, document_number_mentions

_QUOTED = re.compile(r"《([^《》]+)》")
_REFERENCE = re.compile(r"^(?:关于|依据|根据|参照|按照|依照|调整|修订|修改|更正|废止|印发|转发)")
_ISSUANCE = re.compile(r"[一-鿿]{0,40}关于印发《[^《》]+》的通知")
_YEAR_NUMBER = re.compile(r"([一-鿿]{1,24})〔([0-9]{4})〕第?([0-9]+)号文?")
_LABEL = re.compile(r"^(?:发文字号|文号):")
_MULTIPLE = re.compile(r"[、,;；]")
_ORDINAL = re.compile(r"(?<=[〕\]】)）］﹞])[ 　]*第(?=[ 　]*[0-9０-９])")
_AGENCY = re.compile(r"(?:政府|委员会|办公室|部门|厅|局|委|署|部)$")


class _Issued(NamedTuple):
    issuer: str
    year: str
    serial: str


def _parse(key: str) -> _Issued | None:
    if not (match := _YEAR_NUMBER.fullmatch(_LABEL.sub("", key))):
        return None
    return _Issued(match[1], match[2], match[3].lstrip("0") or "0")


def _different(heading: _Issued, entry: _Issued | None) -> bool:
    if entry is None:
        return False
    if (heading.year, heading.serial) != (entry.year, entry.serial):
        return True
    # A long agency name and a short issuer code need an external alias
    # directory. Uncertainty is never evidence for a positive match.
    a, b = heading.issuer, entry.issuer
    if a == b or a.endswith(b) or b.endswith(a):
        return False
    return not (_AGENCY.search(a) or _AGENCY.search(b))


def _standalone(name: str) -> bool:
    if _ISSUANCE.fullmatch(name):
        return True
    if quoted := _QUOTED.fullmatch(name):
        name = quoted[1].strip()
    return bool(name and "《" not in name and "》" not in name and not _REFERENCE.match(name))


def _heading(title: str) -> _Issued | None:
    # Preserve the raw title elsewhere. Only the veto reader accepts 第.
    title = _ORDINAL.sub("", title)
    refs = document_number_mentions(title)
    if len(refs) != 1 or not refs[0].key:
        return None
    ref = refs[0]
    before, after = title[: ref.start].strip(), title[ref.end :].strip()
    if not before:
        return _parse(refs[0].key) if _QUOTED.fullmatch(after) and _standalone(after) else None
    if (before[-1], after) not in (("（", "）"), ("(", ")")):
        return None
    return _parse(refs[0].key) if _standalone(before[:-1].strip()) else None


def conflicting_heading_number(title: str, document_number: object) -> bool:
    """Only contradict a single issued heading when all catalogue numbers disagree.

    A partial identifier, an unknown joint issuer, an order without a year
    or a citation in running text cannot establish a contradiction. The
    comparison is for vetoes only. It never joins two records or supplies a
    missing number to a query.
    """
    key = document_number_key(document_number)
    if not key or not title or "号" not in title:
        return False
    heading = _heading(title)
    return heading is not None and all(
        _different(heading, _parse(item)) for item in _MULTIPLE.split(key)
    )

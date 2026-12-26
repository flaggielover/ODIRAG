"""Recognize contradictions between an issued heading and its catalogue number."""

import re

from app.policy_intelligence.identity import document_number_key, document_number_mentions

_QUOTED = re.compile(r"《([^《》]+)》")
_REFERENCE = re.compile(r"^(?:关于|依据|根据|参照|按照|依照|调整|修订|修改|更正|废止|印发|转发)")


def _standalone(name: str) -> bool:
    if quoted := _QUOTED.fullmatch(name):
        name = quoted[1].strip()
    return bool(name and "《" not in name and "》" not in name and not _REFERENCE.match(name))


def conflicting_heading_number(title: str, document_number: object) -> bool:
    """Only inspect title-level annotations, never numbers in the body.

    False does not certify identity. Number-only attribution still requires
    the original metadata; a heading cannot supply a missing document number.
    """
    key = document_number_key(document_number)
    if not key or not title or not any(token in title for token in ("号", "/", "／")):
        return False
    refs = document_number_mentions(title)
    if len(refs) != 1 or not refs[0].key or refs[0].key == key:
        return False
    # Normalization retains spaces only for interrupted digit runs.
    if " " in refs[0].key or " " in key:
        return False
    ref = refs[0]
    before, after = title[: ref.start].strip(), title[ref.end :].strip()
    if not before:
        return bool(_QUOTED.fullmatch(after) and _standalone(after))
    if (before[-1], after) not in (("（", "）"), ("(", ")")):
        return False
    return _standalone(before[:-1].strip())

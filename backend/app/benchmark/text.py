"""Text normalisation and similarity shared by the checks and the splitter."""

from __future__ import annotations

import re

_CJK = f"{chr(0x4E00)}-{chr(0x9FFF)}"
_NORMALIZE = re.compile(f"[a-z0-9{_CJK}]+")
# Innermost book-title brackets; applied repeatedly so nested titles collapse.
_TITLE = re.compile(f"{chr(0x300A)}[^{chr(0x300A)}{chr(0x300B)}]*{chr(0x300B)}")
_DOC_NUMBER = re.compile(f"{chr(0x3014)}[^{chr(0x3015)}]*{chr(0x3015)}")  # tortoise brackets
_DIGITS = re.compile(r"\d+(?:\.\d+)?")


def normalize(text: str) -> str:
    return "".join(_NORMALIZE.findall(text.lower()))


def question_skeleton(question: str) -> str:
    """Question with titles, document numbers and digits masked.

    Two questions with the same skeleton were produced by the same template;
    this is how template families are recovered for legacy data that did not
    record them.
    """

    masked = question
    while True:
        collapsed = _TITLE.sub("<T>", masked)
        if collapsed == masked:
            break
        masked = collapsed
    masked = _DOC_NUMBER.sub("<N>", masked)
    masked = _DIGITS.sub("<D>", masked)
    return re.sub(r"\s+", " ", masked).strip()


def shingles(text: str, size: int = 3) -> set[str]:
    normalized = normalize(text)
    if len(normalized) <= size:
        return {normalized} if normalized else set()
    return {normalized[index : index + size] for index in range(len(normalized) - size + 1)}


def jaccard(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 1.0
    return len(left & right) / len(left | right)

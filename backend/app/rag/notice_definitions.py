"""Read ordered declarations in one notice. No query or answer aliases."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

QUOTED = r'《[^《》\n]+》|“[^“”\n]+”|"[^"\n]+"'
# Retain the distinction between a formal title and ordinary quotation.
_QUOTES = str.maketrans("「」『』‘’〈〉", "“”“”“”“”")
# The distributive operator and the naming verb are independent. A list
# without an explicit order is evidence of association only.
_DECLARATION = re.compile(
    r"[（(](?P<marker>(?:以下|下文|文中)?(?:分别|依次|按顺序|按序)?"
    r"(?:简|下|统|合)?称(?:为)?)[：:]?(?P<names>[^（）()。！？]{1,512})[）)]"
)
_ORDER = re.compile(r"分别|依次|按顺序|按序")
_JOIN = r"(?:[、，,；;]|以及|和|与|及)"
_PREVIOUS = re.compile(rf"(?P<title>{QUOTED}|\w{{2,80}})(?:{_JOIN})?$")
_LABEL = re.compile(rf"{QUOTED}|\w+")
_SEPARATOR = re.compile(_JOIN)
_BREAK = re.compile(r"[。！？]")


@dataclass(frozen=True)
class Definition:
    start: int
    end: int
    titles: str
    sources: tuple[str, ...]
    labels: tuple[str, ...]
    ordered: bool


def normalized(text: str) -> str:
    return re.sub(r"[ \t\r]+", "", text.translate(_QUOTES))


def unquote(name: str) -> str:
    return name.strip('《》“”"')


def _sources(text: str) -> tuple[int, tuple[str, ...]]:
    end = len(text)
    names: list[str] = []
    while end and (match := _PREVIOUS.search(text, max(0, end - 514), end)):
        if (
            names
            and unquote(match["title"]) == match["title"]
            and (match["title"] == match[0] or unquote(names[0]) != names[0])
        ):
            break
        names.append(match["title"])
        end = match.start()
    return end, tuple(reversed(names))


def _labels(raw: str) -> tuple[tuple[str, ...], bool]:
    """Do not zip a partially parsed list or discard duplicate entries."""
    names: list[str] = []
    pos = 0
    while token := _LABEL.match(raw, pos):
        names.append(unquote(token[0]))
        pos = token.end()
        if link := _SEPARATOR.match(raw, pos):
            pos = link.end()
            if pos == len(raw):
                return tuple(names), False
    return tuple(names), pos == len(raw)


def definitions(text: str) -> Iterator[Definition]:
    # Ignore line wrapping only for the declaration grammar. Preserve
    # exact offsets and sentence boundaries for the actual assertions.
    if "称" not in text:
        return
    positions = [i for i, char in enumerate(text) if char != "\n"]
    compact = text.replace("\n", "")
    for match in _DECLARATION.finditer(compact):
        start, sources = _sources(compact[: match.start()])
        if not sources:
            continue
        ordered = bool(_ORDER.search(match["marker"]))
        raw = match["names"]
        if ordered and not re.search(QUOTED, raw):
            raw = _SEPARATOR.sub("、", raw)
        labels, complete = _labels(raw)
        yield Definition(
            positions[start],
            positions[match.end() - 1] + 1,
            compact[start : match.start()],
            sources,
            labels,
            (len(sources) == 1 or ordered) and complete,
        )


@dataclass
class Continuation:
    """Only a contiguous, unfinished declaration can straddle a chunk boundary."""

    index: int | None = None
    tail: str = ""

    def join(self, text: str, index: int | None) -> tuple[str, int]:
        contiguous = self.index is not None and index == self.index + 1
        prefix = self.tail if contiguous else ""
        combined = prefix + text
        self.index = index
        self.tail = _BREAK.split(combined[-1024:])[-1]
        return combined, len(prefix)

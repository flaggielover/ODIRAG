"""Resolve publication windows against titles and their quoted references at index time."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.bm25.index import BM25Document

_GENERIC_NAME = re.compile(
    r"(?:暂行|管理|实施|试行|工作|有关)*(?:办法|细则|通知|公告|文件|方案|规定|意见|决定|条例|政策)"
)
_EDITION = re.compile(r"[（(](?:试行|暂行|修订)[）)]$")


def _full_names(title: str) -> set[str]:
    """Conservative recall keys, never policy identity or answer evidence."""
    text = "".join(title.split()).casefold()
    forms = {text.strip("《》"), *re.findall(r"《([^《》]+)》", text)}
    forms.update({_EDITION.sub("", key) for key in forms})
    return forms


def _instrument_names(title: str) -> set[str]:
    forms = _full_names(title)
    # A distinctive local name can be used without its administrative prefix.
    # Retain the complete name too. Do not match arbitrary short substrings.
    local = {re.sub(r"^[一-鿿]{1,6}?[省市县区]", "", key) for key in forms}
    forms.update(key for key in local if len(key) >= 6)
    return {key for key in forms if len(key) >= 3 and not _GENERIC_NAME.fullmatch(key)}


class PublicationIndex:
    def __init__(self) -> None:
        self._by_prefix: dict[str, dict[str, set[str]]] = {}
        self._references: dict[str, set[str]] = {}
        self._publications: dict[str, tuple[str, set[str]]] = {}

    def add(self, document: BM25Document) -> None:
        key = document.document_id
        title = document.title or ""
        if key not in self._publications:
            when = str(document.metadata.get("publish_date") or "")
            self._publications[key] = when, _full_names(title)
            for name in _instrument_names(title):
                self._by_prefix.setdefault(name[:2], {}).setdefault(name, set()).add(key)
        for text in (title, document.content):
            for reference in re.findall(r"《([^《》]+)》", text):
                name = "".join(reference.split()).casefold()
                if name != "".join(title.split()).strip("《》").casefold():
                    self._references.setdefault(name, set()).add(key)

    def _matching_names(self, query: str) -> dict[str, set[str]]:
        text = "".join(query.split()).casefold()
        return {
            name: ids
            for prefix in {text[i : i + 2] for i in range(len(text) - 1)}
            for name, ids in self._by_prefix.get(prefix, {}).items()
            if name in text
        }

    @staticmethod
    def _specific(matches: dict[str, set[str]]) -> set[str]:
        # A regional name takes precedence over the shorter shared alias.
        if not matches:
            return set()
        longest = max(matches, key=len)
        return matches[longest] if all(name in longest for name in matches) else set()

    def unique(self, query: str) -> bool:
        return len(self._specific(self._matching_names(query))) == 1

    def scope(self, query: str, bounds: dict[str, str]) -> frozenset[str] | None:
        """None means no binding, empty means use the ordinary publication filter."""
        names_found = self._matching_names(query)
        matches = self._specific(names_found)
        if not matches:
            return None
        start = bounds.get("publish_date_gte", "")
        end = bounds.get("publish_date_lte", "9999-12-31")
        selected = set()
        selected_names: set[str] = set()
        for key in matches:
            when, names = self._publications[key]
            if when and start <= when <= end:
                selected.add(key)
                selected_names.update(names)
        # An unambiguous instrument may also have unquoted follow-ups.
        # Keep the original unrestricted recall when no sibling can leak in.
        if (
            len(matches) == 1
            and all(ids == matches for ids in names_found.values())
            and (selected or not self._publications[next(iter(matches))][0])
        ):
            return None
        # Read each reference posting once, even for repeated editions.
        related = {
            key
            for name in selected_names
            for key in self._references.get(name, ())
            if self._publications[key][0] >= start or not self._publications[key][0]
        }
        if related - selected:
            return frozenset(selected | related)
        return frozenset()

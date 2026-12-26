"""Bind publication dates to the published instruments, not to files citing them."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.policy_intelligence.identity import (
    document_number_key,
    document_number_mentions,
    normalize_document_number,
)

if TYPE_CHECKING:
    from app.bm25.index import BM25Document

_GENERIC_NAME = re.compile(
    r"(?:暂行|管理|实施|试行|工作|有关)*(?:办法|细则|通知|公告|文件|方案|规定|意见|决定|条例|政策)"
)
_EDITION = re.compile(r"[（(](?:20\d{2}年)?(?:试行|暂行|修订)[）)]$")
_ISSUANCE = re.compile(r"(?:印发|颁发|颁布|发布|公布|下发)《([^《》]+)》")
_QUOTED = re.compile(r"《([^《》]+)》")
_REGION = re.compile(r"(?<!各)[省市县区]$")
_NUMBERED = re.compile(r"^《([^《》]+)》[（(]?[一-鿿]{1,12}[〔【]\d{4}[〕】]\d+号[）)]?$")
_PUBLICATION_PREFIX = re.compile(r"20\d{2}\s*年?\s*(?:之前|以前|之后|以后)\s*发布的")
_NAMED = re.compile(
    r"发布的(?!各|全省|全市|全国)[一-鿿]{1,6}[省市县区][一-鿿]{2,32}(?:办法|细则|条例|规定)"
)


def _numbers(text: str) -> set[str]:
    if "号" not in text and "/" not in text and "／" not in text:
        return set()
    return {m.key for m in document_number_mentions(text) if m.key}


def _without_number(title: str, number: str) -> str:
    # Only strip the document's own metadata, never a cited number in the middle.
    header = normalize_document_number(title)
    return header.removeprefix(number).removesuffix(f"({number})")


def _compact(text: str) -> str:
    return "".join(text.split()).casefold()


def _full_names(title: str) -> set[str]:
    text = _compact(title)
    # A decision amending 《X》 is not a newly published copy of X.
    # The exception is the issuing wrapper, e.g. 关于印发《X》的通知.
    names = {text, *_ISSUANCE.findall(text), *_NUMBERED.findall(text)}
    names.update({_EDITION.sub("", key) for key in names})
    names.update({key[1:-1] for key in names if _QUOTED.fullmatch(key)})
    names.update({_EDITION.sub("", key) for key in names})
    return {key for key in names if len(key) >= 3 and not _GENERIC_NAME.fullmatch(key)}


def _aliases(names: set[str]) -> set[str]:
    local = {re.sub(r"^[一-鿿]{1,6}?[省市县区]", "", key) for key in names}
    return names | {key for key in local if len(key) >= 6 and not _GENERIC_NAME.fullmatch(key)}


@dataclass(frozen=True, slots=True)
class PublicationScope:
    # An empty set of originals is a real constraint, distinct from no scope.
    originals: frozenset[str]
    references: frozenset[str] = frozenset()


class PublicationIndex:
    def __init__(self, documents: list[BM25Document] | None = None) -> None:
        self._by_name: dict[str, set[str]] = {}
        self._by_number: dict[str, set[str]] = {}
        self._lengths: dict[str, set[int]] = {}
        self._references: dict[str, set[str]] = {}
        self._publications: dict[str, tuple[str, set[str]]] = {}
        if documents:
            for document in documents:
                self._register(document)
            # Resolve references after registration so order cannot affect recall.
            for document in documents:
                self._link(document)

    def _register(self, document: BM25Document) -> None:
        key = document.document_id
        if key in self._publications:
            return
        title = document.title or ""
        names = _full_names(title)
        number = document_number_key(document.metadata.get("document_number"))
        if number:
            self._by_number.setdefault(number, set()).add(key)
            if "号" in title or "/" in title or "／" in title:
                names.update(_full_names(_without_number(title, number)))
        city = _compact(str(document.metadata.get("city") or ""))
        for name in _aliases(names):
            self._owners(name).add(key)
            if city and name in names and not name.startswith(city):
                self._owners(city + name).add(key)
                self._owners(f"{city}《{name}》").add(key)
        when = str(document.metadata.get("publish_date") or "")
        self._publications[key] = when, names | ({number} if number else set())

    def _owners(self, name: str) -> set[str]:
        self._lengths.setdefault(name[:3], set()).add(len(name))
        return self._by_name.setdefault(name, set())

    def _matching_names(self, text: str) -> set[str]:
        # Prefix and length lookup avoids comparing every title with every chunk.
        return {
            name
            for i in range(len(text) - 2)
            for length in self._lengths.get(text[i : i + 3], ())
            if (name := text[i : i + length]) in self._by_name
        }

    def _link(self, document: BM25Document) -> None:
        key = document.document_id
        own = self._publications[key][1]
        for text in (document.title or "", document.content):
            compact = _compact(text)
            # A quoted title can be known only by reference. Remember the
            # empty owner set so that a shorter regional alias cannot win.
            for quoted in _QUOTED.findall(compact):
                if len(quoted) >= 6 and not _GENERIC_NAME.fullmatch(quoted):
                    self._owners(quoted)
            for name in (self._matching_names(compact) | _numbers(text)) - own:
                self._references.setdefault(name, set()).add(key)

    def _specific(self, query: str) -> set[str] | None:
        text = _compact(query)
        matches = self._matching_names(text)
        if not matches:
            # An explicit title absent from the catalogue cannot be supplied
            # by an unrelated document that mentions it in running text.
            if _NAMED.search(text) or _QUOTED.search(text):
                return set()
            return None
        # A regional name takes precedence over the shorter shared alias.
        longest = max(matches, key=len)
        if not all(name in longest for name in matches):
            return None
        if _REGION.search(text.partition(longest)[0]):
            return set()
        return self._by_name[longest]

    def unique(self, query: str) -> bool:
        return len(self._specific(query) or ()) == 1

    def scope(self, query: str, bounds: dict[str, str]) -> PublicationScope | None:
        matches = self._specific(query)
        # Keep issuer boundaries when a number follows the publication clause.
        numbers = _numbers(_PUBLICATION_PREFIX.sub("，", query))
        if len(numbers) == 1:
            numbered = self._by_number.get(next(iter(numbers)), set())
            matches = numbered if matches is None else matches & numbered
        if matches is None:
            return None
        start = bounds.get("publish_date_gte", "")
        end = bounds.get("publish_date_lte", "9999-12-31")
        selected: set[str] = set()
        names: set[str] = set()
        for key in matches:
            when, owned = self._publications[key]
            if when and start <= when <= end:
                selected.add(key)
                names.update(owned)
        references = {
            key for name in names for key in self._references.get(name, ()) if key not in selected
        }
        return PublicationScope(frozenset(selected), frozenset(references))

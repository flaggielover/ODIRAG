from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import InitVar, dataclass, field
from datetime import date
from typing import Any


class _ChannelScope:
    """Local dispatch constraints are not part of the public analysis dataclass."""

    _publication_ids: frozenset[str]


@dataclass(frozen=True)
class RetrievalQueryAnalysis(_ChannelScope):
    original_query: str
    normalized_query: str
    terms: tuple[str, ...]
    inferred_filters: dict[str, Any] = field(default_factory=dict)
    applied_filters: dict[str, Any] = field(default_factory=dict)
    scope: InitVar[frozenset[str]] = frozenset()

    def __post_init__(self, scope: frozenset[str]) -> None:
        object.__setattr__(self, "_publication_ids", scope)

    def channel_filters(self) -> dict[str, Any]:
        if self._publication_ids:
            return {**self.applied_filters, "_publication_ids": self._publication_ids}
        return self.applied_filters


class RetrievalQueryAnalyzer:
    # Only interpret the additional 年 form as a metadata bound when the
    # question qualifies publication, not application or effective dates.
    _publication_year = re.compile(
        r"(?<![\d.])(20\d{2})\s*年(?=\s*(?:之后|以后|之前|以前)\s*发布的)"
    )
    _after_year = re.compile(
        r"(?:(?:after|since|晚于)\s*(20\d{2})|(20\d{2})\s*(?:之后|以来|以后))",
        re.I,
    )
    _before_year = re.compile(
        r"(?:(?:before|截至|早于)\s*(20\d{2})|(20\d{2})\s*(?:之前|以前))",
        re.I,
    )
    # A date identifying a policy does not constrain its later notices.
    # Preserve explicit metadata supplied by the caller in analyze().
    _unsafe_window = re.compile(
        r"[〈〉]|"
        r"不|别列|排除|剔除|除了|以外|除去|无须|无需|"
        r"\b(?:not|except|exclude|repeal|effective)\b",
        re.I,
    )
    _temporal = re.compile(r"施行|生效|实施(?!细则)|有效|失效|废止|废除|延期|改期|撤销|推迟|暂缓")
    _listing = re.compile(r"有哪些|哪些文件|哪几份|清单|目录|列出|列举|各地|各省|各市|各县|多少份")
    _regions = (
        ("四川", "四川省"),
        ("北京", "北京"),
        ("上海", "上海"),
        ("广东", "广东"),
        ("浙江", "浙江"),
        ("江苏", "江苏"),
        ("sichuan", "四川省"),
        ("beijing", "北京"),
        ("shanghai", "上海"),
    )

    def __init__(
        self,
        mentions_title: Callable[[str], bool] | None = None,
        publication_scope: Callable[[str, dict[str, str]], frozenset[str] | None] | None = None,
    ) -> None:
        self._publication_scope = publication_scope
        self._mentions_title = mentions_title

    def analyze(
        self, query: str, explicit_filters: dict[str, Any] | None = None
    ) -> RetrievalQueryAnalysis:
        normalized = re.sub(r"\s+", " ", query).strip()
        if not normalized:
            raise ValueError("query must not be empty")
        supplied = explicit_filters or {}
        inferred, ids = self._publication_filters(normalized, supplied)
        self._infer_region(normalized, inferred)
        unknown = set(supplied) - _ALLOWED_FILTERS
        if unknown:
            raise ValueError(f"unsupported metadata filters: {sorted(unknown)}")
        applied = {**inferred, **supplied}
        terms = tuple(dict.fromkeys(_terms(normalized)))
        return RetrievalQueryAnalysis(query, normalized, terms, inferred, applied, ids)

    def _infer_region(self, query: str, filters: dict[str, Any]) -> None:
        lowered = query.lower()
        for alias, canonical in self._regions:
            if alias in lowered:
                filters["region"] = canonical
                break

    def _publication_filters(
        self, query: str, supplied: dict[str, Any]
    ) -> tuple[dict[str, str], frozenset[str]]:
        unquoted = re.sub(r"《[^《》]+》", " ", query)
        bounds = self._window(unquoted)
        if not bounds:
            return {}, frozenset()
        if self._listing.search(unquoted) and not self._temporal.search(unquoted):
            return bounds, frozenset()
        if len(bounds) == 1 and self._publication_scope:
            ids = self._publication_scope(query, bounds)
            if ids is not None:
                if ids and bounds.keys() & supplied.keys():
                    return {}, frozenset()
                return ({}, ids) if ids else (bounds, ids)
        if unquoted != query or self._temporal.search(query):
            return {}, frozenset()
        if len(bounds) == 1 and self._mentions_title and self._mentions_title(query):
            return {}, frozenset()
        return bounds, frozenset()

    def _window(self, query: str) -> dict[str, str]:
        if self._unsafe_window.search(query) or "《" in query or "》" in query:
            return {}
        text = self._publication_year.sub(r"\1", query)
        lower = self._after_year.findall(text)
        upper = self._before_year.findall(text)
        if len(lower) > 1 or len(upper) > 1:
            return {}
        start = int("".join(lower[0])) + 1 if lower else None
        end = int("".join(upper[0])) - 1 if upper else None
        # Only combine two bounds when the user explicitly limits one list.
        if start and end and (start > end or not re.search(r"[,，]\s*限\s*20\d{2}", text)):
            return {}
        return _bounds(start, end)


def _bounds(start: int | None, end: int | None) -> dict[str, str]:
    bounds = {}
    if start:
        bounds["publish_date_gte"] = date(start, 1, 1).isoformat()
    if end:
        bounds["publish_date_lte"] = date(end, 12, 31).isoformat()
    return bounds


def _terms(text: str) -> list[str]:
    return [term.lower() for term in re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", text)]


_ALLOWED_FILTERS = {
    "document_id",
    "source_id",
    "region",
    "city",
    "document_type",
    "issuing_authority",
    "publish_date_gte",
    "publish_date_lte",
    "document_version",
}

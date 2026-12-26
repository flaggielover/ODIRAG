from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import InitVar, dataclass, field
from datetime import date
from typing import Any

from app.bm25.publication import PublicationScope


class _ChannelScope:
    """Local dispatch constraints are not part of the public analysis dataclass."""

    _scope: PublicationScope | None


@dataclass(frozen=True)
class RetrievalQueryAnalysis(_ChannelScope):
    original_query: str
    normalized_query: str
    terms: tuple[str, ...]
    inferred_filters: dict[str, Any] = field(default_factory=dict)
    applied_filters: dict[str, Any] = field(default_factory=dict)
    scope: InitVar[PublicationScope | None] = None

    def __post_init__(self, scope: PublicationScope | None) -> None:
        object.__setattr__(self, "_scope", scope)

    def channel_filters(self) -> dict[str, Any]:
        if self._scope is None:
            return self.applied_filters
        candidates = self._scope.originals | self._scope.references
        return {**self.applied_filters, "_publication_ids": candidates}

    def can_cite(self, document_id: str) -> bool:
        return self._scope is None or document_id in self._scope.originals


class RetrievalQueryAnalyzer:
    # Only interpret the additional 年 form as a metadata bound when the
    # question qualifies publication, not application or effective dates.
    _publication_year = re.compile(
        r"(?<![\d.])(20\d{2})\s*年(?=\s*(?:之后|以后|之前|以前)\s*发布的)"
    )
    _nonpublication = re.compile(
        r"20\d{2}\s*(?:之前|以前|之后|以后)\s*(?:施行|生效|执行|实行|实施(?!细则)|适用|申请|申报)"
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
    # List verbs can also request substantive fields of the listed instruments.
    # Match the predicate across the whole question, excluding quoted titles.
    _field_request = re.compile(
        r"(?:执行|实行|适用)(?:日期|时间|期限|了|于)|(?:开始|正式|起)(?:执行|实行|适用)"
        r"|(?:何时|哪天|什么时候|哪一年)(?:起|开始)?(?:执行|实行|适用)"
        r"|截止|截至|(?:申请|申报)期限|(?:补[贴助]|资助)(?:金额|标准)|多少钱|多少万?元"
    )
    _listing = re.compile(r"有哪些|哪些文件|哪几份|清单|目录|列出|列举|多少份")
    _regional = re.compile(r"各地|各省|各市|各县")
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
        publication_scope: Callable[[str, dict[str, str]], PublicationScope | None] | None = None,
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
        inferred, scope = self._publication_filters(normalized, supplied)
        self._infer_region(normalized, inferred)
        unknown = set(supplied) - _ALLOWED_FILTERS
        if unknown:
            raise ValueError(f"unsupported metadata filters: {sorted(unknown)}")
        applied = {**inferred, **supplied}
        terms = tuple(dict.fromkeys(_terms(normalized)))
        return RetrievalQueryAnalysis(query, normalized, terms, inferred, applied, scope)

    def _infer_region(self, query: str, filters: dict[str, Any]) -> None:
        lowered = query.lower()
        for alias, canonical in self._regions:
            if alias in lowered:
                filters["region"] = canonical
                break

    def _publication_filters(
        self, query: str, supplied: dict[str, Any]
    ) -> tuple[dict[str, str], PublicationScope | None]:
        unquoted = re.sub(r"《[^《》]+》", " ", query)
        bounds = self._window(unquoted)
        if not bounds:
            return {}, None
        field = self._requests_field(unquoted)
        listing = not field and bool(self._listing.search(unquoted))
        if self._publication_scope:
            effective = {key: str(supplied.get(key, value)) for key, value in bounds.items()}
            scope = self._publication_scope(query, effective)
            if scope is not None:
                return self._scoped_filters(unquoted, scope, bounds, listing)
        if listing:
            return bounds, None
        if unquoted != query or self._temporal.search(query):
            return {}, None
        if len(bounds) == 1 and self._mentions_title and self._mentions_title(query):
            return {}, None
        return bounds, None

    def _requests_field(self, unquoted: str) -> bool:
        # A trailing source/format instruction must not change the search pool.
        return bool(self._temporal.search(unquoted) or self._field_request.search(unquoted))

    def _scoped_filters(
        self,
        unquoted: str,
        scope: PublicationScope,
        bounds: dict[str, str],
        listing: bool,
    ) -> tuple[dict[str, str], PublicationScope | None]:
        # The index checks the complete bounded heading against its catalogue.
        # If anything else remains, even a list verb can introduce a question.
        if len(bounds) == 2 and scope.references:
            return {}, scope
        if listing or (not scope.references and self._regional.search(unquoted)):
            return bounds, scope.for_listing()
        if len(bounds) == 2:
            return bounds, scope
        return {}, scope

    def _window(self, query: str) -> dict[str, str]:
        if self._unsafe_window.search(query) or self._nonpublication.search(query):
            return {}
        if "《" in query or "》" in query:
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

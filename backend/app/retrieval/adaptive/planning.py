"""Query planning: decomposition, query variants and gap-driven reformulation.

All rewrites are deterministic and conservative. Every sub-query keeps words
of the original query only (no invented entities), so a rewrite can narrow or
split the question but cannot change what is asked.
"""

from __future__ import annotations

import re

from app.retrieval.adaptive.profile import QueryIntent, QueryProfile

_QUESTION_SPLIT = re.compile(r"[？?；;]+")
_LEADING_CONNECTOR = re.compile(r"^(?:另外|此外|还有|以及|并且|同时|那么|那|再问一下)[，,、]?")
_COMPARISON = re.compile(
    r"^(?P<a>[一-鿿A-Za-z0-9《》〔〕]{2,30}?)(?:和|与|跟|同|及)"
    r"(?P<b>[一-鿿A-Za-z0-9《》〔〕]{2,30}?)(?:在|的|之间|两者|相比)"
    r"(?P<aspect>[^？?；;]{0,30}?)(?:有什么|有何|有哪些|是否有)?(?:区别|不同|差异|异同|变化)"
)
_LIST_SUBJECTS = re.compile(
    r"^(?P<items>[一-鿿]{2,12}?(?:(?:、|和|与|及|以及)[一-鿿]{2,12}?){1,4})"
    r"(?P<rest>(?:的|分别)[^？?；;]{2,40})"
)
_COMPARISON_TAIL = re.compile(
    r"(?:之间)?(?:有什么|有何|有哪些|是否有)?(?:区别|不同|差异|异同)[？?]?$"
)
# The topic of a question: its text up to the first predicate or interrogative.
_TOPIC = re.compile(
    r"^(?P<topic>[^，,？?]{4,40}?)"
    r"(?:从|自|于|何时|哪|什么|多少|是否|能否|可否|怎么|如何|吗|现在|目前|开始|起施行)"
)
_INTERROGATIVE = re.compile(
    r"请问|是什么|是多少|有哪些|有什么|分别是|分别|什么时候|什么|多少|怎么样|怎么|如何|"
    r"哪些|哪个|哪天|哪一天|哪年|是否|能否|可不可以|吗|呢|[？?。，,！!]"
)
SYNONYMS: tuple[tuple[str, str], ...] = (
    ("补贴", "补助"),
    ("补助", "补贴"),
    ("申报", "申请"),
    ("申请", "申报"),
    ("施行", "实施"),
    ("实施", "施行"),
    ("废止", "失效"),
    ("条件", "要求"),
)


def _bigrams(text: str) -> set[str]:
    return {text[index : index + 2] for index in range(len(text) - 1)}


def _clean(part: str) -> str:
    return _LEADING_CONNECTOR.sub("", part.strip(" ，,。"))


def decompose(query: str, profile: QueryProfile, *, max_subqueries: int = 4) -> list[str]:
    """Sub-queries for a complex question; the original query is always first."""

    parts: list[str] = []
    questions = [_clean(part) for part in _QUESTION_SPLIT.split(query) if len(part.strip()) >= 4]
    if len(questions) > 1:
        topic_match = _TOPIC.search(questions[0])
        topic = topic_match.group("topic") if topic_match else ""
        for index, question in enumerate(questions):
            if index and topic and not _bigrams(question) & _bigrams(topic):
                # Elliptical follow-up (能管多少年): carry the first question's topic.
                question = f"{topic}{question}"
            parts.append(question)
    if QueryIntent.COMPARISON in profile.intents:
        for question in questions or [query]:
            match = _COMPARISON.search(question)
            if match:
                aspect = match.group("aspect").strip("的在，, ") or ""
                parts.extend(
                    f"{match.group(side)}的{aspect}" if aspect else match.group(side)
                    for side in ("a", "b")
                )
    for question in questions or [query]:
        match = _LIST_SUBJECTS.search(question)
        if match and profile.has_entity_list:
            rest = _COMPARISON_TAIL.sub("", re.sub(r"^(?:的|分别)", "", match.group("rest")))
            rest = rest.replace("分别", "")
            items = re.split(r"、|以及|和|与|及", match.group("items"))
            parts.extend(f"{item}的{rest}" for item in items if len(item) >= 2)
    unique = [query]
    for part in parts:
        if part and part not in unique:
            unique.append(part)
    return unique[: max(1, max_subqueries)]


def keyword_form(query: str) -> str:
    """The query without interrogatives and punctuation (BM25-friendly)."""

    reduced = _INTERROGATIVE.sub(" ", query)
    return re.sub(r"\s+", " ", reduced).strip() or query


def query_variants(query: str, *, max_variants: int = 2) -> list[str]:
    """Up to ``max_variants`` rewrites: keyword form, then one synonym swap."""

    variants: list[str] = []
    keywords = keyword_form(query)
    if keywords != query:
        variants.append(keywords)
    for source, target in SYNONYMS:
        if source in keywords and target not in keywords:
            variants.append(keywords.replace(source, target, 1))
            break
    unique = [variant for variant in dict.fromkeys(variants) if variant != query]
    return unique[: max(0, max_variants)]


def gap_query(query: str, missing_terms: list[str]) -> str | None:
    """A follow-up query for the terms the current evidence does not cover."""

    if not missing_terms:
        return None
    merged: list[str] = []
    for term in missing_terms:
        if merged and merged[-1][-1] == term[0]:
            merged[-1] += term[1:]
        else:
            merged.append(term)
    focus = " ".join(merged)
    return f"{focus} {keyword_form(query)}".strip()

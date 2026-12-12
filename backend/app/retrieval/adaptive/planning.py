"""Query planning: decomposition, query variants and gap-driven reformulation.

All rewrites are deterministic and conservative. Every sub-query keeps words
of the original query only (no invented entities), so a rewrite can narrow or
split the question but cannot change what is asked.

Topic inheritance (R8-02). A follow-up question is completed with the topic of
the question before it (as completed) only when it is a clear ellipsis: it opens
with a predicate, an interrogative or a bare pronoun (它/其, which is replaced)
and carries none of its own region, time, negation, comparison, identifier or
subject constraints. ``X呢`` follow-ups
whose ``X`` is a region or a time replace that slot of the first question. In
every other case the follow-up is kept as written (or dropped when it has no
content of its own), because the original query is always sub-query zero.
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
    r"(?:从|自|于|何时|哪|什么|多少|是否|能否|可否|怎么|如何|吗|现在|目前|开始|起施行|"
    r"分成|分为|包括|包含|由|是|需要|应当)"
)
_INTERROGATIVE = re.compile(
    r"请问|是什么|是多少|有哪些|有什么|分别是|分别|什么时候|什么|多少|怎么样|怎么|如何|"
    r"哪些|哪个|哪天|哪一天|哪年|是否|能否|可不可以|吗|呢|[？?。，,！!]"
)
# Constraints a follow-up can carry on its own; any of them blocks inheritance.
_PROVINCES = (
    "北京|天津|上海|重庆|河北|山西|辽宁|吉林|黑龙江|江苏|浙江|安徽|福建|江西|山东|河南|"
    "湖北|湖南|广东|海南|四川|贵州|云南|陕西|甘肃|青海|台湾|内蒙古|广西|西藏|宁夏|新疆|"
    "香港|澳门"
)
_REGION = re.compile(
    rf"(?:{_PROVINCES})(?:省|市|自治区)?|[一-鿿]{{2,4}}?(?:省|市|自治州|州|区|县)(?![场级民])"
)
_TIME = re.compile(
    r"\d{4}\s*年(?:度)?|\d{1,2}\s*月|(?:今|去|明|前|后)年|(?:本|上|下)(?:年度|季度|月)"
)
_NEGATION = re.compile(r"不|非|未|无|没有|除外|除了|例外")
_COMPARE = re.compile(r"相比|比较|对比|区别|不同|差异|异同|和|与|跟|同|还是|或者")
_IDENTIFIER = re.compile(r"〔\d{4}〕|\d+\s*号|第[一二三四五六七八九十百\d]+条")
_SUBJECT = re.compile(
    r"^[一-鿿]{0,8}?(?:企业|单位|个人|人员|人才|机构|学校|医院|公司|项目|产品|办法|"
    r"通知|规定|意见|细则|政策|补贴|补助|资金)"
)
# Openings of a subject-less follow-up: it continues the previous question.
_ELLIPSIS_OPENING = re.compile(
    r"^(?:能|可|可以|是否|有效期|期限|多久|多长|什么时候|何时|从|自|哪|几|需要|需|要|"
    r"怎么|如何|怎样|有没有|有哪些|有什么|多少|是|申请|申报|办理|适用|还|标准|条件|"
    r"材料|流程|截止|到期|最高|最多|最低|依据|根据|按照|由|谁)"
)
_PRONOUN = re.compile(r"^(?:它们|它|其)(?=[一-鿿])")
_SLOT_FOLLOW_UP = re.compile(r"^(?P<slot>[^，,]{1,12}?)(?:的情况|的话|又)?呢$")


def constraints(text: str) -> frozenset[str]:
    """Kinds of constraint ``text`` states on its own (region, time, negation, ...)."""

    kinds = {
        name
        for name, pattern in (
            ("region", _REGION),
            ("time", _TIME),
            ("negation", _NEGATION),
            ("comparison", _COMPARE),
            ("identifier", _IDENTIFIER),
        )
        if pattern.search(text)
    }
    if _SUBJECT.search(text) and not _ELLIPSIS_OPENING.match(text):
        kinds.add("subject")
    return frozenset(kinds)


def _slot_kind(text: str) -> tuple[str, re.Pattern[str]] | None:
    for name, pattern in (("time", _TIME), ("region", _REGION)):
        if pattern.fullmatch(text):
            return name, pattern
    return None


def complete_follow_up(first: str, follow_up: str) -> tuple[str | None, str]:
    """The follow-up as a stand-alone sub-query, and how it was obtained.

    Returns ``(sub_query, mode)`` where mode is ``inherited`` (topic of
    ``first`` prepended), ``slot_substituted`` (``X呢`` with X replacing the
    same kind of slot in ``first``), ``kept`` (follow-up as written) or
    ``dropped`` (no content of its own; the original query covers it).
    """

    slot_match = _SLOT_FOLLOW_UP.match(follow_up)
    if slot_match:
        slot = slot_match.group("slot")
        kind = _slot_kind(slot)
        if kind is not None:
            found = kind[1].findall(first)
            if len(found) == 1:
                return first.replace(found[0], slot, 1), "slot_substituted"
        return None, "dropped"
    if not _bigrams(keyword_form(follow_up)) - {" "}:
        return None, "dropped"
    bare = _PRONOUN.sub("", follow_up)
    topic_match = _TOPIC.search(first)
    topic = topic_match.group("topic").rstrip("是的为在") if topic_match else ""
    if (
        topic
        and not _bigrams(bare) & _bigrams(topic)
        and not constraints(bare)
        and (bare != follow_up or _ELLIPSIS_OPENING.match(bare))
    ):
        return f"{topic}{bare}", "inherited"
    return follow_up, "kept"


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
    questions = [_clean(part) for part in _QUESTION_SPLIT.split(query)]
    questions = [question for question in questions if len(question) >= 2]
    if questions and len(questions[0]) < 4:
        questions = []
    if len(questions) > 1:
        parts.append(questions[0])
        previous = questions[0]
        for question in questions[1:]:
            completed, _mode = complete_follow_up(previous, question)
            if completed:
                parts.append(completed)
                previous = completed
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

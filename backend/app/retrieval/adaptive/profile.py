"""Query profiling: intent and complexity from deterministic surface cues.

The profile is cheap (regular expressions, no model) and fully explainable:
every intent and the complexity score list the cues that produced them. It is
a routing signal for adaptive retrieval, not a classifier whose accuracy has
been established; docs/research/phase4 reports how often each intent fired on
the candidate set.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class QueryIntent(StrEnum):
    FACT_LOOKUP = "fact_lookup"
    COMPARISON = "comparison"
    TEMPORAL = "temporal"
    CONDITION = "condition"
    ENUMERATION = "enumeration"
    SUBJECT = "subject"
    EXCEPTION = "exception"
    MULTI_PART = "multi_part"


_CUES: tuple[tuple[QueryIntent, re.Pattern[str]], ...] = (
    (
        QueryIntent.COMPARISON,
        re.compile(r"比较|对比|区别|不同|差异|相比|异同|哪个更|哪一个更|分别"),
    ),
    (
        QueryIntent.TEMPORAL,
        re.compile(
            r"何时|什么时候|哪天|哪一天|哪年|起施行|开始实施|生效|有效期|截止|期限|废止|失效|"
            r"现行|还(?:有效|继续|能用|适用)|最新|新版|旧版|(?:19|20)\d{2}年"
        ),
    ),
    (
        QueryIntent.CONDITION,
        re.compile(r"条件|需要满足|要求|资格|才能|能否|是否可以|可不可以|符合"),
    ),
    (QueryIntent.ENUMERATION, re.compile(r"哪些|包括|列举|有几|几类|几种|几项")),
    (QueryIntent.SUBJECT, re.compile(r"哪个部门|哪个单位|哪家|由谁|谁来|谁负责|主体|牵头")),
    (QueryIntent.EXCEPTION, re.compile(r"除外|例外|不适用|不包括|排除")),
)
_QUESTION_SPLIT = re.compile(r"[？?；;]+")
_IDENTIFIER = re.compile(r"〔\d{4}〕\d+号|\[\d{4}\]\d+号|《[^》]{2,60}》|[A-Za-z]{2,}\d*|\d{3,}")
_ENTITY_LIST = re.compile(r"[一-鿿]{2,12}(?:、|和|与|及|以及)[一-鿿]{2,12}")


@dataclass(frozen=True, slots=True)
class QueryProfile:
    query: str
    intents: tuple[QueryIntent, ...]
    question_count: int
    identifiers: tuple[str, ...]
    has_entity_list: bool
    complexity: float
    cues: tuple[str, ...]

    @property
    def primary(self) -> QueryIntent:
        return self.intents[0]

    @property
    def is_complex(self) -> bool:
        return self.complexity >= 0.5


class QueryProfiler:
    name = "rule-profile-v1"

    def profile(self, query: str) -> QueryProfile:
        text = query.strip()
        questions = [part for part in _QUESTION_SPLIT.split(text) if len(part.strip()) >= 4]
        question_count = max(1, len(questions))
        intents: list[QueryIntent] = []
        cues: list[str] = []
        for intent, pattern in _CUES:
            match = pattern.search(text)
            if match:
                intents.append(intent)
                cues.append(f"{intent.value}:{match.group(0)}")
        if question_count > 1:
            intents.insert(0, QueryIntent.MULTI_PART)
            cues.append(f"multi_part:{question_count}_questions")
        if not intents:
            intents.append(QueryIntent.FACT_LOOKUP)
        identifiers = tuple(match.group(0) for match in _IDENTIFIER.finditer(text))
        has_entity_list = bool(_ENTITY_LIST.search(text))
        complexity = min(
            1.0,
            0.1 * min(len(text) / 20, 3)
            + 0.3 * (question_count - 1)
            + (0.3 if QueryIntent.COMPARISON in intents else 0.0)
            + (0.15 if has_entity_list else 0.0)
            + 0.05 * max(0, len(intents) - 1),
        )
        return QueryProfile(
            text,
            tuple(intents),
            question_count,
            identifiers,
            has_entity_list,
            round(complexity, 3),
            tuple(cues),
        )

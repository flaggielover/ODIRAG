"""Bind an explicit list of subjects to separate evidence pools before scoring."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from app.rag.policy_names import Identity, matches, mentions, normalize_owner
from app.rag.timing import (
    asks_effective_date,
    introductory_subject,
    policy_timing,
    timing_in_answer,
)
from app.retrieval import RetrievalHit

_TITLE = re.compile(r"《([^《》]+)》")
_COMPARE = re.compile(r"分别|各自|各为|比较|对比|差异|各是多少")
_SEPARATOR = re.compile(r"以及|[、，,与及和]")
_METRIC = re.compile(
    r"最高|补贴金额|金额|比例|占比|百分比|何时|什么时候|施行日期|生效日期|截止日期|上限"
)
_SCOPE = re.compile(
    r"适用于哪些对象|适用范围|支持对象|适用对象|申报对象|申请资格|申请条件|申报条件"
    r"|哪些(?:企业|机构|单位|人)可以(?:申请|申报)"
)
_RECIPIENT = re.compile(
    r"(?<!不)适用(?:于|范围|对象)|支持对象|申报对象|申请对象|申报条件|申请条件|面向|实施范围|用于规范"
    r"|(?:支持|鼓励|资助|补贴)[^。；\n]{1,40}(?:企业|单位|机构|个人|人员|组织)"
    r"|(?:企业|单位|机构|个人|人员|组织|申请人|申请者)[^。；\n]{0,24}(?:可以|可|有资格|能够)(?:申请|申报)"
    r"|(?:申请人|申报单位|申请企业)(?:须|应当|必须|应具备|应(?:同时)?(?:满足|符合))"
)
_EXCLUSION = re.compile(
    r"不适用|不得申请|不予支持|不包括|不含|不在此列|不属于|不能申请|禁止申报|不得申报"
)
_EXCEPTION = re.compile(r"除外|例外|另有规定|除非")
_CAP = re.compile(r"最高|不超过|上限|至多|封顶|最多|不得超过")
_MONEY = re.compile(r"\d+(?:\.\d+)?(?:万元|亿元|元)")
_PERCENT = re.compile(r"\d+(?:\.\d+)?[%％]")
_DEADLINE = re.compile(r"截止|截至|申报期限|申请期限")
_WHEN = re.compile(r"什么时候|何时|日期|时间")
_DATE = re.compile(
    r"(?:19|20)\d{2}年(?:\d{1,2}月(?:\d{1,2}日)?)?|\d{1,2}月\d{1,2}日|\d{4}[-/]\d{1,2}[-/]\d{1,2}"
)


@dataclass(frozen=True)
class Requirement:
    question: str
    hits: tuple[RetrievalHit, ...]
    subject: str = ""


def _pool(
    name: str, hits: Sequence[RetrievalHit], *, entity: bool = False, exact_title: bool = False
) -> tuple[RetrievalHit, ...]:
    exact = tuple(h for h in hits if h.title.strip() == name)
    pool = exact if exact_title else exact or tuple(h for h in hits if name in h.title)
    if entity and not pool:
        pool = tuple(h for h in hits if name in h.content)
    if len({(h.document_id, h.metadata.get("document_version")) for h in pool}) != 1:
        return ()
    return pool


def _titles(question: str, hits: Sequence[RetrievalHit]) -> list[str]:
    # Protect names (including conjunctions in them) before parsing a list.
    names = list(dict.fromkeys(_TITLE.findall(question)))
    plain = _TITLE.sub(lambda m: m[1], question)
    for title in sorted({h.title.strip() for h in hits}, key=len, reverse=True):
        if len(title) >= 3 and title in plain and not any(title in n for n in names):
            names.append(title)
    return names


def _subjects(question: str, hits: Sequence[RetrievalHit]) -> list[str]:
    names = _titles(question, hits)
    plain = _TITLE.sub(lambda m: m[1], question)
    masked = plain
    for i, name in enumerate(names):
        masked = masked.replace(name, f"#{i}#")
    if _METRIC.search(masked) and (
        _COMPARE.search(masked) or re.search(r"#\d+#(?:与|和|及|、|以及)", masked)
    ):
        head = re.split(
            r"分别|各自|各为|的(?:最高|金额|比例|补贴|施行|生效|申报|截止)|最高|何时",
            masked,
            maxsplit=1,
        )[0]
        head = re.sub(r"^(?:请)?(?:比较|对比|请问)", "", head).rstrip("的")
        parts = [p.strip() for p in _SEPARATOR.split(head) if p.strip()]
        if len(parts) > 1:
            for part in parts:
                if "#" not in part and part not in names:
                    names.append(part)
    return sorted(names, key=question.find)


def _entity_pool(
    name: str, names: list[str], tail: str, pool: tuple[RetrievalHit, ...]
) -> tuple[RetrievalHit, ...]:
    """Retain the original chunk id, but score only the named entity's own values."""
    return tuple(
        replace(h, content=part)
        for h in pool
        for part in re.split(r"[。；;，,（）()]", h.content)
        if name in part
        and not any(n != name and n in part for n in names)
        and any(values(tail, part, p) for p in quantity_patterns(tail))
    )


def _comparison(aspect: str, names: list[str], hits: Sequence[RetrievalHit]) -> list[Requirement]:
    tail = aspect
    for name in sorted(names, key=len, reverse=True):
        tail = tail.replace(f"《{name}》", "").replace(name, "")
    tail = _COMPARE.sub("", tail).strip(" 和与及、，,的请")
    result = []
    for name in names:
        entity = f"《{name}》" not in aspect and not re.search(
            r"办法|政策|规定|细则|通知|条例|方案", name
        )
        pool = _pool(name, hits, entity=entity)
        if entity and pool and not all(name in h.title for h in pool):
            pool = _entity_pool(name, names, tail, pool)
        if any(
            len(set().union(*(values(tail, h.content, pattern) for h in pool))) != 1
            for pattern in quantity_patterns(tail)
        ):
            pool = ()
        result.append(Requirement(f"《{name}》的{tail}", pool, name))
    return result


def _factual(question: str) -> bool:
    return bool(
        asks_effective_date(question) or scope_requested(question) or quantity_patterns(question)
    )


def _interpretation(name: str, question: str, titles: set[str]) -> bool:
    """A scope section may be in an interpretation of the named policy."""
    return scope_requested(question) and any(
        t.startswith(name) and t.endswith("解读") for t in titles
    )


def _policy_question(aspect: str, hits: Sequence[RetrievalHit]) -> str | None:
    """Resolve a single named policy before scoring a factual query.

    A foreign title must not fall through to lexical overlap with a similar
    document. Do not expand an ambiguous short name or reparse a comparison.
    """
    question = predicate(aspect)
    if not _factual(question):
        return aspect
    titles = {h.title.strip() for h in hits}
    refs = [r for r in mentions(aspect, titles) if r.identity is not Identity.GENERIC]
    if len(refs) != 1 or _COMPARE.search(question):
        return aspect
    ref = refs[0]
    if ref.name in titles or _interpretation(ref.name, question, titles):
        return aspect
    owners = {title for title in titles if matches(ref.name, title)}
    if len(owners) == 1:
        return aspect.replace(ref.name, owners.pop(), 1)
    if ref.identity is Identity.UNCERTAIN:
        # A suffix at the end of the question can be the verb of the
        # question itself. Require a separate factual predicate.
        tail = aspect.partition(ref.name)[2]
        if not (_METRIC.search(tail) or _factual(tail)):
            return aspect
    return None


def requirements(aspect: str, hits: Sequence[RetrievalHit]) -> list[Requirement]:
    """Resolve a document constraint before expanding any comparison inside it."""
    comparison = bool(_COMPARE.search(predicate(aspect)))
    if comparison and (prefix := re.match(r"^(?:请问)?《([^》]+)》中(?:的)?[，,]?", aspect)):
        hits = _pool(prefix[1], hits, exact_title=True)
        aspect = aspect[prefix.end() :]
    resolved = _policy_question(aspect, hits)
    if resolved is None:
        return [Requirement(aspect, ())]
    aspect = resolved
    names = _subjects(aspect, hits)
    if len(names) >= 2 and (comparison or _METRIC.search(aspect)):
        return _comparison(aspect, names, hits)
    if comparison and _METRIC.search(aspect):
        return [Requirement(aspect, ())]
    if len(names) == 1:
        name = names[0]
        commencement = asks_effective_date(predicate(aspect))
        pool = _pool(name, hits, exact_title=commencement and f"《{name}》" in aspect)
        if pool or _METRIC.search(predicate(aspect)) or scope_requested(aspect) or commencement:
            return [Requirement(aspect, pool, name)]
    return [Requirement(aspect, tuple(hits))]


def predicate(question: str) -> str:
    return _TITLE.sub("", question)


def normalize_recipient(content: str) -> str:
    """Map eligibility constructions and explicit headings to the same field."""
    return _RECIPIENT.sub("适用对象", content)


def generic_scope(question: str) -> bool:
    return bool(
        re.fullmatch(
            r"(?:请问)?(?:支持对象|适用对象|适用范围|申报对象)(?:是什么|有哪些|是谁)?[？?]?",
            question.strip(),
        )
    )


def scope_requested(question: str) -> bool:
    return bool(_SCOPE.search(question))


def scope_supported(question: str, content: str) -> bool:
    if _EXCEPTION.search(question) and not _EXCEPTION.search(content):
        return False
    if _EXCLUSION.search(question):
        return bool(_EXCLUSION.search(content))
    if not scope_requested(question):
        return True
    if (
        "条件" in question
        and "适用条件" not in question
        and not re.search(r"条件|须|应当|具备|符合", content)
    ):
        return False
    return any(
        _RECIPIENT.search(part) and not _EXCLUSION.search(part)
        for sentence in re.split(r"[。；;]", content)
        for part in (sentence, *re.split(r"[，,]", sentence))
    )


def quantity_patterns(question: str) -> list[re.Pattern[str]]:
    if "或" in question and "编号" in question:
        return []
    patterns = []
    if re.search("比例|百分比|占比", question):
        patterns.append(_PERCENT)
    if re.search("金额|万元|资金额度", question) or (
        not patterns and _CAP.search(question) and re.search("补贴|补助|奖励", question)
    ):
        patterns.append(_MONEY)
    if _DEADLINE.search(question) and _WHEN.search(question):
        patterns.append(_DATE)
    return patterns


def values(question: str, content: str, pattern: re.Pattern[str]) -> set[str]:
    compact = re.sub(r"\s+", "", content)
    result = set()
    for clause in re.split(r"[。；;，,]", compact):
        if pattern is _DATE and not _DEADLINE.search(clause):
            continue
        if pattern is not _DATE and _CAP.search(question) and not _CAP.search(clause):
            continue
        result.update(pattern.findall(clause))
    return result


def deadline_quote(question: str, hit: RetrievalHit, visible: str) -> str:
    """Separate an independent deadline from a preceding commencement provision."""
    if quantity_patterns(question) != [_DATE] or scope_requested(question):
        return visible
    first, sep, rest = visible.partition("。")
    if sep and not _DEADLINE.search(first) and values(question, rest, _DATE):
        timing = policy_timing(replace(hit, content=first))
        subject = introductory_subject(hit) or ""
        if timing.supported and re.sub(r"\s+", "", first) == subject + timing.quote:
            return rest.lstrip()
    return visible


def fact_in_body(question: str, hit: RetrievalHit) -> bool:
    if asks_effective_date(question) and not policy_timing(hit).supported:
        return False
    if not scope_supported(question, hit.content):
        return False
    patterns = quantity_patterns(question)
    if patterns and any(name not in hit.title for name in _TITLE.findall(hit.content)):
        # A cross-reference is not an assertion about this policy.
        return False
    return all(values(question, hit.content, p) for p in patterns)


_LIST_ITEM = re.compile(r"[（(][一二三四五六七八九十\d]+[）)]|(?:^|\n)\d+[、.]")
_ELIGIBILITY = re.compile(r"仅|限于|不得|须|应当|应具备|应同时|具备|且|条件[:：]|资格|无不良")


def separate_qualification(content: str) -> bool:
    """Recognize standalone exceptions and eligibility lists, excluding unrelated deadlines."""
    return bool(
        _EXCLUSION.search(content)
        or _EXCEPTION.search(content)
        or _ELIGIBILITY.search(content)
        or _LIST_ITEM.search(content)
    )


def qualifications(content: str) -> list[str]:
    """Keep the recipient and its dependent sentences together, including list items."""
    sentences = [s.strip() for s in re.split(r"[。\n]", content) if s.strip()]
    if not any(separate_qualification(s) or re.search(r"不|非|除", s) for s in sentences):
        return []
    return [
        s
        for s in sentences
        if _RECIPIENT.search(s) or separate_qualification(s) or re.search(r"不|非|除", s)
    ]


def _scope_complete(req: Requirement, answer: str) -> bool:
    """Keep each qualification adjacent to its recipient, with no intervening reassignment."""
    for h in req.hits:
        compact = re.sub(r"\s+", "", answer)
        # Expand only a document's own introductory self-reference.
        if subject := introductory_subject(h):
            compact = normalize_owner(compact, h.title, subject)
        if re.sub(r"\s+", "", h.content) in compact:
            continue
        cursor = 0
        for sentence in qualifications(h.content):
            clause = re.sub(r"\s+", "", sentence)
            start = compact.find(clause, cursor)
            if start < 0 or (cursor and compact[cursor:start].strip("。；，,;")):
                return False
            cursor = start + len(clause)
    return True


def _attributed(answer: str, name: str, subjects: set[str]) -> str:
    clauses = [c for c in re.split(r"[。；;，,（）()\n]", answer) if name in c]
    if any(other in c for c in clauses for other in subjects if other != name):
        return ""
    return " ".join(clauses)


def _bind_owner(req: Requirement, text: str) -> Requirement | None:
    """All named owners must resolve to one cited source before any fact is matched."""
    question = predicate(req.question)
    # A legal-basis summary can cite several other acts. Bind the owner of a
    # concrete event, qualification or amount, not every title in a summary.
    if not (
        _factual(question) or _DATE.search(text) or _MONEY.search(text) or _PERCENT.search(text)
    ):
        return req
    hits = req.hits
    for ref in mentions(text, {h.title for h in hits}):
        if ref.identity is Identity.GENERIC:
            continue
        if ref.identity is Identity.UNCERTAIN:
            return None
        hits = tuple(h for h in hits if matches(ref.name, h.title))
        if len({(h.document_id, h.metadata.get("document_version")) for h in hits}) != 1:
            return None
    return replace(req, hits=hits)


def _facts_complete(req: Requirement, text: str, compared: bool) -> bool:
    question = predicate(req.question)
    if asks_effective_date(question):
        stated = predicate(text).replace(req.subject, "") if req.subject else predicate(text)
        if not any(timing_in_answer(stated, policy_timing(h)) for h in req.hits):
            return False
    if scope_requested(question) and not _scope_complete(req, text):
        return False
    if compared or (req.subject and quantity_patterns(question)):
        return _quantities_complete(req, text, compared)
    return True


def _quantities_complete(req: Requirement, text: str, compared: bool) -> bool:
    question = predicate(req.question)
    for pattern in quantity_patterns(question):
        expected = set().union(*(values(question, h.content, pattern) for h in req.hits))
        actual = set(pattern.findall(re.sub(r"\s+", "", predicate(text))))
        if compared and len(expected) != 1:
            return False
        if not actual or actual != expected:
            return False
    return True


def answer_complete(reqs: Sequence[Requirement], answer: str, *, subjects: set[str]) -> bool:
    """Require the answer itself to attribute each compared value to its owner."""
    compared = len(subjects) > 1
    for req in reqs:
        text = _attributed(answer, req.subject, subjects) if compared and req.subject else answer
        bound = _bind_owner(req, text)
        if not text or bound is None or not _facts_complete(bound, text, compared):
            return False
    return True

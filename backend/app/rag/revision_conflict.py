"""Veto superseded evidence, without selecting a replacement or resolving history."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from itertools import pairwise

from app.notice_structure import challenge_sections
from app.policy_intelligence.identity import (
    NumberMention,
    document_number_key,
    document_number_mentions,
)
from app.policy_intelligence.issued_identity import conflicting_heading_number
from app.rag.notice_events import notice_conflict
from app.rag.policy_names import mentions
from app.rag.timing import Timing, TimingKind, policy_timing, timing_conflict
from app.rag.timing_syntax import _changes_event
from app.retrieval.models import RetrievalHit

_AMOUNT = re.compile(r"金额|补助标准|补贴标准|多少钱|多少万?元")
_LIMIT = re.compile(r"截止|截至|申请期限|申报期限")
_HISTORY = re.compile(r"(?:调整|变更|修订|修改)前")
_OTHER_TOPIC = re.compile(r"申请|受理|申报|培训|项目|对象|范围|条件|资格|材料|部门")
_MONEY = re.compile(r"(\d{1,16}(?:\.\d+)?)(亿|万|千)?元")
_SCALE = {"亿": 100000000, "万": 10000, "千": 1000, None: 1}
_DATE = re.compile(r"(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})日?")
_ARTICLE = re.compile(r"第[一二三四五六七八九十百零〇0-9]+条")
_BASIS_UNIT = r"[艘户人台家辆亩吨年次项个]"
_UNIT = re.compile(rf"每{_BASIS_UNIT}")
_DENOMINATOR = re.compile(rf"(?<=元)[/／]({_BASIS_UNIT})")
_PER = re.compile(rf"按({_BASIS_UNIT})(?!口|数|均)")
_BENEFIT = re.compile(r"补[助贴]|奖补|资助")
_ALLOWANCE = re.compile(rf"([一-鿿]{{2,24}}?)(?={_BENEFIT.pattern})")
_PROGRAM = re.compile(r"(?:培训|交通|住宿|伙食|保险|维修|安置)(?=费?(?:补助|补贴|奖补|资助|标准))")
_STANDARD = re.compile(r"补[助贴]|奖[励补]|资助|金额|标准")
_OTHER_ACCOUNT = re.compile(
    r"总[额计]|合计|累计|共计|预算|经费|费用|罚款|违约金|管理费|资金(?!标准|金额)"
)
_OTHER_TERM = re.compile(r"申请|申报|受理|材料|资格|范围|条件|对象|期限|日期|时间")
_DRAFT = re.compile(r"草案|征求意见稿|建议稿|拟稿|拟修改|拟调整")
_APPLICATION_END = re.compile(
    r"截止|补报|(?:停止|终止|暂停|不再)受理|受理申请[^，。]{0,48}结束|(?:申请|申报|受理)(?:时间|日期)?"
    r"(?:截至|期限|时限|受理时间|时间延|至|延长至)|受理申请至|(?:申请|申报)时间另见"
)
_OTHER_DATE = re.compile(r"培训|交付|宣讲会|说明会|审核|下载|拨付|验收|公示|评审|施工|项目完成")
_CHANGE = re.compile(
    r"调[整高低]|改按|变更|更正|修[订改]|提高|上调|下调|降低|改为|延[长期至后]|提前|顺延|推迟|另行"
)
_BASIS = re.compile(r"(?:根据|依据|参照|按照|依照)$")
_UNASSERTED = re.compile(
    r"拟|建议|草案|征求意见|不属实|不实|谣言|误传|失实|不变|并非|并未|不予|暂不|"
    r"是否|未获(?:批准|通过)|尚无定论|没有定论|(?:未|不)(?:作|予以)?(?:调整|变更|修改|提高|延长|取消|删除|删去)"
)
_REPORT_NOUN = r"(?:说法|消息|传言|表述|信息)"
_DISPUTED_REPORT = re.compile(
    rf"的{_REPORT_NOUN}(?:(?:并)?(?:非|不是)(?:不属实|失实|不实|谣言|误传)|(?:尚无|没有)定论)"
)
_RETRACTION = re.compile(
    rf"(?:(?:该|此|这一|上述|以上)?{_REPORT_NOUN})?(?:并)?"
    r"(?:不属实|失实|不实|(?:系|是|纯属)(?:谣言|误传))"
)
_CONNECTIVE = re.compile(r"(?:经(?:研究|审议|讨论)(?:决定|同意)?|决定|现决定)")
_ADVERBIAL = re.compile(r"(?:现|后|再|已|将|决定|统一|一律|现决定|现将|由|从|自)?")
_TITLES = re.compile(r"《([^《》]+)》")
_CLAUSE = re.compile(r"[，,（()）]|并且|且|但是|但|同时|并(?=保持|维持)")
_HEADING = re.compile(r"(?:修订|修改|调整|变更)(?:如下|情况)?[：:]?$")
_INTRODUCTION = re.compile(r"(?:印发|施行|实施)以来$|(?:通知|明确|规定)如下[：:]")
_WITHDRAW = re.compile(r"取消|不再(?:执行|设)|废止|停止执行|撤销")
_APPLIES_FROM = re.compile(rf"(?:自|从){_DATE.pattern}起")
_DELETE = re.compile(r"删去|删除|废止|取消")
_SHORT_DATE = re.compile(r"(?<![年0-9])([0-9]{1,2})月([0-9]{1,2})日")
_DAY = re.compile(_DATE.pattern + r"|(?<![0-9]年)(?<![0-9])([0-9]{1,2})月([0-9]{1,2})日")
_RETAINED = re.compile(
    rf"(?<![不未否])(?:保持|维持|仍为)(?:在)?(?:{_MONEY.pattern}|{_DAY.pattern})不变$"
)
_NOT_CURRENT = re.compile(
    r"(?:不[是为]|并非|非(?=[0-9])|原[为是定]|曾[为是]|此前[为是]|未(?:确定|定)为)"
)
_REQUESTED_YEAR = re.compile(r"(?<![0-9])([0-9]{4})年")
_OTHER_EVENT = re.compile(r"生效|施行|实施|执行|实行")
# A year immediately introducing a field is a period. An adjacent date
# in a different clause, publication number or application window is not.
_ANNUAL_PREFIX = re.compile(r"^([0-9]{4})年(?:度)?(?=每|申请|申报|补贴|补助|[一-鿿]{2,24}补[贴助])")
_FISCAL_RATE = re.compile(rf"^([0-9]{{4}})年度(?={_UNIT.pattern})")
_SOURCE_FRAME = re.compile(r"^本(?:办法|通知|规定|细则|方案)(?:规定|明确)的?")


def _published(hit: RetrievalHit) -> date | None:
    try:
        return date.fromisoformat(str(hit.metadata.get("publish_date"))[:10])
    except ValueError:
        return None


def _relevant(fact: RetrievalHit, notice: RetrievalHit) -> bool:
    if notice.document_id == fact.document_id:
        return False
    old, new = _published(fact), _published(notice)
    return old is None or new is None or old <= new


def _notices(fact: RetrievalHit, context: Sequence[RetrievalHit]) -> Iterator[RetrievalHit]:
    """Recover contiguous cuts only from a single, unambiguous source/version."""
    groups: dict[tuple[object, ...], dict[int, list[RetrievalHit]]] = {}
    for hit in context:
        if not _relevant(fact, hit):
            continue
        index = hit.metadata.get("chunk_index")
        if type(index) is not int or index < 0:
            yield hit
            continue
        key = (
            hit.document_id,
            hit.title,
            _published(hit),
            hit.metadata.get("document_version"),
            hit.metadata.get("attachment_id"),
        )
        groups.setdefault(key, {}).setdefault(index, []).append(hit)
    for positions in groups.values():
        yield from _contiguous(positions)


def _contiguous(positions: dict[int, list[RetrievalHit]]) -> Iterator[RetrievalHit]:
    run: list[RetrievalHit] = []
    previous = -1
    for index, parts in sorted(positions.items()):
        if run and (index != previous + 1 or len(parts) != 1):
            yield replace(run[0], content="".join(h.content for h in run))
            run.clear()
        if len(parts) == 1:
            run.extend(parts)
        else:
            yield from parts
        previous = index
    if run:
        yield replace(run[0], content="".join(h.content for h in run))


def _owns_heading(heading: str, title: str) -> bool:
    names = _TITLES.findall(heading)
    return bool(
        (names == [title] if names else title in heading)
        and _CHANGE.search(heading.replace(title, ""))
    )


def _bind(clause: str, title: str, owner: bool) -> tuple[bool, str]:
    """An explicit reference supersedes title/section ownership, even if foreign."""
    if title not in clause:
        return owner and "《" not in clause, clause
    before, _, rest = clause.partition(title)
    if before.endswith("《") and not rest.startswith("》"):
        return False, ""
    if "《" in before.removesuffix("《") or _UNASSERTED.search(before):
        return False, ""
    body = rest.removeprefix("》").partition("《")[0]
    if _BASIS.search(before.removesuffix("《")) and not _HEADING.fullmatch(body):
        return False, ""
    # An operation applied to the named object is outside the title. Discarding
    # it would turn a withdrawal of an old amount into a restatement.
    action = _SUSPEND.search(before) or _WITHDRAW.search(before) or _LATE_APPLICANT.search(before)
    return True, (action[0] if action else "") + body


def _parts(sentence: str) -> Iterator[str]:
    """Parenthesis and comma boundaries inside a quoted title are literal."""
    start = 0
    for boundary in re.finditer(rf"{_TITLES.pattern}|{_CLAUSE.pattern}", sentence):
        if boundary[0].startswith("《"):
            continue
        if boundary.start() > start:
            yield sentence[start : boundary.start()]
        start = boundary.end()
    if start < len(sentence):
        yield sentence[start:]


def _sentences(content: str) -> Iterator[str]:
    """An adjacent bare predicate may complete the previous sentence's subject."""
    run: list[str] = []
    for sentence in re.split(r"[。；;！？]", "".join(content.split())):
        first = next(_parts(sentence), "")
        if run and not _continuation(first):
            yield "，".join(run)
            run = []
        run.append(sentence)
    if run:
        yield "，".join(run)


_REVISION_FRAME = re.compile(r"(?:现将|决定将|现对|修改|更正|调整)")
_ANNOTATED_TITLE = re.compile(r"《([^《》]+)》\s*$")


def _reference_start(ref: NumberMention, key: str) -> tuple[int, bool]:
    if ref.key == key:
        return ref.start, True
    # The query parser can include a leading revision verb in the issuer.
    # Strip only a complete action, never search for a suffix of an issuer.
    frame = _REVISION_FRAME.match(ref.raw)
    if ref.key and frame and document_number_key(ref.raw[frame.end() :]) == key:
        return ref.start + frame.end(), True
    return ref.start, False


def _owners(text: str, title: str, key: str | None) -> str:
    """Resolve references only in a private view used for conflict detection."""
    if not key:
        return text
    parts: list[str] = []
    cursor = 0
    for ref in document_number_mentions(text):
        start, same = _reference_start(ref, key)
        end = ref.end
        # Preserve '依据' / negation immediately outside the parentheses.
        if start and (text[start - 1], text[end : end + 1]) in (
            ("（", "）"),
            ("(", ")"),
            ("《", "》"),
        ):
            start -= 1
            end += 1
        prefix = text[cursor:start]
        if named := _ANNOTATED_TITLE.search(prefix):
            same = same and "".join(named[1].split()) == title
            prefix = prefix[: named.start()]
        parts.extend((prefix, f"《{title if same else ref.raw}》"))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


_CITY = re.compile(r"[一-鿿]{1,12}[市区县]")
_INTRO = re.compile(
    r"^(?:经研究|经审议|关于|决定|现|将|对|修改|调整|修订|更正|依据|根据|按照|参照|依照|拟)+"
)
_BOUNDARY = re.compile(r"[。；;！？：:，,、\n《》]")


_LOCAL_TITLE = re.compile(r"([一-鿿]{1,12}?[市区县])([^《》()（）]{6,})")
_LOCAL_FRAME = re.compile(r"(?:现将|决定将|现对|关于|调整|修改|修订|更正|将|对)?")
_DERIVATIVE = re.compile(r"\s*(?:实施细则|配套|修订版|试行|附件|[（(](?:试行|暂行|[0-9]{4}年))")


_ANNOTATION = re.compile(r"\s*[（(]([^）)\n]{1,120})[）)]")


def _different_annotation(text: str, cursor: int, key: str | None) -> bool:
    if _DERIVATIVE.match(text, cursor):
        return True
    if number := _ANNOTATION.match(text, cursor):
        return "号" in number[1] and document_number_key(number[1]) != key
    return False


def _outside_city(text: str, city: str, local: str, title: str, key: str | None) -> str:
    """Keep a jurisdiction outside 《》 attached to its own instrument."""
    parts: list[str] = []
    cursor = 0
    for match in _TITLES.finditer(text):
        prefix = text[cursor : match.start()]
        cursor = match.end()
        area = _BOUNDARY.split(prefix.rstrip())[-1]
        lead = _INTRO.match(area)
        actor = area[lead.end() :] if lead else area
        if not _CITY.fullmatch(actor) or "".join(match[1].split()) != local:
            parts.extend((prefix, match[0]))
            continue
        # Keep foreign labels explicit even when the document's catalogue
        # title lacks the city. A derivative is not the same policy.
        if _different_annotation(text, cursor, key):
            parts.extend((prefix, match[0]))
            continue
        name = title if actor == city else actor + local
        parts.extend((prefix.rstrip()[: -len(actor)], f"《{name}》"))
    return "".join(parts) + text[cursor:]


def _regional_view(text: str, title: str, city: object, key: str | None) -> str:
    """Bind a city-qualified notice without treating a shared suffix as a subject."""
    if "《" in text and (split := _LOCAL_TITLE.fullmatch(title)):
        return _outside_city(text, split[1], split[2], title, key)
    if not isinstance(city, str) or not _CITY.fullmatch(city) or title.startswith(city):
        return text
    text = _outside_city(text, city, title, title, key)
    # Keep the issuer and the action outside the title. In particular, a
    # different city ending with the requested city's name is not an alias.
    text = _TITLES.sub(
        lambda m: f"《{title}》" if "".join(m[1].split()) == city + title else m[0], text
    )
    if title not in text:
        return text
    parts: list[str] = []
    start = 0
    for match in re.finditer(re.escape(title), text):
        prefix = text[start : match.start()].rstrip()
        start = match.end()
        if not prefix.endswith(("市", "区", "县")) or text.startswith("》", start):
            parts.extend((prefix, title))
            continue
        area = _INTRO.sub("", _BOUNDARY.split(prefix)[-1])
        if not _CITY.fullmatch(area):
            parts.extend((prefix, title))
            continue
        # Unresolved local references cannot establish another jurisdiction.
        local = area == city or area in {"本市", "本区", "本县", "我市", "我区", "我县"}
        named = title if local else area + title
        parts.extend((prefix[: -len(area)], f"《{named}》"))
    return "".join(parts) + text[start:]


def _heading(hit: RetrievalHit, title: str, fact: RetrievalHit) -> str:
    key = document_number_key(fact.metadata.get("document_number"))
    view = _regional_view(hit.title, title, fact.metadata.get("city"), key)
    return "".join(_owners(view, title, key).split())


def _introductory(body: str) -> bool:
    if _UNASSERTED.search(body):
        return False
    return bool(_HEADING.search(body) or _INTRODUCTION.search(body) or _LATE.search(body))


def _sections(hit: RetrievalHit, title: str, fact: RetrievalHit) -> Iterator[list[str]]:
    """Inherit a revision heading, never a passing reference across sentences."""
    key = document_number_key(fact.metadata.get("document_number"))
    city = fact.metadata.get("city")
    heading = _heading(hit, title, fact)
    if _DRAFT.search(heading.replace(title, "")):
        return
    owner = hit.metadata.get("attachment_id") is None and _owns_heading(heading, title)
    carry = False
    view = _regional_view(hit.content, title, city, key)
    for sentence in _sentences(_owners(view, title, key)):
        active = owner or carry
        carry = False
        section: list[str] = []
        for clause in _parts(sentence):
            active, body = _bind(clause, title, active)
            if "《" in clause or title in clause:
                yield section
                section = []
                owner &= active
                carry = active and (_introductory(body) or bool(_DENIAL_END.search(body)))
            if active:
                section.append(body)
            if "《" in body or clause.count("《") > 1:
                active = owner = carry = False
        yield section


def _continuation(clause: str) -> bool:
    if clause.startswith(
        ("应为", "实为", "实际为", "现为", "继续按", "仍按", "按", "详见", "另见")
    ):
        return True
    if not (change := _CHANGE.search(clause) or _VALUE_TRANSITION.search(clause)):
        return False
    prefix = _DATE.sub("", _APPLIES_FROM.sub("", clause[: change.start()]), count=1)
    return bool(_ADVERBIAL.fullmatch(prefix))


def _disbursement(clause: str) -> bool:
    # Reporting an expenditure does not set a per-recipient allowance.
    return "发放" in clause and "标准" not in clause and not _UNIT.search(clause)


@dataclass(frozen=True)
class _Subject:
    unit: str
    program: str
    allowance: str
    period: str
    compound: bool

    def separate_from(self, original: _Subject, title: str) -> bool:
        if self.compound or original.compound:
            return False
        # A named auxiliary allowance may share the same currency and rate.
        if self.program and self.program != original.program and self.program not in title:
            return True
        if self.unit and original.unit and self.unit != original.unit:
            return True
        return _different_expense(self, original, title)


def _rate_units(clause: str) -> set[str]:
    units = set(_UNIT.findall(clause))
    units.update("每" + u for u in _DENOMINATOR.findall(clause))
    units.update("每" + u for u in _PER.findall(clause))
    # A frequency and a recipient can coexist. Two different recipients
    # cannot be resolved by taking the first mention.
    if len(units) > 1:
        units.discard("每年")
    return units


def _rate_unit(clause: str) -> str:
    units = _rate_units(clause)
    return next(iter(units)) if len(units) == 1 else ""


def _field_scope(clause: str) -> tuple[str, str]:
    field = _SOURCE_FRAME.sub("", _ARTICLE.sub("", clause))
    match = _ANNUAL_PREFIX.match(field)
    return (match[1], field[match.end() :]) if match else ("", field)


def _allowance(field: str) -> str:
    field = _UNIT.sub("", _PER.sub("", field))
    label = _ALLOWANCE.match(field)
    return label[1] if label else ""


def _field(clause: str, money: bool) -> _Subject | None:
    if money:
        if _OTHER_ACCOUNT.search(clause) or _disbursement(clause):
            return None
        if _OTHER_TERM.search(clause) and not _MONEY.search(clause):
            return None
        match = _STANDARD.search(clause)
    else:
        if _OTHER_DATE.search(clause):
            return None
        match = _APPLICATION_END.search(clause)
    if match is None:
        return None
    return _subject(clause, money)


def _subject(clause: str, money: bool) -> _Subject:
    unit = _rate_unit(clause) if money else ""
    program = _PROGRAM.search(clause) if money else None
    period, name = _field_scope(clause)
    compound = len(_BENEFIT.findall(name)) > 1
    return _Subject(unit, program[0] if program else "", _allowance(name), period, compound)


# Only disjoint, explicitly identifiable objects can rule out a revision.
# A different spelling, a broader project, or a compound label is not proof.
_EXPENSE_OBJECTS = {
    "场租": "premises",
    "场地租金": "premises",
    "设备": "equipment",
    "设备购置": "equipment",
}


def _expense_object(label: str) -> str | None:
    return _EXPENSE_OBJECTS.get(label.removeprefix("创业"))


def _different_expense(update: _Subject, original: _Subject, title: str) -> bool:
    target = _expense_object(update.allowance)
    if not target:
        return False
    source = _expense_object(original.allowance)
    if not original.allowance:
        # An unnamed application deadline may belong to a single-purpose
        # instrument. Do not infer an object from a compound title.
        local = re.sub(r"^[一-鿿]{1,6}?[省市县区]", "", title)
        label = _allowance(local)
        if local == label + "补贴办法":
            source = _expense_object(label)
    return bool(source and source != target)


@dataclass(frozen=True)
class _Claim:
    values: tuple[Decimal | tuple[int, int, int], ...]
    article: str
    subject: _Subject | None

    def conflicts(self, original: _Claim, title: str) -> bool:
        if self.subject and original.subject:
            if self.subject.separate_from(original.subject, title):
                return False
        else:
            # An unlabelled textual substitution must replace this very value.
            if self.article and original.article and self.article != original.article:
                return False
            if len(self.values) != 2 or self.values[0] not in original.values:
                return False
        return not self.values or set(original.values) != {self.values[-1]}


_SPECIFIC = re.compile(
    r"补[助贴]标准|补[助贴]金额|奖补标准|资助标准|申请期限|申报期限|截止(?:日期|时间|日)?"
)
_INCIDENTAL = re.compile(r"解读|宣传|培训|说明会|咨询|下载|印制|公示|问答|审核")
# A reference to the prior standard is not enough. It may be the base of
# a multiplier or a percentage change. Require a complete preservation clause.
_UNCHANGED = re.compile(
    r"(?:没有变化|未变动|未发生变化|照旧|维持现状|不作改变|(?:保持|维持|沿用|按照?)"
    r"(?:原有?|现行)(?:补助|补贴)?(?:标准|数额|规定|水平|安排|日期|期限|时间|金额)(?:执行|发放)?)$"
)
# A per-unit noun identifies the subject, not the predicate. Require
# independent evidence of an amount, a relative rate or a new assessment.
_RATE_CHANGE = re.compile(
    r"标准|金额|数额|核定|另定|重算|另计|上浮|下浮|翻番|翻倍|减半|"
    r"[0-9０-９一二三四五六七八九十百零两半](?:倍|成|折|分之|[%％])"
)
_LATE = re.compile(r"逾期(?:申报|申请)的$")
_DEDUCTION = re.compile(r"(?:扣减|扣除|减发)")


def _unresolved(clause: str, money: bool) -> bool:
    """A named fact with an unparsed predicate cannot certify the old value.

    A label alone carries its subject to a following predicate. Incidental
    activities about the field do not determine the field itself.
    """
    if _INCIDENTAL.search(clause) or _UNCHANGED.search(clause):
        return False
    if _WITHDRAW.search(clause) or clause.startswith(("按", "另见", "详见")):
        return True
    topic = _SPECIFIC.search(clause)
    if topic:
        return bool(clause[topic.end() :].strip("：:的"))
    if money:
        # Per-unit terms may be expressed in fractions of the old amount.
        return bool(_UNIT.search(clause) and _RATE_CHANGE.search(clause))
    return bool(_APPLICATION_END.search(clause))


def _values(clause: str, money: bool) -> tuple[Decimal | tuple[int, int, int], ...]:
    if money:
        return tuple(Decimal(m[1]) * _SCALE[m[2]] for m in _MONEY.finditer(clause))
    # Preserve order for substitutions. -1 denotes a missing year, never
    # inferred from publication metadata or another fact in the passage.
    return tuple(
        (int(m[1]), int(m[2]), int(m[3])) if m[1] else (-1, int(m[4]), int(m[5]))
        for m in _DAY.finditer(clause)
    )


def _extract(clause: str, money: bool, field: _Subject | None) -> _Claim | None:
    values = _values(clause, money)
    article = _ARTICLE.search(clause)
    replacement = (
        article
        and len(values) == 2
        and _CHANGE.search(clause)
        and not (_OTHER_ACCOUNT if money else _OTHER_DATE).search(clause)
    )
    if not (field or replacement):
        return None
    if not (values or _CHANGE.search(clause) or _unresolved(clause, money)):
        return None
    # A change of denominator can leave the numeric value untouched.
    # A mixed rate is not a single citable assertion either.
    if field and (_WITHDRAW.search(clause) or (money and len(_rate_units(clause)) > 1)):
        values = ()
    return _Claim(values, article[0] if article else "", field)


def _late_deduction(parts: list[str], i: int) -> bool:
    """A penalty conditional on lateness is not the general rate."""
    return bool(
        i
        and _LATE.search(parts[i - 1])
        and _DEDUCTION.search(parts[i])
        and not _CHANGE.search(parts[i])
    )


def _inherited(part: str, money: bool, subject: _Subject | None) -> _Subject | None:
    """Only inherit a missing subject. An explicit unit or other field takes priority."""
    if not subject or not _continuation(part):
        return None
    if not money:
        return None if _OTHER_DATE.search(part) else subject
    if _OTHER_ACCOUNT.search(part) or _PROGRAM.search(part) or _OTHER_TERM.search(part):
        return None
    unit = _UNIT.search(part)
    if unit and subject.unit and subject.unit != unit[0]:
        return None
    return subject


def _denied_subject(parts: list[str], i: int, money: bool, revision: bool) -> _Subject | None:
    part = parts[i]
    if "不变" in part:
        return _field(part, money)
    if not revision or i + 1 == len(parts) or not _continuation(parts[i + 1]):
        return None
    # Only a revision may recover the named field for its adjacent correction.
    # Do not import the denied value or create positive evidence in the source.
    if i and _RETRACTION.fullmatch(part):
        part = parts[i - 1]
    return _field(part, money)


# Only the revision side may use implicit evidence. Missing information
# can block citing an old fact, but cannot establish a replacement answer.
_DENIAL_END = re.compile(r"不属实|不实|误传|失实|谣言|未获批准")
_VALUE_TRANSITION = re.compile(r"(?:升|降|增|减|改|变)(?:为|至|到)")
_SUSPEND = re.compile(r"(?:暂停|停止|终止|不再)(?:按|发放|支付|补助|接受|受理)")
_INTAKE = re.compile(r"(?:申请|申报|受理)(?:时间|窗口|期|日期|工作)?")
_INTAKE_BOUND = re.compile(r"延长|延后|推后|顺延|结束|补交|补报|补办|关闭|提前")
_NON_DEADLINE = re.compile(r"开始|启动|开放|材料|条件|资格|部门|地点|流程")
_LATE_APPLICANT = re.compile(r"逾期未(?:申请|申报)|未在[^，,。；;]{0,24}前(?:申请|申报)")
_EXTRA_INTAKE = re.compile(r"补交|补报|补办")


def _implicit_revision(part: str, money: bool) -> _Subject | None:
    if _INCIDENTAL.search(part):
        return None
    if money:
        if _OTHER_ACCOUNT.search(part) or _OTHER_TERM.search(part):
            return None
        # A unit rate can be operative without an explicit word for subsidy.
        if (_rate_units(part) and _MONEY.search(part)) or (
            _SUSPEND.search(part) and _BENEFIT.search(part)
        ):
            return _subject(part, True)
    elif not (_OTHER_DATE.search(part) or _NON_DEADLINE.search(part)):
        if _INTAKE.search(part) and (_INTAKE_BOUND.search(part) or _SUSPEND.search(part)):
            return _subject(part, False)
    return None


def _revision_claim(part: str, previous: str, money: bool, claim: _Claim | None) -> _Claim | None:
    # Typed evidence already knows about withdrawals and changes of rate
    # basis. Implicit evidence must never reinstate a vetoed original.
    if claim is not None and not _SUSPEND.search(part):
        return claim
    subject = _implicit_revision(part, money)
    if (
        not money
        and _EXTRA_INTAKE.search(part)
        and _DAY.search(part)
        and _LATE_APPLICANT.search(previous)
    ):
        subject = _subject(part, False)
    if not subject:
        return claim
    values = () if _SUSPEND.search(part) else _values(part, money)
    return _Claim(values, "", subject)


def _claims(parts: list[str], money: bool, *, revision: bool = False) -> Iterator[_Claim]:
    """A bare predicate may inherit a field but never the preceding value."""
    field: _Subject | None = None
    for i, part in enumerate(parts):
        if money and _late_deduction(parts, i):
            field = None
            continue
        following = parts[i + 1] if i + 1 < len(parts) else ""
        if _UNASSERTED.search(part) or _RETRACTION.fullmatch(following):
            # A denial may be followed by a correction. Retain only the named
            # field for a new affirmative predicate, never its denied value.
            field = _denied_subject(parts, i, money, revision)
            continue
        if _CONNECTIVE.fullmatch(part) or _APPLIES_FROM.fullmatch(part):
            continue
        explicit = _field(part, money)
        field = explicit or _inherited(part, money, field)
        claim = _extract(part, money, field)
        if revision:
            claim = _revision_claim(part, parts[i - 1] if i else "", money, claim)
        if claim:
            yield claim


def _article_change(part: str, original: _Claim, money: bool) -> bool:
    """A textual edit can identify its field by article and the value it replaces."""
    if not original.article or original.article not in part or _UNASSERTED.search(part):
        return False
    if _DELETE.search(part):
        return not (_OTHER_ACCOUNT.search(part) or _OTHER_DATE.search(part))
    if not _CHANGE.search(part):
        return False
    if "附件" in part and not (_STANDARD.search(part) or _APPLICATION_END.search(part)):
        return True
    if money or _OTHER_DATE.search(part):
        return False
    return _short_date_replaced(part, original)


def _short_date_replaced(part: str, original: _Claim) -> bool:
    days = [(int(m[1]), int(m[2])) for m in _SHORT_DATE.finditer(part)]
    return (
        len(days) == 2
        and days[0] != days[1]
        and any(isinstance(value, tuple) and value[1:] == days[0] for value in original.values)
    )


def _unresolved_heading(notice: RetrievalHit, title: str, fact: RetrievalHit, money: bool) -> bool:
    """Do not infer that a missing operative clause leaves the original intact."""
    if notice.metadata.get("attachment_id") is not None:
        return False
    heading = _heading(notice, title, fact)
    frame = heading.replace(title, "")
    if _DRAFT.search(frame) or not _owns_heading(heading, title):
        return False
    # A field-qualified notice can only challenge the indicated topic.
    if _field(frame, money) is None and (
        _field(frame, not money) or _OTHER_TOPIC.search(frame) or re.search(_EVENT_FIELD, frame)
    ):
        return False
    text = "".join(notice.content.split()).removeprefix(heading)
    # A stand-alone commencement provision governs the amending instrument.
    # With no operative content visible, its date says nothing about the edit.
    return not any(_scope_visible(part) for part in re.split(r"[。；;！？]", text) if part)


def _scope_visible(part: str) -> bool:
    if _UNASSERTED.search(part) or "《" in part or _ARTICLE.search(part):
        return True
    return bool(
        _STANDARD.search(part)
        or _OTHER_TOPIC.search(part)
        or _APPLICATION_END.search(part)
        or _OTHER_ACCOUNT.search(part)
        or _OTHER_DATE.search(part)
        or _MONEY.search(part)
    )


def _fiscal_rate(clause: str, originals: list[_Claim]) -> str:
    if rate := _FISCAL_RATE.match(clause):
        return rate[1]
    # A suffix such as 元/户 is a rate only if the same named allowance
    # follows the year directly. A start date or another modifier is not
    # sufficient to rule out a revision.
    period, name = _field_scope(clause)
    unit = _DENOMINATOR.search(name)
    label = _allowance(name)
    if not period or not unit or not label or not clause.startswith(period + "年度" + label):
        return ""
    if all(
        claim.subject and claim.subject.allowance == label and claim.subject.unit == "每" + unit[1]
        for claim in originals
    ):
        return period
    return ""


def _other_period(section: list[str], requested: str, originals: list[_Claim]) -> bool:
    # Only an explicit fiscal rate for a separate year is out of scope.
    # Dates of issue, effective dates and mixed amendments remain challenges.
    if not requested or len(section) != 1 or len(_REQUESTED_YEAR.findall(section[0])) != 1:
        return False
    if len(_MONEY.findall(section[0])) != 1 or _ARTICLE.search(section[0]):
        return False
    period = _fiscal_rate(section[0], originals)
    return bool(period and period != requested) and all(
        claim.subject and claim.subject.period == requested for claim in originals
    )


def _disputed_transition(clause: str) -> str:
    """A denied retraction or inconclusive verdict cannot confirm the old value."""
    match = _DIRECT_SUBSTITUTION.match(clause)
    if not match or _UNASSERTED.search(match[0]):
        return ""
    return match[0] if _DISPUTED_REPORT.fullmatch(clause[match.end() :]) else ""


def _original_label(proposal: str, fact: RetrievalHit) -> bool:
    match = _DIRECT_SUBSTITUTION.fullmatch(proposal)
    return bool(match and match["label"] + "为" in "".join(fact.content.split()))


def _reported_conflict(
    section: list[str], fact: RetrievalHit, title: str, money: bool, originals: list[_Claim]
) -> bool:
    # Do not change the assertion parser. The disputed proposal can only
    # challenge a matching original, never supply an answer of its own.
    for clause in section:
        proposal = _disputed_transition(_local_field_clause(title, clause))
        if not proposal or not _original_label(proposal, fact):
            continue
        if any(
            _replaces_value(update, original, title)
            for update in _claims([proposal], money)
            for original in originals
        ):
            return True
    return False


def _conflict_in_notice(
    notice: RetrievalHit,
    fact: RetrievalHit,
    title: str,
    money: bool,
    originals: list[_Claim],
    requested: str,
) -> bool:
    if _unresolved_heading(notice, title, fact, money):
        return True
    for section in _sections(notice, title, fact):
        if _other_period(section, requested, originals):
            continue
        if any(
            _article_change(part, original, money) for part in section for original in originals
        ):
            return True
        if _reported_conflict(section, fact, title, money, originals):
            return True
        for update in _claims(section, money, revision=True):
            if any(update.conflicts(original, title) for original in originals):
                return True
    return False


def _compatible_origin(fact: RetrievalHit, notice: RetrievalHit, city: str) -> bool:
    source = fact.metadata.get("source_id")
    if (
        type(source) is not int
        or source <= 0
        or type(notice.metadata.get("source_id")) is not int
        or notice.metadata.get("source_id") != source
    ):
        return False
    if any(h.metadata.get("city") not in (None, city) for h in (fact, notice)):
        return False
    for field in ("issuing_authority", "region"):
        left, right = fact.metadata.get(field), notice.metadata.get(field)
        if left and right and left != right:
            return False
    return notice.metadata.get("attachment_id") is None


def _another_copy(local: str, fact: RetrievalHit, context: Sequence[RetrievalHit]) -> bool:
    for hit in context:
        if hit.document_id == fact.document_id:
            continue
        name = _EDITION.sub("", _display_name(hit))
        if name == local or ((split := _LOCAL_TITLE.fullmatch(name)) and split[2] == local):
            return True
    return False


def _competing_heading(local: str, fact: RetrievalHit, context: Sequence[RetrievalHit]) -> bool:
    # Issuing wrappers and external edition suffixes must not conceal a peer.
    policies = tuple(replace(h, title=_timing_titles(h)[-1]) for h in context)
    return _another_copy(local, fact, policies)


def _local_transition(notice: RetrievalHit, name: str) -> str:
    """Only a single explicit transition can challenge an abbreviated title."""
    before, found, body = "".join(notice.content.split()).partition(f"《{name}》")
    if not found or not _LOCAL_FRAME.fullmatch(before) or _DERIVATIVE.match(body):
        return ""
    if "《" in body or _DRAFT.search(notice.title) or "《" in notice.title:
        return ""
    # A separate heading naming a place, a version or an annotated number
    # needs independent disambiguation, even for unsupported number syntax.
    if _CITY.search(notice.title) or body.startswith(("（", "(")) or document_number_mentions(body):
        return ""
    body = body.removesuffix("。")
    if not _CHANGE.search(body) or _UNASSERTED.search(body) or re.search("[。；;！？]", body):
        return ""
    return body


def _independent_subject(sentence: str) -> bool:
    """A new quoted subject must start the sentence, never continue a prior ruling."""
    mention = _TITLES.search(sentence)
    return bool(
        mention
        and _LOCAL_FRAME.fullmatch(sentence[: mention.start()])
        and not _DERIVATIVE.match(sentence, mention.end())
        and not re.match(r"[（(]|20[0-9]{2}年修订", sentence[mention.end() :])
        and not document_number_mentions(sentence)
        and not re.search("[《》]", sentence[mention.end() :])
    )


def _local_field_clause(local: str, clause: str) -> str:
    # A deictic instrument type still has to match the named policy.
    reference = "本" + local[-2:]
    if local.endswith(("办法", "规定", "方案", "细则", "条例")) and clause.startswith(reference):
        return _SOURCE_FRAME.sub("", clause).removeprefix(reference)
    return clause


def _declined_clause(clause: str) -> bool:
    return bool(
        _DENIED_SUBSTITUTION.fullmatch(clause)
        or _DENIED_EVENT.fullmatch("@" + clause)
        or _DECLINED_PROPOSAL.fullmatch(clause)
    )


def _partial_retractions(
    fact: RetrievalHit, notice: RetrievalHit, local: str, sentence: str
) -> Iterator[str]:
    """A possible change in one complete clause can veto, never assert a value."""
    name = f"《{local}》"
    prefix, found, body = sentence.partition(name)
    if not found or not _LOCAL_FRAME.fullmatch(prefix) or not _UNASSERTED.search(body):
        return
    # A freestanding cancellation or a collective denial can govern the
    # entire list. Do not infer a narrower scope from the order of fields.
    if re.search(r"上述|以上|前述|均|全部", body) or re.search(r"(?<=\d)\s+(?=\d)", notice.content):
        return
    clauses = re.split("[，,]", body)
    source = "".join(fact.content.split())
    changes = []
    evaluated = False
    for clause in clauses:
        field_clause = _local_field_clause(local, clause)
        proposal = _disputed_transition(field_clause)
        if proposal:
            evaluated = True
        if transition := _DIRECT_SUBSTITUTION.fullmatch(proposal or field_clause):
            # A new place or an unquoted instrument can introduce a different
            # field. Require the stated label itself, not just its suffix.
            if transition["label"] + "为" not in source:
                return
            changes.append(transition[0])
        elif _declined_clause(clause):
            evaluated = True
        else:
            return
    if not evaluated:
        return
    for change in changes:
        if action := _local_transition(replace(notice, content=prefix + name + change), local):
            yield action


def _framed_fields(local: str, text: str) -> list[str]:
    """Read a closed list of decisions without widening general subject matching."""
    if re.search(r"上述|以上|前述|均|全部", text):
        return []
    name = f"《{local}》"
    fields = []
    inherited = other = False
    for part in challenge_sections(text):
        lead = re.split("[，,]", part, maxsplit=1)
        if len(lead) == 2 and _CONNECTIVE.fullmatch(lead[0]) and lead[1].startswith("《"):
            part = lead[1]
        if _independent_subject(part):
            if name not in part:
                other = True
                continue
            fields.append(part.split(name, 1)[1])
        elif fields and (field := _local_field_clause(local, part)) != part:
            inherited = True
            fields.append(field)
        else:
            return []
    # Even an explicit "this measure" is ambiguous after a topic switch.
    if inherited and other:
        return []
    return fields


def _framed_changes(fact: RetrievalHit, notice: RetrievalHit, local: str) -> Iterator[str]:
    """Veto only. Each local statement must have a known field and disposition."""
    if re.search(r"(?<=\d)\s+(?=\d)", notice.content):
        return
    if any(k in notice.metadata for k in ("target_document_number", "target_document_version")):
        return
    text = "".join(notice.content.split()).removesuffix("。")
    fields = _framed_fields(local, text)
    changes = []
    for field in fields:
        if _declined_clause(field):
            continue
        event = _EVENT_DECISION.fullmatch(field)
        change = event["action"] if event else (_disputed_transition(field) or field)
        if not event and not _original_label(change, fact):
            return
        scoped = replace(notice, content=f"《{local}》{change}")
        if not (body := _local_transition(scoped, local)):
            return
        changes.append(body)
    yield from changes


def _local_transitions(
    fact: RetrievalHit, notice: RetrievalHit, city: str, local: str, context: Sequence[RetrievalHit]
) -> Iterator[str]:
    if body := _local_transition(notice, local):
        yield body
        return

    # A standalone retraction can govern the entire paragraph. Only
    # recognize complete decisions from a matching local publication.
    if fact.metadata.get("city") != city or notice.metadata.get("city") != city:
        return
    text = "".join(notice.content.split()).removesuffix("。")
    parts = text.split("。")
    if _competing_heading(local, fact, context):
        return
    independent = all(_independent_subject(part) for part in parts)
    if not independent or re.search("[；;]", text):
        yield from _framed_changes(fact, notice, local)
    if not independent:
        return
    for part in parts:
        if body := _local_transition(replace(notice, content=part), local):
            yield body
        else:
            yield from _partial_retractions(fact, notice, local, part)


def _replaces_value(update: _Claim, original: _Claim, title: str) -> bool:
    if update.article and update.article != original.article:
        return False
    return (
        len(update.values) == 2
        and update.values[0] in original.values
        and update.conflicts(original, title)
    )


def _short_replacement(
    notice: RetrievalHit,
    fact: RetrievalHit,
    title: str,
    money: bool,
    originals: list[_Claim],
    context: Sequence[RetrievalHit],
) -> bool:
    """A possible replacement can veto, never identify or supply the new fact.

    A shared publication source alone is insufficient. Require an isolated,
    unqualified reference and an explicit transition from the actual value.
    A competing document or an edition must not borrow this transition.
    """
    split = _LOCAL_TITLE.fullmatch(title)
    if not split or not _compatible_origin(fact, notice, split[1]):
        return False
    if f"《{split[2]}》" not in "".join(notice.content.split()):
        return False
    if _another_copy(split[2], fact, context):
        return False
    return any(
        _replaces_value(update, original, title)
        for body in _local_transitions(fact, notice, split[1], split[2], context)
        for update in _claims(list(_parts(body)), money)
        for original in originals
    )


def _original_parts(sentence: str) -> list[str]:
    # An explicit retained value is affirmative in the source. Only consume
    # its trailing marker so draft, denial and retraction checks still apply.
    parts = _CLAUSE.split(sentence)
    for i, part in enumerate(parts):
        if _NOT_CURRENT.search(part):
            parts[i] = ""
        elif _RETAINED.search(part):
            parts[i] = part.removesuffix("不变")
    return parts


def _assertions(fact: RetrievalHit, money: bool) -> list[_Claim]:
    """Use the same affirmative field binding for answers and revision checks."""
    source = "".join(fact.content.split())
    return [
        claim
        for sentence in re.split(r"[。；;！？]", source)
        for claim in _claims(_original_parts(sentence), money)
        if claim.subject and claim.values
    ]


def _contradicts(
    fact: RetrievalHit,
    title: str,
    money: bool,
    context: Sequence[RetrievalHit],
    question: str,
    *,
    detached: bool = False,
) -> bool:
    originals = _assertions(fact, money)
    if detached:
        originals = [
            claim
            for claim in originals
            if claim.subject and _requested_field(question, fact, claim.subject)
        ]
    if not originals:
        return False
    period = _FISCAL_RATE.match(_FILE_RULE.sub("", question, count=1)) if money else None
    return any(
        _conflict_in_notice(notice, fact, title, money, originals, period[1] if period else "")
        or _short_replacement(notice, fact, title, money, originals, context)
        for notice in _notices(fact, context)
    )


_DATE_SUBSTITUTION = re.compile(
    r"(?:的)?(?P<article>第[一二三四五六七八九十百零〇0-9]+条)(?:中|所列)?的?"
    rf"[“‘'\x22]?(?P<old>{_DATE.pattern})[”’'\x22]?(?:更正|改|修改|调整|变更|应)为"
    rf"[“‘'\x22]?(?P<new>{_DATE.pattern})[”’'\x22]?"
)
_EVENT_FIELD = r"(?:施行|生效|实施|执行|实行)(?:时间|日期)"
_DATE_ACTION = rf"(?:将)?(?:调整|延期|延后|更改|改|推迟|变更)(?:为|至){_DATE.pattern}"
_EVENT_DECISION = re.compile(
    rf"(?P<action>{_EVENT_FIELD}{_DATE_ACTION})(?:{_DISPUTED_REPORT.pattern})?"
)
_DENIED_EVENT = re.compile(
    rf"(?:@{_EVENT_FIELD}{_DATE_ACTION}(?:的|，|,)?{_RETRACTION.pattern}"
    rf"|(?:关于)?将@{_EVENT_FIELD}{_DATE_ACTION}的申请未获批准"
    rf"|(?:决定)?不(?:调整|变更)@{_EVENT_FIELD}"
    rf"|@{_EVENT_FIELD}不作(?:调整|变更))"
)


def _iso(value: str) -> str:
    match = _DATE.fullmatch(value)
    if not match:
        return ""
    try:
        return date(int(match[1]), int(match[2]), int(match[3])).isoformat()
    except ValueError:
        return ""


def _replaces_date(parts: list[str], article: str, old: str) -> bool:
    for index, part in enumerate(parts):
        change = _DATE_SUBSTITUTION.fullmatch(part)
        if not change or change["article"] != article:
            continue
        if index + 1 < len(parts) and _RETRACTION.fullmatch(parts[index + 1]):
            continue
        if _iso(change["old"]) == old and _iso(change["new"]) != old:
            return True
    return False


def _date_correction(
    fact: RetrievalHit, title: str, timing: Timing, context: Sequence[RetrievalHit]
) -> bool:
    """A literal date substitution needs both the article and the actual start date."""
    if timing.kind != TimingKind.ABSOLUTE or not timing.quote:
        return False
    prefix, quote, _ = "".join(fact.content.split()).partition(timing.quote)
    articles = _ARTICLE.findall(prefix)
    if not quote or not articles:
        return False
    return any(
        _replaces_date(parts, articles[-1], timing.values[0])
        for notice in _notices(fact, context)
        for parts in _sections(notice, title, fact)
    )


# A generic subject carries no independent claim about a policy, date or event.
# A named instrument, date, cessation, field or second action cannot fit this
# entire heading. The body must still explicitly retract every claim.
_GENERIC_UPDATE = re.compile(
    r"关于(?:调整|变更)(?:有关|相关|部分|若干)(?:工作)?事项的(?:通知|公告|通告)"
)
_IMPLICIT_START = re.compile(r"开始(?:适用|执行)|哪天启用")


def _only_denials(hit: RetrievalHit, names: tuple[str, ...]) -> bool:
    """Require every sentence in this chunk to deny a claim about one explicit subject."""
    if hit.metadata.get("attachment_id") is not None:
        return False
    if _DATE.search(hit.title) or "《" in hit.title:
        return False
    if _CHANGE.search(hit.title) and not _GENERIC_UPDATE.fullmatch(hit.title.strip()):
        return False
    # Do not join separate serial digits to manufacture a matching number.
    if re.search(r"(?<=\d)\s+(?=\d)", hit.content):
        return False
    body = "".join(hit.content.split()).removesuffix("。")
    # Never discard apparent duplicates. An intervening change, a different
    # subject, or an incomplete sentence must keep the original veto.
    statements = body.split("。")
    return any(
        all(
            name in part and _DENIED_EVENT.fullmatch(part.replace(name, "@", 1))
            for part in statements
        )
        for name in names
    )


def _retracted_claim(hit: RetrievalHit) -> bool:
    """Remove a complete denial from lexical support, never identify an owner with it."""
    # A shared subject must occur in the first sentence. Validate the entire
    # chunk below, including every subsequent occurrence.
    text = "".join(hit.content.split()).partition("。")[0]
    names = tuple(m[0] for m in _TITLES.finditer(text))
    # Read the issuer after the denial's introducer, never as part of it.
    plain = re.sub(r"^(?:(?:关于)?将|(?:决定)?不(?:调整|变更))", "", text)
    numbers = tuple(m.raw for m in document_number_mentions(plain) if m.key)
    return _only_denials(hit, names + numbers)


def _denial_heading(fact: RetrievalHit, content: str) -> str:
    """Read an issuing wrapper or edition, retaining an explicit jurisdiction."""
    titles = _timing_titles(fact)
    stem = titles[-1]
    # An issuer can qualify the instrument, but not a second bare reference.
    if len(titles) > 1 and not _EDITION.search(titles[0]) and f"《{titles[0]}》" in content:
        stem = titles[0]
    issuer = _ISSUING_CITY.match("".join(fact.title.split()))
    if issuer and not stem.startswith(issuer[1]):
        return ""
    return stem


def _local_reference(
    fact: RetrievalHit,
    notice: RetrievalHit,
    context: Sequence[RetrievalHit],
    *,
    denial: bool = False,
) -> str:
    """Use one provenance and competition test for both changes and denials."""
    content = "".join(notice.content.split())
    stem = _denial_heading(fact, content) if denial else _timing_titles(fact)[-1]
    split = _LOCAL_TITLE.fullmatch(stem)
    if not split or not _compatible_origin(fact, notice, split[1]):
        return ""
    name = f"《{stem}》" if denial and f"《{stem}》" in content else f"《{split[2]}》"
    if name not in content or _CITY.search(notice.title):
        return ""
    return "" if _competing_heading(split[2], fact, context) else name


@dataclass(frozen=True)
class _NamedEvent:
    city: str
    policy: str
    denied: bool


def _named_event(sentence: str) -> _NamedEvent | None:
    """Recognize a whole statement, including the position of its jurisdiction."""
    mention = _TITLES.search(sentence)
    if not mention:
        return None
    city, name = sentence[: mention.start()], mention[1]
    if city and not _CITY.fullmatch(city):
        return None
    if split := _LOCAL_TITLE.fullmatch(name):
        if city:
            return None
        city, name = split.groups()
    if not re.fullmatch(r"[一-鿿]{4,}(?:办法|规定|细则|条例)", name):
        return None
    action = sentence[mention.end() :]
    denied = bool(_DENIED_EVENT.fullmatch("@" + action))
    if not denied and not re.fullmatch(_EVENT_FIELD + _DATE_ACTION, action):
        return None
    if (when := _DATE.search(action)) and not _iso(when[0]):
        return None
    return _NamedEvent(city, name, denied)


def _parallel_events(hit: RetrievalHit) -> list[_NamedEvent]:
    if "。" not in hit.content or hit.content.count("《") < 2:
        return []
    if re.search(r"(?<=\d)\s+(?=\d)", hit.content):
        return []
    events = []
    for part in "".join(hit.content.split()).removesuffix("。").split("。"):
        if not (event := _named_event(part)):
            return []
        events.append(event)
    return events


def _distinct_event(event: _NamedEvent, city: str, local: str) -> bool:
    # A prefix, an edition or a shortened name need not denote a peer.
    if event.city and event.city != city:
        return (
            event.policy == local
            and len(event.city) >= 3
            and city[:-1] not in event.city
            and event.city[:-1] not in city
            and not _INTRO.match(event.city)
            and not event.city.startswith(("上述", "该", "本", "所在", "我", "全"))
        )
    return _distinct_policy(event.policy, local)


def _distinct_policy(policy: str, local: str) -> bool:
    # Ignore the instrument type, but retain any possible overlap in its
    # subject. Even a shared two-character term leaves the binding unresolved.
    return set(pairwise(local[:-2])).isdisjoint(pairwise(policy[:-2]))


def _plain_clarification(
    fact: RetrievalHit, hit: RetrievalHit, context: Sequence[RetrievalHit]
) -> bool:
    # An alias used to detect a veto may have lost its edition or wrapper.
    # Do not use that loss of information to authorize a dismissal.
    return hit.title.strip() in ("情况说明", "澄清公告", "澄清说明") and all(
        item.title == fact.title for item in context if item.document_id == fact.document_id
    )


def _parallel_denial(
    fact: RetrievalHit, hit: RetrievalHit, context: Sequence[RetrievalHit]
) -> bool:
    """Ignore a notice only for the owner of *all* its denied claims."""
    events = _parallel_events(hit)
    if not any(e.denied for e in events) or not any(not e.denied for e in events):
        return False
    split = _LOCAL_TITLE.fullmatch(_display_name(fact))
    if not split or not _compatible_origin(fact, hit, split[1]):
        return False
    city, local = split.groups()
    if any(h.metadata.get("city") != city for h in (fact, hit)):
        return False
    if not _plain_clarification(fact, hit, context):
        return False
    if _competing_heading(local, fact, context):
        return False
    return all(
        (
            (event.city or city) == city and event.policy == local
            if event.denied
            else _distinct_event(event, city, local)
        )
        for event in events
    )


# A denial of a transition needs the actual old field, not just a similar
# amount or a nearby date. Keep the complete label to check it verbatim.
_OLD_OR_NEW = rf"(?:{_MONEY.pattern}|{_DATE.pattern})"
_DIRECT_SUBSTITUTION = re.compile(
    rf"(?P<label>[一-鿿]{{2,30}})由(?P<old>{_OLD_OR_NEW})"
    rf"(?:调整为|变更为|改为|延长至|推迟至)(?P<new>{_OLD_OR_NEW})"
)
_DECLINED_PROPOSAL = re.compile(rf"{_DIRECT_SUBSTITUTION.pattern}的(?:申请|建议)未获(?:批准|通过)")
_DENIED_SUBSTITUTION = re.compile(rf"{_DIRECT_SUBSTITUTION.pattern}的{_RETRACTION.pattern}")


def _retracted_substitution(fact: RetrievalHit, body: str) -> bool:
    change = _DENIED_SUBSTITUTION.fullmatch(body)
    return bool(change and _matching_substitution(fact, change))


def _matching_substitution(fact: RetrievalHit, change: re.Match[str]) -> bool:
    prior = change["label"] + "为" + change["old"]
    if prior not in re.split(r"[。；;！？]", "".join(fact.content.split())):
        return False
    money = bool(_MONEY.fullmatch(change["old"]))
    if not money and not (_iso(change["old"]) and _iso(change["new"])):
        return False
    proposal = change[0][: change.end("new")]
    return any(
        _replaces_value(update, original, fact.title)
        for update in _claims([proposal], money)
        for original in _assertions(fact, money)
    )


def _mixed_retractions(
    fact: RetrievalHit, hit: RetrievalHit, context: Sequence[RetrievalHit]
) -> bool:
    """Every value substitution and start change must be individually denied."""
    if "《" not in hit.content or not _plain_clarification(fact, hit, context):
        return False
    split = _LOCAL_TITLE.fullmatch(_display_name(fact))
    if not split or any(h.metadata.get("city") != split[1] for h in (fact, hit)):
        return False
    owner = _local_reference(fact, hit, context, denial=True)
    if not owner:
        return False
    if any(re.search(r"(?<=\d)\s+(?=\d)", h.content) for h in (fact, hit)):
        return False
    # Only the subject can carry across a comma. Each field must supply its
    # own complete denial, and a new sentence must repeat the same subject.
    fields = []
    for sentence in "".join(hit.content.split()).removesuffix("。").split("。"):
        if not sentence.startswith(owner):
            return False
        body = sentence[len(owner) :]
        # An intact event can contain its own comma before the verdict.
        if _DENIED_EVENT.fullmatch("@" + body):
            fields.append(body)
        else:
            fields.extend(re.split("[，,]", body))
    return _denied_fields(fact, fields)


def _denied_fields(fact: RetrievalHit, fields: list[str]) -> bool:
    starts = 0
    for body in fields:
        if _DENIED_EVENT.fullmatch("@" + body):
            if (when := _DATE.search(body)) and not _iso(when[0]):
                return False
            starts += 1
        elif not _retracted_substitution(fact, body):
            return False
    return 0 < starts < len(fields)


def _denial_for(
    fact: RetrievalHit, hit: RetrievalHit, names: tuple[str, ...], context: Sequence[RetrievalHit]
) -> bool:
    if _only_denials(hit, names):
        return True
    if _retracted_claim(hit) and (local := _local_reference(fact, hit, context, denial=True)):
        return _only_denials(hit, (local,))
    return _parallel_denial(fact, hit, context) or _mixed_retractions(fact, hit, context)


def _denied_documents(fact: RetrievalHit, title: str, context: Sequence[RetrievalHit]) -> set[str]:
    # A denial in one chunk cannot cancel a change elsewhere in the document.
    # A city omission additionally requires a unique local reference.
    names: tuple[str, ...] = (f"《{title}》",)
    number = fact.metadata.get("document_number")
    if isinstance(number, str) and "号" in number:
        refs = document_number_mentions(number)
        if (
            len(refs) == 1
            and refs[0].key
            and refs[0].raw == number
            and not re.search(r"(?<=\d)\s+(?=\d)", number)
        ):
            names += ("".join(number.split()),)
    counts = Counter(hit.document_id for hit in context)
    return {
        hit.document_id
        for hit in context
        if hit.document_id != fact.document_id
        and counts[hit.document_id] == 1
        and _denial_for(fact, hit, names, context)
    }


def _inherited_retractions(
    text: str, fact: RetrievalHit, hits: Sequence[RetrievalHit], context: Sequence[RetrievalHit]
) -> set[str]:
    # The requirement resolver may have carried the policy pool but not
    # its title. Only dismiss individually verified mixed reports when
    # that leaves exactly the one original instrument in this pool.
    if not any(_BARE_START.fullmatch(part) for part in _field_requests(text)):
        return set()
    counts = Counter(hit.document_id for hit in context)
    denied = {
        h.document_id
        for h in context
        if h.document_id != fact.document_id
        and counts[h.document_id] == 1
        and _mixed_retractions(fact, h, context)
    }
    if any(h.document_id != fact.document_id and h.document_id not in denied for h in hits):
        return set()
    return denied


def _paired_field(fact: RetrievalHit, part: str, local: str) -> bool:
    """The neighboring statement must be a verified non-commencement field."""
    mention = _TITLES.match(part)
    if not mention or not re.fullmatch(r"[一-鿿]{4,}(?:办法|规定|细则|条例)", mention[1]):
        return False
    body = part[mention.end() :]
    change = _DIRECT_SUBSTITUTION.fullmatch(body)
    if not change or _UNASSERTED.search(body) or _OTHER_EVENT.search(body):
        return False
    if _AMOUNT.search(change["label"]):
        if not all(_MONEY.fullmatch(change[key]) for key in ("old", "new")):
            return False
    elif not (
        _APPLICATION_END.search(change["label"]) and _iso(change["old"]) and _iso(change["new"])
    ):
        return False
    if mention[1] == local:
        return _matching_substitution(fact, change)
    # Identify the peer's field, never verify its values using this original.
    return not _CITY.search(mention[1]) and _distinct_policy(mention[1], local)


def _paired_start_denial(
    fact: RetrievalHit, hit: RetrievalHit, context: Sequence[RetrievalHit], city: str, local: str
) -> bool:
    """Verify two whole statements, never dismiss an entire multi-field request."""
    owner = f"《{local}》"
    if hit.metadata.get("city") != city or not _plain_clarification(fact, hit, context):
        return False
    if any(k in hit.metadata for k in ("target_document_number", "target_document_version")):
        return False
    if _local_reference(fact, hit, context, denial=True) != owner:
        return False
    if any(re.search(r"(?<=\d)\s+(?=\d)", h.content) for h in (fact, hit)):
        return False
    parts = re.split("[。；;]", "".join(hit.content.split()).removesuffix("。"))
    if len(parts) != 2:
        return False
    if parts[0].startswith(owner) and (body := _local_field_clause(local, parts[1])) != parts[1]:
        parts[1] = owner + body
    for index, part in enumerate(parts):
        if part.startswith(owner) and (event := _named_event(part)) and event.denied:
            return _paired_field(fact, parts[1 - index], local)
    return False


def _start_only_context(
    text: str, hits: Sequence[RetrievalHit], context: Sequence[RetrievalHit]
) -> Sequence[RetrievalHit]:
    # Only a single, explicitly named start question can set aside the
    # pair. The change remains live for every other field and follow-up.
    if len(hits) != 1 or len(context) < 2:
        return context
    fact = hits[0]
    split = _LOCAL_TITLE.fullmatch(fact.title)
    if not split or fact.metadata.get("city") != split[1]:
        return context
    query = _PUBLISHED_BEFORE_OR_AFTER.sub("", _REQUEST.sub("", text)).rstrip("？?")
    name = f"《{fact.title}》"
    if not query.startswith(name) or not _BARE_START.fullmatch(_bare_predicate(query[len(name) :])):
        return context
    if not policy_timing(fact).supported:
        return context
    counts = Counter(h.document_id for h in context)
    return [
        h
        for h in context
        if h.document_id == fact.document_id
        or counts[h.document_id] != 1
        or not _paired_start_denial(fact, h, context, split[1], split[2])
    ]


def commencement_evidence(
    aspect: str, hits: Sequence[RetrievalHit], context: Sequence[RetrievalHit]
) -> tuple[Sequence[RetrievalHit], Sequence[RetrievalHit]]:
    """Apply the same denial rule to date candidates and their veto context."""
    direct = [hit for hit in hits if policy_timing(hit).supported]
    if len(direct) != 1:
        return hits, context
    fact = direct[0]
    title = _display_name(fact)
    if not title:
        return hits, context
    text = "".join(aspect.split())
    context = _start_only_context(text, hits, context)
    if _subject_name(text, title, fact, _number_subject(aspect)):
        denied = _denied_documents(fact, title, context)
    else:
        denied = _inherited_retractions(text, fact, hits, context)
    return (
        [hit for hit in hits if hit.document_id not in denied],
        [hit for hit in context if hit.document_id not in denied],
    )


def _continued_start(
    fact: RetrievalHit, title: str, timing: Timing, context: Sequence[RetrievalHit]
) -> bool:
    # A rejected deadline can otherwise shadow the next commencement date.
    # Recheck that event alone with the original notice's metadata.
    split = _LOCAL_TITLE.fullmatch(title)
    if not split or fact.metadata.get("city") != split[1]:
        return False
    for notice in _notices(fact, context):
        if notice.metadata.get("city") != split[1] or "本" + title[-2:] not in "".join(
            notice.content.split()
        ):
            continue
        if _local_reference(fact, notice, context) != f"《{split[2]}》":
            continue
        for field in _framed_changes(fact, notice, split[2]):
            if not _EVENT_DECISION.fullmatch(field):
                continue
            when = _DATE.search(field)
            if when and timing.kind == TimingKind.ABSOLUTE and timing.values == (_iso(when[0]),):
                continue
            scoped = replace(notice, content=f"《{split[2]}》{field}。")
            if notice_conflict(fact, timing, [scoped]):
                return True
    return False


def _commencement_conflict(
    fact: RetrievalHit, title: str, timing: Timing, context: Sequence[RetrievalHit]
) -> bool:
    if _date_correction(fact, title, timing, context):
        return True
    # A denial of one claim cannot undo a separate change. Retain all
    # ambiguous evidence and multi-part notices for the existing resolver.
    denied = _denied_documents(fact, title, context)
    relevant = [hit for hit in context if hit.document_id not in denied]
    return timing_conflict([fact], relevant) or _continued_start(fact, title, timing, relevant)


# Classify an implicit value request by the operation, answer unit and
# boundary direction. Publication years and list counts are not benefits.
_QUANTITY = re.compile(r"多少(?![年月日天个份艘人户家辆次项台]|万?分之)")
_BENEFIT_ACTION = re.compile(r"能补|补[贴助]|资助|奖补|补偿|领取")
_NONMONETARY = re.compile(
    r"比例|百分|占比|数量|年龄|多少[年月日天个份艘人户家辆次项台]|几[岁年月日]"
)
_CEILING = re.compile(r"最高|上限|至多|封顶")
_APPLICATION = re.compile(r"申请|申报|报名")
_RECEIVER_REQUEST = re.compile(r"向谁|哪个部门|哪个单位|何处受理|受理部门")
_RECEIVER = re.compile(
    r"(?:由([一-鿿]{2,24})受理|受理(?:部门|单位)(?:调整|变更|更改|改)?[为是]([一-鿿]{2,24}))"
)
_LATER_STAGE = re.compile(r"发放|拨付|领取|到账|审核|公示|审批")
_END_POINT = re.compile(r"最[晚迟]|为止|最后(?:一天|期限)")
_DURATION_FIELD = re.compile(r"船龄|车龄|工龄|树龄")
_DURATION_VALUE = re.compile(
    r"(?P<op>不超过|不得超过|不满|满|至少|不低于|超过|不足)?"
    r"(?<![0-9一二三四五六七八九十两])"
    r"(?P<years>[0-9]{1,3}|[一二三四五六七八九两]?十[一二三四五六七八九]?|[一二三四五六七八九两])年"
    r"(?P<post>以上|以下|以内)?"
)


def _asks_benefit(text: str) -> bool:
    if _AMOUNT.search(text):
        return True
    if not _BENEFIT_ACTION.search(text) or _NONMONETARY.search(text):
        return False
    return bool(_CEILING.search(text) or _QUANTITY.search(text))


def _duration_value(clause: str) -> tuple[str, float, str] | None:
    # Import here to keep the lexical verifier's evidence dependency acyclic.
    from app.rag.verification.rules import parse_chinese_number

    values = list(_DURATION_VALUE.finditer(clause))
    if len(values) != 1:
        return None
    value = values[0]
    years = value["years"]
    count = float(years) if years.isdecimal() else parse_chinese_number(years)
    if count is None:
        return None
    return (value["op"] or "", count, value["post"] or "")


def _attribute_value(clause: str, label: str) -> str | tuple[str, float, str] | None:
    if label == "受理":
        receiver = _RECEIVER.search(clause)
        return (receiver[1] or receiver[2]) if receiver else None
    return _duration_value(clause)


def _mentions_attribute(clause: str, label: str) -> bool:
    if label == "受理":
        return "受理部门" in clause or "受理单位" in clause or bool(_RECEIVER.search(clause))
    return label in clause


def _attribute_request(question: str) -> str:
    if match := _DURATION_FIELD.search(question):
        return match[0]
    if _RECEIVER_REQUEST.search(question) and ("受理" in question or _APPLICATION.search(question)):
        return "受理"
    return ""


def _attribute_updates(parts: list[str], label: str) -> Iterator[str]:
    for i, part in enumerate(parts):
        if not _mentions_attribute(part, label) or _UNASSERTED.search(part):
            continue
        if i + 1 < len(parts) and _RETRACTION.fullmatch(parts[i + 1]):
            continue
        if _CHANGE.search(part) or _WITHDRAW.search(part):
            yield part


def _attribute_changed(
    fact: RetrievalHit, title: str, context: Sequence[RetrievalHit], label: str
) -> bool:
    # Compare the requested relationship, including any bound on a duration.
    clauses = re.split(r"[。；;，,]", "".join(fact.content.split()))
    originals = {
        _attribute_value(part, label)
        for part in clauses
        if _mentions_attribute(part, label) and not _UNASSERTED.search(part)
    }
    if not originals:
        return False
    for notice in _notices(fact, context):
        for parts in _sections(notice, title, fact):
            for part in _attribute_updates(parts, label):
                value = _attribute_value(part, label)
                if value is None or originals != {value} or _WITHDRAW.search(part):
                    return True
    return False


def _veto(question: str, title: str, fact: RetrievalHit, context: Sequence[RetrievalHit]) -> bool:
    deadline = bool(
        _LIMIT.search(question)
        or (
            _APPLICATION.search(question)
            and _END_POINT.search(question)
            and not _LATER_STAGE.search(question)
        )
    )
    money = _asks_benefit(question)
    attribute = _attribute_request(question)
    if money or deadline or attribute:
        if _HISTORY.search(question):
            return False
        if attribute and _attribute_changed(fact, title, context, attribute):
            return True
        return any(
            requested and _contradicts(fact, title, kind, context, question)
            for kind, requested in ((True, money), (False, deadline))
        )
    if _OTHER_TOPIC.search(question):
        return False
    timing = policy_timing(fact)
    return timing.supported and _commencement_conflict(fact, title, timing, context)


def _query_name(text: str, title: str) -> str | None:
    """An omitted region may trigger a veto, never establish notice identity."""
    if len(title) < 3:
        return None
    if title in text:
        return title
    # Do not match a shared suffix inside a different jurisdiction's name.
    local = re.sub(r"^[一-鿿]{1,6}?[省市县区]", "", title)
    if local == title or len(local) < 6:
        return None
    prefix, found, _ = text.partition(local)
    # A collective scope can name several local policies. It can trigger
    # a check for each hit, but the notice still has to identify that hit.
    scope = _PUBLISHED_BEFORE_OR_AFTER.sub("", _REQUEST.sub("", prefix))
    collective = scope in ("各地", "各市", "各省", "各县")
    if found and (not prefix or collective or prefix.endswith(("《", "，", ",", "发布的"))):
        return local
    return None


_PUBLISHED_BEFORE_OR_AFTER = re.compile(r"^20\d{2}年?(?:以前|之前|以后|之后)发布的")


def _display_name(hit: RetrievalHit) -> str:
    """Read a heading for vetoes only. Never grant evidence or infer an issuer."""
    raw = hit.title.strip()
    # An edge annotation can disambiguate the displayed name, but the only
    # key allowed to bind another notice remains the original metadata key.
    refs = document_number_mentions(raw) if "号" in raw else []
    if len(refs) == 1 and refs[0].key:
        before, after = raw[: refs[0].start].strip(), raw[refs[0].end :].strip()
        if not before and _TITLES.fullmatch(after):
            raw = after
        elif before and (before[-1], after) in (("（", "）"), ("(", ")")):
            raw = before[:-1]
    return "".join(raw.split()).strip("《》")


_REQUEST = re.compile(r"^(?:请问|请告知|请说明|请告诉我)\s*[,，:：]?\s*")
_AUTHORITY = re.compile(r"^(?:根据|依据|按照|依照)\s*")
# A locator can follow the issuer directly. Only an explicit article
# permits a bare field or 的 without a provision verb.
# No separator is needed if a field starts immediately. The same field and
# competing-policy checks in _subject_frame apply with or without punctuation.
_LINK = r"(?:(?:中|的)?(?:所?(?:规定|要求)|所载)(?:的|中|[,，:：])?|中的)"
_FILE_RULE = re.compile(
    rf"(?:文件\s*)?(?:(?:的\s*)?(?P<article>{_ARTICLE.pattern})\s*(?:{_LINK}|[的,，:：]?)"
    rf"|{_LINK})"
)
# Search the original question only at the boundary of the full number.
_RULE_AT_NUMBER = re.compile(r"(?<=[号）)])\s*" + _FILE_RULE.pattern)
_PROVISION = re.compile(r"^(?:的)?(?:第[一二三四五六七八九十百零0-9]+条)?(?:的?规定)?[,，:：]?")


def _subject_frame(text: str, ref: NumberMention) -> bool:
    """A preposition may introduce the authority or the basis of another policy."""
    prefix = text[: ref.start].strip()
    tail = text[ref.end :].strip()
    if prefix:
        closing = {"（": "）", "(": ")", "文件（": "）", "文件(": ")"}.get(prefix)
        if not closing or not tail.startswith(closing):
            return False
        tail = tail[1:].strip()
    # “文件中规定” introduces the field, not a policy named “文件中规定”.
    # Still inspect the remainder for another policy or implementing rules.
    if frame := _FILE_RULE.match(tail):
        field = _ANNUAL_PREFIX.sub("", tail[frame.end() :].lstrip())
        return bool(
            _UNIT.match(field) or field.startswith(("补助", "补贴", "申请", "申报"))
        ) and not any(mentions(field))
    # Do not reassign a predicate that belongs to a second policy.
    return not any(mentions(_PROVISION.sub("", tail)))


def _number_subject(aspect: str) -> NumberMention | None:
    """Require one full identifier at the subject boundary, before whitespace folding."""
    if "《" in aspect or "号" not in aspect:
        return None
    text = _REQUEST.sub("", aspect.strip())
    text = _PUBLISHED_BEFORE_OR_AFTER.sub("", text).lstrip()
    text = _AUTHORITY.sub("", text)
    refs = document_number_mentions(text)
    if len(refs) != 1 or not refs[0].key:
        return None
    ref = refs[0]
    return ref if _subject_frame(text, ref) else None


def provision_terms(aspect: str) -> str:
    """Remove only grammatical scaffolding after enforcing owner and article."""
    if not (_AMOUNT.search(aspect) or _LIMIT.search(aspect)):
        return aspect
    frame = _RULE_AT_NUMBER.search(aspect)
    if not frame or not _number_subject(aspect):
        return aspect
    # Keep the full identifier, article, and all qualifiers of the field.
    return aspect[: frame.start()] + " " + (frame["article"] or "") + " " + aspect[frame.end() :]


def _citation_values(source: str, money: bool) -> set[Decimal | tuple[int, int, int]]:
    if money:
        return set(_values(source, True))
    # A separately labelled commencement or training date is not a second
    # application deadline. Retain unlabelled alternatives for ambiguity.
    return {
        value
        for part in re.split(r"[。；;，,]", source)
        if re.search(r"申请|申报|受理", part)
        or not (_OTHER_DATE.search(part) or _OTHER_EVENT.search(part))
        for value in _values(part, False)
    }


def _single_value(source: str, money: bool, aspect: str) -> bool:
    # The gate hands off a complete chunk, not an extracted number. A second
    # distinct amount (or deadline) must not ride along on the first claim.
    values = _citation_values(source, money)
    if len(values) != 1:
        return False
    value = values.pop()
    if isinstance(value, Decimal):
        return True
    year, month, day = value
    # Only a year qualifying the numbered field constrains its date. Never
    # borrow the publication year, the issuer key or a training date.
    years = _REQUESTED_YEAR.findall(aspect.rsplit("号", 1)[-1])
    if any(int(requested) != year for requested in years):
        return False
    try:
        date(2000 if year == -1 else year, month, day)
    except ValueError:
        return False
    return True


def _same_allowance(aspect: str, field: _Subject, title: str) -> bool:
    # An explicit project in the claim overrides a general title. A separate
    # sentence about another project cannot lend its qualifier to this one.
    tail = _RULE_AT_NUMBER.sub("", aspect).rsplit("号", 1)[-1].lstrip("）)，,：:的")
    period, label = _field_scope(tail)
    if _AMOUNT.search(aspect) and period and period != field.period:
        return False
    requested = _allowance(label)
    if requested and field.allowance:
        return requested == field.allowance
    if requested:
        return requested in title
    return not field.allowance or field.allowance in title


def _supports_numbered_field(aspect: str, hit: RetrievalHit) -> bool:
    """An issuer key cannot make an unrelated date, budget or draft authoritative."""
    money = bool(_AMOUNT.search(aspect))
    source = "".join(hit.content.split())
    if not _single_value(source, money, aspect):
        return False
    unit = _UNIT.search(aspect)
    program = _PROGRAM.search(aspect)
    for claim in _assertions(hit, money):
        field = claim.subject
        if not field or not _same_allowance(aspect, field, hit.title):
            continue
        if money and unit and field.unit != unit[0]:
            continue
        if program and program[0] != field.program and program[0] not in hit.title:
            continue
        if not field.program or field.program in aspect or field.program in hit.title:
            return True
    return False


def _numbered_sources(
    aspect: str, hits: Sequence[RetrievalHit], ref: NumberMention
) -> tuple[RetrievalHit, ...]:
    owners = tuple(
        h
        for h in hits
        if document_number_key(h.metadata.get("document_number")) == ref.key
        and all(n.key == ref.key for n in document_number_mentions(h.content))
        and _supports_numbered_field(aspect, h)
    )
    frame = _RULE_AT_NUMBER.search(aspect)
    if not frame or not frame["article"]:
        return owners
    # A separate introductory clause identifies the instrument here. The
    # answer gate must still check its article before the field can be cited.
    if frame[0].endswith(("，", ",", "：", ":")):
        return owners
    return _located_article(frame["article"], owners)


def _requested_field(request: str, hit: RetrievalHit, field: _Subject) -> bool:
    # Unlike affirmative support, a possible veto does not require a
    # generic request to repeat the programme named in the original.
    unit = _UNIT.search(request)
    if unit and unit[0] != field.unit:
        return False
    program = _PROGRAM.search(request)
    if program and program[0] != field.program and program[0] not in hit.title:
        return False
    return not _allowance(request) or _same_allowance(request, field, hit.title)


_FOLLOWUP = re.compile(r"^(?:请(?:问)?|并请|并)?(?:列出|说明|告知|给出)?")
_BARE_LIMIT = re.compile(
    r"(?:申请|申报|报名)?(?:什么时候|何时|哪天)?截止(?:日期|时间|日)?(?:是|为)?(?:什么时候|何时|哪天|几月几日)?"
)
_BARE_START = re.compile(
    rf"(?:{_EVENT_FIELD}(?:是|为)?(?:什么时候|何时|哪天|几月几日)?|"
    r"(?:什么时候|何时|哪天)(?:开始)?(?:施行|执行|实施|适用|生效|启用))"
)
_BARE_AMOUNT = re.compile(
    rf"(?:{_UNIT.pattern})?(?:(?:[一-鿿]{{0,16}}?补[贴助](?:标准|金额)|金额)"
    r"(?:是|为)?(?:多少(?:元)?)?|(?:申请|能补|能领|领取|补贴|补助)?多少(?:钱|元)?)"
)


def _bare_predicate(text: str) -> str:
    """A split follow-up may retain its selected pool but lose the label."""
    request = _FOLLOWUP.sub("", text, count=1)
    if _BARE_LIMIT.fullmatch(request) or _BARE_START.fullmatch(request):
        return request
    if _BARE_AMOUNT.fullmatch(request) and _asks_benefit(request) and not _HISTORY.search(request):
        return request
    return ""


_FIELD_SEPARATOR = re.compile(r"以及|和|与|及|[、，,]")


def _field_requests(text: str) -> tuple[str, ...]:
    """Split only a complete enumeration of field questions, never its evidence."""
    if _FIELD_SEPARATOR.search(text) and not _HISTORY.search(text):
        requests = tuple(_bare_predicate(part) for part in _FIELD_SEPARATOR.split(text))
        if all(requests):
            return requests
    return (request,) if (request := _bare_predicate(text)) else ()


def _followup_veto(
    request: str, hits: Sequence[RetrievalHit], context: Sequence[RetrievalHit]
) -> bool:
    # Reuse only the originals passed by the requirement resolver. Never
    # promote a notice, or search a different subject's context for a source.
    for fact in hits:
        title = _display_name(fact)
        if not title:
            continue
        if _BARE_START.fullmatch(request):
            if _veto(request, title, fact, context):
                return True
        elif _contradicts(fact, title, _asks_benefit(request), context, request, detached=True):
            return True
    return False


def _quoted_transition(request: str, sentence: str, competing: bool) -> bool:
    """Only exclude an isolated report, never a provision with a reference."""
    mention = _TITLES.match(sentence)
    if not mention:
        return False
    statement = sentence[mention.end() :]
    if _RETRACTION.search(statement) or _DENIED_EVENT.fullmatch("@" + statement):
        return True
    if not competing or not _CHANGE.search(statement):
        return False
    # A direct new value is still eligible. An old-to-new transition or
    # a change to a different field must not join an independent original
    # solely on the strength of words in the quoted instrument's title.
    if _BARE_START.fullmatch(request):
        return not (_OTHER_EVENT.search(statement) and len(_values(statement, False)) == 1)
    return not _single_value(statement, _asks_benefit(request), request)


def _followup_original(request: str, hit: RetrievalHit) -> bool:
    if _BARE_START.fullmatch(request):
        return policy_timing(hit).supported
    money = _asks_benefit(request)
    if not _single_value("".join(hit.content.split()), money, request):
        return False
    return any(
        claim.subject and _requested_field(request, hit, claim.subject)
        for claim in _assertions(hit, money)
    )


def _reported_sentence(sentence: str) -> bool:
    mention = _TITLES.match(sentence)
    if not mention:
        return False
    clauses = re.split("[，,]", sentence[mention.end() :])
    return all(_declined_clause(part) or _disputed_transition(part) for part in clauses)


def _verdict_only(hit: RetrievalHit) -> bool:
    if "《" not in hit.content:
        return False
    text = "".join(hit.content.split())
    if not _UNASSERTED.search(text):
        return False
    sentences = text.removesuffix("。").split("。")
    return all(_reported_sentence(part) for part in sentences)


def _amount_subject(text: str) -> tuple[str, str] | None:
    """A quoted instrument and its own field, not a list, history or comparison."""
    text = _PUBLISHED_BEFORE_OR_AFTER.sub("", _REQUEST.sub("", text))
    title = _TITLES.match(text)
    if not title or not re.fullmatch(r"[一-鿿]{4,}(?:办法|规定|条例|细则|方案)", title[1]):
        return None
    request = _bare_predicate(text[title.end() :].removeprefix("的").rstrip("？?"))
    return (title[1], request) if _BARE_AMOUNT.fullmatch(request) else None


def _amount_identities(name: str, hit: RetrievalHit) -> set[str]:
    split = _LOCAL_TITLE.fullmatch(name)
    city = hit.metadata.get("city")
    if split:
        if city and city != split[1]:
            return set()
        return {name, split[2]} if city == split[1] else {name}
    if isinstance(city, str) and city and not _CITY.search(name):
        return {name, city + name}
    return {name}


def _amount_parts(text: str, names: set[str], owner: bool) -> Iterator[str]:
    """A named clause may own one typed continuation, not an interpolated title."""
    prior = ""
    denied = False
    for sentence in re.split("[。；;！？]", text):
        match = _TITLES.search(sentence)
        if match:
            # A new subject ends the heading's default scope, even if the
            # mention is malformed or cannot itself authorize a field.
            owner = False
            prior = ""
            if match[1] not in names or not _independent_subject(sentence):
                continue
            prior = match[1]
            yield sentence[match.end() :]
        elif owner:
            # Only a typed field immediately following a denied transition
            # can be an explicit correction by the same original.
            if denied and sentence.startswith("实际") and _UNIT.match(sentence, 2):
                sentence = sentence[2:]
            denied = bool(_DENIED_SUBSTITUTION.fullmatch(sentence))
            yield sentence
        elif prior:
            continuation = _local_field_clause(prior, sentence)
            prior = ""
            if continuation != sentence:
                yield continuation
            elif sentence.startswith("实际"):
                yield sentence.removeprefix("实际")


_AMOUNT_HEADING = re.compile(r"关于(?:调整|变更)《([^《》]+)》的(?:通知|公告)")
_AMOUNT_BASIS = re.compile(r"(?:根据|依据)《([^《》]+)》(?:有关)?规定[，,]")
_EXPLICIT_AMOUNT = re.compile(
    rf"(?:{_UNIT.pattern})?(?P<item>[一-鿿]{{0,18}}?补[贴助])(?:标准|金额)"
    rf"(?:为|(?:由{_MONEY.pattern})?(?:调整为|变更为|改为)){_MONEY.pattern}"
)


def _authority_amount(hit: RetrievalHit, names: set[str], request: str, text: str) -> bool:
    """Require a complete field, a sole authority and no unparsed remainder."""
    heading = "".join(hit.title.split())
    target = _AMOUNT_HEADING.fullmatch(heading)
    basis = _AMOUNT_BASIS.match(text)
    if basis:
        if heading not in ("情况说明", "情况公告", "说明"):
            return False
        target = basis
        text = text[basis.end() :]
    field = _EXPLICIT_AMOUNT.fullmatch(text)
    if not target or target[1] not in names or not field or field["item"] not in target[1]:
        return False
    return _affirmative_clause(hit, request, text)


def _affirmative_clause(hit: RetrievalHit, request: str, body: str) -> bool:
    claims = [c for c in _claims(_original_parts(body), True) if c.values]
    if len(claims) != 1 or claims[0].values != _values(body, True):
        return False
    field = claims[0].subject
    return bool(field and _requested_field(request, hit, field))


def _affirmed_amount(hit: RetrievalHit, names: set[str], request: str) -> bool:
    """A notice can state a new value, but cannot lend it from a different decision."""
    if _DRAFT.search(hit.title) or re.search(r"(?<=\d)\s+(?=\d)", hit.content):
        return False
    text = "".join(hit.content.split()).removesuffix("。")
    if re.search(r"(?:以上|上述|前述|均|全部)", text) and _UNASSERTED.search(text):
        return False
    if _authority_amount(hit, names, request, text):
        return True
    parts = []
    for part in re.split("[。；;]", text):
        if _RETRACTION.fullmatch(part):
            return False
        lead = re.split("[，,]", part, maxsplit=1)
        if len(lead) == 2 and _CONNECTIVE.fullmatch(lead[0]):
            part = lead[1]
        parts.append(part)
    return _sole_amount(hit, names, request, "。".join(parts))


def _sole_amount(hit: RetrievalHit, names: set[str], request: str, text: str) -> bool:
    valid = 0
    covered = 0
    for body in _amount_parts(text, names, _amount_owner(hit, names)):
        if not _MONEY.search(body):
            continue
        covered += len(_values(body, True))
        if _declined_clause(body):
            continue
        if not _affirmative_clause(hit, request, body):
            return False
        valid += 1
    return valid == 1 and covered == len(_values(text, True))


def _amount_owner(hit: RetrievalHit, names: set[str]) -> bool:
    title = _display_name(hit)
    if title in names:
        return True
    # Preserve known issuing wrappers, never an adjustment with the same name.
    issued = _ISSUE.fullmatch(title)
    if not issued or issued[1] not in names:
        return False
    issuer = _ISSUING_CITY.match(title)
    return not issuer or hit.metadata.get("city") == issuer[1]


def _named_amount_sources(
    hits: Sequence[RetrievalHit], name: str, request: str
) -> Sequence[RetrievalHit]:
    sources = []
    for hit in hits:
        names = _amount_identities(name, hit)
        if not names:
            continue
        if _affirmed_amount(hit, names, request):
            sources.append(hit)
    return sources if len({h.document_id for h in sources}) == 1 else ()


def _followup_sources(aspect: str, hits: Sequence[RetrievalHit]) -> Sequence[RetrievalHit]:
    text = "".join(aspect.split())
    # Named and detached field requests must agree when the original is
    # missing. A quoted verdict alone supplies neither the old nor new value.
    predicate = _TITLES.sub("", text)
    if _asks_benefit(predicate) or _LIMIT.search(predicate):
        hits = tuple(h for h in hits if not _verdict_only(h))
    if subject := _amount_subject(text):
        return _named_amount_sources(hits, *subject)
    request = _bare_predicate(text)
    if not request:
        return hits
    originals = {h.document_id for h in hits if _followup_original(request, h)}
    result = []
    for hit in hits:
        competing = bool(originals) and originals != {hit.document_id}
        parts = "".join(hit.content.split()).removesuffix("。").split("。")
        if not all(_quoted_transition(request, part, competing) for part in parts):
            result.append(hit)
    return result


def _start_retraction(hit: RetrievalHit) -> bool:
    return _retracted_claim(hit) or any(event.denied for event in _parallel_events(hit))


def provision_evidence(aspect: str, hits: Sequence[RetrievalHit]) -> Sequence[RetrievalHit]:
    """Apply a detached article qualifier to the selected instrument as well."""
    owners = _followup_sources(aspect, direct_sources(aspect, hits))
    # Implicit start queries skip commencement_evidence. A retraction can
    # neither supply a date on its own nor ride along with the real source.
    if _IMPLICIT_START.search(aspect):
        owners = tuple(hit for hit in owners if not _start_retraction(hit))
    money = bool(_AMOUNT.search(aspect))
    if not owners or not (money or _LIMIT.search(aspect)) or not _number_subject(aspect):
        return owners
    frame = _RULE_AT_NUMBER.search(aspect)
    if frame and frame["article"] and frame[0].endswith(("，", ",", "：", ":")):
        owners = _located_article(frame["article"], owners)
    if len(owners) > 1:
        values = {
            value for h in owners for value in _citation_values("".join(h.content.split()), money)
        }
        if len(values) != 1:
            return ()
    return owners


def _located_article(article: str, owners: Sequence[RetrievalHit]) -> tuple[RetrievalHit, ...]:
    # A mention, a sub-article or a mixed fragment is not a located article.
    return tuple(
        h
        for h in owners
        if re.match(rf"^\s*{article}(?!\s*之)\s+", h.content)
        and _ARTICLE.findall(h.content) == [article]
    )


def direct_sources(aspect: str, hits: Sequence[RetrievalHit]) -> Sequence[RetrievalHit]:
    """A document mentioned in the body cannot supply the numbered instrument's facts."""
    if not (_AMOUNT.search(aspect) or _LIMIT.search(aspect)):
        return hits
    ref = _number_subject(aspect)
    if ref:
        return _numbered_sources(aspect, hits, ref)
    # The normal subject pool may still contain other notices when the
    # catalogue displays the policy name with its number attached.
    text = "".join(aspect.split())
    owners = [
        h for h in hits if (title := _display_name(h)) and text.startswith((title, f"《{title}》"))
    ]
    if len({h.document_id for h in owners}) != 1:
        return hits
    first = owners[0]
    if not document_number_key(first.metadata.get("document_number")):
        return hits
    if _display_name(first) == "".join(first.title.split()):
        return hits
    return tuple(h for h in hits if h.document_id == first.document_id)


def _subject_name(
    text: str, title: str, hit: RetrievalHit, ref: NumberMention | None
) -> str | None:
    if name := _query_name(text, title):
        return name
    if ref and ref.key == document_number_key(hit.metadata.get("document_number")):
        return "".join(ref.raw.split())
    return None


_EDITION_TEXT = r"(?:试行|暂行|(?:20[0-9]{2}年)?修订(?:版)?)"
_EDITION = re.compile(rf"[（(]({_EDITION_TEXT})[）)]$")
_PRINTED_EDITION = re.compile(rf"《([^《》]+?)(》)?[（(]({_EDITION_TEXT})[）)](?(2)|》)")
_ISSUE = re.compile(r"(?:[一-鿿]{0,40}关于)?印发《([^《》]+)》的通知")
_ISSUING_CITY = re.compile(r"([一-鿿]{1,12}?[市县区])(?:人民政府)?关于印发")
_POSSIBLE_START = re.compile(
    rf"(?:自|从){_DATE.pattern}起(?:[^。，；]{{0,5}})(?:适用|试行|{_OTHER_EVENT.pattern})"
)


def _timing_titles(hit: RetrievalHit) -> tuple[str, ...]:
    """Keep edition text intact even if printed outside the book-title marks."""
    issued = _ISSUE.fullmatch("".join(hit.title.split()))
    label = issued[1] if issued else _display_name(hit)
    edition = _EDITION.search(label)
    if not edition:
        # A city in the issuing heading can qualify an otherwise bare title.
        # Retain the bare form too. This view is never sent to the generator.
        if issued and not _LOCAL_TITLE.fullmatch(label):
            city = _ISSUING_CITY.match(hit.title)
            if city and hit.metadata.get("city") in (None, city[1]):
                return (city[1] + label, label)
        return (label,)
    stem = label[: edition.start()].removesuffix("》")
    return (f"{stem}（{edition[1]}）", stem)


def _edition_view(notice: RetrievalHit) -> RetrievalHit:
    """Qualifiers belong to the named policy, not to the operation after it."""

    def normalize(text: str) -> str:
        return _PRINTED_EDITION.sub(r"《\1（\3）》", text)

    return replace(notice, title=normalize(notice.title), content=normalize(notice.content))


def _local_event(
    target: RetrievalHit, notice: RetrievalHit, timing: Timing, context: Sequence[RetrievalHit]
) -> bool:
    """An isolated notice can omit the city only for a unique, same-source policy."""
    name = _local_reference(target, notice, context)
    if not name:
        return False
    body = _local_transition(notice, name[1:-1])
    if body:
        return _changes_event(body, timing)
    # A partial denial, double negation or additional clause cannot retract
    # an otherwise explicit change. Do not infer a change from a heading.
    lead, found, rest = "".join(notice.content.split()).partition(name)
    if not found or not _LOCAL_FRAME.fullmatch(lead):
        return False
    return bool(re.match(_EVENT_FIELD + _DATE_ACTION, rest))


def _bound_event(
    target: RetrievalHit, notice: RetrievalHit, timing: Timing, context: Sequence[RetrievalHit]
) -> bool:
    # A generic heading about commencement can accompany an application
    # deadline or another policy. Never infer this alias from the heading.
    if _local_event(target, notice, timing, context):
        return True
    return any(
        _changes_event(part, timing)
        for section in _sections(notice, target.title, target)
        for part in section
    )


def _alias_conflict(hit: RetrievalHit, title: str, context: Sequence[RetrievalHit]) -> bool:
    target = replace(hit, title=title)
    timing = policy_timing(target)
    # A lexical answer can still quote an old date when the formal timing
    # parser cannot certify the provision. Such a date never becomes a fact.
    if not timing.supported and not _POSSIBLE_START.search("".join(hit.content.split())):
        return False
    if _date_correction(target, title, timing, context):
        return True
    denied = _denied_documents(target, title, context) if timing.supported else set()
    changes = [
        notice
        for notice in _notices(target, context)
        if notice.document_id not in denied and _bound_event(target, notice, timing, context)
    ]
    return bool(changes) and notice_conflict(target, timing, changes)


def _timing_alias(aspect: str, hit: RetrievalHit, context: Sequence[RetrievalHit]) -> bool:
    """A shortened heading may veto a date, never supply affirmative support."""
    if not _IMPLICIT_START.search(aspect):
        return False
    titles = _timing_titles(hit)
    name = _query_name(_REQUEST.sub("", aspect), titles[-1])
    if not name or _OTHER_TOPIC.search(aspect.replace(name, "")):
        return False
    if _EDITION.search(titles[0]):
        context = tuple(_edition_view(h) for h in context)
    return any(_alias_conflict(hit, title, context) for title in titles)


def revised_fact(
    aspect: str, hits: Sequence[RetrievalHit], context: Sequence[RetrievalHit]
) -> bool:
    text = "".join(aspect.split())
    context = _start_only_context(text, hits, context)
    if any(_followup_veto(request, hits, context) for request in _field_requests(text)):
        return True
    ref = _number_subject(aspect)
    # An unresolved alias can leave the positive evidence pool empty. Diagnose
    # a real conflict before returning "missing", without promoting any of
    # those contextual hits into evidence for generation.
    for hit in hits or context:
        if hits and _timing_alias(text, hit, context):
            return True
        title = _display_name(hit)
        name = _subject_name(text, title, hit, ref)
        if not name or not title:
            continue
        if not hits and name == title:
            continue
        # The catalogue number cannot override a different number printed
        # on the instrument itself. Never infer a missing key from its title.
        if conflicting_heading_number(hit.title, hit.metadata.get("document_number")):
            return True
        question = text.replace(f"《{name}》", "").replace(name, "").strip("，,")
        if _veto(question, title, hit, context):
            return True
    return False

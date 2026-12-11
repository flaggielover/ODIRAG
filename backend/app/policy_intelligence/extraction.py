"""Rule-based extraction of policy facts and relations with evidence spans.

``PolicyFactExtractor.extract`` reads one document (a notice, a normative
document or an interpretation page) and returns a :class:`PolicyRecord` for
its *subject policy*:

subject          the policy the text is about: the 《title》 introduced with
                 "以下简称", else the 《title》 in the page title, else the title
document_number  文号 bound to the subject (header of a notice, or 《subject》 + 文号 in brackets)
issuers          header "X关于…的通知", signature "X 2025年6月13日", or
                 "X印发/制定/出台了《subject》"
issued_on        signature date or "DATE X颁布/印发《subject》" (stated)
page_published   the "发布时间" header of a web page - never used as issued_on
effective_on     "自DATE起施行/实施/执行"; "自印发之日起施行" -> derived from issued_on
validity_years   "有效期N年"; expires_on stated ("有效期至DATE") or derived
admin_level      from the issuers' names (national / provincial / municipal)
interpreter      "由X(负责)解释"
scope            "适用于X"
precedence_rule  "与…不一致的 ... 以X为准" (the only basis for resolving a conflict)
relations        repeals ("《A》同时废止"), based_on ("在《A》…基础上"), revises,
                 legal_basis ("根据/依据《A》")

Only statements are extracted; nothing is guessed. A field that the text does
not state is simply absent (``unknown``).
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from datetime import date

from app.policy_intelligence.models import (
    Evidence,
    FactStatus,
    PolicyFact,
    PolicyRecord,
    PolicyRelation,
    RelationKind,
)

CJK = "一-鿿"
_CN_DIGIT = "〇零一二三四五六七八九"
_CN_SMALL = r"(?:[一二三]?十[一二三四五六七八九]?|[一二三四五六七八九])"


def date_pattern(tag: str = "", *, iso: bool = False) -> str:
    """A date regex whose group names carry ``tag`` (patterns may hold several dates)."""

    arabic = rf"(?P<y{tag}>\d{{4}})\s*年\s*(?P<m{tag}>\d{{1,2}})\s*月\s*(?P<d{tag}>\d{{1,2}})\s*日"
    chinese = (
        rf"(?P<cy{tag}>[{_CN_DIGIT}]{{4}})年(?P<cm{tag}>{_CN_SMALL})月(?P<cd{tag}>{_CN_SMALL})日"
    )
    numeric = rf"|(?P<iy{tag}>\d{{4}})-(?P<im{tag}>\d{{1,2}})-(?P<id{tag}>\d{{1,2}})" if iso else ""
    return rf"(?:{arabic}|{chinese}{numeric})"


DATE = date_pattern()
ISO = r"(?P<iy>\d{4})-(?P<im>\d{1,2})-(?P<id>\d{1,2})"
_DATE = re.compile(DATE)
_TITLE = re.compile(r"《(?P<t>[^《》]{2,80})》")
_ALIAS = re.compile(
    r"《(?P<t>[^《》]{2,80})》\s*[（(]"
    r"(?P<paren>[^（）()]{0,80}?以下(?:简称|统称)[^（）()]{0,30})[）)]"
)
_NUMBER = re.compile(
    rf"[{CJK}]{{1,12}}〔\d{{4}}〕\d+号|[{CJK}]{{2,14}}令第\d+号|DB\d+/T\s?\d+-\d{{4}}"
)
DOCUMENT_NUMBER = _NUMBER
_JOINER = re.compile(r"(?<=[会厅室局府行心院部委署司办）)])(?:和|会同|联合|牵头)")
_ORG_SUFFIX = (
    r"(?:委员会|办公厅|办公室|总局|政府|银行|分行|中心|分院|部|厅|局|委|署|司|办)(?![法理])"
)
_ORG = rf"[{CJK}（）()]{{2,30}}?{_ORG_SUFFIX}"
_ORG_NOTE = r"(?:[（(][^（）()]{1,12}[）)])?"  # a bracketed alias after a body name
_ORG_LIST = rf"{_ORG}{_ORG_NOTE}(?:\s*[、和与及]?\s*{_ORG}{_ORG_NOTE}){{0,24}}"
_EFFECTIVE = re.compile(
    rf"(?:(?:自|于|将于|从)\s*{date_pattern('a', iso=True)}\s*(?:起)?"
    rf"|{date_pattern('b', iso=True)}\s*起)"
    r"\s*(?:正式)?(?:开始)?(?P<verb>施行|实施|执行|生效|试行)"
    rf"|(?P<label>施行|实施|生效)(?:日期|时间)\s*(?:为|是|：|:)\s*{date_pattern('c', iso=True)}"
)
_EFFECTIVE_ON_ISSUE = re.compile(r"自(?:印发|发布|公布)之日起(?:施行|实施|执行|生效)")
_VALIDITY = re.compile(r"有效期(?:为)?\s*(?P<n>\d{1,2}|[一二两三四五六七八九十])\s*年")
_VALID_UNTIL = re.compile(rf"有效期(?:至|到)\s*{DATE}")
_PAGE_PUBLISHED = re.compile(rf"发布时间[：:]\s*{ISO}")
_SIGNATURE_DATE = re.compile(rf"{DATE}(?=\s*(?:$|[{CJK}《]|（))")
_NARRATIVE_ISSUE = re.compile(
    rf"{DATE}\s*[，,]?\s*(?P<issuer>{_ORG_LIST})?\s*"
    rf"(?:等[\d一二三四五六七八九十]+(?:个)?部门(?:[（(][^）)]{{0,6}}[）)])?)?"
    rf"(?:联合|正式)?(?:公告)?(?:颁布|印发|发布|出台)了?[^。《]{{0,24}}《(?P<t>[^《》]{{2,80}})》"
)
_ISSUER_VERB = re.compile(
    rf"(?P<issuer>{_ORG_LIST})(?:[^，。《》]{{0,24}}?)"
    rf"(?:联合)?(?:印发|制定|出台|修订|颁布|发布)了?(?:[^。《]{{0,6}})《(?P<t>[^《》]{{2,80}})》"
)
_HEADER_NOTICE = re.compile(r"关于(?:联合)?印发\s*《(?P<t>[^《》]{2,80})》")
_INTRODUCER = re.compile(r"(?:制定|印发|出台|颁布|发布|修订)了?[^。《]{0,24}$")
_LEAD_NOTICE = re.compile(r"(?:等[\d一二三四五六七八九十]+(?:个)?部门)?关于")
_SUBJECT_NOTICE = re.compile(
    r"(?:关于印发\s*|(?:制定|编制|起草|修订)了?)《(?P<t>[^《》]{2,80})》(?:的通知|[，,]?\s*现(?:予|将其)?印发)"
    r"|《(?P<t2>[^《》]{2,80})》[^。《]{0,20}?现(?:予|将其)?印发给你们"
)
_INTERPRETER = re.compile(rf"由(?P<x>{_ORG})(?:负责)?(?:归口和|归口)?解释|(?P<y>{_ORG})负责解释")
_SCOPE = re.compile(r"适用于(?P<x>[^。；;]{2,60})")
_PRECEDENCE = re.compile(
    r"(?:与|同)(?P<other>[^。]{0,40}?)(?:规定)?不一致的[^。]{0,10}?以(?P<winner>[^。，,]{2,40}?)为准"
)
_REPEAL = re.compile(
    r"(?:原)?《(?P<t>[^《》]{2,80})》\s*(?:[（(](?P<paren>[^（）()]{0,80})[）)])?\s*"
    r"(?:同时|即行|自行|一并)?(?:废止|失效|停止执行)"
)
_BASED_ON = re.compile(
    r"在[^。]{0,24}?《(?P<t>[^《》]{2,80})》\s*(?:[（(](?P<paren>[^（）()]{0,80})[）)])?"
    r"[^。]{0,24}?基础上"
)
_REVISES = re.compile(r"(?:修订了|新修订的|修订后的)\s*《(?P<t>[^《》]{2,80})》")
_BASIS = re.compile(
    r"(?:根据|依据|按照|贯彻落实)[^。《，,；;]{0,30}?《(?P<t>[^《》]{2,80})》"
    r"\s*(?:[（(](?P<paren>[^（）()]{0,80})[）)])?"
)
_CN_DIGITS = dict(zip("一二两三四五六七八九", (1, 2, 2, 3, 4, 5, 6, 7, 8, 9), strict=True))
_PROVINCIAL = re.compile(r"省|自治区|^(?:北京|上海|天津|重庆)市|^[^部]{2,8}厅$|四川|兵团")
_MUNICIPAL = re.compile(r"(?<!城)市(?!场)|州(?:人民)?政府|成都")
_NATIONAL = re.compile(
    r"^(?:国务院|中共中央|全国|国家|中国|海关总署)|部(?:办公厅)?$|总局$|总署$|国资委"
)


def normalize_title(title: str) -> str:
    text = re.sub(r"\s+", "", title.strip("《》"))
    return text.replace("(", "（").replace(")", "）").replace("—", "-").replace("－", "-")


_CN_VALUE = {ch: (0 if ch in "〇零" else "一二三四五六七八九".index(ch) + 1) for ch in _CN_DIGIT}


def _cn_small(text: str) -> int:
    """一 .. 三十一 written with 十."""

    if "十" not in text:
        return _CN_VALUE.get(text, 0)
    tens, _, ones = text.partition("十")
    return (_CN_VALUE[tens] if tens else 1) * 10 + (_CN_VALUE[ones] if ones else 0)


def _date(match: re.Match[str]) -> date | None:
    groups = {name: value for name, value in match.groupdict().items() if value is not None}
    try:
        for name, value in groups.items():
            kind = re.match(r"(c|i)?y(\w*)$", name)
            if kind is None:
                continue
            prefix, tag = kind.group(1) or "", kind.group(2)
            month, day = groups[f"{prefix}m{tag}"], groups[f"{prefix}d{tag}"]
            if prefix == "c":
                year = int("".join(str(_CN_VALUE[ch]) for ch in value))
                return date(year, _cn_small(month), _cn_small(day))
            return date(int(value), int(month), int(day))
    except (ValueError, KeyError):
        return None
    return None


def add_years_minus_one_day(start: date, years: int) -> date:
    """Last day of a validity of ``years`` years starting on ``start``."""

    year = start.year + years
    day = min(start.day, calendar.monthrange(year, start.month)[1])
    end = date(year, start.month, day)
    return date.fromordinal(end.toordinal() - 1)


def _issuers(raw: str) -> list[str]:
    """Split an issuer list; "财 政 部" style spaced signatures are re-joined."""

    found: list[str] = []
    pending = ""
    for token in re.split(r"[\s、与及]+", raw.strip()):
        if not token:
            continue
        if len(token) == 1:
            pending += token
            if re.search(rf"{_ORG_SUFFIX}$", pending):
                found.append(pending)
                pending = ""
            continue
        pending = ""
        # "和" joins two bodies only right after a complete body name
        # "和/会同/联合" join two bodies only right after a complete body name
        found.extend(part for part in re.split(_JOINER, token) if part)
    names = [re.sub(r"[（(][^）)]*$|等[^、]*$", "", name) for name in found]
    return [
        name
        for name in names
        if len(name) >= 2 and re.search(rf"{_ORG_SUFFIX}$", re.sub(r"[（(][^）)]*[）)]$", "", name))
    ]


def _issuer_prefix(text: str, end: int) -> tuple[int, list[str]] | None:
    """Issuing bodies written right before ``end`` (a 关于印发 header or a signature date).

    Takes the longest run of whitespace- or 、-separated tokens before ``end``
    that parses completely as body names; returns its start offset and names.
    """

    window_start = max(0, end - 240)
    segment = re.split(r"[。：:；;！？，,》）)\]】\n]", text[window_start:end])[-1]
    offset = end - len(segment)
    boundaries = [0] + [m.end() for m in re.finditer(r"[\s、]+", segment)]
    for boundary in boundaries:
        tail = segment[boundary:].strip()
        if not tail:
            return None
        names = _issuers(tail)
        compact = _JOINER.sub("", re.sub(r"[\s、]", "", tail))
        if names and "".join(names) == compact:
            return offset + boundary, names
    return None


def _level(issuer: str) -> str | None:
    if _PROVINCIAL.search(issuer):
        return "provincial"
    if _MUNICIPAL.search(issuer):
        return "municipal"
    if _NATIONAL.search(issuer):
        return "national"
    return None


def _admin_level(issuers: list[str]) -> str | None:
    """Administrative level of the lead (first-named) issuer."""

    return _level(issuers[0]) if issuers else None


class PolicyFactExtractor:
    name = "policy-facts-v1"

    def extract(
        self, document_id: str, text: str, *, title: str = "", kind: str | None = None
    ) -> PolicyRecord:
        match: re.Match[str] | None
        subject, aliases = self._subject(text, title)
        record = PolicyRecord(document_id, subject)
        mentions = {normalize_title(subject), *aliases}

        def evidence(match: re.Match[str], start: int | None = None) -> Evidence:
            begin = match.start() if start is None else start
            return Evidence(document_id, begin, match.end(), text[begin : match.end()])

        def put(name: str, value: object, ev: Evidence, rule: str, note: str | None = None) -> None:
            if name not in record.facts:
                record.facts[name] = PolicyFact(name, value, FactStatus.STATED, (ev,), rule, note)

        def about_subject(position: int) -> bool:
            """The nearest 《title》 before ``position`` in the sentence is the subject."""

            sentence_start = max(text.rfind(mark, 0, position) for mark in "。；！？\n") + 1
            titles = list(_TITLE.finditer(text, sentence_start, position))
            return not titles or normalize_title(titles[-1].group("t")) in mentions

        # 文号
        for match in _ALIAS.finditer(text):
            if normalize_title(match.group("t")) in mentions:
                number = _NUMBER.search(match.group("paren"))
                if number:
                    put("document_number", number.group(0), evidence(match), "title_paren_number")
        header = _NUMBER.search(text[:200])
        if header and kind in {"administrative_notice", "normative_document", None}:
            before = text[: header.start()]
            if not before.rstrip().endswith(("（", "(")) and "《" not in before[-3:]:
                put("document_number", header.group(0), evidence(header), "header_number")

        # issuers and issue date
        for match in _HEADER_NOTICE.finditer(text[:600]):
            if normalize_title(match.group("t")) in mentions:
                if found := _issuer_prefix(text, match.start()):
                    begin, issuers = found
                    put("issuers", issuers, evidence(match, begin), "notice_header_issuer")
                break
        if (match := _LEAD_NOTICE.search(text, 0, 240)) and (
            found := _issuer_prefix(text, match.start())
        ):
            begin, issuers = found
            if not text[:begin].strip():  # the text opens with "X关于…"
                put("issuers", issuers, evidence(match, begin), "lead_header_issuer")
        signatures = [
            (found, match)
            for match in _SIGNATURE_DATE.finditer(text)
            if (found := _issuer_prefix(text, match.start())) is not None
        ]
        if signatures and kind != "interpretation":
            (begin, issuers), last = signatures[-1]
            if (issued := _date(last)) is not None:
                put("issued_on", issued, evidence(last, begin), "signature_date")
                put("issuers", issuers, evidence(last, begin), "signature_issuer")
        for match in _NARRATIVE_ISSUE.finditer(text):
            if normalize_title(match.group("t")) in mentions and (issued := _date(match)):
                put("issued_on", issued, evidence(match), "narrative_issue_date")
                if match.group("issuer"):
                    put("issuers", _issuers(match.group("issuer")), evidence(match), "narrative")
        for match in _ISSUER_VERB.finditer(text):
            if normalize_title(match.group("t")) in mentions:
                issuers = _issuers(match.group("issuer"))
                if issuers:
                    put("issuers", issuers, evidence(match), "issuer_verb")
                break
        if (match := _PAGE_PUBLISHED.search(text)) and (published := _date(match)):
            put(
                "page_published",
                published,
                evidence(match),
                "page_header",
                "publication time of the web page, not the issue date of the policy",
            )

        # effective date and validity
        for match in _EFFECTIVE.finditer(text):
            if about_subject(match.start()) and (effective := _date(match)) is not None:
                verb = match.group("verb") or match.group("label")
                put("effective_on", effective, evidence(match), f"effective_{verb}")
                break
        if "effective_on" not in record.facts and (match := _EFFECTIVE_ON_ISSUE.search(text)):
            issued_fact = record.get("issued_on")
            if issued_fact is not None:
                record.facts["effective_on"] = PolicyFact(
                    "effective_on",
                    issued_fact.value,
                    FactStatus.DERIVED,
                    (evidence(match), *issued_fact.evidence),
                    "effective_on_issue_date",
                    "自印发之日起施行: effective date = stated issue date",
                )
            else:
                put("effective_rule", match.group(0), evidence(match), "effective_on_issue")
        for match in _VALIDITY.finditer(text):
            if about_subject(match.start()):
                raw = match.group("n")
                years = int(raw) if raw.isdigit() else _CN_DIGITS.get(raw, 10)
                put("validity_years", years, evidence(match), "validity_years")
                break
        if (match := _VALID_UNTIL.search(text)) and (until := _date(match)):
            put("expires_on", until, evidence(match), "valid_until")
        effective_fact = record.get("effective_on")
        years_fact = record.get("validity_years")
        if "expires_on" not in record.facts and effective_fact and years_fact:
            record.facts["expires_on"] = PolicyFact(
                "expires_on",
                add_years_minus_one_day(effective_fact.value, years_fact.value),
                FactStatus.DERIVED,
                effective_fact.evidence + years_fact.evidence,
                "effective_plus_validity",
                "推算：生效日加有效期年数减一日；原文未写明到期日",
            )

        # level, interpreter, scope
        issuers_fact = record.get("issuers")
        if issuers_fact is not None and (level := _admin_level(issuers_fact.value)):
            record.facts["admin_level"] = PolicyFact(
                "admin_level",
                level,
                FactStatus.DERIVED,
                issuers_fact.evidence,
                "issuer_names",
                "level of the issuing bodies, read from their names",
            )
        if match := _INTERPRETER.search(text):
            put("interpreter", match.group("x") or match.group("y"), evidence(match), "interpreter")
        if match := _SCOPE.search(text):
            put("scope", match.group("x").strip(), evidence(match), "applies_to")
        if match := _PRECEDENCE.search(text):
            put(
                "precedence_rule",
                {"other": match.group("other").strip(), "prevails": match.group("winner")},
                evidence(match),
                "explicit_precedence",
                "only an explicit statement like this settles which text prevails",
            )

        # relations
        self._relations(record, text, mentions, evidence)
        return record

    # ------------------------------------------------------------------ #
    @staticmethod
    def _subject(text: str, title: str) -> tuple[str, set[str]]:
        """Pick the subject policy and its short names.

        Order: the 《title》 in the page title; the 《title》 that an issuing verb
        introduces with "以下简称"; the 《title》 of "关于印发《T》的通知" or
        "制定了《T》 ... 现印发"; the first "以下简称" title; the page title.
        A predecessor named with "以下简称" (e.g. 《暂行办法》) is not the subject.
        """

        aliases: dict[str, set[str]] = {}
        introduced: list[str] = []
        for match in _ALIAS.finditer(text):
            name = normalize_title(match.group("t"))
            short = re.search(
                r"以下(?:简称|统称)\s*(?:《(?P<a>[^》]+)》|(?P<b>[^，,、）)]{2,12}))",
                match.group("paren"),
            )
            if short:
                aliases.setdefault(name, set()).add(
                    normalize_title(short.group("a") or short.group("b"))
                )
            if _INTRODUCER.search(text[: match.start()]):
                introduced.append(match.group("t"))
        candidates: list[str] = []
        if in_title := _TITLE.search(title or ""):
            candidates.append(in_title.group("t"))
        candidates.extend(introduced)
        if notice := _SUBJECT_NOTICE.search(text):
            candidates.append(notice.group("t") or notice.group("t2"))
        candidates.extend(match.group("t") for match in _ALIAS.finditer(text))
        if candidates:
            subject = candidates[0]
            return subject, aliases.get(normalize_title(subject), set())
        cleaned = re.sub(r"^(?:文字解读|视频解读|解读)\s*[|｜]\s*", "", title or "").strip()
        return cleaned or text[:30], set()

    @staticmethod
    def _relations(
        record: PolicyRecord,
        text: str,
        mentions: set[str],
        evidence: Callable[[re.Match[str]], Evidence],
    ) -> None:
        def number(paren: str | None) -> str | None:
            found = _NUMBER.search(paren or "")
            return found.group(0) if found else None

        seen: set[tuple[str, str]] = set()
        patterns = (
            (RelationKind.REPEALS, _REPEAL),
            (RelationKind.BASED_ON, _BASED_ON),
            (RelationKind.REVISES, _REVISES),
            (RelationKind.LEGAL_BASIS, _BASIS),
        )
        for kind, pattern in patterns:
            for match in pattern.finditer(text):
                target = match.group("t")
                key = (kind.value, normalize_title(target))
                if key in seen:
                    continue
                seen.add(key)
                if normalize_title(target) in mentions:
                    if kind is RelationKind.REVISES and "revised_version" not in record.facts:
                        record.facts["revised_version"] = PolicyFact(
                            "revised_version",
                            True,
                            FactStatus.STATED,
                            (evidence(match),),
                            "revision_statement",
                            "the text calls the subject a revised version; the earlier"
                            " version is repealed only where a repeal is stated",
                        )
                    continue  # a policy does not repeal or rest on itself
                record.relations.append(
                    PolicyRelation(
                        kind,
                        record.subject,
                        target,
                        number(match.groupdict().get("paren")),
                        evidence(match),
                    )
                )

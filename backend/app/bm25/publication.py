"""Bind publication dates to the published instruments, not to files citing them."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from app.notice_structure import challenge_sections
from app.policy_intelligence.identity import (
    document_number_key,
    document_number_mentions,
    normalize_document_number,
)
from app.policy_intelligence.issued_identity import conflicting_heading_number

if TYPE_CHECKING:
    from app.bm25.index import BM25Document

_GENERIC_NAME = re.compile(
    r"(?:暂行|管理|实施|试行|工作|有关)*(?:办法|细则|通知|公告|文件|方案|规定|意见|决定|条例|政策)"
)
_EDITION = re.compile(r"[（(](?:20\d{2}年)?(?:试行|暂行|修订)[）)]$")
_ISSUANCE = re.compile(r"(?:印发|颁发|颁布|发布|公布|下发)《([^《》]+)》")
_QUOTED = re.compile(r"《([^《》]+)》")
_REGION = re.compile(r"(?<!各)[省市县区]$")
_LEADING_WORDS = re.compile(r"[一-鿿]{1,64}$")
_REQUEST_PREFIX = re.compile(
    r"^(?:请问?|帮我|列出|查询|查一下|关于|各[地省市县]|现行|根据|列举|最新|印发){1,4}"
)
_PRINTED_NUMBER = r"[一-鿿]{1,12}[〔【]\d{4}[〕】]\d+号"
_NUMBERED = re.compile(rf"^《([^《》]+)》[（(]?{_PRINTED_NUMBER}[）)]?$")
_EXPLICIT_EDITION = re.compile(rf"》(?:20\d{{2}}年修订版|{_PRINTED_NUMBER})")
_PUBLICATION_PREFIX = re.compile(r"20\d{2}\s*年?\s*(?:之前|以前|之后|以后)\s*发布的")
_NAMED = re.compile(
    r"发布的(?!各|全省|全市|全国)[一-鿿]{1,6}[省市县区][一-鿿]{2,32}(?:办法|细则|条例|规定)"
)
_SPECIFIC_TITLE = re.compile(r"[《》号]|(?<!各)[省市县区]")
_SERIES = re.compile(
    r"(.{4,}(?:解读|问答))([（(])第?[0-9０-９一二三四五六七八九十百]{1,4}期?([）)])"
)
_REVISION = re.compile(r"》?(?:（20\d{2}年修订）|\(20\d{2}年修订\))")
_ORDINAL = re.compile(r"(?<=[〕\]】)）］﹞])第(?=[0-9０-９])")
_JURISDICTION = re.compile(r"^[一-鿿]{1,6}?[省市县区]")
_SHORT_REFERENCE = re.compile(
    r"(?:现将|决定将|现对|关于|调整|修改|修订|更正|将|对)?《([^《》]{6,})》"
)
_REGIONAL_REFERENCE = re.compile(
    r"(?:^|[。；;！？：:，,、])(?:现将|决定将|现对)?"
    r"([一-鿿]{1,12}[市区县])《([^《》()（）]{6,})》"
)
_SERIAL_SUFFIX = re.compile(r"[^。；;！？：:，,、《》]{0,254}[号/／]")
_BRACKET = re.compile(r"[《》]")
_QUALIFIER = re.compile(r"[（(]|实施细则|配套|修订版|试行|附件")
_ACTION = re.compile(r"(?:现将|决定将|现对|修改|更正|调整)")


def _numbers(text: str, *, reference: bool = False) -> set[str]:
    if "号" not in text and "/" not in text and "／" not in text:
        return set()
    if reference and "第" in text:
        text = _ORDINAL.sub("", text)
    keys = set()
    for mention in document_number_mentions(text):
        if not mention.key:
            continue
        keys.add(mention.key)
        # In running text an action can be attached to the issuer. Keep
        # both readings for veto recall only, never for claiming ownership.
        if reference and (action := _ACTION.match(mention.raw)):
            keys.add(normalize_document_number(mention.raw[action.end() :]))
    return keys


def _issued_names(title: str, number: str | None) -> tuple[set[str], bool]:
    """Return catalogue keys and whether the title contradicts the metadata."""
    names = _full_names(title)
    if not number or ("号" not in title and "/" not in title and "／" not in title):
        return names, False
    header = normalize_document_number(title)
    # An exact edge annotation needs no second scan of the same number.
    plain = header.removeprefix(number).removesuffix(f"({number})")
    names.update(_full_names(plain))
    if header.startswith(number + "《") or header.endswith(f"({number})"):
        return names, False
    contradictory = conflicting_heading_number(title, number)
    if contradictory and "《" in header:
        return names, True
    # Index the name independently of how the catalogue spells a serial
    # (e.g. 5 vs 05). Never use that heading to assign a catalogue number.
    mentions = document_number_mentions(header)
    if len(mentions) == 1 and mentions[0].key:
        key = mentions[0].key
        plain = header.removeprefix(key).removesuffix(f"({key})")
        quoted = _QUOTED.fullmatch(plain)
        names.update(_full_names(quoted[1] if quoted else plain))
    # Also reserve a bare title with a contradictory trailing annotation.
    # Its empty date below prevents fallback without granting ownership.
    return names, contradictory


def _revision_key(match: re.Match[str]) -> str:
    # Same edition whether the year annotation is inside or outside 《》.
    value = match[0]
    year = value.removeprefix("》")[1:5]
    return f"（{year}年修订）" + ("》" if value.startswith("》") else "")


def _compact(text: str) -> str:
    compact = "".join(text.split()).casefold()
    # Canonical full-width revision annotations inside a title require no rewrite.
    if "年修订" in compact and ("(" in compact or "》（" in compact):
        return _REVISION.sub(_revision_key, compact)
    return compact


def _topic_request(text: str, name: str) -> bool:
    # Never replace a named issue or a request about an individual field.
    prefix, _, tail = text.partition(name)
    if not _PUBLICATION_PREFIX.fullmatch(prefix.removesuffix("各地")):
        return False
    if tail.rstrip("？?") in {"有哪些", "清单", "目录", "有多少份"}:
        return True
    return (
        prefix.endswith("各地")
        and tail.startswith(("中，", "中,"))
        and not _SPECIFIC_TITLE.search(tail)
    )


# Suppressing a later notice requires a complete catalogue request. Unknown
# text on either side of the second bound can ask about a substantive fact.
_CATALOGUE_TAIL = re.compile(
    r"(?:文件|政策|通知)?(?:有哪些|有多少份|清单|目录|哪几份)?"
    r"(?:[,，]请?(?:附来源|提供来源|注明文号和来源|按发布时间排序))?[。？?]?"
)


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
    local = {_JURISDICTION.sub("", key) for key in names}
    return names | {key for key in local if len(key) >= 6 and not _GENERIC_NAME.fullmatch(key)}


def _heading_prefix(prefix: str) -> str:
    # Publication clauses and request verbs are outside the supplied heading.
    # Within 《》 even a one-character extension belongs to the actual name.
    left = _PUBLICATION_PREFIX.sub("，", prefix)
    words = _LEADING_WORDS.search(left)
    if not words or left[: words.start()].endswith("《"):
        return words[0] if words else ""
    return _REQUEST_PREFIX.sub("", words[0], count=1)


def _regional_suffix(title: str, name: str, city: object) -> bool:
    # A bare catalogue heading is not citing another city simply because
    # one jurisdiction ends in the other. Keep actions in the title and
    # all references in its body eligible as independent challenges.
    if not title.endswith(name) or len(title) <= len(name):
        return False
    area = _JURISDICTION.match(title)
    local = _JURISDICTION.match(name)
    if not area or not local or title[area.end() :] != name[local.end() :]:
        return False
    # Without a matching catalogue city do not discard a multi-character
    # prefix: it can be an action governing the entire following title.
    return area[0] == city or (city is None and len(title) == len(name) + 1)


def _flat_titles(text: str) -> bool:
    opened = False
    for marker in _BRACKET.finditer(text):
        if opened == (marker[0] == "《"):
            return False
        opened = not opened
    return not opened


def _sentence_name(sentence: str) -> str | None:
    match = _SHORT_REFERENCE.match(sentence)
    if not match or match.end() == len(sentence):
        return None
    if _QUALIFIER.match(sentence, match.end()) or _EXPLICIT_EDITION.match(
        sentence, match.end() - 1
    ):
        return None
    if _BRACKET.search(sentence, match.end()) or _numbers(sentence):
        return None
    return match[1]


def _local_subject(text: str) -> str | None:
    """A correction can repeat the subject after denying a different date.

    Each mention must start its own clause. Reject unmatched brackets,
    another title and qualifiers on *any* mention, regardless of order.
    Identity is resolved here, assertion and negation by the evidence gate.
    """
    first = _SHORT_REFERENCE.match(text)
    if not first or _QUALIFIER.match(text, first.end()):
        return None
    cursor = first.end()
    for mention in _SHORT_REFERENCE.finditer(text, cursor):
        if mention[1] != first[1] or text[mention.start() - 1] not in "。，,；;！？!?":
            return None
        if _BRACKET.search(text, cursor, mention.start()) or _QUALIFIER.match(text, mention.end()):
            return None
        cursor = mention.end()
    if cursor != first.end() and _EXPLICIT_EDITION.search(text):
        return None
    return None if _BRACKET.search(text, cursor) else first[1]


_IDENTITY_FIELDS = (
    "source_id",
    "city",
    "region",
    "issuing_authority",
    "publish_date",
    "document_version",
    "document_number",
)


def _same_document(first: BM25Document, other: BM25Document) -> bool:
    # Page, section and attachment belong to the chunk. Only compare
    # document-level identity. A float or boolean cannot stand in for an ID.
    return first.title == other.title and all(
        type(first.metadata.get(field)) is type(other.metadata.get(field))
        and first.metadata.get(field) == other.metadata.get(field)
        for field in _IDENTITY_FIELDS
    )


def _link_sources(documents: list[BM25Document]) -> tuple[dict[str, BM25Document], set[str]]:
    owners: dict[str, BM25Document] = {}
    inconsistent: set[str] = set()
    for doc in documents:
        first = owners.setdefault(doc.document_id, doc)
        if first is not doc and not _same_document(first, doc):
            inconsistent.add(doc.document_id)
    # A malformed secondary heading still competes for a short name even
    # if the primary catalogue entry was registered under another title.
    blocked: set[str] = set()
    if inconsistent:
        for key in inconsistent:
            del owners[key]
        for doc in documents:
            if doc.document_id in inconsistent:
                number = document_number_key(doc.metadata.get("document_number"))
                names, _ = _issued_names(doc.title or "", number)
                blocked.update(_aliases(names))
    return owners, blocked


def _same_origin(owner: BM25Document, notice: BM25Document, region: str) -> bool:
    left, right = owner.metadata, notice.metadata
    source = left.get("source_id")
    if type(source) is not int or source <= 0 or type(right.get("source_id")) is not int:
        return False
    if source != right["source_id"] or right.get("attachment_id") is not None:
        return False
    if any(meta.get("city") not in (None, region) for meta in (left, right)):
        return False
    return all(
        not left.get(field) or not right.get(field) or left[field] == right[field]
        for field in ("region", "issuing_authority")
    )


def _primary_source(doc: BM25Document) -> bool:
    meta = doc.metadata
    source = meta.get("source_id")
    version = meta.get("document_version")
    return (
        type(source) is int
        and source > 0
        and type(version) is int
        and version == 1
        and meta.get("official_status") == "official"
        and meta.get("attachment_id") is None
        and meta.get("document_number") is None
    )


def _city_record(doc: BM25Document) -> str | None:
    """Require an explicit city, office and canonical publication day."""
    if not _primary_source(doc):
        return None
    meta = doc.metadata
    city = meta.get("city")
    if not isinstance(city, str) or not re.fullmatch(r"[一-鿿]{1,6}市", city):
        return None
    if any(ch in city[:-1] for ch in "市省县区"):
        return None
    office = meta.get("issuing_authority")
    if not isinstance(office, str) or not office.strip():
        return None
    if (area := _JURISDICTION.match(office)) and area[0] != city:
        return None
    day = meta.get("publish_date")
    try:
        if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
            return None
    except ValueError:
        return None
    return city


def _shared_portal(places: dict[str, BM25Document], province: str) -> bool:
    """Prove common provenance independently of the distinct city keys."""
    if not re.fullmatch(r"[一-鿿]{1,6}省", province) or any(
        ch in province[:-1] for ch in "省市县区"
    ):
        return False
    first = next(iter(places.values())).metadata
    label = first.get("source_name")
    if not isinstance(label, str) or not label.strip() or label != label.strip():
        return False
    # The province itself supplies no source identity. Require a name
    # beyond it, excluding placeholders and conflicting jurisdictions.
    portal = label.removeprefix(province).strip()
    if portal in {"未知", "不详"} or not re.search(r"[^\W\d_]{2}", portal):
        return False
    if re.search(r"[省市县区]", portal):
        return False
    return all(
        doc.metadata.get(field) == first.get(field)
        for doc in places.values()
        for field in ("source_id", "source_name", "issuing_authority", "region")
    )


def _municipal_directory(
    local: str, ids: set[str], owners: dict[str, BM25Document], repeated: set[str]
) -> dict[str, BM25Document]:
    places: dict[str, BM25Document] = {}
    provinces: set[str] = set()
    for key in ids:
        if key in repeated or key not in owners:
            return {}
        doc = owners[key]
        city = _city_record(doc)
        if not city or city in places or _compact(doc.title or "") != city + local:
            return {}
        province = doc.metadata.get("region")
        if province is not None:
            if not isinstance(province, str) or not province.strip():
                return {}
            provinces.add(province)
        places[city] = doc
    if not provinces or len(provinces) == len(places):
        return places
    if len(provinces) == 1 and _shared_portal(places, next(iter(provinces))):
        return places
    return {}


def _bound_city_notice(owner: BM25Document, notice: BM25Document, city: str) -> bool:
    left, right = owner.metadata, notice.metadata
    return (
        _same_origin(owner, notice, city)
        and left.get("region") == right.get("region")
        and left.get("source_name") == right.get("source_name")
        and left["publish_date"] < right["publish_date"]
    )


_DECISION_LEAD = re.compile(r"^经(?:研究|审议)决定[，,](?=(?:现将|决定将|现对|将|对)?《)")
_FORM = re.compile(r"(?:办法|细则|条例|规定|方案)$")


def _bare_city_notice(text: str, local: str) -> bool:
    # The municipal directory must still establish ownership independently.
    # A single typed self-reference may follow an explicitly named clause.
    # It cannot start the notice, span another subject or form a chain.
    if re.search(r"[省市县区（）()〔〕【】]|修订版|试行|暂行", text):
        return False
    form = _FORM.search(local)
    previous_explicit = False
    for part in challenge_sections(text.removesuffix("。")):
        if previous_explicit and form and part.startswith("本" + form[0]):
            # Apply the same edition, serial and bracket checks to the tail.
            part = f"《{local}》" + part[len(form[0]) + 1 :]
            previous_explicit = False
        else:
            previous_explicit = True
        if _sentence_name(part) != local or _SERIAL_SUFFIX.match(part.partition("》")[2]):
            return False
    return True


@dataclass(frozen=True, slots=True)
class PublicationScope:
    # An empty set of originals is a real constraint, distinct from no scope.
    originals: frozenset[str]
    references: frozenset[str] = frozenset()
    topic_outside_window: bool = False
    listed_issues: frozenset[str] = frozenset()
    # An unresolved reference is not a dispatch ID, much less a citation.
    unbound_reference: bool = False

    def uncontested(self, document_id: str) -> bool:
        return (
            self.originals == {document_id}
            and not self.references
            and not self.topic_outside_window
            and not self.listed_issues
            and not self.unbound_reference
        )

    def for_listing(self) -> PublicationScope | None:
        """A list never promotes later notices to originals."""
        if self.topic_outside_window:
            return None
        return PublicationScope(
            self.originals or self.listed_issues,
            unbound_reference=self.unbound_reference or bool(self.references or self.listed_issues),
        )


class PublicationIndex:
    def __init__(self, documents: list[BM25Document] | None = None) -> None:
        self._by_name: dict[str, set[str]] = {}
        self._by_number: dict[str, set[str]] = {}
        self._lengths: dict[str, set[int]] = {}
        self._references: dict[str, set[str]] = {}
        self._mentioned: set[str] = set()
        self._series: dict[str, set[str]] = {}
        self._publications: dict[str, tuple[str, set[str]]] = {}
        if documents:
            for document in documents:
                self._register(document)
            owners, blocked = _link_sources(documents)
            shared: dict[str, list[BM25Document]] = {}
            # Resolve references after registration so order cannot affect recall.
            for document in documents:
                self._link(document)
                if "《" in document.content and document.document_id in owners:
                    self._link_local(document, owners, blocked, shared)
            if shared:
                self._link_shared(documents, owners, shared)

    def _register(self, document: BM25Document) -> None:
        key = document.document_id
        if key in self._publications:
            return
        title = document.title or ""
        number = document_number_key(document.metadata.get("document_number"))
        if number:
            self._by_number.setdefault(number, set()).add(key)
        names, contradictory = _issued_names(title, number)
        city = _compact(str(document.metadata.get("city") or ""))
        qualified = set()
        for name in _aliases(names):
            # Only an actual numbered heading establishes membership. A
            # passage mentioning the topic cannot supply a series issue.
            issue = _SERIES.fullmatch(name)
            if issue and (issue[2], issue[3]) in (("（", "）"), ("(", ")")):
                self._series.setdefault(issue[1], set()).add(key)
            self._owners(name).add(key)
            if city and name in names and not name.startswith(city):
                qualified.add(city + name)
                self._owners(city + name).add(key)
                self._owners(f"{city}《{name}》").add(key)
        when = str(document.metadata.get("publish_date") or "")
        # Keep the lookup keys so a contradictory record yields an empty
        # constraint, not a fallback to an out-of-scope regional sibling.
        # It can still challenge a real original through its references.
        if contradictory:
            self._publications[key] = "", set()
        else:
            # A constituent of a joint/labelled identifier can recover a
            # challenge, but never grants ownership in _by_number.
            if number:
                names.update(_numbers(_ORDINAL.sub("", number)))
                names.add(number)
            self._publications[key] = when, names | qualified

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

    def _quoted_reference(self, quote: re.Match[str], numbers: set[str]) -> set[str]:
        name = quote[1]
        owners = self._by_name.get(name)
        if not owners:
            return self._matching_names(name)
        # A number immediately qualifying a shared title may identify just
        # one of its owners. The number itself is still linked separately.
        # Bound the lookahead to the catalogue field's 255-character limit.
        if len(owners) > 1:
            tail = quote.string[quote.end() : quote.end() + 257]
            if tail.startswith(("（", "(")):
                end = "）" if tail.startswith("（") else ")"
                number, close, _ = tail[1:].partition(end)
                key = normalize_document_number(number)
                if close and key in numbers and self._by_number.get(key, set()) & owners:
                    return {key}
        return {name}

    def _reference_names(self, text: str, numbers: set[str]) -> set[str]:
        if "《" not in text:
            return self._matching_names(text)
        # Keep separate mentions, but never project an unambiguous quoted
        # edition or city onto every owner of a substring of the title.
        names = set()
        start = 0
        for quote in _QUOTED.finditer(text):
            names.update(self._matching_names(text[start : quote.start()]))
            names.update(self._quoted_reference(quote, numbers))
            start = quote.end()
        names.update(self._matching_names(text[start:]))
        return names

    def _link_regional(
        self, notice: BM25Document, text: str, owners: dict[str, BM25Document], blocked: set[str]
    ) -> None:
        # A city immediately outside 《》 qualifies only that citation. Resolve
        # the full name in the unfiltered catalogue, never the shared suffix.
        if not _flat_titles(text):
            return
        for match in _REGIONAL_REFERENCE.finditer(text):
            if _QUALIFIER.match(text, match.end()) or _EXPLICIT_EDITION.match(
                text, match.end() - 1
            ):
                continue
            # Numbered references use the existing exact document-number path.
            if _SERIAL_SUFFIX.match(text, match.end()):
                continue
            name = match[1] + match[2]
            candidates = self._by_name.get(name)
            if not candidates or len(candidates) != 1 or name in blocked:
                continue
            key = next(iter(candidates))
            if key == notice.document_id or key not in owners:
                continue
            if name in self._publications[key][1] and _same_origin(owners[key], notice, match[1]):
                self._references.setdefault(name, set()).add(notice.document_id)

    def _catalogued_owner(
        self,
        title: str,
        city: str,
        notice: BM25Document,
        owners: dict[str, BM25Document],
        blocked: set[str],
    ) -> str | None:
        local = title.removeprefix(city)
        ids = self._by_name.get(local)
        if not ids or len(ids) != 1 or local in blocked:
            return None
        key = next(iter(ids))
        if key == notice.document_id or key not in owners:
            return None
        owner = owners[key]
        if owner.metadata.get("city") != city or not _same_origin(owner, notice, city):
            return None
        # No inferred edition or wrapper. Require the literal registered heading.
        name = city + local
        if _compact(owner.title or "") != name or name not in self._publications[key][1]:
            return None
        return name

    def _link_joint(
        self, notice: BM25Document, text: str, owners: dict[str, BM25Document], blocked: set[str]
    ) -> None:
        # An unresolved co-subject blocks the entire inference. Never partly
        # accept the first reference before checking the rest of the notice.
        city = notice.metadata.get("city")
        if not isinstance(city, str) or not _JURISDICTION.fullmatch(city):
            return
        resolved = set()
        for part in text.removesuffix("。").split("。"):
            if not (title := _sentence_name(part)):
                return
            if not (name := self._catalogued_owner(title, city, notice, owners, blocked)):
                return
            resolved.add(name)
        if len(resolved) > 1:
            for name in resolved:
                self._references.setdefault(name, set()).add(notice.document_id)

    def _link_shared(
        self,
        documents: list[BM25Document],
        owners: dict[str, BM25Document],
        shared: dict[str, list[BM25Document]],
    ) -> None:
        # An unregistered heading containing the same name (a wrapper,
        # edition, or nested jurisdiction) can conceal another owner. Check
        # the unfiltered catalogue once, independent of the number of notices.
        seen: set[str] = set()
        repeated: set[str] = set()
        for doc in documents:
            key = doc.document_id
            if key in seen:
                repeated.add(key)
            seen.add(key)
            for name in self._matching_names(_compact(doc.title or "")) & shared.keys():
                if key not in self._by_name[name]:
                    del shared[name]
        for local, notices in shared.items():
            places = _municipal_directory(local, self._by_name[local], owners, repeated)
            if not places:
                continue
            for notice in notices:
                if notice.document_id in repeated or not (city := _city_record(notice)):
                    continue
                if city in places and _bound_city_notice(places[city], notice, city):
                    self._references.setdefault(city + local, set()).add(notice.document_id)

    def _link_local(
        self,
        notice: BM25Document,
        owners: dict[str, BM25Document],
        blocked: set[str],
        shared: dict[str, list[BM25Document]],
    ) -> None:
        # The date filter can hide another city or edition. Resolve uniqueness
        # against the whole catalogue before selecting any publication window.
        if re.search(r"[省市县区《》]", notice.title or ""):
            return
        text = _compact(notice.content)
        self._link_regional(notice, text, owners, blocked)
        # Strip a decision formula only for the strong municipal path.
        # It must not create a new link via weaker unique-title inference.
        decision = _DECISION_LEAD.sub("", text, count=1)
        local = _local_subject(decision)
        if not local:
            if text.count("《") > 1:
                self._link_joint(notice, text, owners, blocked)
            return
        candidates = self._by_name.get(local)
        if not candidates or notice.document_id in candidates or local in blocked:
            return
        if len(candidates) > 1:
            if _bare_city_notice(decision, local):
                shared.setdefault(local, []).append(notice)
            return
        if decision == text:
            self._link_unique(notice, owners, local, next(iter(candidates)))

    def _link_unique(
        self, notice: BM25Document, owners: dict[str, BM25Document], local: str, key: str
    ) -> None:
        if key not in owners:
            return
        for name in self._publications[key][1]:
            prefix = _JURISDICTION.match(name)
            if (
                prefix
                and name[prefix.end() :] == local
                and _same_origin(owners[key], notice, prefix[0])
            ):
                # Only add a challenge to the full name. Neither the notice nor
                # the short name acquires any additional ownership.
                self._references.setdefault(name, set()).add(notice.document_id)

    def _link(self, document: BM25Document) -> None:
        key = document.document_id
        own = self._publications[key][1]
        for heading, text in ((True, document.title or ""), (False, document.content)):
            compact = _compact(text)
            # A quoted title can be known only by reference. Remember the
            # empty owner set so that a shorter regional alias cannot win.
            for quoted in _QUOTED.findall(compact):
                if len(quoted) >= 6 and not _GENERIC_NAME.fullmatch(quoted):
                    self._owners(quoted)
            numbers = _numbers(text, reference=True)
            for name in (self._reference_names(compact, numbers) | numbers) - own:
                if (
                    heading
                    and compact in own
                    and _regional_suffix(compact, name, document.metadata.get("city"))
                ):
                    continue
                self._references.setdefault(name, set()).add(key)
                # A different city's own catalogue heading may contain this
                # suffix. Only a separate mention is evidence of a reference.
                if not heading or key not in self._by_name.get(name, ()):
                    self._mentioned.add(name)

    def _query_heading(self, query: str) -> str:
        # Preserve literal catalogue headings. Only fold an external
        # jurisdiction when looking up an otherwise unqualified title.
        text = _compact(query)
        quoted = _QUOTED.search(text)
        if not quoted:
            return text
        left = text[: quoted.start()]
        prefix = _heading_prefix(left)
        if not _REGION.search(prefix) or self._by_name.get(prefix + quoted[0]):
            return text
        return left[: -len(prefix)] + "《" + prefix + text[quoted.start() + 1 :]

    def _specific(self, text: str) -> set[str] | None:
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
        if _REVISION.search(text) and not _REVISION.search(longest):
            return set()
        prefix = _heading_prefix(text.partition(longest)[0])
        if prefix and (_REGION.search(prefix) or _JURISDICTION.match(longest)):
            return set()
        return self._by_name[longest]

    def unique(self, query: str) -> bool:
        return len(self._specific(self._query_heading(query)) or ()) == 1

    def _outside_scope(
        self, text: str, matches: set[str], numbers: set[str], start: str, end: str
    ) -> PublicationScope:
        if not matches or numbers or not all(self._publications[key][0] for key in matches):
            return PublicationScope(frozenset())
        if not _SPECIFIC_TITLE.search(text):
            return PublicationScope(frozenset(), topic_outside_window=True)
        # 市场, 社区 and 账号 contain characters that would normally
        # prevent generic fallback. Require a catalogue link instead of
        # relaxing the region or identifier guard for the whole corpus.
        name = max(self._matching_names(text), key=len)
        if name not in self._series or not _topic_request(text, name):
            return PublicationScope(frozenset())
        issues = frozenset(
            key
            for key in self._series[name]
            if (when := self._publications[key][0]) and start <= when <= end
        )
        return PublicationScope(frozenset(), listed_issues=issues)

    def _bounded_heading(self, text: str) -> bool:
        first = _PUBLICATION_PREFIX.match(text)
        if not first:
            return False
        remainder = text[first.end() :]
        limit = re.search(r"[,，]限(?=20[0-9]{2})", remainder)
        if not limit:
            return False
        subject = re.sub(r"^各[地市省县]", "", remainder[: limit.start()])
        if subject.strip("《》") not in self._by_name:
            return False
        second = _PUBLICATION_PREFIX.match(remainder, limit.end())
        return bool(second and _CATALOGUE_TAIL.fullmatch(remainder, second.end()))

    def _catalogue_heading(self, text: str, bounded: bool) -> bool:
        if bounded:
            return self._bounded_heading(text)
        if "各" not in text:
            return False
        heading = _PUBLICATION_PREFIX.sub("", text, count=1).rstrip("？?")
        return (
            heading.startswith(("各地", "各省", "各市", "各县"))
            and heading[2:].strip("《》") in self._by_name
        )

    def scope(self, query: str, bounds: dict[str, str]) -> PublicationScope | None:
        # Only the heading is compacted. The number parser needs raw boundaries.
        text = self._query_heading(query)
        matches = self._specific(text)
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
        if not selected:
            # A topic list can accidentally match an older article verbatim.
            # Explicitly named originals and unknown/quarantined dates must
            # still fail closed, even if a regional sibling is in the window.
            return self._outside_scope(text, matches, numbers, start, end)
        # Only a heading or a pure catalogue request can suppress challenges.
        if self._catalogue_heading(text, len(bounds) == 2):
            return PublicationScope(frozenset(selected))
        references = {
            key for name in names for key in self._references.get(name, ()) if key not in selected
        }
        # A short reference that cannot enter the city's challenge pool must
        # not be mistaken for proof that the original has no later notices.
        unbound = not references and not self._mentioned.isdisjoint(_aliases(names) - names)
        return PublicationScope(
            frozenset(selected), frozenset(references), unbound_reference=unbound
        )

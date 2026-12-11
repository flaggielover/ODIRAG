"""Atomic claim extraction (``atomic-v2``; ``atomic-v1`` is kept at commit 906e7ad).

An answer is split into sentences, and each sentence into claims:

* numbers are normalised first (1,000 -> 1000, full-width digits), so a
  thousands separator is never read as a clause boundary;
* clauses introduced by a connector (并 / 并且 / 同时 / 此外 / 但 / 但是 / 也 ...)
  start a new claim, so an unsupported addition appended to a correct fact is
  verified on its own instead of being averaged away;
* a clause that carries a citation marker closes its claim: the next clause
  starts a new one, so "A[2], B[1]" gives two claims with their own citations;
* hedge clauses (文件未明确 / 没有说明 / 无法确定 ...) become ``HEDGE`` claims:
  they assert the *absence* of information and are verified differently;
* everything else stays attached to its sentence's claim, so conditions and
  subjects stay with their predicates.

Citations (v2, review V7-01). Markers ([1], [1][2], [1,2], 【1】) and UUID notes
are bound to the clause they follow, not to the whole sentence. A claim's
citations are those of its own clauses; a claim without a marker takes the
markers of the next marked claim in its sentence (the usual sentence-final
marker), else of the previous one. A UUID that names no cited chunk is kept in
``invalid_citations``; numeric indices are range-checked by the verifier.

``META`` is reserved for pure reference text ("以上内容仅供参考", "详见附件",
"建议咨询当地人社部门"): a whole-claim template must match and the claim may
not carry a number, date, negation, modality, condition, role or relation.
"上述补贴无需申报" is therefore factual.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from app.rag.verification.semantics import (
    condition_strength,
    dates,
    directed_relations,
    modality,
    normalise_numbers,
    polarity,
    quantities,
    role_bindings,
)

_SENTENCE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
# A colon between digits is a ratio (4:3:3), not a clause boundary.
_CLAUSE = re.compile(r"[，,]|(?<!\d)[：:]|[：:](?!\d)")
_CITATION = re.compile(r"[\[【]\s*(\d+(?:\s*[,，、]\s*\d+)*)\s*[\]】]")
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_UUID_NOTE = re.compile(
    rf"[（(]\s*(?:依据|引用|来源)(?:见|[:：])?\s*(?P<ids>{_UUID}(?:\s*[；;,，]\s*{_UUID})*)\s*[）)]"
    rf"|[\[【]\s*(?P<bare>{_UUID})\s*[\]】]",
    re.IGNORECASE,
)
# A citation marker is replaced by this placeholder before clause splitting.
_MARK = re.compile(r"\ue000(\d+)\ue001")
_LEADING_MARKS = re.compile(r"^\s*(?:\ue000\d+\ue001\s*)+")
_PREAMBLE = re.compile(
    r"^(?:根据(?:检索到的|现有|所提供的|相关|上述)?(?:官方)?(?:文件|资料|证据|政策|材料|规定)[，,:：]?"
    r"|综上所述[，,:：]?|总之[，,:：]?|具体如下[，,:：]?)"
)
_CONNECTOR = re.compile(r"^(?:并且|并|同时|此外|另外|而且|且|但是|但|不过|然而|也|还|另)")
HEDGE = re.compile(
    r"(?:文件|原文|材料|证据|政策|资料|通知|办法)?(?:中)?(?:没有|未|并未|尚未|未予)(?:明确|说明|规定|提及|载明|写明|列明)"
    r"|无法确定|不能确定|不确定|证据不足|没有相关(?:规定|信息)"
)
# Whole-claim templates of pure reference text.
_META = re.compile(
    r"^(?:"
    r"(?:以上|上述)(?:内容|信息|回答|答复|解答|说明|结果)?(?:仅)?供(?:您)?参考"
    r"|(?:详见|参见|具体(?:内容|要求|事项|规定)?(?:请)?(?:详见|参见|见))[^，,。]{0,30}"
    r"|具体(?:内容|要求|事项|规定|标准)?(?:请)?以[^，,。]{1,30}为准"
    r"|(?:如需|如有|若需|若有)[^。；;]{0,20}?(?:请)?(?:咨询|联系|查阅|致电|访问)[^。；;]{0,30}"
    r"|建议(?:您)?(?:咨询|联系|查阅|致电|向)[^。；;]{0,30}"
    r")$"
)


class ClaimKind(StrEnum):
    FACTUAL = "factual"
    HEDGE = "hedge"
    META = "meta"


@dataclass(frozen=True, slots=True)
class AtomicClaim:
    index: int
    text: str
    kind: ClaimKind
    sentence_index: int
    clauses: tuple[str, ...]
    # 1-based indices into the cited evidence list; empty = no explicit citation.
    citations: tuple[int, ...] = field(default=())
    # Citation references that name no cited evidence (unknown UUIDs).
    invalid_citations: tuple[str, ...] = field(default=())


def is_pure_meta(text: str) -> bool:
    """Reference text with no checkable content (see the module docstring)."""

    if not _META.match(text):
        return False
    return not (
        quantities(text)
        or dates(text)
        or polarity(text)
        or modality(text)
        or condition_strength(text)
        or role_bindings(text)
        or directed_relations(text)
    )


@dataclass(frozen=True, slots=True)
class _Marker:
    indices: tuple[int, ...]
    invalid: tuple[str, ...]


def _mark(sentence: str, chunk_ids: Sequence[str]) -> tuple[str, list[_Marker]]:
    """Replace every citation marker by a placeholder and resolve it."""

    position = {chunk_id.lower(): index + 1 for index, chunk_id in enumerate(chunk_ids)}
    markers: list[_Marker] = []

    def numeric(match: re.Match[str]) -> str:
        indices = tuple(int(part) for part in re.split(r"[,，、]", match.group(1)) if part.strip())
        markers.append(_Marker(indices, ()))
        return f"\ue000{len(markers) - 1}\ue001"

    def uuid_note(match: re.Match[str]) -> str:
        ids = match.group("ids") or match.group("bare") or ""
        indices: list[int] = []
        invalid: list[str] = []
        for uuid in re.findall(_UUID, ids, re.IGNORECASE):
            if uuid.lower() in position:
                indices.append(position[uuid.lower()])
            else:
                invalid.append(uuid.lower())
        markers.append(_Marker(tuple(indices), tuple(invalid)))
        return f"\ue000{len(markers) - 1}\ue001"

    marked = _UUID_NOTE.sub(uuid_note, sentence)
    marked = _CITATION.sub(numeric, marked)
    return marked, markers


@dataclass
class _Group:
    kind: ClaimKind
    clauses: list[str]
    markers: list[_Marker]


class AtomicClaimExtractor:
    name = "atomic-v2"

    def extract(self, answer: str, chunk_ids: Sequence[str] = ()) -> tuple[AtomicClaim, ...]:
        claims: list[AtomicClaim] = []
        for sentence_index, raw in enumerate(_SENTENCE.findall(normalise_numbers(answer))):
            marked, markers = _mark(raw.strip(), chunk_ids)
            marked = _PREAMBLE.sub("", marked.strip()).strip(" 。！？!?；;，,")
            groups: list[_Group] = []
            closed = False
            for part in (piece.strip() for piece in _CLAUSE.split(marked)):
                leading = _LEADING_MARKS.match(part)
                if leading and groups:  # "A, [1] B": the marker belongs to A
                    groups[-1].markers.extend(markers[int(i)] for i in _MARK.findall(leading[0]))
                    closed = True
                    part = part[leading.end() :]
                clause_markers = [markers[int(i)] for i in _MARK.findall(part)]
                clause = _MARK.sub("", part).strip(" 。！？!?；;")
                if not clause:
                    continue
                if HEDGE.search(clause):
                    groups.append(_Group(ClaimKind.HEDGE, [clause], clause_markers))
                elif (
                    not groups
                    or closed
                    or _CONNECTOR.match(clause)
                    or groups[-1].kind is ClaimKind.HEDGE
                ):
                    groups.append(_Group(ClaimKind.FACTUAL, [clause], clause_markers))
                else:
                    groups[-1].clauses.append(clause)
                    groups[-1].markers.extend(clause_markers)
                closed = bool(clause_markers)
            own = [group.markers for group in groups]
            for position, group in enumerate(groups):
                text = "，".join(group.clauses)
                if len(text) < 2:
                    continue
                bound = own[position]
                if not bound:
                    later = [m for m in own[position + 1 :] if m]
                    earlier = [m for m in own[:position] if m]
                    bound = later[0] if later else (earlier[-1] if earlier else [])
                kind = group.kind
                if kind is ClaimKind.FACTUAL and is_pure_meta(text):
                    kind = ClaimKind.META
                claims.append(
                    AtomicClaim(
                        index=len(claims),
                        text=text,
                        kind=kind,
                        sentence_index=sentence_index,
                        clauses=tuple(group.clauses),
                        citations=tuple(dict.fromkeys(i for m in bound for i in m.indices)),
                        invalid_citations=tuple(
                            dict.fromkeys(uuid for m in bound for uuid in m.invalid)
                        ),
                    )
                )
        return tuple(claims)

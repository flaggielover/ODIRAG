"""Atomic claim extraction (``atomic-v1``).

An answer is split into sentences, and each sentence into claims:

* clauses introduced by a connector (并 / 并且 / 同时 / 此外 / 但 / 但是 / 也 ...)
  start a new claim, so an unsupported addition appended to a correct fact is
  verified on its own instead of being averaged away;
* hedge clauses (文件未明确 / 没有说明 / 无法确定 ...) become ``HEDGE`` claims:
  they assert the *absence* of information and are verified differently;
* everything else stays attached to its sentence's claim, so conditions and
  subjects stay with their predicates;
* citation markers ([1], [1][2], [1,2], 【1】) and inline UUID notes are removed
  from the text and bound to the claims of their sentence (1-based evidence
  indices; UUIDs are resolved through the cited chunk ids).

Every claim keeps its clauses so verifiers can check support clause by clause.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

_SENTENCE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
# A colon between digits is a ratio (4:3:3), not a clause boundary.
_CLAUSE = re.compile(r"[，,]|(?<!\d)[：:]|[：:](?!\d)")
_CITATION = re.compile(r"[\[【]\s*(\d+(?:\s*[,，、]\s*\d+)*)\s*[\]】]")
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_UUID_NOTE = re.compile(
    rf"[（(]\s*(?:依据|引用|来源)(?:见|[:：])?\s*(?P<ids>{_UUID}(?:\s*[；;,，]\s*{_UUID})*)\s*[）)]",
    re.IGNORECASE,
)
_PREAMBLE = re.compile(
    r"^(?:根据(?:检索到的|现有|所提供的|相关|上述)?(?:官方)?(?:文件|资料|证据|政策|材料|规定)[，,:：]?"
    r"|综上所述[，,:：]?|总之[，,:：]?|具体如下[，,:：]?)"
)
_CONNECTOR = re.compile(r"^(?:并且|并|同时|此外|另外|而且|且|但是|但|不过|然而|也|还|另)")
HEDGE = re.compile(
    r"(?:文件|原文|材料|证据|政策|资料|通知|办法)?(?:中)?(?:没有|未|并未|尚未|未予)(?:明确|说明|规定|提及|载明|写明|列明)"
    r"|无法确定|不能确定|不确定|证据不足|没有相关(?:规定|信息)"
)
_META = re.compile(r"^(?:以上|上述|如需|详见|具体以|建议(?:咨询|联系|以))")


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


def _citations(sentence: str, chunk_ids: Sequence[str]) -> tuple[str, tuple[int, ...]]:
    indices: list[int] = []
    for match in _CITATION.finditer(sentence):
        indices.extend(int(part) for part in re.split(r"[,，、]", match.group(1)) if part.strip())
    position = {chunk_id.lower(): index + 1 for index, chunk_id in enumerate(chunk_ids)}
    for match in _UUID_NOTE.finditer(sentence):
        for uuid in re.findall(_UUID, match.group("ids"), re.IGNORECASE):
            if uuid.lower() in position:
                indices.append(position[uuid.lower()])
    cleaned = _UUID_NOTE.sub("", _CITATION.sub("", sentence))
    return cleaned, tuple(dict.fromkeys(indices))


class AtomicClaimExtractor:
    name = "atomic-v1"

    def extract(self, answer: str, chunk_ids: Sequence[str] = ()) -> tuple[AtomicClaim, ...]:
        claims: list[AtomicClaim] = []
        for sentence_index, raw in enumerate(_SENTENCE.findall(answer)):
            sentence, citations = _citations(raw.strip(), chunk_ids)
            sentence = _PREAMBLE.sub("", sentence.strip()).strip(" 。！？!?；;，,")
            if len(sentence) < 2:
                continue
            groups: list[tuple[ClaimKind, list[str]]] = []
            for clause in (part.strip() for part in _CLAUSE.split(sentence)):
                if not clause:
                    continue
                if HEDGE.search(clause):
                    groups.append((ClaimKind.HEDGE, [clause]))
                elif not groups or _CONNECTOR.match(clause) or groups[-1][0] is ClaimKind.HEDGE:
                    kind = ClaimKind.META if _META.match(clause) else ClaimKind.FACTUAL
                    groups.append((kind, [clause]))
                else:
                    groups[-1][1].append(clause)
            for kind, clauses in groups:
                text = "，".join(clauses)
                if len(text) < 2:
                    continue
                claims.append(
                    AtomicClaim(
                        index=len(claims),
                        text=text,
                        kind=kind,
                        sentence_index=sentence_index,
                        clauses=tuple(clauses),
                        citations=citations,
                    )
                )
        return tuple(claims)

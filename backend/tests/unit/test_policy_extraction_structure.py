"""PI-1: the structure of the split extractor.

Behaviour equivalence is proved by the snapshot, mutation and contract tests. This
file checks what the refactor made explicit: which facts a stage reads and writes,
which source wins a field, and that a rule cannot write facts itself.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Iterator, Mapping
from dataclasses import FrozenInstanceError
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.policy_intelligence.extraction import PolicyFactExtractor
from app.policy_intelligence.fact_extraction.assembly import FIELD_PRIORITY, FactAssembler
from app.policy_intelligence.fact_extraction.binding import SubjectBinder, SubjectBinding
from app.policy_intelligence.fact_extraction.candidates import (
    Candidate,
    DatedStatement,
    DerivedDate,
)
from app.policy_intelligence.fact_extraction.context import ExtractionContext
from app.policy_intelligence.fact_extraction.resolution import settle, settle_effective_on
from app.policy_intelligence.fact_extraction.stages import STAGES
from app.policy_intelligence.models import Evidence, FactStatus, PolicyFact

DATA = Path(__file__).resolve().parents[3] / "data/evaluation/v2/policy_intelligence"
EV = Evidence("d", 0, 1, "x")
OTHER_EV = Evidence("d", 2, 3, "y")


def _inputs() -> Iterator[dict[str, Any]]:
    for name in ("snapshot/inputs_unit_tests_v1.jsonl", "snapshot/inputs_contract_v1.jsonl"):
        with (DATA / name).open(encoding="utf-8") as handle:
            yield from map(json.loads, handle)
    with (DATA / "regression_dev_v1.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            for document in json.loads(line)["documents"]:
                yield {**document, "kind": document.get("document_kind")}


def context(text: str, title: str = "甲办法", kind: str | None = None) -> ExtractionContext:
    return ExtractionContext.build("d", text, title=title, kind=kind)


class _Recording(Mapping[str, PolicyFact]):
    """A fact view that remembers which fields were asked for."""

    def __init__(self, facts: Mapping[str, PolicyFact]) -> None:
        self.facts, self.asked = facts, set[str]()

    def __getitem__(self, name: str) -> PolicyFact:
        self.asked.add(name)
        return self.facts[name]

    def __iter__(self) -> Iterator[str]:
        raise AssertionError("a stage must ask for facts by name")

    def __len__(self) -> int:
        raise AssertionError("a stage must ask for facts by name")


# --- stages -----------------------------------------------------------------------------


def test_every_stage_reads_and_writes_exactly_what_it_declares() -> None:
    read: dict[str, set[str]] = {stage.name: set() for stage in STAGES}
    sources: dict[str, set[str]] = {}
    count = 0
    for row in _inputs():
        count += 1
        ctx = context(row["text"], row.get("title") or "", row.get("kind"))
        assembler = FactAssembler()
        for stage in STAGES:
            view = _Recording(assembler.view)
            for candidate in stage.rule(ctx, view):
                assert candidate.name in stage.writes, (stage.name, candidate.name)
                sources.setdefault(candidate.name, set()).add(candidate.rule)
                assembler.offer(candidate)
            read[stage.name] |= view.asked
    assert count == 385
    assert read == {stage.name: set(stage.reads) for stage in STAGES}
    # a field needs a declared priority exactly when several differently ranked rules feed it
    for name, rules in sources.items():
        if name in FIELD_PRIORITY:
            assert rules == set(FIELD_PRIORITY[name]), name
        elif not name.endswith("effective_on"):  # one rule name per verb, settled beforehand
            assert len(rules) == 1, (name, rules)


def test_a_stage_runs_after_every_stage_that_writes_what_it_reads() -> None:
    for index, stage in enumerate(STAGES):
        written_before = frozenset[str]().union(*(other.writes for other in STAGES[:index]))
        written_later = frozenset[str]().union(*(other.writes for other in STAGES[index:]))
        assert stage.reads <= written_before, stage.name
        assert not stage.reads & written_later, stage.name


def test_only_declared_priority_fields_have_more_than_one_writing_stage() -> None:
    for left, right in itertools.combinations(STAGES, 2):
        assert left.writes & right.writes <= set(FIELD_PRIORITY)


def test_rules_cannot_write_facts_or_change_the_document() -> None:
    assembler = FactAssembler()
    with pytest.raises(TypeError):
        assembler.view["issuers"] = None  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        context("《甲办法》").text = "x"  # type: ignore[misc]


# --- priority of sources ------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(FIELD_PRIORITY))
def test_the_best_ranked_source_wins_in_whatever_order_they_arrive(name: str) -> None:
    rules = FIELD_PRIORITY[name]
    for size in range(1, len(rules) + 1):
        for chosen in itertools.permutations(rules, size):
            assembler = FactAssembler()
            for rule in chosen:
                assembler.offer(Candidate(name, rule, (EV,), rule))
            assert assembler.facts()[name].rule == min(chosen, key=rules.index)


def test_between_equal_ranks_the_first_writer_wins() -> None:
    assembler = FactAssembler()
    for name, rule in (("scope", "applies_to"), ("issuers", "narrative")):
        assembler.offer(Candidate(name, "first", (EV,), rule))
        assembler.offer(Candidate(name, "second", (EV,), rule))
        assert assembler.facts()[name].value == "first"


# Each text states the issuer twice, by two sources adjacent in the priority table.
@pytest.mark.parametrize(
    ("text", "title", "winner", "issuers"),
    [
        (
            "税务总局关于做好有关工作的通知\n财政部关于印发《甲办法》的通知",
            "甲办法",
            "notice_header_issuer",
            ["财政部"],
        ),
        (
            "税务总局关于《甲办法》的通知\n各单位：\n财政部 2020年1月5日",
            "甲办法",
            "lead_header_issuer",
            ["税务总局"],
        ),
        (
            "《甲办法》\n2020年1月3日，税务总局印发《甲办法》。\n财政部 2020年1月5日",
            "甲办法",
            "signature_issuer",
            ["财政部"],
        ),
        (
            "《甲办法》\n税务总局制定了《甲办法》。2020年1月3日，财政部印发《甲办法》。",
            "甲办法",
            "narrative",
            ["财政部"],
        ),
    ],
)
def test_issuer_sources_that_meet_in_one_text(
    text: str, title: str, winner: str, issuers: list[str]
) -> None:
    fact = PolicyFactExtractor().extract("d", text, title=title).facts["issuers"]
    assert (fact.rule, fact.value) == (winner, issuers)


# --- components on their own ----------------------------------------------------------------


def _said(day: int, evidence: Evidence = EV) -> DatedStatement:
    return DatedStatement(date(2021, 3, day), evidence, "valid_until")


def test_settle_never_picks_between_statements() -> None:
    assert settle("expires_on", []) is None
    assert settle("expires_on", [], unresolved=[_said(1)]) is None
    agreed = settle("expires_on", [_said(1), _said(1, OTHER_EV)])
    assert agreed is not None and (agreed.name, agreed.evidence) == ("expires_on", (EV,))
    for found, unresolved in (
        ([_said(1), _said(2, OTHER_EV)], []),
        ([_said(1)], [_said(2, OTHER_EV)]),
    ):
        conflict = settle("expires_on", found, unresolved=unresolved)
        assert conflict is not None
        assert (conflict.name, conflict.status) == ("expires_on_conflict", FactStatus.UNKNOWN)
        assert conflict.value == ["2021-03-01", "2021-03-02"]
        assert conflict.evidence == (EV, OTHER_EV)


def test_settle_effective_on_prefers_the_stated_day_only_when_all_agree() -> None:
    derived = DerivedDate(date(2021, 3, 1), (OTHER_EV,), "印发")
    assert settle_effective_on([], []) is None
    stated = settle_effective_on([_said(1)], [derived])
    assert stated is not None and stated.status is FactStatus.STATED
    from_event = settle_effective_on([], [derived])
    assert from_event is not None and from_event.status is FactStatus.DERIVED
    conflict = settle_effective_on([_said(2)], [derived])
    assert conflict is not None and conflict.name == "effective_on_conflict"
    assert conflict.evidence == (EV, OTHER_EV)


@pytest.mark.parametrize(
    ("clause", "own", "expected"),
    [
        ("本办法自", None, SubjectBinding.SELF),
        ("《乙办法》自", None, SubjectBinding.OTHER),
        ("原《甲办法》自", None, SubjectBinding.OTHER),
        ("附件自", None, SubjectBinding.OTHER),
        ("该办法自", None, SubjectBinding.UNKNOWN),
        ("《甲办法》（国办发〔2020〕1号）自", None, SubjectBinding.UNKNOWN),
        ("《甲办法》（国办发〔2020〕1号）自", "国办发〔2020〕1号", SubjectBinding.SELF),
        ("《甲办法》（国办发〔2020〕1号）自", "国办发〔2021〕9号", SubjectBinding.OTHER),
    ],
)
def test_a_clause_is_bound_without_running_the_extractor(
    clause: str, own: str | None, expected: SubjectBinding
) -> None:
    binder = SubjectBinder(context(clause), own)
    assert binder.clause(len(clause) - 1) is expected

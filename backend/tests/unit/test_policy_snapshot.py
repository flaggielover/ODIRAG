"""PI-0: differential behaviour snapshot of PolicyFactExtractor (L2) and its mutation check (L4).

A pure refactor of the extractor must leave the committed snapshot unchanged.
A semantic fix regenerates it (``scripts/dev/policy_snapshot.py generate``) and
lists every changed entry in its pull request.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    path = REPO / "scripts/dev/policy_snapshot.py"
    spec = importlib.util.spec_from_file_location("policy_snapshot", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def committed(tool: ModuleType) -> dict[str, Any]:
    return json.loads(tool.SNAPSHOT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def current(tool: ModuleType) -> dict[str, Any]:
    return tool.generate(tool._default_factory())


def test_extractor_matches_the_committed_snapshot(
    tool: ModuleType, committed: dict[str, Any], current: dict[str, Any]
) -> None:
    differences = tool.compare(committed, current)
    assert differences == [], (
        "PolicyFactExtractor behaviour changed. A pure refactor must not change it; a "
        "semantic fix regenerates the snapshot and lists these entries in its PR: "
        + json.dumps(differences[:20], ensure_ascii=False)
    )
    assert committed["digest"] == current["digest"]


def test_snapshot_file_is_exactly_what_the_tool_writes(
    tool: ModuleType, current: dict[str, Any]
) -> None:
    assert tool.SNAPSHOT.read_text(encoding="utf-8") == tool.dumps(current)


def test_generation_is_byte_for_byte_repeatable(tool: ModuleType, current: dict[str, Any]) -> None:
    assert tool.dumps(tool.generate(tool._default_factory())) == tool.dumps(current)


def test_snapshot_covers_every_source(committed: dict[str, Any]) -> None:
    counts = committed["counts"]
    assert counts["unit-tests"] >= 300
    assert counts["contract"] >= 30
    assert counts["regression-case"] == 25
    assert "local" not in counts, "entries of a local corpus must never be committed"
    assert all(
        "!exception" not in entry["fields"] for entry in committed["entries"]
    ), "no committed input may make the extractor raise"


def test_snapshot_holds_no_input_text(tool: ModuleType) -> None:
    raw = tool.SNAPSHOT.read_text(encoding="utf-8")
    for path in (tool.CONTRACT_INPUTS, tool.UNIT_TEST_INPUTS):
        for row in tool.load_jsonl(path):
            text = row["text"].strip()
            if len(text) >= 8:
                assert text not in raw


def test_inputs_are_synthetic_and_unique(tool: ModuleType) -> None:
    for path in (tool.CONTRACT_INPUTS, tool.UNIT_TEST_INPUTS):
        rows = tool.load_jsonl(path)
        ids = [row["id"] for row in rows]
        assert len(ids) == len(set(ids))
        assert all(row["origin"] for row in rows)
        digests = [tool._sha(tool.input_key(row)) for row in rows]
        assert len(digests) == len(set(digests)), f"duplicate input in {path.name}"


def test_identity_mutant_is_indistinguishable(tool: ModuleType, committed: dict[str, Any]) -> None:
    """Control for L4: the mutation harness itself introduces no difference."""

    factory = tool.mutant_factory(tool.extractor_sources())
    assert factory.__module__ != tool._default_factory().__module__
    assert tool.compare(committed, tool.generate(factory)) == []


def test_every_mutation_still_applies_and_is_detected(
    tool: ModuleType, committed: dict[str, Any]
) -> None:
    """L4: reordering stages or priorities changes output *values*, so it is caught.

    PI-1 re-expressed the five PI-0 mutations against the split extractor (same intent)
    and added a real stage swap. When a later refactor moves an anchor, this test fails
    on purpose and the mutation must be re-expressed again, never dropped.
    """

    results = tool.run_mutations(committed)
    assert [row["mutation"] for row in results] == [
        "last_writer_wins",
        "conditional_before_proposed",
        "signature_issuer_before_notice_header",
        "document_id_reassigned",
        "issuer_verb_before_notice_header",
        "effect_stage_before_events",
    ]
    for row in results:
        assert row["applied"], row
        assert row["detected"], row
        assert row["value_changed_entries"] >= 1, row


def test_compare_reports_each_kind_of_difference(tool: ModuleType) -> None:
    def snap(*entries: dict[str, Any]) -> dict[str, Any]:
        return {"entries": list(entries)}

    a = {"source": "s", "id": "a", "input_sha256": "1", "fields": {"fact:x": "1"}}
    b = {"source": "s", "id": "b", "input_sha256": "2", "fields": {"fact:x": "2"}}
    changed = {**a, "fields": {"fact:x": "9", "fact:y": "3"}}
    rows = tool.compare(snap(a, b), snap(changed, {**b, "input_sha256": "x"}))
    assert rows == [
        {"source": "s", "id": "a", "change": "output_changed", "fields": ["fact:x", "fact:y"]},
        {"source": "s", "id": "b", "change": "input_changed"},
    ]
    assert tool.compare(snap(a), snap(b)) == [
        {"source": "s", "id": "a", "change": "removed"},
        {"source": "s", "id": "b", "change": "added"},
    ]


def test_an_exception_is_recorded_as_behaviour(tool: ModuleType) -> None:
    class Broken:
        name = "broken"

        def extract(self, *args: object, **kwargs: object) -> object:
            raise ValueError("boom")

    fields = tool.record_fields(Broken, {"document_id": "d", "text": "x"})
    assert fields == {"!exception": tool._sha("ValueError")}


def test_cli_check_and_compare_exit_codes(
    tool: ModuleType, tmp_path: Path, current: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert tool.main(["check"]) == 0
    old = tmp_path / "old.json"
    old.write_text(tool.dumps(current), encoding="utf-8")
    tampered = json.loads(tool.dumps(current))
    tampered["entries"][0]["fields"]["subject"] = "0" * 64
    new = tmp_path / "new.json"
    new.write_text(json.dumps(tampered), encoding="utf-8")
    assert tool.main(["compare", str(old), str(old)]) == 0
    capsys.readouterr()
    assert tool.main(["compare", str(old), str(new)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["differences"] == 1
    assert report["rows"][0]["fields"] == ["subject"]


# --- review round 3: output document id --------------------------------------------------

V1_DIGEST = "e790a9c935b4da926ac7ebf1a5364a7c2417474fa5723f11827b0b33e5b359a3"
V2_DIGEST = "5e052a3225265ce075e26f39d1f927d8e9f1339a900023f8ab6fa668249055c9"


def test_the_v1_snapshot_is_kept_and_differs_only_by_the_new_field(
    tool: ModuleType,
) -> None:
    v1 = json.loads(tool.SNAPSHOT_V1.read_text(encoding="utf-8"))
    assert v1["schema"] == "odirag-policy-snapshot-v1" and v1["digest"] == V1_DIGEST
    v2 = json.loads(tool.SNAPSHOT_V2.read_text(encoding="utf-8"))
    assert v2["digest"] == V2_DIGEST
    report = tool.explain_v1(v1, v2)
    assert report["other"] == []
    record_level = sum(n for source, n in v2["counts"].items() if source != "regression-case")
    assert report["entries_with_only_the_new_document_id_field"] == record_level == 385


def test_every_change_between_snapshots_has_a_reason(tool: ModuleType, tmp_path: Path) -> None:
    """PI-2: the steps run from v2 to the current snapshot and explain every difference."""

    steps = json.loads(tool.CHANGES.read_text(encoding="utf-8"))
    names = [steps[0]["from"], *(step["to"] for step in steps)]
    assert names[0] == tool.SNAPSHOT_V2.name and names[-1] == tool.SNAPSHOT.name
    assert [step["from"] for step in steps] == names[:-1]
    assert tool.unexplained_changes() == []
    assert tool.main(["explain-changes"]) == 0

    for name in names:
        (tmp_path / name).write_bytes((tool.SNAPSHOT_DIR / name).read_bytes())
    dropped = steps[0]["changes"].pop()
    (tmp_path / tool.CHANGES.name).write_text(json.dumps(steps), encoding="utf-8")
    assert tool.unexplained_changes(tmp_path) == [
        {
            "to": steps[0]["to"],
            "problem": "unexplained",
            "source": dropped["source"],
            "id": dropped["id"],
        }
    ]


def test_a_record_returned_under_another_document_id_is_caught(
    tool: ModuleType, committed: dict[str, Any]
) -> None:
    """Codex's fifth mutant: evidence intact, only ``record.document_id`` changed."""

    from app.policy_intelligence.extraction import PolicyFactExtractor

    class Reassigning(PolicyFactExtractor):
        def extract(self, document_id: str, text: str, *, title: str = "", kind: Any = None) -> Any:
            record = super().extract(document_id, text, title=title, kind=kind)
            record.document_id = "other-" + document_id
            return record

    rows = tool.compare(committed, tool.generate(Reassigning))
    assert len(rows) == 385
    assert all(row["fields"] == ["document_id"] for row in rows)


def test_local_corpus_entries_never_carry_their_document_ids(
    tool: ModuleType, tmp_path: Path
) -> None:
    corpus = tmp_path / "local.jsonl"
    corpus.write_text(
        json.dumps(
            {"document_id": "real-doc-4711", "text": "《甲办法》\n本办法自2021年3月1日起施行。"}
        )
        + "\n",
        encoding="utf-8",
    )
    snapshot = tool.generate(tool._default_factory(), local=corpus)
    local = [entry for entry in snapshot["entries"] if entry["source"] == "local"]
    assert len(local) == 1 and local[0]["id"].startswith("local-")
    assert "real-doc-4711" not in tool.dumps(snapshot)
    assert snapshot["content"].startswith("LOCAL")
    inside = tool.REPO / "data" / "local-snapshot.json"
    assert tool.main(["generate", "--corpus", str(corpus), "--out", str(inside)]) == 1
    assert not inside.exists()
    assert tool.main(["generate", "--corpus", str(corpus), "--out", str(tmp_path / "s.json")]) == 0


# --- capture-tests is reproducible ------------------------------------------------------------


def test_every_policy_test_file_is_classified(tool: ModuleType) -> None:
    present = {
        path.relative_to(tool.BACKEND).as_posix()
        for path in tool.BACKEND.glob("tests/unit/test_policy_*.py")
    }
    assert set(tool.CAPTURE_FILES).isdisjoint(tool.NOT_CAPTURED)
    assert present == set(tool.CAPTURE_FILES) | set(tool.NOT_CAPTURED)


def test_capture_tests_reproduces_the_committed_inputs(tool: ModuleType, tmp_path: Path) -> None:
    """Rerunning capture-tests without a code change must not change the snapshot inputs."""

    out = tmp_path / "inputs.jsonl"
    assert tool.capture_tests(out) == 0
    assert out.read_text(encoding="utf-8") == tool.UNIT_TEST_INPUTS.read_text(encoding="utf-8")

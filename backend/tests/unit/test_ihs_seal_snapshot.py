"""IHS sealing must use exactly the bytes it checked. Only synthetic items."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from . import test_independent_set_tool as fixtures

ihs = fixtures.ihs


def material(tmp_path: Path) -> tuple[dict[str, Path], Path]:
    items = fixtures._plan_set(ihs.DEFAULT_PLAN, prefix="synthetic", seed=731)
    files = fixtures._formal_inputs(tmp_path, items)
    plan = fixtures._write_plan(tmp_path, ihs.DEFAULT_PLAN)
    return files, plan


@pytest.mark.parametrize(
    "changed",
    [
        "items",
        "authors",
        "exposed-documents",
        "exposed-families",
        "exposed-questions",
        "protocol",
        "plan",
    ],
)
def test_changed_input_after_successful_check_blocks_sealing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    files, plan = material(tmp_path)
    target = {**files, "plan": plan}[changed]
    previous = ihs._run_check

    def rotate(*args: Any, **kwargs: Any) -> Any:
        report, items = previous(*args, **kwargs)
        assert not report.errors
        if changed == "exposed-documents":
            target.write_text(items[0].source_document_ids[0] + "\n", encoding="utf-8")
        elif changed == "exposed-families":
            target.write_text(items[0].document_family + "\n", encoding="utf-8")
        elif changed == "authors":
            rows = [json.loads(row) for row in target.read_text().splitlines()]
            rows[0]["author_id"] = "ann-a"
            fixtures._write_jsonl(target, rows)
        elif changed == "exposed-questions":
            fixtures._write_jsonl(target, [{"question": items[0].question}])
        elif changed == "plan":
            target.write_text("{}", encoding="utf-8")
        else:
            target.write_text("changed after check", encoding="utf-8")
        return report, items

    monkeypatch.setattr(ihs, "_run_check", rotate)
    assert fixtures._cli_seal(tmp_path, files, "formal", plan) == 1
    assert not any(path.exists() for path in fixtures._outputs(tmp_path, "formal").values())


def test_one_read_per_path_with_crlf_and_repeated_question_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files, plan = material(tmp_path)
    docs = files["exposed-documents"]
    docs.write_bytes(b"dev-id\r\nsecond-id\r\n")
    expected = ihs.file_sha256(docs)
    arrivals: Counter[Path] = Counter()
    original = Path.open
    sources = {*files.values(), plan}
    args = ["seal", "--tier", "formal", "--cutoff", "2026-09-01", "--plan", str(plan)]
    outputs = fixtures._outputs(tmp_path, "formal")
    for flag, path in {**files, **outputs}.items():
        args.extend(["--" + flag, str(path)])
    args.extend(["--exposed-questions", str(files["exposed-questions"])])

    def count_reads(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path in sources:
            arrivals[path] += 1
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", count_reads)
    assert ihs.main(args) == 0
    assert arrivals == Counter(sources)
    published = json.loads(outputs["commitment"].read_text(encoding="utf-8"))
    assert published["bindings"]["exposed_documents"] == [expected]
    assert len(published["bindings"]["exposed_questions"]) == 2
    assert (
        ihs.main([*fixtures._verify_argv(tmp_path, "formal"), "--exposed-documents", str(docs)])
        == 0
    )


@pytest.mark.parametrize("source", ["absent", "directory", "encoding"])
def test_unreadable_input_never_prints_private_data(
    tmp_path: Path, source: str, capsys: pytest.CaptureFixture[str]
) -> None:
    files, plan = material(tmp_path)
    marker = "private-identifier"
    path = tmp_path / marker
    if source == "directory":
        path.mkdir()
    elif source == "encoding":
        path.write_bytes(b"\xff" + marker.encode())
    files["authors"] = path
    assert fixtures._cli_seal(tmp_path, files, "formal", plan) == 1
    result = capsys.readouterr()
    assert marker not in result.out + result.err
    assert not any(path.exists() for path in fixtures._outputs(tmp_path, "formal").values())

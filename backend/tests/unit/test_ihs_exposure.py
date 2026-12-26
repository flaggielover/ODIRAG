"""Synthetic EV-1 input only."""

import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts" / "eval"
STAGES = [f"{k}_results_json" for k in ("bm25", "vector", "fusion", "rerank")] + [
    "final_context_json"
]


@pytest.fixture
def exporter(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import ihs_exposure

    def write(name, *rows):
        (tmp_path / name).write_text("".join(json.dumps(row) + "\n" for row in rows))

    write(
        "registry",
        *[{"document_id": str(i), "document_family": f"f{i if i != 7 else 0}"} for i in range(9)],
    )
    write("dev", {"document_id": "5"})
    write("more", {"document_id": "6"})
    write("manifest", {"trace_id": "private"})
    trace = {
        "trace_id": "private",
        **{stage: [{"document_id": str(i)}] for i, stage in enumerate(STAGES)},
    }
    write("traces", trace)
    args = ["ev1", "--out", str(tmp_path)]
    for key in ("registry", "manifest", "traces"):
        args.extend(["--" + key, str(tmp_path / key)])
    for key in ("dev", "more"):
        args.extend(["--development", str(tmp_path / key)])
    monkeypatch.setattr(sys, "argv", args)
    return ihs_exposure, write, trace


def test_all_stages_and_sibling_round_trip(exporter, tmp_path, capsys):
    tool, _, _ = exporter
    assert tool.main() == 0
    assert capsys.readouterr().out == "direct=7 expanded=8 families=7\n"
    for name, expected in (
        ("documents", {str(i) for i in range(8)}),
        ("families", {f"f{i}" for i in range(7)}),
    ):
        path = tmp_path / (name + ".txt")
        assert tool.ihs.read_lines(path) == expected
        assert path.read_text().splitlines() == sorted(expected)
        assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "bad", [None, 1, [], "", "#id", " id", "id ", "a\nb", "a\u2028b", "a\x85b"]
)
def test_reject_ambiguous_registry_identifiers(exporter, bad, tmp_path):
    tool, write, _ = exporter
    write("registry", {"document_id": "1", "document_family": bad})
    with pytest.raises(ValueError):
        tool.expand(tmp_path / "registry", {"1"})


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "duplicate",
        "unknown",
        "stage",
        "empty",
        "malformed",
        "content",
        "duplicate_key",
        "unregistered",
        "conflict",
        "existing",
        "manifest",
    ],
)
def test_no_partial_output_or_sensitive_diagnostic(exporter, case, tmp_path, capsys):
    tool, write, trace = exporter
    if case == "missing":
        write("manifest", {"trace_id": "private"}, {"trace_id": "absent"})
    elif case == "duplicate":
        write("traces", trace, trace)
    elif case == "unknown":
        write("traces", {**trace, "trace_id": "other"})
    elif case == "stage":
        trace.pop(STAGES[0])
        write("traces", trace)
    elif case == "empty":
        write("more")
    elif case == "malformed":
        write("traces", {**trace, STAGES[0]: None})
    elif case == "content":
        trace[STAGES[0]][0]["content"] = "private"
        write("traces", trace)
    elif case == "duplicate_key":
        (tmp_path / "dev").write_text('{"document_id":"private","document_id":"1"}')
    elif case == "unregistered":
        write("dev", {"document_id": "private"})
    elif case == "conflict":
        with (tmp_path / "registry").open("a") as stream:
            stream.write('{"document_id":"1","document_family":"private"}\n')
    elif case == "manifest":
        write("manifest", {"trace_id": "private"}, {"trace_id": "private"})
    else:
        (tmp_path / "families.txt").write_text("private")
    assert tool.main() == 2
    captured = capsys.readouterr()
    assert not captured.out and "private" not in captured.err and str(tmp_path) not in captured.err
    assert not (tmp_path / "documents.txt").exists()
    if case == "existing":
        assert (tmp_path / "families.txt").read_text() == "private"
    else:
        assert not (tmp_path / "families.txt").exists()
    assert not list(tmp_path.glob(".ihs-*"))

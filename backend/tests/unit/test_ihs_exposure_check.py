"""Synthetic EV-1 projections only. No actual exports or evaluation questions."""

import hashlib
import importlib
import json

import pytest

from . import test_ihs_exposure as ex
from . import test_independent_set_tool as fx

exporter = ex.exporter


def pin(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def public(tmp_path_factory):
    folder = tmp_path_factory.mktemp("test-seal")
    items = fx._plan_set(fx.ihs.DEFAULT_PLAN, prefix="synthetic", seed=731)
    files = fx._formal_inputs(folder, items)
    files["exposed-documents"].write_text("".join(f"{n}\n" for n in range(8)))
    files["exposed-families"].write_text("".join(f"f{n}\n" for n in range(7)))
    assert fx._cli_seal(folder, files, "formal") == 0
    return json.loads(fx._outputs(folder, "formal")["commitment"].read_text())


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "crossed",
        "old-batch",
        "bad-commitment",
        "altered",
        "bad-receipt",
        "substitute",
        "extra-field",
        "missing-dev",
        "lost-trace",
        "malformed",
        "repeat-key",
        "unknown-document",
        "inconsistent-set",
        "order-only",
    ],
)
def test_recompute_role_specific_inputs(exporter, public, tmp_path, capsys, fault, monkeypatch):
    tool = importlib.import_module("ihs_exposure_check")
    _, write, trace = exporter
    if fault == "old-batch":
        trace[ex.STAGES[0]].append({"document_id": "8"})
        write("traces", trace)
    if fault == "lost-trace":
        write("manifest", {"trace_id": "unseen"})
    if fault == "unknown-document":
        write("dev", {"document_id": "private"})
    if fault == "malformed":
        (tmp_path / "dev").write_bytes(b"\xff")
    roles = ("registry", "manifest", "traces")
    receipt = {name: pin(tmp_path / name) for name in roles}
    receipt["development"] = [pin(tmp_path / name) for name in ("dev", "more")]
    if fault == "extra-field":
        receipt["trace_id"] = "private"
    source = tmp_path / "receipt"
    source.write_text(json.dumps(receipt))
    if fault == "repeat-key":
        source.write_text('{"traces":"bad",' + source.read_text()[1:])
    expected = pin(source)
    if fault == "bad-receipt":
        source.write_text(source.read_text() + " ")
    if fault == "substitute":
        write("dev", {"document_id": "6"})
    pub = json.loads(json.dumps(public))
    bindings = pub["bindings"]
    if fault == "crossed":
        bindings["exposed_documents"], bindings["exposed_families"] = (
            bindings["exposed_families"],
            bindings["exposed_documents"],
        )
    if fault == "inconsistent-set":
        pub["set_sha256"] = "0" * 64
    pub["commitment_sha256"] = fx.ihs.commitment_sha256(pub)
    if fault == "altered":
        pub["items"] = 3
    commitment = tmp_path / "commitment"
    commitment.write_text(json.dumps(pub))
    args = [
        "--receipt",
        str(source),
        "--expect-receipt-sha256",
        expected,
        "--commitment",
        str(commitment),
        "--expect-commitment-sha256",
        "0" * 64 if fault == "bad-commitment" else pub["commitment_sha256"],
    ]
    for name in roles:
        args.extend(["--" + name, str(tmp_path / name)])
    dev = ["dev"] if fault == "missing-dev" else ["dev", "more"]
    for name in reversed(dev) if fault == "order-only" else dev:
        args.extend(["--development", str(tmp_path / name)])
    monkeypatch.setattr(tool.tempfile, "tempdir", str(tmp_path))
    before = set(tmp_path.iterdir())
    capsys.readouterr()
    rc = tool.main(args)
    result = capsys.readouterr()
    assert set(tmp_path.iterdir()) == before
    if fault in ("none", "order-only"):
        assert rc == 0 and not result.err
        assert json.loads(result.out) == {
            "scope": "exposure_bindings_only",
            "release_authorized": False,
        }
    else:
        assert rc == 2 and not result.out
        assert result.err == "Exposure check failed. No records released.\n"


def test_snapshot_survives_source_rotation(exporter, tmp_path):
    tool = importlib.import_module("ihs_exposure_check")
    source, target = tmp_path / "traces", tmp_path / "checked"
    original = pin(source)
    assert tool.snapshot(source, target) == original
    source.write_bytes(b"changed")
    assert pin(target) == original != pin(source)
    assert target.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        tool.snapshot(source, target)

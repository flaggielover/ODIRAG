"""Read-only G1 evidence: compare pytest identities, not just xfail counts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

IDENTIFIER = re.compile("[0-9a-f]{64}")
OUTCOMES = {"passed", "skipped", "xfail", "failed", "xpass", "incomplete"}
LANES = ("sqlite", "postgres-2.0", "postgres-2.1")


def _hash(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _key(nodeid: str) -> str:
    return _hash(nodeid.encode("utf-8"))


def _row(item: Any) -> dict[str, Any]:
    marks = list(item.iter_markers(name="xfail"))
    strict = item.config.getini("xfail_strict")
    return {
        "outcome": "incomplete",
        "marks": [
            {
                "strict": mark.kwargs.get("strict", strict) is True,
                "reason": _key(str(mark.kwargs.get("reason", ""))),
            }
            for mark in marks
        ],
    }


class Recorder:
    def __init__(self, path: Path, lane: str):
        self.path = path
        self.lane = lane
        self.items: dict[str, dict[str, Any]] = {}
        self.closed: set[str] = set()
        self.calls: set[str] = set()
        self.invalid = False

    def pytest_deselected(self, items: list[Any]) -> None:
        if items:
            self.invalid = True

    def pytest_collection_finish(self, session: Any) -> None:
        # The phase-6 baseline has unconditional strict xfails only. Refuse
        # invisible condition changes and marks that bypass the test body.
        if session.config.option.runxfail or session.config.option.collectonly:
            self.invalid = True
        for item in session.items:
            for mark in item.iter_markers(name="xfail"):
                if mark.args or set(mark.kwargs) - {"reason", "strict"}:
                    self.invalid = True
            key = _key(item.nodeid)
            if key in self.items:
                self.invalid = True
            self.items[key] = _row(item)

    def pytest_runtest_logreport(self, report: Any) -> None:
        key = _key(report.nodeid)
        if key not in self.items or key in self.closed:
            self.invalid = True
            return
        row = self.items[key]
        if report.when == "call":
            if key in self.calls:
                self.invalid = True
            self.calls.add(key)
        if report.when == "teardown":
            self.closed.add(key)
        if report.failed:
            row["outcome"] = "failed"
        elif row["outcome"] != "failed":
            if hasattr(report, "wasxfail"):
                if report.when != "call":
                    self.invalid = True
                row["outcome"] = "xfail" if report.skipped else "xpass"
            elif report.skipped:
                row["outcome"] = "skipped"
            elif report.when == "call":
                row["outcome"] = "passed"

    def pytest_sessionfinish(self, session: Any, exitstatus: int) -> None:
        evidence = {
            "schema": "g1-inventory-v1",
            "lane": self.lane,
            "exit": int(exitstatus),
            "complete": bool(self.items)
            and not self.invalid
            and self.closed == self.items.keys(),
            "items": self.items,
        }
        raw = (
            json.dumps(evidence, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode()
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as output:
            output.write(raw)


def pytest_addoption(parser: Any) -> None:
    parser.addoption("--g1-output", type=Path)
    parser.addoption("--g1-lane", choices=LANES)


def _lane_matches(lane: str) -> bool:
    # Only a consistency check. The driver declaration cannot establish
    # connectivity, database isolation, or that a CI job ran.
    pg = bool(os.environ.get("ODIRAG_TEST_POSTGRES_URL", "").strip())
    if lane == "sqlite":
        return not pg
    if lane not in LANES or not pg:
        return False
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("SQLAlchemy").startswith(lane.removeprefix("postgres-") + ".")
    except PackageNotFoundError:
        return False


def pytest_configure(config: Any) -> None:
    import pytest

    path, lane = config.getoption("--g1-output"), config.getoption("--g1-lane")
    if not path or not _lane_matches(lane) or path.exists():
        raise pytest.UsageError("G1 requires a new output and a matching lane")

    class CheckedRecorder(Recorder):
        @pytest.hookimpl(tryfirst=True)
        def pytest_runtest_makereport(self, item: Any, call: Any) -> None:
            # An E-02 assertion failure must not turn into an import error,
            # imperative pytest.xfail(), fixture failure, or early return.
            if call.when != "call":
                return
            key = _key(item.nodeid)
            marks = self.items.get(key, {}).get("marks")
            if marks != _row(item)["marks"]:
                self.invalid = True
            if marks and not (
                call.excinfo and call.excinfo.errisinstance(AssertionError)
            ):
                self.invalid = True

    config.pluginmanager.register(CheckedRecorder(path, lane), "g1_recorder")


def _require(ok: bool) -> None:
    if not ok:
        raise ValueError("invalid evidence")


def _object(entries: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(entries)
    _require(len(result) == len(entries))
    return result


def _fields(obj: Any, names: set[str]) -> None:
    _require(type(obj) is dict and set(obj) == names)


def _identifier(value: Any) -> None:
    _require(isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None)


def _load(raw: bytes, pin: str) -> dict[str, Any]:
    _require(_hash(raw) == pin)
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    _fields(data, {"schema", "lane", "exit", "complete", "items"})
    _require(data["schema"] == "g1-inventory-v1" and data["lane"] in LANES)
    _require(
        type(data["exit"]) is int and data["exit"] == 0 and data["complete"] is True
    )
    _require(isinstance(data["items"], dict) and bool(data["items"]))
    for key, row in data["items"].items():
        _identifier(key)
        _fields(row, {"outcome", "marks"})
        _require(row["outcome"] in OUTCOMES and isinstance(row["marks"], list))
        for mark in row["marks"]:
            _fields(mark, {"strict", "reason"})
            _require(type(mark["strict"]) is bool)
            _identifier(mark["reason"])
    return data


def _invalid(row: dict[str, Any]) -> bool:
    if row["outcome"] not in {"passed", "skipped", "xfail"}:
        return True
    if row["marks"]:
        return (
            row["outcome"] != "xfail"
            or len(row["marks"]) != 1
            or not row["marks"][0]["strict"]
        )
    return row["outcome"] == "xfail"


def compare(
    base: bytes, candidate: bytes, base_pin: str, candidate_pin: str
) -> dict[str, Any]:
    """Check node identities even if the headline number of expected failures is equal."""
    first, second = _load(base, base_pin), _load(candidate, candidate_pin)
    _require(first["lane"] == second["lane"])
    old, new = first["items"], second["items"]
    findings = {
        "invalid_baseline": sorted(k for k, v in old.items() if _invalid(v)),
        "invalid_candidate": sorted(k for k, v in new.items() if _invalid(v)),
        "missing": sorted(old.keys() - new.keys()),
        "new_skip": sorted(
            k for k, v in new.items() if v["outcome"] == "skipped" and old.get(k) != v
        ),
        "new_or_changed_xfail": sorted(
            k for k, v in new.items() if v["marks"] and old.get(k) != v
        ),
    }
    return {
        "scope": "pytest_inventory_only",
        "lane": first["lane"],
        "base_sha256": base_pin,
        "candidate_sha256": candidate_pin,
        "baseline_count": len(old),
        "candidate_count": len(new),
        "xfail_to_pass": sum(
            new[k]["outcome"] == "passed"
            and old[k]["outcome"] == "xfail"
            and not new[k]["marks"]
            for k in old.keys() & new.keys()
        ),
        "findings": findings,
        "review_required": any(findings.values()),
        "g1_authorized": False,
        "release_authorized": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--expect-baseline-sha256", required=True)
    parser.add_argument("--expect-candidate-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        result = compare(
            args.baseline.read_bytes(),
            args.candidate.read_bytes(),
            args.expect_baseline_sha256,
            args.expect_candidate_sha256,
        )
    except (TypeError, ValueError, KeyError, OSError, RecursionError, OverflowError):
        print("Invalid or incomplete G1 inventory. No decision.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return int(result["review_required"])


if __name__ == "__main__":
    raise SystemExit(main())

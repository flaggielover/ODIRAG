#!/usr/bin/env python3
"""Differential behaviour snapshot of ``PolicyFactExtractor`` (PI-0).

The snapshot pins what the extractor produces today so that a pure refactor
(PI-1) can prove it changed nothing, and a semantic fix (PI-2) can list exactly
what it changed. It holds hashes and document IDs only, never input text.

Inputs (all synthetic; restricted corpus text is never committed):

* ``unit-tests``: every distinct ``extract`` call made by the policy unit tests,
  captured once with ``capture-tests`` into a committed JSONL file;
* ``contract``: hand-written boundary, priority and PI-S1..S6 inputs;
* ``regression``: the documents of the synthetic regression set, plus the
  actual value of every expectation of every case (knowledge-base level);
* ``local`` (optional, ``--corpus``): a local JSONL corpus; its entries are
  reported but must not be committed.

Each entry records a hash of the input and, per output field, a hash of the
canonical JSON of that field, so ``compare`` says which fields changed.

Commands (run from the repository root or anywhere; paths default to the
committed files):

    python scripts/dev/policy_snapshot.py generate --out snap.json
    python scripts/dev/policy_snapshot.py check            # against the committed snapshot
    python scripts/dev/policy_snapshot.py compare old.json new.json
    python scripts/dev/policy_snapshot.py explain-changes  # every semantic change has a reason
    python scripts/dev/policy_snapshot.py mutate           # L4: every mutation must be caught
    python scripts/dev/policy_snapshot.py capture-tests    # refresh the unit-test inputs

``check`` and ``compare`` exit 1 when anything differs; ``mutate`` exits 1 when
a mutation is not detected or no longer applies.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

DATA = REPO / "data" / "evaluation" / "v2" / "policy_intelligence"
SNAPSHOT_DIR = DATA / "snapshot"
UNIT_TEST_INPUTS = SNAPSHOT_DIR / "inputs_unit_tests_v1.jsonl"
CONTRACT_INPUTS = SNAPSHOT_DIR / "inputs_contract_v1.jsonl"
REGRESSION_SET = DATA / "regression_dev_v1.jsonl"
SNAPSHOT = SNAPSHOT_DIR / "snapshot_v6.json"
# Earlier snapshots are kept frozen for comparison. v1 had no output document_id
# (see explain_v1()); v2 pins the behaviour before the PI-2 semantic fixes.
SNAPSHOT_V1 = SNAPSHOT_DIR / "snapshot_v1.json"
SNAPSHOT_V2 = SNAPSHOT_DIR / "snapshot_v2.json"
# Why each entry differs from the previous snapshot: one row per changed entry.
CHANGES = SNAPSHOT_DIR / "snapshot_changes.json"
SCHEMA = "odirag-policy-snapshot-v2"
PACKAGE = BACKEND / "app" / "policy_intelligence"

# Unit-test files whose extract() calls are captured (the L0 suite). The PI-0
# files are not captured: the snapshot and CLI tests run the snapshot itself, and
# the contract tests pin their own inputs. A new policy test file must be added to
# one of the two lists (a test checks that every test_policy_*.py is classified),
# so that rerunning capture-tests never changes the inputs by itself.
CAPTURE_FILES = (
    "tests/unit/test_policy_document_number_identity.py",
    "tests/unit/test_policy_effective_subject_binding.py",
    "tests/unit/test_policy_intelligence.py",
    "tests/unit/test_policy_intelligence_v2.py",
    "tests/unit/test_policy_number_mentions.py",
    "tests/unit/test_policy_results_release.py",
    "tests/unit/test_policy_same_title_versions.py",
)
NOT_CAPTURED = (
    "tests/unit/test_policy_behaviour_contract.py",
    # pins its own inputs: the frozen WP-POL set and the author's checks are scored there,
    # and capturing them would change the committed snapshot inputs
    "tests/unit/test_policy_events.py",
    # scores what a knowledge base says over several documents (POL-2) from its own data file;
    # that extraction itself is unchanged is checked by the inputs already captured
    "tests/unit/test_policy_commencement.py",
    # check the integrity of the frozen WP-POL sets only; never call the extractor
    "tests/unit/test_policy_commencement_contract.py",
    "tests/unit/test_policy_events_contract.py",
    "tests/unit/test_policy_extraction_structure.py",
    "tests/unit/test_policy_offline_cli.py",
    "tests/unit/test_policy_semantic_fixes.py",
    "tests/unit/test_policy_snapshot.py",
)

Factory = Callable[[], Any]


def _canonical(value: Any) -> str:
    def plain(item: Any) -> Any:
        if isinstance(item, date):
            return item.isoformat()
        if isinstance(item, dict):
            return {str(key): plain(val) for key, val in item.items()}
        if isinstance(item, (list, tuple, set, frozenset)):
            values = [plain(val) for val in item]
            return sorted(values, key=_canonical) if isinstance(item, (set, frozenset)) else values
        if hasattr(item, "value") and not isinstance(item, (str, int, float, bool)):
            return item.value  # enums
        return item

    return json.dumps(plain(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{path}:{number}: invalid JSON: {exc.msg}") from None
    return rows


def input_key(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "document_id": row["document_id"],
        "text": row["text"],
        "title": row.get("title") or "",
        "kind": row.get("kind", row.get("document_kind")),
    }


def record_fields(factory: Factory, row: dict[str, Any]) -> dict[str, str]:
    """Per-field hashes of one extraction; an exception is a value too."""

    key = input_key(row)
    try:
        record = factory().extract(
            key["document_id"], key["text"], title=key["title"], kind=key["kind"]
        )
    except Exception as exc:  # the exception type is behaviour to pin
        return {"!exception": _sha(type(exc).__name__)}
    data = record.as_dict()
    fields = {f"fact:{name}": _sha(fact) for name, fact in data["facts"].items()}
    # v2: the output document id. Records are indexed by it downstream, so an extractor
    # that returned a record under another id must change the snapshot (review round 3).
    fields["document_id"] = _sha(data["document_id"])
    fields["subject"] = _sha(data["subject"])
    fields["relations"] = _sha(data["relations"])
    fields["fact_names_in_write_order"] = _sha(list(record.facts))
    return fields


@contextmanager
def _regression_extractor(factory: Factory) -> Iterator[None]:
    module = importlib.import_module("app.policy_intelligence.regression")
    original = module.PolicyFactExtractor
    module.PolicyFactExtractor = factory  # type: ignore[attr-defined]
    try:
        yield
    finally:
        module.PolicyFactExtractor = original  # type: ignore[attr-defined]


def regression_entries(factory: Factory, path: Path) -> list[dict[str, Any]]:
    from app.policy_intelligence.regression import check_case

    entries = []
    for case in load_jsonl(path):
        for doc in case["documents"]:
            row = {**doc, "kind": doc.get("document_kind")}
            entries.append(
                _entry("regression", f"{case['case_id']}/{doc['document_id']}", row, factory)
            )
        with _regression_extractor(factory):
            try:
                rows = check_case(case)
                actual: Any = [row["actual"] for row in rows]
            except Exception as exc:  # pinned as behaviour too
                actual = {"!exception": type(exc).__name__}
        entries.append(
            {
                "source": "regression-case",
                "id": case["case_id"],
                "input_sha256": _sha(case["documents"]),
                "fields": {"expectations": _sha(actual)},
            }
        )
    return entries


def _entry(source: str, entry_id: str, row: dict[str, Any], factory: Factory) -> dict[str, Any]:
    return {
        "source": source,
        "id": entry_id,
        "input_sha256": _sha(input_key(row)),
        "fields": record_fields(factory, row),
    }


def generate(
    factory: Factory,
    *,
    unit_tests: Path = UNIT_TEST_INPUTS,
    contract: Path = CONTRACT_INPUTS,
    regression: Path = REGRESSION_SET,
    local: Path | None = None,
) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    for source, path in (("unit-tests", unit_tests), ("contract", contract)):
        for row in load_jsonl(path):
            entries.append(_entry(source, row["id"], row, factory))
    entries.extend(regression_entries(factory, regression))
    if local is not None:
        for number, row in enumerate(load_jsonl(local), start=1):
            # Local corpus ids may be real document ids: only a hash of them is kept.
            ident = _sha(str(row.get("document_id") or number))[:16]
            entries.append(_entry("local", f"local-{ident}", row, factory))
    entries.sort(key=lambda item: (item["source"], item["id"]))
    seen: set[tuple[str, str]] = set()
    for item in entries:
        identity = (item["source"], item["id"])
        if identity in seen:
            raise SystemExit(f"duplicate snapshot entry {identity}")
        seen.add(identity)
    counts: dict[str, int] = {}
    for item in entries:
        counts[item["source"]] = counts.get(item["source"], 0) + 1
    return {
        "schema": SCHEMA,
        "extractor": getattr(factory(), "name", "unknown"),
        "content": (
            "LOCAL: hashes only, but derived from a local corpus; never commit or publish"
            if local is not None
            else "hashes and synthetic IDs only; no input text"
        ),
        "counts": dict(sorted(counts.items())),
        "digest": _sha(entries),
        "entries": entries,
    }


def dumps(snapshot: dict[str, Any]) -> str:
    return json.dumps(snapshot, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def compare(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    """Differences between two snapshots, one row per entry that differs."""

    def index(snapshot: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
        return {(item["source"], item["id"]): item for item in snapshot["entries"]}

    before, after = index(old), index(new)
    rows: list[dict[str, Any]] = []
    for key in sorted(set(before) | set(after)):
        a, b = before.get(key), after.get(key)
        if a is None or b is None:
            rows.append(
                {"source": key[0], "id": key[1], "change": "added" if a is None else "removed"}
            )
            continue
        if a["input_sha256"] != b["input_sha256"]:
            rows.append({"source": key[0], "id": key[1], "change": "input_changed"})
            continue
        fields = sorted(
            name
            for name in set(a["fields"]) | set(b["fields"])
            if a["fields"].get(name) != b["fields"].get(name)
        )
        if fields:
            rows.append(
                {"source": key[0], "id": key[1], "change": "output_changed", "fields": fields}
            )
    return rows


def explain_v1(v1: dict[str, Any], v2: dict[str, Any]) -> dict[str, Any]:
    """How the v2 snapshot differs from the frozen v1: only by the new ``document_id`` field.

    Every record-level entry gains that field; nothing else may differ. Any other
    difference is listed under ``other`` and means the extractor itself changed.
    """

    rows = compare(v1, v2)
    added_field_only = [
        row
        for row in rows
        if row["change"] == "output_changed" and row.get("fields") == ["document_id"]
    ]
    other = [row for row in rows if row not in added_field_only]
    return {
        "v1_digest": v1["digest"],
        "v2_digest": v2["digest"],
        "entries_with_only_the_new_document_id_field": len(added_field_only),
        "other": other,
    }


def unexplained_changes(directory: Path = SNAPSHOT_DIR) -> list[dict[str, Any]]:
    """Differences between consecutive snapshots that ``CHANGES`` does not explain.

    Every changed entry must be listed with exactly the fields that changed, the fix
    it belongs to and a reason; a listed change that did not happen is reported too.
    """

    def key(row: dict[str, Any]) -> tuple[str, str, str, tuple[str, ...]]:
        return row["source"], row["id"], row["change"], tuple(row.get("fields", ()))

    problems: list[dict[str, Any]] = []
    for step in json.loads((directory / CHANGES.name).read_text(encoding="utf-8")):
        old, new = (
            json.loads((directory / step[name]).read_text(encoding="utf-8"))
            for name in ("from", "to")
        )
        actual = {key(row) for row in compare(old, new)}
        listed = {key(row) for row in step["changes"] if row.get("fix") and row.get("reason")}
        for problem, rows in (("unexplained", actual - listed), ("not_found", listed - actual)):
            problems.extend(
                {"to": step["to"], "problem": problem, "source": row[0], "id": row[1]}
                for row in sorted(rows)
            )
    return problems


# --- L4 mutation check -------------------------------------------------------


@dataclass(frozen=True)
class Mutation:
    name: str
    description: str
    path: str  # the mutated file, relative to app/policy_intelligence
    apply: Callable[[str], str]


def _replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise LookupError(f"mutation anchor not found exactly once: {old[:60]!r}")
    return source.replace(old, new)


def _swap(source: str, first: str, second: str) -> str:
    """Exchange the texts ``first`` and ``second``; what stands between them stays."""

    for marker in (first, second):
        if source.count(marker) != 1:
            raise LookupError(f"mutation anchor not found exactly once: {marker[:60]!r}")
    i, j = source.index(first), source.index(second)
    if not i + len(first) <= j:
        raise LookupError("mutation blocks are not in the expected order")
    between = source[i + len(first) : j]
    return source[:i] + second + between + first + source[j + len(second) :]


def _block(source: str, start: str, end: str) -> str:
    """The text from ``start`` up to the next ``end`` (excluded)."""

    if source.count(start) != 1 or end not in source[source.index(start) :]:
        raise LookupError(f"mutation block not found exactly once: {start[:60]!r}")
    begin = source.index(start)
    return source[begin : source.index(end, begin)]


# The first five are the PI-0 mutations with the same intent. PI-1 turned the order of the
# issuer rules into a priority table, so the two "stage swap" mutations swap ranks in it.
# The last one swaps two real stages, which now matters through what a stage reads.
MUTATIONS = (
    Mutation(
        "last_writer_wins",
        "a later candidate overwrites an existing fact instead of keeping the first one",
        "fact_extraction/assembly.py",
        lambda s: _replace_once(
            s,
            "if kept is None or _rank(name, candidate.rule) < _rank(name, kept.rule):",
            "if True:",
        ),
    ),
    Mutation(
        "conditional_before_proposed",
        "without a definite date, a conditional date outranks a proposed one",
        "fact_extraction/rules/effect.py",
        lambda s: _swap(
            s,
            '    (EffectModality.PROPOSED, "proposed_effective_on"),\n',
            '    (EffectModality.CONDITIONAL, "conditional_effective_on"),\n',
        ),
    ),
    Mutation(
        "signature_issuer_before_notice_header",
        "priority swap: the signature-block issuer outranks the notice-header issuer",
        "fact_extraction/assembly.py",
        lambda s: _swap(
            s,
            '            "notice_header_issuer",\n',
            '            "signature_issuer",\n',
        ),
    ),
    Mutation(
        "document_id_reassigned",
        "the returned record carries another document id (evidence unchanged)",
        "extraction.py",
        lambda s: _replace_once(
            s,
            "return PolicyRecord(document_id, ",
            "return PolicyRecord('mutant-' + document_id, ",
        ),
    ),
    Mutation(
        "issuer_verb_before_notice_header",
        "priority swap: the 'X印发《…》' issuer outranks the notice-header issuer",
        "fact_extraction/assembly.py",
        lambda s: _swap(
            s,
            '            "notice_header_issuer",\n',
            '            "issuer_verb",\n',
        ),
    ),
    Mutation(
        "effect_stage_before_events",
        "stage swap: effective dates are read before the events that date them",
        "fact_extraction/stages.py",
        lambda s: _swap(
            s,
            _block(
                s,
                '    Stage(\n        "narrated_events",',
                '    Stage(\n        "issuer_verb_and_page",',
            ),
            _block(
                s,
                '    Stage(\n        "effective_dates",',
                '    Stage(\n        "validity",',
            ),
        ),
    ),
)

_MUTANT_PACKAGE = "_policy_extraction_mutant"


def extractor_sources() -> dict[str, str]:
    """Every source file of the extractor: the entry module and its components."""

    files = [
        PACKAGE / "extraction.py",
        *sorted((PACKAGE / "fact_extraction").rglob("*.py")),
    ]
    return {
        path.relative_to(PACKAGE).as_posix(): path.read_text(encoding="utf-8") for path in files
    }


def mutant_factory(sources: dict[str, str]) -> Factory:
    """The extractor class built from ``sources`` in a private package.

    Imports between the extractor's own files are redirected into that package, so
    a mutated component is really the one used; the data model and the 文号 identity
    module are the repository's.
    """

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / _MUTANT_PACKAGE
        for relative, source in sources.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            for name in ("extraction", "fact_extraction"):
                source = source.replace(
                    f"app.policy_intelligence.{name}", f"{_MUTANT_PACKAGE}.{name}"
                )
            target.write_text(source, encoding="utf-8")
        (root / "__init__.py").touch()
        sys.path.insert(0, tmp)
        importlib.invalidate_caches()
        try:  # trusted: the repository's own source
            module = importlib.import_module(f"{_MUTANT_PACKAGE}.extraction")
        finally:
            sys.path.remove(tmp)
            for name in [n for n in sys.modules if n.split(".")[0] == _MUTANT_PACKAGE]:
                del sys.modules[name]
    return module.PolicyFactExtractor  # type: ignore[no-any-return]


def run_mutations(baseline: dict[str, Any], **paths: Any) -> list[dict[str, Any]]:
    sources = extractor_sources()
    results = []
    for mutation in MUTATIONS:
        try:
            mutated = {**sources, mutation.path: mutation.apply(sources[mutation.path])}
        except LookupError as exc:  # also a missing file (KeyError)
            results.append({"mutation": mutation.name, "applied": False, "detail": str(exc)})
            continue
        differences = compare(baseline, generate(mutant_factory(mutated), **paths))
        # Entries whose output values changed, not only the order facts were written in.
        valued = [
            row
            for row in differences
            if row["change"] != "output_changed"
            or set(row["fields"]) - {"fact_names_in_write_order"}
        ]
        results.append(
            {
                "mutation": mutation.name,
                "applied": True,
                "detected": bool(valued),
                "changed_entries": len(differences),
                "value_changed_entries": len(valued),
                "description": mutation.description,
            }
        )
    return results


# --- unit-test input capture -------------------------------------------------

_PLUGIN = """
import json, os
from app.policy_intelligence.extraction import PolicyFactExtractor

_original = PolicyFactExtractor.extract
_out = os.environ["POLICY_SNAPSHOT_CAPTURE"]


def _recording(self, document_id, text, *, title="", kind=None):
    if isinstance(document_id, str) and isinstance(text, str) and isinstance(title, str):
        with open(_out, "a", encoding="utf-8") as handle:
            row = {"document_id": document_id, "text": text, "title": title, "kind": kind}
            handle.write(json.dumps(row, ensure_ascii=False) + "\\n")
    return _original(self, document_id, text, title=title, kind=kind)


PolicyFactExtractor.extract = _recording
"""


def capture_tests(out: Path) -> int:
    files = list(CAPTURE_FILES)
    with tempfile.TemporaryDirectory() as tmp:
        plugin = Path(tmp) / "policy_snapshot_capture.py"
        plugin.write_text(_PLUGIN, encoding="utf-8")
        raw = Path(tmp) / "calls.jsonl"
        raw.touch()
        env = {
            **__import__("os").environ,
            "POLICY_SNAPSHOT_CAPTURE": str(raw),
            "PYTHONPATH": f"{tmp}:{BACKEND}",
        }
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        command += ["-p", "policy_snapshot_capture", *files]
        done = subprocess.run(command, cwd=BACKEND, env=env, check=False)
        if done.returncode != 0:
            print("policy unit tests failed; inputs not captured", file=sys.stderr)
            return done.returncode
        unique: dict[str, dict[str, Any]] = {}
        for row in load_jsonl(raw):
            unique.setdefault(_sha(input_key(row)), row)
    lines = []
    for digest, row in sorted(unique.items()):
        record = {"id": f"ut-{digest[:16]}", **input_key(row), "origin": "captured from unit tests"}
        lines.append(json.dumps(record, ensure_ascii=False, sort_keys=True))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(lines)} distinct extract() inputs from {len(files)} test files -> {out}")
    return 0


# --- CLI ---------------------------------------------------------------------


def _default_factory() -> Factory:
    from app.policy_intelligence.extraction import PolicyFactExtractor

    return PolicyFactExtractor


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("--out", type=Path, required=True)
    gen.add_argument("--corpus", type=Path, help="optional local corpus; never commit its entries")
    check = sub.add_parser("check")
    check.add_argument("--snapshot", type=Path, default=SNAPSHOT)
    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("old", type=Path)
    cmp_.add_argument("new", type=Path)
    mut = sub.add_parser("mutate")
    mut.add_argument("--snapshot", type=Path, default=SNAPSHOT)
    sub.add_parser("explain-v1", help="show that v2 differs from v1 only by document_id")
    sub.add_parser("explain-changes", help="every change between snapshots has a listed reason")
    cap = sub.add_parser("capture-tests")
    cap.add_argument("--out", type=Path, default=UNIT_TEST_INPUTS)
    args = parser.parse_args(argv)

    if args.command == "capture-tests":
        return capture_tests(args.out)
    if args.command == "generate":
        if args.corpus is not None and args.out.resolve().is_relative_to(REPO.resolve()):
            print("a snapshot with --corpus entries must be written outside the repository")
            return 1
        snapshot = generate(_default_factory(), local=args.corpus)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(dumps(snapshot), encoding="utf-8")
        print(json.dumps({"counts": snapshot["counts"], "digest": snapshot["digest"]}))
        return 0
    if args.command == "explain-v1":
        v1 = json.loads(SNAPSHOT_V1.read_text(encoding="utf-8"))
        report = explain_v1(v1, json.loads(SNAPSHOT_V2.read_text(encoding="utf-8")))
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 1 if report["other"] else 0
    if args.command == "explain-changes":
        problems = unexplained_changes()
        print(json.dumps({"problems": problems}, ensure_ascii=False, indent=1))
        return 1 if problems else 0
    if args.command == "compare":
        old = json.loads(args.old.read_text(encoding="utf-8"))
        new = json.loads(args.new.read_text(encoding="utf-8"))
        rows = compare(old, new)
    elif args.command == "check":
        old = json.loads(args.snapshot.read_text(encoding="utf-8"))
        rows = compare(old, generate(_default_factory()))
    else:
        baseline = json.loads(args.snapshot.read_text(encoding="utf-8"))
        if compare(baseline, generate(_default_factory())):
            print("the committed snapshot does not match the current extractor; run check first")
            return 1
        results = run_mutations(baseline)
        print(json.dumps(results, ensure_ascii=False, indent=1))
        return 0 if all(r["applied"] and r["detected"] for r in results) else 1
    print(json.dumps({"differences": len(rows), "rows": rows}, ensure_ascii=False, indent=1))
    return 1 if rows else 0


if __name__ == "__main__":
    raise SystemExit(main())

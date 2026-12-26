"""Independent human test set (IHS): authoring template, isolation checks, sealing.

The IHS is the evaluation set that ODIRAG has never had: questions written by people from
documents the development process has not seen, labelled by two further people, adjudicated
where they disagree, and kept away from whoever tunes the system until it is scored. The plan is
``docs/v2/INDEPENDENT_EVALUATION_PLAN.md``; the rules for authors and annotators are
``docs/v2/ANNOTATION_GUIDELINES.md``.

This tool does not write, label or adjudicate anything. Items are ``BenchmarkItem`` records
(``app.benchmark.schema``) and go through the existing annotation workflow of
``scripts/eval/benchmark_v2.py`` (``annotation-packet`` -> ``merge-annotations`` ->
``adjudication-packet`` -> ``apply-adjudications``). This tool adds what that workflow does
not cover for an independent set:

``template``  write an authoring template, an author-registry template, the formal
              stratification plan and the pilot plan.
``check``     IHS rules on top of the schema: provenance is ``human_authored``; the author is
              never an annotator or the adjudicator; source documents and document families
              are not in the development exposure lists; questions are not near-duplicates
              of exposed questions or of each other; template families are not shared with
              exposed items; documents are published on or after the cut-off date; strata
              are filled; annotation records are complete and postdate the registered
              question.
``seal``      for a set that passes the rules of its tier: move every item to ``test``, write
              the sealed file (private), a public commitment (counts, salted hashes and the
              SHA-256 of the protocol, plan, exposure lists and author registry; no text) and
              the private salts.
``verify``    check a revealed sealed file against a commitment and its salts, and, when the
              bound files are given, that they are the files the commitment names.

Three modes keep development flexible without letting it pass for acceptance:

``dev``    (``check`` default) warnings only for missing inputs and strata; never sealable.
``pilot``  a 30-50 item human pilot (``--mode pilot`` / ``seal --tier pilot``): human authors,
           two annotators and the exposure lists are required, strata follow the small pilot
           plan. The commitment says ``"formal_acceptance": false``; a pilot result is never
           an acceptance result.
``final``  (``--final`` / ``seal --tier formal``): every rule, every input file, a non-empty
           set and the formal plan. Nothing can be skipped (``--no-plan`` is refused).

What a commitment proves, and what it does not: the hashes show that the sealed items and the
bound protocol, plan and exposure lists were not changed after sealing. They do not show that
the authors and annotators are real, distinct people, or that they worked independently; that
rests on the organisational process in ``INDEPENDENT_EVALUATION_PLAN.md`` and on the people who
sign the evaluation record. Nothing here calls a model or the network. Run from the repository
root::

    PYTHONPATH=backend python scripts/eval/independent_set.py check --final --items ihs.jsonl \
        --authors authors.jsonl --exposed-documents exposed_docs.txt \
        --exposed-families exposed_families.txt \
        --exposed-questions data/evaluation/v2/candidate_v1_1/items.jsonl --cutoff 2026-09-01 \
        --protocol docs/v2/INDEPENDENT_EVALUATION_PLAN.md
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import secrets
import stat
import sys
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from itertools import combinations
from pathlib import Path
from typing import Any, NoReturn

from pydantic import BaseModel, ValidationError

from app.benchmark.schema import (
    BenchmarkItem,
    ExpectedBehavior,
    ItemStatus,
    Provenance,
    QuestionType,
    Split,
    annotator_key,
    items_to_jsonl,
)
from app.benchmark.text import jaccard, normalize, question_skeleton, shingles

SCHEMA = "odirag-ihs-commitment-v3"
DEFAULT_NEAR_DUPLICATE = 0.6
# Formal batch size allowed by INDEPENDENT_EVALUATION_PLAN.md §4 (150, adjustable within
# 100-200). A formal plan may move quota between strata but no stratum may fall below
# FORMAL_QUOTA_FLOOR of its proportional share of the default plan; every stratum of the
# default plan must be present and each dimension must add up to the total.
FORMAL_MIN_TOTAL = 100
FORMAL_MAX_TOTAL = 200
FORMAL_QUOTA_FLOOR = 0.75
PILOT_MIN_TOTAL = 30
PILOT_MAX_TOTAL = 50
PRIVATE_MODE = 0o600
PUBLIC_MODE = 0o644
FREEFORM = "freeform"
MODES = ("dev", "pilot", "final")
TIERS = {"pilot": "pilot", "formal": "final"}
LIMITATIONS = (
    "Hashes prove the sealed items and bound files were not altered after sealing. They do not "
    "prove that authors, annotators and adjudicators are real, distinct people or that they "
    "worked independently."
)

# What a plan, a commitment and its bindings may contain. Anything else (a reviewer note, a
# contact, a free-text stratum name) is refused: the commitment is public, and only validated
# counts, stratum names from the schema and digests belong in it.
PLAN_FIELDS = frozenset(
    {
        "total",
        "max_total",
        "question_type",
        "expected_behavior",
        "min_distinct_documents",
        "min_multi_document_items",
    }
)
STRATA: dict[str, frozenset[str]] = {
    "question_type": frozenset(member.value for member in QuestionType),
    "expected_behavior": frozenset(member.value for member in ExpectedBehavior),
}
COMMITMENT_FIELDS = frozenset(
    {
        "schema",
        "tier",
        "mode",
        "formal_acceptance",
        "limitations",
        "bindings",
        "plan",
        "items",
        "set_sha256",
        "question_type",
        "expected_behavior",
        "item_sha256",
        "commitment_sha256",
    }
)
# File bindings: a list of SHA-256 digests; the number of files each binding takes.
FILE_BINDINGS: dict[str, tuple[int, int | None]] = {
    "authors": (1, 1),
    "exposed_documents": (1, 1),
    "exposed_families": (1, 1),
    "protocol": (1, 1),
    "exposed_questions": (1, None),
}
BINDING_FIELDS = frozenset(
    {"mode", "tool_sha256", "cutoff", "near_duplicate", "plan_sha256", *FILE_BINDINGS}
)
_SHA256 = re.compile(r"[0-9a-f]{64}")
_ENTRY_KEY = re.compile(r"[0-9a-f]{32}")
_SALT = re.compile(r"[0-9a-f]{32}")

# Default first-batch plan (150 items). Strata are (question_type, expected_behavior) pairs;
# the plan document explains the numbers. A sealed set (``--final``) must meet the plan's
# absolute numbers; a batch in progress is compared with its proportional share, rounded up,
# and only warned about.
DEFAULT_PLAN: dict[str, Any] = {
    "total": 150,
    "question_type": {
        "fact_lookup": 25,
        "multi_evidence": 18,
        "comparison": 12,
        "temporal": 22,
        "subject_identification": 12,
        "condition": 14,
        "exception": 10,
        "conflict": 7,
        "unanswerable": 30,
    },
    "expected_behavior": {
        "answer": 99,
        "refuse": 30,
        "correct_premise": 9,
        "answer_with_uncertainty": 12,
    },
    "min_distinct_documents": 60,
    "min_multi_document_items": 25,
}

# Human pilot (30-50 items): calibrates the guidelines and the workload estimate before the
# formal batch. Minimums only; its results are reported as a pilot, never as acceptance.
PILOT_PLAN: dict[str, Any] = {
    "total": 30,
    "max_total": 50,
    "question_type": {
        "fact_lookup": 4,
        "multi_evidence": 3,
        "comparison": 2,
        "temporal": 4,
        "condition": 2,
        "exception": 2,
        "unanswerable": 6,
    },
    "expected_behavior": {"answer": 18, "refuse": 6},
    "min_distinct_documents": 12,
    "min_multi_document_items": 4,
}


@dataclass(frozen=True)
class Author:
    """One row of the private author registry."""

    author_id: str
    authored_at: datetime | None = None
    question_sha256: str | None = None


def question_sha256(question: str) -> str:
    return hashlib.sha256(question.encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical(value: Any) -> str:
    """Strict canonical JSON: ``allow_nan=False`` refuses NaN and infinities."""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def plan_sha256(plan: Mapping[str, Any]) -> str:
    """Digest of the parsed plan, so formatting changes do not matter but numbers do."""

    return hashlib.sha256(_canonical(plan).encode("utf-8")).hexdigest()


def _refuse_constant(token: str) -> Any:
    raise ValueError(f"non-standard JSON constant {token}")


# Integers beyond this cannot round-trip through an IEEE double (JSON interoperability).
MAX_JSON_INTEGER = 2**53 - 1


def _child(path: str, key: str) -> str:
    """A diagnostic path names declared fields only: an arbitrary input key may itself carry
    a name or other identifying text, so it is shown as ``<key>``."""

    return f"{path}.{key}" if key in _KNOWN_KEYS else f"{path}.<key>"


def number_problem(value: Any, path: str = "$") -> str | None:
    """The first non-finite float or out-of-range integer anywhere in ``value``.

    Other Python types (datetimes, enums of a model dump) are left to their own validators;
    ``json_problem`` additionally requires plain JSON types.
    """

    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return None if math.isfinite(value) else f"{path}: non-finite number"
    if isinstance(value, int):
        return (
            None if abs(value) <= MAX_JSON_INTEGER else f"{path}: integer out of range"
        )
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                return f"{path}: non-string key"
            if found := number_problem(item, _child(path, key)):
                return found
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            if found := number_problem(item, f"{path}[{index}]"):
                return found
    return None


def json_problem(value: Any, path: str = "$") -> str | None:
    """``number_problem`` plus: only dict, list, str, int, float, bool and None."""

    # Exact types: a str or int subclass (an enum, say) is not what a reader gets back.
    if value is None or type(value) in (str, bool, int, float):
        return number_problem(value, path)
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                return f"{path}: non-string key"
            if found := json_problem(item, _child(path, key)):
                return found
        return None
    if isinstance(value, list):
        for index, item in enumerate(value):
            if found := json_problem(item, f"{path}[{index}]"):
                return found
        return None
    return f"{path}: {type(value).__name__} is not a JSON value"


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """``json.loads`` keeps the last of repeated keys, so an invalid first value would vanish
    before any check: a repeated key, at any depth, is an error (the key is not shown).
    """

    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def load_strict_json(text: str) -> Any:
    """Standard JSON only: repeated keys, NaN, Infinity, overflowing numbers (``1e309``) and
    integers past 2**53 are errors, at every depth. Messages name the position, never the
    content."""

    value = json.loads(
        text, parse_constant=_refuse_constant, object_pairs_hook=_unique_keys
    )
    if found := json_problem(value):
        raise ValueError(found)
    return value


def text_lines(text: str) -> list[str]:
    """Line boundaries for every input file: LF only, with a CRLF's CR dropped.

    ``str.splitlines`` also breaks at U+2028, U+2029, U+0085, VT, FF and FS/GS/RS. JSON
    writers (``ensure_ascii=False``, as ``items_to_jsonl`` uses) leave the first three raw
    inside strings, so one JSONL record would be read as two broken ones and a file the
    tool had just sealed would no longer verify.
    """

    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def read_jsonl(
    path: Path, report: Report, check: str, *, strict: bool = True
) -> Iterator[tuple[int, dict[str, Any]]]:
    """Every JSONL input goes through here: strict JSON, one object per line.

    A bad line is reported as ``file:line`` with the reason (never the line's text) - an
    error when ``strict``, else a warning - and is not yielded.
    """

    for number, line in enumerate(
        text_lines(path.read_text(encoding="utf-8")), start=1
    ):
        if not line.strip():
            continue
        try:
            row = load_strict_json(line)
        except ValueError as exc:
            reason = (
                str(exc)
                if str(exc).startswith(("$", "non-standard", "duplicate key"))
                else "syntax"
            )
            (report.error if strict else report.warn)(
                check,
                f"{path.name}:{number}: not standard JSON ({reason})",
                line=number,
            )
            continue
        if not isinstance(row, dict):
            (report.error if strict else report.warn)(
                check, f"{path.name}:{number}: not a JSON object", line=number
            )
            continue
        yield number, row


def item_contract_problems(items: Sequence[BenchmarkItem]) -> list[str]:
    """Items built through the Python API meet the same numeric contract as read ones.

    ``model_dump(mode="json")`` would turn NaN into null and hide it, so the Python-mode
    dump is inspected.
    """

    problems = []
    for index, item in enumerate(items):
        if found := _item_problem(item):
            problems.append(f"item[{index}]: {found}")
    return problems


def _item_problem(item: BenchmarkItem) -> str | None:
    """One item's contract, as a file would be read: plain JSON values, the schema's own
    enum and datetime types only where the schema declares them, and the full nested
    schema (``model_copy`` skips validation, so an annotation may hold any value)."""

    dump = item.model_dump(mode="python", warnings=False)
    legacy = dump.pop("legacy", None)
    if found := json_problem(legacy, "item.legacy"):  # free-form: plain JSON only
        return found
    if found := _dump_problem(dump, "item"):
        return found
    try:
        valid = BenchmarkItem.model_validate(
            item.model_dump(mode="python", warnings=False)
        )
    except ValidationError as exc:
        return f"does not satisfy the item schema ({exc.error_count()} errors)"
    if where := _drift(item, valid, "item"):
        # Validation would coerce the value ("false" or 0 to False, an enum's .value to
        # the enum, a dict to an Annotation). The tool reads the object it was given,
        # while a written file holds the coerced one, so the two must already agree.
        return f"{where} is not of the type the schema declares"
    return None


def _drift(given: Any, valid: Any, path: str) -> str | None:
    """The first place where ``given`` differs in type or value from its validated copy.

    Only schema field names and list positions are shown: a dict key may be private, so
    it is never echoed."""

    if type(given) is not type(valid):
        return path
    if isinstance(given, BaseModel):
        if set(vars(given)) != set(vars(valid)):
            return path
        for name in type(given).model_fields:
            if where := _drift(
                getattr(given, name), getattr(valid, name), f"{path}.{name}"
            ):
                return where
        return None
    if isinstance(given, dict):
        if list(given) != list(valid):
            return path
        for key in given:
            if where := _drift(given[key], valid[key], f"{path}.<key>"):
                return where
        return None
    if isinstance(given, (list, tuple)):
        if len(given) != len(valid):
            return path
        for index, (one, other) in enumerate(zip(given, valid, strict=True)):
            if where := _drift(one, other, f"{path}[{index}]"):
                return where
        return None
    return None if given == valid else path


def _dump_problem(value: Any, path: str) -> str | None:
    """``json_problem`` for a Python-mode model dump: the schema's own enums and
    datetimes are accepted; anything else must already be a plain JSON value. A set,
    tuple, bytes, Decimal or other object in a free-form field such as ``legacy`` would be
    coerced (or turned into null or a string) when written, so it is an error here."""

    if isinstance(value, Enum):
        return _dump_problem(value.value, path)
    if isinstance(value, (datetime, date)):
        return None
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                return f"{path}: non-string key"
            if found := _dump_problem(item, _child(path, key)):
                return found
        return None
    if isinstance(value, list):
        for index, item in enumerate(value):
            if found := _dump_problem(item, f"{path}[{index}]"):
                return found
        return None
    return json_problem(value, path)


def dump_strict_json(value: Any, **options: Any) -> str:
    return json.dumps(value, allow_nan=False, **options)


def threshold(value: Any) -> float:
    """A near-duplicate threshold: a finite real number in (0, 1] (Jaccard similarity)."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("near-duplicate threshold must be a number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("near-duplicate threshold must be finite")
    if (
        not 0 < value <= 1
    ):  # compared before any float conversion: 10**320 cannot overflow
        raise ValueError("near-duplicate threshold must be in (0, 1]")
    return float(value)


def _date_argument(text: str) -> str:
    """``--cutoff`` is bound into the public commitment: only a real ISO date is accepted."""

    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError("expected an ISO date YYYY-MM-DD") from None


def _threshold_argument(text: str) -> float:
    try:
        return threshold(float(text))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{text!r}: {exc}") from None


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_plan(plan: Any, mode: str) -> list[str]:
    """Why ``plan`` may not be used in ``mode`` (empty: it may).

    ``dev`` takes any well-formed plan, so test and exploratory plans stay possible there.
    ``pilot`` may only raise the pilot minimums. ``final`` must keep the formal design: a
    total within 100-200, every stratum of the default plan, each dimension summing to the
    total, no stratum below its floor and the document minimums scaled with the total.
    """

    if not isinstance(plan, dict):
        return ["plan must be a JSON object"]
    problems: list[str] = [
        "unknown plan field (name not shown)" for _ in sorted(set(plan) - PLAN_FIELDS)
    ]
    for key in ("total", "min_distinct_documents", "min_multi_document_items"):
        if not _int(plan.get(key)):
            problems.append(f"plan.{key} must be a non-negative integer")
    for dimension in ("question_type", "expected_behavior"):
        quotas = plan.get(dimension)
        if not isinstance(quotas, dict) or not all(_int(v) for v in quotas.values()):
            problems.append(f"plan.{dimension} must map names to non-negative integers")
        elif set(quotas) - STRATA[dimension]:
            problems.append(f"plan.{dimension} has unknown strata (not schema values)")
    if "max_total" in plan and not _int(plan["max_total"]):
        problems.append("plan.max_total must be a non-negative integer")
    if problems or mode == "dev":
        return problems
    total = plan["total"]
    if mode == "pilot":
        maximum = plan.get("max_total")
        if not PILOT_MIN_TOTAL <= total <= PILOT_MAX_TOTAL:
            problems.append(
                f"pilot total {total} outside {PILOT_MIN_TOTAL}-{PILOT_MAX_TOTAL}"
            )
        if maximum is None or not total <= maximum <= PILOT_MAX_TOTAL:
            problems.append(
                f"pilot max_total must be between total and {PILOT_MAX_TOTAL}"
            )
        reference = PILOT_PLAN
        for dimension in ("question_type", "expected_behavior"):
            for name, wanted in reference[dimension].items():
                if plan[dimension].get(name, 0) < wanted:
                    problems.append(
                        f"pilot {dimension}={name} below the pilot minimum {wanted}"
                    )
        for key in ("min_distinct_documents", "min_multi_document_items"):
            if plan[key] < reference[key]:
                problems.append(f"pilot {key} below the pilot minimum {reference[key]}")
        return problems
    if not FORMAL_MIN_TOTAL <= total <= FORMAL_MAX_TOTAL:
        problems.append(
            f"formal total {total} outside {FORMAL_MIN_TOTAL}-{FORMAL_MAX_TOTAL}"
        )
    if plan.get("max_total", total) != total:
        problems.append("a formal plan has no max_total other than its total")
    scale = total / DEFAULT_PLAN["total"]
    for dimension in ("question_type", "expected_behavior"):
        quotas, reference = plan[dimension], DEFAULT_PLAN[dimension]
        missing = sorted(set(reference) - set(quotas))
        unknown = sorted(set(quotas) - set(reference))
        if missing:
            problems.append(f"formal {dimension} lacks strata {missing}")
        if unknown:
            problems.append(f"formal {dimension} has unknown strata")
        if sum(quotas.values()) != total:
            problems.append(
                f"formal {dimension} sums to {sum(quotas.values())}, not {total}"
            )
        for name, default in reference.items():
            floor = max(1, math.floor(default * scale * FORMAL_QUOTA_FLOOR))
            if name in quotas and quotas[name] < floor:
                problems.append(
                    f"formal {dimension}={name} quota {quotas[name]} < floor {floor}"
                )
    for key in ("min_distinct_documents", "min_multi_document_items"):
        floor = math.ceil(DEFAULT_PLAN[key] * scale)
        if plan[key] < floor:
            problems.append(f"formal {key} {plan[key]} < {floor}")
    return problems


def public_plan(plan: Any) -> dict[str, Any]:
    """The plan as published: the declared numeric fields only, after validation."""

    problems = validate_plan(plan, "dev")
    if problems:
        raise ValueError(f"plan cannot be published: {problems}")
    projected: dict[str, Any] = {}
    for key in sorted(PLAN_FIELDS & set(plan)):
        value = plan[key]
        projected[key] = dict(value) if isinstance(value, dict) else int(value)
    return projected


def size_problems(count: int, plan: Mapping[str, Any], mode: str) -> list[str]:
    """The one item-count rule of ``check``, ``seal`` and ``verify``.

    final: at least the plan total and within the approved 100-200; pilot: between the plan
    total and its ``max_total`` (at most 50); dev: no rule.
    """

    if mode == "dev":
        return []
    if mode == "final":
        low, high = max(plan["total"], FORMAL_MIN_TOTAL), FORMAL_MAX_TOTAL
    else:
        low = plan["total"]
        high = min(plan.get("max_total", plan["total"]), PILOT_MAX_TOTAL)
    if (
        isinstance(count, bool)
        or not isinstance(count, int)
        or not low <= count <= high
    ):
        return [f"items {count} outside {low}-{high} for {mode}"]
    return []


def entry_key(item_id: str, salt: str) -> str:
    """Opaque public key of one item: item ids never appear in the commitment."""

    return hashlib.sha256(f"{salt}\nitem_id\n{item_id}".encode()).hexdigest()[:32]


def commitment_sha256(published: Mapping[str, Any]) -> str:
    """Digest of every field of a commitment except itself (tier, mode, bindings, plan ...)."""

    body = {
        key: value for key, value in published.items() if key != "commitment_sha256"
    }
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


@dataclass
class Report:
    errors: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    def error(self, check: str, message: str, **details: Any) -> None:
        self.errors.append({"check": check, "message": message, **details})

    def warn(self, check: str, message: str, **details: Any) -> None:
        self.warnings.append({"check": check, "message": message, **details})

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": not self.errors,
            "errors": self.errors,
            "warnings": self.warnings,
            "stats": self.stats,
        }


def read_items(
    path: Path, report: Report, lines: dict[str, str] | None = None
) -> list[BenchmarkItem]:
    """Items of a JSONL file; ``lines`` receives ``item_id -> "item@file:line"``."""

    items: list[BenchmarkItem] = []
    for number, row in read_jsonl(path, report, "schema"):
        try:
            items.append(BenchmarkItem.model_validate(row))
            if lines is not None:
                lines.setdefault(items[-1].item_id, f"item@{path.name}:{number}")
        except ValueError as exc:
            first = str(exc).splitlines()[0]
            report.error("schema", f"{path.name}:{number}: {first}", line=number)
    return items


AUTHOR_FIELDS = frozenset({"item_id", "author_id", "authored_at", "question_sha256"})


def _model_keys(model: Any) -> set[str]:
    """Field names of a pydantic model and of the models nested in its annotations."""

    keys: set[str] = set()
    pending = [info.annotation for info in model.model_fields.values()]
    keys.update(model.model_fields)
    while pending:
        annotation = pending.pop()
        if isinstance(annotation, type) and hasattr(annotation, "model_fields"):
            keys |= _model_keys(annotation)
        pending.extend(getattr(annotation, "__args__", ()))
    return keys


# Field names a diagnostic path may show; any other key is printed as ``<key>``.
_KNOWN_KEYS = frozenset(
    {
        *_model_keys(BenchmarkItem),
        *AUTHOR_FIELDS,
        *PLAN_FIELDS,
        *COMMITMENT_FIELDS,
        *BINDING_FIELDS,
        *STRATA["question_type"],
        *STRATA["expected_behavior"],
        "question",
        "template_family",
    }
)


def author_row_problem(row: Mapping[str, Any]) -> str | None:
    """Identity fields are non-blank strings as written: no implicit str() conversion."""

    unknown = set(row) - AUTHOR_FIELDS
    if unknown:
        # A field name may itself identify someone: count it, do not print it.
        return f"{len(unknown)} undeclared field(s)"
    for name in ("item_id", "author_id"):
        value = row.get(name)
        if not isinstance(value, str) or not value.strip():
            return f"{name} must be a non-blank string"
    if not annotator_key(row["author_id"]):
        return "blank author_id"
    stamp = row.get("authored_at")
    if stamp is not None:
        try:
            datetime.fromisoformat(stamp if isinstance(stamp, str) else "")
        except ValueError:
            return "authored_at must be an ISO 8601 string"
    digest = row.get("question_sha256")
    if digest is not None and not (
        isinstance(digest, str) and _SHA256.fullmatch(digest)
    ):
        return "question_sha256 must be a SHA-256 hex digest"
    return None


def read_authors(path: Path | None, report: Report) -> dict[str, Author]:
    """``{item_id: Author}``; a repeated item id is an identity conflict, not an overwrite."""

    if path is None:
        return {}
    authors: dict[str, Author] = {}
    for number, row in read_jsonl(path, report, "authors"):
        problem = author_row_problem(row)
        if problem:
            report.error("authors", f"{path.name}:{number}: {problem}", line=number)
            continue
        item_id, author = row["item_id"], row["author_id"]
        stamp, digest = row.get("authored_at"), row.get("question_sha256")
        authored_at = datetime.fromisoformat(stamp) if stamp is not None else None
        if item_id in authors:
            report.error(
                "authors",
                f"{path.name}:{number}: {item_id} is registered more than once",
                item_id=item_id,
            )
            continue
        authors[item_id] = Author(author, authored_at, digest)
    return authors


def read_exposed_questions(
    paths: Sequence[Path], report: Report | None = None, *, strict: bool = False
) -> list[tuple[str, str, str]]:
    """(source, question, template family) of every development item.

    A line that is not a JSON object with a non-empty ``question`` would silently shrink the
    comparison. With ``strict`` (sealable modes) it is an error naming file and line - never
    the line's text; otherwise a warning.
    """

    sink = report if report is not None else Report()
    exposed: list[tuple[str, str, str]] = []
    for path in paths:
        for number, row in read_jsonl(path, sink, "question_isolation", strict=strict):
            question = row.get("question")
            family = row.get("template_family", FREEFORM)
            if not (isinstance(question, str) and question.strip()) or not isinstance(
                family, (str, type(None))
            ):
                (sink.error if strict else sink.warn)(
                    "question_isolation",
                    f"{path.name}:{number}: not a JSON object with a non-empty question "
                    "(and a string template_family, if any)",
                    line=number,
                )
                continue
            exposed.append((path.name, question, family or FREEFORM))
    return exposed


# Line breaks other than LF: VT, FF, FS, GS, RS, U+0085, U+2028, U+2029. (``read_text``
# already turns CR and CRLF into LF.)
_OTHER_BREAKS = re.compile("[\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")


def _list_lines(text: str) -> list[str]:
    """Plain-text identifier lists split at every line break ``str.splitlines`` knows.

    Unlike JSONL, nothing here is quoted: an identifier never holds a line break, so the
    wider split can only find more identifiers, never hide an exposed one."""

    return text.splitlines()


def read_lines(
    path: Path | None, report: Report | None = None, check: str = "input"
) -> set[str]:
    """One identifier per line. A break other than LF/CRLF makes the file ambiguous: it is
    still split there (so an exposed identifier is still found), and reported as an
    error, so a list written that way cannot seal."""

    if path is None:
        return set()
    text = path.read_text(encoding="utf-8")
    if report is not None and (found := len(_OTHER_BREAKS.findall(text))):
        report.error(
            check,
            f"{path.name}: {found} line break(s) other than LF; write one identifier "
            "per LF-terminated line",
        )
    return {
        line.strip()
        for line in _list_lines(text)
        if line.strip() and not line.startswith("#")
    }


def _documents(item: BenchmarkItem) -> set[str]:
    spans = {span.document_id for span in item.evidence_spans or []}
    return set(item.source_document_ids) | spans


def _as_author(value: str | Author) -> Author:
    return value if isinstance(value, Author) else Author(value)


def item_redactor(
    items: Sequence[BenchmarkItem],
    labels: Mapping[str, str] | None = None,
    authors: Mapping[str, Any] | None = None,
    salts: Mapping[str, Any] | None = None,
) -> Redactor:
    """Names an item by ``labels`` (file and line) or its position ``item[i]``, and a
    person by ``person#n``: what the API returns or raises never carries a private id.
    """

    redact = Redactor()
    for index, item in enumerate(items):
        redact.item(
            item.item_id, (labels or {}).get(str(item.item_id), f"item[{index}]")
        )
    for item in items:
        annotations = getattr(item, "annotations", None)
        for annotation in annotations if isinstance(annotations, list) else ():
            redact.person(getattr(annotation, "annotator_id", None))
        redact.person(
            getattr(getattr(item, "adjudication", None), "adjudicator_id", None)
        )
    for item_id, author in (authors or {}).items():
        redact.item(item_id, "item(author registry)")
        redact.person(getattr(author, "author_id", author))
    for item_id in salts or {}:
        redact.item(item_id, "item(salts)")
    return redact


def check_items(
    items: Sequence[BenchmarkItem],
    report: Report,
    *,
    authors: Mapping[str, str | Author],
    exposed_documents: set[str],
    exposed_questions: Sequence[tuple[str, str, str]],
    cutoff: date | None,
    near_duplicate: float,
    plan: dict[str, Any] | None,
    final: bool = False,
    mode: str | None = None,
    exposed_families: set[str] | None = None,
    labels: Mapping[str, str] | None = None,
) -> None:
    """Check a set; every entry it adds to ``report`` names items and people only by
    position (or ``labels``) and number, never by their private ids."""

    errors, warnings = len(report.errors), len(report.warnings)
    try:
        _check_items(
            items,
            report,
            authors=authors,
            exposed_documents=exposed_documents,
            exposed_questions=exposed_questions,
            cutoff=cutoff,
            near_duplicate=near_duplicate,
            plan=plan,
            final=final,
            mode=mode,
            exposed_families=exposed_families,
        )
    finally:
        redact = item_redactor(
            items, labels, authors if isinstance(authors, Mapping) else None
        )
        report.errors[errors:] = [redact(entry) for entry in report.errors[errors:]]
        report.warnings[warnings:] = [
            redact(entry) for entry in report.warnings[warnings:]
        ]


def _check_items(
    items: Sequence[BenchmarkItem],
    report: Report,
    *,
    authors: Mapping[str, str | Author],
    exposed_documents: set[str],
    exposed_questions: Sequence[tuple[str, str, str]],
    cutoff: date | None,
    near_duplicate: float,
    plan: dict[str, Any] | None,
    final: bool = False,
    mode: str | None = None,
    exposed_families: set[str] | None = None,
) -> None:
    mode = mode or ("final" if final else "dev")
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    near_duplicate = threshold(near_duplicate)
    contract = item_contract_problems(items)
    for problem in contract:
        report.error("json", problem)
    if contract:
        return  # the remaining checks read typed fields of well-formed items
    malformed = _registry_problems(authors, exposed_questions)
    for problem in malformed:
        report.error("inputs", problem)
    if malformed:
        return  # nothing else can be judged on inputs of the wrong shape
    final = mode == "final"
    strict = mode != "dev"  # pilot and final: an unsealable condition is an error
    registry = {item_id: _as_author(value) for item_id, value in authors.items()}
    families = exposed_families or set()
    if strict and not items:
        report.error(
            "empty_set", "no items: an empty set cannot be checked for sealing"
        )

    ids = Counter(item.item_id for item in items)
    for item_id, count in ids.items():
        if count > 1:
            report.error(
                "unique_id", f"{item_id} appears {count} times", item_id=item_id
            )
    questions: dict[str, str] = {}
    for item in items:
        key = normalize(item.question)
        if key in questions and questions[key] != item.item_id:
            (report.error if strict else report.warn)(
                "duplicate_question",
                f"{item.item_id}: same question as {questions[key]}",
                items=[questions[key], item.item_id],
            )
        questions.setdefault(key, item.item_id)
    if strict:
        known = set(ids)
        for item_id in sorted(set(registry) - known):
            report.error(
                "authors",
                f"{item_id}: registered author for an item that is not in the set",
                item_id=item_id,
            )

    for item in items:
        prefix = item.item_id
        if item.provenance is not Provenance.HUMAN_AUTHORED:
            report.error(
                "provenance",
                f"{prefix}: provenance is {item.provenance.value}; the IHS takes "
                "human_authored items only",
                item_id=prefix,
            )
        record = registry.get(item.item_id)
        if (strict or registry) and record is None:
            report.error("authors", f"{prefix}: no author recorded", item_id=prefix)
        if record is not None and final:
            _authoring_record(item, record, report)
        if strict:
            _annotation_record(item, record, report)
        if record is not None:
            author = record.author_id
            author_key = annotator_key(author)
            if any(
                annotator_key(a.annotator_id) == author_key for a in item.annotations
            ):
                report.error(
                    "independence", f"{prefix}: the author annotated it", item_id=prefix
                )
            if (
                item.adjudication is not None
                and annotator_key(item.adjudication.adjudicator_id) == author_key
            ):
                report.error(
                    "independence",
                    f"{prefix}: the author adjudicated it",
                    item_id=prefix,
                )
        overlap = sorted(_documents(item) & exposed_documents)
        if overlap:
            report.error(
                "document_isolation",
                f"{prefix}: cites documents seen in development",
                item_id=prefix,
                documents=overlap,
            )
        if item.document_family is not None and item.document_family in families:
            report.error(
                "family_isolation",
                f"{prefix}: document family {item.document_family} was seen in development",
                item_id=prefix,
            )
        if final and item.document_family is None and _documents(item):
            report.error(
                "family_isolation",
                f"{prefix}: document_family missing; family isolation cannot be shown",
                item_id=prefix,
            )
        if not _documents(item) and not item.should_refuse:
            report.error(
                "evidence", f"{prefix}: answerable item names no source document"
            )
        if cutoff is not None:
            if item.published_on is None:
                (report.error if final and _documents(item) else report.warn)(
                    "temporal_split", f"{prefix}: published_on missing", item_id=prefix
                )
            elif date.fromisoformat(item.published_on) < cutoff:
                report.error(
                    "temporal_split",
                    f"{prefix}: published {item.published_on}, before the cut-off "
                    f"{cutoff.isoformat()}",
                    item_id=prefix,
                )
        if strict and item.status is not ItemStatus.ACCEPTED:
            report.error(
                "status",
                f"{prefix}: status {item.status.value}, not accepted",
                item_id=prefix,
            )
        if strict and item.expected_behavior is None:
            report.error(
                "labels", f"{prefix}: expected_behavior missing", item_id=prefix
            )
        if strict and item.question_type is None:
            report.error("labels", f"{prefix}: question_type missing", item_id=prefix)

    _near_duplicates(items, exposed_questions, report, near_duplicate)
    _families(items, exposed_questions, report)
    _strata(items, report, plan, mode)


def _registry_problems(authors: Mapping[str, Any], exposed: Sequence[Any]) -> list[str]:
    """API callers pass the same shapes the readers produce, with no coercion."""

    problems = []
    for item_id, value in authors.items():
        author = value.author_id if isinstance(value, Author) else value
        if (
            not isinstance(item_id, str)
            or not isinstance(author, str)
            or not author.strip()
        ):
            problems.append(
                "author registry entries must map string ids to string authors"
            )
            break
    for entry in exposed:
        if not (
            isinstance(entry, tuple)
            and len(entry) == 3
            and all(isinstance(part, str) for part in entry)
        ):
            problems.append(
                "exposed questions must be (source, question, family) strings"
            )
            break
    return problems


def _authoring_record(item: BenchmarkItem, record: Author, report: Report) -> None:
    """Formal sets register when and which text the author handed to the annotators."""

    prefix = item.item_id
    if record.authored_at is None or record.question_sha256 is None:
        report.error(
            "authors",
            f"{prefix}: the author registry needs authored_at and question_sha256",
            item_id=prefix,
        )
        return
    if record.question_sha256 != question_sha256(item.question):
        report.error(
            "stale_annotation",
            f"{prefix}: the question differs from the registered text; annotations made on "
            "the registered text no longer apply",
            item_id=prefix,
        )


def _annotation_record(
    item: BenchmarkItem, record: Author | None, report: Report
) -> None:
    prefix = item.item_id
    stamps: list[datetime] = []
    for annotation in item.annotations:
        if annotation.annotated_at is None:
            report.error(
                "annotation_record",
                f"{prefix}: annotation by {annotation.annotator_id} has no annotated_at",
                item_id=prefix,
            )
            continue
        stamps.append(annotation.annotated_at)
        if (
            record is not None
            and record.authored_at is not None
            and _naive(annotation.annotated_at) < _naive(record.authored_at)
        ):
            report.error(
                "stale_annotation",
                f"{prefix}: annotated before the question was registered",
                item_id=prefix,
            )
    adjudication = item.adjudication
    if adjudication is not None:
        if adjudication.adjudicated_at is None:
            report.error(
                "annotation_record",
                f"{prefix}: adjudication has no adjudicated_at",
                item_id=prefix,
            )
        elif stamps and _naive(adjudication.adjudicated_at) < max(map(_naive, stamps)):
            report.error(
                "annotation_record",
                f"{prefix}: adjudicated before the annotations it settles",
                item_id=prefix,
            )


def _naive(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=None)
        if value.tzinfo is None
        else value.astimezone().replace(tzinfo=None)
    )


def _near_duplicates(
    items: Sequence[BenchmarkItem],
    exposed: Sequence[tuple[str, str, str]],
    report: Report,
    threshold: float,
) -> None:
    exposed_sets = [
        (source, shingles(question), normalize(question))
        for source, question, _ in exposed
    ]
    exposed_skeletons = {
        normalize(question_skeleton(question)) for _, question, _ in exposed
    }
    shingled = [(item, shingles(item.question)) for item in items]
    for item, item_set in shingled:
        normal = normalize(item.question)
        if normalize(question_skeleton(item.question)) in exposed_skeletons:
            report.error(
                "template_leak",
                f"{item.item_id}: same question skeleton as a development item",
                item_id=item.item_id,
            )
        for source, other, other_normal in exposed_sets:
            score = 1.0 if normal == other_normal else jaccard(item_set, other)
            if score >= threshold:
                report.error(
                    "near_duplicate_exposed",
                    f"{item.item_id}: {score:.2f} similar to a question in {source}",
                    item_id=item.item_id,
                    score=round(score, 3),
                )
                break
    for (left, left_set), (right, right_set) in combinations(shingled, 2):
        score = jaccard(left_set, right_set)
        if score >= threshold:
            report.warn(
                "near_duplicate_internal",
                f"{left.item_id} and {right.item_id} are {score:.2f} similar",
                items=[left.item_id, right.item_id],
                score=round(score, 3),
            )


def _families(
    items: Sequence[BenchmarkItem],
    exposed: Sequence[tuple[str, str, str]],
    report: Report,
) -> None:
    exposed_families = {family for _, _, family in exposed if family != FREEFORM}
    for item in items:
        if (
            item.template_family != FREEFORM
            and item.template_family in exposed_families
        ):
            report.error(
                "template_family",
                f"{item.item_id}: template family {item.template_family} is used in development",
                item_id=item.item_id,
            )
    families = Counter(
        item.template_family for item in items if item.template_family != FREEFORM
    )
    for family, count in families.items():
        if count > 3:
            report.warn(
                "template_family", f"{family} has {count} items; keep families small"
            )


def _strata(
    items: Sequence[BenchmarkItem],
    report: Report,
    plan: dict[str, Any] | None,
    mode: str,
) -> None:
    """In a sealable mode (pilot or final) shortfalls and the size rule are errors."""

    final = mode != "dev"
    types = Counter(
        item.question_type.value if item.question_type else "unset" for item in items
    )
    behaviors = Counter(
        item.expected_behavior.value if item.expected_behavior else "unset"
        for item in items
    )
    documents = set().union(*(_documents(item) for item in items)) if items else set()
    multi = sum(1 for item in items if len(_documents(item)) > 1)
    report.stats.update(
        {
            "items": len(items),
            "question_type": dict(sorted(types.items())),
            "expected_behavior": dict(sorted(behaviors.items())),
            "distinct_documents": len(documents),
            "multi_document_items": multi,
            "provenance": dict(Counter(item.provenance.value for item in items)),
            "status": dict(Counter(item.status.value for item in items)),
        }
    )
    if plan is None or not items:
        return
    scale = 1.0 if final else len(items) / plan["total"]

    def needed(wanted: int) -> int:
        return wanted if final else math.ceil(wanted * scale)

    shortfalls = size_problems(len(items), plan, mode)
    for dimension, counts in (
        ("question_type", types),
        ("expected_behavior", behaviors),
    ):
        for name, wanted in plan[dimension].items():
            if counts.get(name, 0) < needed(wanted):
                shortfalls.append(
                    f"{dimension}={name}: {counts.get(name, 0)} < {needed(wanted)}"
                )
    if len(documents) < needed(plan["min_distinct_documents"]):
        shortfalls.append(f"distinct documents {len(documents)}")
    if multi < needed(plan["min_multi_document_items"]):
        shortfalls.append(f"multi-document items {multi}")
    for shortfall in shortfalls:
        (report.error if final else report.warn)("strata", f"below plan: {shortfall}")


def item_digest(item: BenchmarkItem, salt: str) -> str:
    canonical = json.dumps(
        item.model_dump(mode="json", exclude_none=True, warnings=False),
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
    )
    return hashlib.sha256(f"{salt}\n{canonical}".encode()).hexdigest()


def _counts(items: Sequence[BenchmarkItem]) -> tuple[dict[str, int], dict[str, int]]:
    types = Counter(item.question_type.value for item in items if item.question_type)
    behaviors = Counter(
        item.expected_behavior.value for item in items if item.expected_behavior
    )
    return dict(sorted(types.items())), dict(sorted(behaviors.items()))


def _rows(
    items: Sequence[BenchmarkItem], salts: Mapping[str, str]
) -> list[tuple[str, str]]:
    return sorted(
        (
            entry_key(item.item_id, salts[item.item_id]),
            item_digest(item, salts[item.item_id]),
        )
        for item in items
    )


def _set_digest(rows: Sequence[tuple[str, str]]) -> str:
    return hashlib.sha256("\n".join(f"{k} {d}" for k, d in rows).encode()).hexdigest()


def commitment(
    items: Sequence[BenchmarkItem],
    salts: dict[str, str],
    *,
    tier: str,
    bindings: dict[str, Any],
    plan: dict[str, Any],
) -> dict[str, Any]:
    """The public record of a sealed set: counts, salted digests, plan and bindings, no text.

    Item ids are replaced by salted keys (an id may be free text naming a person or topic).
    ``commitment_sha256`` covers every other field, so a changed tier, mode, cut-off, binding
    or plan is detected; replacing the whole file is detected only against a copy of that
    digest kept independently of the file (the evaluation record).
    """

    if not isinstance(tier, str) or tier not in TIERS:
        raise ValueError("unknown tier")
    if not isinstance(bindings, Mapping):
        raise ValueError("bindings must be a mapping")
    early = item_contract_problems(items) + _salt_problems(salts)
    early += [f"binding: {p}" for p in [json_problem(dict(bindings))] if p]
    if not early:
        unsalted = sum(item.item_id not in salts for item in items)
        early += [f"{unsalted} items have no salt"] if unsalted else []
    if early:
        _refuse(early, items)
    rows = _rows(items, salts)
    types, behaviors = _counts(items)
    published: dict[str, Any] = {
        "schema": SCHEMA,
        "tier": tier,
        "mode": TIERS[tier],
        "formal_acceptance": tier == "formal",
        "limitations": LIMITATIONS,
        "bindings": dict(bindings),
        "plan": public_plan(plan),
        "items": len(rows),
        "set_sha256": _set_digest(rows),
        "question_type": types,
        "expected_behavior": behaviors,
        "item_sha256": dict(rows),
    }
    published["commitment_sha256"] = commitment_sha256(published)
    # The same check verify runs on the sealed items (test split, unique ids, one salt and
    # one entry per item, counts, digests, plan and bindings): nothing verify would reject
    # is ever returned as a publishable object. Item ids are not echoed.
    problems = verify(items, published, salts)
    if problems:
        _refuse(problems, items)
    return published


def _refuse(problems: list[str], items: Sequence[BenchmarkItem]) -> NoReturn:
    """Raise for ``commitment``; an item id may be free text, so none is echoed."""

    ids = sorted({str(item.item_id) for item in items}, key=len, reverse=True)
    shown = []
    for problem in problems:
        for item_id in ids:
            problem = problem.replace(item_id, "<item>")
        shown.append(problem)
    raise ValueError(f"commitment refused: {shown}")


def seal(items: Sequence[BenchmarkItem]) -> tuple[list[BenchmarkItem], dict[str, str]]:
    problems = item_contract_problems(items)
    if problems:
        raise ValueError(f"items do not meet the item contract: {problems[:3]}")
    sealed: list[BenchmarkItem] = []
    for index, item in enumerate(items):
        moved = item.model_copy(update={"split": Split.TEST})
        # Re-validate: moving to test triggers the promotion rules of the schema.
        try:
            sealed.append(BenchmarkItem.model_validate(moved.model_dump()))
        except ValidationError as exc:
            raise ValueError(
                f"item[{index}]: does not meet the test-split rules "
                f"({exc.error_count()} errors)"
            ) from None
    salts = {item.item_id: secrets.token_hex(16) for item in sealed}
    return sealed, salts


REQUIRED_BINDINGS = {
    "pilot": (
        "tool_sha256",
        "plan_sha256",
        "authors",
        "exposed_documents",
        "exposed_questions",
    ),
    "final": (
        "tool_sha256",
        "plan_sha256",
        "authors",
        "exposed_documents",
        "exposed_families",
        "exposed_questions",
        "protocol",
        "cutoff",
    ),
}


def _metadata_problems(published: Mapping[str, Any]) -> list[str]:
    """Tier, mode, acceptance flag, plan and required bindings must agree with each other."""

    tier = published.get("tier")
    if not isinstance(tier, str) or tier not in TIERS:
        return ["unknown tier"]
    mode = TIERS[tier]
    bindings = published.get("bindings")
    if not isinstance(bindings, dict):
        return ["bindings missing"]
    problems: list[str] = []
    if published.get("mode") != mode or bindings.get("mode") != mode:
        problems.append(
            f"tier {tier} requires mode {mode} in the commitment and its bindings"
        )
    if published.get("formal_acceptance") is not (tier == "formal"):
        problems.append(f"formal_acceptance must be {tier == 'formal'} for tier {tier}")
    for name in REQUIRED_BINDINGS[mode]:
        if not bindings.get(name):
            problems.append(f"required binding {name} missing or empty")
    problems += _binding_value_problems(bindings, mode)
    plan = published.get("plan")
    try:
        plan_digest = plan_sha256(plan if isinstance(plan, dict) else {})
    except ValueError:
        plan_digest = None
    if plan_digest is None or plan_digest != bindings.get("plan_sha256"):
        problems.append("plan differs from plan_sha256")
    plan_problems = validate_plan(plan, mode)
    problems += [f"plan: {problem}" for problem in plan_problems]
    if not plan_problems and isinstance(plan, dict):
        problems += _quota_problems(published, plan, mode)
    return problems


def _binding_value_problems(bindings: Mapping[str, Any], mode: str) -> list[str]:
    """Each binding has its declared type, count and format; nothing else is bound."""

    problems = ["undeclared binding" for _ in sorted(set(bindings) - BINDING_FIELDS)]
    for name in ("tool_sha256", "plan_sha256"):
        value = bindings.get(name)
        if not (isinstance(value, str) and _SHA256.fullmatch(value)):
            problems.append(f"binding {name} is not a SHA-256 hex digest")
    for name, (low, high) in FILE_BINDINGS.items():
        if name not in bindings:
            continue
        value = bindings[name]
        required = name in REQUIRED_BINDINGS[mode]
        digests_ok = isinstance(value, list) and all(
            isinstance(d, str) and _SHA256.fullmatch(d) for d in value
        )
        count_ok = isinstance(value, list) and (
            (low if required else 0)
            <= len(value)
            <= (high if high is not None else len(value))
        )
        if not (digests_ok and count_ok):
            problems.append(
                f"binding {name} must be a list of SHA-256 digests ({low}+ files)"
            )
    cutoff = bindings.get("cutoff")
    if mode == "final" or cutoff is not None:
        try:
            date.fromisoformat(cutoff if isinstance(cutoff, str) else "")
        except ValueError:
            problems.append("binding cutoff is not a date")
    try:
        bound = threshold(bindings.get("near_duplicate"))
    except ValueError:
        problems.append("binding near_duplicate is not a finite number in (0, 1]")
    else:
        if mode == "final" and bound > DEFAULT_NEAR_DUPLICATE:
            problems.append("binding near_duplicate relaxed")
    return problems


def _quota_problems(
    published: Mapping[str, Any], plan: dict[str, Any], mode: str
) -> list[str]:
    problems = size_problems(published.get("items"), plan, mode)  # type: ignore[arg-type]
    for dimension in ("question_type", "expected_behavior"):
        counts = published.get(dimension)
        counts = counts if isinstance(counts, dict) else {}
        for name, wanted in plan[dimension].items():
            # A count of the wrong type is reported by _published_field_problems.
            have = counts.get(name, 0)
            have = have if _int(have) else 0
            if have < wanted:
                problems.append(f"{dimension}={name}: {have} < plan {wanted}")
    return problems


def _bound_file_problems(
    bindings: Mapping[str, Any], files: Mapping[str, Sequence[Path]]
) -> list[str]:
    problems: list[str] = []
    for name, paths in files.items():
        bound = bindings.get(name)
        actual = sorted(file_sha256(path) for path in paths)
        if bound is None:
            problems.append(f"{name}: not bound by the commitment")
        elif sorted(bound if isinstance(bound, list) else [bound]) != actual:
            problems.append(f"{name}: file differs from the one bound at sealing")
    return problems


def _item_problems(
    items: Sequence[BenchmarkItem],
    published: Mapping[str, Any],
    salts: Mapping[str, str],
) -> list[str]:
    problems: list[str] = []
    if not items:
        problems.append("no items to verify")
    ids = Counter(item.item_id for item in items)
    problems += [f"{i}: appears {n} times" for i, n in sorted(ids.items()) if n > 1]
    if published.get("items") != len(items):
        problems.append(
            f"item count {len(items)} differs from committed {published.get('items')}"
        )
    types, behaviors = _counts(items)
    if types != published.get("question_type"):
        problems.append("question_type counts differ from the commitment")
    if behaviors != published.get("expected_behavior"):
        problems.append("expected_behavior counts differ from the commitment")
    if any(item.split is not Split.TEST for item in items):
        problems.append("sealed items must all be in the test split")
    committed = published.get("item_sha256")
    expected: dict[str, str] = committed if isinstance(committed, dict) else {}
    keys: set[str] = set()
    for item in items:
        salt = salts.get(item.item_id)
        if salt is None:
            problems.append(f"{item.item_id}: no salt")
            continue
        key = entry_key(item.item_id, salt)
        keys.add(key)
        if key not in expected:
            problems.append(f"{item.item_id}: not in the commitment")
        elif item_digest(item, salt) != expected[key]:
            problems.append(f"{item.item_id}: content differs from the commitment")
    missing = len(set(expected) - keys)
    if missing:
        problems.append(f"{missing} committed items are missing")
    return problems


def _counts_ok(value: Any, dimension: str) -> bool:
    return isinstance(value, dict) and all(
        name in STRATA[dimension] and _int(count) for name, count in value.items()
    )


def _published_field_problems(published: Mapping[str, Any]) -> list[str]:
    """Only declared fields, each of its declared type and format."""

    problems = [
        "undeclared commitment field"
        for _ in sorted(set(published) - COMMITMENT_FIELDS)
    ]
    if published.get("limitations") != LIMITATIONS:
        problems.append("limitations text differs from the tool's statement")
    for name in ("set_sha256", "commitment_sha256"):
        value = published.get(name)
        if not (isinstance(value, str) and _SHA256.fullmatch(value)):
            problems.append(f"{name} is not a SHA-256 hex digest")
    entries = published.get("item_sha256")
    if not isinstance(entries, dict) or not all(
        isinstance(k, str)
        and _ENTRY_KEY.fullmatch(k)
        and isinstance(v, str)
        and _SHA256.fullmatch(v)
        for k, v in entries.items()
    ):
        problems.append("item_sha256 must map 32-hex keys to SHA-256 digests")
    declared = published.get("items")
    if not _int(declared):
        problems.append("items must be a non-negative integer")
    elif isinstance(entries, dict) and len(entries) != declared:
        problems.append(
            f"item_sha256 holds {len(entries)} entries, items says {declared}"
        )
    for dimension in STRATA:
        counts = published.get(dimension)
        if not _counts_ok(counts, dimension):
            problems.append(f"{dimension} counts must use schema names and integers")
        elif (
            isinstance(counts, dict)
            and _int(declared)
            and sum(counts.values()) != declared
        ):
            problems.append(f"{dimension} counts do not add up to items")
    return problems


def _salt_problems(salts: Any) -> list[str]:
    if not isinstance(salts, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and _SALT.fullmatch(v)
        for k, v in salts.items()
    ):
        return ["salts must map item ids to 32-hex salts"]
    return []


def published_problems(published: Any) -> list[str]:
    """The one contract for a public commitment, used when it is built and when verified:
    schema, declared fields and formats, strict JSON, metadata, bindings, plan and counts.
    """

    if not isinstance(published, dict) or published.get("schema") != SCHEMA:
        return ["unknown commitment schema"]
    if found := json_problem(published):
        return [f"commitment is not standard JSON ({found})"]
    problems = _published_field_problems(published)
    if commitment_sha256(published) != published.get("commitment_sha256"):
        problems.append(
            "commitment fields were changed after sealing (commitment_sha256)"
        )
    return problems + _metadata_problems(published)


def verify(
    items: Sequence[BenchmarkItem],
    published: dict[str, Any],
    salts: dict[str, str],
    *,
    files: Mapping[str, Sequence[Path]] | None = None,
    expected_commitment: str | None = None,
    labels: Mapping[str, str] | None = None,
) -> list[str]:
    """Problems with a sealed set against its commitment; items are named by position (or
    ``labels``), never by their private ids."""

    problems = _verify(
        items, published, salts, files=files, expected_commitment=expected_commitment
    )
    redact = item_redactor(
        items, labels, salts=salts if isinstance(salts, dict) else None
    )
    return [redact(problem) for problem in problems]


def _verify(
    items: Sequence[BenchmarkItem],
    published: dict[str, Any],
    salts: dict[str, str],
    *,
    files: Mapping[str, Sequence[Path]] | None = None,
    expected_commitment: str | None = None,
) -> list[str]:
    problems = published_problems(published)
    if problems and problems[0].startswith(
        ("unknown commitment schema", "commitment is not")
    ):
        return problems
    problems += _salt_problems(salts) + item_contract_problems(items)
    recorded = published.get("commitment_sha256")
    if expected_commitment is not None and recorded != expected_commitment:
        problems.append("commitment is not the independently recorded one")
    bindings = published.get("bindings")
    problems += _bound_file_problems(
        bindings if isinstance(bindings, dict) else {}, files or {}
    )
    if not _salt_problems(salts):
        # Also for items that break the schema: a changed item is still reported as
        # changed. Values that cannot be digested at all are reported above.
        # An item of the wrong shape cannot be digested; item_contract_problems has
        # reported it already.
        with contextlib.suppress(ValueError, TypeError, AttributeError, KeyError):
            problems += _item_problems(items, published, salts)
    if not problems and _set_digest(_rows(items, salts)) != published.get("set_sha256"):
        problems.append("set digest differs")
    return problems


TEMPLATE_ITEM: dict[str, Any] = {
    "item_id": "ihs-0000",
    "question": "（示例，提交前删除）某办法规定的有效期是几年？",
    "split": "dev",
    "provenance": "human_authored",
    "status": "candidate",
    "should_refuse": False,
    "expected_answer_points": ["有效期为五年"],
    "source_document_ids": ["doc-id-from-the-ihs-corpus-manifest"],
    "evidence_spans": [
        {
            "document_id": "doc-id-from-the-ihs-corpus-manifest",
            "start": 120,
            "end": 127,
            "quote": "有效期为五年。",
        }
    ],
    "phenomena": ["temporal"],
    "template_family": FREEFORM,
    "question_type": "temporal",
    "expected_behavior": "answer",
    "answerability_scope": "full_document",
    "document_family": "family-id",
    "topic": "topic-id",
    "published_on": "2026-10-01",
    "notes": "Authoring notes for the annotators; no answer hints in the question.",
}


def _write_template(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "ihs_authoring_template.jsonl").write_text(
        json.dumps(TEMPLATE_ITEM, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out / "ihs_authors_template.jsonl").write_text(
        json.dumps(
            {
                "item_id": "ihs-0000",
                "author_id": "author-pseudonym",
                "authored_at": "2026-10-05T10:00:00+08:00",
                "question_sha256": question_sha256(str(TEMPLATE_ITEM["question"])),
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (out / "ihs_quota_plan.json").write_text(
        dump_strict_json(DEFAULT_PLAN, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )
    (out / "ihs_pilot_plan.json").write_text(
        dump_strict_json(PILOT_PLAN, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )


def _nonempty(path: Path | None) -> bool:
    return (
        path is not None
        and path.is_file()
        and any(
            line.strip() and not line.startswith("#")
            for line in _list_lines(path.read_text(encoding="utf-8"))
        )
    )


def _has_text(path: Path | None) -> bool:
    """A protocol (Markdown: headings start with ``#``) needs some non-blank content."""

    return (
        path is not None
        and path.is_file()
        and bool(path.read_text(encoding="utf-8").strip())
    )


def load_plan(path: Path | None, mode: str, report: Report) -> dict[str, Any] | None:
    """The plan for ``mode``: the file, or the default of the mode; problems are errors."""

    if path is None:
        return PILOT_PLAN if mode == "pilot" else DEFAULT_PLAN
    try:
        plan = load_strict_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report.error(
            "plan", f"{path.name}: not a readable, standard (finite) JSON plan"
        )
        return None
    problems = validate_plan(plan, mode)
    for problem in problems:
        report.error("plan", problem)
    return None if problems else plan


class Redactor:
    """Replaces private identifiers in what the CLI prints.

    Item ids are free text chosen by authors and may name a person or topic, and author,
    annotator and adjudicator ids identify people. Output names an item by its file and
    line (``item@items.jsonl:12``) and a person by a stable number (``person#3``).
    """

    def __init__(self) -> None:
        self.labels: dict[str, str] = {}
        self._pattern: re.Pattern[str] | None = None

    def item(self, value: Any, label: str) -> None:
        self._add(value, label)

    def person(self, value: Any) -> None:
        persons = sum(label.startswith("person#") for label in self.labels.values())
        self._add(value, f"person#{persons + 1}")

    def _add(self, value: Any, label: str) -> None:
        if isinstance(value, str) and value.strip() and value not in self.labels:
            self.labels[value] = label
            self._pattern = None

    def __call__(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {self(key): self(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self(item) for item in value]
        if not isinstance(value, str) or not self.labels:
            return value
        if self._pattern is None:
            names = sorted(self.labels, key=len, reverse=True)
            self._pattern = re.compile(
                "|".join(rf"(?<![\w-]){re.escape(name)}(?![\w-])" for name in names)
            )
        return self._pattern.sub(lambda found: self.labels[found.group(0)], value)


def _lenient_rows(path: Path | None) -> Iterator[tuple[int, dict[str, Any]]]:
    """Rows as far as plain ``json.loads`` reads them: only to learn what to redact."""

    if path is None:
        return
    try:
        lines = text_lines(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return
    for number, line in enumerate(lines, start=1):
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict):
            yield number, row


def redactor_for(
    items: Path | None, authors: Path | None = None, salts: Path | None = None
) -> Redactor:
    redact = Redactor()
    for number, row in _lenient_rows(items):
        redact.item(row.get("item_id"), f"item@{items.name if items else ''}:{number}")
        annotations = row.get("annotations")
        for annotation in annotations if isinstance(annotations, list) else []:
            if isinstance(annotation, dict):
                redact.person(annotation.get("annotator_id"))
        adjudication = row.get("adjudication")
        if isinstance(adjudication, dict):
            redact.person(adjudication.get("adjudicator_id"))
    for number, row in _lenient_rows(authors):
        redact.item(
            row.get("item_id"), f"item@{authors.name if authors else ''}:{number}"
        )
        redact.person(row.get("author_id"))
    if salts is not None:
        try:
            keys = json.loads(salts.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError, RecursionError):
            keys = {}
        for index, key in enumerate(keys if isinstance(keys, dict) else {}, start=1):
            redact.item(key, f"item@{salts.name}#{index}")
    return redact


def _print_report(report: Report, args: argparse.Namespace) -> None:
    redact = redactor_for(args.items, getattr(args, "authors", None))
    print(dump_strict_json(redact(report.as_dict()), ensure_ascii=False, indent=1))


def _run_check(
    args: argparse.Namespace, *, mode: str
) -> tuple[Report, list[BenchmarkItem]]:
    report = Report()
    strict = mode != "dev"
    lines: dict[str, str] = {}
    items = read_items(args.items, report, lines)
    plan = load_plan(args.plan, mode, report)
    exposed_questions = read_exposed_questions(
        args.exposed_questions or [], report, strict=strict
    )
    check_items(
        items,
        report,
        authors=read_authors(args.authors, report),
        exposed_documents=read_lines(
            args.exposed_documents, report, "document_isolation"
        ),
        exposed_families=read_lines(args.exposed_families, report, "family_isolation"),
        exposed_questions=exposed_questions,
        cutoff=date.fromisoformat(args.cutoff) if args.cutoff else None,
        near_duplicate=args.near_duplicate,
        plan=None if args.no_plan else plan,
        mode=mode,
        labels=lines,
    )
    if strict:
        _sealing_input_problems(args, mode, report, exposed_questions)
    return report, items


def _sealing_input_problems(
    args: argparse.Namespace,
    mode: str,
    report: Report,
    exposed_questions: Sequence[tuple[str, str, str]],
) -> None:
    """Every isolation input must be present and non-empty: an empty file would make each
    comparison pass vacuously, and a blank protocol would bind nothing."""

    required = [
        ("authors", args.authors, "--authors (author registry)"),
        ("document_isolation", args.exposed_documents, "--exposed-documents"),
    ]
    if mode == "final":
        required.append(
            ("family_isolation", args.exposed_families, "--exposed-families")
        )
        if not _has_text(args.protocol):
            report.error(
                "protocol",
                "sealing needs a non-blank --protocol (the evaluation protocol)",
            )
    for check, path, flag in required:
        if not _nonempty(path):
            report.error(check, f"sealing needs a non-empty {flag}")
    if not exposed_questions:
        report.error(
            "question_isolation",
            "sealing needs --exposed-questions with at least one development question",
        )
    if args.no_plan:
        report.error("strata", f"--no-plan is not allowed in {mode} mode")
    if mode == "final":
        if not args.cutoff:
            report.error("temporal_split", "sealing needs --cutoff")
        if not args.near_duplicate <= DEFAULT_NEAR_DUPLICATE:
            report.error(
                "near_duplicate_exposed",
                f"--near-duplicate may not be relaxed above {DEFAULT_NEAR_DUPLICATE} when sealing",
            )


def _bindings(
    args: argparse.Namespace, mode: str, plan: dict[str, Any]
) -> dict[str, Any]:
    def digests(paths: Sequence[Path] | None) -> list[str]:
        return sorted(file_sha256(path) for path in paths or [])

    bindings: dict[str, Any] = {
        "mode": mode,
        "tool_sha256": file_sha256(Path(__file__)),
        "cutoff": args.cutoff,
        "near_duplicate": args.near_duplicate,
        "plan_sha256": plan_sha256(plan),
        "authors": digests([args.authors] if args.authors else []),
        "exposed_documents": digests(
            [args.exposed_documents] if args.exposed_documents else []
        ),
        "exposed_families": digests(
            [args.exposed_families] if args.exposed_families else []
        ),
        "exposed_questions": digests(args.exposed_questions),
    }
    if args.protocol is not None:
        bindings["protocol"] = digests([args.protocol])
    return bindings


def _add_check_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--items", type=Path, required=True)
    parser.add_argument("--authors", type=Path, help="JSONL of {item_id, author_id}")
    parser.add_argument(
        "--exposed-documents",
        type=Path,
        help="document ids seen in development, one per line",
    )
    parser.add_argument(
        "--exposed-questions",
        type=Path,
        action="append",
        help="JSONL with a 'question' field (repeatable): every development question",
    )
    parser.add_argument(
        "--exposed-families",
        type=Path,
        help="document families seen in development, one per line",
    )
    parser.add_argument(
        "--cutoff",
        type=_date_argument,
        help="YYYY-MM-DD: earliest allowed published_on",
    )
    parser.add_argument(
        "--protocol", type=Path, help="evaluation protocol file bound by its SHA-256"
    )
    parser.add_argument(
        "--near-duplicate",
        type=_threshold_argument,
        default=DEFAULT_NEAR_DUPLICATE,
        help="finite similarity threshold in (0, 1]; sealing never above the default",
    )
    parser.add_argument("--plan", type=Path, help="stratification plan JSON")
    parser.add_argument(
        "--no-plan", action="store_true", help="skip the stratification check"
    )


_SINGLE_INPUTS = (
    "items",
    "authors",
    "exposed_documents",
    "exposed_families",
    "protocol",
    "plan",
)


def _input_paths(args: argparse.Namespace) -> list[Path]:
    paths = [getattr(args, name) for name in _SINGLE_INPUTS]
    return [
        path for path in [*paths, *(args.exposed_questions or [])] if path is not None
    ]


def _revision(path: Path) -> tuple[int, ...]:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError("expected a regular input file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True)
class _SealInput:
    """An in-memory view used for checks, redaction and binding the exact input bytes."""

    name: str
    revision: tuple[int, ...]
    raw: bytes = field(repr=False)

    def is_file(self) -> bool:
        # _revision accepts only regular files.
        return True

    def read_bytes(self) -> bytes:
        return self.raw

    def read_text(self, encoding: str) -> str:
        # Keep Path.read_text's universal newlines, including a standalone CR.
        return self.raw.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")


def _seal_args(
    args: argparse.Namespace, snapshots: Mapping[Path, _SealInput]
) -> argparse.Namespace:
    inputs = {name: snapshots.get(getattr(args, name)) for name in _SINGLE_INPUTS}
    questions = [snapshots[path] for path in args.exposed_questions or []]
    return argparse.Namespace(
        **{**vars(args), **inputs, "exposed_questions": questions}
    )


def output_problems(outputs: Sequence[Path], inputs: Sequence[Path]) -> list[str]:
    """Outputs must be distinct, new, not an input, and in a writable directory."""

    problems: list[str] = []
    resolved = [path.resolve() for path in outputs]
    if len(set(resolved)) != len(resolved):
        problems.append("--out, --commitment and --salts must be three different files")
    sources = {path.resolve() for path in inputs}
    for path, real in zip(outputs, resolved, strict=True):
        if real in sources:
            problems.append(f"{path}: is also an input file")
        if path.exists() or path.is_symlink():
            problems.append(f"{path}: exists; refusing to overwrite")
        parent = real.parent
        if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
            problems.append(f"{path}: directory missing or not writable")
    return problems


def write_outputs(files: Sequence[tuple[Path, str, int]]) -> None:
    """Write all files or none: temporary files first, then each is linked to its final
    name (``os.link`` refuses an existing name). On any failure everything this call created
    is removed. Private files are created with mode 0600."""

    temporary: list[Path] = []
    created: list[Path] = []
    try:
        for path, text, mode in files:
            handle, name = tempfile.mkstemp(dir=path.resolve().parent, prefix=".ihs-")
            temporary.append(Path(name))
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
        for (path, _, _), staged in zip(files, temporary, strict=True):
            os.link(staged, path)
            created.append(path)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    finally:
        for staged in temporary:
            staged.unlink(missing_ok=True)


def _seal_command(args: argparse.Namespace) -> int:
    mode = TIERS[args.tier]
    paths = _input_paths(args)
    try:
        snapshots = {
            path: _SealInput(path.name, _revision(path), path.read_bytes())
            for path in dict.fromkeys(paths)
        }
        args = _seal_args(args, snapshots)
        report, items = _run_check(args, mode=mode)
    except (OSError, UnicodeError):
        print("sealing refused: unreadable input", file=sys.stderr)
        return 1
    outputs = [args.out, args.commitment, args.salts]
    for problem in output_problems(outputs, paths):
        report.error("outputs", problem)
    if report.errors:
        _print_report(report, args)
        return 1
    plan = load_plan(args.plan, mode, report)
    assert plan is not None  # validated by _run_check
    plan = public_plan(plan)
    try:
        sealed, salts = seal(items)
        published = commitment(
            sealed,
            salts,
            tier=args.tier,
            bindings=_bindings(args, mode, plan),
            plan=plan,
        )
    except ValueError as exc:
        redact = redactor_for(args.items, args.authors)
        print(
            redact(f"sealing refused, nothing written: {exc}")[:2000], file=sys.stderr
        )
        return 1
    try:
        # The bytes above establish the binding. This extra metadata check catches
        # routine rotations, but cannot establish that upstream exports were atomic.
        if any(_revision(path) != data.revision for path, data in snapshots.items()):
            print("sealing refused: input changed during checks", file=sys.stderr)
            return 1
        write_outputs(
            [
                (args.out, items_to_jsonl(sealed), PRIVATE_MODE),
                (args.salts, dump_strict_json(salts, indent=1) + "\n", PRIVATE_MODE),
                (
                    args.commitment,
                    dump_strict_json(published, ensure_ascii=False, indent=1) + "\n",
                    PUBLIC_MODE,
                ),
            ]
        )
    except OSError as exc:
        print(f"sealing failed, nothing written: {type(exc).__name__}", file=sys.stderr)
        return 1
    label = "formal" if args.tier == "formal" else "PILOT (not formal acceptance)"
    print(f"sealed {len(sealed)} items as {label}; publish only {args.commitment}")
    print(
        "record this digest in the evaluation record, apart from the file: "
        f"commitment_sha256={published['commitment_sha256']}"
    )
    return 0


def _plan_file_problems(path: Path, published: Mapping[str, Any]) -> list[str]:
    try:
        digest = plan_sha256(
            public_plan(load_strict_json(path.read_text(encoding="utf-8")))
        )
    except ValueError:
        return ["plan: file is not a valid standard JSON plan"]
    bindings = published.get("bindings")
    if not isinstance(bindings, dict) or bindings.get("plan_sha256") != digest:
        return ["plan: file differs from the one bound at sealing"]
    return []


def _verify_command(args: argparse.Namespace) -> int:
    report = Report()
    lines: dict[str, str] = {}
    items = read_items(args.items, report, lines)
    try:
        published = load_strict_json(args.commitment.read_text(encoding="utf-8"))
        salts = load_strict_json(args.salts.read_text(encoding="utf-8"))
    except ValueError as exc:
        print(f"commitment or salts is not standard (finite) JSON: {exc}")
        print("1 problems")
        return 1
    files: dict[str, list[Path]] = {}
    for name in ("protocol", "authors", "exposed_documents", "exposed_families"):
        if getattr(args, name) is not None:
            files[name] = [getattr(args, name)]
    if args.exposed_questions:
        files["exposed_questions"] = list(args.exposed_questions)
    problems = [entry["message"] for entry in report.errors] + verify(
        items,
        published,
        salts,
        files=files,
        expected_commitment=args.expect_commitment_sha256,
        labels=lines,
    )
    if args.plan is not None:
        problems += _plan_file_problems(args.plan, published)
    redact = redactor_for(args.items, args.authors, args.salts)
    for problem in problems:
        print(redact(problem))
    if not problems and not published.get("formal_acceptance"):
        print("verified PILOT set: not a formal acceptance result")
    if not problems and args.expect_commitment_sha256 is None:
        print(
            "note: without --expect-commitment-sha256 a wholly replaced commitment is not caught"
        )
    print("verified" if not problems else f"{len(problems)} problems")
    return 0 if not problems else 1


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    template = sub.add_parser("template")
    template.add_argument("--out", type=Path, required=True)
    check = sub.add_parser("check")
    _add_check_arguments(check)
    check.add_argument("--mode", choices=MODES, default="dev")
    check.add_argument(
        "--final",
        action="store_true",
        help="same as --mode final: the formal sealing rules",
    )
    sealing = sub.add_parser("seal")
    _add_check_arguments(sealing)
    sealing.add_argument(
        "--tier",
        choices=sorted(TIERS),
        default="formal",
        help="formal: acceptance set; pilot: small human pilot, never acceptance",
    )
    sealing.add_argument(
        "--out", type=Path, required=True, help="sealed items (private)"
    )
    sealing.add_argument(
        "--commitment", type=Path, required=True, help="public commitment"
    )
    sealing.add_argument("--salts", type=Path, required=True, help="private salts")
    verifying = sub.add_parser("verify")
    verifying.add_argument("--items", type=Path, required=True)
    verifying.add_argument("--commitment", type=Path, required=True)
    verifying.add_argument("--salts", type=Path, required=True)
    for name in (
        "protocol",
        "plan",
        "authors",
        "exposed-documents",
        "exposed-families",
    ):
        verifying.add_argument(f"--{name}", type=Path, help="re-check this bound file")
    verifying.add_argument("--exposed-questions", type=Path, action="append")
    verifying.add_argument(
        "--expect-commitment-sha256",
        help="the digest recorded independently at sealing; catches a replaced commitment",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "template":
        _write_template(args.out)
        print(f"wrote templates to {args.out}")
        return 0
    if args.command == "check":
        report, _ = _run_check(args, mode="final" if args.final else args.mode)
        _print_report(report, args)
        return 0 if not report.errors else 1
    if args.command == "seal":
        return _seal_command(args)
    return _verify_command(args)


if __name__ == "__main__":
    sys.exit(main())

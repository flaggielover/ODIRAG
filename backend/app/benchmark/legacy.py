"""Import the Phase J draft Gold set as a *legacy* Benchmark V2 artifact.

The source file is never modified. Every imported item is
``provenance=legacy_import``, ``status=candidate`` and ``split=dev``: the
legacy set was AI-generated from the first indexed chunk of each document and
has no human verification, so it may only serve development and regression.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from app.benchmark.checks import question_skeleton
from app.benchmark.schema import (
    BenchmarkItem,
    BenchmarkManifest,
    ItemStatus,
    Phenomenon,
    Provenance,
    Split,
    items_to_jsonl,
    manifest_counts,
    sha256_text,
)
from app.benchmark.withheld import reject_placeholders

LEGACY_STATUS = "LEGACY_BENCHMARK"

# Legacy categories describe what a question asks about. Only categories that
# genuinely exercise a phenomenon are mapped; e.g. "number" asks for numbers in
# the text and is NOT a numeric-change perturbation.
CATEGORY_PHENOMENA: Mapping[str, tuple[Phenomenon, ...]] = {
    "explicit_fact": (Phenomenon.EXPLICIT_FACT,),
    "date": (Phenomenon.TEMPORAL,),
    "list": (Phenomenon.LIST,),
    "policy_condition": (Phenomenon.CONDITION,),
    "multi_document": (Phenomenon.MULTI_EVIDENCE,),
    "multi_hop": (Phenomenon.MULTI_EVIDENCE,),
    "temporal_mismatch": (Phenomenon.TEMPORAL,),
    "regional_mismatch": (Phenomenon.REGIONAL,),
    "same_topic_misdirection": (Phenomenon.ENTITY_SUBSTITUTION,),
}


def import_phase_j(
    source_text: str,
    *,
    source_path: str,
    benchmark_id: str = "odirag-legacy-phase-j",
    version: str = "1.0.0",
) -> tuple[list[BenchmarkItem], BenchmarkManifest]:
    payload = json.loads(source_text)
    cases = payload.get("cases")
    if not isinstance(cases, list):
        raise ValueError("legacy dataset has no cases list")
    # DG-R: the importer turns expected_answer into answer points. A withheld view
    # (phase_j_draft.withheld.json) holds hash placeholders there; importing it would give a
    # benchmark that looks complete but scores against hash strings, so it is refused.
    reject_placeholders(
        (value for case in cases if isinstance(case, Mapping) for value in _strings(case)),
        source=source_path,
        purpose="importing answers and evidence",
    )
    source_sha256 = sha256_text(source_text)
    items = [_item(case, source_path=source_path, source_sha256=source_sha256) for case in cases]
    jsonl = items_to_jsonl(items)
    manifest = BenchmarkManifest(
        benchmark_id=benchmark_id,
        version=version,
        status=LEGACY_STATUS,
        items_file="items.jsonl",
        items_sha256=sha256_text(jsonl),
        item_count=len(items),
        counts=manifest_counts(items),
        parent=f"{source_path}@sha256:{source_sha256}",
        created_at=datetime.now(UTC),
        description=(
            "Legacy Phase J draft Gold set imported read-only. AI-generated from the first "
            "indexed chunk of approved documents; 0 items human-verified. Historical runs used "
            "its expected_filters as oracle retrieval filters. Development/regression only; "
            "never report as independent human evaluation."
        ),
        changelog=[f"1.0.0: imported {len(items)} cases from {source_path} without edits"],
    )
    return items, manifest


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [s for item in value.values() for s in _strings(item)]
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    return []


def _item(case: Mapping[str, Any], *, source_path: str, source_sha256: str) -> BenchmarkItem:
    category = str(case.get("category", ""))
    should_refuse = bool(case.get("should_refuse", False))
    phenomena = list(CATEGORY_PHENOMENA.get(category, ()))
    if should_refuse and Phenomenon.UNANSWERABLE not in phenomena:
        phenomena.append(Phenomenon.UNANSWERABLE)
    question = str(case["question"])
    skeleton_hash = hashlib.sha256(question_skeleton(question).encode("utf-8")).hexdigest()[:12]
    expected_answer = str(case.get("expected_answer") or "")
    return BenchmarkItem(
        item_id=str(case["id"]),
        question=question,
        split=Split.DEV,
        provenance=Provenance.LEGACY_IMPORT,
        status=ItemStatus.CANDIDATE,
        should_refuse=should_refuse,
        expected_answer_points=[expected_answer] if expected_answer and not should_refuse else [],
        evidence_chunk_ids=[str(value) for value in case.get("expected_chunk_ids") or []],
        source_document_ids=[str(value) for value in case.get("expected_documents") or []],
        phenomena=phenomena,
        template_family=f"legacy-phase-j:{skeleton_hash}",
        legacy={
            "source_file": source_path,
            "source_sha256": source_sha256,
            "category": category,
            "difficulty": case.get("difficulty"),
            "region": case.get("region"),
            "temporal_constraint": case.get("temporal_constraint"),
            "expected_sources": list(case.get("expected_sources") or []),
            "human_verified": bool(case.get("human_verified", False)),
            "original_notes": case.get("notes"),
        },
    )

"""Evaluation protocols and reproducible run configuration.

``production`` evaluates exactly what users get: the question text only, the
deployment's retrieval depth, no Gold-derived filters. ``legacy_oracle_filters``
reproduces the historical runs, which passed each question's Gold
``expected_filters`` into retrieval (audit D-02); it is kept only so old
numbers can be reproduced and is always labelled as an oracle protocol.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections.abc import Iterable, Mapping
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.rag.output_safety import POLICY_VERSION as OUTPUT_SAFETY_POLICY_VERSION

if TYPE_CHECKING:
    from app.models import EvaluationQuestion
    from app.services.chat import ChatService


class EvaluationProtocol(StrEnum):
    PRODUCTION = "production"
    LEGACY_ORACLE_FILTERS = "legacy_oracle_filters"


PROTOCOL_DESCRIPTIONS: dict[EvaluationProtocol, str] = {
    EvaluationProtocol.PRODUCTION: (
        "Question text only; deployment retrieval depth and filters parsed from the "
        "question. Comparable with production behaviour."
    ),
    EvaluationProtocol.LEGACY_ORACLE_FILTERS: (
        "ORACLE: Gold expected_filters are injected into retrieval. Results overstate "
        "production quality and must not be reported as production metrics."
    ),
}
# Version of the pipeline snapshot layout. 2: adds generation.provider and this
# field; output_safety.policy is read from the policy module instead of a
# literal. Runs started under schema 1 cannot be resumed under schema 2 (the
# fingerprint differs), which is the intended fail-safe.
PIPELINE_FINGERPRINT_SCHEMA = 2
# Depth used by historical runs when the request did not specify one.
LEGACY_DEFAULT_TOP_K = 10


def request_filters(
    protocol: EvaluationProtocol,
    *,
    gold_filters: Mapping[str, Any],
    experiment_filters: Mapping[str, Any],
) -> dict[str, Any]:
    """Filters passed into retrieval for one question.

    Experiment filters are configuration applied identically to every question
    (not labels), so they are allowed in both protocols.
    """

    if protocol is EvaluationProtocol.LEGACY_ORACLE_FILTERS:
        return {**gold_filters, **experiment_filters}
    return dict(experiment_filters)


def canonical_fingerprint(payload: Any) -> str:
    """SHA-256 of canonical JSON: key order, whitespace and Unicode form do not matter.

    Only JSON-native values are accepted (``TypeError`` otherwise): silently
    stringifying, e.g., a set would make the hash depend on iteration order.
    NaN/Infinity are rejected for the same reason (no canonical JSON form).
    """

    encoded = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def pipeline_config(chat_service: ChatService) -> dict[str, Any]:
    """Snapshot of the answer pipeline as actually constructed (not as configured).

    Contains no secrets: only model names, versions, numeric parameters and a
    hash of the prompt text.
    """

    engine = chat_service.retrieval_engine
    config = engine.config
    gate = chat_service.evidence_gate
    grounding = chat_service.grounding
    orchestrator = chat_service.orchestrator
    snapshot: dict[str, Any] = {
        # Bumped whenever fields are added, so fingerprints of different
        # snapshot shapes can never collide.
        "fingerprint_schema": PIPELINE_FINGERPRINT_SCHEMA,
        "retrieval": {
            "bm25_top_k": config.bm25_top_k,
            "vector_top_k": config.vector_top_k,
            "rrf_k": config.rrf_k,
            "rerank_top_k": config.rerank_top_k,
            "final_top_k": config.final_top_k,
            "score_threshold": config.score_threshold,
            "rerank_failure_policy": config.rerank_failure_policy.value,
            "embedding_model": getattr(engine.embedding_provider, "model_name", "unknown"),
            "rerank_provider": getattr(engine.rerank_provider, "provider_name", "unknown"),
            "rerank_model": getattr(engine.rerank_provider, "model_name", "unknown"),
        },
        "evidence_gate": {
            "model": gate.model_name,
            "minimum_confidence": gate.minimum_confidence,
            "minimum_hit_contribution": gate.minimum_hit_contribution,
            "minimum_answer_overlap": gate.minimum_answer_overlap,
        },
        "grounding": {
            "minimum_hits": grounding.minimum_hits,
            "minimum_score": grounding.minimum_score,
            "quote_chars": grounding.quote_chars,
            "require_official_source": grounding.require_official_source,
            "refuse_on_conflict": grounding.refuse_on_conflict,
        },
        "generation": {
            "mode": "llm" if orchestrator is not None else "extractive",
            "provider": (
                str(getattr(orchestrator, "provider_name", "unknown"))
                if orchestrator is not None
                else None
            ),
            "model": orchestrator.model_name if orchestrator is not None else None,
            "prompt_version": chat_service.prompt_version,
            "prompt_sha256": hashlib.sha256(chat_service.prompt.encode("utf-8")).hexdigest(),
        },
        "verification": {
            "primary": str(getattr(chat_service.answer_verifier, "name", "unknown")),
            "shadow": sorted(
                str(getattr(verifier, "name", "unknown"))
                for verifier in chat_service.shadow_verifiers
            ),
        },
        "output_safety": {"policy": OUTPUT_SAFETY_POLICY_VERSION},
    }
    policy = chat_service.untrusted_content
    if policy is not None and policy.active:
        # Present only when not "off", so fingerprints of existing (off)
        # configurations are unchanged.
        snapshot["untrusted_content"] = policy.fingerprint()
    return snapshot


def dataset_version(questions: Iterable[EvaluationQuestion]) -> str:
    """Hash of the exact question snapshot, labels included, order-independent."""

    payload = sorted(
        (
            {
                "question_id": question.question_id,
                "question": question.question,
                "query_type": question.query_type,
                "expected_document_ids": sorted(question.expected_document_ids),
                "expected_chunk_ids": sorted(question.expected_chunk_ids),
                "expected_answer_points": sorted(question.expected_answer_points),
                "expected_filters": question.expected_filters,
                "should_refuse": question.should_refuse,
            }
            for question in questions
        ),
        key=lambda item: str(item["question_id"]),
    )
    return canonical_fingerprint(payload)


# What an evaluation corpus version covers. Versions recorded before this
# scheme ("bm25:<count>:<content hash>") hashed chunk ids and texts only and
# never compare equal to these.
CORPUS_VERSION_SCOPE = "bm25-retrieval-v2"
CORPUS_VERSION_DESCRIPTION = (
    "BM25 index fields that affect ranking, filtering and citations (chunk id, "
    "document id, title, content, source URL, metadata); the vector store is not "
    "compared"
)


def corpus_version_of(index: object) -> str:
    """Evaluation corpus version of one BM25 index object.

    The vector store is not hashed (too expensive to read back): a vector
    store that diverged from the BM25 index is not detected by this value,
    and reports say so (``vector_store_verified``).
    """

    if index is None or not hasattr(index, "retrieval_fingerprint"):
        return "unknown"
    count = getattr(index, "document_count", 0)
    return f"{CORPUS_VERSION_SCOPE}:{count}:{index.retrieval_fingerprint()[:32]}"


def corpus_version(chat_service: ChatService) -> str:
    """Evaluation corpus version of the BM25 index a chat service searches."""

    return corpus_version_of(getattr(chat_service.retrieval_engine, "bm25_index", None))


def code_version() -> str:
    for name in ("ODIRAG_SOURCE_REVISION", "ODIRAG_SOURCE_COMMIT"):
        value = os.environ.get(name, "").strip()
        if value and value != "unknown":
            return value[:64]
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    revision = completed.stdout.strip()
    if completed.returncode != 0 or not revision:
        return "unknown"
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no"],
        cwd=Path(__file__).resolve().parent,
        capture_output=True,
        text=True,
        timeout=2,
        check=False,
    ).stdout.strip()
    return f"{revision}{'+dirty' if dirty else ''}"[:64]

from __future__ import annotations

import csv
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from pathlib import Path
from uuid import uuid4

from app.evaluation import metric_spec
from app.evaluation.metric_spec import Level, QuestionRecord, RankedList
from app.evaluation.runner import EvaluationQuestionResult, EvaluationRunResult
from app.evaluation.statistics import wilson_interval
from app.evaluation.taxonomy import classify_question, outcome_breakdown

HALLUCINATION_SCOPE = (
    "Only claims explicitly assessed by the injected chat callback are measured. "
    "Questions with claim_count=0 are excluded from the hallucination-rate denominator. "
    "hallucination_rate is a lexical-overlap proxy (claims whose terms and exact values "
    "do not appear in the cited chunks); it cannot detect negation flips, role swaps or "
    "paraphrased fabrications and is a diagnostic, not a faithfulness acceptance criterion."
)
MEASUREMENT_NOTES = (
    "Ranking metrics (recall@k, mrr, ndcg@10, hit rates) average only questions with "
    "relevant ids; see retrieval_assessed_questions.",
    "refusal_miss_rate = should-refuse questions answered / should-refuse questions "
    "(identical to the historical unsupported_answer_rate).",
    "confidence_intervals are 95% Wilson intervals over the stated denominator.",
    "aggregate is metric spec 1 (kept for compatibility): its recall_at_k is computed on "
    "the final context list, so recall_at_10 equals recall_at_5 when the final depth is 5, "
    "and it mixes chunk- and document-level questions. Use metrics_v2 (metric spec 2), "
    "which names the stage and level of every value.",
)


@dataclass(frozen=True, slots=True)
class EvaluationReportArtifacts:
    json_path: Path
    csv_path: Path
    markdown_path: Path
    chart_data_path: Path


def write_evaluation_reports(
    result: EvaluationRunResult, output_dir: Path
) -> EvaluationReportArtifacts:
    """Write a complete report set, atomically replacing each artifact."""

    output_dir.mkdir(parents=True, exist_ok=True)
    artifacts = EvaluationReportArtifacts(
        json_path=output_dir / "evaluation.json",
        csv_path=output_dir / "questions.csv",
        markdown_path=output_dir / "report.md",
        chart_data_path=output_dir / "chart_data.json",
    )
    payload = _run_payload(result)
    _atomic_write_text(
        artifacts.json_path,
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    _atomic_write_text(artifacts.csv_path, _questions_csv(result.questions))
    _atomic_write_text(artifacts.markdown_path, _markdown(result))
    _atomic_write_text(
        artifacts.chart_data_path,
        json.dumps(_chart_data(result), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
    )
    return artifacts


def _run_payload(result: EvaluationRunResult) -> dict[str, object]:
    return {
        "run_name": result.run_name,
        "started_at": result.started_at.isoformat(),
        "finished_at": result.finished_at.isoformat(),
        "metadata": _json_safe(result.metadata),
        "aggregate": asdict(result.aggregate),
        "hallucination_measurement_scope": HALLUCINATION_SCOPE,
        "measurement_notes": list(MEASUREMENT_NOTES),
        "confidence_intervals": confidence_intervals(result),
        "outcome_breakdown": outcome_breakdown(result.questions),
        "metrics_v2": metrics_v2(result),
        "questions": [_question_payload(question) for question in result.questions],
    }


def document_depth_limit(
    chunk_depth_limit: int | None, chunk_count: int, document_ids: tuple[str, ...]
) -> int | None:
    """Depth to which a document list derived from a chunk list is exact.

    Stages are cut in *chunks*. Documents are ranked by first occurrence, so
    when the chunk list was cut (it reached its depth limit) only the unique
    documents seen are known to be the top documents: a document first
    appearing below the cut would rank after them. Document@K is then
    measurable only up to that count. A list shorter than its limit was not
    cut, so the chunk depth still bounds K. (Metric spec 2.1.0; 2.0.0 used
    the chunk depth and scored Document Recall@5 on as few as one document.)
    """

    if chunk_depth_limit is None:
        return None
    unique_documents = len(dict.fromkeys(item for item in document_ids if item))
    if chunk_count >= chunk_depth_limit:
        return min(chunk_depth_limit, unique_documents)
    return chunk_depth_limit


def question_record(result: EvaluationQuestionResult) -> QuestionRecord:
    """Metric spec 2 view of one evaluated question."""

    case = result.case
    sample = result.sample
    stages: dict[str, dict[Level, RankedList]] = {}
    recorded = result.retrieval.trace.get("stages") if result.retrieval is not None else None
    if isinstance(recorded, Mapping) and recorded:
        for name, payload in recorded.items():
            if not isinstance(payload, Mapping):
                continue
            depth = payload.get("depth_limit")
            depth_limit = int(depth) if isinstance(depth, int | float) else None
            chunk_ids = tuple(str(i) for i in payload.get("chunk_ids") or ())
            document_ids = tuple(str(i) for i in payload.get("document_ids") or ())
            stages[str(name)] = {
                Level.CHUNK: RankedList(str(name), chunk_ids, depth_limit),
                Level.DOCUMENT: RankedList(
                    str(name),
                    document_ids,
                    document_depth_limit(depth_limit, len(chunk_ids), document_ids),
                ),
            }
    else:
        # Callbacks that do not record stages: the list they returned, depth unknown.
        stages["returned"] = {
            Level.CHUNK: RankedList("returned", sample.retrieved_ids),
            Level.DOCUMENT: RankedList("returned", sample.retrieved_document_ids),
        }
    cluster = case.metadata.get("cluster") if case.metadata else None
    if not cluster:
        cluster = (
            "doc:" + "|".join(sorted(case.expected_document_ids))
            if case.expected_document_ids
            else f"q:{case.question_id}"
        )
    return QuestionRecord(
        question_id=case.question_id,
        should_refuse=case.should_refuse,
        refused=sample.refused,
        evaluation_failed=sample.evaluation_failed,
        relevant={Level.CHUNK: case.expected_chunk_ids, Level.DOCUMENT: case.expected_document_ids},
        stages=stages,
        cited={Level.CHUNK: sample.cited_ids, Level.DOCUMENT: sample.cited_document_ids},
        expected_answer_points=sample.expected_answer_points,
        covered_answer_points=sample.covered_answer_points,
        cluster=str(cluster),
    )


def metrics_v2(result: EvaluationRunResult) -> dict[str, object]:
    records = [question_record(question) for question in result.questions]
    per_question = [metric_spec.evaluate_question(record) for record in records]
    return {
        **metric_spec.aggregate(per_question),
        "refusal_confusion": metric_spec.refusal_confusion(records),
        "questions": {item["question_id"]: item for item in per_question},
    }


def confidence_intervals(result: EvaluationRunResult) -> dict[str, dict[str, float | int]]:
    """Wilson intervals for the binary per-question rates."""

    scored = [item for item in result.questions if not item.sample.evaluation_failed]
    specs: dict[str, list[bool]] = {
        "chunk_hit_rate": [
            bool(item.metrics.chunk_hit) for item in scored if item.sample.relevant_ids
        ],
        "document_hit_rate": [
            bool(item.metrics.document_hit) for item in scored if item.sample.relevant_document_ids
        ],
        "refusal_accuracy": [bool(item.metrics.refusal_correct) for item in scored],
        "refusal_miss_rate": [
            not item.sample.refused for item in scored if item.sample.should_refuse
        ],
        "supported_answer_recall": [
            not item.sample.refused for item in scored if not item.sample.should_refuse
        ],
    }
    intervals: dict[str, dict[str, float | int]] = {}
    for name, outcomes in specs.items():
        successes = sum(outcomes)
        low, high = wilson_interval(successes, len(outcomes))
        intervals[name] = {
            "successes": successes,
            "n": len(outcomes),
            "low": low,
            "high": high,
        }
    return intervals


def _question_payload(result: EvaluationQuestionResult) -> dict[str, object]:
    case = result.case
    retrieval = result.retrieval
    chat = result.chat
    outcome, refusal_cause = classify_question(result)
    return {
        "question_id": case.question_id,
        "question": case.question,
        "difficulty": case.difficulty,
        "category": case.category,
        "expected_document_ids": sorted(case.expected_document_ids),
        "expected_chunk_ids": sorted(case.expected_chunk_ids),
        "expected_answer_points": sorted(case.expected_answer_points),
        "expected_citation_ids": sorted(result.sample.expected_citation_ids),
        # Legacy name, kept for compatibility: the filters retrieval received.
        "expected_filters": _json_safe(case.expected_filters),
        "retrieval_filters": _json_safe(case.expected_filters),
        # The Gold filter labels (item identity); null when unknown.
        "gold_expected_filters": (
            _json_safe(case.gold_filters) if case.gold_filters is not None else None
        ),
        "should_refuse": case.should_refuse,
        "retrieved_document_ids": list(result.sample.retrieved_document_ids),
        "retrieved_chunk_ids": list(result.sample.retrieved_ids),
        "covered_answer_points": sorted(result.sample.covered_answer_points),
        "cited_chunk_ids": sorted(result.sample.cited_ids),
        "cited_document_ids": sorted(result.sample.cited_document_ids),
        "refused": result.sample.refused,
        "answer": chat.answer if chat is not None else None,
        "metrics": asdict(result.metrics),
        "latency_ms": result.sample.latency_ms,
        "token_count": result.sample.token_count,
        "cost": result.sample.cost,
        "claim_count": result.sample.claim_count,
        "hallucinated_claims": result.sample.hallucinated_claims,
        "retrieval_trace": (_json_safe(retrieval.trace) if retrieval is not None else None),
        "chat_metadata": _json_safe(chat.metadata) if chat is not None else None,
        "error_stage": result.error_stage,
        "error": result.error,
        "evaluation_failed": result.sample.evaluation_failed,
        "attempts": result.attempts,
        "outcome": outcome.value,
        "refusal_cause": refusal_cause,
    }


def _questions_csv(results: Sequence[EvaluationQuestionResult]) -> str:
    output = StringIO(newline="")
    fieldnames = [
        "question_id",
        "question",
        "difficulty",
        "category",
        "expected_document_ids",
        "retrieved_document_ids",
        "expected_chunk_ids",
        "retrieved_chunk_ids",
        "expected_answer_points",
        "covered_answer_points",
        "expected_citation_ids",
        "cited_chunk_ids",
        "document_hit",
        "chunk_hit",
        "recall_at_1",
        "recall_at_5",
        "recall_at_10",
        "reciprocal_rank",
        "ndcg_at_10",
        "answer_point_coverage",
        "citation_accuracy",
        "citation_completeness",
        "document_citation_accuracy",
        "document_citation_completeness",
        "should_refuse",
        "refused",
        "refusal_correct",
        "hallucinated_claims",
        "claim_count",
        "hallucination_rate",
        "answer_grounded",
        "unsupported_answer",
        "latency_ms",
        "token_count",
        "cost",
        "answer",
        "expected_filters",
        "error_stage",
        "error",
        "evaluation_failed",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for result in results:
        metrics = result.metrics
        writer.writerow(
            {
                "question_id": result.case.question_id,
                "question": result.case.question,
                "difficulty": result.case.difficulty or "",
                "category": result.case.category or "",
                "expected_document_ids": "|".join(sorted(result.case.expected_document_ids)),
                "retrieved_document_ids": "|".join(result.sample.retrieved_document_ids),
                "expected_chunk_ids": "|".join(sorted(result.case.expected_chunk_ids)),
                "retrieved_chunk_ids": "|".join(result.sample.retrieved_ids),
                "expected_answer_points": "|".join(sorted(result.sample.expected_answer_points)),
                "covered_answer_points": "|".join(sorted(result.sample.covered_answer_points)),
                "expected_citation_ids": "|".join(sorted(result.sample.expected_citation_ids)),
                "cited_chunk_ids": "|".join(sorted(result.sample.cited_ids)),
                "document_hit": metrics.document_hit,
                "chunk_hit": metrics.chunk_hit,
                "recall_at_1": metrics.recall_at_1,
                "recall_at_5": metrics.recall_at_5,
                "recall_at_10": metrics.recall_at_10,
                "reciprocal_rank": metrics.reciprocal_rank,
                "ndcg_at_10": metrics.ndcg_at_10,
                "answer_point_coverage": metrics.answer_point_coverage,
                "citation_accuracy": metrics.citation_accuracy,
                "citation_completeness": metrics.citation_completeness,
                "document_citation_accuracy": metrics.document_citation_accuracy,
                "document_citation_completeness": metrics.document_citation_completeness,
                "should_refuse": result.case.should_refuse,
                "refused": result.sample.refused,
                "refusal_correct": metrics.refusal_correct,
                "hallucinated_claims": result.sample.hallucinated_claims,
                "claim_count": result.sample.claim_count,
                "hallucination_rate": metrics.hallucination_rate,
                "answer_grounded": metrics.answer_grounded,
                "unsupported_answer": metrics.unsupported_answer,
                "latency_ms": result.sample.latency_ms,
                "token_count": result.sample.token_count,
                "cost": result.sample.cost,
                "answer": result.chat.answer if result.chat is not None else "",
                "expected_filters": json.dumps(
                    _json_safe(result.case.expected_filters),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "error_stage": result.error_stage or "",
                "error": result.error or "",
                "evaluation_failed": result.sample.evaluation_failed,
            }
        )
    return output.getvalue()


def _markdown(result: EvaluationRunResult) -> str:
    aggregate = asdict(result.aggregate)
    lines = [
        f"# Evaluation Report: {result.run_name}",
        "",
        f"Questions: {result.aggregate.question_count}",
        "",
        "## Metrics",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
    ]
    lines.extend(f"| {key} | {_format_metric(value)} |" for key, value in aggregate.items())
    lines.extend(
        [
            "",
            "## Outcome Breakdown",
            "",
            "| Outcome | Questions |",
            "| --- | ---: |",
            *(
                f"| {name} | {count} |"
                for name, count in _mapping_items(outcome_breakdown(result.questions)["outcomes"])
            ),
            "",
            "## Hallucination Measurement Scope",
            "",
            HALLUCINATION_SCOPE,
            "",
            "## Measurement Notes",
            "",
            *(f"- {note}" for note in MEASUREMENT_NOTES),
            "",
            "## Failed Questions",
            "",
        ]
    )
    failures = [question for question in result.questions if question.error]
    if failures:
        lines.extend(["| Question ID | Stage | Error |", "| --- | --- | --- |"])
        lines.extend(
            f"| {item.case.question_id} | {item.error_stage or ''} | {_markdown_cell(item.error)} |"
            for item in failures
        )
    else:
        lines.append("None.")
    return "\n".join(lines) + "\n"


def _chart_data(result: EvaluationRunResult) -> dict[str, object]:
    aggregate = result.aggregate
    metric_specs = (
        ("document_hit_rate", "ratio"),
        ("chunk_hit_rate", "ratio"),
        ("recall_at_1", "ratio"),
        ("recall_at_5", "ratio"),
        ("recall_at_10", "ratio"),
        ("mrr", "ratio"),
        ("ndcg_at_10", "ratio"),
        ("answer_point_coverage", "ratio"),
        ("citation_accuracy", "ratio"),
        ("citation_completeness", "ratio"),
        ("refusal_accuracy", "ratio"),
        ("hallucination_rate", "ratio"),
        ("citation_precision", "ratio"),
        ("citation_recall", "ratio"),
        ("emitted_citation_precision", "ratio"),
        ("emitted_citation_recall", "ratio"),
        ("document_citation_precision", "ratio"),
        ("document_citation_recall", "ratio"),
        ("emitted_document_citation_precision", "ratio"),
        ("emitted_document_citation_recall", "ratio"),
        ("answer_grounding_rate", "ratio"),
        ("unsupported_answer_rate", "ratio"),
        ("refusal_precision", "ratio"),
        ("refusal_recall", "ratio"),
        ("supported_answer_recall", "ratio"),
        ("p50_latency_ms", "ms"),
        ("p95_latency_ms", "ms"),
        ("average_tokens", "tokens"),
        ("average_cost", "cost"),
        ("hallucination_assessed_claims", "count"),
        ("hallucination_assessed_questions", "count"),
        ("evaluation_error_count", "count"),
        ("quality_assessed_questions", "count"),
        ("retrieval_assessed_questions", "count"),
        ("refusal_miss_rate", "ratio"),
    )
    return {
        "run_name": result.run_name,
        "metrics": [
            {"key": key, "value": getattr(aggregate, key), "unit": unit}
            for key, unit in metric_specs
        ],
        "latency_ms": [
            {"question_id": item.case.question_id, "value": item.sample.latency_ms}
            for item in result.questions
        ],
        "tokens": [
            {"question_id": item.case.question_id, "value": item.sample.token_count}
            for item in result.questions
        ],
        "cost": [
            {"question_id": item.case.question_id, "value": item.sample.cost}
            for item in result.questions
        ],
    }


def _mapping_items(value: object) -> list[tuple[str, object]]:
    return list(value.items()) if isinstance(value, Mapping) else []


def _atomic_write_text(path: Path, content: str) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _json_safe(value: object) -> object:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        return [_json_safe(item) for item in sorted(value, key=str)]
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_safe(item) for item in value]
    return str(value)


def _format_metric(value: object) -> str:
    if isinstance(value, float):
        return f"{value:.6f}"
    return str(value)


def _markdown_cell(value: str | None) -> str:
    return (value or "").replace("|", "\\|").replace("\n", " ")

"""One-command local evaluation: run questions through the real pipeline, write reports.

Usage (repo root, with the local experiment stack and env loaded):
  python scripts/eval/run_local_evaluation.py --questions questions.jsonl \
      --run-name local-baseline [--protocol production] [--top-k 5]

``--questions`` is JSON lines of either evaluation questions
(EvaluationQuestionInput: question_id, question, query_type, expected_*, should_refuse,
verified) or Benchmark V2 items; of the latter only ``accepted`` items are used, the
rest are counted and skipped. The run goes through the same service as the API
(checkpoints, lease, fingerprints); reports are written to the configured artifact
directory, plus ``report.html``. Refuses to run with ODIRAG_ENVIRONMENT=production.
"""

from __future__ import annotations

# ruff: noqa: E402, I001

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from app.api.routes.evaluations import build_evaluation_service
from app.benchmark.withheld import WithheldTextError, reject_placeholders
from app.config import Settings
from app.database.session import DatabaseManager
from app.evaluation.html_report import render
from app.runtime import build_application_runtime
from app.schemas.evaluation import EvaluationQuestionInput, EvaluationRunRequest


def _questions(path: Path) -> tuple[list[EvaluationQuestionInput], int]:
    questions: list[EvaluationQuestionInput] = []
    skipped = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record: dict[str, Any] = json.loads(line)
        # DG-R: a withheld view scores against hash strings; refuse it instead.
        answers = record.get("expected_answer_points") or []
        reject_placeholders(
            [*answers, record.get("expected_answer")],
            source=f"{path}: {record.get('item_id') or record.get('question_id')}",
            purpose="scoring answers",
        )
        if "split" in record and "provenance" in record:  # Benchmark V2 item
            if record.get("status") != "accepted":
                skipped += 1
                continue
            phenomena = record.get("phenomena") or []
            questions.append(
                EvaluationQuestionInput(
                    question_id=record["item_id"][:64],
                    question=record["question"],
                    query_type="rag",
                    expected_document_ids=record.get("source_document_ids") or [],
                    expected_chunk_ids=record.get("evidence_chunk_ids") or [],
                    expected_answer_points=record.get("expected_answer_points") or [],
                    should_refuse=bool(record["should_refuse"]),
                    category=phenomena[0] if phenomena else None,
                    created_by=f"benchmark-v2:{record['provenance']}",
                    verified=True,
                )
            )
        else:
            questions.append(EvaluationQuestionInput.model_validate(record))
    return questions, skipped


async def _run(arguments: argparse.Namespace) -> int:
    settings = Settings()
    if settings.environment == "production":
        print("refusing to run a local evaluation against a production environment")
        return 2
    try:
        questions, skipped = _questions(arguments.questions)
    except WithheldTextError as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        return 2
    if not questions:
        print(json.dumps({"error": "no usable questions", "skipped_unaccepted": skipped}))
        return 1
    request = EvaluationRunRequest(
        run_name=arguments.run_name,
        questions=questions,
        protocol=arguments.protocol,
        top_k=arguments.top_k,
    )
    runtime = build_application_runtime(settings)
    database = DatabaseManager(settings)
    try:
        async with database.session_factory() as session:
            service = build_evaluation_service(session, settings, runtime)
            run = await service.run(request)
            report = await service.report(run)
    finally:
        await database.dispose()
        await runtime.close()
    report_dir = Path(report["artifacts"]["json"]).parent if "artifacts" in report else None
    html_path = None
    if report_dir is not None:
        html_path = report_dir / "report.html"
        html_path.write_text(render(report), encoding="utf-8")
    print(
        json.dumps(
            {
                "run_id": run.id,
                "status": run.status,
                "questions": len(questions),
                "skipped_unaccepted": skipped,
                "report_dir": str(report_dir) if report_dir else None,
                "html": str(html_path) if html_path else None,
            },
            ensure_ascii=False,
        )
    )
    return 0 if run.status == "completed" else 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--run-name", required=True)
    parser.add_argument(
        "--protocol", default="production", choices=["production", "legacy_oracle_filters"]
    )
    parser.add_argument("--top-k", type=int, default=None)
    raise SystemExit(asyncio.run(_run(parser.parse_args())))


if __name__ == "__main__":
    main()

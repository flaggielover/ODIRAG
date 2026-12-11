"""Final stabilization P1-02: only the execution that owns a run publishes its report.

Every execution of a run wrote its report files into the same directory
(``<artifact root>/<run id>/``) and checked its lease only afterwards. A
worker that paused after its last checkpoint, lost its lease and resumed
overwrote the report files of the execution that took the run over and
completed it; the database then pointed at another execution's report.

Real ChatService/RetrievalEngine on the test deployment; only the point at
which the first worker pauses (after its last checkpoint, before writing
reports) is injected, and the takeover is a real second execution.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

import app.services.evaluation as evaluation_module
from app.api.routes.evaluations import build_evaluation_service
from app.services.evaluation import EvaluationLeaseLostError

from .test_evaluation_execution_lease import _load, _queued_run
from .test_evaluation_reproducibility import _index_documents, _questions
from .test_evaluation_stale_sweep import _set


def _files(directory: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()}


async def test_worker_that_lost_its_lease_cannot_overwrite_the_published_report(
    app: FastAPI,
    client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "report-ownership")
    factory = app.state.database.session_factory
    original_run = evaluation_module.EvaluationRunner.run
    published: dict[str, Any] = {}
    paused: list[bool] = []

    async def pause_after_last_checkpoint(self, cases, **kwargs):  # type: ignore[no-untyped-def]
        result = await original_run(self, cases, **kwargs)
        if not paused:  # worker A only; worker B passes straight through
            paused.append(True)
            # Worker A has checkpointed every question and stalls here. Its
            # lease expires; worker B takes the run over and completes it.
            await _set(app, run_id, heartbeat_at=datetime.now(UTC) - timedelta(hours=1))
            async with factory() as session_b:
                service_b = build_evaluation_service(
                    session_b, app.state.settings, app.state.runtime
                )
                await service_b.resume(run_id)
            stored = await _load(app, run_id)
            assert stored.status == "completed" and stored.result_path
            published["path"] = stored.result_path
            published["files"] = _files(Path(stored.result_path).parent)
        return result

    monkeypatch.setattr(evaluation_module.EvaluationRunner, "run", pause_after_last_checkpoint)
    async with factory() as session_a:
        service_a = build_evaluation_service(session_a, app.state.settings, app.state.runtime)
        with pytest.raises(EvaluationLeaseLostError):
            await service_a.resume(run_id)

    stored = await _load(app, run_id)
    assert stored.status == "completed"
    assert stored.result_path == published["path"]
    report_dir = Path(published["path"]).parent
    # The published report is still worker B's, byte for byte.
    assert _files(report_dir) == published["files"]
    payload = json.loads((report_dir / "evaluation.json").read_text(encoding="utf-8"))
    # B resumed every question from A's checkpoints; A's own report says 0.
    assert payload["metadata"]["resumed_question_count"] == len(questions)
    # A's unpublished report set is gone; only B's execution directory remains.
    run_root = report_dir.parent
    assert [path.name for path in run_root.iterdir()] == [report_dir.name]


async def test_completion_prunes_only_orphaned_execution_directories(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    run_id = await _queued_run(app, questions, "report-prune")
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        run_root = service.artifact_root / str(run_id)
        # Left behind by an execution that crashed before cleaning up.
        orphan = run_root / ("0" * 32)
        orphan.mkdir(parents=True)
        (orphan / "evaluation.json").write_text("{}", encoding="utf-8")
        # Not execution directories: a report from the old single-directory
        # layout and an operator's folder. Neither may be removed.
        (run_root / "evaluation.json").write_text("{}", encoding="utf-8")
        (run_root / "notes").mkdir()
        await service.resume(run_id)

    stored = await _load(app, run_id)
    assert stored.status == "completed" and stored.result_path
    published = Path(stored.result_path).parent
    assert published.parent == run_root.resolve()
    assert published.name != orphan.name
    assert not orphan.exists()
    assert (run_root / "evaluation.json").is_file()
    assert (run_root / "notes").is_dir()
    assert (published / "evaluation.json").is_file()

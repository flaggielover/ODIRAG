"""Metric spec 2 on a real production-protocol run (SQLite test deployment)."""

from __future__ import annotations

import httpx
from fastapi import FastAPI

from app.api.routes.evaluations import build_evaluation_service
from app.schemas.evaluation import EvaluationRunRequest

from .test_evaluation_reproducibility import _index_documents, _questions


async def test_report_carries_stage_aware_metrics_and_clustered_comparison(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    questions = _questions(await _index_documents(app, client, auth_headers))
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        request = EvaluationRunRequest.model_validate({"run_name": "v2-a", "questions": questions})
        first = await service.run(request)
        second = await service.run(request.model_copy(update={"run_name": "v2-b"}))
        report = await service.report(first)
        comparison = await service.compare(first, second)

    final_depth = first.top_k
    block = report["metrics_v2"]
    assert block["metric_spec_version"] == "2.1.0"
    answer_id = next(q["question_id"] for q in questions if not q.get("should_refuse"))
    refusal_id = next(q["question_id"] for q in questions if q.get("should_refuse"))
    answer = block["questions"][answer_id]
    # The final stage is cut at the deployment depth: K above it is not measurable.
    deeper = final_depth * 2
    assert answer["values"][f"final.chunk.recall@{deeper}"] is None
    assert answer["undefined"][f"final.chunk.recall@{deeper}"] == "k_beyond_stage_depth"
    # First-stage lists are 20 deep; the fused list is cut at
    # max(rerank_top_k, final_top_k), so fusion recall@20 is not measurable.
    assert answer["values"]["bm25.chunk.recall@20"] is not None
    assert answer["undefined"]["fusion.chunk.recall@20"] == "k_beyond_stage_depth"
    assert block["questions"][refusal_id]["undefined"]["final.chunk.recall@5"] == "unanswerable"
    confusion = block["refusal_confusion"]
    assert confusion["n"] == len(questions)
    # Stage lists are recorded with their configured depth in the trace.
    trace = next(q for q in report["questions"] if q["question_id"] == answer_id)
    stages = trace["retrieval_trace"]["stages"]
    assert stages["final"]["depth_limit"] == final_depth
    assert stages["fusion"]["depth_limit"] < 20
    assert len(stages["fusion"]["chunk_ids"]) <= stages["fusion"]["depth_limit"]
    # Document@K on the final context is measurable only as deep as it is
    # exact: when the chunk list was cut, up to the documents actually seen.
    # (This small corpus does not fill the final context, so the cut case is
    # covered by tests/unit/test_metric_spec_v2.py.)
    final = stages["final"]
    documents_seen = len(final["document_ids"])
    cut = len(final["chunk_ids"]) >= final["depth_limit"]
    exact_depth = min(final_depth, documents_seen) if cut else final_depth
    for k in (1, 3, 5, 10, 20):
        undefined = answer["undefined"].get(f"final.document.recall@{k}")
        assert (undefined == "k_beyond_stage_depth") == (k > exact_depth)

    paired = comparison["paired_v2"]
    assert paired["available"] is True
    entry = paired["metrics"]["final.chunk.hit@5"]
    assert entry["n"] == 1 and entry["kind"] == "binary"
    assert entry["cluster_bootstrap"]["clusters"] == 1

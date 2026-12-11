"""Final stabilization P2-03-R: item identity uses Gold labels, not retrieval filters.

Before: strict pairing hashed the report's ``expected_filters``, but the
report wrote there the filters retrieval actually received
(``request_filters``): the experiment filters under the production protocol,
Gold merged with them under the legacy oracle protocol. So a changed Gold
filter label still paired (production passes no Gold to retrieval), while
the same item evaluated with other experiment filters, or under the other
protocol, was excluded as "changed".

Every report here is produced by the real chain: inline questions are saved
and resolved, cases built by the service for the protocol, answered by the
test deployment's ChatService/RetrievalEngine, written by
write_evaluation_reports and read back with ``report()``.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import httpx
from fastapi import FastAPI

from app.api.routes.evaluations import build_evaluation_service
from app.evaluation.comparison import compare_reports
from app.schemas.evaluation import EvaluationRunRequest

from .test_evaluation_reproducibility import _index_documents, _questions


async def _report(
    app: FastAPI,
    questions: list[dict[str, Any]],
    *,
    protocol: str = "production",
    experiment_filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    async with app.state.database.session_factory() as session:
        service = build_evaluation_service(session, app.state.settings, app.state.runtime)
        run = await service.run(
            EvaluationRunRequest.model_validate(
                {"run_name": "item-identity", "questions": questions, "protocol": protocol}
            ),
            additional_filters=experiment_filters,
        )
        assert run.status == "completed"
        return await service.report(run)


def _by_id(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {question["question_id"]: question for question in report["questions"]}


def _excluded(comparison: dict[str, Any]) -> dict[str, Any]:
    excluded = comparison["excluded_from_pairing"]
    assert isinstance(excluded, dict)
    return excluded


def _assert_paired_statistics_use_strict_pairs_only(comparison: dict[str, Any]) -> None:
    paired_count = comparison["paired_question_count"]
    for entry in comparison["paired"].values():
        assert entry["n"] <= paired_count
        assert entry["only_baseline_correct"] + entry["only_candidate_correct"] <= entry["n"]
    v2 = comparison["paired_v2"]
    assert v2["paired_question_count"] <= paired_count
    for entry in v2["metrics"].values():
        assert entry["n"] <= v2["paired_question_count"]


async def test_report_records_gold_filters_apart_from_retrieval_filters(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    documents = await _index_documents(app, client, auth_headers)
    questions = _questions(documents)
    answer_id = questions[0]["question_id"]
    gold = questions[0]["expected_filters"]
    production = _by_id(await _report(app, questions))[answer_id]
    oracle = _by_id(await _report(app, questions, protocol="legacy_oracle_filters"))[answer_id]
    # Gold is recorded as a label in both protocols ...
    assert production["gold_expected_filters"] == gold
    assert oracle["gold_expected_filters"] == gold
    # ... but reaches retrieval only under the oracle protocol.
    assert production["retrieval_filters"] == production["expected_filters"] == {}
    assert oracle["retrieval_filters"] == oracle["expected_filters"] == gold


async def test_a_changed_gold_filter_label_is_not_paired(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    # Case A: same text and evidence, different Gold filter label.
    documents = await _index_documents(app, client, auth_headers)
    questions = _questions(documents)
    answer_id = questions[0]["question_id"]
    baseline = await _report(app, questions)
    relabelled = deepcopy(questions)
    relabelled[0]["expected_filters"] = {"document_id": documents[1][0]}
    candidate = await _report(app, relabelled)
    assert _by_id(candidate)[answer_id]["gold_expected_filters"] == {"document_id": documents[1][0]}

    comparison = compare_reports(baseline, candidate, iterations=50)
    assert _excluded(comparison)["changed_question_ids"] == [answer_id]
    assert comparison["paired_question_count"] == 1
    _assert_paired_statistics_use_strict_pairs_only(comparison)


async def test_other_experiment_retrieval_filters_still_pair_the_same_item(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    # Case B: same Gold, different filters actually passed into retrieval.
    documents = await _index_documents(app, client, auth_headers)
    questions = _questions(documents)
    baseline = await _report(app, questions)
    filtered = await _report(app, questions, experiment_filters={"document_id": documents[1][0]})
    answer_id = questions[0]["question_id"]
    assert _by_id(filtered)[answer_id]["retrieval_filters"] == {"document_id": documents[1][0]}

    comparison = compare_reports(baseline, filtered, iterations=50)
    assert comparison["paired_question_count"] == 2
    assert _excluded(comparison)["changed_question_ids"] == []
    assert comparison["item_identity_version"] == 2
    _assert_paired_statistics_use_strict_pairs_only(comparison)


async def test_changed_expected_evidence_is_not_paired(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    # Case C: same text and Gold filters, different expected evidence.
    documents = await _index_documents(app, client, auth_headers)
    questions = _questions(documents)
    answer_id = questions[0]["question_id"]
    baseline = await _report(app, questions)
    reannotated = deepcopy(questions)
    reannotated[0]["expected_chunk_ids"] = [documents[1][1]]
    reannotated[0]["expected_document_ids"] = [documents[1][0]]
    candidate = await _report(app, reannotated)

    comparison = compare_reports(baseline, candidate, iterations=50)
    assert _excluded(comparison)["changed_question_ids"] == [answer_id]
    assert comparison["paired_question_count"] == 1
    _assert_paired_statistics_use_strict_pairs_only(comparison)


async def test_a_report_without_gold_filter_labels_is_unverifiable(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    # Case D: a report in the format written before gold_expected_filters
    # existed (the two fields added in item identity v2 removed from a real
    # report; its expected_filters are retrieval filters, not Gold).
    documents = await _index_documents(app, client, auth_headers)
    questions = _questions(documents)
    current = await _report(app, questions)
    historical = deepcopy(current)
    for question in historical["questions"]:
        del question["gold_expected_filters"]
        del question["retrieval_filters"]

    comparison = compare_reports(historical, current, iterations=50)
    excluded = _excluded(comparison)
    ids = sorted(question["question_id"] for question in questions)
    assert excluded["unverifiable_question_ids"] == ids
    assert excluded["unverifiable_reasons"] == {
        qid: "baseline report lacks gold_expected_filters" for qid in ids
    }
    assert comparison["paired_question_count"] == 0
    assert all(entry["n"] == 0 for entry in comparison["paired"].values())
    assert comparison["paired_v2"]["paired_question_count"] == 0


async def test_item_identity_does_not_depend_on_the_filter_protocol(
    app: FastAPI, client: httpx.AsyncClient, auth_headers: dict[str, str]
) -> None:
    # Case E: the same dataset under production and legacy_oracle_filters.
    # The items are the same; whether the runs are comparable experiments is
    # a separate question (EvaluationApplicationService.compare refuses
    # different protocols).
    documents = await _index_documents(app, client, auth_headers)
    questions = _questions(documents)
    production = await _report(app, questions)
    oracle = await _report(app, questions, protocol="legacy_oracle_filters")

    comparison = compare_reports(production, oracle, iterations=50)
    assert comparison["paired_question_count"] == 2
    assert _excluded(comparison)["changed_question_ids"] == []
    assert _excluded(comparison)["unverifiable_question_ids"] == []
    _assert_paired_statistics_use_strict_pairs_only(comparison)

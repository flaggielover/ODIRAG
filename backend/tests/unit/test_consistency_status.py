"""Final stabilization P2-04 (with P1-03): a partial check is not a consistent corpus.

``ConsistencyReport.consistent`` treated a comparison that was not run
(``None``) like one that found no difference, and the CLI exited 0 when, for
example, only the database and BM25 had been compared. "No contradiction
found in what was checked" was reported as "the three copies agree".
"""

from __future__ import annotations

import pytest

from app.corpus import EmbeddingSpec, VectorPointSummary, check_consistency
from app.corpus.consistency import exit_code_for
from app.corpus.manifest import ChunkEntry, CorpusManifest, content_sha256

SPEC = EmbeddingSpec(model="deterministic", version="v1", dimensions=8)


def _database() -> CorpusManifest:
    return CorpusManifest.build([ChunkEntry("c1", "d1", 1, content_sha256("甲"))], embedding=SPEC)


def _point(**overrides: object) -> VectorPointSummary:
    fields: dict[str, object] = {
        "point_id": "c1",
        "document_id": "d1",
        "document_version": 1,
        "content_sha256": content_sha256("甲"),
        "embedding_model": "deterministic",
        "embedding_version": "v1",
    }
    fields.update(overrides)
    return VectorPointSummary(**fields)  # type: ignore[arg-type]


def test_bm25_only_check_is_partial_not_consistent() -> None:
    database = _database()
    report = check_consistency(database, bm25=database, vector_points=None)
    assert not report.consistent
    assert report.status == "partial"
    assert report.as_dict()["status"] == "partial"
    assert report.as_dict()["consistent"] is False
    assert exit_code_for(report) == 3


def test_vectors_without_an_embedding_version_leave_the_check_partial() -> None:
    database = _database()
    report = check_consistency(
        database,
        bm25=database,
        vector_points=[_point(embedding_model=None, embedding_version=None)],
        expected_embedding=SPEC,
    )
    assert report.status == "partial"
    assert not report.consistent


def test_vectors_compared_without_an_expected_embedding_are_partial() -> None:
    database = _database()
    report = check_consistency(database, bm25=database, vector_points=[_point()])
    assert report.status == "partial"


def test_nothing_compared_is_unknown() -> None:
    report = check_consistency(_database(), bm25=None, vector_points=None)
    assert report.status == "unknown"
    assert not report.consistent
    assert exit_code_for(report) == 2


def test_any_difference_is_inconsistent_even_if_part_was_not_checked() -> None:
    database = _database()
    stale = CorpusManifest.build([ChunkEntry("c1", "d1", 1, content_sha256("乙"))])
    report = check_consistency(database, bm25=stale, vector_points=None)
    assert report.status == "inconsistent"
    assert exit_code_for(report) == 1
    assert exit_code_for(report, allow_partial=True) == 1


def test_all_three_compared_and_equal_is_consistent() -> None:
    database = _database()
    report = check_consistency(
        database, bm25=database, vector_points=[_point()], expected_embedding=SPEC
    )
    assert report.status == "consistent"
    assert report.consistent
    assert exit_code_for(report) == 0


def test_partial_can_be_accepted_explicitly() -> None:
    database = _database()
    report = check_consistency(database, bm25=database, vector_points=None)
    assert exit_code_for(report, allow_partial=True) == 0
    assert report.status == "partial"  # accepting it does not relabel it


# P2-04-R: model and version are separate facts about a point. A known
# conflict in either makes the corpus inconsistent, even when the other one is
# missing; a missing one without a conflict leaves the check partial; only
# both verified is consistent. --allow-partial never accepts a known conflict.
MATRIX = [
    # (embedding_model, embedding_version, expected status)
    ("deterministic", "v1", "consistent"),
    ("other-model", "v1", "inconsistent"),
    ("deterministic", "v2", "inconsistent"),
    ("other-model", None, "inconsistent"),
    (None, "v2", "inconsistent"),
    (None, "v1", "partial"),
    ("deterministic", None, "partial"),
    (None, None, "partial"),
]


@pytest.mark.parametrize(("model", "version", "expected"), MATRIX)
def test_embedding_model_and_version_are_checked_separately(
    model: str | None, version: str | None, expected: str
) -> None:
    database = _database()
    report = check_consistency(
        database,
        bm25=database,
        vector_points=[_point(embedding_model=model, embedding_version=version)],
        expected_embedding=SPEC,
    )
    assert report.status == expected, report.as_dict()
    assert report.consistent is (expected == "consistent")
    payload = report.as_dict()
    assert payload["status"] == expected
    assert payload["vector_points_with_other_embedding"] == int(expected == "inconsistent")
    assert payload["vector_points_without_embedding_model"] == int(model is None)
    assert payload["vector_points_without_embedding_version"] == int(version is None)
    assert exit_code_for(report) == {"consistent": 0, "inconsistent": 1, "partial": 3}[expected]
    allowed = exit_code_for(report, allow_partial=True)
    assert allowed == (1 if expected == "inconsistent" else 0)


def test_one_conflicting_point_among_mixed_points_makes_the_corpus_inconsistent() -> None:
    database = CorpusManifest.build(
        [ChunkEntry(f"c{i}", "d1", 1, content_sha256(f"甲{i}")) for i in range(5)],
        embedding=SPEC,
    )
    points = [
        _point(point_id=f"c{i}", content_sha256=content_sha256(f"甲{i}"), **fields)
        for i, fields in enumerate(
            [
                {},
                {"embedding_model": None},
                {"embedding_version": None},
                {"embedding_model": None, "embedding_version": None},
                {"embedding_model": "other-model", "embedding_version": None},
            ]
        )
    ]
    report = check_consistency(
        database, bm25=database, vector_points=points, expected_embedding=SPEC
    )
    assert report.status == "inconsistent"
    assert report.vector_points_with_other_embedding == 1
    assert report.vector_points_without_embedding_model == 2
    assert report.vector_points_without_embedding_version == 3
    assert exit_code_for(report, allow_partial=True) == 1

    four = CorpusManifest.build(
        [ChunkEntry(f"c{i}", "d1", 1, content_sha256(f"甲{i}")) for i in range(4)],
        embedding=SPEC,
    )
    without_conflict = check_consistency(
        four, bm25=four, vector_points=points[:4], expected_embedding=SPEC
    )
    assert without_conflict.status == "partial"
    assert exit_code_for(without_conflict) == 3

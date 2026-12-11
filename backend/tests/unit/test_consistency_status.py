"""Final stabilization P2-04 (with P1-03): a partial check is not a consistent corpus.

``ConsistencyReport.consistent`` treated a comparison that was not run
(``None``) like one that found no difference, and the CLI exited 0 when, for
example, only the database and BM25 had been compared. "No contradiction
found in what was checked" was reported as "the three copies agree".
"""

from __future__ import annotations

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

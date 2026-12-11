"""Static HTML evaluation report: escaping, no active content, metric rendering."""

from __future__ import annotations

from app.evaluation.html_report import render

REPORT = {
    "run_name": "local <run>",
    "started_at": "2026-12-11T00:00:00+00:00",
    "finished_at": "2026-12-11T00:01:00+00:00",
    "metadata": {"protocol": "production", "dataset_version": "abc", "secret_like": "x"},
    "aggregate": {"chunk_hit_rate": 0.5, "question_count": 2},
    "confidence_intervals": {"chunk_hit_rate": {"successes": 1, "n": 2, "low": 0.09, "high": 0.91}},
    "outcome_breakdown": {"answered": 1, "refused": {"evidence_gate": 1}},
    "metrics_v2": {
        "metric_spec_version": "2.0.0",
        "metrics": {
            "final.chunk.recall@5": {
                "mean": 0.75,
                "n": 2,
                "undefined": {},
                "diagnostic_only": False,
            },
            "fusion.chunk.recall@20": {
                "mean": None,
                "n": 0,
                "undefined": {"k_beyond_stage_depth": 2},
                "diagnostic_only": False,
            },
            "diagnostic.answer_point_substring_coverage": {
                "mean": 1.5,
                "n": 1,
                "undefined": {},
                "diagnostic_only": True,
            },
        },
        "refusal_confusion": {"refused_should_refuse": 1},
    },
    "questions": [
        {
            "question_id": "q1",
            "question": '<img src=x onerror="alert(1)">',
            "category": "c",
            "outcome": "answered",
            "should_refuse": False,
            "refused": False,
            "latency_ms": 12.5,
            "error_stage": None,
        }
    ],
    "measurement_notes": ["note <b>"],
}


def test_report_is_escaped_and_has_no_active_content() -> None:
    page = render(REPORT)
    assert "<img" not in page and "&lt;img src=x" in page
    assert "<script" not in page.lower() and "local &lt;run&gt;" in page
    assert "default-src 'none'" in page
    assert "http://" not in page and "https://" not in page
    assert "secret_like" not in page  # only identity fields are shown


def test_metrics_render_with_undefined_reasons_and_bounded_bars() -> None:
    page = render(REPORT)
    assert "final.chunk.recall@5" in page and "0.7500" in page
    assert "k_beyond_stage_depth" in page
    assert "(diagnostic)" in page
    # Bars only for values in [0, 1]: recall 0.75 and the interval 0.5, not 1.5.
    assert page.count("<svg") == 2
    assert 'aria-label="0.750"' in page and 'aria-label="0.500"' in page


def test_empty_report_still_renders() -> None:
    page = render({})
    assert page.startswith("<!DOCTYPE html>")
    assert "no metric spec 2 data" in page

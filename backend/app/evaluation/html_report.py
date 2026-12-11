"""Self-contained HTML view of an evaluation report (``evaluation.json``).

No scripts, no external resources, every value escaped: the file can be
opened locally or attached to a review without a server. Bars are inline SVG
and only drawn for metrics whose values lie in [0, 1].
"""

from __future__ import annotations

import html
import json
from collections.abc import Mapping, Sequence
from typing import Any

_STYLE = """
body{font:14px/1.5 system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
margin:2rem;color:#1f2328;max-width:1200px}
h1{font-size:1.4rem}h2{font-size:1.1rem;margin-top:2rem;border-bottom:1px solid #d0d7de}
table{border-collapse:collapse;margin:.5rem 0;width:100%}
th,td{border:1px solid #d0d7de;padding:.25rem .5rem;text-align:left;vertical-align:top}
th{background:#f6f8fa}td.num{text-align:right;font-variant-numeric:tabular-nums}
.note{color:#59636e}.diag{color:#9a6700}.bar{width:160px}
"""
_KEY_METADATA = (
    "protocol",
    "dataset_version",
    "corpus_version",
    "code_version",
    "pipeline_fingerprint",
    "metric_spec_version",
)
_DATASET_LABEL = (
    "Results on synthetic, legacy or LLM-generated items are not independent evaluation."
)


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _number(value: object) -> str:
    if isinstance(value, bool) or value is None:
        return _e(value)
    if isinstance(value, float):
        return f"{value:.4f}"
    return _e(value)


def _bar(value: object) -> str:
    if not isinstance(value, int | float) or isinstance(value, bool) or not 0 <= value <= 1:
        return ""
    width = round(float(value) * 150, 1)
    return (
        '<svg class="bar" width="160" height="12" role="img" aria-label="'
        f'{float(value):.3f}"><rect width="150" height="12" fill="#eaeef2"/>'
        f'<rect width="{width}" height="12" fill="#0969da"/></svg>'
    )


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    head = "".join(f"<th>{_e(header)}</th>" for header in headers)
    body = "".join("<tr>" + "".join(row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _key_values(mapping: Mapping[str, Any]) -> str:
    rows = [
        [f"<th>{_e(key)}</th>", f'<td class="num">{_number(value)}</td>']
        for key, value in mapping.items()
        if not isinstance(value, Mapping | list)
    ]
    return _table(["field", "value"], rows) if rows else '<p class="note">none</p>'


def render(report: Mapping[str, Any]) -> str:
    metadata = report.get("metadata") or {}
    metrics_v2 = report.get("metrics_v2") or {}
    sections = [
        f"<h1>Evaluation: {_e(report.get('run_name'))}</h1>",
        f'<p class="note">{_e(report.get("started_at"))} → {_e(report.get("finished_at"))}. '
        f"{_e(_DATASET_LABEL)}</p>",
        "<h2>Run identity</h2>",
        _key_values(
            {key: metadata.get(key) for key in _KEY_METADATA if metadata.get(key) is not None}
            | {"metric_spec_version": metrics_v2.get("metric_spec_version")}
        ),
        "<h2>Metric spec 2 (stage- and level-aware)</h2>",
        _metrics_v2(metrics_v2),
        "<h2>Refusal confusion</h2>",
        _key_values(metrics_v2.get("refusal_confusion") or {}),
        "<h2>Confidence intervals (Wilson 95%, item-level)</h2>",
        _intervals(report.get("confidence_intervals") or {}),
        "<h2>Legacy aggregate (metric spec 1)</h2>",
        _key_values(report.get("aggregate") or {}),
        "<h2>Outcomes</h2>",
        _key_values(_flatten(report.get("outcome_breakdown") or {})),
        "<h2>Questions</h2>",
        _questions(report.get("questions") or []),
        "<h2>Measurement notes</h2>",
        "<ul>"
        + "".join(f"<li>{_e(n)}</li>" for n in report.get("measurement_notes") or [])
        + "</ul>",
    ]
    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'\">"
        f"<title>{_e(report.get('run_name'))}</title><style>{_STYLE}</style></head><body>"
        + "".join(sections)
        + "</body></html>\n"
    )


def _metrics_v2(metrics_v2: Mapping[str, Any]) -> str:
    metrics = metrics_v2.get("metrics") or {}
    rows = []
    for name, entry in sorted(metrics.items()):
        undefined = entry.get("undefined") or {}
        diagnostic = entry.get("diagnostic_only")
        rows.append(
            [
                f'<td class="{"diag" if diagnostic else ""}">{_e(name)}'
                + (" (diagnostic)" if diagnostic else "")
                + "</td>",
                f'<td class="num">{_number(entry.get("mean"))}</td>',
                f"<td>{_bar(entry.get('mean'))}</td>",
                f'<td class="num">{_e(entry.get("n"))}</td>',
                f"<td>{_e(json.dumps(undefined, ensure_ascii=False) if undefined else '')}</td>",
            ]
        )
    if not rows:
        return '<p class="note">no metric spec 2 data in this report</p>'
    return _table(["metric", "mean", "", "n (defined)", "undefined (reason: count)"], rows)


def _intervals(intervals: Mapping[str, Any]) -> str:
    rows = []
    for name, entry in sorted(intervals.items()):
        if not isinstance(entry, Mapping):
            continue
        rows.append(
            [
                f"<td>{_e(name)}</td>",
                f'<td class="num">{_number(_interval_value(entry))}</td>',
                f"<td>{_bar(_interval_value(entry))}</td>",
                f'<td class="num">{_number(entry.get("low"))}</td>',
                f'<td class="num">{_number(entry.get("high"))}</td>',
                f'<td class="num">{_e(entry.get("n"))}</td>',
            ]
        )
    headers = ["metric", "value", "", "low", "high", "n"]
    return _table(headers, rows) if rows else "<p>none</p>"


def _interval_value(entry: Mapping[str, Any]) -> float | None:
    successes, n = entry.get("successes"), entry.get("n")
    if isinstance(successes, int) and isinstance(n, int) and n > 0:
        return successes / n
    return None


def _flatten(mapping: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in mapping.items():
        name = f"{prefix}{key}"
        if isinstance(value, Mapping):
            flat.update(_flatten(value, f"{name}."))
        else:
            flat[name] = value
    return flat


def _questions(questions: Sequence[Mapping[str, Any]]) -> str:
    rows = [
        [
            f"<td>{_e(q.get('question_id'))}</td>",
            f"<td>{_e(q.get('question'))}</td>",
            f"<td>{_e(q.get('category'))}</td>",
            f"<td>{_e(q.get('outcome'))}</td>",
            f"<td>{_e(q.get('should_refuse'))} / {_e(q.get('refused'))}</td>",
            f'<td class="num">{_number(q.get("latency_ms"))}</td>',
            f"<td>{_e(q.get('error_stage'))}</td>",
        ]
        for q in questions
    ]
    headers = ["id", "question", "category", "outcome", "should refuse / refused", "ms", "error"]
    return _table(headers, rows)

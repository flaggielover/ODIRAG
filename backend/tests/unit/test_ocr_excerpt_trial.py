"""Public synthetic pages only. No OCR engine, user documents or release actions."""

import importlib
import json
import sys
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts" / "eval"


def load():
    sys.path.insert(0, str(SCRIPTS))
    try:
        return importlib.import_module("ocr_excerpt_trial"), importlib.import_module(
            "ocr_page_contract"
        )
    finally:
        sys.path.pop(0)


def digest(text):
    return sha256(text.encode()).hexdigest()


def bundle(tool, states=("native", "ocr", "unread"), page=1, trial=True, intent="quote"):
    pages = []
    for n, state in enumerate(states, 1):
        body = f"签发记录。核对第{n}项。原文结束。" if state in ("native", "ocr") else ""
        quality = (0.95, 0.85, True) if state == "ocr" else (None, None, None)
        pages.append(tool.Page(n, state, body, *quality))
    report = tool.Report(digest("file"), digest("dispatch"), digest("version"), tuple(pages))
    pin = tool.fingerprint(report)
    source = tool.Source(report.original, report.job, len(pages), True, True, pin)
    trust = tool.Trust(pin, pin, pin, True, True)
    request = tool.Request(page, intent, trial, True)
    quote = tool.Quote(pin, page, 5, f"核对第{page}项。")
    return source, report, trust, request, quote


def simulate(tool, case):
    source, report, trust, request, quote = bundle(
        tool, case["slots"], case["page"], case["mode"] == "trial", case["query"]
    )
    gate = case["gate"]
    pages = report.pages
    if gate == "read-error":
        trust = None
    elif gate == "lost-slot":
        report = replace(report, pages=pages[:-1])
    elif gate == "extra-slot":
        report = replace(report, pages=(*pages, pages[0]))
    elif gate == "swapped":
        report = replace(report, pages=(pages[1], pages[0], *pages[2:]))
    elif gate == "container":
        source = replace(source, intact=False)
    elif gate == "limit":
        source = replace(source, within_budget=False)
    elif gate == "page-text-mismatch":
        report = replace(report, pages=(replace(pages[0], text="已替换"), *pages[1:]))
    elif gate in ("legacy", "no-provenance"):
        trust = replace(trust, active="")
    elif gate == "stale-bm25":
        trust = replace(trust, lexical=digest("old"))
    elif gate == "stale-vector":
        trust = replace(trust, vector=digest("old"))
    elif gate == "withdrawn":
        trust = replace(trust, authorized=False)
    elif gate in ("manifest-changed", "replaced"):
        trust = replace(trust, active=digest("new"))
    elif gate == "unbound":
        quote = replace(quote, text="未绑定")
    elif gate == "conflict":
        trust = replace(trust, evidence_ok=False)
    else:
        assert gate == "current"
    return tool.decide(source, report, trust, request, quote)


def observations():
    tool, checker = load()
    raw = checker.MATRIX.read_bytes()
    assert sha256(raw).hexdigest() == checker.DIGEST
    for line in raw.splitlines():
        row = json.loads(line)
        # The decision never sees expected fields or case identifiers.
        case = {k: row[k] for k in ("slots", "gate", "query", "page", "mode")}
        result = simulate(tool, case)
        yield {"id": row["id"], **asdict(result.audit)}


def test_frozen_v1_decisions(tmp_path):
    _, checker = load()
    path = tmp_path / "observed"
    path.write_text("".join(json.dumps(x) + "\n" for x in observations()))
    assert checker.compare(path) == []


def test_visible_warning_and_exact_binding():
    tool, _ = load()
    args = bundle(tool, ("unread", "native", "blank", "low-word"), 2)
    result = tool.decide(*args)
    assert result.audit.decision == "excerpt"
    assert result.visible.missing == (1, 4)
    assert result.visible.citation == args[-1]
    assert "第1、4页未核实" in result.visible.text
    assert "核对第2项。" in result.visible.text and "不能确认现行" in result.visible.text
    assert "原文结束" not in result.visible.text
    assert not result.release_authorized


@pytest.mark.parametrize(
    "fault",
    [
        "active",
        "vector",
        "lexical",
        "authorized",
        "read",
        "page",
        "offset",
        "bool-offset",
        "bad-quote",
        "blank",
        "page-swap",
        "trial",
        "unknown",
        "intent",
        "no-warning",
        "conflict",
        "old-quote",
        "wrong-job",
        "original",
        "lost",
        "container",
        "over-budget",
        "version",
        "extra",
        "changed",
        "boolean",
        "blank-text",
        "hidden-text",
        "quality",
        "nonfinite",
        "floor",
        "precision",
        "blank-proof",
        "mismatched-page",
        "split",
        "inverted",
        "receipt",
        "unicode",
    ],
)
def test_must_not_disclose_untrusted_content(fault):
    tool, _ = load()
    src, report, trust, request, citation = bundle(tool)
    first, ocr, missing = report.pages
    if fault in ("active", "vector", "lexical"):
        trust = replace(trust, **{fault: digest("old")})
    elif fault == "authorized":
        trust = replace(trust, authorized=1)
    elif fault == "read":
        trust = None
    elif fault == "page":
        request = replace(request, page=True)
    elif fault == "offset":
        citation = replace(citation, start=-1)
    elif fault == "bool-offset":
        citation = replace(citation, start=True)
    elif fault == "bad-quote":
        citation = replace(citation, text="未验证原文")
    elif fault == "blank":
        citation = replace(citation, text=" ")
    elif fault == "page-swap":
        citation = replace(citation, page=2)
    elif fault == "trial":
        request = replace(request, trial=1)
    elif fault == "unknown":
        request = replace(request, intent="unknown")
    elif fault == "intent":
        request = replace(request, intent="amount")
    elif fault == "no-warning":
        request = replace(request, can_warn=False)
    elif fault == "conflict":
        trust = replace(trust, evidence_ok=False)
    elif fault == "old-quote":
        citation = replace(citation, snapshot=digest("other"))
    elif fault == "unicode":
        report = replace(report, pages=(first, replace(ocr, text=chr(0xD800)), missing))
    elif fault == "receipt":
        src = replace(src, receipt=digest("other"))
    elif fault == "wrong-job":
        src = replace(src, job=digest("other"))
    elif fault == "original":
        src = replace(src, original=digest("other"))
    elif fault == "lost":
        report = replace(report, pages=(first, ocr))
    elif fault == "container":
        src = replace(src, intact=False)
    elif fault == "over-budget":
        src = replace(src, within_budget=False)
    elif fault == "version":
        report = replace(report, version="")
    elif fault == "extra":
        report = replace(report, pages=(*report.pages, first))
    elif fault == "changed":
        report = replace(report, pages=(first, replace(ocr, text="different"), missing))
    else:
        if fault == "boolean":
            first = replace(first, number=True)
        elif fault == "split":
            first = replace(first, text=first.text + "\f")
        elif fault == "inverted":
            ocr = replace(ocr, word=0.99)
        elif fault == "blank-text":
            first = replace(first, text=" ")
        elif fault == "hidden-text":
            missing = replace(missing, text="不可泄露")
        elif fault == "quality":
            ocr = replace(ocr, mean=0.84999)
        elif fault == "nonfinite":
            ocr = replace(ocr, word=float("nan"))
        elif fault == "floor":
            ocr = replace(ocr, word=0.84)
        elif fault == "precision":
            ocr = replace(ocr, fields_checked=1)
        elif fault == "blank-proof":
            missing = replace(missing, state="unsupported")
        elif fault == "mismatched-page":
            first = replace(first, number=2)
        else:
            raise AssertionError(fault)
        report = replace(report, pages=(first, ocr, missing))
        if fault != "nonfinite":
            stamp = tool.fingerprint(report)
            src = replace(src, receipt=stamp)
            trust = replace(trust, active=stamp, vector=stamp, lexical=stamp)
            citation = replace(citation, snapshot=stamp)
    result = tool.decide(src, report, trust, request, citation)
    assert result.audit.decision in ("abort", "refuse")
    assert not result.visible.citation and not result.audit.cited
    assert not result.release_authorized and "核对" not in result.visible.text
    if fault in (
        "active",
        "lexical",
        "vector",
        "read",
        "authorized",
        "old-quote",
        "wrong-job",
        "original",
        "lost",
        "changed",
        "container",
        "over-budget",
    ):
        assert not result.visible.missing and "第" not in result.visible.text


def test_repair_requires_both_indexes_and_fresh_quote():
    tool, _ = load()
    old = bundle(tool)
    source, report, trust, request, fresh = bundle(tool, ("native", "ocr", "native"))
    assert old[-1].text == fresh.text
    for lexical, vector, citation in (
        (old[2].lexical, old[2].vector, old[-1]),
        (trust.lexical, old[2].vector, fresh),
        (old[2].lexical, trust.vector, fresh),
        (trust.lexical, trust.vector, old[-1]),
    ):
        current = replace(trust, lexical=lexical, vector=vector)
        result = tool.decide(source, report, current, request, citation)
        assert result.audit.status == "complete"
        assert result.audit.decision == "refuse"
        assert not result.visible.citation and not result.visible.missing
    recovered = tool.decide(source, report, trust, request, fresh)
    assert recovered.audit.decision == "normal"
    assert recovered.visible.citation == fresh
    assert not recovered.release_authorized


if __name__ == "__main__":
    for observation in observations():
        print(json.dumps(observation))

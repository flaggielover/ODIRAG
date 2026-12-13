from lib import INK, INK_2, MUTED, SMALL, STATUS, Diagram, wrap

META = {
    "id": "fig16",
    "number": 16,
    "title": "Refusal and uncertainty handling",
    "caption": (
        "Every request ends in exactly one outcome. A refusal is a typed result with reason codes, "
        "errors fall into a small non-sensitive set, and answers still carry uncertainty signals."
    ),
    "sources": ["backend/app/rag/outcome.py", "backend/app/services/chat.py",
                "backend/app/rag/grounding.py", "backend/app/metrics.py"],
}


def _column(d: Diagram, x: float, y: float, w: float, title: str, sub: str, kind: str,
            rows: list[tuple[str, str]], h: float) -> None:
    st = STATUS[kind] if kind in STATUS else None
    stroke = st["stroke"] if st else "#D0D5DD"
    fill = st["fill"] if st else "#F7F8FA"
    tcol = st["text"] if st else INK
    d.rect(x, y, w, h, fill="#fff", stroke=stroke, r=10,
           dash=None if kind in ("live", "default") else "4.5 3")
    d.rect(x, y, w, 46, fill=fill, stroke="none", r=10)
    d.rect(x, y + 36, w, 10, fill=fill, stroke="none", r=0)
    d.line(x, y + 46, x + w, y + 46, color=stroke, sw=1)
    d.text(x + 14, y + 22, title, 13, 700, tcol)
    d.text(x + 14, y + 37, sub, SMALL, 500, INK_2)
    yy = y + 66
    for code, desc in rows:
        d.text(x + 14, yy, code, 9.2, 500, INK, mono=True)
        yy += 13
        for ln in wrap(desc, SMALL, w - 28):
            d.text(x + 14, yy, ln, SMALL, 400, MUTED)
            yy += 12.5
        yy += 7


def build() -> Diagram:
    d = Diagram(height=520)
    d.text(14, 18, "STAGE STATUS", SMALL, 600, MUTED, spacing=0.6)
    d.chips(110, 6, 400, [("ok", "live"), ("degraded", "off"), ("skipped", "default"),
                          ("refused", "off"), ("error", "default")], size=9.2, h=20)
    d.text(746, 18, "one terminal outcome per request", SMALL, 500, MUTED, "end")
    y, h = 40, 300
    _column(d, 14, y, 236, "Answered", "grounded answer with citations", "live", [
        ("degraded: rerank", "Reranker failed open; fused order used, warning kept in the trace."),
        ("rerank_provider_disabled", "No reranker configured; stage recorded as skipped."),
        ("newer_policy_available", "An older version of the same document was dropped from the "
                                   "citations."),
        ("index consistency warning", "A vector hit disagrees with the BM25 snapshot; results are "
                                      "unchanged, drift is visible."),
        ("evidence confidence", "Minimum per-aspect coverage, stored with the decision."),
    ], h)
    _column(d, 262, y, 236, "Refused", "typed refusal, no guessing", "off", [
        ("retrieval_empty", "Nothing was retrieved."),
        ("insufficient_evidence", "An aspect is not covered, no official source, the question "
                                  "is not covered, or sources conflict."),
        ("model_refusal", "The LLM declined to answer."),
        ("citation_error", "A cited ID is unknown or missing."),
        ("unsafe_output", "Unsafe links, HTML or an injected instruction in the output."),
        ("answer_validation_rejected", "Answer not supported by its cited evidence."),
    ], h)
    _column(d, 510, y, 236, "Error", "runtime exception, classified", "default", [
        ("runtime_exception", "Recorded at the stage that failed, with the error type."),
        ("error categories", "timeout · transport · http_4xx · http_5xx · invalid_response · "
                             "missing_credentials · provider_error · cancelled · unexpected"),
        ("no partial answer", "The user sees an error, never a half-validated answer."),
    ], h)
    by = y + h + 16
    d.rect(14, by, 732, 52, fill="#F7F8FA", stroke="#E4E7EC", r=8)
    d.text(28, by + 21, "Refusal message (translated): “The question cannot be answered reliably "
           "from the currently verified evidence. Reason: <codes>.”", SMALL + 0.3, 500, INK)
    d.text(28, by + 38, "Every outcome is persisted with its terminal stage, a bounded reason "
           "(≤ 128 characters) and its failure category.", SMALL, 400, INK_2)
    d.height = by + 64
    return d

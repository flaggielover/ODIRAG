from lib import ACCENT, INK_2, MUTED, SMALL, STATUS, Diagram

META = {
    "id": "fig06",
    "number": 6,
    "title": "End-to-end flow from question to answer",
    "caption": (
        "Each stage passes evidence forward or ends the request with a typed outcome; names are the "
        "enums in rag/outcome.py. In the default extractive mode the three LLM-only checks are "
        "recorded as skipped."
    ),
    "sources": ["backend/app/services/chat.py", "backend/app/rag/outcome.py",
                "backend/app/rag/evidence.py", "backend/app/rag/grounding.py",
                "backend/app/rag/output_safety.py", "backend/app/router/query_router.py"],
}

STEPS = [
    ("q", "Question", "", "default", None),
    ("router", "Query router", "sql · rag · sql+rag", "core", None),
    ("ret", "Hybrid retrieval", "BM25 20 + vector 20 → RRF (k = 60)", "core", None),
    ("rr", "Rerank", "top 8 → final 5 · fails open with a warning", "core", None),
    ("gate", "Evidence sufficiency gate", "confidence · hit contribution · overlap",
     "core", "retrieval_empty · insufficient_evidence"),
    ("grd", "Grounding checks", "official source · coverage · conflict · superseded",
     "core", "insufficient_evidence"),
    ("gen", "Generation", "extractive (default) or LLM provider", "core",
     "model_refusal · generation_error"),
    ("cit", "Citation validation", "cited IDs must be in the selected evidence", "core", "citation_error"),
    ("safe", "Output safety", "links · images · HTML · schemes", "core", "unsafe_output"),
    ("val", "Answer validation", "production lexical verifier", "core",
     "answer_validation_rejected"),
    ("ans", "Grounded answer", "citations rebuilt from stored chunk records", "live", None),
]


def build() -> Diagram:
    d = Diagram(height=700)
    mx, mw = 196, 268
    y = 10
    step = 52
    for i, (bid, lab, sub, kind, fail) in enumerate(STEPS):
        h = 40 if sub else 34
        d.box(bid, mx, y, mw, h, lab, sub, kind=kind,
              tag="LLM mode only" if bid in ("cit", "safe", "val") else None)
        if i:
            prev = d.boxes[STEPS[i - 1][0]]
            d.path([(mx + mw / 2, prev.y + prev.h), (mx + mw / 2, y)], color=INK_2)
        if fail:
            fx = 500
            b = d.boxes[bid]
            st = STATUS["off"]
            d.rect(fx, b.cy - 13, 246, 26, fill=st["fill"], stroke=st["stroke"], r=6, dash="4.5 3")
            d.text(fx + 10, b.cy + 3.4, fail, 9.4, 500, st["text"], mono=True)
            from lib import Box
            d.boxes[bid + "_f"] = Box(bid + "_f", fx, b.cy - 13, 246, 26)
            d.path([(mx + mw, b.cy), (fx, b.cy)], color=STATUS["off"]["stroke"],
                   dash="4.5 3", label="refuse", label_at=((mx + mw + fx) / 2, b.cy - 9),
                   label_color=STATUS["off"]["text"])
        y += step
    # SQL branch on the left
    r = d.boxes["router"]
    d.box("sql", 14, r.y + 52, 160, 52, "Safe SQL template", "count of approved docs; no model SQL")
    d.path([(mx, r.cy), (94, r.cy), (94, r.y + 52)], color=INK_2, label="sql",
           label_at=(140, r.cy))
    d.text(mx + mw / 2 + 8, r.y + r.h + 9.5, "rag · sql+rag", SMALL, 500, MUTED)

    # persistence
    last = d.boxes["ans"]
    py = last.y + last.h + 34
    d.box("tr", 14, py, 732, 46, "Persist query trace",
          "route · filters · stage timings · candidates · evidence · prompt snapshot · "
          "citations · outcome · failure category", kind="store")
    d.path([(mx + mw / 2, last.y + last.h), (mx + mw / 2, py)], color=INK_2)
    d.path([(94, d.boxes["sql"].y + 52), (94, py)], color=INK_2)
    # refusal collector
    fails = [d.boxes[s[0] + "_f"] for s in STEPS if s[4]]
    cx = 746 - 8
    d.path([(fails[-1].x + fails[-1].w / 2, fails[-1].y + 26), (fails[-1].x + fails[-1].w / 2, py)],
           color=STATUS["off"]["stroke"], dash="4.5 3")
    for f in fails[:-1]:
        d.line(f.x + f.w / 2, f.y + 26, f.x + f.w / 2, f.y + 26 + (step - 26),
               color=STATUS["off"]["stroke"], dash="4.5 3", sw=1.25)
    d.height = py + 46 + 36
    d.legend(14, py + 64, [("core", "Default path"), ("live", "Answered"),
                           ("store", "Persistence"), ("dashed", "Typed refusal")])
    _ = (ACCENT, MUTED, cx)
    return d

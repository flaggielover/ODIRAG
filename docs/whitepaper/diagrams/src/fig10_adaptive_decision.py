from lib import INK, INK_2, MUTED, SMALL, STATUS, Diagram, wrap

META = {
    "id": "fig10",
    "number": 10,
    "title": "Adaptive retrieval decision flow (Research Preview, off by default)",
    "caption": (
        "Research Preview, not called by the chat service. Every behaviour has its own flag, all off "
        "by default; with all flags off the controller is a single budgeted top-5 search. Values are "
        "the AdaptiveRetrievalConfig defaults."
    ),
    "sources": ["backend/app/retrieval/adaptive/controller.py",
                "backend/app/retrieval/adaptive/profile.py",
                "backend/app/retrieval/adaptive/planning.py",
                "backend/app/retrieval/adaptive/sufficiency.py",
                "backend/app/retrieval/adaptive/assembly.py",
                "docs/research/phase4/ADAPTIVE_RETRIEVAL_RESEARCH.md"],
}

STEPS = [
    ("Profile the query", "intents · complexity · identifiers · question count", None,
     "Always runs. Intents: fact_lookup, comparison, temporal, condition, enumeration, subject, "
     "exception, multi_part.", ""),
    ("Decompose", "original query always first", "decomposition",
     "Complex or multi-question queries split into at most 4 sub-queries.",
     "Single query."),
    ("Add query variants", "keyword form, one synonym swap", "multi_query",
     "Up to 2 variants per sub-query.", "No variants."),
    ("Weight channels", "lexical vs semantic", "adaptive_weights",
     "Identifiers present: lexical +0.5. Long query (20+ chars): lexical −0.25.",
     "Equal weights."),
    ("Budgeted search", "weighted RRF · 20 per channel", None,
     "Always runs. Every backend call is charged to the budget (Figure 12).", ""),
    ("Check sufficiency", "term coverage of the top 3 hits", "iterative",
     "Coverage below 0.6: one gap query per insufficient sub-query; at most 2 rounds.",
     "One round."),
    ("Choose k", "dynamic result size", "dynamic_top_k",
     "5 + 2 per extra sub-query; +2 comparison or enumeration; −2 simple lookup; "
     "clamped to 3–10.", "k = 5."),
    ("Assemble", "round-robin across sub-queries", "diversity",
     "MMR with diversity 0.3 and at most 2 chunks per document.", "Top k of the pool."),
    ("Result + trace", "hits · sufficiency · termination record", None,
     "Always recorded: sub-queries, weights, rounds, calls, stop reason, degraded flag.", ""),
]


def build() -> Diagram:
    off = STATUS["off"]
    d = Diagram(height=600)
    d.pill(14, 8, "Research Preview · off by default", kind="off")
    d.text(14 + 190, 20, "Not wired into ChatService", SMALL, 500, MUTED)
    hy = 44
    d.text(64, hy, "STEP", SMALL, 600, MUTED, spacing=0.7)
    d.text(352, hy, "FLAG", SMALL, 600, MUTED, spacing=0.7)
    d.text(480, hy, "WHEN ON  /  WHEN OFF", SMALL, 600, MUTED, spacing=0.7)
    d.line(14, hy + 8, 746, hy + 8)
    y = hy + 18
    prev = None
    for i, (lab, sub, flag, on, offtxt) in enumerate(STEPS, start=1):
        on_lines = wrap(on, 9.5, 262)
        off_lines = wrap(offtxt, 9.5, 262) if offtxt else []
        h = max(44, 12 + 13 * (len(on_lines) + len(off_lines)) + 6)
        d.raw(f'<circle cx="34" cy="{y + h / 2:.1f}" r="10" fill="#fff" stroke="#D0D5DD"/>')
        d.text(34, y + h / 2 + 3.6, str(i), 10, 600, INK_2, "middle")
        bid = f"s{i}"
        d.box(bid, 56, y, 274, h, lab, sub, kind="core" if flag is None else "default",
              align="left")
        if prev:
            d.connect(prev, "b", bid, "t", fa=0.12, fb=0.12)
        prev = bid
        if flag:
            d.chips(346, y + h / 2 - 10, 124, [(flag, "off")], size=9, h=20)
        else:
            d.text(352, y + h / 2 + 3.5, "always", SMALL, 500, MUTED)
        ty = y + h / 2 - 13 * (len(on_lines) + len(off_lines)) / 2 + 9.5
        for ln in on_lines:
            d.text(480, ty, ln, 9.5, 400, INK)
            ty += 13
        for ln in off_lines:
            d.text(480, ty, ln, 9.5, 400, off["text"])
            ty += 13
        y += h + 12
    d.height = y + 30
    d.legend(14, y + 4, [("core", "Always runs"), ("default", "Flag-controlled step"),
                         ("off", "Flag (default off)")])
    d.text(746, y + 12.8, "Off-state behaviour shown in amber", SMALL, 500, off["text"], "end")
    return d

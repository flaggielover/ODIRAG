from lib import ACCENT, INK, INK_2, MUTED, SMALL, STATUS, Diagram, wrap

META = {
    "id": "fig26",
    "number": 26,
    "title": "Benchmark V2: leakage-free splits and quality checks",
    "caption": (
        "Items linked by a shared document, chunk, family, template or near-duplicate question form "
        "one component that goes to a single split; non-independent items never enter test. The "
        "example is illustrative and synthetic."
    ),
    "sources": ["backend/app/benchmark/splits.py", "backend/app/benchmark/schema.py",
                "backend/app/benchmark/checks.py", "backend/app/benchmark/shortcut.py"],
}

STEPS = [
    ("items", "Benchmark items", "question · expected behaviour · evidence spans · provenance"),
    ("link", "Link items", "union-find over every shared dependency"),
    ("comp", "Leakage components", "connected groups of linked items"),
    ("assign", "Assign components", "each component goes whole to one split: train 60% · dev 20% · test 20% by default"),
]


def _node(d: Diagram, x: float, y: float, s: str, tag: str | None = None) -> tuple[float, float]:
    d.rect(x, y, 44, 24, fill="#FFFFFF", stroke="#98A2B3", r=12)
    d.text(x + 22, y + 16, s, 10, 600, INK, anchor="middle")
    if tag:
        d.text(x + 22, y + 38, tag, 8.6, 500, MUTED, anchor="middle")
    return x + 22, y + 12


def build() -> Diagram:
    d = Diagram(height=600)
    off = STATUS["off"]
    x, w = 14, 174
    rh = max(d.measure(w, a, b) for _, a, b in STEPS) + 4
    for bid, lab, sub in STEPS:
        d.box(bid, x, 14, w, rh, lab, sub, kind="core")
        x += w + 12.7
    for a, b in zip(STEPS, STEPS[1:], strict=False):
        d.connect(a[0], "r", b[0], "l")

    # ---- illustrative example ------------------------------------------------
    gy = 14 + rh + 22
    gw = 452
    GH = 242
    d.group(14, gy, gw, GH, "Illustrative example (synthetic)", ic="branch")
    comps = [
        # (x, width, nodes, edges, split label, split kind, note)
        (28, 196, [("Q1", 0, None), ("Q2", 66, None), ("Q3", 132, None)],
         [(0, 1, "same doc"), (1, 2, "near-dup")], "test", "live",
         "all three items are human-authored"),
        (238, 214, [("Q4", 0, None), ("Q5", 66, None), ("Q6", 132, "llm_generated")],
         [(0, 1, "template"), (1, 2, "same chunk")], "train or dev only", "off",
         "one non-independent item restricts the whole component"),
    ]
    cy = gy + 40
    for cx, cw, nodes, edges, split, kind, note in comps:
        d.rect(cx, cy, cw, 150, fill="#FFFFFF", stroke="#D0D5DD", r=8, dash="4 3")
        pts = []
        for s, dx, tag in nodes:
            pts.append(_node(d, cx + 14 + dx + (cw - 204) / 2, cy + 40, s, tag))
        for a, b, lab in edges:
            (x1, y1), (x2, y2) = pts[a], pts[b]
            d.line(x1 + 22, y1, x2 - 22, y2, color=ACCENT, sw=1.4)
            d.text((x1 + x2) / 2, y1 - 18, lab, 8.6, 500, ACCENT, anchor="middle")
        d.pill(cx + cw / 2, cy + 96, "→ " + split, kind=kind, anchor="middle", size=9.4)
        for i, ln in enumerate(wrap(note, 9, cw - 20)):
            d.text(cx + cw / 2, cy + 126 + i * 11, ln, 9, 400, INK_2, anchor="middle")
    d.text(28, gy + 214, "Q1–Q6 are placeholder items, not real benchmark questions.", 9, 400,
           MUTED, italic=True)

    # ---- link rules ------------------------------------------------------------
    rx = 14 + gw + 12
    rw = 746 - rx
    d.group(rx, gy, rw, GH, "What links two items", ic="filter")
    rules = [
        "a shared source or evidence document",
        "a shared evidence chunk",
        "the same document family (versions, revisions)",
        "the same template or variant family",
        "near-duplicate questions (shingle Jaccard ≥ 0.85)",
        "optional isolation keys: document_family, topic",
    ]
    y = gy + 36
    for r in rules:
        lines = wrap(r, SMALL + 0.4, rw - 44)
        d.text(rx + 16, y + 10, "·", 11, 700, ACCENT)
        for j, ln in enumerate(lines):
            d.text(rx + 28, y + 10 + j * 12, ln, SMALL + 0.4, 400, INK_2)
        y += 12 * len(lines) + 7
    d.text(rx + 16, y + 12, "Never in test:", SMALL + 0.4, 600, INK)
    d.chips(rx + 16, y + 20, rw - 32,
            ["synthetic_author_written", "llm_generated", "legacy_import"], size=8.8, h=20, gap=5)

    # ---- checks ---------------------------------------------------------------
    ky = gy + GH + 22
    d.text(14, ky, "DETERMINISTIC QUALITY CHECKS (run_checks)", SMALL, 600, MUTED, spacing=0.6)
    yb = d.chips(14, ky + 10, 732, ["integrity", "duplicates", "leakage", "temporal cutoff",
                                    "evidence spans", "coverage", "template coupling",
                                    "annotator agreement"], kind="core", size=9.0)
    d.text(14, yb + 16, "Errors block a benchmark release; warnings need a human decision. "
           "Temporal and span checks run when a cutoff or source registry is supplied.",
           SMALL + 0.3, 400, INK_2)
    sy = yb + 34
    d.rect(14, sy, 732, 58, fill="#F7F8FA", stroke="#E4E7EC", r=8)
    d.text(28, sy + 20, "Question-only shortcut baseline", SMALL + 0.8, 600, INK)
    for i, ln in enumerate(wrap(
            "A deliberately weak naive Bayes model sees only the question text. If it predicts the "
            "label well above the majority rate, the benchmark rewards wording cues instead of "
            "evidence use. Cross-validation is grouped by leakage component.", SMALL + 0.2, 700)):
        d.text(28, sy + 36 + i * 11.5, ln, SMALL + 0.2, 400, INK_2)
    d.text(14, sy + 78, "Boundary: these checks validate the benchmark itself; they do not "
           "measure answer quality.", SMALL, 600, off["text"])
    d.height = sy + 88
    return d

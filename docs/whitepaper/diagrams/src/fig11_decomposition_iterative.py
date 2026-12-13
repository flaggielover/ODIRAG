from lib import ACCENT, ACCENT_T, INK, INK_2, MUTED, SMALL, STATUS, Diagram

META = {
    "id": "fig11",
    "number": 11,
    "title": "Sub-query decomposition and iterative retrieval (illustrative)",
    "caption": (
        "Illustrative, synthetic example; coverage numbers are invented. A sub-query whose top-3 hits"
        " cover under 60% of its key terms gets one gap query next round, and results merge round-"
        "robin so every sub-query contributes."
    ),
    "sources": ["backend/app/retrieval/adaptive/planning.py",
                "backend/app/retrieval/adaptive/sufficiency.py",
                "backend/app/retrieval/adaptive/assembly.py",
                "backend/app/retrieval/adaptive/controller.py"],
}

ROWS = [
    ("Original question", "always kept first", 0.83, None),
    ("Permit A: deadline and fee", "sub-query 1", 0.75, None),
    ("Permit B: deadline and fee", "sub-query 2", 0.40, ("missing: fee", 0.80)),
]


def _bar(d: Diagram, x: float, y: float, w: float, v: float, ok: bool) -> None:
    col = STATUS["live"]["stroke"] if ok else STATUS["off"]["stroke"]
    d.rect(x, y, w, 6, fill="#EAECF0", stroke="none", r=3)
    d.rect(x, y, w * v, 6, fill=col, stroke="none", r=3)
    tx = x + w * 0.6
    d.line(tx, y - 3, tx, y + 9, color=INK_2, sw=1, dash="2 1.5")


def build() -> Diagram:
    d = Diagram(height=420)
    off = STATUS["off"]
    d.pill(14, 8, "Illustrative · synthetic example", kind="accent")
    d.box("q", 14, 34, 732, 40, "“What are the application deadline and the fee for Permit A and "
          "Permit B?”", kind="muted")
    hy = 100
    cols = [(14, "SUB-QUERIES (≤ 4)"), (222, "VARIANTS (≤ 2)"), (358, "ROUND 1 COVERAGE"),
            (510, "ROUND 2 (GAP QUERY)"), (650, "ASSEMBLY")]
    for x, t in cols:
        d.text(x, hy, t, SMALL, 600, MUTED, spacing=0.6)
    y = hy + 14
    rh = 56
    for i, (lab, sub, cov, gap) in enumerate(ROWS):
        ry = y + i * (rh + 12)
        bid = f"sq{i}"
        d.box(bid, 14, ry, 192, rh, lab, sub, kind="core" if i == 0 else "default", align="left")
        d.chips(222, ry + 7, 124, ["keyword form", "synonym"], size=8.6, h=18, gap=4, mono=False)
        # round 1
        d.rect(358, ry, 136, rh, fill="#fff", stroke="#E4E7EC", r=8)
        ok = cov >= 0.6
        d.text(370, ry + 20, f"coverage {cov:.2f}", 10, 600, INK)
        _bar(d, 370, ry + 30, 112, cov, ok)
        d.text(370, ry + 49, "sufficient" if ok else "below 0.6", SMALL, 500,
               STATUS["live"]["text"] if ok else off["text"])
        d.path([(206, ry + rh / 2), (222 - 4, ry + rh / 2)], color=INK_2, head=False)
        d.path([(302, ry + rh / 2), (358, ry + rh / 2)], color=INK_2)
        if gap:
            d.rect(510, ry, 124, rh, fill=ACCENT_T, stroke=ACCENT, r=8)
            d.text(522, ry + 20, "“fee Permit B …”", 10, 600, ACCENT)
            _bar(d, 522, ry + 30, 100, gap[1], True)
            d.text(522, ry + 49, f"{gap[0]} → {gap[1]:.2f}", SMALL, 500, STATUS["live"]["text"])
            d.path([(494, ry + rh / 2), (510, ry + rh / 2)], color=ACCENT, dash="4.5 3",
                   label=None)
        else:
            d.text(572, ry + rh / 2 - 6, "not needed", SMALL, 500, MUTED, "middle")
    # assembly box
    top, bot = y, y + 3 * rh + 24
    d.box("asm", 650, top, 96, bot - top, "Round-robin merge",
          "then MMR · ≤ 2 per document · dynamic k", kind="core")
    for i in range(3):
        ry = y + i * (rh + 12) + rh / 2
        x0 = 634 if ROWS[i][3] else 494
        d.path([(x0, ry), (650, ry)], color=INK_2)
    # pool order strip
    py = bot + 22
    d.text(14, py, "MERGED POOL ORDER", SMALL, 600, MUTED, spacing=0.6)
    order = ["Q·1", "A·1", "B·1", "Q·2", "A·2", "B·2", "Q·3", "A·3", "…"]
    x = 14
    for t in order:
        w = 44 if t != "…" else 24
        kind = ACCENT_T if t != "…" else "#fff"
        d.rect(x, py + 10, w, 24, fill=kind, stroke=ACCENT if t != "…" else "#fff", r=6)
        d.text(x + w / 2, py + 26, t, 10, 600, ACCENT if t != "…" else MUTED, "middle",
               mono=True)
        x += w + 6
    d.text(x + 8, py + 26, "Q = original, A/B = sub-queries, n = rank within that sub-query",
           SMALL, 500, MUTED)
    ly = py + 52
    d.text(14, ly, "Stop conditions for the loop: all sub-queries sufficient · max 2 rounds · "
           "no new evidence · budget exhausted (Figure 12)", SMALL, 500, INK_2)
    d.height = ly + 16
    _ = (ACCENT_T,)
    return d

#!/usr/bin/env python3
"""Render the repository README figures to SVG + PNG and write their provenance manifest.

    python docs/readme/make_figures.py

These figures are presentation-only summaries of facts already recorded in the technical
whitepaper and its fact register (docs/whitepaper/FACT_CHECK.md). They run no code under test and
change no application behaviour. They reuse the whitepaper diagram library, so the same fonts and
requirements apply (see docs/whitepaper/README.md).

Outputs:
    docs/readme/figures/<slug>.svg   vector master
    docs/readme/figures/<slug>.png   2.5x raster (1900 px wide)
    docs/readme/manifest.json        title, classification, sources and SHA-256 of every output
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import cairosvg

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "docs" / "whitepaper" / "diagrams"))

from lib import (  # noqa: E402
    ACCENT, ACCENT_D, ACCENT_T, INK, INK_2, MUTED, STATUS, W, Diagram, text_width, wrap,
)

PINK_STROKE, PINK_FILL, PINK_TEXT = "#B42318", "#FEF3F2", "#B42318"
BASELINE = "883016d"


def header(d: Diagram, title: str, subtitle: str) -> float:
    d.text(W / 2, 30, title, 17, 700, INK, "middle")
    d.text(W / 2, 50, subtitle, 10.5, 400, MUTED, "middle")
    return 74


def footnote(d: Diagram, y: float, s: str) -> None:
    for i, ln in enumerate(wrap(s, 9, W - 28)):
        d.text(14, y + i * 12, ln, 9, 400, MUTED)
    d.height = y + 12 * len(wrap(s, 9, W - 28)) + 8


def section(d: Diagram, y: float, s: str, color: str) -> None:
    d.text(14, y, s, 9.5, 700, color, spacing=0.7)


def band(d: Diagram, x: float, y: float, w: float, h: float, head: str, body: str,
         stroke: str, fill: str, color: str = INK) -> None:
    d.rect(x, y, w, h, fill=fill, stroke=stroke, sw=1.4, r=10)
    if head:
        d.text(x + w / 2, y + 22, head, 12.5, 700, color, "middle")
        for i, ln in enumerate(wrap(body, 10.2, w - 30)):
            d.text(x + w / 2, y + 40 + i * 14, ln, 10.2, 400, INK_2, "middle")
    else:
        rows = wrap(body, 10.6, w - 30)
        top = y + h / 2 - (len(rows) - 1) * 7 + 4
        for i, ln in enumerate(rows):
            d.text(x + w / 2, top + i * 14, ln, 10.6, 500, color, "middle")


def row(d: Diagram, y: float, items: list[tuple[str, str]], kind: str, h: float,
        arrows: bool = True, x0: float = 14, width: float = W - 28, gap: float = 10,
        prefix: str = "b") -> list[str]:
    n = len(items)
    w = (width - gap * (n - 1)) / n
    ids = []
    for i, (lab, sub) in enumerate(items):
        bid = f"{prefix}{y:.0f}_{i}"
        d.box(bid, x0 + i * (w + gap), y, w, h, lab, sub, kind=kind)
        ids.append(bid)
    if arrows:
        for a, b in zip(ids, ids[1:], strict=False):
            d.connect(a, "r", b, "l", color=INK_2)
    return ids


# --------------------------------------------------------------------------------------------
# Figure 1: the answer contract
# --------------------------------------------------------------------------------------------
def fig_answer_contract() -> Diagram:
    d = Diagram(height=420)
    y = header(d, "Answer only from verified evidence",
               "Every question ends as a cited answer or a refusal with a stated reason, "
               "and both leave a trace")
    y += 14
    bw, gap, x0 = 132, 18, 14
    xs = [x0 + i * (bw + gap) for i in range(5)]
    h = 70
    d.box("q", xs[0], y, bw, h, "Question", "routed to RAG, SQL template or both")
    d.box("ret", xs[1], y, bw, h, "Hybrid retrieval", "BM25 + vector, fused by RRF", kind="core")
    d.box("gate", xs[2], y, bw, h, "Evidence gate", "is there enough relevant evidence?",
          kind="core")
    d.box("grd", xs[3], y, bw, h, "Grounding", "official · current · non-conflicting",
          kind="core")
    d.box("ans", xs[4], y, bw, h, "Cited answer", "citations rebuilt from stored chunks",
          kind="live")
    for a, b in (("q", "ret"), ("ret", "gate"), ("gate", "grd"), ("grd", "ans")):
        d.connect(a, "r", b, "l")
    ry = y + h + 62
    d.box("ref", xs[2], ry, xs[3] + bw - xs[2], 58, "Typed refusal",
          "the reason is named, e.g. insufficient_evidence; the system never guesses",
          kind="off")
    d.connect("gate", "b", "ref", "t", fb=0.25, label="not enough evidence", color=INK_2)
    d.connect("grd", "b", "ref", "t", fb=0.75, label="not grounded", color=INK_2)
    ty = ry + 58 + 50
    d.box("trace", 14, ty, W - 28, 52, "Persisted query trace",
          "hits from each channel · passages used · checks passed · outcome · timings · tokens",
          kind="store")
    d.connect("ans", "b", "trace", "t", fb=(xs[4] + bw / 2 - 14) / (W - 28))
    d.connect("ref", "b", "trace", "t", fb=(xs[2] + (xs[3] + bw - xs[2]) / 2 - 14) / (W - 28))
    d.connect("q", "b", "trace", "t", fb=(xs[0] + bw / 2 - 14) / (W - 28), dash="4.5 3",
              label="errors are traced too", color=INK_2)
    footnote(d, ty + 52 + 30,
             f"Conceptual diagram of the default chat path at commit {BASELINE}: extractive "
             "answers, reranker off by default. It is not a performance or answer-quality claim.")
    return d


# --------------------------------------------------------------------------------------------
# Figure 2: status board
# --------------------------------------------------------------------------------------------
def fig_status_board() -> Diagram:
    d = Diagram(height=520)
    live, off, planned = STATUS["live"], STATUS["off"], STATUS["planned"]
    y = header(d, "ODIRAG 2.0 at the engineering baseline",
               "Merged and verified in CI; production deployment waits for validation")
    y += 8
    section(d, y, "ON BY DEFAULT", live["text"])
    row(d, y + 10, [
        ("Ingestion and review", "crawl · parse · dedupe · review"),
        ("Indexing", "stable chunk IDs · BM25 · Qdrant"),
        ("Hybrid retrieval", "BM25 + vector · RRF"),
        ("Checked answers", "evidence gate · citations"),
        ("Evaluation", "resumable runs · Benchmark V2"),
        ("Operations", "metrics · alerts · backup · release"),
    ], "live", 76, arrows=False, gap=8, prefix="on")
    by = y + 10 + 76 + 16
    band(d, 14, by, W - 28, 62, "MERGED · CI PASSED AT " + BASELINE + " · NOT RELEASED OR DEPLOYED",
         "2,214 backend tests on SQLite · 2,224 on PostgreSQL 16 + Redis 7 · 87% statement and "
         "branch coverage · 62 Vitest tests · 10 Playwright journeys",
         ACCENT, ACCENT_T, ACCENT_D)
    y = by + 62 + 26
    section(d, y, "OFF BY DEFAULT · MERGED AND TESTED", off["text"])
    row(d, y + 10, [
        ("Claim-level verification", "Research Preview"),
        ("Adaptive retrieval", "Research Preview"),
        ("Policy intelligence", "Research Preview: dates, validity, repeal"),
        ("Prompt-injection screening", "observe / enforce modes"),
    ], "off", 58, arrows=False, gap=8, prefix="off")
    y = y + 10 + 58 + 26
    section(d, y, "PLANNED ORDER BEFORE PRODUCTION DEPLOYMENT · NOT YET DONE", planned["text"])
    row(d, y + 10, [
        ("Core capability integration", ""),
        ("Real-model validation", ""),
        ("Human-annotated evaluation", ""),
        ("Staging acceptance", ""),
        ("Production deployment", ""),
    ], "planned", 46, arrows=True, gap=16, prefix="pl")
    y = y + 10 + 46 + 24
    d.text(W / 2, y, "Last accepted production deployment: v0.1.0-r6 (pre-2.0), single node, "
           "accepted 2026-08-17.", 10.5, 600, INK_2, "middle")
    footnote(d, y + 28,
             f"Status at commit {BASELINE} (2026-12-12). Console work merged afterwards (Design "
             "2.0 and 2.1) is not reflected here. Test counts measure how much behaviour is "
             "pinned down, not answer quality.")
    return d


# --------------------------------------------------------------------------------------------
# Figure 3: evidence levels and claim boundary
# --------------------------------------------------------------------------------------------
def fig_evidence_levels() -> Diagram:
    d = Diagram(height=560)
    y = header(d, "Evidence levels behind ODIRAG claims",
               "Each claim names how it was checked; a weaker level never borrows the authority "
               "of a stronger one")
    y += 6
    tiers = [
        ("LIVE-ACCEPTED", "v0.1.0-r6 production acceptance, 2026-08-17", "core",
         "Anything about 2.0 code, which is not deployed"),
        ("CI-VERIFIED", "Automated tests and gates on every pull request and on master", "core",
         "Answer quality: test counts measure breadth"),
        ("MEASURED OFFLINE", "Benchmarks on synthetic data, conditions stated with each number",
         "amber", "Production load or latency"),
        ("DEVELOPMENT SETS", "Research Preview evaluations on synthetic, seen-in-development items",
         "amber", "Generalisation: the human-annotated test split is empty"),
        ("OPEN QUALITY GAP", "Gold run 16 (pre-2.0, 100 questions) was recorded as partial",
         "pink", "A quality pass: 32 of 90 answerable questions were refused"),
        ("PLANNED", "Roadmap items with no implementation claim", "planned",
         "Any statement that the capability exists"),
    ]
    bx, bw, bh, gap = 46, 404, 50, 8
    for i, (head, sub, kind, cannot) in enumerate(tiers):
        ty = y + i * (bh + gap)
        if kind == "core":
            stroke, fill, tcol, dash = ACCENT, ACCENT_T, ACCENT_D, None
        elif kind == "amber":
            stroke, fill, tcol, dash = STATUS["off"]["stroke"], STATUS["off"]["fill"], \
                STATUS["off"]["text"], None
        elif kind == "pink":
            stroke, fill, tcol, dash = PINK_STROKE, PINK_FILL, PINK_TEXT, None
        else:
            stroke, fill, tcol, dash = STATUS["planned"]["stroke"], STATUS["planned"]["fill"], \
                STATUS["planned"]["text"], "4.5 3"
        d.rect(bx, ty, bw, bh, fill=fill, stroke=stroke, sw=1.3, r=8, dash=dash)
        d.text(bx + 14, ty + 21, head, 11.5, 700, tcol, spacing=0.4)
        d.text(bx + 14, ty + 38, sub, 9.8, 400, INK_2)
        d.text(bx + bw + 16, ty + 29, "cannot support:", 9.4, 400, MUTED, italic=True)
        cx = bx + bw + 16 + text_width("cannot support:", 9.4, 400) + 6
        for j, ln in enumerate(wrap(cannot, 9.8, W - 14 - cx)):
            d.text(cx, ty + 29 + j * 12.5 - (6 if len(wrap(cannot, 9.8, W - 14 - cx)) > 1 else 0),
                   ln, 9.8, 500, INK)
    top, bottom = y + 4, y + len(tiers) * (bh + gap) - gap - 4
    d.path([(28, top), (28, bottom)], color=MUTED, sw=1.1)
    d.raw(f'<text x="18" y="{(top + bottom) / 2:.1f}" font-family="Inter, Arial, sans-serif" '
          f'font-size="9.6" fill="{MUTED}" text-anchor="middle" '
          f'transform="rotate(-90 18 {(top + bottom) / 2:.1f})">decreasing strength of evidence'
          f'</text>')
    sy = y + len(tiers) * (bh + gap) + 14
    band(d, 14, sy, W - 28, 50, "",
         "Standing boundary: ODIRAG 2.0 has passed CI only. Its claims stop at the CI-verified and "
         "offline levels until real-model, human-annotated and staging evidence exists.",
         STATUS["off"]["stroke"], STATUS["off"]["fill"])
    footnote(d, sy + 50 + 26,
             "Levels summarise the four status labels used across the documentation and the fact "
             "register in docs/whitepaper/FACT_CHECK.md; they are project conventions, not an "
             "external standard.")
    return d


# --------------------------------------------------------------------------------------------
# Figure 4: delivery timeline
# --------------------------------------------------------------------------------------------
def fig_timeline() -> Diagram:
    d = Diagram(height=600)
    live, off = STATUS["live"], STATUS["off"]
    y = header(d, "Delivery timeline",
               "From the first commit to the documented 2.0 baseline and the work merged after it")
    # v0.1.0
    gy = y + 4
    d.group(14, gy, W - 28, 108, "v0.1.0 · August 2026", ic="tag")
    row(d, gy + 32, [
        ("First commit", "2026-08-04"),
        ("Single-node production stack", "TLS ingress · monitoring · backup · rollback"),
        ("v0.1.0-r6 accepted", "2026-08-17 · 8/8 services healthy"),
    ], "default", 58, x0=30, width=W - 60, gap=34, prefix="v1")
    # 2.0
    gy2 = gy + 108 + 28
    d.path([(W / 2, gy + 108), (W / 2, gy2)], color=INK_2)
    d.group(14, gy2, W - 28, 150,
            "ODIRAG 2.0 · 2026-12-11 to 2026-12-12 · six pull requests, 137 commits", ic="branch")
    prs = [
        ("#5 Foundation", "52 commits · 12-11", "live"),
        ("#10 Data governance", "12 commits · 12-12", "live"),
        ("#6 Benchmark V2", "22 commits · 12-12", "live"),
        ("#7 Claim verification", "13 commits · 12-12", "off"),
        ("#8 Adaptive retrieval", "14 commits · 12-12", "off"),
        ("#9 Policy intelligence", "24 commits · 12-12", "off"),
    ]
    n, gap = len(prs), 8
    w = (W - 60 - gap * (n - 1)) / n
    ids = []
    for i, (lab, sub, kind) in enumerate(prs):
        bid = f"pr{i}"
        d.box(bid, 30 + i * (w + gap), gy2 + 34, w, 72, lab, sub, kind=kind)
        ids.append(bid)
    d.pill(30, gy2 + 120, "on by default", kind="live")
    d.pill(30 + text_width("on by default", 9, 600) + 24, gy2 + 120,
           "Research Preview · off by default", kind="off")
    # baseline band
    by = gy2 + 150 + 22
    d.path([(W / 2, gy2 + 150), (W / 2, by)], color=INK_2)
    band(d, 14, by, W - 28, 56, f"BASELINE {BASELINE} · 2026-12-12",
         "The whitepaper, its figures, these README figures and all statistics describe this commit.",
         ACCENT, ACCENT_T, ACCENT_D)
    # after baseline
    ay = by + 56 + 28
    d.path([(W / 2, by + 56), (W / 2, ay)], color=INK_2, dash="4.5 3")
    d.group(14, ay, W - 28, 104, "After the baseline · 2026-12-13", ic="clock", dash="4 3")
    row(d, ay + 32, [
        ("#11 Design 2.0 console", "merged · not covered by the whitepaper"),
        ("#12 Design 2.1 console", "merged · not covered by the whitepaper"),
        ("#13 Whitepaper and docs", "merged · documentation only"),
    ], "muted", 56, arrows=False, x0=30, width=W - 60, gap=12, prefix="ab")
    footnote(d, ay + 104 + 24,
             "Commit counts are non-merge commits from git log d85b954..883016d; dates are merge "
             "dates. Product screenshots will be added once the Design 2.0 console is final.")
    _ = (live, off)
    return d


FIGURES = [
    ("readme01_answer_contract", "Answer only from verified evidence", fig_answer_contract,
     "CONCEPTUAL DIAGRAM",
     ["docs/whitepaper/content/03_answer_pipeline.md", "docs/whitepaper/diagrams/src/fig06_end_to_end_qa.py",
      "backend/app/rag/outcome.py"],
     "Describes the default chat path; carries no performance or quality values."),
    ("readme02_status_board", "ODIRAG 2.0 at the engineering baseline", fig_status_board,
     "STATUS SUMMARY",
     ["README.md (status table)", "docs/whitepaper/content/01_summary.md",
      "docs/whitepaper/content/14_boundaries_roadmap.md", "docs/whitepaper/FACT_CHECK.md"],
     "Status at commit 883016d; the planned order before deployment is the owner's plan, not a "
     "completed result."),
    ("readme03_evidence_levels", "Evidence levels behind ODIRAG claims", fig_evidence_levels,
     "CONCEPTUAL DIAGRAM / CLAIM BOUNDARY",
     ["docs/whitepaper/FACT_CHECK.md", "docs/whitepaper/content/11_evaluation.md", "EVALUATION.md",
      "PRODUCTION_READINESS_REPORT.md"],
     "Project conventions, not an external standard."),
    ("readme04_delivery_timeline", "Delivery timeline", fig_timeline, "RECORD SUMMARY",
     ["docs/whitepaper/data/repo_stats.json", "PRODUCTION_READINESS_REPORT.md",
      "git merge history of master"],
     "Commit counts cover d85b954..883016d only; later work is listed without statistics."),
]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    out = HERE / "figures"
    out.mkdir(exist_ok=True)
    manifest = []
    for slug, title, build, kind, sources, limitation in FIGURES:
        d = build()
        d.title = title
        svg = d.svg()
        (out / f"{slug}.svg").write_text(svg, encoding="utf-8")
        cairosvg.svg2png(bytestring=svg.encode(), write_to=str(out / f"{slug}.png"), scale=2.5,
                         background_color="white")
        manifest.append({
            "slug": slug, "title": title, "classification": kind, "sources": sources,
            "limitation": limitation, "baseline": BASELINE,
            "sha256": {"svg": sha(out / f"{slug}.svg"), "png": sha(out / f"{slug}.png")},
        })
        print(f"rendered {slug}: {title}")
    (HERE / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

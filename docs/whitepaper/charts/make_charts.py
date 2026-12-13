#!/usr/bin/env python3
"""Render the engineering charts of the whitepaper from recorded data.

    python docs/whitepaper/charts/make_charts.py

Every number comes from data/repo_stats.json (git + cloc on commit 883016d) or from the
register in FACT_CHECK.md (CI logs and archived benchmark result files). Outputs:

    charts/svg/<id>.svg     vector master (text kept as text, Inter)
    charts/png/<id>.png     raster at 300 dpi
    charts/catalog.json     id, title, caption, conditions, sources
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATS = json.loads((ROOT / "data" / "repo_stats.json").read_text())

for f in Path("/usr/share/fonts/opentype/inter").glob("Inter-*.otf"):
    font_manager.fontManager.addfont(str(f))

INK, INK_2, MUTED, GRID = "#0B1220", "#344054", "#667085", "#E4E7EC"
BLUE, BEFORE = "#2563EB", "#667085"

plt.rcParams.update({
    "font.family": "Inter",
    "font.size": 8.5,
    "svg.fonttype": "none",
    "svg.hashsalt": "odirag-whitepaper",  # stable clip-path IDs: byte-identical rebuilds
    "axes.edgecolor": GRID,
    "axes.labelcolor": INK_2,
    "axes.titleweight": 600,
    "axes.titlesize": 9,
    "axes.titlecolor": INK,
    "axes.titlelocation": "left",
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.spines.left": False,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "xtick.major.size": 0,
    "ytick.major.size": 0,
    "axes.grid": True,
    "axes.grid.axis": "y",
    "grid.color": GRID,
    "grid.linewidth": 0.6,
    "axes.axisbelow": True,
})

W = 170 / 25.4  # full text width in inches
CATALOG: list[dict] = []


def save(fig, cid: str, title: str, caption: str, conditions: str, sources: list[str]) -> None:
    (HERE / "svg").mkdir(exist_ok=True)
    (HERE / "png").mkdir(exist_ok=True)
    fig.savefig(HERE / "svg" / f"{cid}.svg", bbox_inches="tight", pad_inches=0.04,
                metadata={"Date": None})
    fig.savefig(HERE / "png" / f"{cid}.png", dpi=300, bbox_inches="tight", pad_inches=0.04)
    plt.close(fig)
    CATALOG.append({"id": cid, "title": title, "caption": caption, "conditions": conditions,
                    "sources": sources})


def rounded_bars(ax, xs, hs, width, color, horizontal=False):
    bars = (ax.barh if horizontal else ax.bar)(xs, hs, width, color=color, linewidth=0)
    return bars


# ---- chart 1: backend test growth ---------------------------------------------------
def chart_tests() -> None:
    labels = ["v0.1.0-r6\n(pre-2.0)", "#5\nFoundation", "#10\nGovernance", "#6\nBenchmark",
              "#7\nVerification", "#8\nRetrieval", "#9\nPolicy"]
    values = [531, 959, 1046, 1583, 1729, 1791, 2214]
    fig, ax = plt.subplots(figsize=(W, 2.5))
    xs = range(len(values))
    colors = ["#FFFFFF"] + [BLUE] * 6
    bars = ax.bar(xs, values, 0.56, color=colors, edgecolor=[BEFORE] + [BLUE] * 6,
                  linewidth=[1.0] + [0] * 6, hatch=None)
    bars[0].set_hatch("////")
    bars[0].set_edgecolor(BEFORE)
    for x, v in zip(xs, values, strict=True):
        ax.text(x, v + 40, f"{v:,}", ha="center", va="bottom", fontsize=8.2, color=INK,
                fontweight=600)
    ax.set_xticks(list(xs), labels, fontsize=7.6, color=INK_2)
    ax.set_ylim(0, 2550)
    ax.set_ylabel("backend tests passed")
    ax.set_title("Backend tests passed after each merge to master", pad=8)
    ax.text(0, -0.30, "Hatched: documented count from the pre-2.0 acceptance report. Solid: CI "
            "log of the merge commit (SQLite job, Python 3.12).", transform=ax.transAxes,
            fontsize=7.4, color=MUTED)
    save(fig, "chart01_test_growth", "Backend test growth across the ODIRAG 2.0 merges",
         "Tests passed on master after each pull request merge. A test count measures how "
         "much behaviour is pinned down by automated checks, not answer quality.",
         "GitHub Actions, job 'Backend quality and tests', Python 3.12, SQLite; merge commits "
         "e3bac84, 77c3a4f, 1b1af4e, 7f43da1, ad79ee5, 883016d (2026-12-11 to 2026-12-12). "
         "Pre-2.0 value from the archived acceptance documents.",
         ["FACT_CHECK.md M10, M11"])


# ---- chart 2: commits per pull request ------------------------------------------------
def chart_commits() -> None:
    prs = STATS["git"]["odirag2"]["per_pr"]
    labels = ["#5 Foundation", "#10 Data governance", "#6 Benchmark V2",
              "#7 Claim verification", "#8 Adaptive retrieval", "#9 Policy intelligence"]
    values = [p["commits"] for p in prs]
    fig, ax = plt.subplots(figsize=(W, 2.05))
    ys = list(range(len(values)))[::-1]
    ax.barh(ys, values, 0.56, color=BLUE, linewidth=0)
    for y, v in zip(ys, values, strict=True):
        ax.text(v + 0.8, y, str(v), va="center", fontsize=8.2, color=INK, fontweight=600)
    ax.set_yticks(ys, labels, fontsize=8, color=INK_2)
    ax.grid(axis="x")
    ax.grid(axis="y", visible=False)
    ax.set_xlim(0, 60)
    ax.set_xlabel("non-merge commits")
    ax.set_title("ODIRAG 2.0 development: commits per pull request (merge order)", pad=8)
    save(fig, "chart02_commits_per_pr", "Commits per ODIRAG 2.0 pull request",
         "137 non-merge commits in six pull requests, merged in the order shown. Each pull "
         "request was reviewed and passed CI before merge.",
         f"git log d85b954..883016d on commit {STATS['git']['commit'][:7]}; repository "
         f"history: {STATS['git']['all_commits']} commits ({STATS['git']['non_merge_commits']} "
         f"non-merge) since {STATS['git']['first_commit_date']}.",
         ["data/repo_stats.json", "FACT_CHECK.md M7–M9"])


# ---- chart 3: code size by category ---------------------------------------------------
def chart_code_size() -> None:
    cats = STATS["categories"]
    order = ["backend_application", "backend_tests", "engineering_scripts", "deployment_and_ops",
             "frontend_application", "backend_migrations", "frontend_e2e_tests",
             "frontend_unit_tests"]
    short = {
        "backend_application": "Backend application",
        "backend_tests": "Backend tests",
        "engineering_scripts": "Engineering scripts",
        "deployment_and_ops": "Deployment, release, monitoring",
        "frontend_application": "Frontend application",
        "backend_migrations": "Database migrations",
        "frontend_e2e_tests": "Frontend end-to-end tests",
        "frontend_unit_tests": "Frontend unit tests",
    }
    values = [cats[k]["code"] for k in order]
    files = [cats[k]["files"] for k in order]
    fig, ax = plt.subplots(figsize=(W, 2.45))
    ys = list(range(len(values)))[::-1]
    ax.barh(ys, values, 0.56, color=BLUE, linewidth=0)
    for y, v, f in zip(ys, values, files, strict=True):
        ax.text(v + 400, y, f"{v:,} lines · {f} file{'' if f == 1 else 's'}", va="center", fontsize=7.8, color=INK_2)
    ax.set_yticks(ys, [short[k] for k in order], fontsize=8, color=INK_2)
    ax.grid(axis="x")
    ax.grid(axis="y", visible=False)
    ax.set_xlim(0, 50000)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v / 1000:.0f}k"))
    ax.set_xlabel("lines of code (cloc, blank and comment lines excluded)")
    ax.set_title("Source size by area", pad=8)
    save(fig, "chart03_code_size", "Source size by area",
         "Lines of code per area. Documentation (Markdown and result files) and data files are "
         "excluded from the bars and reported in the text.",
         f"{STATS['tool']} on git archive of {STATS['git']['commit'][:7]}.",
         ["data/repo_stats.json", "tools/collect_stats.py"])


# ---- chart 4: languages ---------------------------------------------------------------
def chart_languages() -> None:
    langs = STATS["overall"]["languages"]
    skip = {"JSON", "Markdown"}
    items = sorted(((k, v["code"], v["nFiles"]) for k, v in langs.items() if k not in skip),
                   key=lambda t: -t[1])
    top = items[:7]
    rest = items[7:]
    if rest:
        top.append(("Other", sum(r[1] for r in rest), sum(r[2] for r in rest)))
    names = {"Vuejs Component": "Vue components", "Bourne Shell": "Shell"}
    fig, ax = plt.subplots(figsize=(W, 2.35))
    ys = list(range(len(top)))[::-1]
    ax.barh(ys, [t[1] for t in top], 0.56, color=BLUE, linewidth=0)
    for y, (_, v, f) in zip(ys, top, strict=True):
        ax.text(v + 700, y, f"{v:,} lines · {f} file{'' if f == 1 else 's'}", va="center", fontsize=7.8, color=INK_2)
    ax.set_yticks(ys, [names.get(t[0], t[0]) for t in top], fontsize=8, color=INK_2)
    ax.grid(axis="x")
    ax.grid(axis="y", visible=False)
    ax.set_xlim(0, 90000)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v / 1000:.0f}k"))
    ax.set_xlabel("lines of code (cloc)")
    ax.set_title("Languages in the repository (JSON data and Markdown excluded)", pad=8)
    save(fig, "chart04_languages", "Technology stack by language",
         "Python carries the backend, tests and engineering scripts; TypeScript and Vue the "
         "console; Shell and YAML the deployment, release and monitoring assets.",
         f"{STATS['tool']} on git archive of {STATS['git']['commit'][:7]}; "
         f"JSON {langs['JSON']['code']:,} and Markdown {langs['Markdown']['code']:,} lines "
         "not shown.",
         ["data/repo_stats.json"])


# ---- chart 5: verified performance changes --------------------------------------------
PERF = [
    ("BM25 search, median", "ms", 535, 9.0, "30 k chunks"),
    ("BM25 search, p95", "ms", 677, 13.5, "30 k chunks"),
    ("BM25 retained memory", "MB", 991, 105, "30 k chunks"),
    ("Rebuild event-loop stall", "ms", 5797, 148, "30 k chunks"),
    ("list_indexed_chunks", "s", 1.53, 0.16, "12 k chunks"),
    ("Embedding cache hit", "ms", 0.72, 0.32, "median"),
    ("2,000 embeddings, cold", "s", 2.96, 1.01, "cache miss"),
    ("Shadow verifier", "s", 10.6, 0.242, "8,000 chars"),
    ("BM25 index build (cost)", "s", 3.70, 5.45, "30 k chunks"),
]


def chart_performance() -> None:
    fig, axes = plt.subplots(3, 3, figsize=(W, 4.95))
    for ax, (name, unit, before, after, cond) in zip(axes.flat, PERF, strict=True):
        ax.bar([0, 1], [before, after], 0.6, color=[BEFORE, BLUE], linewidth=0)
        top = max(before, after)
        for x, v in ((0, before), (1, after)):
            txt = f"{v:,.3g}" if v < 100 else f"{v:,.0f}"
            ax.text(x, v + top * 0.03, f"{txt} {unit}", ha="center", va="bottom", fontsize=7.4,
                    color=INK, fontweight=600)
        ax.set_ylim(0, top * 1.28)
        ax.set_yticks([])
        ax.grid(False)
        ax.spines["bottom"].set_color(GRID)
        ax.set_xticks([0, 1], ["before", "after"], fontsize=7.2)
        cost = "(cost)" in name
        ax.set_title(name.replace(" (cost)", ""), fontsize=7.8, pad=15,
                     color="#B54708" if cost else INK)
        ax.set_xlabel(cond, fontsize=6.8, color=MUTED, labelpad=3)
        if cost:
            ratio, rc = f"{(after / before - 1) * 100:.0f}% slower (the cost)", "#B54708"
        else:
            r = before / after
            ratio, rc = (f"{r:,.0f}× faster" if r >= 10 else f"{r:.1f}× faster"), BLUE
            if "memory" in name:
                ratio = ratio.replace("faster", "smaller")
            if "stall" in name:
                ratio = ratio.replace("faster", "shorter")
        ax.text(0.0, 1.03, ratio, transform=ax.transAxes, ha="left", va="bottom", fontsize=7.4,
                color=rc, fontweight=700)
    fig.subplots_adjust(hspace=1.0, wspace=0.3)
    save(fig, "chart05_performance", "Verified performance changes (offline benchmarks)",
         "Each panel has its own scale. Before is the earlier implementation, after the merged "
         "one; ratios are before ÷ after. The last panel is the price paid: building the faster "
         "BM25 index takes longer and peaks at 1,195 MB instead of 991 MB.",
         "Offline benchmarks on synthetic data in a 4-vCPU cloud container. BM25: synthetic "
         "Zipf-distributed CJK text, 60 queries, top-20, identical ranked results. "
         "list_indexed_chunks: local PostgreSQL 16, median of 5. Embedding cache: Redis 7 on "
         "loopback with a deterministic provider. Shadow verifier: one 8,000-character answer. "
         "Not production measurements.",
         ["FACT_CHECK.md P1–P5", "docs/v2/results/*.json", "docs/v2/PHASE_1_5_VALIDATION.md"])


def main() -> None:
    chart_tests()
    chart_commits()
    chart_code_size()
    chart_languages()
    chart_performance()
    (HERE / "catalog.json").write_text(json.dumps(CATALOG, indent=2, ensure_ascii=False) + "\n")
    print(f"rendered {len(CATALOG)} charts")


if __name__ == "__main__":
    main()

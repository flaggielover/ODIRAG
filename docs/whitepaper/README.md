# ODIRAG 2.0 technical whitepaper — sources

This directory holds everything needed to read, check and rebuild the ODIRAG 2.0 technical
whitepaper. It is documentation only: nothing here is imported by the application.

| Deliverable | Location |
|---|---|
| Whitepaper (PDF, 35 pages, A4) | [`dist/ODIRAG_2.0_Technical_Whitepaper_EN.pdf`](dist/ODIRAG_2.0_Technical_Whitepaper_EN.pdf) |
| Same document as HTML | [`dist/ODIRAG_2.0_Technical_Whitepaper_EN.html`](dist/ODIRAG_2.0_Technical_Whitepaper_EN.html) |
| Introductions (50 / 200 / 500 words, README style, resume entry, 3-minute talk) | [`intro/PROJECT_INTRODUCTIONS.md`](intro/PROJECT_INTRODUCTIONS.md) |
| Diagram library (27 figures: SVG, PNG, editable source, title and caption) | [`diagrams/`](diagrams/) · [`diagrams/catalog.json`](diagrams/catalog.json) |
| Engineering charts (5 charts: SVG, PNG, data conditions) | [`charts/`](charts/) · [`charts/catalog.json`](charts/catalog.json) |
| Fact register (source and verification level of every claim) | [`FACT_CHECK.md`](FACT_CHECK.md) |
| Repository statistics (git + cloc at the baseline commit) | [`data/repo_stats.json`](data/repo_stats.json) |

Baseline: `master` at `883016d6b1d4a5bfc6521054481f223e0bb651e5` (merge of pull request #9,
2026-12-12). The document is in English only. Every number, diagram and chart describes that
baseline. Later changes on `master`, including the Design 2.0 console (pull request #11), are not
covered; product screenshots will be added once Design 2.0 is finalised.

## Layout

```text
content/        chapter sources in Markdown, one file per chapter, read in file-name order
build/          build.py (Markdown → HTML → PDF) and whitepaper.css (print stylesheet)
diagrams/       lib.py (SVG layout helpers), render_all.py, src/figNN_*.py, svg/, png/, catalog.json
charts/         make_charts.py (matplotlib), svg/, png/, catalog.json
tools/          collect_stats.py (git + cloc statistics), fetch_fonts.sh (font install)
data/           repo_stats.json
intro/          project introductions
dist/           built HTML and PDF
requirements.txt  pinned Python packages for the build
```

## Rebuilding

Everything needed is committed under `docs/whitepaper/`; nothing else in the repository is
built or changed. The committed build was made on Ubuntu 24.04 with Python 3.12.

System packages (Debian/Ubuntu names; Pango and Cairo are needed by WeasyPrint and CairoSVG):

```bash
sudo apt-get install -y fonts-inter fontconfig libpango-1.0-0 libpangoft2-1.0-0 libcairo2 curl unzip
```

Python packages, pinned in `requirements.txt`, in a virtual environment outside the repository:

```bash
python3.12 -m venv ~/.venvs/odirag-whitepaper && . ~/.venvs/odirag-whitepaper/bin/activate
```

```bash
python -m pip install -r docs/whitepaper/requirements.txt
```

Fonts: Inter (`fonts-inter`, checked at the exact paths the scripts measure text with) and
JetBrains Mono (installed into `~/.local/share/fonts` from a pinned release, verified by sha256),
both SIL Open Font License:

```bash
bash docs/whitepaper/tools/fetch_fonts.sh
```

Then, from the repository root, run the four steps in order. The first step is optional: it
refreshes `data/repo_stats.json` (already committed), needs `cloc` ≥ 1.90 and a clone with full
history that contains commit `883016d`.

```bash
python docs/whitepaper/tools/collect_stats.py --commit 883016d --out docs/whitepaper/data/repo_stats.json
```

```bash
python docs/whitepaper/diagrams/render_all.py
```

```bash
python docs/whitepaper/charts/make_charts.py
```

```bash
python docs/whitepaper/build/build.py
```

`render_all.py figNN` re-renders a single figure; `build.py --html` writes only the HTML.

### Authoring conventions

- `::fig figNN [width]` places a diagram (optional width in percent of the text width); figures are
  numbered from the catalogue and must appear exactly once, in order. `::chart <id>` places a chart.
- `{LIVE}`, `{OFF}`, `{LIMITED}` and `{PLANNED}` render the four status badges: live default,
  off by default, not validated in a real environment, planned.
- Chapter headings are numbered automatically; add `{: .unnumbered }` to opt out.
- Diagram text is measured with the real font; `lib.py` raises an error instead of letting text
  overflow a box. Solid lines are live paths; dashed lines are off by default, optional or planned.
- Every number must have a row in `FACT_CHECK.md`. Examples must be synthetic and labelled
  *illustrative*. Never use corpus text, document numbers, personal names, production hostnames,
  server paths, image digests or credentials.

## Diagram library

Each figure has an SVG (vector, used in the PDF), a PNG at 2.5× (1,900 px wide), and an editable
Python source. Titles, captions and the repository files each figure was drawn from are in
[`diagrams/catalog.json`](diagrams/catalog.json).

| No. | Title | Files |
|---|---|---|
| 1 | ODIRAG global system architecture | [SVG](diagrams/svg/fig01.svg) · [PNG](diagrams/png/fig01.png) · [source](diagrams/src/fig01_global_architecture.py) |
| 2 | Layered architecture and dependency direction | [SVG](diagrams/svg/fig02.svg) · [PNG](diagrams/png/fig02.png) · [source](diagrams/src/fig02_layers.py) |
| 3 | Core module dependencies | [SVG](diagrams/svg/fig03.svg) · [PNG](diagrams/png/fig03.png) · [source](diagrams/src/fig03_module_dependencies.py) |
| 4 | Frontend, API, services and infrastructure: one chat request | [SVG](diagrams/svg/fig04.svg) · [PNG](diagrams/png/fig04.png) · [source](diagrams/src/fig04_request_interaction.py) |
| 5 | Container and deployment topology | [SVG](diagrams/svg/fig05.svg) · [PNG](diagrams/png/fig05.png) · [source](diagrams/src/fig05_deployment.py) |
| 6 | End-to-end flow from question to answer | [SVG](diagrams/svg/fig06.svg) · [PNG](diagrams/png/fig06.png) · [source](diagrams/src/fig06_end_to_end_qa.py) |
| 7 | Document import, parsing, chunking and index construction | [SVG](diagrams/svg/fig07.svg) · [PNG](diagrams/png/fig07.png) · [source](diagrams/src/fig07_ingestion_indexing.py) |
| 8 | Hybrid retrieval: BM25 and vector search fused by Reciprocal Rank Fusion (illustrative example) | [SVG](diagrams/svg/fig08.svg) · [PNG](diagrams/png/fig08.png) · [source](diagrams/src/fig08_hybrid_retrieval.py) |
| 9 | Reranking and evidence aggregation | [SVG](diagrams/svg/fig09.svg) · [PNG](diagrams/png/fig09.png) · [source](diagrams/src/fig09_rerank_evidence.py) |
| 10 | Adaptive retrieval decision flow (Research Preview, off by default) | [SVG](diagrams/svg/fig10.svg) · [PNG](diagrams/png/fig10.png) · [source](diagrams/src/fig10_adaptive_decision.py) |
| 11 | Sub-query decomposition and iterative retrieval (illustrative) | [SVG](diagrams/svg/fig11.svg) · [PNG](diagrams/png/fig11.png) · [source](diagrams/src/fig11_decomposition_iterative.py) |
| 12 | Retrieval budget, stop conditions and degradation (Research Preview) | [SVG](diagrams/svg/fig12.svg) · [PNG](diagrams/png/fig12.png) · [source](diagrams/src/fig12_budget_stop.py) |
| 13 | Atomic claim splitting and claim-level fact checking (illustrative) | [SVG](diagrams/svg/fig13.svg) · [PNG](diagrams/png/fig13.png) · [source](diagrams/src/fig13_claim_checking.py) |
| 14 | How the rule, NLI and LLM verifiers relate | [SVG](diagrams/svg/fig14.svg) · [PNG](diagrams/png/fig14.png) · [source](diagrams/src/fig14_verifier_layers.py) |
| 15 | Citation binding and evidence traceability | [SVG](diagrams/svg/fig15.svg) · [PNG](diagrams/png/fig15.png) · [source](diagrams/src/fig15_citation_traceability.py) |
| 16 | Refusal and uncertainty handling | [SVG](diagrams/svg/fig16.svg) · [PNG](diagrams/png/fig16.png) · [source](diagrams/src/fig16_refusal_uncertainty.py) |
| 17 | Policy fact extraction with evidence (illustrative) | [SVG](diagrams/svg/fig17.svg) · [PNG](diagrams/png/fig17.png) · [source](diagrams/src/fig17_policy_facts.py) |
| 18 | Policy identity and version relations (illustrative) | [SVG](diagrams/svg/fig18.svg) · [PNG](diagrams/png/fig18.png) · [source](diagrams/src/fig18_policy_identity.py) |
| 19 | Effective date, validity window and repeal on one timeline (illustrative) | [SVG](diagrams/svg/fig19.svg) · [PNG](diagrams/png/fig19.png) · [source](diagrams/src/fig19_policy_timeline.py) |
| 20 | Subject identification, conflict detection and as-of queries | [SVG](diagrams/svg/fig20.svg) · [PNG](diagrams/png/fig20.png) · [source](diagrams/src/fig20_policy_query.py) |
| 21 | Data flow between services, PostgreSQL, Redis and Qdrant | [SVG](diagrams/svg/fig21.svg) · [PNG](diagrams/png/fig21.png) · [source](diagrams/src/fig21_data_flow.py) |
| 22 | Asynchronous task lifecycle and failure recovery | [SVG](diagrams/svg/fig22.svg) · [PNG](diagrams/png/fig22.png) · [source](diagrams/src/fig22_task_lifecycle.py) |
| 23 | Data governance: corpus withdrawal and controlled restore | [SVG](diagrams/svg/fig23.svg) · [PNG](diagrams/png/fig23.png) · [source](diagrams/src/fig23_data_governance.py) |
| 24 | Automated tests, CI/CD and release quality gates | [SVG](diagrams/svg/fig24.svg) · [PNG](diagrams/png/fig24.png) · [source](diagrams/src/fig24_quality_gates.py) |
| 25 | Observability, exception handling and degradation | [SVG](diagrams/svg/fig25.svg) · [PNG](diagrams/png/fig25.png) · [source](diagrams/src/fig25_observability.py) |
| 26 | Benchmark V2: leakage-free splits and quality checks (illustrative example) | [SVG](diagrams/svg/fig26.svg) · [PNG](diagrams/png/fig26.png) · [source](diagrams/src/fig26_benchmark_splits.py) |
| 27 | Security controls by layer | [SVG](diagrams/svg/fig27.svg) · [PNG](diagrams/png/fig27.png) · [source](diagrams/src/fig27_security_controls.py) |

## Engineering charts

Charts use real repository data only; every chart states its measurement conditions. PNGs are
rendered at 300 dpi.

| No. | Title | Files | Conditions |
|---|---|---|---|
| 1 | Backend test growth across the ODIRAG 2.0 merges | [SVG](charts/svg/chart01_test_growth.svg) · [PNG](charts/png/chart01_test_growth.png) | GitHub Actions, job 'Backend quality and tests', Python 3.12, SQLite; merge commits e3bac84, 77c3a4f, 1b1af4e, 7f43da1, ad79ee5, 883016d (2026-12-11 to 2026-12-12). Pre-2.0 value from the archived acceptance documents. |
| 2 | Commits per ODIRAG 2.0 pull request | [SVG](charts/svg/chart02_commits_per_pr.svg) · [PNG](charts/png/chart02_commits_per_pr.png) | git log d85b954..883016d on commit 883016d; repository history: 198 commits (189 non-merge) since 2026-08-04. |
| 3 | Source size by area | [SVG](charts/svg/chart03_code_size.svg) · [PNG](charts/png/chart03_code_size.png) | cloc 1.98 on git archive of 883016d. |
| 4 | Technology stack by language | [SVG](charts/svg/chart04_languages.svg) · [PNG](charts/png/chart04_languages.png) | cloc 1.98 on git archive of 883016d; JSON 137,500 and Markdown 14,825 lines not shown. |
| 5 | Verified performance changes (offline benchmarks) | [SVG](charts/svg/chart05_performance.svg) · [PNG](charts/png/chart05_performance.png) | Offline benchmarks on synthetic data in a 4-vCPU cloud container. BM25: synthetic Zipf-distributed CJK text, 60 queries, top-20, identical ranked results. list_indexed_chunks: local PostgreSQL 16, median of 5. Embedding cache: Redis 7 on loopback with a deterministic provider. Shadow verifier: one 8,000-character answer. Not production measurements. |

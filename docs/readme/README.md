# README figures

These four figures illustrate the repository README. They are presentation-only summaries of facts
already recorded in the technical whitepaper and its fact register
([`docs/whitepaper/FACT_CHECK.md`](../whitepaper/FACT_CHECK.md)). They run no code under test,
change no application behaviour and describe the engineering baseline `883016d`.

The README also reuses four whitepaper figures unchanged: the global architecture
(`fig01`), the question-to-answer flow (`fig06`), the quality gates (`fig24`) and the offline
performance chart (`chart05`). Their sources and captions are in
[`docs/whitepaper/diagrams/catalog.json`](../whitepaper/diagrams/catalog.json) and
[`docs/whitepaper/charts/catalog.json`](../whitepaper/charts/catalog.json).

## Regenerate

The script reuses the whitepaper diagram library, so install the whitepaper build environment
first (system packages, `requirements.txt` and fonts; see
[`docs/whitepaper/README.md`](../whitepaper/README.md)). Then, from the repository root:

```bash
python docs/readme/make_figures.py
```

It writes `figures/<slug>.svg`, `figures/<slug>.png` (2.5×, 1,900 px wide) and `manifest.json`.
The output is byte-identical across runs with the same environment.

## Provenance

| # | Title | Classification | PNG SHA-256 | SVG SHA-256 |
|---|---|---|---|---|
| 1 | [Answer only from verified evidence](figures/readme01_answer_contract.png) | CONCEPTUAL DIAGRAM | `61c858ef51a8b477e16a1cf5cadb4d87d6403ebfe492a88d0fa9ae2ff998ca7a` | `e213a5fd45bf9650430e514e9d42b75ccc8a50380d2005668089fe6d41faa590` |
| 2 | [ODIRAG 2.0 at the engineering baseline](figures/readme02_status_board.png) | STATUS SUMMARY | `a8c1a447c1d569cc85eb73ec71cc0fe5b3f7e5479bad75470379505017604861` | `e3c41d62ad884ab520c325bad392355b6564e623f08343ac09dd9fe726f2cdab` |
| 3 | [Evidence levels behind ODIRAG claims](figures/readme03_evidence_levels.png) | CONCEPTUAL DIAGRAM / CLAIM BOUNDARY | `540ffac678cb746985f912096db33b852350e64a0d3535997c673c2ff0def7d3` | `ecef4d7855cce04080a06d87e74f697b05b5e8bb19546c5ddba34219d38471cb` |
| 4 | [Delivery timeline](figures/readme04_delivery_timeline.png) | RECORD SUMMARY | `29c122c58e9c6b01391cf9899c8f6614220ccc23f14368316be2ac3c2d7305d5` | `5ca3397dcc26f4373c581b9d11d9baf16a05e1ecab0efdd21dca2e62336aa129` |

## Figure details

### 1. Answer only from verified evidence

- **File:** `figures/readme01_answer_contract.svg` and `.png`
- **Classification:** CONCEPTUAL DIAGRAM
- **Sources:** `docs/whitepaper/content/03_answer_pipeline.md`, `docs/whitepaper/diagrams/src/fig06_end_to_end_qa.py`, `backend/app/rag/outcome.py`
- **Limitation:** Describes the default chat path; carries no performance or quality values.

### 2. ODIRAG 2.0 at the engineering baseline

- **File:** `figures/readme02_status_board.svg` and `.png`
- **Classification:** STATUS SUMMARY
- **Sources:** `README.md (status table)`, `docs/whitepaper/content/01_summary.md`, `docs/whitepaper/content/14_boundaries_roadmap.md`, `docs/whitepaper/FACT_CHECK.md`
- **Limitation:** Status at commit 883016d; the planned order before deployment is the owner's plan, not a completed result.

### 3. Evidence levels behind ODIRAG claims

- **File:** `figures/readme03_evidence_levels.svg` and `.png`
- **Classification:** CONCEPTUAL DIAGRAM / CLAIM BOUNDARY
- **Sources:** `docs/whitepaper/FACT_CHECK.md`, `docs/whitepaper/content/11_evaluation.md`, `EVALUATION.md`, `PRODUCTION_READINESS_REPORT.md`
- **Limitation:** Project conventions, not an external standard.

### 4. Delivery timeline

- **File:** `figures/readme04_delivery_timeline.svg` and `.png`
- **Classification:** RECORD SUMMARY
- **Sources:** `docs/whitepaper/data/repo_stats.json`, `PRODUCTION_READINESS_REPORT.md`, `git merge history of master`
- **Limitation:** Commit counts cover d85b954..883016d only; later work is listed without statistics.

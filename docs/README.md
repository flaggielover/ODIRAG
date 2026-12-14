# ODIRAG documentation map

This page says where each kind of document lives and why. The repository root holds entry
documents only; everything else is under `docs/`. The rule is enforced by
`scripts/repo/check_repo_hygiene.py` (CI workflow `Repository hygiene`), and relative links in
every tracked Markdown file are checked by `scripts/repo/check_doc_links.py`.

## Where things live

| Location | Contents | Status |
|---|---|---|
| repository root | `README`, `ARCHITECTURE`, `API`, `DEPLOYMENT`, `EVALUATION`, `EXPERIMENTS`, `SECURITY`, `CONTRIBUTING`, `ROADMAP`, `CHANGELOG`, `PRODUCTION_READINESS_REPORT` (current production verdict), `IMPLEMENTATION_STATUS` (append-only log, see deferred moves), `LICENSE` | current entry points |
| [`v2/`](v2/) | ODIRAG 2.0 design records: technical audit, decision log, metric and benchmark specifications, validation reports, the engineering improvement register and the Phase 6 plans | current |
| [`research/`](research/) | Research Preview reports for Phases 2–5 (Benchmark V2, claim verification, adaptive retrieval, policy intelligence) with their result files | current, experimental features |
| [`whitepaper/`](whitepaper/) | Technical whitepaper sources, build, diagrams, the fact register `FACT_CHECK.md` and the published PDF/HTML | frozen at baseline `883016d` |
| [`readme/`](readme/) | Generator and manifest for the README figures | current |
| [`design-2.0/`](design-2.0/) | Console Design 2.0/2.1 notes and screenshots | current |
| [`governance/`](governance/) | Data governance: redistribution basis, withheld text, corpus exposure | current |
| [`reports/`](reports/) | Historical engineering reports of the 2026-08 production programme (Phases G–Q, production phases 1–5, attachment/OCR closure, Gold evaluation analysis, Phase J review guide) | historical evidence, kept unchanged |
| [`acceptance/`](acceptance/) | Final acceptance report and the cumulative production acceptance checklist | historical evidence, kept unchanged |
| [`development/`](development/) | AI-assisted development records: build briefs, session checkpoints, design specs and implementation plans. See [`development/README.md`](development/README.md) for how they are classified | historical process records |
| [`learning/`](learning/) | Chinese study notes on each subsystem | supplementary |
| [`coze_batch_test_cases/`](coze_batch_test_cases/), [`COZE_BATCH_WORKFLOW_BUILD_SPEC.md`](COZE_BATCH_WORKFLOW_BUILD_SPEC.md) | Coze `batch_crawl` workflow specification and its console test cases | current; the cases are read by `backend/tests/unit/test_coze_batch_samples.py`, so they stay in place |

Historical documents carry a banner that names the document superseding them. They are evidence
of what was measured at the time; they are not edited to reflect later state.

## Relocated files

The files below were moved out of the repository root or the top of `docs/` on 2026-12-14
(branch `claude/repository-governance`). Content was not edited; only relative Markdown links
inside them were recomputed for the new location. Older documents, the whitepaper and its fact
register cite the original paths; `git log --follow <new path>` shows the full history.

| Original path | Current path |
|---|---|
| `ATTACHMENT_BASELINE_REPORT.md` | [`docs/reports/ATTACHMENT_BASELINE_REPORT.md`](reports/ATTACHMENT_BASELINE_REPORT.md) |
| `ATTACHMENT_OCR_REPORT.md` | [`docs/reports/ATTACHMENT_OCR_REPORT.md`](reports/ATTACHMENT_OCR_REPORT.md) |
| `DATA_QUALITY_REPORT.md` | [`docs/reports/DATA_QUALITY_REPORT.md`](reports/DATA_QUALITY_REPORT.md) |
| `DISASTER_RECOVERY_REPORT.md` | [`docs/reports/DISASTER_RECOVERY_REPORT.md`](reports/DISASTER_RECOVERY_REPORT.md) |
| `GOLD_EVALUATION_FAILURE_ANALYSIS.md` | [`docs/reports/GOLD_EVALUATION_FAILURE_ANALYSIS.md`](reports/GOLD_EVALUATION_FAILURE_ANALYSIS.md) |
| `PERFORMANCE_REPORT.md` | [`docs/reports/PERFORMANCE_REPORT.md`](reports/PERFORMANCE_REPORT.md) |
| `PRODUCTION_PHASE_1_REPORT.md` | [`docs/reports/PRODUCTION_PHASE_1_REPORT.md`](reports/PRODUCTION_PHASE_1_REPORT.md) |
| `PRODUCTION_PHASE_2_REPORT.md` | [`docs/reports/PRODUCTION_PHASE_2_REPORT.md`](reports/PRODUCTION_PHASE_2_REPORT.md) |
| `PRODUCTION_PHASE_3_REPORT.md` | [`docs/reports/PRODUCTION_PHASE_3_REPORT.md`](reports/PRODUCTION_PHASE_3_REPORT.md) |
| `PRODUCTION_PHASE_4_REPORT.md` | [`docs/reports/PRODUCTION_PHASE_4_REPORT.md`](reports/PRODUCTION_PHASE_4_REPORT.md) |
| `PRODUCTION_PHASE_5_REPORT.md` | [`docs/reports/PRODUCTION_PHASE_5_REPORT.md`](reports/PRODUCTION_PHASE_5_REPORT.md) |
| `RAG_EVALUATION_REPORT.md` | [`docs/reports/RAG_EVALUATION_REPORT.md`](reports/RAG_EVALUATION_REPORT.md) |
| `SECURITY_READINESS_REPORT.md` | [`docs/reports/SECURITY_READINESS_REPORT.md`](reports/SECURITY_READINESS_REPORT.md) |
| `docs/EVALUATION_HUMAN_REVIEW_GUIDE.md` | [`docs/reports/EVALUATION_HUMAN_REVIEW_GUIDE.md`](reports/EVALUATION_HUMAN_REVIEW_GUIDE.md) |
| `FINAL_ACCEPTANCE_REPORT.md` | [`docs/acceptance/FINAL_ACCEPTANCE_REPORT.md`](acceptance/FINAL_ACCEPTANCE_REPORT.md) |
| `PRODUCTION_ACCEPTANCE_CHECKLIST.md` | [`docs/acceptance/PRODUCTION_ACCEPTANCE_CHECKLIST.md`](acceptance/PRODUCTION_ACCEPTANCE_CHECKLIST.md) |
| `ODIRAG_CODEX_MASTER_EXECUTION_GUIDE.md` | [`docs/development/briefs/ODIRAG_CODEX_MASTER_EXECUTION_GUIDE.md`](development/briefs/ODIRAG_CODEX_MASTER_EXECUTION_GUIDE.md) |
| `PHASE_1_EXECUTION_PLAN.md` | [`docs/development/briefs/PHASE_1_EXECUTION_PLAN.md`](development/briefs/PHASE_1_EXECUTION_PLAN.md) |
| `docs/NEXT_SESSION_CHECKPOINT.md` | [`docs/development/checkpoints/NEXT_SESSION_CHECKPOINT.md`](development/checkpoints/NEXT_SESSION_CHECKPOINT.md) |
| `docs/QA_GOLD_CLOSURE_CHECKPOINT_20260815.md` | [`docs/development/checkpoints/QA_GOLD_CLOSURE_CHECKPOINT_20260815.md`](development/checkpoints/QA_GOLD_CLOSURE_CHECKPOINT_20260815.md) |
| `docs/superpowers/specs/*.md` (5 files) | [`docs/development/specs/`](development/specs/) |
| `docs/superpowers/plans/*.md` (2 files) | [`docs/development/plans/`](development/plans/) |

`QA_GOLD_CLOSURE_CHECKPOINT_20260815.md` contains SHA-256 values of files as they were on
2026-08-15; those values describe that date and were not recomputed.

## Removed files

| Path | Why | Replacement |
|---|---|---|
| `backend/coverage.json` | Coverage output generated on a Windows workstation on 2026-08-04 (coverage.py 7.15.3; 7,870 statements, 82 %) and committed by mistake in `ad1e94b`. Nothing read it. Because `.dockerignore` did not exclude it, `COPY backend` also shipped it in the backend image. It is **not** the source of whitepaper metric M6 (20,918 statements, 87 %), which was measured on a fresh run. | Regenerate with `make coverage` or `pytest --cov=app --cov-report=json`; CI uploads `coverage.xml` as an artifact. `.gitignore`, `.dockerignore` and the hygiene check now exclude coverage output. The file remains in Git history. |

## Deferred moves

These moves are planned but not made yet, because another workstream edits the files or code
depends on the path.

| File | Planned location | Blocker |
|---|---|---|
| `IMPLEMENTATION_STATUS.md` (606 lines, append-only log) | `docs/development/IMPLEMENTATION_LOG.md`, with a short current-status section kept at the root or folded into `PRODUCTION_READINESS_REPORT.md` | Parallel workstreams append to it; move once no open branch edits it. |
| `docs/COZE_BATCH_WORKFLOW_BUILD_SPEC.md`, `docs/coze_batch_test_cases/` | `docs/integrations/coze/` | `backend/tests/unit/test_coze_batch_samples.py` reads the cases by path; move together with that test. |
| `docs/learning/TEN_MINUTE_DEFENSE_SCRIPT.md`, `COMMON_TECHNICAL_QUESTIONS.md` | `docs/development/` | Presentation material rather than system documentation; low priority, no dependency. |

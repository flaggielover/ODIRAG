# Whitepaper fact-check register

Internal register behind `ODIRAG_2.0_Technical_Whitepaper_EN.pdf`. Every architecture statement
and number in the whitepaper must trace to a row here. Baseline: master
`883016d6b1d4a5bfc6521054481f223e0bb651e5` (merge of PR #9, 2026-12-12).
File paths in this register are paths at that baseline. Historical reports that were later moved
out of the repository root are listed with their current location in
[`docs/README.md`](../README.md#relocated-files); only their relative links were updated by the move.

Status classes used in the document:

| Code | Meaning |
|---|---|
| **LIVE** | Implemented and on the default runtime path. |
| **OFF** | Implemented and tested, off by default (switch or not wired into `ChatService`). |
| **ACCEPTED-LIMITED** | Implemented and accepted in review, but not validated in a real environment (real model, real Qdrant, independent annotation, legal review). |
| **PLANNED** | Not implemented. Roadmap only. |

Verification levels: **CI** = GitHub Actions log on the stated commit; **LOCAL** = re-run in this
session on a clean checkout of the baseline; **SRC** = read in source; **DOC** = archived repository
document (cited by path).

## 1. Verified metrics

| # | Metric | Value | Environment | Verification | Source |
|---|---|---|---|---|---|
| M1 | Backend tests, SQLite | 2214 passed / 18 skipped / 6 xfailed | GitHub Actions `ubuntu-24.04`, Python 3.12, job "Backend quality and tests", run 48989646573, commit 883016d | CI + LOCAL (identical result, Python 3.12, 161 s) | CI log; local run |
| M2 | Backend tests, PostgreSQL 16 + Redis 7 | 2224 passed / 8 skipped / 6 xfailed | job "Backend on PostgreSQL 16", run 48990363837, `postgres:16-alpine` and `redis:7-alpine` services pinned by digest | CI | CI log; `.github/workflows/postgres-integration.yml` |
| M3 | Frontend unit tests (Vitest) | 62 / 62 in 9 files | CI job "Frontend lint and build", commit 883016d | CI + LOCAL | CI log; local `npx vitest run` |
| M4 | Playwright E2E | 10 passed / 1 skipped | same CI job (Chromium) | CI | CI log |
| M5 | Master CI on 883016d | 4/4 jobs success (Backend quality and tests, Backend on PostgreSQL 16, Frontend lint and build, Container build) | GitHub check-runs API | CI | `gh api .../commits/883016d.../check-runs` |
| M6 | Backend coverage | 87 % (statements + branches; 20 918 statements, 5 512 branches) | SQLite run, `pytest --cov=app` | CI + LOCAL | CI log "TOTAL ... 87%"; local coverage.json |
| M7 | ODIRAG 2.0 development commits | 137 non-merge commits in `d85b954..883016d` (PR #5: 52, #10: 12, #6: 22, #7: 13, #8: 14, #9: 24) | git | LOCAL | `tools/collect_stats.py` → `data/repo_stats.json` |
| M8 | Repository history | 198 commits (189 non-merge); first commit 2026-08-04 | git | LOCAL | `data/repo_stats.json` |
| M9 | PRs #5–#10 | all merged: #5 2026-12-11; #10, #6, #7, #8, #9 2026-12-12 (merge order #10 → #6 → #7 → #8 → #9) | GitHub pulls API | CI/API | `gh api repos/.../pulls?state=all` |
| M10 | Backend test growth on master (SQLite CI job) | 959 (e3bac84) → 1046 (77c3a4f) → 1583 (1b1af4e) → 1729 (7f43da1) → 1791 (ad79ee5) → 2214 (883016d) | CI logs of each merge commit | CI | check-runs per merge commit |
| M11 | Earlier checkpoints | 120 tests (Phase 15 checkpoint); 518 (attachment closure, 2026-08-15); 531 (production acceptance era) | historical documents | DOC | `CHANGELOG.md`, `FINAL_ACCEPTANCE_REPORT.md`, `README.md` (pre-2.0) |
| M12 | Code size | see `data/repo_stats.json` (cloc 1.98, `git archive 883016d`) | — | LOCAL | `tools/collect_stats.py` |
| M13 | DB schema | 27 tables, 15 Alembic migrations (head `0015_evaluation_execution_lease`) | — | SRC | `backend/app/models/*`, `backend/alembic/versions/` |
| M14 | HTTP route handlers | 88 decorated handlers in `backend/app/api/routes/` | — | SRC | grep `@router.<verb>` |
| M15 | Frontend | 14 views, 23 `.vue` files, Vue 3 + TypeScript + Vite | — | SRC | `frontend/src/router`, `frontend/src/views` |

Rule: test counts are reported as counts. They are never presented as a quality multiplier.

## 2. Performance (all offline benchmarks, synthetic data, 4 vCPU cloud container)

| # | Change | Before → after | Conditions | Source |
|---|---|---|---|---|
| P1 | BM25 postings scorer (425b8bb) | 30 k chunks: median 535 → 9.0 ms, p95 677 → 13.5 ms; retained memory 991 → 105 MB; identical ranked results (result digest equal) | synthetic Zipf CJK text, 60 queries, top-20 | `docs/v2/results/bm25_search_latency_v1.json` |
| P1b | its cost | build 3.70 → 5.45 s; build peak 991 → 1195 MB | same | `docs/v2/PHASE_1_5_VALIDATION.md` §G |
| P2 | BM25 rebuild in worker thread (7792cf6) | max event-loop stall at 30 k chunks 5 797 → 148 ms | synthetic | `docs/v2/results/bm25_rebuild_path_v1.json` |
| P3 | `list_indexed_chunks` selects columns | 12 k chunks 1.53 s → 0.16 s (median of 5) | local PostgreSQL 16.15 | same file |
| P4 | Redis embedding cache client reuse + MGET/pipeline (8ba1ba9) | cache hit median 0.72 → 0.32 ms; 2 000 texts cold 2.96 → 1.01 s, warm 1.59 → 0.54 s | Redis 7.0.15 loopback, deterministic provider | `docs/v2/results/embedding_cache_roundtrips_v1.json` |
| P5 | Shadow verifier moved to thread + memoised (7509523) | 8 000-char answer 10.6 s → 242 ms | offline | `PHASE_1_5_VALIDATION.md` §A.8 |

## 3. Architecture facts (SRC unless noted)

| Fact | Status | Source |
|---|---|---|
| FastAPI API, routers → services → repositories/provider protocols → infrastructure | LIVE | `ARCHITECTURE.md`; `backend/app/api/routes`, `services`, `repositories` |
| PostgreSQL = business source of truth; Qdrant = rebuildable vectors keyed by stable chunk IDs; Redis = embedding cache, Celery broker/result, rate limit; BM25 JSON snapshot = rebuildable artifact | LIVE | `ARCHITECTURE.md` |
| Runtime provider selection (embedding remote/deterministic; cache redis/memory; vector qdrant/memory; rerank remote/none/deterministic; LLM direct/coze; answer extractive/llm) | LIVE | `backend/app/config.py`, `runtime.py` |
| Production settings reject deterministic embeddings/rerank, memory cache/vector store; rate limit must be Redis | LIVE | `config.py` validators |
| Chat stages: routing → structured query (SQL/composite) → retrieval → rerank → evidence gate → evidence selection (grounding) → generation → citation validation → output safety → answer validation → persistence | LIVE | `rag/outcome.py::Stage`; `services/chat.py` |
| Query router: SQL (safe SQLAlchemy count templates, never model SQL) / RAG / composite | LIVE | `ARCHITECTURE.md`; `router/` |
| Retrieval modes BM25 / vector / hybrid (RRF k=60) / hybrid+rerank; defaults bm25_top_k 20, vector_top_k 20, rerank_top_k 8, final_top_k 5 | LIVE | `config.py`, `retrieval/engine.py` |
| Rerank failure policy open (default) or closed; failure recorded as `rerank_failed_open:<code>` warning | LIVE | `retrieval/engine.py` |
| Evidence sufficiency gate (min confidence 0.45, min hit contribution 0.08, min answer overlap 0.2) | LIVE | `config.py`, `rag/evidence.py` |
| Grounding checks: insufficient evidence, official source required, question coverage, conflicting evidence, superseded/outdated | LIVE | `rag/grounding.py` |
| Citations rebuilt from stored chunk/document records; generated text cannot introduce new URLs | LIVE | `ARCHITECTURE.md` |
| Output safety policy (URL/scheme/markdown image/HTML filtering; refusal reasons `unsafe_model_output`, `model_citation_invalid`) | LIVE | `rag/output_safety.py`; `IMPLEMENTATION_PROGRESS.md` §A |
| Every chat request (incl. failures) persists a trace with outcome, failure category, per-stage status | LIVE | `IMPLEMENTATION_PROGRESS.md` §C; `services/chat.py` |
| Untrusted-content (prompt-injection) screening: modes off/observe/enforce | OFF (default `off`) | `config.py`; `PHASE_1_5_VALIDATION.md` §D |
| Shadow answer verifiers (`lexical+rules-v0`) | OFF (default empty list) | `config.py` |
| Claim-level verifier `claims-rules-v2`, `hybrid-v2`, `llm-judge-v2`, NLI adapter | OFF + ACCEPTED-LIMITED (not wired into ChatService; NLI/LLM never run) | `docs/research/phase3/VERIFICATION_RESEARCH.md` |
| Adaptive retrieval (`backend/app/retrieval/adaptive/`) | OFF + ACCEPTED-LIMITED (simulated lexical experiment only; claim of superiority withdrawn) | `docs/research/phase4/ADAPTIVE_RETRIEVAL_RESEARCH.md` |
| Policy intelligence (`backend/app/policy_intelligence/`, `PolicyIntelligenceConfig.enabled=False`) | OFF + ACCEPTED-LIMITED (in-sample development results) | `docs/research/phase5/POLICY_INTELLIGENCE_RESEARCH.md` |
| Benchmark V2 schema, splits, leakage checks, shortcut audit, annotation tooling | LIVE as tooling; V2 human-annotated test set = 0 items (ACCEPTED-LIMITED) | `docs/v2/BENCHMARK_V2_SPEC.md`, `docs/research/phase2/` |
| Evaluation: production protocol default, async Celery runs, per-question checkpoints, resume, execution lease with token, stale sweep → interrupted, corpus version `bm25-retrieval-v2` | LIVE | `docs/v2/IMPLEMENTATION_PROGRESS.md`, `FINAL_STABILIZATION_REPORT.md` |
| Celery: acks_late, reject_on_worker_lost, prefetch 1, soft/hard time limits, visibility timeout; beat: alerts 300 s, stale evaluations 300 s, crawl recovery 60 s, source-discovery gap scan | LIVE | `tasks/celery_app.py` |
| Atomic crawl claim (`UPDATE ... WHERE status IN (pending, queued)`), stale recovery with max attempts | LIVE | `repositories/crawl.py` |
| Crawl task states (12): pending, queued, running, calling_coze, coze_running, normalizing, saving_documents, waiting_review, completed, partial_failed, failed, cancelled | LIVE | `models/source.py` CHECK constraint |
| SSRF policy: reject credentials/localhost/private IPs, DNS revalidation per redirect, streamed size limits; trusted DNS + pinned transport on discovery/attachment paths | LIVE | `ARCHITECTURE.md`, `SECURITY.md` |
| JWT access/refresh with user token version; rotation; replay/logout revocation | LIVE | `ARCHITECTURE.md` |
| Redis fixed-window rate limit, fail closed when Redis is unavailable | LIVE | `ARCHITECTURE.md` |
| Prometheus metrics (HTTP, DB, provider, RAG stage); persisted alerts with acknowledge/resolve | LIVE | `ARCHITECTURE.md`, `metrics.py` |
| Dev/demo Compose: postgres, redis, qdrant, backend, worker, scheduler, frontend, nginx | LIVE | `docker-compose.yml` |
| Production Compose adds private/edge networks, secret files, Redis auth, resource limits; monitoring stack prometheus, grafana, alertmanager, node-exporter, cadvisor, postgres-exporter, redis-exporter, blackbox-exporter | LIVE (production acceptance 2026-08-17, release v0.1.0-r6) | `deploy/production/compose.yml`, `deploy/production/monitoring/compose.yml`, `PRODUCTION_READINESS_REPORT.md` |
| ODIRAG 2.0 Research Preview is merged to master but **not deployed** | fact | `docs/v2/FINAL_STABILIZATION_REPORT.md` ("没有部署"); task boundary |
| Production acceptance (pre-2.0): single node, not HA; 100-question Gold run PARTIAL / QUALITY_GUARD FAIL-LIVE-QUALITY | fact | `README.md` (pre-2.0), `ROADMAP.md`, `EVALUATION.md` |

## 4. Research Preview results quoted (development data, never independent evaluation)

| Phase | Quoted result | Source |
|---|---|---|
| 2 | Legacy Gold refusal label predictable from question text alone: accuracy 0.99 (Wilson 0.95–1.00) vs majority 0.90; 98/100 questions quote a document title; candidate set v1 (61 items): 0.59 vs majority 0.87, 0 title mentions | `BENCHMARK_V2_RESEARCH.md` §0, §3 |
| 3 | Held-out v2 (exposed), same gate on both sides: gate+claims-rules-v2 35/45 vs lexical+rules-v0 24/45, McNemar p = 0.00098 | `VERIFICATION_RESEARCH.md` §12.4 |
| 3 | FAR/FRR per set, held-out v2: lexical+rules-v0 11/25, 10/20; claims-rules-v2 alone 3/25, 1/20; gate+claims-rules-v2 3/25, 7/20 | §12.3 |
| 4 | Fair controls: fixed k=10, 40 candidates/channel completes 30/30 (document chunking); claim that adaptive beats fixed is withdrawn; +iterative vs exactly matched control at k=5: 0/6, p = 0.031 | `ADAPTIVE_RETRIEVAL_RESEARCH.md` §10 |
| 4 | Budgets: max_backend_calls 8, latency 2000 ms, max_rounds 2, max_subqueries 4, top-k range [3, 10] | §2 |
| 5 | Fact states stated/derived/unknown; repeal only from explicit, definite, whole, same-identity, dated statements; 15-day validity window; regression set 25 cases / 44 expectations (synthetic, constructed) | `POLICY_INTELLIGENCE_RESEARCH.md` §1, §11 |
| DG | Two master files with 90 excerpts withheld as `withheld:sha256:<hex>` and byte-exactly restorable; restore never automatic, needs `--authorized-local-use`; archive-extract refuses under CI; no history rewrite | `docs/governance/DATA_GOVERNANCE.md` §0, §7, §12–14 |

## 5. Facts added during drafting (SRC unless noted)

| Fact | Status | Source |
|---|---|---|
| Coverage figure M6 is the pytest-cov TOTAL with `branch = true` (statements and branches combined); it is never presented as statement-only coverage | fact | `backend/pyproject.toml` `[tool.coverage.run]`; CI log |
| Out-of-the-box defaults: `rerank_provider = "none"` (rerank stage skipped with warning `rerank_provider_disabled`), `rerank_failure_policy = "open"`, `answer_provider = "extractive"`, `embedding_provider = "remote"` (1536 dimensions), `llm_provider = "direct"`; production `.env.example` keeps rerank none and answer extractive | LIVE | `backend/app/config.py`; `deploy/production/.env.example` |
| Accepted v0.1.0-r6 deployment used remote embedding, rerank and LLM providers | DOC | `README.md` (pre-2.0), `PRODUCTION_READINESS_REPORT.md` |
| Chunking: target 800, min 160, max 1,200, overlap 120 characters; heading-aware splitter | LIVE | `config/chunking.yaml`; `backend/app/chunking/heading.py` |
| Attachment text is indexed as chunks of the parent document; attachments have a dedicated service and a back-fill script | LIVE | `services/indexing.py`, `repositories/indexing.py` (`list_indexable_attachments`); `scripts/process_attachments.py` |
| Indexing runs in the API process on request (re-index endpoint); BM25 rebuild runs in a worker thread off the event loop | LIVE | `api/routes/`; `services/indexing.py`; commit 7792cf6 |
| Index consistency monitor: flags vector hits missing from BM25, present with different content, or from another embedding space; warning only, never alters results | LIVE | `backend/app/corpus/consistency.py`; `retrieval/engine.py` |
| `QdrantPointCountMismatch` is a fixed-count Prometheus alert, distinct from the consistency monitor | LIVE | `deploy/production/monitoring/` rule files |
| 14 console views: Activity, Chat, CrawlTaskDetail, CrawlTasks, Dashboard, DocumentDetail, Documents, Evaluations, Experiments, Login, Monitoring, Reviews, SourceDiscovery, Sources | LIVE | `frontend/src/views/` |
| Parsers: html, pdf, docx, xlsx, text, zip_metadata; OCR is a Protocol only, no engine bundled | LIVE / PLANNED (OCR engine) | `backend/app/parsers/` |
| Monitoring: 9 Prometheus scrape jobs; 33 alert rules in 8 files; Alertmanager receiver `internal-audit` only; monitoring UIs bound to loopback | LIVE (accepted pre-2.0) | `deploy/production/monitoring/` |
| 15 `odirag_*` metric families (Counter/Histogram/Gauge registrations) with bounded labels | LIVE | `backend/app/metrics.py` |
| In-app alerts: statuses open/acknowledged/resolved; severities info/warning/high/critical; 6 types (high_failure_rate, index_failures, service_unavailable, latency_regression, evaluation_regression, abnormal_cost); refreshed every 300 s by Celery beat | LIVE | `services/observability.py`, `tasks/celery_app.py` |
| Probes: `/health/live`; `/health/ready` fails closed with 503; `/api/system/health` reports degraded with 200 | LIVE | `api/routes/health.py` |
| Error envelope: AppError, 422 validation, 409 IntegrityError, 503 `PROVIDER_UNAVAILABLE`, 502 `PROVIDER_INVALID_RESPONSE`, 500 unexpected; `X-Request-ID` set by `RequestContextMiddleware` | LIVE | `backend/app/errors.py`, `backend/app/main.py`, `backend/app/logging.py` |
| Start-up guards (staging/production): JWT secret ≥ 32 chars and not placeholder, debug off, no plaintext admin password, rate limit on and Redis-backed, official HTTPS Brave endpoint, no deterministic/memory providers | LIVE | `config.py::validate_security` |
| Adaptive retrieval defaults: all flags false; base_top_k 5, range 3–10, candidate_k 20, rrf 60, max_subqueries 4, max_variants 2, max_rounds 2, max_backend_calls 8, latency 2000 ms, max_backend_errors 1, sufficiency 0.6, MMR diversity weight 0.3, max 2 chunks per document | OFF | `retrieval/adaptive/controller.py::AdaptiveRetrievalConfig` |
| Release workflow: hash-locked pip, `pip check`, ruff/black/mypy/pytest, integrity tests, `npm audit` (high, runtime), lint/type-check/test/build, release lifecycle test, compose/nginx; immutable tag enforcement, GHCR push, digest and attestation verification, SPDX SBOM | LIVE | `.github/workflows/release.yml` |
| Production deploy: `workflow_dispatch` deploy or rollback on a self-hosted runner; `verify_loaded_release` checks runtime env, compose, images, migration head, Nginx, integrity, optional provider check (`production_grounded_rag`, `production_out_of_scope_refusal`) | LIVE (accepted pre-2.0) | `.github/workflows/production-deploy.yml`; `deploy/production/` scripts |
| Accepted v0.1.0-r6 runtime (pre-2.0): single node, 8/8 application services healthy, 182 documents, 821 chunks, 60 parsed attachments | DOC | `PRODUCTION_READINESS_REPORT.md` (runtime and data section); `README.md` (pre-2.0) |
| Last 100-question Gold evaluation: `GOLD_EVALUATION_QUALITY=PARTIAL`, `QUALITY_GUARD=FAIL-LIVE-QUALITY`; all 10 refusal questions refused safely, 32 of 90 supported questions refused | DOC | `EVALUATION.md` (Gold results section) |
| Final stabilisation: ten technical-debt items TD-01..TD-10 (TD-10 in §7.3) and the list of validations that need external resources | fact | `docs/v2/FINAL_STABILIZATION_REPORT.md` |

## 6. Visual material

| Item | Data | Source |
|---|---|---|
| Figures 1–27 | Architecture and behaviour diagrams drawn from the facts above; examples in Figures 8, 11, 13, 17, 18, 19 and 26 are synthetic and labelled illustrative | `diagrams/src/*.py`, `diagrams/catalog.json` |
| Chart 1 test growth | M10, M11 | CI logs; archived documents |
| Chart 2 commits per PR | M7 | `data/repo_stats.json` |
| Charts 3–4 code size, languages | M12 (cloc 1.98, `git archive 883016d`) | `data/repo_stats.json` |
| Chart 5 performance | P1–P5 | `docs/v2/results/*.json`, `docs/v2/PHASE_1_5_VALIDATION.md` |

## 7. Explicitly excluded from the whitepaper

- Production domain, server paths, image digests, credentials, environment values.
- Any corpus text, document title, document number or personal name from the corpus or from
  historical Git objects. All examples in the whitepaper are synthetic and labelled.
- Production load, user counts, commercial outcomes, or any model evaluation that was not run
  (NLI, LLM judge, dense-channel adaptive retrieval).

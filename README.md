# ODIRAG

**An enterprise-grade intelligent RAG platform for official documents. It answers only from
verified evidence and, when the evidence is not enough, refuses with a stated reason instead of
guessing.**

> **Technical whitepaper:** [`ODIRAG_2.0_Technical_Whitepaper_EN.pdf`](docs/whitepaper/dist/ODIRAG_2.0_Technical_Whitepaper_EN.pdf)
> (35 pages, 27 diagrams, 5 charts) · shorter introductions in
> [`PROJECT_INTRODUCTIONS.md`](docs/whitepaper/intro/PROJECT_INTRODUCTIONS.md).
> The whitepaper and the figures below describe the engineering baseline `883016d` (2026-12-12).
> The Design 2.0 console (pull requests #11 and #12) was merged after that baseline and is not yet
> covered; product screenshots will be added once Design 2.0 is finalised.

## Overview

ODIRAG (Official Document Intelligence and Retrieval-Augmented Generation) answers questions from
high-trust sources such as government notices and industrial policy. It covers the whole path:
registering and crawling sources, parsing, human review, versioning, indexing, hybrid retrieval,
evidence-checked answers with citations, evaluation and operations. Every answer, refusal and
error leaves a persisted trace, so any result can be explained after the fact.

ODIRAG is an engineering project. Features are delivered behind explicit status labels, and
benchmarks and offline experiments are quality-assurance tools for deciding what to switch on.
Version 2.0 is merged and verified in CI; it has **not yet been released or deployed**.

## Why this problem exists

For official documents a fluent but wrong answer is worse than no answer: a wrong date, issuer or
validity period can mislead a decision. A typical retrieval-augmented generation (RAG) system
answers from whatever it retrieved. ODIRAG instead checks that the retrieved evidence is relevant,
official, current and consistent before answering, rebuilds citations from stored records rather
than from model text, and treats a refusal that names its reason as a correct result.

![Answer only from verified evidence: question, hybrid retrieval, evidence gate, grounding, then a cited answer or a typed refusal, both persisted as a trace.](docs/readme/figures/readme01_answer_contract.png)

## Results at a glance

> **Strongest engineering evidence.** The default answer path (hybrid retrieval, evidence gate,
> grounding and rebuilt citations) is pinned down by 2,214 backend tests on SQLite and 2,224 on
> PostgreSQL 16 + Redis 7, with 87% statement-and-branch coverage, at commit `883016d`. An earlier
> version of this path passed live production acceptance as `v0.1.0-r6`. Neither fact measures
> answer quality, which is reported separately below.

| Result | Evidence type | Current status |
|---|---|---|
| Evidence-checked answers with typed refusals and persisted traces | CI-verified; earlier version live-accepted (`v0.1.0-r6`) | On by default |
| Restricted corpus text withheld by hash, guarded by a failing test | CI-verified | On by default |
| BM25 search 59× faster at the median (535 → 9.0 ms), identical rankings, 9.4× less memory | Offline benchmark, 30,000-chunk synthetic corpus | Merged; not a production measurement |
| Claim-level verification correct on 35 of 45 items against 24 (McNemar p = 0.00098) | Development set, synthetic and seen during development | Off by default |
| Adaptive retrieval did not beat a larger fixed search | Offline experiment, negative result; earlier claim withdrawn | Off by default |
| Answer quality on the real corpus | Gold run 16, pre-2.0, 100 questions | **Partial**: 10/10 out-of-scope refused, but 32/90 answerable also refused |
| Release and deployment of 2.0 | — | Not released or deployed |

## Status at the engineering baseline

![Status board: capabilities on by default, merged and CI-verified, off-by-default modules, and the planned order before production deployment.](docs/readme/figures/readme02_status_board.png)

| | |
|---|---|
| **ODIRAG 2.0** | Merged to `master`; at baseline `883016d` CI passed (2,214 backend tests on SQLite, 2,224 on PostgreSQL 16 + Redis 7, 87% statement-and-branch coverage; 62 Vitest tests and 10 Playwright journeys). **Not yet released or deployed.** |
| **Before production** | Production deployment follows core capability integration, real-model validation, human-annotated evaluation and staging acceptance. |
| **Last accepted deployment** | Release `v0.1.0-r6` (pre-2.0): single node, 8/8 application services healthy, 182 documents, 821 chunks, 60 parsed attachments, remote embedding, rerank and LLM providers. |
| **Answer quality** | The latest 100-question Gold evaluation (pre-2.0, same corpus, run before the production embedding migration) was recorded as *partial*: all 10 out-of-scope questions were refused safely, but so were 32 of 90 answerable ones; the separate answer-quality guard failed. Healthy services do not mean good answers; this gap is open. |
| **Architecture** | Single-node recovery (backups, point-in-time recovery, verified rollback), not high availability. |

Capabilities carry one of four statuses throughout the documentation: **on by default** (default
runtime path), **off by default** (implemented and tested, not switched on), **not validated in a real
environment**, and **planned**.

## What it does

| Area | Highlights | Status |
|---|---|---|
| Ingestion | Registered sources, crawler hardened against server-side request forgery (SSRF): public addresses only, DNS re-checked on redirects, streamed size limits; HTML, PDF, DOCX, XLSX, text and ZIP-metadata parsers; exact and SimHash de-duplication; immutable document versions with lineage | On by default |
| Review | Rule filter, LLM review with a versioned prompt and strict schema, manual review in the console; a document waits rather than being auto-approved when the model is unavailable | On by default |
| Indexing | Heading-aware chunks with stable, versioned IDs; Qdrant vectors and a BM25 snapshot derived from PostgreSQL and rebuildable | On by default |
| Retrieval | BM25 + vector search fused by Reciprocal Rank Fusion, validated reranking with a fail-open or fail-closed policy, no silent single-channel fallback | On by default |
| Answers | Evidence-sufficiency gate, grounding (official, current, non-conflicting sources), extractive answers by default, optional LLM answers bound to selected chunk IDs, citations rebuilt from stored records, typed refusals | On by default |
| Structured questions | Deterministic routing to fixed SQL templates (never model-written SQL), or SQL + RAG | On by default |
| Evaluation | Asynchronous runs on the production chat path with checkpoints, leases and resumption; experiments and regression comparison; Benchmark V2 leakage-aware splits and self-checks | On by default (Benchmark V2 test split not yet annotated) |
| Operations | Request IDs, 15 Prometheus metric families, readiness probes, structured errors, 33 Prometheus alert rules, in-app alerts, backup and point-in-time recovery (PITR) scripts, immutable releases with SPDX software bills of materials (SBOMs), transactional deploy and rollback | On by default |
| Data governance | Inventory, classification and hash-based withholding of restricted corpus text, with byte-exact local restore for authorised use | On by default |
| Research Preview | Claim-level answer verification, adaptive retrieval, policy intelligence (dates, validity, repeal) | Off by default |
| Prompt-injection screening | Untrusted-content policy for retrieved text (observe / experimental enforce modes) | Off by default |

*Research Preview* is a release stage, not an academic programme: merged, tested features that stay
off until they are validated in a real environment.

## Architecture

![ODIRAG global system architecture at baseline 883016d.](docs/whitepaper/diagrams/png/fig01.png)

*Operators use the Vue console behind Nginx. The API and the Celery worker host the same
application services. PostgreSQL 16 is the source of truth (27 tables, 15 migrations); Redis 7,
Qdrant and the BM25 snapshot can be rebuilt from it. Embedding, rerank and LLM providers sit
behind protocols. Figure from the whitepaper, at baseline `883016d` (14 console views).*

Routers call application services, services call domain logic, and only repositories and provider
adapters touch infrastructure. See [`ARCHITECTURE.md`](ARCHITECTURE.md) and chapter 2 of the
whitepaper.

## How a question is answered

![End-to-end flow from question to answer, with the typed outcome of each stage.](docs/whitepaper/diagrams/png/fig06.png)

*Each stage passes evidence forward or ends the request with a typed outcome. In the default
extractive mode the three LLM-only checks are recorded as skipped. Chapters 3, 5 and 7 of the
whitepaper describe retrieval, the evidence gate and verification in detail.*

## Measured engineering improvements

![Before and after values for nine offline benchmarks, including the slower BM25 index build.](docs/whitepaper/charts/png/chart05_performance.png)

*Offline benchmarks on synthetic data in a 4-vCPU cloud container. BM25: synthetic
Zipf-distributed CJK text, 60 queries, top-20, identical ranked results. `list_indexed_chunks`:
local PostgreSQL 16, median of 5. Embedding cache: Redis 7 on loopback with a deterministic
provider. Shadow verifier: one 8,000-character answer. These are not production measurements; the
slower index build is the cost of the faster search.*

## Quality gates and release

![Automated tests, CI/CD and release quality gates.](docs/whitepaper/diagrams/png/fig24.png)

*CI runs on pushes to `master` and on pull requests, with the PostgreSQL integration suite on
backend pull requests. A version tag re-runs the gate before images are built, pinned and given an
SBOM; deployment is manual and transactional. Counts are from CI on commit `883016d`.*

## Evidence levels and claim boundary

![Evidence levels behind ODIRAG claims, each with what it cannot support.](docs/readme/figures/readme03_evidence_levels.png)

| Evidence level | What it checks | Status | Entry point |
|---|---|---|---|
| Live-accepted | Production acceptance of `v0.1.0-r6` | Accepted 2026-08-17 (pre-2.0) | [Production readiness report](PRODUCTION_READINESS_REPORT.md) |
| CI-verified | Tests, type checks, migrations, container and release gates | Passing at `883016d` | [CI workflows](.github/workflows/) · whitepaper chapter 10 |
| Measured offline | Performance and behaviour on synthetic data, conditions stated | Recorded | Whitepaper chapter 13 |
| Development sets | Research Preview evaluations | Synthetic, not independent | [`docs/research/`](docs/research/) · whitepaper chapter 11 |
| Open quality gap | Live answer quality on the real corpus | Partial | [`EVALUATION.md`](EVALUATION.md) |
| Fact register | Source and verification level of every number in the whitepaper | Maintained | [`FACT_CHECK.md`](docs/whitepaper/FACT_CHECK.md) |

A lower level never inherits the authority of a higher one: a passing test suite says nothing
about answer quality, and an offline benchmark says nothing about production load.

## Delivery timeline

![Delivery timeline from the first commit through v0.1.0-r6, the six ODIRAG 2.0 pull requests and the work merged after the baseline.](docs/readme/figures/readme04_delivery_timeline.png)

## Quick start

### One-command demo

Prerequisite: Docker Engine with Docker Compose v2.

```bash
sh scripts/start_demo.sh
```

```powershell
.\scripts\start_demo.ps1
```

This builds and starts PostgreSQL, Redis, Qdrant, the FastAPI backend, the Celery worker and
scheduler, the Vue console and Nginx. The API container applies Alembic migrations; the demo
initializer then seeds records and re-indexes the approved demo documents through the
authenticated API. Demo retrieval uses deterministic embeddings and reranking with real Qdrant
storage, so runs are reproducible.

- Console: `http://127.0.0.1:8080`
- API docs: `http://127.0.0.1:8000/api/docs`
- Health: `http://127.0.0.1:8000/api/system/health`

The demo administrator password is set locally through `ODIRAG_ADMIN_PASSWORD`; any bundled
default is for localhost development only. Production credentials are never stored in this
repository. The demo stack is a development environment: it does not reproduce the production
ingress, monitoring, backup or release workflow in [`deploy/production`](deploy/production).

### Host development

Backend:

```bash
cd backend
python -m pip install -e ".[dev]"
python -m alembic upgrade head
python -m uvicorn app.main:app --reload
```

Frontend:

```bash
cd frontend
npm ci
npm run dev
```

Put host-specific `ODIRAG_*` values in `backend/.env` or export them; Compose service names such
as `postgres`, `redis` and `qdrant` do not resolve from the host, so use `localhost` overrides.
Deterministic providers are for tests and demos only: staging and production settings refuse to
start with them, with a weak signing key, with debug enabled, with a plaintext admin password or
with rate limiting off.

Optional integrations need separately supplied credentials and approved network access:

- **Coze crawl workflow:** `COZE_ENABLED`, `COZE_LEGACY_API_URL`, `COZE_BATCH_API_URL`,
  `COZE_API_TOKEN`, `COZE_DEFAULT_CONTRACT`, `COZE_TIMEOUT_SECONDS`, `COZE_MAX_RETRIES`
  (`ODIRAG_COZE_*` aliases are accepted). Build notes:
  [`docs/COZE_BATCH_WORKFLOW_BUILD_SPEC.md`](docs/COZE_BATCH_WORKFLOW_BUILD_SPEC.md); bounded live
  check: `python scripts/live_accept_coze_batch.py --source-column-id <column_id>`.
- **Source discovery:** `ODIRAG_SOURCE_DISCOVERY_PROVIDER=brave` with
  `ODIRAG_SOURCE_DISCOVERY_API_KEY`. Without a key the API returns a structured *unavailable*
  error; it never falls back to fixture candidates.

## Quality checks

```bash
cd backend
python -m ruff check app tests
python -m black --check app tests
python -m mypy app
python -m pytest --cov=app --cov-report=term-missing
```

```bash
cd frontend
npm run lint
npm run type-check
npm test
npm run build
```

CI runs these on pushes to `master` and on every pull request, plus Playwright journeys, a migration smoke test, a
PostgreSQL 16 + Redis 7 integration suite (on backend pull requests), Compose and Nginx validation, a release-transaction
fault-injection test and container builds. Version tags run the release gate (hash-locked
dependencies, `npm audit`, digest and attestation checks, SPDX SBOM). Test counts measure how much
behaviour is pinned down, not answer quality, which is evaluated separately.

`scripts/load_test.py` is a lightweight authenticated load test. Its targets (search P95 < 1.5 s,
chat P95 < 5 s, database P95 < 300 ms) are goals, not a production SLA.

## Repository map

| Reader question | Entry point |
|---|---|
| What is ODIRAG and what state is it in? | [Technical whitepaper](docs/whitepaper/dist/ODIRAG_2.0_Technical_Whitepaper_EN.pdf) · [introductions](docs/whitepaper/intro/PROJECT_INTRODUCTIONS.md) |
| How is the system structured? | [`ARCHITECTURE.md`](ARCHITECTURE.md) · [`API.md`](API.md) · [`docs/v2/`](docs/v2/) (2.0 design records, decision log, final stabilisation report) |
| Where does every number come from? | [Fact register](docs/whitepaper/FACT_CHECK.md) · [repository statistics](docs/whitepaper/data/repo_stats.json) |
| How is answer quality evaluated? | [`EVALUATION.md`](EVALUATION.md) · [`EXPERIMENTS.md`](EXPERIMENTS.md) · [`docs/research/`](docs/research/) (Research Preview reports) |
| How is it deployed, operated and recovered? | [`DEPLOYMENT.md`](DEPLOYMENT.md) · [`runbooks/`](runbooks/) · [production readiness report](PRODUCTION_READINESS_REPORT.md) |
| How are security and restricted data handled? | [`SECURITY.md`](SECURITY.md) · [data governance](docs/governance/DATA_GOVERNANCE.md) |
| What changed in the console after the baseline? | [Design 2.0 notes](docs/design-2.0/README.md) |
| What is planned, and what changed so far? | [`ROADMAP.md`](ROADMAP.md) · [`CHANGELOG.md`](CHANGELOG.md) · [`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md) · [`CONTRIBUTING.md`](CONTRIBUTING.md) |
| How were the figures made? | [README figures](docs/readme/README.md) · [whitepaper diagram library](docs/whitepaper/README.md) |
| Where are historical reports and development records? | [Documentation map](docs/README.md) (historical reports, acceptance records, AI development records, relocated files) |

Some historical reports and learning material are written in Chinese.

```text
backend/              FastAPI app, Alembic migrations, domain modules, tests
frontend/             Vue 3 + TypeScript operations console
config/               crawler, filter, prompt and chunking configuration
data/                 curated demo inputs and ignored generated artefacts
deploy/               local and single-node production topologies, monitoring
deployment/           container entrypoint, demo initializer, Nginx configuration
runbooks/             deployment, rollback, backup, recovery and incident procedures
scripts/              startup, seed, evaluation, governance, performance and load-test commands
docs/                 design records, Research Preview test reports, governance, whitepaper, README figures
.github/workflows/    CI, PostgreSQL integration, release and production deploy workflows
```

## Known limits and negative results

- ODIRAG 2.0 has not been released or deployed. Research Preview components are off by default
  and have not been validated with real models or a human-annotated test set; the human-annotated
  Benchmark V2 test split is still empty.
- Answer quality is open: the last live evaluation refused 32 of 90 answerable questions. The
  lexical evidence gate is the main source of these false refusals.
- Adaptive retrieval did not beat a larger fixed search in the offline experiment, so that claim
  was withdrawn and the module stays off.
- The faster BM25 search costs a slower index build (3.70 → 5.45 s on the synthetic corpus).
- No OCR engine is bundled for scanned PDFs (the interface exists).
- Alertmanager has an internal receiver only; no external notification channel is configured.
- Production is single-node recovery, not high availability.
- Git history still contains corpus text withdrawn from the current tree; rewriting it is an
  owner decision pending legal review.

See [`ROADMAP.md`](ROADMAP.md) and chapter 14 of the whitepaper for next steps.

## License

MIT. See [`LICENSE`](LICENSE).

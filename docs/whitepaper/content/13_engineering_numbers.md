# Engineering by the numbers

<p class="lede">Measured facts about the codebase and its development, each with its source and
conditions. Size and test counts describe the engineering effort; they are not quality claims.</p>

## Development history

The repository holds 198 commits (189 excluding merges) since its first commit on 2026-08-04: 52
in the first development period in August 2026, and 137 in the ODIRAG 2.0 cycle in December 2026.
ODIRAG 2.0 was six pull requests, each reviewed in several rounds and gated on CI: the foundation
(#5) merged on 2026-12-11; data governance (#10), Benchmark V2 (#6), claim verification (#7),
adaptive retrieval (#8) and policy intelligence (#9) followed on 2026-12-12. Research Preview work
stayed behind switches, so merging it did not change default behaviour.

::chart chart02_commits_per_pr

## Codebase size and stack

Measured with cloc on an archive of the baseline commit, the repository holds 710 files. Python
dominates: the backend (37,532 lines of code in 224 files), its tests (23,124 lines in 128 files)
and engineering scripts. The console adds 5,499 lines of Vue, TypeScript and CSS. About 143,000
lines in 127 Markdown and result files are design records, preview test reports and acceptance
evidence.

::chart chart03_code_size

::chart chart04_languages

| Layer | Technology |
|---|---|
| API and services | Python 3.11+ (CI on 3.12), FastAPI, Pydantic settings, SQLAlchemy 2 (async), Alembic |
| Background work | Celery worker and beat, Redis as broker and result backend |
| Storage | PostgreSQL 16 (source of truth), Qdrant (vectors), Redis 7 (cache, limits, queues), BM25 snapshot on a data volume |
| Console | Vue 3, TypeScript, Vite; Vitest and Playwright |
| Delivery | Docker Compose, Nginx, GitHub Actions, GHCR images, SPDX SBOMs |
| Operations | Prometheus, Alertmanager, Grafana and exporters; backup, point-in-time recovery and drill scripts |

## Verified performance improvements

Each foundation performance fix was benchmarked offline before and after the change, on
synthetic data, with results recorded in the repository; none is a production measurement.

::chart chart05_performance

The BM25 scorer change returned identical rankings; its cost, a slower build with a higher memory
peak (991 to 1,195 MB), is the last panel. Exact values and result files are in the fact register.

# Quality gates and operations

<p class="lede">Every change passes the same automated gates, every release is immutable and
verifiable, and the running system reports enough about itself to be operated without reading
code.</p>

## Automated quality gates

**The problem.** With a crawler, parsers, two retrieval channels, evidence rules, two answer modes,
migrations, a console and deploy scripts, no single test type catches every break: type errors,
schema drift, a broken migration, a console regression, a deploy that fails halfway.

**The design.** Four GitHub Actions workflows form a chain:

::fig fig24

- **CI** on pushes to master and every pull request: Ruff, Black, Mypy; a migration smoke test; pytest with
  coverage; integrity-verifier tests; ESLint, `vue-tsc`, Vitest and Playwright journeys; a
  production build; `bash -n` on every script; a fault-injection test of the release transaction;
  Compose and Nginx validation; both images built, the backend smoke-tested as non-root.
- **PostgreSQL integration**: a migration round trip and the full backend suite against real
  PostgreSQL 16 and Redis 7 services.
- **Release** on a version tag: the gate again from hash-locked dependencies (plus `npm audit`),
  refusal to overwrite an existing tag, image push, digest and attestation checks, and a validated,
  checksummed SPDX SBOM.
- **Production deploy**, manual, on a dedicated runner: recover any unfinished transaction, check
  data integrity, switch, restore the previous release on failure, and verify live (digests,
  migration head, Nginx, integrity, one grounded answer and one out-of-scope refusal).


::chart chart01_test_growth

<div class="verified" markdown="1">
<span class="callout-head">Verified on the baseline commit</span>
All four CI jobs succeeded. Backend: 2,214 passed, 18 skipped, 6 expected failures (SQLite,
Python 3.12), and 2,224 passed, 8 skipped, 6 expected failures on PostgreSQL 16 + Redis 7.
Coverage 87% (statements and branches combined; 20,918 statements, 5,512 branches). Frontend: 62 of 62 Vitest tests and 10 Playwright
journeys passed (1 skipped). The SQLite suite and Vitest were re-run locally with identical results.
</div>

The test count grew from 959 after the first ODIRAG 2.0 merge to 2,214 after the sixth. It measures how much
behaviour is pinned down, not answer quality, which is evaluated separately (Chapter 11).

## Observability, error handling and degradation

**The problem.** When an answer is wrong or slow, operators need the stage, provider and request,
without logging user questions or secrets.

**The design.**

- **Correlation.** An `X-Request-ID` (accepted or generated) appears in JSON logs, error bodies and
  response headers.
- **Metrics.** Fifteen `odirag_*` metric families cover HTTP, database, provider calls and RAG stages, with
  bounded labels; query text, document IDs, request IDs, URLs and keys are never labels.
- **Probes.** `/health/live` checks the process; `/health/ready` fails closed with 503 unless every dependency is
  healthy; `/api/system/health` reports *degraded* with 200 for the console.
- **Structured errors.** Code, message, details and request ID: 422 validation, 409 conflict, 503 or
  502 for an unavailable or invalid provider, 500 otherwise.
- **Two alerting paths.** A monitoring Compose project (Prometheus, Alertmanager, Grafana, five
  exporter types, 33 rules in 8 files); and in-app alerts refreshed by Celery beat every five
  minutes (failure rates, index failures, unavailable services, latency and evaluation regressions,
  abnormal cost), acknowledged and resolved in the console.

::fig fig25 84

<div class="boundary" markdown="1">
<span class="callout-head">Boundaries</span>
Alertmanager has an internal receiver only; external notification delivery is blocked until an
authorised channel is configured. The monitoring stack was accepted on the pre-2.0 deployment.
</div>

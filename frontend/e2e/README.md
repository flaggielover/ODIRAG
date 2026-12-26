# Frontend end-to-end tests

The default Playwright suite is fixture-backed. It intercepts `/api/*` requests
inside the browser and verifies frontend routing, rendering, request payloads,
and critical interactions without requiring PostgreSQL, Redis, Qdrant, Celery,
or model providers.

Fixture-backed success is **not** evidence that a production integration works.
It verifies the browser application contract only.

## Fixture-backed suite

```powershell
npm install
npx playwright install chromium
npm run test:e2e
```

Expected result: all fixture-backed tests pass and the live-stack test is
reported as skipped.

## Live-stack acceptance gate

Start a complete stack with seeded, indexed knowledge that can answer the test
query with at least one citation. Then run:

```powershell
$env:E2E_LIVE = '1'
$env:E2E_BASE_URL = 'https://odirag.example.com'
$env:E2E_USERNAME = '<acceptance-user>'
$env:E2E_PASSWORD = '<acceptance-password>'
$env:E2E_QUERY = '企业研发投入有哪些支持措施？'
npm run test:e2e -- e2e/live-stack.spec.ts
```

Expected result: one live-stack test passes. It performs real login and verifies
the dashboard, sources, documents, a cited chat answer, and monitoring without
request interception. An external `E2E_BASE_URL` disables Playwright's local
Vite `webServer`; the target must already be reachable.

### Hybrid retrieval probe

Choose an indexed RAG question with known lexical and vector matches. The live test checks
the same query and trace ID, both retrieval channels, a non-refusal, and the document and
chunk of each citation in both final context and saved citations. A visible answer alone
can hide a stale worker. Keep traces, recordings and credentials private.

For the isolated seed_demo.py corpus only, set E2E_QUERY to 软件企业研发投入支持措施,
E2E_STARTERS=1 and the live variables above. Run
`npx playwright test e2e/live-stack.spec.ts e2e/live-starters.spec.ts --workers=1`.
Finish indexing **before** starting the API. A snapshot written by another process
does not refresh an already loaded index. Check each worker after an external rebuild.

On d96a403 the old gate passed with three citations but zero BM25 hits when the API
started before the snapshot was saved. The stronger gate failed on that worker. A new
worker loaded the snapshot and returned six BM25 and six vector hits. All three tests
passed there and both starter journeys passed twice more. This detects missing channel
results for this probe. It cannot prove that nonempty results share a generation.

The local run used deploy/local/compose.yml, PostgreSQL 16, Redis 7, Qdrant 1.14.1,
migration 0017, deterministic embedding and reranking, and extractive answers. Vite
proxied to a loopback API on an alternate port. The consistency CLI reported six
matching chunks and points. The Qdrant 1.19.0 client warned about server compatibility.
This remains a development run with demo data. Staging and live model quality are unverified.

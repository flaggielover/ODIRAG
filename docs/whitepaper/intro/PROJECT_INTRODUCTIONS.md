# ODIRAG — Project introductions

Ready-to-use English descriptions of ODIRAG 2.0 at several lengths. All facts match the technical
whitepaper (baseline commit `883016d`, December 2026) and its fact register
([`../FACT_CHECK.md`](../FACT_CHECK.md)). ODIRAG 2.0 has passed CI. It has **not** been released or
deployed, and every version below says so where status matters.

---

## 1. About 50 words

ODIRAG is an enterprise-grade RAG platform that answers questions from official documents only
when it has verified evidence, and refuses with a stated reason when it does not. It covers
crawling, review, versioning, hybrid retrieval, cited answers, evaluation and operations. Version
2.0 passes 2,214 backend tests in CI; it is not yet released or deployed.

---

## 2. About 200 words

ODIRAG (Official Document Intelligence and Retrieval-Augmented Generation) is a full-stack platform
for answering questions from high-trust sources such as government notices and industrial policy.
Its rule is simple: answer only from verified evidence, and say so when the evidence is not enough.

The platform covers the whole path. Registered sources are crawled through a client hardened against server-side request forgery (SSRF),
parsed, de-duplicated, reviewed by rules, a language model and humans, and kept as immutable
versions with lineage. Approved documents become chunks with stable IDs, indexed by BM25 and
Qdrant. Questions run through hybrid retrieval with Reciprocal Rank Fusion, optional reranking, an
evidence-sufficiency gate and grounding rules; citations are rebuilt from stored records, never
taken from model text. Every answer, refusal and error is traced.

The stack is FastAPI, Celery, PostgreSQL, Redis, Qdrant, a Vue 3 console and Nginx, with
Prometheus monitoring, backup and point-in-time recovery, immutable releases with software bills of materials (SBOMs) and
transactional deploy and rollback. ODIRAG 2.0 added reliability, security and performance fixes,
corpus data governance, a leakage-aware benchmark and three Research Preview modules (claim-level
verification, adaptive retrieval, policy intelligence) that are off by default. It passes CI with
2,214 backend tests and 87% statement-and-branch coverage, and has not yet been released or deployed.

---

## 3. About 500 words

**ODIRAG** is an enterprise-grade retrieval-augmented generation (RAG) platform for official
documents: government notices, industrial policy and similar sources where a confident wrong answer
is worse than no answer. Its design rule is to answer only from verified evidence and to refuse,
with a machine-readable reason, when the evidence does not support an answer. A refusal is treated
as a correct outcome, not an error.

**Engineering scope.** ODIRAG is a complete system rather than a retrieval demo. Registered sources
are crawled through a client that only reaches public addresses and re-checks DNS on every
redirect. Six parsers (HTML, PDF, DOCX, XLSX, text, ZIP metadata) feed cleaning and exact and
near-duplicate detection. Each change creates an immutable document version with lineage back to
its source and crawl task. A rule filter, a language-model review with a versioned prompt and strict
output schema, and manual review in the console decide what may be indexed; when the model is
unavailable, documents wait rather than being approved by default.

**Retrieval and answers.** Approved documents are split into heading-aware chunks with stable IDs.
Keyword (BM25) and semantic (Qdrant) search run under the same filters and are fused by rank. A
validated reranker fails open by default and records the degradation. An evidence gate checks that
every aspect of the question is supported, ignoring retrieval scores, and grounding keeps only
official, current, non-conflicting sources. Answers are extractive by default; in LLM mode the
model may cite only selected chunk IDs, and every citation is rebuilt from the stored record.

**Operations.** FastAPI and a Celery worker share one service layer around PostgreSQL, the single
source of truth (27 tables, 15 migrations); vectors and the keyword index are derived and
rebuildable. Long jobs claim work atomically, recover after restarts and can resume from checkpoints.
Request IDs, 15 Prometheus metric families, 33 alert rules, readiness probes, structured errors, backups
with point-in-time recovery, immutable releases with SPDX SBOMs and a transactional deploy with
rollback make the system operable without reading code. Staging and production refuse to start
with unsafe settings.

**ODIRAG 2.0.** Six reviewed pull requests (137 commits) added foundation work on reliability,
security and performance, corpus data governance, a leakage-aware evaluation benchmark, and
three Research Preview modules (a release stage: merged and tested, but off by default):
claim-level answer verification, adaptive retrieval and policy intelligence about issue dates,
validity and repeal. Measured offline, the new
BM25 scorer searches a 30,000-chunk synthetic corpus 59 times faster at the median with identical
results. CI on the baseline commit passes 2,214 backend tests with 87% statement-and-branch coverage.

**Boundaries.** ODIRAG 2.0 has not been released or deployed. The last accepted deployment
(pre-2.0) ran on a single node, and its 100-question quality evaluation was recorded as partial.
Research Preview modules have been evaluated only on synthetic development sets, and a
human-annotated test split is still to be built. The roadmap is to deploy the foundation with
every preview switched off, build that test split, and enable only what measurably helps.

---

## 4. GitHub README style

> **ODIRAG** — enterprise-grade intelligent RAG platform for official documents.
>
> Answers only from verified evidence, refuses with a reason when evidence is not enough, and
> traces every answer back to the source document version.

**Highlights**

- **End-to-end pipeline:** SSRF-safe crawling → parsing → de-duplication → human/LLM review →
  versioning → chunking → BM25 + Qdrant indexing.
- **Hybrid retrieval:** BM25 and vector search fused by Reciprocal Rank Fusion, validated
  reranking with fail-open/fail-closed policy, no silent fallback.
- **Evidence before answers:** evidence-sufficiency gate, grounding rules, citations rebuilt from
  stored records, typed refusals and a persisted trace for every request.
- **Operable:** FastAPI · Celery · PostgreSQL 16 · Redis 7 · Qdrant · Vue 3 · Nginx; Prometheus,
  alerts, point-in-time-recovery backups, immutable releases with SBOMs, transactional deploy and rollback.
- **Quality-gated:** 2,214 backend tests (87% coverage), Vitest and Playwright, PostgreSQL
  integration, release-transaction fault injection.
- **Research Preview (off by default):** claim-level verification, adaptive retrieval, policy
  intelligence. Research Preview is a release stage, not academic research.

**Status:** ODIRAG 2.0 passes CI and is not yet released or deployed.

```bash
sh scripts/start_demo.sh   # one-command demo on http://127.0.0.1:8080
```

---

## 5. Resume entry

**ODIRAG — Enterprise RAG platform for official documents** · Python, FastAPI, Celery,
PostgreSQL, Redis, Qdrant, Vue 3, Docker, GitHub Actions

- Built a full-stack, evidence-bound question-answering platform covering crawling, parsing,
  review, versioning, hybrid BM25 + vector retrieval with Reciprocal Rank Fusion, cited answers
  and typed refusals, with a persisted trace for every request.
- Designed PostgreSQL as the single source of truth (27 tables, 15 migrations) with rebuildable
  derived indexes, atomic task claims, recovery sweeps and checkpointed, resumable evaluation runs.
- Hardened security and delivery: SSRF-safe crawler, fail-closed start-up configuration guards,
  hash-locked dependencies, immutable releases with SPDX SBOMs and a transactional deploy with
  verified rollback.
- Delivered a six-pull-request 2.0 cycle (137 commits; merged, not yet deployed) adding data
  governance, a leakage-aware benchmark and three Research Preview modules; grew the backend
  suite from 959 to 2,214 tests across the cycle at 87% coverage and made BM25 search 59× faster at the median in
  an offline benchmark with identical results.

---

## 6. Three-minute spoken version (interview)

*About 440 words; roughly three minutes at a conversational pace.*

I'd like to talk about ODIRAG, a retrieval-augmented generation, or RAG, platform I built for
answering questions from official documents,
things like government notices and industrial policy.

The starting point was a simple observation. In this domain, a confident wrong answer is worse
than no answer. Most RAG demos retrieve a few passages, hand them to a model and return whatever
comes back. So I set one rule: the system answers only from verified evidence, and when the
evidence isn't enough, it refuses and says why. A refusal is a correct result, not a failure.

Making that rule real took a whole system. On the ingestion side, sources are crawled through a
client that can only reach public addresses. Documents are parsed, de-duplicated, reviewed by rules,
a language model and a human, and stored as immutable versions, so every passage can be traced back
to the page it came from. Only approved documents get indexed.

On the question side, keyword search and vector search both run on every question and are fused by rank,
because their scores aren't comparable. Then an evidence gate checks that every part of the question
is actually covered, and grounding rules keep only official, current sources. The model never
writes its own citations; they're rebuilt from the database. Every answer, refusal or error leaves
a trace, so what happened can always be explained.

Underneath, it's FastAPI and Celery around PostgreSQL as the single source of truth, with Redis and
Qdrant as rebuildable infrastructure, a Vue console, monitoring and alerts, and a release process
with immutable images, SBOMs and a transactional deploy that rolls back on failure.

The latest cycle, version 2.0, was six reviewed pull requests. The foundation work fixed
reliability, security and performance issues. For example, rewriting the BM25 scorer made search
fifty-nine times faster in an offline benchmark, with identical results. I also built data
governance to withdraw copied document text from the repository, and a benchmark that checks
itself for leakage. That one mattered: auditing our old question set, a classifier that only read
the question text could predict refusals with ninety-nine percent accuracy, well above the
ninety percent you get by always guessing the common answer. The set was rewarding wording, not
evidence use.

What I'm most careful about is honesty on status. Version 2.0 passes CI with over two thousand
backend tests, but it hasn't been deployed yet. Three preview modules are merged but switched off,
and when an experiment showed adaptive retrieval didn't beat a simply larger fixed search, I
withdrew that claim. The next step is a human-annotated test set, and then enabling only what
measurably helps.

Thank you. I'm happy to go deeper into any part.

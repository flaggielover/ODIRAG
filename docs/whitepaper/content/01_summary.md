# Executive summary

<p class="lede">ODIRAG is a full-stack platform for answering questions from official documents
(Chinese government notices, industrial policy and similar high-trust sources) with evidence. It covers the
whole path from source registration and crawling to parsing, human review, versioning, indexing,
hybrid retrieval, evidence-checked answers with citations, evaluation and operations.</p>

The design rule is simple to state and demanding to build: **answer only from verified evidence,
and say so when the evidence is not enough.** A refusal that names its reason is a correct result,
not a failure, and every answer, refusal and error leaves a persisted trace of the documents
retrieved, the passages used and the checks passed.

ODIRAG 2.0 is the second major development cycle. It added six bodies of work, each a reviewed pull
request: foundation work on reliability, security and performance; corpus data
governance; a leakage-aware evaluation benchmark (Chapter 11); claim-level answer verification; adaptive
retrieval; and policy-specific reasoning about issue dates, validity and repeal. The last three are
a **Research Preview**, a release stage rather than an academic programme: merged, tested and
documented, but off by default until validated in a real environment.

<div class="kpis">
<div class="kpi"><b>2,214</b><span>backend tests passed in CI on the baseline commit (SQLite; 2,224 on PostgreSQL 16 + Redis 7)</span></div>
<div class="kpi"><b>87%</b><span>backend coverage, statements and branches combined (20,918 statements)</span></div>
<div class="kpi"><b>137</b><span>commits in six reviewed ODIRAG 2.0 pull requests</span></div>
<div class="kpi"><b>27</b><span>tables behind 15 Alembic migrations; PostgreSQL is the source of truth</span></div>
</div>

## What the platform does

- **Ingests official sources safely:** a crawler hardened against server-side request forgery (SSRF); HTML, PDF, DOCX, XLSX, text and
  ZIP-metadata parsers; de-duplication; immutable document versions with lineage.
- **Indexes only what a reviewer approved:** heading-aware chunks with stable identities, embedded
  into Qdrant (a vector database) and indexed for BM25 keyword search.
- **Retrieves through two channels:** keyword (BM25) and semantic (vector) search merged by
  position (Reciprocal Rank Fusion), optionally reordered by a reranker model, every step recorded.
- **Gates answers on evidence:** an evidence-sufficiency gate and grounding rules decide whether to
  answer; citations are rebuilt from stored records, never taken from model text.
- **Runs as an operable system:** FastAPI, Celery, PostgreSQL, Redis, Qdrant, a Vue 3 console and
  Nginx, with metrics and alerts, backup and point-in-time recovery, immutable releases with software bills of materials (SBOMs),
  and transactional deploy and rollback.

## How to read status in this document

Every capability carries one of four statuses, used consistently in text, tables and diagrams
(solid lines and green marks for live paths; dashed lines and amber or violet marks otherwise).

<div class="keep" markdown="1">

| Status | Meaning |
|---|---|
| {LIVE} | Implemented and on the default runtime path. |
| {OFF} | Implemented and tested, but switched off by default or not called by the chat service. |
| {LIMITED} | Implemented and accepted in review, but not yet validated in a real environment (a real model, real annotation or legal review). |
| {PLANNED} | Not implemented. Roadmap only. |

</div>

<div class="boundary" markdown="1">
<span class="callout-head">Current boundary</span>
ODIRAG 2.0 is merged to master and passes CI. It has **not** been released or deployed. The last
accepted deployment is release v0.1.0-r6 (pre-2.0): a single node, not highly available, serving
182 documents and 821 chunks. The latest 100-question Gold evaluation on that corpus (run before
the production embedding migration) was recorded as *partial*: all 10 out-of-scope questions were
refused safely, but so were 32 of 90 answerable ones; the separate answer-quality guard failed.
That gap is open.
</div>

## Sources and conventions

All statements trace to source code, configuration, tests, CI logs or archived repository documents
at baseline commit `883016d` (the merge of pull request #9 on 2026-12-12); the fact register (`FACT_CHECK.md`)
lists the source of every number. Performance figures state their test conditions. Examples are
synthetic and labelled *illustrative*; no restricted corpus text, document number or personal name
is reproduced.

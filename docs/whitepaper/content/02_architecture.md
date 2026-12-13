# System architecture

<p class="lede">ODIRAG is one backend codebase deployed as two kinds of process, an HTTP API and a
Celery worker, around a single source of truth. Everything else (vectors, the keyword index,
caches and queues) can be rebuilt.</p>

## The whole system at a glance

**The problem, and why the usual approach falls short.** Question answering over official documents needs much more than search and
generation: safe crawling, review and versioning, indexes consistent with what was approved, long
jobs that survive restarts, and answers that can be explained after the fact. Prototype retrieval-augmented generation (RAG) stacks
spread state across a vector database, files and process memory, so nothing can say which document
version an answer came from.

**The design.** ODIRAG separates responsibilities along three lines:

- **One source of truth.** PostgreSQL holds sources, crawl tasks, documents and versions, review
  decisions, chunks, evaluation runs, query traces, feedback, lineage and alerts (27 tables, 15
  Alembic migrations). Qdrant vectors and the BM25 snapshot are *derived* from relational chunks
  with stable identities, so they are rebuilt rather than backed up.
- **The same services in two processes.** FastAPI serves the console and API; the Celery worker
  runs crawling, evaluation, source discovery and recovery sweeps with the same application
  services, and Celery beat schedules the periodic ones.
- **Providers behind protocols.** Embedding, reranking, vector store, cache and language model sit
  behind small interfaces; `runtime.py` picks implementations from configuration, so development
  runs deterministic local providers and production remote ones without touching business code.

::fig fig01

The Vue 3 and TypeScript console has 14 views (dashboard, sources and source discovery, crawl
tasks, review, documents, chat, evaluations, experiments, activity, monitoring and sign-in). The
API exposes 88 route handlers; apart from sign-in, token refresh, health probes and the metrics
endpoint, they require a JWT bearer token, and administrative routes require the admin role.

## Layers and dependency direction

Routers translate HTTP into calls to application services; services orchestrate domain logic
(crawler, parsers, chunking, retrieval, the RAG checks); only repositories and provider adapters
touch infrastructure. Because dependencies point downwards only, the evaluation service drives
exactly the chat path the API uses, and Research Preview modules sit beside production code with
nothing on the default path depending on them.

::fig fig02 84

::fig fig03 84

## One request, end to end

The router authenticates and rate-limits; `ChatService` asks the query router whether the question
is a structured count (a fixed SQL template, never model-written SQL), a retrieval question, or
both. Retrieval runs and fuses both channels; the evidence gate and grounding decide what may be
cited; the answer is assembled and checked. Whatever the outcome, a trace with per-stage status is
written before the response leaves.

::fig fig04

## Deployment topology

The **development and demo stack** (`docker-compose.yml`) starts eight services with one command,
binds ports to loopback and uses deterministic embeddings and reranking for reproducible runs. The
**production stack** (`deploy/production`) is single-node: TLS terminates on the host, application
services sit on an edge network, data services on a private one, and monitoring is a separate
Compose project. Releases are immutable images in GitHub Container Registry with SPDX-format SBOMs; deploy and rollback are
transactional scripts that first recover any interrupted release.

::fig fig05

<div class="verified" markdown="1">
<span class="callout-head">Verified</span>
CI on the baseline commit builds both images, runs the backend image as a non-root user in a smoke
test, validates the Compose models and Nginx configuration, and runs a fault-injection test of the
release transaction. The pre-2.0 release v0.1.0-r6 was accepted on a live single node with eight
healthy application services.
</div>

<div class="boundary" markdown="1">
<span class="callout-head">Boundaries</span>
The production design is single-node *recovery* (backups, point-in-time recovery, verified
rollback), not high availability. ODIRAG 2.0 has not been deployed with this topology yet.
</div>

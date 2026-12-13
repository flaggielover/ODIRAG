# Data, background work and data governance

<p class="lede">Reliability comes from where state lives and how long jobs recover. Governance
comes from knowing what data the repository may hold, and proving it.</p>

## Where state lives

**The problem.** RAG systems scatter state across a vector database used as primary storage, files
on disk and a queue. After a crash, nobody knows which copy is right.

**The design.** Each store has one role. PostgreSQL is the source of truth; Qdrant vectors and the
BM25 snapshot are derived indexes rebuilt from relational chunks with stable IDs. Redis holds only
short-lived state (by default database 0 for the embedding cache and rate limits, 1 for the Celery
broker, 2 for Celery results). Clients reach stores only through the API.

::fig fig21

<div class="verified" markdown="1">
<span class="callout-head">Verified</span>
Reusing one Redis client and batching cache reads (MGET) and writes (pipelines) cut the median cache
hit from 0.72 to 0.32 ms, and embedding 2,000 texts from 2.96 to 1.01 s (cold cache) and 1.59 to
0.54 s (warm) (Redis 7 on loopback, deterministic provider, offline benchmark).
</div>

## Long-running work that survives restarts

**The problem.** Crawls and evaluations run for minutes to hours while workers restart and messages
are redelivered. Without care, a task runs twice or stays "running" forever.

**The design.** Task state lives in PostgreSQL, not in the queue.

- **Exactly one claimant.** A worker claims a crawl task with one conditional update
  (`UPDATE … WHERE status IN (pending, queued)`); a second worker's update matches no row.
- **Explicit states.** Crawl tasks move through 12 states, from pending and queued to waiting for
  review, completed, partially failed, failed or cancelled.
- **Recovery sweeps.** Every 60 seconds, a crawl task active for over 30 minutes is re-queued, up to
  3 attempts, then failed with an explicit reason. Evaluation runs hold a heartbeat-renewed lease;
  a 5-minute sweep marks runs silent for 15 minutes *interrupted*, and an operator can resume them from per-question
  checkpoints.
- **Safe delivery.** Late acknowledgement, rejection of messages from lost workers, prefetch of one,
  and soft and hard time limits.

::fig fig22

## Data governance: withdrawing corpus text

**The problem.** Publicly accessible is not freely redistributable, yet early development had
copied passages of real documents into test fixtures and evaluation files. Deleting them breaks
every evaluation that depends on them; keeping them republishes text without permission.

**The design.** A four-step process, documented in `docs/governance/DATA_GOVERNANCE.md`:

1. **Inventory.** A scanner compares the repository against a local reference corpus with
   16-character windows and reports only positions, lengths and hashes, never text.
2. **Classify.** Verbatim passages (T1), any copied or reworded clause (T2) and bibliographic identifiers
   (T3) are handled by separate rules; personal names are never published.
3. **Withhold.** Each restricted value is replaced by `withheld:sha256:<hex>`; every other byte stays
   identical, and a registry records the original and new file hashes.
4. **Verify.** A test fails if any tracked file still contains a withheld value.

Restoring text is for owner-authorised local use only: `restore` checks an explicitly supplied
directory byte for byte; `archive-extract` runs only on a local clone at a pinned commit, offline,
and refuses to run in CI.

::fig fig23

<div class="boundary" markdown="1">
<span class="callout-head">Boundaries</span>
Git history was not rewritten: earlier commits still contain the original text. Rewriting history
is an owner decision pending legal review. The 2,706 characters that still match the corpus
are bibliographic identifiers, kept to record which documents were studied, and are listed for
that review.
</div>

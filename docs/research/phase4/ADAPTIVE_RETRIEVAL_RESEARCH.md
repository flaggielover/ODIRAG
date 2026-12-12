# Phase 4 — Adaptive retrieval

Branch `claude/charming-goodall-0yhiuo-p4-adaptive-retrieval`, based on master `e3bac84`.
Status: research prototype, **off by default and not wired into the chat pipeline**. BM25,
dense retrieval, hybrid RRF and the reranker are unchanged; the fixed pipeline is the control.

> **Correction (review round 2, R8-01–R8-04).** The v1 conclusions in §4–§5 compared adaptive
> configurations (several calls, up to 10 hits) with one fixed top-5 search, so they did not
> isolate the strategy. With a fair control — the same final k and the same candidate budget in
> one call — the advantage largely disappears: one fixed search returning 10 hits from 40
> candidates per channel completes 30/30 compound questions in the v1 setting. **The claim that
> iterative (or any adaptive) retrieval beats fixed retrieval is withdrawn.** v1 also measured
> document-level completeness only, and the compound set has 3 independent clusters, not 30.
> The round-2 experiment and its results are in §10; §4–§5 are kept as history. The controller
> now enforces its latency budget per call and degrades instead of raising (R8-01), and
> follow-up questions no longer inherit a topic across regions or questions (R8-02).

Results: v1 `docs/research/phase4/results/adaptive_retrieval_v1.json` (commit `e79ea48`,
historical, unchanged); v2 `adaptive_retrieval_v2_inputs-1.0.0.json` and
`adaptive_retrieval_v2_inputs-1.1.0.json` (commit `de6036f`, §10). **This is a simulated, small,
development-only experiment** (§3): no dense model, reranker or Qdrant is involved. It can show
whether a component changes the evidence pack on the phenomena built into it, not how it behaves
on production traffic.

## 1. Research questions and hypotheses

| ID | Question | Hypothesis |
|---|---|---|
| RQ4.1 | Do multi-part and comparison questions lose evidence in a fixed top-k pipeline? | H1: with one search and k = 5, at least one part's evidence is often missing. |
| RQ4.2 | Which component recovers it, and at what cost? | H2: decomposition or gap-driven iterative retrieval recovers it; a larger fixed k recovers part of it at no extra calls. |
| RQ4.3 | Do adaptive components hurt simple fact-lookup questions? | H3: no recall loss when k does not shrink; dynamic k can trade recall for cost. |
| RQ4.4 | Is key-term coverage a usable retrieval-sufficiency signal? | H4: it separates answerable from unanswerable questions only weakly; useful as a stopping signal, not as an answerability decision. |

## 2. Design

Code: `backend/app/retrieval/adaptive/`.

| Component | Switch (`AdaptiveRetrievalConfig`) | What it does | Bound |
|---|---|---|---|
| Query profiling | always (cheap) | intents (fact lookup, comparison, temporal, condition, enumeration, subject, exception, multi-part) and a complexity score from listed surface cues; every decision records its cues | — |
| Decomposition | `decomposition` | multi-part questions split at ？/；; a follow-up inherits the previous question's topic only on clear ellipsis (no own region, time, negation, comparison, identifier or subject; R8-02), "X呢" replaces a region/time slot or is dropped; "A和B的X有什么区别" → A的X, B的X; "A、B的X分别…" → A的X, B的X; the original query is always kept | `max_subqueries` (4) |
| Multi-query | `multi_query` | keyword form (interrogatives removed) and one synonym swap (补贴/补助, 申报/申请, 施行/实施 …) | `max_variants` (2) |
| Adaptive fusion weights | `adaptive_weights` | identifiers (文号, 《title》, codes) → lexical channels ×1.5, semantic ×0.5; long natural-language queries → lexical ×0.75, semantic ×1.25 | weights ≥ 0.25 |
| Diversity | `diversity` | MMR over the fused order with bigram-Jaccard redundancy and a per-document cap | `max_per_document` (2) |
| Multi-document assembly | with decomposition | round-robin interleaving so every sub-query contributes its best evidence before any second hit | — |
| Dynamic top-k | `dynamic_top_k` | base 5; +2 per extra sub-query; +2 for comparison/enumeration; −2 for a simple fact lookup | [`top_k_min`, `top_k_max`] = [3, 10] |
| Sufficiency estimation | always | share of a sub-query's key terms (CJK bigrams, codes) covered by its top-3 hits | threshold 0.6 |
| Iterative retrieval | `iterative` | for each insufficient sub-query, one follow-up search built from its uncovered terms; stop when all sufficient, when a round adds no new chunk, or on budget / `max_rounds` | `max_rounds` (2) |
| Budget | always | every backend call counts against `max_backend_calls` (8) and `latency_budget_ms` (2000); each call is awaited with the remaining latency budget as its timeout; timeouts and errors are not retried, keep earlier evidence and stop further calls (`max_backend_errors`, 1); calls beyond the budget are skipped and logged (R8-01) | — |

Interfaces: `RetrievalStrategy.retrieve(query, filters) -> StrategyResult(hits, sufficient,
trace)`; `SearchBackend.search(query, top_k, filters) -> {channel: ranking}` with declared
channel roles. `EngineSearchBackend` adapts the production `RetrievalEngine` (hybrid mode, BM25
and vector rankings returned separately; reranking stays a later stage). With every switch off,
`AdaptivePolicy` performs exactly one search, like `FixedPolicy`.

Termination: the only loop is the iterative round loop; it ends at `max_rounds` (≥ 1), at the
first round with no new evidence, or when the call/latency budget is exhausted. Tests cover all
three stop paths and the budget (`tests/unit/test_adaptive_retrieval.py`).

Termination record (R8-01). Every result's trace carries `termination`: `reason` (a terminal
failure `call_timeout` / `backend_error`, else the first skip reason, else the loop's stop
reason), `backend_calls`, `elapsed_ms`, `budget_overrun_ms`, `timeouts`, `errors`,
`skipped_calls`, `overrun_calls`, `degraded` (any timeout, error, skipped or overrun call),
`timeout_enforcement = "cooperative"` and `retries = 0`. The timeout fires at the backend's next
`await`; a backend that blocks the event loop cannot be interrupted, and its overrun is reported
rather than hidden. Cancelling the caller cancels the call in flight. `FixedPolicy` uses the same
budget and handling. `stop_reason` is the termination reason; the loop's own reason is
`loop_stop_reason`.

## 3. Offline experiment

**What is real.** The production BM25 implementation (`app.bm25.BM25Index`, character tokens)
over the 91 real policy excerpts of the Phase 2 candidate corpus; the 61 Phase 2 candidate
questions (AI-authored candidates, not independently verified: 53 answerable, 8 whose excerpt
does not contain the answer).

**What is simulated.**

- *No semantic channel.* No embedding model is available (model hosts are blocked, no GPU), and
  the repository's deterministic embedding is a hash with no meaning. The "hybrid" is therefore
  BM25 (characters, role *lexical*) + BM25 over CJK bigrams (role *phrase*). Adaptive weighting
  between lexical and semantic channels — its design purpose — is **not** tested; what is
  measured is its effect between these two lexical channels.
- *Hard negatives.* Without distractors plain BM25 finds every relevant excerpt at rank 1
  (first run: recall 1.0 and MRR 1.0 everywhere), so nothing can be learned. For each excerpt two
  rule-generated copies are added: provinces/capitals swapped, and every year moved back three
  years (an "older version"). 141 synthetic distractors; never relevant.
- *Compound questions.* 30 queries made by joining two answerable candidate questions about
  different documents ("Q1？另外，Q2？"), relevance = both documents, seed 20261211.

Metrics: document recall at the returned k and at 5; *complete* = all relevant documents
returned (Wilson 95%); MRR; returned k; backend calls; median latency (in-process, ms). Paired
comparisons against `fixed` (top-5): McNemar on *complete*, passage-clustered bootstrap (10 000
resamples) for recall and MRR differences.

## 4. Results (v1, historical — superseded by §10)

These are the round-1 results, kept unchanged. The comparisons against `fixed (k = 5)` do not
hold final k, candidates or calls equal; see the correction at the top and §10.

### 4.1 Compound two-part questions (30)

| Strategy | Complete | Recall | MRR | Returned k | Calls | Median ms | vs fixed: complete only fixed / only strategy, McNemar p | Recall diff. [95% CI] |
|---|---|---|---|---|---|---|---|---|
| fixed (k = 5) | 25/30 [0.66, 0.93] | 0.917 | 0.883 | 5.0 | 1.0 | 2.0 | — | — |
| fixed (k = 10) | 29/30 | 0.983 | 0.883 | 10.0 | 1.0 | 2.0 | 0 / 4, p = 0.125 | +0.067 [0.000, 0.141] |
| + decomposition | **30/30** [0.89, 1.00] | 1.000 | 0.864 | 5.0 | 3.5 | 4.9 | 0 / 5, p = 0.0625 | +0.083 [0.017, 0.161] |
| + iterative | **30/30** | 1.000 | 0.867 | 5.0 | 1.8 | 4.6 | 0 / 5, p = 0.0625 | +0.083 [0.017, 0.161] |
| + diversity | 28/30 | 0.967 | 0.883 | 5.0 | 1.0 | 4.0 | 1 / 4, p = 0.375 | +0.050 [−0.035, 0.133] |
| + multi-query | 26/30 | 0.933 | 0.883 | 5.0 | 2.4 | 4.4 | 0 / 1 | +0.017 [0.000, 0.047] |
| + adaptive weights | 25/30 | 0.917 | 0.917 | 5.0 | 1.0 | 2.2 | 0 / 0 | 0 |
| + dynamic top-k | 25/30 | 0.917 | 0.883 | 5.0 | 1.0 | 2.1 | 0 / 0 | 0 |
| all components | 30/30 | 1.000 | 0.917 | 9.5 | 7.8 | 16.0 | 0 / 5, p = 0.0625 | +0.083 [0.017, 0.161] |
| all − iterative | 30/30 | 1.000 | 0.917 | 9.5 | 7.0 | 14.7 | 0 / 5 | +0.083 [0.017, 0.161] |

- H1 supported: one search at k = 5 misses one part's document in 5/30 compound questions.
- H2 supported with a caveat: decomposition and iterative retrieval both complete 30/30 at k = 5;
  iterative needs half the calls (1.8 vs 3.5). A fixed k = 10 already completes 29/30 with one
  call, so much of the gain is "more candidates"; the adaptive components keep k = 5. With
  5 discordant pairs the McNemar p is 0.0625 — the recall CI excludes 0, the completeness test
  does not reach 0.05; 30 queries cannot settle it.
- All components together waste budget: k ≈ 9.5 and 7.8 calls (13/30 runs stopped on the call
  budget) for the same completeness as iterative alone.

### 4.2 Single questions (53 answerable, 8 unanswerable)

All strategies find the relevant excerpt (recall 1.0; complete 53/53, Wilson [0.93, 1.00]),
except dynamic top-k (52/53: k = 3 for a simple fact lookup dropped one document; −0.009
[−0.033, 0]). H3: no loss when k stays fixed; dynamic k trades a small recall loss for 11%
fewer returned chunks.

Adaptive weights raise MRR from 0.896 to 0.981 (+0.085 [0.020, 0.157], 30 clusters) by
weighting the bigram channel above the character channel for long queries, which ranks the real
excerpt above its region-/year-swapped copy. This is an effect between two *lexical* channels
on *synthetic* distractors; it says nothing yet about BM25 vs dense weighting.

### 4.3 Sufficiency estimation (H4)

The term-coverage estimator flags 22/53 answerable single questions (42%) and 5/8 unanswerable
ones (63%) as insufficient. It is a weak answerability signal (and the unanswerable questions
here are on-topic for their excerpt by design). It is used only to decide whether to search
again; answerability stays with the production evidence gate and answer verifier.

### 4.4 Accuracy–latency–cost

Per question, in-process BM25: fixed ≈ 1–2 ms and 1 call; iterative ≈ 1.4–4.6 ms and 1.4–1.8
calls; all components ≈ 5–16 ms and 3.8–7.8 calls. With a real embedding service each call adds
one embedding request (the main production cost), so the call count is the relevant cost
measure; the 8-call budget caps it.

## 5. Recommendation (v1, historical — superseded by §10.6)

1. If any component is trialled, start with **iterative retrieval only** (gap-driven, ≤ 2
   rounds), in shadow mode, logging calls and stop reasons. It gave the compound-question gain at
   the lowest call cost here.
2. Do not enable "all components": no added completeness over iterative, ~4× the calls.
3. Do not enable dynamic top-k below 5 for fact lookups until a larger set shows no recall loss.
4. Evaluate adaptive weights again only with a real dense channel.

## 6. Limitations

- Tiny corpus (91 excerpts, one chunk each) with synthetic distractors; real collections have
  long documents, many chunks per document and genuine near-duplicates.
- AI-authored candidate questions (Phase 2) that are not independently verified; compound
  questions are mechanical concatenations.
- No semantic channel and no reranker in the loop.
- All data is development data; nothing here is a held-out estimate.

## 7. Decision records

| ID | Decision | Rationale |
|---|---|---|
| DL-50 | Adaptive retrieval is a separate strategy behind `RetrievalStrategy`; `FixedPolicy` is the control and the default. | Keeps the production pipeline unchanged and comparable. |
| DL-51 | Every component has its own switch, all off by default; with all off the adaptive policy makes exactly one search. | Requirement; enables single-component ablations. |
| DL-52 | One budget (calls, latency) plus `max_rounds` bounds every run; iterative retrieval also stops on a round with no new evidence. | No configuration can loop or fan out without limit. |
| DL-53 | Rewrites only reuse words of the original query (no LLM rewriting, no invented entities). | Deterministic, auditable, no paid API; avoids query drift. |
| DL-54 | Retrieval sufficiency is a stopping signal only, never an answerability decision. | The estimator is weak (§4.3); refusals stay with the evidence gate and verifier. |
| DL-55 | The offline experiment is labelled simulated (lexical+lexical hybrid, synthetic distractors). | A dense model was not available; numbers must not be read as hybrid-retrieval results. |

## 8. Reproduction and acceptance

- Round 2: `pytest tests/unit/test_adaptive_retrieval_hardening.py` (31 tests: R8-01 timeouts,
  errors, cancellation, blocking backends, remaining budget, fixed policy; R8-02 follow-up
  completion and constraints) and `tests/unit/test_adaptive_retrieval_experiment.py` (11 tests:
  passages, evidence mapping, clusters, input pinning, matched controls, pool vs pack). Full
  backend suite at `de6036f`: 1015 passed, 10 skipped, 6 xfailed; `ruff`, `black --check`,
  `mypy app` clean. Round-1 record follows.
- `pytest tests/unit/test_adaptive_retrieval.py` — 14 tests: profiling, decomposition (comparison,
  ellipsis, listed subjects), variants, weighted RRF equals production RRF at unit weights, MMR
  cap/diversity, interleaving, sufficiency, fixed policy = one call, all switches off = one
  search, call budget and skipped searches, stop on no new evidence, dynamic k and weights,
  config validation, engine adapter.
- Full backend suite: 973 passed, 10 skipped, 6 xfailed; `ruff`, `black --check`, `mypy app` clean.
- Experiment (inputs from the Phase 2 branch):

```bash
PYTHONPATH=backend python scripts/eval/adaptive_retrieval_offline.py --corpus data/evaluation/v2/candidate_corpus_v1/documents.jsonl --items data/evaluation/v2/candidate_v1/items.jsonl --json docs/research/phase4/results/adaptive_retrieval_v1.json
```

## 9. Resources needed

1. A dense embedding model (local CPU model or the configured embedding service) and the
   reranker, to run the same ablation on the real hybrid stage.
2. A larger indexed corpus with multi-chunk documents (the Phase 2 corpus once the full texts can
   be fetched; gov sites are blocked from this environment).
3. Independently written multi-part and comparison questions with relevance judgements, and a
   pinned held-out split.

## 10. Round 2: review hardening (R8-01–R8-04)

Reviewed head `dfb7238`. Pre-fix evidence was reproduced on that head before any change; the
scripts and outputs are listed in §10.9. Everything stays off by default and outside the chat
pipeline.

### 10.1 Fixes

| ID | Finding | Fix | Commits |
|---|---|---|---|
| R8-01 | Budget checked only between calls: a 0.5 s call ran to completion under a 100 ms budget; an exception on a later call propagated and lost the evidence already gathered. | Per-call `asyncio.wait_for` with the remaining budget; timeouts/errors caught, not retried, earlier evidence kept, further calls stopped; caller cancellation re-raised; termination record with `degraded`; cooperative timeout stated, overruns of blocking backends reported; same handling in `FixedPolicy`. | `6e4428e` |
| R8-02 | `decompose` prepended the first question's topic to any follow-up without a shared bigram: "四川补贴从什么时候开始？另外，重庆申请需要什么材料？" → "四川补贴重庆申请需要什么材料". | Topic inherited only on clear ellipsis with no own region/time/negation/comparison/identifier/subject; from the previous question, not the first; bare 它/其 replaced; "X呢" replaces one region/time slot or is dropped; otherwise the follow-up is kept as written. | `59a9a27`, `1228723` |
| R8-03 | Unfair control (k, calls and candidates unequal); document-level completeness only; "iterative beats fixed". | Experiment v2: control matrix, per-query matched controls, budget-constrained runs, passage chunking with chunk-level completeness, distractors on/off, cost columns; claim withdrawn. | `44714c9`, `2b5f77b`, `e690f72`, `de6036f`, results `67fcdec` |
| R8-04 | Pool and final-pack coverage not separated; sufficiency read as coverage; cluster key ignored shared documents; simulation limits understated. | `pool_*` vs pack metrics, sufficiency cross-tabulated against completeness, connected-component clusters, explicit "no dense / reranker / Qdrant" statement. | `44714c9`, this document |

### 10.2 Reproduction before and after

| Case | `dfb7238` | after |
|---|---|---|
| first call takes 0.5 s, budget 100 ms | returned after 0.503 s, 1 call, stop `latency_budget` | returned after 0.101 s, `call_timeout`, call cancelled, `degraded`, 0 retries |
| second call raises | `RuntimeError` propagated, partial evidence lost | `backend_error`, first call's hit kept, `degraded`, no further calls |
| 四川补贴从什么时候开始？另外，重庆申请需要什么材料？ | …, "四川补贴重庆申请需要什么材料" | …, "重庆申请需要什么材料" |
| 成都的补贴什么时候发放？另外，不符合条件的企业可以申请吗？ | "成都的补贴不符合条件的企业可以申请吗" | "不符合条件的企业可以申请吗" |
| 2023年的标准是多少？2024年呢？ | "2024年呢" (bare) | "2024年的标准是多少" |
| 高新技术企业认定条件是什么？能管多少年？ | "高新技术企业认定条件是能管多少年" | "高新技术企业认定条件能管多少年" |
| 30 compound queries, cross-question mixed sub-queries (passage/distractors, all components) | 15 | 0 |
| fixed k = 10, 40 candidates/channel, compound (v1 setting) | 30/30 complete in 1 call (not in v1's table) | reported as a control (§10.4) |
| query pairs sharing a document but with different cluster keys | 219 (28 documents shared) | clusters are connected components |

Drift and the final pack (R8-02). With the v1 planner, 15 of 20 rewritten sub-queries in the 30
compound queries mixed the two questions ("企业温室气体排放管理规范由工信部开展APP备案工作…");
with the fix none do (10 rewritten sub-queries, each within one question). The mixed sub-queries
put little into the final pack: in both versions exactly one chunk entered the pack only through
a rewritten sub-query, and it was not relevant (compound-14, different chunk in each version).
Pack completeness was unchanged (doc 30/30, chunk 28/30). So the defect mainly wasted calls and
made traces misleading; it did not measurably pollute the evidence here. One remaining case is a
long topic ("…行动方案落款的成文日期由谁印发", TD-4-03).

### 10.3 Experiment v2 and metric definitions

`scripts/eval/adaptive_retrieval_offline.py` (`adaptive-retrieval-offline-v2`). Same corpus,
questions, compound construction (seed 20261211) and distractors as v1. Four conditions:
`passage`/`document` chunking × distractors on/off; the primary condition is
`passage/distractors`. Passages are sentence-bounded, at most 80 characters (166 passages from
91 excerpts; 425 with distractor passages).

Inputs are pinned by sha256 and checked on entry; unknown files are refused unless
`--allow-unpinned` and then marked. Two input versions are run:

| Version | Corpus | Items | Notes |
|---|---|---|---|
| 1.0.0 (v1's inputs) | `8f6abd75…` documents.jsonl | `cce39fd5…` | verbatim span quotes, checked against the text |
| 1.1.0 (Phase 2 round 2) | `f363045b…` external texts.jsonl + `d5a16aa1…` metadata | `ff9f4454…` | quote hashes checked; text and titles equal 1.0.0 (91/91) |

Strategies: controls `fixed_k{5,10,15}_c{20,40}` (final k, candidates per channel); the six
single components; `adaptive_all`, `adaptive_all-iterative`; budget-constrained
`adaptive_all_k5` / `_k10` (dynamic k off, final k fixed) and `adaptive_all_calls{1,2,4}`;
per-query matched controls `fixed_matched_k[S]` (one call, final k = S's returned count, 20
candidates per channel) and `fixed_matched_kc[S]` (also requests ceil(S's total channel
candidates / 2) per channel, at least the final k, capped at 200) for S in all, all − iterative,
+iterative, +decomposition. The kc controls match the candidate budget **approximately**, not
exactly: rounding, the cap and channels that return fewer hits than requested leave the actual
counts different on some queries (6 of 91 for all components; §10.11).

| Field | Definition |
|---|---|
| `doc_complete` | every relevant document has at least one chunk in the final evidence pack |
| `chunk_complete` | every chunk overlapping an evidence span is in the final pack (answerable items only) |
| `pool_doc_complete`, `pool_chunk_complete` | the same on the fused candidate list before truncation / MMR (at most `candidate_k` entries) |
| `sufficient` | the term-coverage estimator's flag (key terms of each sub-query in its top-3 hits). A stopping heuristic, **not** coverage and not answer sufficiency; reported as a 2×2 table against completeness |
| `backend_calls`, `channel_candidates` | calls made; hits returned over all calls and channels (the candidate budget actually used) |
| `latency_ms` | in-process, this machine, lexical backend: median and p95; relative only |
| `degraded` | a planned call was skipped (budget), timed out, failed or overran |
| `rewritten_only_hits` | final-pack chunks found only by sub-queries that are not the query or one of its question parts as written; `…_irrelevant`: of those, not from a relevant document |
| cluster | connected component, within a query set, of queries sharing a relevant document or a document family |

Effective sample sizes: 53 answerable single questions form 27 clusters; the 30 compound
questions form **3** clusters (they are pairs drawn from the same 53 questions). Bootstrap
intervals on the compound set are therefore uninformative (most are [0, 1]); only McNemar on
the 30 paired queries is reported there, and it treats the queries as independent, which they
are not.

### 10.4 Results (inputs 1.1.0)

Compound questions, primary condition (passage chunks, distractors):

| Strategy | Doc complete | Chunk complete | Pool doc / chunk | Final k | Calls | Candidates | ms median / p95 |
|---|---|---|---|---|---|---|---|
| fixed k5 c20 | 19/30 | 11/30 | 30 / 30 | 5 | 1 | 40 | 4.7 / 6.7 |
| fixed k10 c20 | 29/30 | 23/30 | 30 / 30 | 10 | 1 | 40 | 3.6 / 4.4 |
| fixed k10 c40 | 29/30 | 23/30 | 30 / 30 | 10 | 1 | 80 | 3.7 / 4.3 |
| fixed k15 c40 | 30/30 | 29/30 | 30 / 30 | 15 | 1 | 80 | 3.7 / 4.3 |
| + decomposition | 30/30 | 18/30 | 30 / 30 | 5 | 3.47 | 138 | 7.9 / 10.6 |
| + iterative | 25/30 | 17/30 | 30 / 30 | 5 | 1.90 | 76 | 7.0 / 8.4 |
| fixed matched kc [+iterative] | 19/30 | 11/30 | 30 / 30 | 5 | 1 | 76 | 3.8 / 5.5 |
| all components | 30/30 | 28/30 | 30 / 30 | 9.5 | 7.77 | 309 | 19.8 / 32.6 |
| all − iterative | 30/30 | 29/30 | 30 / 30 | 9.5 | 7.07 | 282 | 16.2 / 20.0 |
| fixed matched k [all] | 28/30 | 21/30 | 30 / 30 | 9.5 | 1 | 40 | 3.5 / 4.0 |
| fixed matched kc [all] | 28/30 | 21/30 | 30 / 30 | 9.5 | 1 | 309 | 4.4 / 6.2 |
| all, final k = 5 | 30/30 | 20/30 | 30 / 30 | 5 | 7.77 | 309 | 17.5 / 22.3 |
| all, final k = 10 | 30/30 | 29/30 | 30 / 30 | 10 | 7.77 | 309 | 19.2 / 33.4 |
| all, ≤ 1 call | 29/30 | 24/30 | 30 / 27 | 9.5 | 1 | 40 | 6.5 / 11.1 |
| all, ≤ 2 calls | 30/30 | 26/30 | 30 / 29 | 9.5 | 2 | 80 | 9.8 / 11.3 |
| all, ≤ 4 calls | 29/30 | 23/30 | 29 / 29 | 9.5 | 4 | 160 | 14.2 / 16.9 |

Paired comparisons (compound, primary condition; discordant pairs only-control / only-strategy,
exact McNemar). The p values are descriptive: the test treats the 30 queries as independent,
but compound questions share documents (3 clusters). Candidate budgets of the kc controls are
approximate; see §10.11 for the per-query differences and the exact-only sensitivity analysis.

| Strategy vs control | Held equal | Doc complete | Chunk complete |
|---|---|---|---|
| all vs fixed k5 c20 | nothing (v1's comparison) | 0 / 11, p = 0.001 | 0 / 17, p < 0.001 |
| all vs fixed k10 c40 | k ≤ 10 (control has fewer calls) | 0 / 1, p = 1 | 1 / 6, p = 0.125 |
| all vs fixed matched kc | final k; candidates approximately (1 of 30 not exact) | 0 / 2, p = 0.5 | 1 / 8, p = 0.039 (exactly matched only: 1 / 7, p = 0.070) |
| +iterative vs fixed matched kc | final k = 5; candidates (30 of 30 exact) | 0 / 6, p = 0.031 | 0 / 6, p = 0.031 |
| all (k = 10) vs fixed k10 c20 | final k = 10 | 0 / 1, p = 1 | 0 / 6, p = 0.031 |

Other conditions (inputs 1.1.0; full tables in the results files):

- *Document chunking, distractors* (v1's setting, reproduced: fixed k5 25/30, k10 29/30,
  +iterative 30/30 at 1.83 calls, all 30/30 at 7.77 calls): a fixed k = 10 search with 40
  candidates per channel completes **30/30 in one call**, and so does the matched control of
  all components. +iterative vs its matched control at k = 5: 0 / 5, p = 0.0625.
- *Passage chunking, no distractors*: fixed k = 10 completes 30/30 documents and 30/30 chunks in
  one call; all components complete 26/30 chunks (4 / 0 against the matched control, p = 0.125)
  at 7.6 calls.
- *Single questions* (53 answerable, 27 clusters): every strategy finds every relevant document
  except dynamic top-k (51/53, primary) and several configurations at k ≈ 5 (52/53: the k = 5
  controls, +iterative, +multi-query, the matched controls of all components). Chunk completeness lies
  between 46/53 and 52/53; the fixed controls at k ≥ 10 have the highest (52/53), all components
  49/53. No difference against a matched control has a bootstrap interval excluding 0.
- *Unanswerable items* (8): retrieval completeness is not meaningful for them; the
  `sufficient` flag is reported only.

Input versions: 1.0.0 and 1.1.0 give identical document-level results in every condition (same
text and titles). Chunk-level results differ by one item in a few strategies because three
1.1.0 items have corrected evidence spans (B6-05), e.g. all components 50/53 → 49/53 answerable
chunk-complete, +decomposition compound 20/30 → 18/30.

Pool vs pack (R8-04). In every condition the fused candidate pool already contains every relevant
document for every compound question (pool doc-complete 30/30), except where a call cap cut a
sub-query (all, ≤ 4 calls: 29/30). The losses happen at truncation to the final k, not at
retrieval. Chunk-level pool completeness is 52/53 for single questions in every strategy: one
item's evidence passage is never retrieved within 20 candidates.

Sufficiency vs completeness (R8-04). For +iterative on single questions (primary condition):
sufficient & complete 30, insufficient & complete 22, insufficient & incomplete 1 (documents);
at chunk level one query is flagged sufficient but incomplete. For all components on compound
questions, 27 of 30 doc-complete packs are flagged insufficient. The flag is a stopping
heuristic; it neither measures coverage nor predicts completeness.

Budget and degradation. All components exhaust the 8-call budget on 19/30 compound questions;
12/30 are `degraded` because planned searches were skipped. With calls capped at 1–4, every
compound question is degraded by construction. No timeout or backend error occurs with the
in-process backend.

### 10.5 What the results support

- Under the **same final k and an exactly matched candidate budget** (all 30 compound
  queries match exactly for +iterative, §10.11), gap-driven iteration recovers
  documents that a single search at k = 5 drops (6 of 30 compound questions with passages and
  distractors; 5 of 30 with whole excerpts). That is a statement about k = 5, not about fixed
  retrieval in general: one fixed search with a larger final k (10–15) is as complete or more
  complete, at one call and lower latency, in every condition run here.
- All components together add completeness over an approximately budget-matched single search
  only at chunk level and only with distractors (1 / 8, descriptive p = 0.039), at 7.8× the
  calls; without distractors they are worse at chunk level (4 / 0). The 1 / 8 includes
  compound-04, whose control fetched 278 candidates against 277; on the 29 exactly matched
  queries it is 1 / 7, p = 0.070 (§10.11).
- Nothing here is a generalisable superiority claim: the compound set has 3 independent clusters,
  the questions are AI-authored candidates, compound questions are mechanical, distractors are
  synthetic, and there is no dense channel, reranker or Qdrant. A larger final k also costs
  generation context, which is not measured here.

### 10.6 Recommendation (replaces §5)

1. Do not enable any adaptive component on the strength of this experiment.
2. The cheapest lever observed is the final k of the fixed pipeline. Changing it needs a
   measurement of the generation-side cost and answer quality, on the real hybrid stage.
3. If a component is evaluated further, compare it only against matched controls (same final k,
   same candidate budget, same calls where possible), at chunk level, on a corpus with
   multi-chunk documents and a dense channel, in shadow mode with the termination record logged.

### 10.7 Decision records (round 2)

| ID | Decision | Rationale |
|---|---|---|
| DL-80 | Every backend call is awaited with the remaining latency budget; a timeout or error degrades the result and is never retried. | R8-01: a budget that is checked only between calls is not a budget; partial evidence is more useful than an exception. |
| DL-81 | Timeouts are documented as cooperative; overruns of blocking backends are measured and reported, not claimed away. | Python cannot preempt synchronous code running on the event loop. |
| DL-82 | A follow-up inherits a topic only on clear ellipsis and never across its own constraints; when unsure the planner keeps the follow-up as written or drops it. | R8-02: the original query is always sub-query zero, so a missing rewrite costs less than a wrong one. |
| DL-83 | Adaptive strategies are compared only against controls matched on final k and (approximately, see §10.11) candidate budget, with calls reported. | R8-03: otherwise the comparison measures k and budget, not the strategy. |
| DL-84 | Completeness is reported at document and chunk level, for the pre-truncation pool and the final pack, separately. | R8-04. |
| DL-85 | Bootstrap clusters are connected components of shared documents/families per set, and their number is reported next to every set. | R8-04: 30 compound questions are 3 independent units. |
| DL-86 | v1 results stay as written; v2 results are new files with pinned input hashes. | Frozen results are not edited. |

### 10.8 Technical debt and known limits

| ID | Item |
|---|---|
| TD-4-01 | No dense channel, reranker or Qdrant: adaptive weights remain untested as designed; all numbers are lexical simulations. |
| TD-4-02 | Compound questions are concatenations of 53 AI-authored candidate questions (3 clusters); an independently written multi-part set with chunk-level relevance is needed. |
| TD-4-03 | Topic boundary is a surface heuristic; long topics can carry a predicate ("…落款的成文日期由谁印发"). Anaphora other than a leading 它/其 is not resolved. |
| TD-4-04 | Region/time detection is pattern-based (province list, `…省/市/区/县`, years); it blocks inheritance conservatively and can miss colloquial place names. |
| TD-4-05 | Cooperative timeouts only; a synchronous backend needs a thread or process executor to be interruptible. `EngineSearchBackend` inherits whatever the engine does. |
| TD-4-06 | The generation-side cost of a larger final k (context length, answer quality) is not measured. |
| TD-4-07 | Passage length (80 characters) is fixed; chunk-level results depend on it. |

### 10.9 Reproduction

Pre-fix evidence (`dfb7238`) and post-fix evidence were produced with scripts outside the
repository (review working files): R8-01/R8-02 repro → before/after JSON, R8-03 fair-control
and R8-04 cluster counts on `dfb7238`, and the drift-pollution comparison that runs the
`dfb7238` planner and the fixed planner on the same backend. Their numbers are quoted in §10.2.

```bash
PYTHONPATH=backend python scripts/eval/adaptive_retrieval_offline.py --corpus candidate_corpus_1.0.0_documents.jsonl --items candidate_items_1.0.0.jsonl --json docs/research/phase4/results/adaptive_retrieval_v2_inputs-1.0.0.json
```

```bash
PYTHONPATH=backend python scripts/eval/adaptive_retrieval_offline.py --corpus data/external/benchmark_v2/candidate_corpus_v1/texts.jsonl --corpus-metadata data/evaluation/v2/candidate_corpus_v1/documents.metadata.jsonl --items data/external/benchmark_v2/candidate_v1_1/items.jsonl --json docs/research/phase4/results/adaptive_retrieval_v2_inputs-1.1.0.json
```

The 1.0.0 files are recovered from Phase 2 commit `1e341cc` (`git show 1e341cc:<path>`); the
1.1.0 corpus text is an external input (Phase 2 `candidate_corpus_v1/README.md`) and the
metadata and items are on the Phase 2 branch. The script refuses inputs whose hashes differ.

Data governance round 4: the tracked Phase 2 `candidate_v1_1/items.jsonl` is now a public view in
which every answer point is `withheld:sha256:<hex>` (PR #6, B6-07). The pinned input is the full
file (`ff9f4454…`), rebuilt locally as described in the Phase 2 candidate README. This script
does not read answer points; it pins the file hash, so it refuses the public view rather than
running on a different input. The Phase 4 result files hold no corpus prose: the round-4 review
found document titles inside candidate questions and no document's opening text.

### 10.10 Acceptance status

| Item | Status |
|---|---|
| R8-01 code and tests (first-call timeout, later timeout, partial success, error, cancellation, blocking backend) | done |
| R8-02 code, regression tests, drift-pollution measurement | done |
| R8-03 fair control matrix, chunk level, distractors on/off, budget-constrained runs, claim withdrawn | done |
| R8-04 pool vs pack, sufficiency definition, connected-component clusters, simulation limits | done |
| R8-03-R approximate budget match: wording corrected, per-query budget differences, exact-only sensitivity, McNemar marked descriptive; historical results kept (§10.11) | done |
| Real dense / reranker / Qdrant run | blocked: no model, GPU or Qdrant in this environment (TD-4-01) |
| Research modules off by default, not in the chat pipeline | unchanged |

### 10.11 Round 5 (R8-03-R): the candidate-budget match is approximate

Independent review found that `run_matched()` (`scripts/eval/adaptive_retrieval_offline.py`)
sets each kc control's per-channel candidate depth to ceil(S's total / 2), at least the final k
and at most 200. That only approximates S's candidate count: the actual counts differed on 6 of
91 queries for all components. Earlier text in §10.3–§10.5 and DL-83 called these controls
matched on "final k and candidates". That was inaccurate and is now corrected to "approximate
candidate-budget match". No algorithm, input, test item or retrieval resource was changed for
this round, and the historical result files were not rerun or rewritten (DL-86). Their sha256
values are recorded in the audit file below.

Reproduction (from the committed result files, primary condition, both input versions give the
same budget figures):

| Strategy vs kc control | Set | Exact / not exact | Control − strategy candidates |
|---|---|---|---|
| all components | answerable singles (53) | 48 / 5 | −57 … +1 |
| all components | compound (30) | 29 / 1 (compound-04: 278 vs 277) | 0 … +1 |
| all − iterative | answerable / compound | 48 / 5, 29 / 1 | −37 … +1 |
| +iterative | answerable / compound | 51 / 2, **30 / 0** | −20 … 0 |
| +decomposition | answerable / compound | 49 / 4, 29 / 1 | −2 … +1 |
| any | unanswerable (8) | 8 / 0 | 0 |

Large negative differences happen where a channel returns fewer hits than requested (the
control asked for enough, but fewer matched); +1 differences come from the per-channel ceil.

Sensitivity analysis, compound questions, inputs 1.1.0, excluding queries that are not exactly
matched (discordant pairs only-control / only-strategy, descriptive exact McNemar):

| Strategy vs kc control | Doc complete, all → exact only | Chunk complete, all → exact only |
|---|---|---|
| all components | 0 / 2, p = 0.5 → 0 / 1, p = 1 | **1 / 8, p = 0.039 → 1 / 7, p = 0.070** |
| all − iterative | 0 / 2, p = 0.5 → 0 / 1, p = 1 | 0 / 8, p = 0.008 → 0 / 7, p = 0.016 |
| +iterative | 0 / 6, p = 0.031 (unchanged) | 0 / 6, p = 0.031 (unchanged) |
| +decomposition | 0 / 11, p = 0.001 → 0 / 10, p = 0.002 | 0 / 7, p = 0.016 → 0 / 6, p = 0.031 |

(Inputs 1.0.0 give the same figures except +decomposition chunk 0 / 9 → 0 / 8.) On the 53
answerable single questions no comparison changes: the excluded queries have no discordant
pair (all components chunk 0 / 3, p = 0.25 either way).

How to read this:

- Compound questions are pairs drawn from the same 53 questions and share documents. There are
  3 clusters. Every per-query McNemar p above is descriptive, not a test of a generalisable
  effect, and the cluster bootstrap intervals are uninformative ([0, 1]).
- The one comparison that §10.5 cited as an advantage of all components over a budget-matched
  single search (chunk level, 1 / 8, p = 0.039) depends on compound-04. The control for that
  query fetched one candidate more than the strategy did. Without it the descriptive p is 0.070.
- The corrected results **do not support** the claim that adaptive retrieval is generally
  better than fixed retrieval, or that it has been shown to be better. §10.5 and §10.6 stand
  with the corrections above: a fixed search with a larger final k is as complete or more
  complete at one call, and no adaptive component is to be enabled on this evidence.

Script and outputs:

- From now on, every comparison against a `fixed_matched_kc` control in a new run reports
  `candidate_budget` (exact / not exact, min / max / mean absolute difference, and the
  not-exact queries) and `exact_budget_only` (the paired tests on exactly matched queries). Each
  set reports the McNemar note. `held_equal` for these controls now reads "final k per query;
  candidate budget approximately".
- `--audit-budget RESULT.json ...` recomputes both from the per-query rows of a committed result
  file without rerunning it. The recomputed all-query comparisons equal the recorded ones; a
  test checks this. Output:
  `docs/research/phase4/results/adaptive_retrieval_v2_budget_match_audit.json`.

```bash
PYTHONPATH=backend python scripts/eval/adaptive_retrieval_offline.py --audit-budget docs/research/phase4/results/adaptive_retrieval_v2_inputs-1.0.0.json docs/research/phase4/results/adaptive_retrieval_v2_inputs-1.1.0.json --json docs/research/phase4/results/adaptive_retrieval_v2_budget_match_audit.json
```


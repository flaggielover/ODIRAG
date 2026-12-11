# Phase 4 — Adaptive retrieval

Branch `claude/charming-goodall-0yhiuo-p4-adaptive-retrieval`, based on master `e3bac84`.
Status: research prototype, **off by default and not wired into the chat pipeline**. BM25,
dense retrieval, hybrid RRF and the reranker are unchanged; the fixed pipeline is the control.

Results: `docs/research/phase4/results/adaptive_retrieval_v1.json`, produced by
`scripts/eval/adaptive_retrieval_offline.py` at commit `e79ea48`. **This is a simulated, small,
development-only experiment** (§3); it can show whether a component helps on the phenomena
built into it, not how it behaves on production traffic.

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
| Decomposition | `decomposition` | multi-part questions split at ？/；, an elliptical follow-up inherits the first question's topic; "A和B的X有什么区别" → A的X, B的X; "A、B的X分别…" → A的X, B的X; the original query is always kept | `max_subqueries` (4) |
| Multi-query | `multi_query` | keyword form (interrogatives removed) and one synonym swap (补贴/补助, 申报/申请, 施行/实施 …) | `max_variants` (2) |
| Adaptive fusion weights | `adaptive_weights` | identifiers (文号, 《title》, codes) → lexical channels ×1.5, semantic ×0.5; long natural-language queries → lexical ×0.75, semantic ×1.25 | weights ≥ 0.25 |
| Diversity | `diversity` | MMR over the fused order with bigram-Jaccard redundancy and a per-document cap | `max_per_document` (2) |
| Multi-document assembly | with decomposition | round-robin interleaving so every sub-query contributes its best evidence before any second hit | — |
| Dynamic top-k | `dynamic_top_k` | base 5; +2 per extra sub-query; +2 for comparison/enumeration; −2 for a simple fact lookup | [`top_k_min`, `top_k_max`] = [3, 10] |
| Sufficiency estimation | always | share of a sub-query's key terms (CJK bigrams, codes) covered by its top-3 hits | threshold 0.6 |
| Iterative retrieval | `iterative` | for each insufficient sub-query, one follow-up search built from its uncovered terms; stop when all sufficient, when a round adds no new chunk, or on budget / `max_rounds` | `max_rounds` (2) |
| Budget | always | every backend call counts against `max_backend_calls` (8) and `latency_budget_ms` (2000); calls beyond the budget are skipped and logged | — |

Interfaces: `RetrievalStrategy.retrieve(query, filters) -> StrategyResult(hits, sufficient,
trace)`; `SearchBackend.search(query, top_k, filters) -> {channel: ranking}` with declared
channel roles. `EngineSearchBackend` adapts the production `RetrievalEngine` (hybrid mode, BM25
and vector rankings returned separately; reranking stays a later stage). With every switch off,
`AdaptivePolicy` performs exactly one search, like `FixedPolicy`.

Termination: the only loop is the iterative round loop; it ends at `max_rounds` (≥ 1), at the
first round with no new evidence, or when the call/latency budget is exhausted. Tests cover all
three stop paths and the budget (`tests/unit/test_adaptive_retrieval.py`).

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

## 4. Results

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

## 5. Recommendation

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

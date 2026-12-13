# Hybrid retrieval and the evidence gate

<p class="lede">Keyword and semantic search fail in different ways, so ODIRAG runs both and fuses
them by rank. What may be cited is then decided by explicit evidence rules, not by how high a
passage scored.</p>

### The problem

Policy questions mix exact identifiers (a document number, a programme name, an amount) with
paraphrase. Vectors miss identifiers; keyword search misses paraphrase. And a high similarity score
says nothing about whether *all* parts of the question are covered.

### Why the usual approach falls short

Many systems use one channel or add raw scores, but BM25 and cosine scores live on different,
query-dependent scales, so a weighted sum needs constant re-tuning. Thresholding the top score as
"enough evidence" accepts confident but partial matches.

### The ODIRAG design

**Two channels, one filter set.** The query analyser normalises the question, infers year and
region filters and rejects unknown filter keys. BM25 and the vector channel (Qdrant) each return
their top 20 under the same filters.

**Fusion by rank.** Reciprocal Rank Fusion (RRF) scores each chunk as the sum of
1 / (k + rank) over the channels that found it, with k = 60. Only positions matter, so score
scales never need reconciling. Duplicates merge by chunk ID; each candidate's channel is traced.

**No silent fallback.** If either channel fails, the stage is an error rather than a quiet
one-channel answer. An index-consistency monitor flags vector hits that are missing from the BM25 index,
differ from it, or come from another embedding model; it warns in the trace and
never alters results.

::fig fig08

## Reranking and evidence aggregation

The chat path uses `hybrid_rerank` mode. A reranker reorders the fused candidates (keeping
the top 8); duplicate or out-of-range indexes, scores outside [0, 1] or an empty result count as
failure. The default policy is **fail open**: keep the fused order, mark the stage *degraded* and
record `rerank_failed_open:<code>`; **fail closed** is configurable. With no reranker configured
(the configuration default) the stage is skipped as `rerank_provider_disabled`. The final five
candidates go to the evidence gate.

**Evidence gate.** `EvidenceSufficiencyGate` (`lexical-constraint-v1`) deliberately ignores
retrieval scores. It splits the question into aspects and requires each to be supported (defaults:
confidence ≥ 0.45, contribution ≥ 0.08 per hit, answer overlap 0.2). An empty result is refused as
`retrieval_empty`, weak support as `insufficient_evidence`.

**Grounding.** `GroundingService` then keeps only official sources, refuses when the question is
not covered or sources disagree on a policy's status, and drops an older version when a newer one
with the same document number or policy key exists (`newer_policy_available`).

::fig fig09

<div class="verified" markdown="1">
<span class="callout-head">Verified</span>
Replacing the BM25 scorer with an inverted-index implementation that scores only passages containing query terms made search on a 30,000-chunk
synthetic corpus 59 times faster at the median (535 → 9.0 ms) and cut retained memory from 991 MB
to 105 MB, with *identical* ranked results. The cost is a slower index build (3.70 → 5.45 s) and a
higher build peak (991 → 1,195 MB). Conditions: synthetic Chinese-script text with natural (Zipf) word frequencies, 60 queries,
top 20, 4-vCPU container; see Chapter 13.
</div>

<div class="boundary" markdown="1">
<span class="callout-head">Boundaries</span>
The evidence gate is lexical: evidence that repeats the question's terms without answering can
fool it, and it can refuse valid paraphrases; offline verification testing found it to be the main
source of false refusals. Refusing is the safer failure, but the cost is real (Chapter 7).
</div>

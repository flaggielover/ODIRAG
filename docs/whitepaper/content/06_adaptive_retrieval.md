# Adaptive retrieval

<p class="lede">A single top-5 search can drop the evidence for one half of a two-part question.
The adaptive retrieval controller can decompose, expand and iterate, but every step is bounded,
logged and switched off by default, because an offline experiment found a larger fixed search did
at least as well.</p>

### The problem

Questions such as "compare the eligibility rules of Programme A and Programme B" or "list the
conditions and the exceptions" need evidence from several places. With one search and a final
*k* of 5, the passages for one part can crowd out the other.

### Why the usual approach falls short

Agent-style loops search again until satisfied. Without hard limits they are slow,
non-deterministic and hard to debug: they retry, overrun their time and leave no record of why
they stopped.

### The ODIRAG design

The controller in `backend/app/retrieval/adaptive/` wraps the unchanged hybrid engine. Each
behaviour (decomposition, multi-query variants, adaptive channel weights, diversity, dynamic *k*,
iteration) has its own switch in `AdaptiveRetrievalConfig`, all off by default; with all off it is a
single budgeted top-5 search.

::fig fig10 86

**Decomposition and iteration.** A question is profiled by surface cues (comparison, enumeration,
condition, exception). Decomposition yields up to 4 sub-queries with up to 2 variants each. A
sub-query whose top three hits cover under 60% of its key terms gets one gap query next round, for
at most 2 rounds; results interleave round-robin. Dynamic *k* starts at 5, adds 2 per extra
sub-query and 2 for comparisons or enumerations, subtracts 2 for simple lookups, within 3 to 10.
Diversity uses maximal marginal relevance (MMR), which penalises near-repeats of chosen
passages (weight 0.3), with at most 2 chunks per document.

::fig fig11

**Budget and termination.** One budget covers all backend calls: at most 8 calls, 2,000 ms and 1
backend error, never retried. Timeouts are cooperative, so a backend that blocks is flagged as an
overrun, not hidden. Every run ends with a termination record (stop reason, calls, elapsed time,
overruns, timeouts, errors, degraded flag); partial results are still returned.

::fig fig12 84

<div class="verified" markdown="1">
<span class="callout-head">What was measured</span>
A small, simulated, lexical-only offline experiment (no dense model, reranker or Qdrant). At the
same final *k* = 5, gap-driven iteration recovered documents the single search dropped in 6 of 30
compound questions. But one fixed search with *k* = 10 to 15 was at least as complete in every
condition, with one call and lower latency. **The earlier claim that adaptive beats fixed retrieval was
withdrawn**; the recommendation is to tune the fixed pipeline's *k* first.
</div>

<div class="boundary" markdown="1">
<span class="callout-head">Boundaries</span>
{OFF} Not called by the chat service. {LIMITED} Never run with the vector channel, the reranker or a
real Qdrant; the compound questions come from only three independent topic clusters and were
drafted by an AI model. Decomposition patterns target Chinese text.
</div>

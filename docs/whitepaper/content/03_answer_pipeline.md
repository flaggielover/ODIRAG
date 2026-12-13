# From question to answer

<p class="lede">The chat path is a fixed sequence of stages. Each stage either passes evidence
forward or ends the request with an explicit, typed outcome, and every stage reports its status
into a persisted trace.</p>

### The problem

A retrieval-augmented generation (RAG) system retrieves passages and asks a language model to
answer from them. The common failure is that it *answers anyway*: the model fills gaps with
plausible text, cites passages that do not say what it says, or mixes an outdated rule with its
replacement. For official documents a confident wrong answer is worse than none.

### Why the usual approach falls short

A typical pipeline retrieves the top *k* passages, pastes them into a prompt and returns whatever
the model writes. Relevance scores stand in for "enough evidence", the model's citations are
trusted, and failures surface as exceptions or empty strings, with no record of *why*.

### The ODIRAG design

`ChatService` runs a typed stage sequence: **routing → structured query → retrieval → rerank →
evidence gate → evidence selection (grounding) → generation → citation validation → output safety
→ answer validation → persistence**. Three decisions follow:

1. **Outcomes are first-class.** A request ends as *answered*, *refused* or *error*. A refusal
   carries reason codes and a fixed message (shown in Chinese) saying the question cannot be
   answered reliably from verified evidence. Each stage reports ok, refused, degraded, skipped or
   error.
2. **Evidence decides, not scores.** Scores only rank candidates. Whether evidence is *enough* is
   decided by an evidence gate covering every aspect of the question, then by grounding rules on
   authority, conflicts and newer versions (Chapter 5).
3. **The model is never the authority on citations.** In LLM mode the model may only cite chunk IDs
   from the selected evidence; any other ID ends the request with a citation error, and the
   displayed citation is rebuilt from the stored chunk record (Chapter 7).

::fig fig06 84

## Two answer modes

| Mode | What produces the answer | Checks after evidence selection | Status |
|---|---|---|---|
| Extractive (default) | Quotes from the top three selected citations | Citation, output-safety and answer validation are recorded as *skipped*: there is no generated text to check | {LIVE} |
| LLM | A language model, prompted with the selected evidence only | Citation IDs must be in the selected evidence; output safety blocks unapproved links, images and raw HTML; the lexical answer verifier checks support | {LIVE} when configured |

With the extractive default a fresh installation never shows unchecked model-written text. LLM
answers are a configuration switch; the pre-2.0 v0.1.0-r6 deployment ran with remote embedding,
rerank and language-model providers.

## Structured questions

Counts over metadata ("how many notices did a department publish in a year?") are recognised by
deterministic patterns and answered from fixed SQLAlchemy templates, never model-written SQL.
Mixed questions run both the structured query and retrieval (`sql+rag`).

<div class="verified" markdown="1">
<span class="callout-head">Verified</span>
Stages, outcomes, failure categories and the refusal template live in `rag/outcome.py`, covered by
tests that drive `ChatService` with stub providers, traces included. Evaluation calls the same
`ChatService`, so it measures the production path, not a copy.
</div>

<div class="boundary" markdown="1">
<span class="callout-head">Boundaries</span>
The lexical answer verifier is deliberately simple and only applies in LLM mode. Claim-level
verification exists as Research Preview code and is not on this path (Chapter 7).
</div>

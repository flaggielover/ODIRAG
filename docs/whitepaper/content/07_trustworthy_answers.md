# Verified answers, citations and refusal

<p class="lede">An answer is only as trustworthy as the link between each of its statements and the
evidence behind it. ODIRAG checks that link with deterministic rules today, and is developing
claim-level verification as a Research Preview.</p>

### The problem

A generated answer can be fluent, cite real passages and still be wrong in one detail: "a one-off
payment" where the notice says "two instalments", "at least 50" where it says "at most 50", a
condition silently dropped. Whole-answer similarity measures do not see such errors, because
almost every word matches.

### Why the usual approach falls short

Typical guardrails compare the answer to the evidence as a whole (word overlap or embedding
similarity) or ask a second model "is this supported?". The first misses single contradicted
details; the second is costly, non-deterministic and itself needs verifying. Neither says *which*
statement failed or why.

## Claim-level verification {OFF}

The research verifier `claims-rules-v2` splits an answer into **atomic claims**, each one statement
bound to the citations it carries. Hedges and meta-statements are separated from factual claims.
Every factual claim is checked by deterministic rule families: coverage of key terms; values
(exact, upper bound, lower bound, range); dates with direction; exclusive sets; exceptions;
polarity; modality ("may" versus "must"); condition strength; dropped qualifiers; roles and
relations; and whether the cited chunk is the one that supports the claim. A claim is
*supported*, *not supported* or *contradicted*, with a reason such as
`claim_contradicted:<check>`; one failing factual claim rejects the whole answer.

**How the layers relate.** In production only the lexical verifier decides, and only in LLM mode.
An optional shadow hook, empty by default, can run the composite `lexical+rules-v0` (lexical
support plus number, negation and who-did-what checks) on the same input within 250 ms and 24,000
characters; it never changes the answer. The research tier adds `claims-rules-v2` and a hybrid
policy, `hybrid-v2`, that sends at most four uncertain claims to a natural-language inference (NLI)
model or an LLM judge under a fixed budget (8 calls, 6,000 prompt characters, 300 output tokens,
20 s). Escalation fails closed on error or timeout; citation failures are never escalated.

::fig fig13 84

::fig fig14 84

<div class="verified" markdown="1">
<span class="callout-head">What was measured</span>
On the v2 set (45 synthetic items, seen during development, so not an independent test), the
evidence gate plus `claims-rules-v2` was correct on 35 items against 24 for the shadow-hook
composite `lexical+rules-v0` with the same gate (McNemar's paired test, p = 0.00098). False accepts
(unsupported answers passed) fell from 11 of 25 to 3 of 25, and false rejects (supported answers
blocked) from 10 of 20 to 7 of 20.
</div>

## Citations and traceability {LIVE}

A citation is never free text from the model. In LLM mode the model may only cite chunk IDs from
the selected evidence; the displayed citation is rebuilt from the stored chunk record with document
ID, chunk ID, title, source, publication date, URL, page and a quote of at most 220 characters.
Each chunk links back through its document version and crawl task to the official source, and each
request stores a query trace (retrieval candidates, selected evidence, stage statuses and timings)
that user feedback refers to.

::fig fig15

## Refusal and uncertainty {LIVE}

Every request ends in exactly one outcome. A refusal is a normal, typed result with reason codes,
not an error. Errors are classified into a small, non-sensitive set of categories (missing
credentials, timeout, transport, HTTP 4xx or 5xx, invalid response, provider error, cancelled,
unexpected) so that operators can act on them without seeing payloads. Answered requests still carry
uncertainty signals, such as a degraded rerank stage or superseded evidence dropped from the
citations.

::fig fig16

<div class="boundary" markdown="1">
<span class="callout-head">Boundaries</span>
{OFF} Claim-level verification and the hybrid policy are not wired into the chat service.
{LIMITED} The NLI and LLM judges have never been run against a real model; all verifier results
come from synthetic development sets, and the human-annotated Benchmark V2 test split is still
empty (Chapter 11).
</div>

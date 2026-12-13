# Current boundaries and next steps

<p class="lede">What ODIRAG 2.0 does not yet do, what has not been validated, and what has to happen
before the Research Preview can be switched on.</p>

## Status of every major capability

| Capability | Status | What is missing |
|---|---|---|
| Ingestion, review, versioning, indexing | {LIVE} | OCR engine for scanned PDFs (interface only) |
| Hybrid retrieval, RRF, rerank with fail-open policy | {LIVE} | Full Qdrant consistency validation at production scale |
| Evidence gate, grounding, citations, refusal | {LIVE} | Fewer false refusals: the lexical gate is the main source of them |
| Extractive and LLM answer modes, lexical verifier | {LIVE} | Real-model evaluation of answer quality on a human-annotated set |
| Evaluation runs with checkpoints and leases | {LIVE} | Independent heartbeat task (heartbeat is renewed at checkpoints) |
| Benchmark V2 tooling (offline) | {LIMITED} | Human-annotated, double-reviewed test split (0 items today) |
| Shadow verifier hook | {OFF} | Shadow-mode logging in a real deployment |
| Claim-level verification, hybrid escalation | {OFF} {LIMITED} | Real NLI and LLM judge runs; independent test data |
| Adaptive retrieval | {OFF} {LIMITED} | Experiment with the dense channel, reranker and real Qdrant |
| Policy intelligence | {OFF} {LIMITED} | Annotated evaluation on real policy texts; legal-date conventions |
| Untrusted-content screening | {OFF} {LIMITED} | Measurement of enforce mode with a real model |
| External alert notifications | {PLANNED} | An authorised notification channel |
| High availability | {PLANNED} | Multi-node topology; today's design is single-node recovery |

## Recorded technical debt

The final stabilisation review recorded ten debt items instead of rushing fixes. The most
relevant: the evaluation heartbeat is renewed only at checkpoints; a run can stay queued if the
broker publish fails; a Redis cache error fails retrieval instead of degrading, and cache keys omit
the vector space; six tests marked as expected failures do not check which exception is raised; the vector store is not yet
part of the corpus version.

## Validation that needs external resources

<div class="keep" markdown="1">

Out of reach in this cycle, and prerequisites for enabling any Research Preview component:

- a full Qdrant consistency check and a production-scale migration;
- real NLI inference and real LLM-judge runs;
- a double-annotated Benchmark V2 test split;
- evaluation with a real language model on the real corpus;
- prompt-injection testing against a real model;
- measured content-security-policy behaviour at the production edge proxy;
- complete Celery kill and redelivery fault experiments.

</div>

## Sequencing

1. **Deploy ODIRAG 2.0** through the release and transactional deploy path with every Research
   Preview switch off, delivering the foundation fixes on their own.
2. **Build the independent Benchmark V2 test split** and re-run the quality evaluation.
3. **Run the shadow verifier in production** and compare it with the live verifier before anything
   may change an answer.
4. **Evaluate each Research Preview component** against the unchanged pipeline, one at a time, and enable
   only what measurably helps.

<div class="note" markdown="1">
<span class="callout-head">Data boundary</span>
Corpus redistribution rights, a legal review and a human privacy review are prerequisites for any
formal data release. None has been completed.
</div>

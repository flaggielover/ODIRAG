# Verifier claim-level sets v2 (synthetic, single author)

| File | Role | Items | Labels | sha256 |
|---|---|---|---|---|
| `verifier_claims_dev_v2.jsonl` | development (tuning allowed) | 73 (30 passages) | 33 supported / 32 contradicted / 8 not_supported | `194646215dd42f02d960a22ea17a4b27527fa4e9fc8f6eecb9ce14828d9b48bd` |
| `verifier_claims_heldout_v2.jsonl` | held-out (report only) | 45 (20 passages) | 20 / 20 / 5 | `6d56d53866b7a6652104b7affd298434d78d31c2643796b73493a9549df60468` |

Both were written by one author (an AI assistant) and committed **before** any Phase 3 verifier
code. The held-out set is hash-pinned in `scripts/eval/verifier_layers.py`; it is run once for
reporting and never used to choose rules or thresholds. Same-author held-out data is weaker than
independent data: it guards against overfitting to individual items, not against the author's
blind spots.

Design (fixes the v1 flaw in `docs/v2/VERIFIER_RESEARCH.md` §1.3): questions reuse the evidence
wording so that the claim layer can be measured on its own; the production query-coverage gate
is measured as a separate layer. Queries were **not** edited to pass the gate.

Phenomena: numbers, amount units, Chinese numerals, comparators, dates, deadline units
(工作日 vs 日), negation, double negation, exceptions, subject / role binding, necessary vs
sufficient conditions, over-generalisation, modality, cross-sentence and cross-paragraph
definitions, cross-document evidence, warranted and unwarranted uncertainty, citation binding
(`[n]` markers refer to the n-th evidence item), ratios, entities, paraphrase.

Labels: `supported`, `contradicted` (the evidence states the opposite or a different value),
`not_supported` (the evidence neither states nor contradicts it: additions, over-generalisation,
necessary-to-sufficient, a fact cited to the wrong document).

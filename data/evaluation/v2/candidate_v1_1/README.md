# Candidate set v1.1.0 (AI-authored, NOT human-verified)

**Status: `CANDIDATE_AI_AUTHORED`.** These are the same 61 items as v1.0.0 (`../candidate_v1`),
written by an AI assistant from the excerpts in `../candidate_corpus_v1`. Every item is
`provenance=llm_generated`, `status=candidate`, `split=dev`, `answerability_scope=excerpt`.
The schema keeps them out of `test`. They must not be reported as independent evaluation.

Changes from 1.0.0 (manifest `changelog`; per-item `corrections.json` gives the old value, the
new value and the reason):

| Item | Change | Reason (B6-05) |
|---|---|---|
| `storage-issuers` | evidence: heading + 现予印发 + signature | "研究制定" supports drafting, not issuing |
| `recycled-count` | answer: "落款列出7个部门"; evidence: signature block | a list ending in "等部门" does not fix a total |
| `eproc-repeal-unstated` | evidence: adds "自2025年7月10日起实施" | the answer's effective date had no span |
| `tuition-no-conflict` | type `conflict` → `comparison`; phenomena gain `comparison`, `hard_negative` | a cap vs. a value below it is comparison, not conflict |

Also changed:

- `published_on` is now the **latest** date among the item's documents, and unknown if any of
  them is undated (B6-03). In 1.0.0 it was the earliest date. Four multi-document items changed.
  Temporal splits use the corpus registry's per-document dates in any case.
- Evidence spans carry `quote_sha256` only, with no verbatim corpus text (B6-01).
  `app.benchmark.corpus.hydrate_spans` restores the quotes from the external corpus, after
  checking every span's hash.

The build script does not carry the quotes either (data governance round): every evidence span
is an anchor `Q(document prefix, start, end, sha256)`, and the quote is sliced from the external
corpus and hash-checked at build time. Rebuilt 1.0.0 and 1.1.0 items are byte-identical to the
pinned files (`cce39fd5…`, `ff9f4454…`). Answer points stay in the items as written: they are
short answer keys (titles, document numbers, dates, issuer lists; longest verbatim run 41
characters), kept pending the owner's legal review (`docs/research/phase2/BENCHMARK_V2_RESEARCH.md` §10).

Rebuild and check (repo root). This needs the external corpus text; see
`../candidate_corpus_v1/README.md`.

```bash
PYTHONPATH=backend python scripts/eval/build_candidate_items.py --out data/evaluation/v2/candidate_v1_1
```

```bash
PYTHONPATH=backend python scripts/eval/benchmark_v2.py check --items data/evaluation/v2/candidate_v1_1/items.jsonl --manifest data/evaluation/v2/candidate_v1_1/manifest.json --corpus-manifest data/evaluation/v2/candidate_corpus_v1/manifest.json --isolate-by topic --json data/evaluation/v2/candidate_v1_1/check_report.json
```

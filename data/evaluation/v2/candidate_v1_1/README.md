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
| `recycled-count` | answer: the count of bodies in the signature block; evidence: signature block | a list ending in "等部门" does not fix a total |
| `eproc-repeal-unstated` | evidence: adds a span over the effective-date clause | the answer's effective date had no span |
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
pinned files (`cce39fd5…`, `ff9f4454…`).

**Answer points are withheld (B6-07, data governance round 4).** Every `expected_answer_points`
entry in this directory is `withheld:sha256:<hex>`. The answer points are answer keys taken or
adapted from corpus text with no confirmed redistribution basis. Some are verbatim prose clauses,
and being short does not make them redistributable. The manifest's `items_sha256` is that of this
public view. The full file (sha256 `ff9f4454…`) is rebuilt locally from a gitignored answer-point
file. An earlier version of this README kept the answer points as "short answer keys"; that
reasoning is withdrawn (`docs/research/phase2/BENCHMARK_V2_RESEARCH.md` §10.4).

Getting the answer-point file is a deliberate, owner-authorised step. Nothing in the repository,
CI or the tests downloads or restores it.

1. Take the two full item files from history: 1.0.0 at `1e341cc` and 1.1.0 at `635eaf3`.
2. Extract the answer points from them:

```bash
PYTHONPATH=backend python scripts/eval/build_candidate_items.py --extract-answer-points candidate_items_1.0.0.jsonl candidate_items_1.1.0.jsonl --authorized-local-use --out data/external/benchmark_v2/candidate_v1/answer_points.json
```

Every option that reads full answer-point texts (`--extract-answer-points`, `--answer-points`)
refuses to run without `--authorized-local-use`, before any file is opened (B6-07-R). The flag
records the operator's confirmation that local use is permitted. It is not a legal clearance and
does not make the texts redistributable. Without either option the build writes the public view
and needs no answer-point file.

Only the two pinned full files are accepted, and the extracted mapping is checked against
`ANSWER_POINTS_SHA256`. Experiments that score answers (Phase 4/5 offline scripts) need the full
file. They pin its sha256 and refuse the public view.

Rebuild and check (repo root). This needs the external corpus text; see
`../candidate_corpus_v1/README.md`.

Public view (the tracked files):

```bash
PYTHONPATH=backend python scripts/eval/build_candidate_items.py --out data/evaluation/v2/candidate_v1_1
```

Full items, local only (needs the answer-point file above and `--authorized-local-use`):

```bash
PYTHONPATH=backend python scripts/eval/build_candidate_items.py --answer-points data/external/benchmark_v2/candidate_v1/answer_points.json --authorized-local-use --out data/external/benchmark_v2/candidate_v1_1
```

Check. It gives the same report on the public view and on the full file:

```bash
PYTHONPATH=backend python scripts/eval/benchmark_v2.py check --items data/evaluation/v2/candidate_v1_1/items.jsonl --manifest data/evaluation/v2/candidate_v1_1/manifest.json --corpus-manifest data/evaluation/v2/candidate_corpus_v1/manifest.json --json data/evaluation/v2/candidate_v1_1/check_report.json
```

The tracked `check_report.json` was generated without `--isolate-by topic`; its `independence` is
27 groups (largest 6). An earlier version of this README listed the command with
`--isolate-by topic`, which gives 12 groups (largest 14). Both figures are in the research report
§3.2.

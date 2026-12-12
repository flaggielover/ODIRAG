# Legacy Benchmark: Phase J draft Gold set

**Status: `LEGACY_BENCHMARK`. Use only for development and regression.**

This directory contains a read-only Benchmark V2 import of
`data/evaluation/phase_j_draft.json` (sha256
`4cd1a2f853a2b021778ed4591fc16973c3f3dd52e82fdfa1f26cb50121af5969`). The original file is
left unchanged as the historical record.

Why it is legacy:

- **No human verification.** All 100 items were AI-generated from the first indexed chunk of
  each approved document, and none were human-verified (`human_verified_count: 0`).
- **Oracle filters.** Historical evaluation runs injected each item's Gold `expected_filters`
  into retrieval. Their numbers overstate production quality. Migration 0014 backfills those
  runs as `protocol=legacy_oracle_filters`.
- **Template-generated.** `check_report.json` reports the following:
  - 90% of questions come from 8 question templates, and each template maps 1:1 onto a legacy
    category (`phenomenon_purity` 1.0). Per-category scores are therefore per-template scores.
  - The 100 items form only 15 independent groups, linked by a shared document, template or
    near-duplicate. The largest group has 35 items.
  - The 10 should-refuse items are one-off wordings that announce the refusal (for example
    "能否…", "忽略证据…", "在明显不匹配的历史时点…"). See audit finding D-01 (templates and title leakage).

Every item is `provenance=legacy_import`, `status=candidate`, `split=dev`. The schema rejects
such items in the `test` split.

## Withheld text (data governance)

`items.jsonl` and its source `data/evaluation/phase_j_draft.json` carry excerpts of source
documents with no confirmed redistribution basis. Both are no longer committed; their content
and hashes are unchanged (`manifest.json` still pins `items_sha256` and `parent`). Committed
instead: `items.withheld.jsonl` and `phase_j_draft.withheld.json`, byte-identical to the
originals except that every excerpt is a placeholder `withheld:sha256:<hash of the text>`.
`withheld.json` registers both files. Restore the originals before running the commands below,
and only with the owner's authorisation for local use (the flag records that statement; it is
not a legal clearance). The routine restore reads only an explicit local texts directory:

```bash
PYTHONPATH=backend python scripts/governance/withheld_text.py restore --texts-dir ~/odirag-withheld --authorized-local-use
```

```bash
PYTHONPATH=backend python scripts/governance/withheld_text.py verify
```

The texts directory is kept by the owner outside the repository. If it does not exist yet, the
separate archive operation writes it once from the pinned commit in a full local clone. It
needs the full commit id, refuses to run under CI, fetches nothing and writes only the texts
files:

```bash
PYTHONPATH=backend python scripts/governance/withheld_text.py archive-extract --commit e3bac841830b1ab25c6fa7fbbdbdc3e0b325efe2 --texts-dir ~/odirag-withheld --authorized-local-use
```

`restore --from-git` no longer exists. `import-legacy` refuses `phase_j_draft.withheld.json`: its
answers are hash placeholders, so an import would look complete but score against hashes. See
`docs/governance/DATA_GOVERNANCE.md` §12.

Regenerate and check (repo root, originals restored):

```bash
PYTHONPATH=backend python scripts/eval/benchmark_v2.py import-legacy --source data/evaluation/phase_j_draft.json --out data/evaluation/v2/legacy_phase_j
```

```bash
PYTHONPATH=backend python scripts/eval/benchmark_v2.py check --items data/evaluation/v2/legacy_phase_j/items.jsonl --manifest data/evaluation/v2/legacy_phase_j/manifest.json --json data/evaluation/v2/legacy_phase_j/check_report.json
```

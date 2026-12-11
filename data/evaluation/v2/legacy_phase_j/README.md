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

Regenerate and check (repo root):

```bash
PYTHONPATH=backend python scripts/eval/benchmark_v2.py import-legacy --source data/evaluation/phase_j_draft.json --out data/evaluation/v2/legacy_phase_j
```

```bash
PYTHONPATH=backend python scripts/eval/benchmark_v2.py check --items data/evaluation/v2/legacy_phase_j/items.jsonl --manifest data/evaluation/v2/legacy_phase_j/manifest.json --json data/evaluation/v2/legacy_phase_j/check_report.json
```

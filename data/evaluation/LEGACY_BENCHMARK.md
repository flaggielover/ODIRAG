# Legacy evaluation data in this directory

- `phase_j_draft.json` is the **Legacy Benchmark**. It is an AI-generated draft with no human
  verification, and its scores were measured with oracle Gold filters. Keep it unchanged as
  history. Its Benchmark V2 import and quality report are in `v2/legacy_phase_j/`.
- `evaluation_results.json` and `phase_ab_benchmark.json` are historical artifacts produced
  from that set. They are not production-quality measurements.
- New evaluation data follows `docs/v2/BENCHMARK_V2_SPEC.md`. Synthetic data, such as
  `v2/verifier_challenge_v0.jsonl`, is for development and regression only.

## Withheld text (data governance)

The excerpt text of `phase_j_draft.json` (its `expected_answer` values, the first indexed chunk
of each source document) has no confirmed redistribution basis, so the file is no longer
committed. Its content is unchanged and restorable byte for byte (sha256 `4cd1a2f8…5969`):

- committed instead: `v2/legacy_phase_j/phase_j_draft.withheld.json`, identical except that each
  excerpt is a placeholder naming its sha256 (ids, questions, labels, sources, filters kept);
- restore (owner-authorised local use only): `PYTHONPATH=backend python
  scripts/governance/withheld_text.py restore --texts-dir DIR --authorized-local-use` from the
  owner's local texts files (written once by the separate `archive-extract` operation), then
  every historical tool works unchanged;
- tools that need the excerpt text refuse the withheld view: `import-legacy` and the local
  evaluation runner stop with an error instead of using hash placeholders as answers;
- tools that read only non-withheld fields (`scripts/benchmark_rag_performance.py`) use the
  withheld view when the original is absent.

See `docs/governance/DATA_GOVERNANCE.md`.


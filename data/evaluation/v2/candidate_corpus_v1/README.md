# Candidate corpus v1 (excerpts) — metadata only (1.1.0)

91 excerpts of public government documents from national ministries and Sichuan provincial
departments. They are taken from the quotes already stored in the read-only legacy draft
`data/evaluation/phase_j_draft.json` (sha256 `4cd1a2f8…5969`, on master).

## Release state (B6-01)

Three questions are recorded separately for each document, and each answer needs a
verification record:

| Question | Field | State of all 91 documents |
|---|---|---|
| Is the source page publicly accessible? | `access_status` | `not_checked`: government sites are not reachable from the research environment |
| Does the registered text match the source? | `source_verification` | `unverified` |
| Is there a basis to redistribute the text? | `redistribution_status` | 36 `candidate_basis` (Article 5 assessment, not a legal opinion), 55 `not_assessed`; **none approved** |
| Has it been reviewed for personal information? | `sensitivity_review` | `automated_scan_only` (regex screen; 1 document has a named person, see manifest `limitations`) |

`publisher` and `retrieved_at` are unknown for every document and are left empty, not inferred.
`published_on` comes from the legacy record and is `unverified`; 23 documents have no date.
`release_blockers()` (in `backend/app/benchmark/corpus.py`) therefore blocks all 91 documents.
The manifest field `release_gate` counts the blockers.

Because nothing is cleared, the repository carries only **metadata**: `documents.metadata.jsonl`
holds identity, provenance, content hash and governance state, with no text. The texts are an
**external input**: `data/external/benchmark_v2/candidate_corpus_v1/texts.jsonl`, which is
gitignored and pinned by `documents_sha256` in `manifest.json`. `load_external_corpus` refuses a
missing file, a file whose hash differs, or a text whose `content_sha256` differs.

Version 1.0.0 committed the texts as `documents.jsonl` (sha256 `8f6abd75…`, commit `1e341cc`).
That file is withdrawn from HEAD and kept in the manifest `history`. Git history was not
rewritten. The same excerpts are also present on master inside `phase_j_draft.json`, which
this branch does not modify (see `docs/research/phase2/BENCHMARK_V2_RESEARCH.md`, section on
redistribution).

To clear a document for release, record each of these, with the reviewer's name:

- an `access` record with `access_status=reachable`;
- a `source_match` record with `source_verification=matched`;
- a `redistribution` record signed by `redistribution_approved_by`, with a
  `redistribution_basis` and `redistribution_status=approved`;
- a human `sensitivity` record with `reviewed_clear`;
- the publisher and `retrieved_at`.

## Regenerate the external text (repo root)

```bash
PYTHONPATH=backend python scripts/eval/build_candidate_corpus.py --out data/evaluation/v2/candidate_corpus_v1
```

The texts are byte-for-byte deterministic (`documents_sha256` must match). `created_at`, the
screen's `checked_at` and therefore `metadata_sha256` change on each rebuild. Commit a rebuilt
metadata file only as a new corpus version.

# Candidate set v1 (AI-authored, NOT human-verified)

**Status: `CANDIDATE_AI_AUTHORED`.** 61 items written by an AI assistant from the excerpts in
`../candidate_corpus_v1`. Every item is `provenance=llm_generated`, `status=candidate`,
`split=dev`, `answerability_scope=excerpt`. The schema rejects such items in `test`; they must
not be reported as independent evaluation.

Use: annotation pilot (two independent annotators + adjudication, see
`docs/research/phase2/ANNOTATION_GUIDELINES.md`), and development of retrieval / verification
/ policy-reasoning components.

Properties (`check_report.json`): 0 errors; 65 evidence spans verified character-by-character
against the corpus; no templates; no question quotes a document title; unanswerable items are
minimal edits (`variant_of`) of answerable ones. Excerpt-scoped refusal labels must be
re-checked against full documents before any item is accepted.

Rebuild and check (repo root):

```bash
PYTHONPATH=backend python scripts/eval/build_candidate_items.py --out data/evaluation/v2/candidate_v1
```

```bash
PYTHONPATH=backend python scripts/eval/benchmark_v2.py check --items data/evaluation/v2/candidate_v1/items.jsonl --manifest data/evaluation/v2/candidate_v1/manifest.json --corpus data/evaluation/v2/candidate_corpus_v1/documents.jsonl --isolate-by topic --json data/evaluation/v2/candidate_v1/check_report.json
```

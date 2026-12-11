# Candidate corpus v1 (excerpts)

91 excerpts of public government documents (ministries and Sichuan provincial departments),
taken from the quotes already stored in the read-only legacy draft
`data/evaluation/phase_j_draft.json` (sha256 `4cd1a2f8…5969`). Each record keeps the source URL,
the legacy record it came from, a content hash, the document kind and a **candidate** license
assessment (Article 5 of the PRC Copyright Law for normative documents and notices;
`needs_review` for interpretations, interviews, news and standards). Nothing here is a legal
conclusion.

Every document is `content_scope=excerpt` (the first indexed chunk). The source sites were not
re-fetched: they are not reachable from the research environment. `published_on` comes from the
legacy record and is unverified; 23 documents have no date.

Rebuild (repo root):

```bash
PYTHONPATH=backend python scripts/eval/build_candidate_corpus.py --out data/evaluation/v2/candidate_corpus_v1
```

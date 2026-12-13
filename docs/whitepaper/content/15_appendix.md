# Appendix {: .unnumbered }

## A. Glossary {: .unnumbered }

| Term | Meaning in this document |
|---|---|
| RAG | Retrieval-augmented generation: answering from passages retrieved for the question rather than from a model's memory. |
| Chunk | A passage of an approved document (about 800 characters, split at headings) with a stable, versioned ID. |
| BM25 | A keyword ranking function: scores passages by how often the question's terms occur, adjusted for length and rarity. |
| Vector search | Semantic search: question and passages are embedded as vectors and compared by similarity. |
| RRF | Reciprocal Rank Fusion: merges rankings by position, 1 / (60 + rank) per channel. |
| Reranker | A model that reorders candidate passages by relevance to the question. |
| Evidence gate | The rule that decides whether retrieved passages cover every aspect of the question. |
| Grounding | The rules that decide which passages may be cited (official, current, non-conflicting). |
| Atomic claim | One self-contained statement from an answer, checked on its own against its evidence. |
| NLI | Natural-language inference: classifying whether a text entails, contradicts or is neutral to another. |
| Leakage component | A group of benchmark items linked by a shared document, chunk, family, template or near-duplicate question; it never spans splits. |
| SSRF | Server-side request forgery: tricking a server into fetching internal addresses. |
| SBOM | Software bill of materials: the list of components inside a released image. |
| Research Preview | A release stage, not academic research: merged, tested, documented code that is off by default until validated in a real environment. |

## B. Key defaults {: .unnumbered }

| Setting | Default | Where |
|---|---|---|
| Chat retrieval mode | `hybrid_rerank` | `services/chat.py` |
| BM25 / vector top *k*, RRF *k* | 20 / 20, 60 | `config.py` |
| Rerank keep / final top *k* | 8 / 5 | `config.py` |
| Rerank provider, failure policy | none, fail open | `config.py` |
| Answer provider | extractive | `config.py` |
| Evidence gate: confidence, hit contribution, answer overlap | 0.45, 0.08, 0.2 | `config.py` |
| Chunking: target, min, max, overlap (characters) | 800, 160, 1,200, 120 | `config/chunking.yaml` |
| Access / refresh token lifetime | 30 minutes / 7 days | `config.py` |
| Crawl recovery: stale after, attempts, sweep | 30 min, 3, every 60 s | `config.py`, `tasks/celery_app.py` |
| Evaluation: stale after, sweep | 15 min, every 300 s | `config.py`, `tasks/celery_app.py` |
| Shadow verifiers, untrusted-content mode | none, off | `config.py` |
| Adaptive retrieval switches | all off | `retrieval/adaptive/controller.py` |
| Policy intelligence | disabled | `policy_intelligence` |

## C. Reproducing this document {: .unnumbered }

Rebuild from the sources in `docs/whitepaper/`; system packages, fonts and the pinned Python
environment (`requirements.txt`) are listed in its README:

```bash
python docs/whitepaper/tools/collect_stats.py --commit 883016d \
       --out docs/whitepaper/data/repo_stats.json      # git and cloc statistics
python docs/whitepaper/diagrams/render_all.py          # 27 diagrams: SVG + PNG + catalog
python docs/whitepaper/charts/make_charts.py           # 5 charts: SVG + PNG + catalog
python docs/whitepaper/build/build.py                  # HTML + PDF into dist/
```

Diagrams are Python-drawn SVG (overflowing text is rejected), charts use matplotlib, and WeasyPrint
sets the PDF. Every number traces to a row in `FACT_CHECK.md` with its source and verification level.

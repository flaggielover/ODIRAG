# Ingestion, review and indexing

<p class="lede">Before a passage can be cited it has to come from a registered official source,
survive parsing, cleaning and review, and be indexed with an identity that never changes.</p>

### The problem

Answer quality is bounded by corpus quality. Official sources repeat notices across pages, put the
real content in PDF or spreadsheet attachments, revise documents in place and mix announcements
with navigation noise. Without versions and approval, an index drifts from what anyone checked.

### Why the usual approach falls short

Ad-hoc scripts download, split and embed in one pass. Re-runs duplicate or orphan vectors, no one
can tell which page version a vector came from, and "approved for use" is not a state at all.

### The ODIRAG design

- **Safe acquisition.** Crawl tasks run in the Celery worker against registered sources. The HTTP
  client refuses non-public addresses (private, loopback, link-local, multicast, reserved),
  re-validates DNS on every redirect and streams downloads with size limits (Chapter 12).
- **Parsing and cleaning.** HTML, PDF, DOCX, XLSX, text and ZIP-metadata parsers sit behind one
  registry; cleaners remove boilerplate; a canonical hash catches exact copies, and SimHash
  fingerprints catch near-duplicates.
- **Versions and lineage.** Each change creates an immutable document version; `data_lineage`
  links source → crawl task → document version, so any chunk traces back to its page and fetch.
- **Review before use.** A rule filter rejects obvious non-documents; a language model reviews the
  rest against a versioned prompt with a strict output schema and extracts structured fields;
  uncertain cases go to manual review in the console. If the model is unavailable, the document
  waits in *pending LLM* instead of being approved by default.
- **Index only approved documents.** Indexing splits approved documents into heading-aware chunks
  (target 800 characters, minimum 160, maximum 1,200, overlap 120), embeds them into Qdrant and
  rebuilds the BM25 snapshot. Stable, versioned chunk IDs make re-indexing idempotent, and
  vectors for deleted chunks are removed.

::fig fig07

### Implementation notes

Attachments have a dedicated service and a back-fill script; their text is indexed as chunks of the
parent document. Indexing runs in the API process on request (the re-index endpoint), not in the
worker, and the BM25 rebuild runs in a background thread so the event loop keeps serving.

<div class="verified" markdown="1">
<span class="callout-head">Verified</span>
Moving the BM25 rebuild off the event loop cut the longest event-loop stall on a 30,000-chunk
synthetic corpus from 5,797 ms to 148 ms (offline benchmark, 4-vCPU container; Chapter 13). Fetching
indexed chunks with an explicit column list cut listing 12,000 chunks from 1.53 s to 0.16 s on a
local PostgreSQL 16.
</div>

<div class="boundary" markdown="1">
<span class="callout-head">Boundaries</span>
Scanned PDFs need an OCR provider; the OCR interface exists but no OCR engine is bundled. The
crawler's live acceptance was carried out on the pre-2.0 release.
</div>

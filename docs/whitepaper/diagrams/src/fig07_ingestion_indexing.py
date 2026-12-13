from lib import ACCENT, INK_2, MUTED, Diagram

META = {
    "id": "fig07",
    "number": 7,
    "title": "Document import, parsing, chunking and index construction",
    "caption": (
        "Ingestion turns an official source into approved, versioned documents; indexing turns "
        "approved documents into chunks, vectors and a BM25 snapshot. Stable chunk identities make "
        "re-indexing idempotent."
    ),
    "sources": ["backend/app/crawler/", "backend/app/parsers/registry.py",
                "backend/app/cleaners/", "backend/app/deduplication/",
                "backend/app/services/versioning.py", "backend/app/services/review.py",
                "backend/app/services/indexing.py", "backend/app/chunking/heading.py",
                "config/chunking.yaml", "backend/app/services/bm25.py"],
}


def build() -> Diagram:
    d = Diagram(height=420)
    # Stage 1: ingestion row
    d.group(14, 10, 732, 176, "Ingestion", ic="doc")
    xs = [26, 170, 314, 458, 602]
    w = 132
    items = [
        ("src", "Official source", "YAML sites · columns · adapters"),
        ("crawl", "SSRF-safe crawl", "DNS + redirect checks · size limits"),
        ("parse", "Parser registry", "HTML · PDF · DOCX · XLSX · TXT · ZIP"),
        ("clean", "Clean + dedupe", "exact hash · SimHash"),
        ("ver", "Version snapshot", "changed fields · lineage"),
    ]
    rh = d.row_height(w, [(a, b) for _, a, b in items])
    for x, (bid, lab, sub) in zip(xs, items, strict=True):
        d.box(bid, x, 42, w, rh, lab, sub, kind="core" if bid != "src" else "default")
    for a, b in zip(items, items[1:], strict=False):
        d.connect(a[0], "r", b[0], "l")
    # attachments + review below
    ay = 42 + rh + 16
    d.box("att", 170, ay, 276, 40, "Attachment processing", "pinned DNS · byte-hash · atomic write",
          align="left", ic="box")
    d.box("rev", 458, ay, 276, 40, "Review", "rules → LLM (Direct / Coze) → manual",
          align="left", ic="check", kind="core")
    d.connect("crawl", "b", "att", "t", fa=0.5, fb=0.1, color=MUTED, dash="4.5 3")
    d.connect("ver", "b", "rev", "t", fa=0.5, fb=0.83, color=INK_2)

    # Stage 2: indexing
    iy = 206
    mark = len(d.parts)
    items2 = [
        ("chunk", "Heading-aware chunks", "800 target · 160–1 200 · 120 overlap"),
        ("emb", "Embedding batches", "Redis cache · retry · cost metadata"),
        ("qd", "Qdrant upsert", "stable chunk IDs · payload filters"),
        ("pgc", "Replace PG chunks", "atomic · lineage rows"),
        ("bm", "BM25 snapshot", "rebuilt from relational chunks"),
    ]
    rh2 = d.row_height(w, [(a, b) for _, a, b in items2])
    for x, (bid, lab, sub) in zip(xs, items2, strict=True):
        d.box(bid, x, iy + 34, w, rh2, lab, sub, kind="store" if bid in ("qd", "pgc", "bm") else "core")
    for a, b in zip(items2, items2[1:], strict=False):
        d.connect(a[0], "r", b[0], "l")
    by = iy + 34 + rh2 + 14
    d.box("stale", 26, by, 420, 30, "Delete stale vector points, then mark document indexed",
          align="left", kind="muted")
    d.box("cons", 458, by, 276, 30, "Corpus manifest · consistency check", align="left",
          kind="muted")
    d.group(14, iy, 732, by + 30 + 12 - iy, "Indexing", ic="layers", at=mark)
    r = d.boxes["rev"]
    c = d.boxes["chunk"]
    ax = c.x + c.w * 0.75
    d.path([(r.x + r.w * 0.5, r.y + r.h), (r.x + r.w * 0.5, iy - 8), (ax, iy - 8),
            (ax, iy + 34)], color=ACCENT, label="approved documents only", label_at=(330, iy - 8))
    d.height = by + 30 + 52
    d.legend(14, by + 62, [("core", "Processing step"), ("store", "Persisted index"),
                           ("solid", "Data flow"), ("dashed", "Attachment path")])
    return d

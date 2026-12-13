from lib import ACCENT, INK, INK_2, MUTED, SMALL, Diagram

META = {
    "id": "fig08",
    "number": 8,
    "title": "Hybrid retrieval: BM25 and vector search fused by Reciprocal Rank Fusion",
    "caption": (
        "Both channels return their top 20 under the same filters, and Reciprocal Rank Fusion merges "
        "them by position, not raw score. A failing channel is a recorded stage error; there is no "
        "silent single-channel fallback."
    ),
    "sources": ["backend/app/retrieval/engine.py", "backend/app/retrieval/rrf.py",
                "backend/app/retrieval/analysis.py", "backend/app/services/bm25.py",
                "backend/app/vector_store/", "backend/app/embeddings/"],
}


def build() -> Diagram:
    d = Diagram(height=470)
    d.box("q", 14, 76, 92, 56, "Question")
    d.box("an", 124, 54, 150, 100, "Query analysis",
          "normalise · infer date and region filters · reject unknown filter keys", kind="core")
    d.box("bm", 300, 24, 280, 58, "BM25 postings index",
          "in-process snapshot · top 20 · metadata filters", kind="core")
    d.box("emb", 300, 126, 132, 58, "Embed query", "remote provider · Redis cache", kind="core")
    d.box("qd", 448, 126, 132, 58, "Qdrant search", "top 20 · payload filters", kind="core")
    d.box("rrf", 604, 24, 142, 160, "Reciprocal Rank Fusion",
          "dedupe by chunk ID · keep channel origins · pass the top 8 on", kind="core")
    d.connect("q", "r", "an", "l")
    d.connect("an", "r", "bm", "l", fa=0.3)
    d.connect("an", "r", "emb", "l", fa=0.7)
    d.connect("emb", "r", "qd", "l")
    d.connect("bm", "r", "rrf", "l", fb=29 / 160)
    d.connect("qd", "r", "rrf", "l", fb=131 / 160)
    # consistency check
    d.box("cons", 448, 214, 132, 46, "Index consistency", "warns on drift only", kind="muted")
    d.connect("qd", "b", "cons", "t", color=MUTED, dash="4.5 3")
    d.box("out", 604, 214, 142, 46, "Fused candidates", "to the rerank stage")
    d.connect("rrf", "b", "out", "t")

    # formula strip
    y = 290
    d.rect(14, y, 732, 40, fill="#F7F8FA", stroke="#E4E7EC", r=8)
    d.text(28, y + 25, "RRF score", SMALL + 0.5, 600, INK_2)
    d.text(104, y + 25.5, "score(chunk) = Σ over channels  1 / (k + rank),   k = 60",
           11, 500, INK, mono=True)
    d.text(732, y + 25, "rank-based: no score normalisation needed", SMALL, 500, MUTED, "end")

    # illustrative example
    y = 346
    d.group(14, y, 450, 108, "Illustrative example (synthetic ranks)", ic="flask")
    rows = [("chunk A", "1", "3", "1/61 + 1/63 = 0.0323", "1"),
            ("chunk C", "—", "1", "1/61 = 0.0164", "2"),
            ("chunk B", "2", "—", "1/62 = 0.0161", "3")]
    hx = [30, 110, 168, 226, 420]
    heads = ["", "BM25", "vector", "fused score", "order"]
    for x, h in zip(hx, heads, strict=True):
        d.text(x, y + 44, h, SMALL, 600, MUTED)
    for i, r in enumerate(rows):
        yy = y + 64 + i * 15
        for j, (x, v) in enumerate(zip(hx, r, strict=True)):
            d.text(x, yy, v, 10, 500 if j == 0 else 400, INK if j == 0 else INK_2,
                   mono=j in (1, 2, 3, 4))
    # modes panel
    d.group(478, y, 268, 108, "Retrieval modes", ic="filter")
    d.chips(492, y + 32, 250, ["bm25", "vector", "hybrid", ("hybrid_rerank", "core")],
            size=9, gap=5, h=20)
    d.text(492, y + 78, "hybrid_rerank is the chat default; the others", SMALL, 400, INK_2)
    d.text(492, y + 92, "serve the search API and evaluation runs.", SMALL, 400, INK_2)
    _ = ACCENT
    return d

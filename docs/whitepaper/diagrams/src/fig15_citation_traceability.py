from lib import ACCENT, INK_2, MUTED, SMALL, STATUS, Diagram

META = {
    "id": "fig15",
    "number": 15,
    "title": "Citation binding and evidence traceability",
    "caption": (
        "The model may only cite selected chunk IDs, and the displayed citation is rebuilt from the "
        "stored record. Lineage links each chunk to its official source; each request stores a query "
        "trace that feedback refers to."
    ),
    "sources": ["backend/app/services/chat.py", "backend/app/rag/grounding.py",
                "backend/app/models/document.py", "backend/app/models/observability.py",
                "backend/app/services/indexing.py"],
}


def build() -> Diagram:
    d = Diagram(height=470)
    live = STATUS["live"]
    # lineage chain
    d.group(14, 10, 732, 112, "Provenance chain (data_lineage)", ic="branch")
    items = [("src", "Source", "official site · column"),
             ("task", "Crawl task", "fetch · parse · normalise"),
             ("ver", "Document version", "snapshot · hash"),
             ("chk", "Chunk", "chunk_id · page · section"),
             ("vec", "Vector point", "stable ID · embedding model")]
    x = 28
    for bid, lab, sub in items:
        d.box(bid, x, 44, 130, 62, lab, sub, kind="store")
        x += 142
    for a, b in zip(items, items[1:], strict=False):
        d.connect(a[0], "r", b[0], "l")
    # binding row
    by = 150
    d.box("sel", 28, by, 146, 70, "Selected evidence", "chunk IDs that passed the gate and "
          "grounding", kind="core")
    d.box("gen", 206, by, 146, 70, "Model answer", "may cite only selected chunk IDs")
    d.box("val", 384, by, 156, 70, "Citation validation",
          "unknown or missing ID → citation_error", kind="core")
    d.box("cit", 572, by, 160, 70, "Displayed citation",
          "rebuilt from the stored chunk record", kind="live")
    d.connect("sel", "r", "gen", "l")
    d.connect("gen", "r", "val", "l")
    d.connect("val", "r", "cit", "l")
    c = d.boxes["chk"]
    d.path([(c.x + c.w * 0.5, c.y + c.h), (c.x + c.w * 0.5, 134), (652, 134), (652, by)],
           color=ACCENT, dash="4.5 3", label="look up", label_at=(560, 134), label_color=ACCENT)
    # citation fields
    fy = 242
    d.text(572, fy, "CITATION FIELDS", SMALL, 600, MUTED, spacing=0.6)
    d.chips(572, fy + 8, 174, ["document_id", "chunk_id", "title", "source", "publication_date",
                               "url", "page", "quote ≤ 220"], size=8.6, h=18, gap=4)
    # query trace
    ty = 248
    d.group(14, ty, 540, 150, "Query trace (query_traces, one row per request)", ic="eye")
    fields = ["trace_id", "user_query", "query_type", "parsed_filters", "bm25_results",
              "vector_results", "fusion_results", "rerank_results", "rerank_metadata",
              "final_context", "stage_timings", "prompt_version", "prompt_snapshot",
              "evidence_decision", "model_name", "answer", "citations", "refusal",
              "latency_ms", "token_usage", "cost", "outcome", "failure_stage",
              "failure_category", "request_id", "stage_status"]
    end = d.chips(28, ty + 32, 512, fields, size=8.6, h=18, gap=4)
    d.text(28, end + 20, "Feedback rows (user_feedback) reference trace_id; answers, refusals and "
           "errors are all traced.", SMALL, 500, INK_2)
    d.height = ty + 150 + 18 + 28
    d.legend(14, ty + 168, [("store", "Persisted record"), ("core", "Check"),
                            ("live", "Shown to the user"), ("dashed", "Lookup / persistence")])
    _ = (live,)
    return d

from lib import ACCENT, MUTED, STATUS, Diagram

META = {
    "id": "fig03",
    "number": 3,
    "title": "Core module dependencies",
    "caption": (
        "Import relationships between the main backend modules, read from the source. "
        "EvaluationService drives the same ChatService the API uses; BM25RebuildService rebuilds the "
        "index the engine reads (dashed). From rag.verification the chat path uses only the lexical "
        "verifier and the shadow hook (empty by default); no research module is on the default path."
    ),
    "sources": ["backend/app/services/chat.py", "backend/app/retrieval/engine.py",
                "backend/app/runtime.py", "backend/app/services/evaluation.py",
                "backend/app/services/document_index.py", "backend/app/retrieval/adaptive/",
                "backend/app/rag/verification/", "backend/app/policy_intelligence/"],
}


def build() -> Diagram:
    d = Diagram(height=526)
    bw, bh = 150, 0
    col = [14, 200, 386, 586]

    def b(i, x, y, lab, sub, kind="default", w=150):
        h = Diagram.measure(w, lab, sub, mono_sub=True)
        d.box(i, x, y, w, max(h, 50), lab, sub, kind=kind, mono_sub=True)

    # entry points
    b("api", col[0], 20, "api/routes/chat", "search · chat · debug", w=160)
    b("evs", col[0], 120, "EvaluationService", "services/evaluation", w=160)
    b("idx", col[0], 250, "BM25RebuildService", "services/ document_index", w=160)
    b("rt", col[0], 360, "runtime.py", "provider wiring", kind="core", w=160)

    # orchestration
    b("chat", col[1] + 10, 20, "ChatService", "services/chat", kind="core", w=160)
    b("router", col[1] + 10, 120, "QueryRouter", "router/", w=118)
    b("eng", col[1] + 10, 250, "RetrievalEngine", "retrieval/engine", kind="core", w=160)

    # rag components
    b("gate", col[2] + 6, 20, "Evidence gate", "rag/evidence", w=170)
    b("grd", col[2] + 6, 82, "GroundingService", "rag/grounding", w=170)
    b("safe", col[2] + 6, 144, "Output safety", "rag/output_safety", w=170)
    b("llm", col[2] + 6, 206, "LLM orchestrator", "llm/ (direct · coze)", w=170)

    # retrieval deps
    b("bm25", col[2] + 6, 290, "BM25Index", "bm25/index", w=170)
    b("vec", col[2] + 6, 356, "Embedding + vectors", "embedding · vector_store", w=170)
    b("rr", col[2] + 6, 434, "Reranker + RRF", "rerank/ · retrieval/rrf", w=170)

    # research
    d.group(col[3] - 8, 18, 760 - col[3] - 6, 434, "Research Preview", ic="flask",
            label_color=STATUS["off"]["text"], tint=False, stroke=STATUS["off"]["stroke"],
            dash="4.5 3")
    b("ver", col[3] + 4, 44, "rag.verification", "claims-rules-v2 · hybrid · judges", kind="off", w=150)
    b("ada", col[3] + 4, 250, "retrieval.adaptive", "EngineSearchBackend", kind="off", w=150)
    b("pol", col[3] + 4, 360, "policy_intelligence", "standalone", kind="off", w=150)

    s = dict(color="#475467")
    d.connect("api", "r", "chat", "l", **s)
    d.connect("evs", "r", "chat", "l", fb=0.8, via=[(190, d.boxes["evs"].cy), (190, d.boxes["chat"].y + d.boxes["chat"].h * 0.8)], **s)
    d.connect("chat", "b", "router", "t", **s)
    d.connect("chat", "r", "gate", "l", **s)
    d.connect("chat", "r", "grd", "l", fa=0.75, via=[(376, d.boxes["chat"].y + d.boxes["chat"].h * 0.75), (376, d.boxes["grd"].cy)], **s)
    d.connect("chat", "r", "safe", "l", fa=0.75, via=[(376, d.boxes["chat"].y + d.boxes["chat"].h * 0.75), (376, d.boxes["safe"].cy)], **s)
    d.connect("chat", "r", "llm", "l", fa=0.75, via=[(376, d.boxes["chat"].y + d.boxes["chat"].h * 0.75), (376, d.boxes["llm"].cy)], **s)
    cb = d.boxes["chat"]
    d.connect("chat", "b", "eng", "t", fa=0.9, fb=0.9, **s)
    d.connect("idx", "r", "eng", "l", dash="4.5 3", color=MUTED)
    e = d.boxes["eng"]
    ey = e.y + e.h * 0.8
    for t in ("bm25", "vec", "rr"):
        d.connect("eng", "r", t, "l", fa=0.8, via=[(380, ey), (380, d.boxes[t].cy)], **s)
    d.connect("rt", "r", "eng", "b", color=ACCENT, label="builds", label_at=0.35)
    # research dependencies (dashed, into production interfaces)
    off = STATUS["off"]["stroke"]
    ch = d.boxes["chat"]
    v = d.boxes["ver"]
    d.connect("chat", "t", "ver", "l", fa=0.7,
              via=[(ch.x + ch.w * 0.7, 6), (574, 6), (574, v.cy)], dash="4.5 3", color=off,
              label="shadow hook (empty by default)", label_at=(470, 6))
    d.connect("ada", "l", "eng", "r", fa=0.3, fb=0.3, dash="4.5 3", color=off, label="adapts",
              label_at=(480, d.boxes["eng"].y + d.boxes["eng"].h * 0.3))
    d.legend(14, 508, [("core", "Orchestrator"), ("off", "Research module, off by default"),
                       ("solid", "Imports / calls"), ("dashed", "Optional / offline")])
    d.height = 526
    return d

from lib import ACCENT, MUTED, Diagram

META = {
    "id": "fig01",
    "number": 1,
    "title": "ODIRAG global system architecture",
    "caption": (
        "Operators use the Vue console behind Nginx. The API and the Celery worker host the same "
        "application services; PostgreSQL is the source of truth, and Redis, Qdrant and the BM25 "
        "snapshot can be rebuilt from it. Research Preview modules are merged but off by default."
    ),
    "sources": ["ARCHITECTURE.md", "backend/app/runtime.py", "backend/app/services/",
                "docker-compose.yml", "backend/app/tasks/celery_app.py"],
}


def build() -> Diagram:
    d = Diagram(height=544)
    L, LW = 14, 538  # left column
    RX, RW = 594, 152  # external column

    # Row A: clients and edge
    d.box("user", L, 14, 104, 52, "Operators", "admin · reviewer", ic=None)
    d.box("ui", 134, 14, 126, 52, "Vue 3 console", "14 views · TS")
    d.box("nginx", 276, 14, 110, 52, "Nginx", "headers · CSP · proxy")
    d.connect("user", "r", "ui", "l")
    d.connect("ui", "r", "nginx", "l")

    # Row B: processes
    d.box("api", L, 98, 342, 56, "FastAPI application",
          "JWT auth · Redis rate limit · structured errors · 88 handlers", kind="core")
    d.box("worker", 408, 98, L + LW - 408, 56, "Celery worker",
          "+ beat scheduler", kind="core")
    d.connect("nginx", "b", "api", "t", fb=(331 - 14) / 342)
    d.connect("api", "r", "worker", "l", dash="4.5 3", label="enqueue", label_at=(382, 112))

    # Row C: application services
    gy = 182
    bw = (LW - 24 - 3 * 10) / 4
    rows = [
        [("ing", "Ingestion", "crawl · parse · dedupe · version"),
         ("rev", "Review", "rules · LLM · manual"),
         ("idx", "Indexing", "chunk · embed · BM25"),
         ("rag", "Retrieval + RAG", "hybrid · grounding · citations")],
        [("eva", "Evaluation", "runs · reports · compare"),
         ("dis", "Source discovery", "gap scan · approval"),
         ("obs", "Observability", "traces · metrics · alerts"),
         ("res", "Research Preview", "adaptive · claims · policy")],
    ]
    rh = d.row_height(bw, [(lab, sub) for row in rows for _, lab, sub in row])
    gh = 34 + 2 * rh + 10 + 12
    d.group(L, gy, LW, gh, "Application services")
    for r, row in enumerate(rows):
        for c, (bid, lab, sub) in enumerate(row):
            kind = "off" if bid == "res" else "default"
            d.box(bid, L + 12 + c * (bw + 10), gy + 34 + r * (rh + 10), bw, rh, lab, sub,
                  kind=kind)
    d.path([(185, 154), (185, gy)])
    d.path([(476, 154), (476, gy)])

    # Row D: data
    sy = gy + gh + 30
    stores = [("pg", "PostgreSQL", "source of truth · 27 tables"),
              ("redis", "Redis", "cache · broker · limits"),
              ("qd", "Qdrant", "vectors · stable chunk IDs"),
              ("vol", "App data volume", "BM25 snapshot · files")]
    sh = d.row_height(bw, [(lab, sub) for _, lab, sub in stores])
    d.group(L, sy, LW, 32 + sh + 12, "State and indexes", ic="db")
    for c, (bid, lab, sub) in enumerate(stores):
        d.box(bid, L + 12 + c * (bw + 10), sy + 32, bw, sh, lab, sub, kind="store")
    for c in range(4):
        x = L + 12 + c * (bw + 10) + bw / 2
        d.path([(x, gy + gh), (x, sy)], color=MUTED)
    bottom = sy + 32 + sh + 12
    d.height = bottom + 40

    # External column
    d.group(RX, 98, RW, bottom - 98, "External", ic="globe", tint=False)
    ext = [("emb", "Embedding API"), ("rr", "Rerank API"), ("llm", "LLM API"),
           ("coze", "Coze workflow"), ("brave", "Brave Search"), ("gov", "Official websites")]
    for i, (bid, lab) in enumerate(ext):
        d.box(bid, RX + 12, 134 + i * ((bottom - 98 - 46) / 6), RW - 24, 46, lab, kind="ext")
    d.path([(L + LW, gy + 86), (RX, gy + 86)], color=ACCENT, label="provider\nprotocols",
           label_at=((L + LW + RX) / 2, gy + 58))

    d.legend(L, bottom + 18, [("core", "Process"), ("store", "Datastore"), ("ext", "External service"),
                      ("off", "Off by default"), ("solid", "Call"), ("dashed", "Async")])
    return d

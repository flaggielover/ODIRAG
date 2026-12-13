from lib import ACCENT_D, INK, INK_2, MUTED, SMALL, Diagram

META = {
    "id": "fig21",
    "number": 21,
    "title": "Data flow between services, PostgreSQL, Redis and Qdrant",
    "caption": (
        "Which process touches which store. PostgreSQL is the source of truth; Qdrant and the BM25 "
        "snapshot are derived and rebuildable; Redis holds only short-lived cache, rate-limit and "
        "queue state."
    ),
    "sources": ["backend/app/config.py", "backend/app/runtime.py",
                "backend/app/tasks/celery_app.py", "backend/app/api/routes/",
                "backend/app/services/indexing.py", "backend/app/bm25/index.py",
                "backend/app/models/", "deploy/production/compose.yml"],
}

STORES = [
    ("PostgreSQL", "source of truth"),
    ("Redis db 0", "cache · limits"),
    ("Redis db 1", "Celery broker"),
    ("Redis db 2", "Celery results"),
    ("Qdrant", "chunk vectors"),
    ("Data volume", "files · BM25"),
]

ROWS = [
    ("FastAPI backend", "API · chat · search · review · re-index",
     ["read · write", "read · write", "enqueue", "—", "search · upsert", "BM25 snapshot"]),
    ("Celery worker", "crawl · evaluation · discovery · recovery",
     ["read · write", "read · write", "consume", "write", "search", "reports · files"]),
    ("Celery beat", "periodic tasks",
     ["—", "—", "enqueue", "—", "—", "—"]),
]


def build() -> Diagram:
    d = Diagram(height=330)
    x0, cw = 176, 95
    hy = 14
    sh = d.row_height(cw - 4, STORES)
    for i, (name, sub) in enumerate(STORES):
        x = x0 + i * cw
        d.box(f"s{i}", x + 2, hy, cw - 4, sh, name, sub, kind="store")
    y = hy + sh + 14
    for name, sub, cells in ROWS:
        h = max(50.0, d.measure(154, name, sub, align="left"))
        d.box(f"r_{name}", 14, y, 154, h, name, sub, kind="core", align="left")
        for i, cell in enumerate(cells):
            x = x0 + i * cw
            empty = cell == "—"
            d.rect(x + 2, y, cw - 4, h, fill="#FFFFFF" if empty else "#EEF4FF",
                   stroke="#E4E7EC" if empty else "#B2CCFF", r=6)
            d.text(x + cw / 2, y + h / 2 + 3.5, cell, 9.4, 600 if not empty else 400,
                   MUTED if empty else ACCENT_D, "middle")
        y += h + 8
    ny = y + 10
    d.rect(14, ny, 732, 58, fill="#F7F8FA", stroke="#E4E7EC", r=8)
    d.text(28, ny + 22, "Rebuildable by design: Qdrant points and the BM25 snapshot are derived "
           "from PostgreSQL chunks with stable IDs.", SMALL + 0.3, 600, INK)
    d.text(28, ny + 40, "Rate limiting fails closed if Redis is unavailable (HTTP 503). Database numbers are "
           "defaults when no explicit broker or result URL is set.", SMALL, 400, INK_2)
    d.height = ny + 58 + 8
    return d

from lib import ACCENT, INK, MUTED, SMALL, Diagram

META = {
    "id": "fig02",
    "number": 2,
    "title": "Layered architecture and dependency direction",
    "caption": (
        "Dependencies point one way: routers call application services, services call domain logic, "
        "repositories and provider protocols, and only the bottom layer touches infrastructure. Names"
        " are the real packages under backend/app and frontend/src."
    ),
    "sources": ["ARCHITECTURE.md (Backend Boundaries)", "backend/app/*", "frontend/src/*"],
}

LAYERS = [
    ("Presentation", "frontend/src", ["views (14)", "api client", "auth state", "safeMarkdown",
                                      "safeUrl", "router"]),
    ("HTTP API", "app/api/routes", ["auth", "sources", "source_discovery", "crawl_tasks",
                                    "documents", "reviews", "search", "chat", "evaluations",
                                    "experiments", "feedback", "system", "health",
                                    "prometheus", "runtime.py (wiring)"]),
    ("Application services", "app/services", ["crawl", "parsing", "versioning", "review",
                                              "indexing", "bm25", "chat", "evaluation",
                                              "experiments", "feedback", "observability",
                                              "source_discovery", "attachment_*", "auth"]),
    ("Domain logic", "app/<package>", ["crawler", "parsers", "cleaners", "deduplication",
                                       "chunking", "retrieval", "router", "rag",
                                       "rag.verification", "evaluation", "benchmark", "corpus",
                                       ("retrieval.adaptive", "off"),
                                       ("policy_intelligence", "off")]),
    ("Persistence + providers", "app/repositories", [
        "repositories (11)", "models (27 tables)", "embedding", "rerank", "llm", "vector_store",
        "cache", "ocr"]),
    ("Infrastructure", "containers · external", ["PostgreSQL", "Redis", "Qdrant",
                                                  "file volume", "Celery", "Nginx (CSP)",
                                                  "external APIs"]),
]


def build() -> Diagram:
    d = Diagram(height=100)
    x0, lw = 46, 170
    cx = x0 + lw + 12
    cw = 760 - cx - 24
    y = 12
    tops = []
    for i, (name, path, chips) in enumerate(LAYERS):
        # measure chips height first by drawing into a scratch diagram
        probe = Diagram(height=10)
        end = probe.chips(cx, 0, cw, chips)
        bh = max(end + 24, 58)
        d.rect(x0, y, 760 - x0 - 14, bh, fill="#F7F8FA" if i % 2 == 0 else "#FFFFFF",
               stroke="#E4E7EC", r=10)
        d.text(x0 + 14, y + 24, name, 12.5, 600, INK)
        d.text(x0 + 14, y + 41, path, 10, 400, MUTED, mono=True)
        d.chips(cx, y + 12, cw, chips, kind="core" if i == 2 else "default")
        tops.append((y, bh))
        y += bh + 8
    # dependency arrow on the left
    d.path([(24, tops[0][0] + 8), (24, y - 14)], color=ACCENT, sw=1.6)
    d.raw(f'<text transform="translate(17,{(tops[0][0] + y) / 2:.0f}) rotate(-90)" '
          f'font-family="Inter" font-size="10.5" font-weight="600" fill="{ACCENT}" '
          f'text-anchor="middle" letter-spacing="0.7">DEPENDS ON</text>')
    d.legend(x0, y + 6, [("core", "Workflow owners"), ("default", "Module"),
                         ("off", "Off by default")])
    d.height = y + 28
    return d

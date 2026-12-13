from lib import ACCENT, FAINT, INK_2, MUTED, SMALL, Diagram, text_width

META = {
    "id": "fig04",
    "number": 4,
    "title": "Frontend, API, services and infrastructure: one chat request",
    "caption": (
        "An authenticated chat request in the default hybrid-plus-rerank mode. Every call that leaves"
        " the process goes through a provider protocol, and every request, refusal and error "
        "included, ends with a persisted trace."
    ),
    "sources": ["backend/app/api/routes/chat.py", "backend/app/services/chat.py",
                "backend/app/retrieval/engine.py", "backend/app/rate_limit.py",
                "frontend/src/utils/safeMarkdown.ts"],
}

LANES = [
    ("ui", "Console", "ChatView"),
    ("ng", "Nginx", "proxy · CSP"),
    ("api", "FastAPI", "routes/chat"),
    ("chat", "Chat", "ChatService"),
    ("eng", "Retrieval", "engine"),
    ("prov", "Providers", "embed · rerank · LLM"),
    ("st", "Stores", "PG · Redis · Qdrant"),
]


def build() -> Diagram:
    d = Diagram(height=600)
    n = len(LANES)
    left, right = 14, 746
    lw = (right - left - (n - 1) * 8) / n
    xs = {}
    for i, (k, lab, sub) in enumerate(LANES):
        x = left + i * (lw + 8)
        kind = "core" if k in ("chat", "eng") else ("ext" if k == "prov" else
                                                    "store" if k == "st" else "default")
        d.box(k, x, 10, lw, 56, lab, sub, kind=kind)
        xs[k] = x + lw / 2
    y_top, y_end = 66, 600
    for k in xs:
        d.line(xs[k], y_top, xs[k], y_end, color=FAINT, dash="2 3")

    y = [92]

    def msg(a: str, b: str, text: str, ret: bool = False, color: str = INK_2) -> None:
        yy = y[0]
        x1, x2 = xs[a], xs[b]
        d.path([(x1, yy), (x2, yy)], color=MUTED if ret else color, dash="4 3" if ret else None,
               sw=1.15)
        mx = (x1 + x2) / 2
        d.label(mx, yy - 9, text, MUTED if ret else INK_2)
        y[0] += 28

    def self_(a: str, text: str, color: str = ACCENT) -> None:
        yy = y[0]
        x = xs[a]
        d.path([(x, yy - 4), (x + 18, yy - 4), (x + 18, yy + 8), (x + 2, yy + 8)], color=color,
               sw=1.15, radius=3)
        w = text_width(text, SMALL, 500)
        d.rect(x + 24, yy - 9, w + 10, 18, fill="#FFFFFF", stroke="#E4E7EC", r=4)
        d.text(x + 29, yy + 3.6, text, SMALL, 500, color)
        y[0] += 30

    msg("ui", "ng", "POST /api/chat · Bearer JWT")
    msg("ng", "api", "proxy")
    msg("api", "st", "token version (PostgreSQL) · rate limit (Redis, fail closed)")
    msg("api", "chat", "answer(query)")
    self_("chat", "route: SQL · RAG · composite")
    msg("chat", "eng", "search(mode = hybrid_rerank)")
    self_("eng", "BM25 top 20 (in-process index)")
    msg("eng", "prov", "embed query (Redis cache first)")
    msg("eng", "st", "Qdrant vector top 20")
    self_("eng", "RRF fusion (k = 60)")
    msg("eng", "prov", "rerank top 8 · if configured (default: skipped)", ret=True)
    msg("eng", "chat", "final top 5 + stage trace", ret=True)
    self_("chat", "evidence gate → grounding checks")
    msg("chat", "prov", "LLM mode only: generate answer (default: extractive)", ret=True)
    self_("chat", "citations · output safety · validation")
    msg("chat", "st", "persist query trace (PostgreSQL)")
    msg("chat", "api", "ChatAnswer", ret=True)
    msg("api", "ui", "answer · citations · refusal reason", ret=True)
    self_("ui", "render sanitised Markdown")
    d.height = y[0] + 6
    return d

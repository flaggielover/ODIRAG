from lib import INK, INK_2, MUTED, SMALL, STATUS, Diagram, wrap

META = {
    "id": "fig25",
    "number": 25,
    "title": "Observability, exception handling and degradation",
    "caption": (
        "Requests carry an ID, emit bounded metrics and end in an answer, a refusal or a structured "
        "error. Two alerting paths watch the system; the table lists how each failure degrades. "
        "Alertmanager has an internal receiver only."
    ),
    "sources": ["backend/app/logging.py", "backend/app/metrics.py", "backend/app/errors.py",
                "backend/app/api/routes/health.py", "backend/app/services/observability.py",
                "backend/app/tasks/monitoring.py", "backend/app/services/chat.py",
                "backend/app/retrieval/engine.py", "backend/app/rate_limit.py",
                "deploy/production/monitoring/"],
}


def build() -> Diagram:
    d = Diagram(height=720)
    off, live = STATUS["off"], STATUS["live"]
    gw = 360
    # ---- signals -------------------------------------------------------------
    smark = len(d.parts)
    sig = [
        ("ctx", "RequestContextMiddleware",
         "X-Request-ID on every request and response; structured JSON logs"),
        ("met", "MetricsMiddleware → /metrics",
         "15 odirag_* metric families: HTTP, database, providers, RAG stages; bounded labels only"),
        ("prb", "Probes",
         "/health/live process · /health/ready fails closed with 503 · /api/system/health reports degraded "
         "with 200"),
        ("err", "Error envelope",
         "code · message · details · request_id; 422 validation · 409 conflict · 502 / 503 "
         "provider · 500 unexpected"),
        ("trc", "query_traces",
         "answers, refusals and failures persisted with stage statuses and timings"),
    ]
    y = 46
    for bid, lab, sub in sig:
        h = d.row_height(gw - 28, [(lab, sub)])
        d.box(bid, 28, y, gw - 28, h, lab, sub, mono_sub=False)
        y += h + 10
    left_bottom = y + 4
    # ---- alerting paths -------------------------------------------------------
    rx = 14 + gw + 12
    rw = 746 - rx
    gmark = len(d.parts)
    d.text(rx + 14, 50, "MONITORING COMPOSE PROJECT", SMALL - 0.4, 600, MUTED, spacing=0.5)
    bw = rw - 28
    y = 58
    for bid, lab, sub, kind in [
        ("prom", "Prometheus", "scrapes backend /metrics; node, cAdvisor, PostgreSQL, Redis and "
         "Qdrant metrics; Blackbox probes", "store"),
        ("rules", "Alert rules", "8 rule files, 33 alerts: backend, RAG, providers, database, "
         "Qdrant, Redis, backups, host", "default"),
    ]:
        h = d.row_height(bw, [(lab, sub)]) + 4
        d.box(bid, rx + 14, y, bw, h, lab, sub, kind=kind)
        y += h + 12
    half = (bw - 10) / 2
    h = d.row_height(half, [("Alertmanager", "internal receiver only")]) + 4
    d.box("am", rx + 14, y, half, h, "Alertmanager", "internal receiver only", kind="limited")
    d.box("graf", rx + 24 + half, y, half, h, "Grafana", "provisioned dashboards")
    d.connect("prom", "b", "rules", "t")
    d.connect("rules", "b", "am", "t", fa=(half / 2) / bw)
    y += h + 22
    d.text(rx + 14, y, "IN-APPLICATION", SMALL - 0.4, 600, MUTED, spacing=0.5)
    y += 8
    h = d.row_height(bw - 122, [("alerts table", "open → acknowledged → resolved · 6 alert types")]) + 4
    d.box("beat", rx + 14, y, 110, h, "Celery beat", "every 300 s", kind="default")
    d.box("tbl", rx + 136, y, bw - 122, h, "alerts table",
          "open → acknowledged → resolved · 6 alert types", kind="store")
    d.connect("beat", "r", "tbl", "l", label="")
    right_bottom = y + h + 14

    gb = max(left_bottom, right_bottom)
    d.group(rx, 14, rw, gb - 14, "Alerting paths", ic="alert", at=gmark)
    d.group(14, 14, gw, gb - 14, "Signals from the backend", ic="eye", at=smark)
    # ---- degradation table ---------------------------------------------------
    ty = gb + 22
    d.text(14, ty, "HOW FAILURES DEGRADE ON THE DEFAULT PATH", SMALL, 600, MUTED, spacing=0.6)
    cols = [(14, 214, "Condition"), (236, 250, "Behaviour"), (494, 252, "Visible as")]
    y = ty + 10
    d.rect(14, y, 732, 22, fill="#F2F4F7", stroke="#E4E7EC", r=6)
    for cx, _, name in cols:
        d.text(cx + 12, y + 15, name, SMALL, 600, INK)
    y += 26
    rows = [
        ("Rerank provider error or invalid output", "Keep fused order (fail open, default)",
         "RERANK stage degraded · rerank_failed_open:<code>"),
        ("Rerank provider disabled", "Skip the rerank stage", "rerank_provider_disabled"),
        ("BM25 or vector channel error", "No silent single-channel fallback; request fails",
         "failure trace persisted · error envelope"),
        ("Evidence missing, weak or conflicting", "Refuse with reason codes",
         "outcome refused · odirag_rag_refusals_total"),
        ("Embedding or rerank provider unavailable/invalid", "Structured error naming the provider",
         "503 PROVIDER_UNAVAILABLE · 502 PROVIDER_INVALID_RESPONSE"),
        ("Rate-limit store unavailable", "Fail closed", "HTTP 503"),
        ("Index consistency monitor finds drift", "Results unchanged",
         "warning in the retrieval trace"),
        ("Worker lost or task stale", "Redeliver; recover or mark interrupted",
         "acks_late · crawl recovery 60 s · evaluation sweep 300 s"),
    ]
    for i, row in enumerate(rows):
        wrapped = [wrap(t, SMALL + 0.2, cw - 22) for (_, cw, _), t in zip(cols, row, strict=True)]
        n = max(len(w) for w in wrapped)
        rh = 10 + 12 * n
        if i % 2 == 0:
            d.rect(14, y, 732, rh, fill="#FFFFFF", stroke="#EEF0F3", r=4)
        for ci, ((cx, _, _), lines) in enumerate(zip(cols, wrapped, strict=True)):
            for j, ln in enumerate(lines):
                d.text(cx + 12, y + 15 + j * 12, ln, SMALL + 0.2,
                       600 if ci == 0 else 400, INK if ci == 0 else INK_2,
                       )
        y += rh + 2
    d.text(14, y + 16, "Boundary: alerts reach only the internal Alertmanager receiver; external "
           "notification delivery is blocked until an authorised channel exists.",
           SMALL, 600, off["text"])
    _ = (live, wrap)
    d.height = y + 26
    return d

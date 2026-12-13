from lib import ACCENT, MUTED, STATUS, Diagram

META = {
    "id": "fig05",
    "number": 5,
    "title": "Container and deployment topology",
    "caption": (
        "Left: the one-command development stack (start script enables the ui and async profiles),"
        " eight services on loopback-only ports. Right: the "
        "accepted single-node production topology, with TLS on the host, edge and private networks "
        "and a separate monitoring project. Single-node recovery, not high availability; production still runs v0.1.0-r6."
    ),
    "sources": ["docker-compose.yml", "deploy/production/compose.yml",
                "deploy/production/monitoring/compose.yml", "deploy/production/scripts/",
                "PRODUCTION_READINESS_REPORT.md"],
}


def build() -> Diagram:
    d = Diagram(height=520)
    # ---------------- left: dev/demo ----------------
    lx, lw = 14, 246
    d.group(lx, 12, lw, 472, "Dev / demo stack", ic="box")
    d.text(lx + 14, 48, "docker-compose.yml", 9.5, 400, MUTED, mono=True)
    iw = lw - 28
    rows = [
        ("d_ng", "nginx", "127.0.0.1:8080"),
        ("d_fe", "frontend", "Vue build"),
        ("d_be", "backend", "API · runs Alembic on start"),
        ("d_wk", "worker", "Celery"),
        ("d_sc", "scheduler", "Celery beat"),
    ]
    y = 64
    for bid, lab, sub in rows:
        k = "core" if bid in ("d_be", "d_wk", "d_sc") else "default"
        d.box(bid, lx + 14, y, iw, 40, lab, sub, kind=k, align="left")
        y += 46
    for bid, lab, sub in [("d_pg", "postgres", "postgres-data"), ("d_rd", "redis", "redis-data"),
                          ("d_qd", "qdrant", "qdrant-data")]:
        d.box(bid, lx + 14, y, iw, 40, lab, sub, kind="store", align="left")
        y += 46
    d.text(lx + 14, y + 6, "Deterministic embeddings + rerank for", 9.5, 400, MUTED)
    d.text(lx + 14, y + 19, "reproducible local runs; real Qdrant.", 9.5, 400, MUTED)

    # ---------------- right: production ----------------
    rx = 276
    rw = 746 - rx
    d.group(rx, 12, rw, 472, "Production (single node)", ic="shield")
    d.box("tls", rx + 14, 40, rw - 28, 40, "Host TLS termination",
          "public HTTPS → 127.0.0.1:8080", kind="default", align="left", ic="lock")

    # edge network
    ex, ew = rx + 14, 210
    d.group(ex, 94, ew, 274, "edge network", tint=False)
    edge = [("p_ng", "nginx", "security headers"), ("p_fe", "frontend", "static UI"),
            ("p_be", "backend", "API"), ("p_wk", "worker", "Celery"),
            ("p_sc", "scheduler", "beat")]
    yy = 124
    for bid, lab, sub in edge:
        k = "core" if bid in ("p_be", "p_wk", "p_sc") else "default"
        d.box(bid, ex + 12, yy, ew - 24, 40, lab, sub, kind=k, align="left")
        yy += 48

    # private network
    px = ex + ew + 16
    pw = rx + rw - 14 - px
    d.group(px, 94, pw, 166, "private network", tint=False, ic="lock")
    for i, (bid, lab, sub) in enumerate([("p_pg", "postgres 16", "WAL archive · PITR"),
                                         ("p_rd", "redis 7", "password auth"),
                                         ("p_qd", "qdrant", "snapshot backup")]):
        d.box(bid, px + 12, 122 + i * 44, pw - 24, 38, lab, sub, kind="store", align="left")

    # monitoring
    d.group(px, 270, pw, 98, "monitoring project", tint=False, ic="chart")
    d.chips(px + 12, 298, pw - 24, ["prometheus", "grafana", "alertmanager", "blackbox",
                                    "node", "cadvisor", "pg-exp", "redis-exp"], size=9, h=18,
            gap=5)

    # release + recovery band
    d.box("rel", rx + 14, 380, (rw - 40) / 2, 92, "Immutable releases",
          "GHCR digests · SPDX SBOM · provenance · transactional deploy + rollback",
          kind="default", align="left", ic="tag")
    d.box("bak", rx + 26 + (rw - 40) / 2, 380, (rw - 40) / 2, 92, "Backup and recovery",
          "PostgreSQL logical/physical/PITR · Qdrant · Redis · attachments · off-host copy",
          kind="default", align="left", ic="refresh")

    ng = d.boxes["p_ng"]
    tx = ng.x + ng.w * 0.82
    d.connect("tls", "b", "p_ng", "t", fa=(tx - (rx + 14)) / (rw - 28), fb=0.82, color=ACCENT)
    # edge -> private
    b = d.boxes["p_be"]
    d.path([(b.x + b.w, b.cy), (px + 6, b.cy)], color=MUTED)
    d.legend(14, 498, [("core", "App process (one backend image)"), ("store", "Data service"),
                       ("solid", "Network path")])
    return d

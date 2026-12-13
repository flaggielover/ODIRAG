from lib import ACCENT, INK, INK_2, MUTED, SMALL, STATUS, Diagram

META = {
    "id": "fig22",
    "number": 22,
    "title": "Asynchronous task lifecycle and failure recovery",
    "caption": (
        "Task state lives in PostgreSQL. One conditional UPDATE claims a crawl task; sweeps re-queue "
        "stalled crawls (up to 3 attempts) and mark silent evaluation runs interrupted, which an operator can resume "
        "from checkpoints. Intervals are the defaults."
    ),
    "sources": ["backend/app/tasks/celery_app.py", "backend/app/tasks/recovery.py",
                "backend/app/repositories/crawl.py", "backend/app/models/source.py",
                "backend/app/services/evaluation.py", "backend/app/repositories/evaluation.py",
                "backend/app/config.py"],
}


def _state(d: Diagram, bid: str, x: float, y: float, w: float, name: str,
           kind: str = "core") -> None:
    from lib import ACCENT_D, ACCENT_T, Box
    sty = {"core": (ACCENT, ACCENT_T, ACCENT_D, None),
           "default": ("#D0D5DD", "#FFFFFF", INK, None),
           "live": (STATUS["live"]["stroke"], STATUS["live"]["fill"], STATUS["live"]["text"], None),
           "off": (STATUS["off"]["stroke"], STATUS["off"]["fill"], STATUS["off"]["text"], "4.5 3")}
    stroke, fill, tcol, dash = sty[kind]
    d.rect(x, y, w, 30, fill=fill, stroke=stroke, r=15, sw=1.2, dash=dash)
    d.text(x + w / 2, y + 19, name, 10, 600, tcol, "middle", mono=True)
    d.boxes[bid] = Box(bid, x, y, w, 30)


def build() -> Diagram:
    d = Diagram(height=560)
    off, live = STATUS["off"], STATUS["live"]
    # crawl panel
    d.group(14, 10, 732, 252, "Crawl task", ic="globe")
    y1, y2 = 46, 112
    row1 = [("c_p", "pending"), ("c_q", "queued"), ("c_r", "running"), ("c_cz", "calling_coze"),
            ("c_cr", "coze_running")]
    x = 28
    for bid, name in row1:
        _state(d, bid, x, y1, 112, name, kind="default" if bid in ("c_p", "c_q") else "core")
        x += 132
    for a, b in zip(row1, row1[1:], strict=False):
        d.connect(a[0], "r", b[0], "l")
    row2 = [("c_n", "normalizing"), ("c_s", "saving_documents"), ("c_w", "waiting_review"),
            ("c_c", "completed")]
    x = 212
    for bid, name in row2:
        _state(d, bid, x, y2, 112 if bid != "c_s" else 124, name,
               kind="live" if bid == "c_c" else "core")
        x += 132 if bid != "c_s" else 144
    # wrap from coze_running down to normalizing
    cr, n = d.boxes["c_cr"], d.boxes["c_n"]
    d.path([(cr.cx, cr.y + cr.h), (cr.cx, 94), (n.cx, 94), (n.cx, n.y)], color=INK_2)
    for a, b in zip(row2, row2[1:], strict=False):
        d.connect(a[0], "r", b[0], "l")
    # the claim note
    d.text(28 + 132 * 2, 38, "atomic claim", SMALL, 600, ACCENT)
    d.text(28, 123, "UPDATE … SET status='running'", 8.8, 500, INK_2, mono=True)
    d.text(28, 136, "WHERE status IN (pending, queued)", 8.8, 500, INK_2, mono=True)
    # terminal failures
    ty = 176
    for i, name in enumerate(["partial_failed", "failed", "cancelled"]):
        _state(d, f"t{i}", 28 + i * 132, ty, 112, name, kind="off")
    d.text(436, ty + 13, "Coze states belong to the default Coze crawl provider;", SMALL, 400,
           MUTED)
    d.text(436, ty + 27, "local crawling goes running → saving_documents.", SMALL, 400, MUTED)
    # recovery loop
    d.rect(28, ty + 44, 704, 30, fill="#F7F8FA", stroke="#E4E7EC", r=6)
    d.text(40, ty + 63, "Recovery (beat, every 60 s): active > 30 min → back to pending and "
           "re-queued; after 3 attempts → failed (“recovery attempts exhausted”).",
           SMALL + 0.2, 500, INK)
    # evaluation panel
    ey = 278
    d.group(14, ey, 732, 204, "Evaluation run", ic="chart")
    sy = ey + 40
    states = [("e_q", "queued", "default"), ("e_r", "running", "core"),
              ("e_c", "completed", "live")]
    xs = [28, 196, 364]
    for (bid, name, kind), x in zip(states, xs, strict=True):
        _state(d, bid, x, sy, 130, name, kind=kind)
    d.connect("e_q", "r", "e_r", "l")
    d.connect("e_r", "r", "e_c", "l")
    _state(d, "e_f", 196, sy + 70, 130, "failed", kind="off")
    _state(d, "e_i", 364, sy + 70, 130, "interrupted", kind="off")
    r = d.boxes["e_r"]
    d.path([(r.cx, r.y + r.h), (r.cx, sy + 70)], color=off["stroke"], dash="4.5 3")
    d.path([(r.x + r.w - 20, r.y + r.h), (r.x + r.w - 20, sy + 50), (429, sy + 50),
            (429, sy + 70)], color=off["stroke"], dash="4.5 3", label="no heartbeat 15 min",
           label_at=(372, sy + 50), label_color=off["text"])
    # resume arrow back to queued/running
    i = d.boxes["e_i"]
    f = d.boxes["e_f"]
    d.path([(i.cx, i.y + i.h), (i.cx, sy + 110), (180, sy + 110), (180, sy + 15), (196, sy + 15)],
           color=ACCENT, dash="4.5 3")
    d.path([(f.cx, f.y + f.h), (f.cx, sy + 110)], color=ACCENT, dash="4.5 3", head=False)
    d.text(40, sy + 128, "Resume (on request): queued, failed and interrupted runs continue from per-question",
           SMALL, 500, ACCENT)
    d.text(40, sy + 142, "checkpoints. A run whose lease was taken over stops its own execution.",
           SMALL, 500, ACCENT)
    # right notes
    d.rect(520, sy, 212, 140, fill="#F7F8FA", stroke="#E4E7EC", r=8)
    notes = ["Execution lease token per run", "Heartbeat renews the lease",
             "Sweep every 300 s:", "conditional UPDATE … RETURNING", "→ interrupted, lease cleared",
             "Per-execution report directory"]
    for k, t in enumerate(notes):
        d.text(532, sy + 20 + k * 19, t, SMALL, 600 if k in (0, 2) else 400,
               INK if k in (0, 2) else INK_2, mono=k == 3)
    # celery guarantees
    gy = ey + 222
    d.text(14, gy, "CELERY SETTINGS", SMALL, 600, MUTED, spacing=0.6)
    end = d.chips(14, gy + 8, 732, ["acks_late", "reject_on_worker_lost", "prefetch = 1",
                                    "soft + hard time limits", "broker visibility timeout"],
                  size=9.2, h=21)
    d.height = end + 10
    _ = (live,)
    return d

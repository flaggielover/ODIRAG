from lib import INK, INK_2, MUTED, SMALL, STATUS, Diagram

META = {
    "id": "fig12",
    "number": 12,
    "title": "Retrieval budget, stop conditions and degradation (Research Preview)",
    "caption": (
        "One budget covers every backend call: 8 calls, 2,000 ms, 1 backend error, no retries. "
        "Cooperative timeouts cannot interrupt a blocking backend, so overruns are flagged rather "
        "than hidden; partial results are returned marked degraded."
    ),
    "sources": ["backend/app/retrieval/adaptive/controller.py",
                "docs/research/phase4/ADAPTIVE_RETRIEVAL_RESEARCH.md"],
}


def build() -> Diagram:
    d = Diagram(height=470)
    off, live = STATUS["off"], STATUS["live"]
    d.pill(14, 8, "Research Preview · off by default", kind="off")
    d.chips(14, 34, 732, ["max_backend_calls = 8", "latency_budget_ms = 2000",
                          "max_backend_errors = 1", "retries = 0", "timeouts: cooperative"],
            size=9.4, h=22)
    # flow
    d.box("next", 14, 74, 170, 40, "Next backend call", kind="default")
    d.box("left", 14, 134, 170, 64, "Budget left?",
          "calls < 8 · elapsed < 2,000 ms · no terminal failure", kind="core")
    d.box("skip", 214, 134, 190, 64, "Skip the call", "record skip reason: call_budget or "
          "latency_budget", kind="off")
    d.box("call", 14, 226, 170, 64, "Call the backend",
          "timeout = remaining budget", kind="core")
    d.connect("next", "b", "left", "t")
    d.connect("left", "r", "skip", "l", label="no", label_at=0.5, color=off["stroke"],
              dash="4.5 3")
    d.connect("left", "b", "call", "t", label="yes", label_at=0.5)
    oy = 318
    outs = [
        ("hits", "Hits", "counted as candidates", "default"),
        ("to", "Timeout", "terminal: call_timeout", "off"),
        ("err", "Error", "terminal after 1: backend_error", "off"),
        ("ovr", "Overrun", "latency > timeout + 5 ms: flagged", "off"),
    ]
    x = 14
    for bid, lab, sub, k in outs:
        d.box(bid, x, oy, 108, 64, lab, sub, kind=k)
        x += 116
    c = d.boxes["call"]
    bus = oy - 14
    d.path([(c.cx, c.y + c.h), (c.cx, bus)], color=INK_2, head=False)
    d.path([(68, bus), (68 + 116 * 3, bus)], color=INK_2, head=False)
    for i in range(4):
        d.path([(68 + 116 * i, bus), (68 + 116 * i, oy)], color=INK_2)
    # termination record card
    cx, cy, cw = 494, 74, 252
    lines = [
        ("reason", "failure > skip > loop reason"),
        ("backend_calls", "int"),
        ("elapsed_ms", "float"),
        ("budget_overrun_ms", "float"),
        ("timeouts", "int"),
        ("errors", "exception class names"),
        ("skipped_calls", "int"),
        ("overrun_calls", "int"),
        ("degraded", "any of the above"),
        ("timeout_enforcement", "\"cooperative\""),
        ("retries", "0"),
    ]
    ch = 36 + len(lines) * 17 + 8
    d.rect(cx, cy, cw, ch, fill="#F7F8FA", stroke="#D0D5DD", r=10)
    d.text(cx + 14, cy + 22, "TERMINATION RECORD", SMALL, 600, MUTED, spacing=0.6)
    for i, (k, v) in enumerate(lines):
        yy = cy + 44 + i * 17
        d.text(cx + 14, yy, k, 9.4, 500, INK, mono=True)
        d.text(cx + cw - 14, yy, v, SMALL, 400,
               off["text"] if k == "degraded" else MUTED, "end")
    # stop reasons
    sy = 406
    d.text(14, sy, "WHY THE LOOP STOPPED", SMALL, 600, MUTED, spacing=0.6)
    d.chips(14, sy + 10, 420, [("single_round", "live"), ("sufficient", "live"),
                               ("max_rounds", "live"), ("no_new_evidence", "live")],
            size=9.2, h=21)
    d.text(450, sy + 24.5, "Loop ended on its own terms", SMALL, 500, live["text"])
    d.chips(14, sy + 38, 420, [("call_budget", "off"), ("latency_budget", "off"),
                               ("call_timeout", "off"), ("backend_error", "off")],
            size=9.2, h=21)
    d.text(450, sy + 52.5, "Budget or failure: partial results, degraded = true",
           SMALL, 500, off["text"])
    d.height = sy + 66
    return d

from lib import INK, INK_2, MUTED, SMALL, STATUS, Diagram

META = {
    "id": "fig20",
    "number": 20,
    "title": "Subject identification, conflict detection and as-of queries",
    "caption": (
        "The query date comes from the question or caller, never the system clock. Conflicting values"
        " are reported with both pieces of evidence and resolved only by an explicit precedence "
        "statement. Research Preview, not wired into chat."
    ),
    "sources": ["backend/app/policy_intelligence/asof.py",
                "backend/app/policy_intelligence/temporal.py",
                "backend/app/policy_intelligence/conflicts.py",
                "backend/app/policy_intelligence/identity.py",
                "backend/app/policy_intelligence/render.py"],
}


def build() -> Diagram:
    d = Diagram(height=520)
    off = STATUS["off"]
    d.pill(14, 8, "Research Preview · off by default", kind="off")
    y = 40
    d.box("q", 14, y, 160, 56, "Question", "“Was policy X in force on a given date?”")
    d.box("asof", 204, y, 170, 56, "parse_as_of", "date · month · now · none", kind="core")
    d.box("link", 404, y, 160, 56, "link", "question → policy subject", kind="core")
    d.box("id", 594, y, 152, 56, "Resolve identity", "title + number + region", kind="core")
    d.connect("q", "r", "asof", "l")
    d.connect("asof", "r", "link", "l")
    d.connect("link", "r", "id", "l")
    # as-of detail
    d.rect(204, y + 72, 170, 96, fill="#F7F8FA", stroke="#E4E7EC", r=8)
    rows = [("date", "an explicit day"), ("month", "a month gives a range"),
            ("now", "needs a reference date"), ("none", "status stays unknown")]
    for i, (k, v) in enumerate(rows):
        d.text(214, y + 92 + i * 20, k, 9.2, 600, INK, mono=True)
        d.text(262, y + 92 + i * 20, v, SMALL, 400, INK_2)
    # link detail
    d.rect(404, y + 72, 160, 96, fill="#F7F8FA", stroke="#E4E7EC", r=8)
    for i, ln in enumerate(["Matches title or document", "number; also finds older",
                            "policies known only from", "a newer policy's relations."]):
        d.text(414, y + 92 + i * 16, ln, SMALL, 400, INK_2)
    # identity outcomes
    d.box("many", 626, y + 84, 120, 72, "Ambiguous", "several identities, no region: unknown "
          "+ candidates", kind="off")
    i = d.boxes["id"]
    d.path([(686, i.y + i.h), (686, y + 84)], color=off["stroke"], dash="4.5 3")
    # status + conflicts
    sy = y + 196
    d.box("st", 14, sy, 360, 64, "status_as_of",
          "own dates + stated repeals → temporal status; basis = weakest premise "
          "(stated / derived / unknown)", kind="core")
    d.box("cf", 404, sy, 342, 64, "detect_conflicts",
          "same identity, same field, different values → both values and both evidence spans "
          "reported", kind="core")
    d.path([(606, i.y + i.h), (606, sy)], color=INK_2)
    d.path([(606, sy - 12), (194, sy - 12), (194, sy)], color=INK_2)
    # conflict resolution rule
    ry = sy + 80
    d.rect(404, ry, 342, 92, fill="#fff", stroke="#D0D5DD", r=8)
    d.text(416, ry + 20, "Resolution", 11, 600, INK)
    rules = [("✓", "only an explicit “where they differ, X prevails”"),
             ("✗", "issuer rank, later date or “newer law wins”"),
             ("✗", "precedence applied to dates or numbers")]
    for i, (mark, t) in enumerate(rules):
        col = "#067647" if mark == "✓" else off["text"]
        d.text(416, ry + 40 + i * 16, "uses" if mark == "✓" else "never", SMALL, 700, col)
        d.text(456, ry + 40 + i * 16, t, SMALL, 400, INK_2)
    # render
    d.box("ren", 14, ry, 360, 92, "Rendered explanation",
          "every premise cites [document : start–end] · derived values marked “estimated, not "
          "stated” · missing values “not stated in the document” · completeness caveat",
          kind="live")
    d.connect("st", "b", "ren", "t")
    c = d.boxes["cf"]
    d.path([(c.x + 40, c.y + c.h), (c.x + 40, ry - 8), (300, ry - 8), (300, ry)], color=INK_2)
    # regression note
    ny = ry + 108
    d.text(14, ny, "Development regression set: 25 synthetic cases, 44 expectations. These are "
           "constructed tests, not an accuracy measurement.", SMALL, 500, MUTED)
    d.height = ny + 14
    _ = (MUTED,)
    return d

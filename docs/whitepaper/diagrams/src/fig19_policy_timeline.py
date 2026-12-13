from datetime import date

from lib import ACCENT, INK, INK_2, MUTED, SMALL, STATUS, Diagram

META = {
    "id": "fig19",
    "number": 19,
    "title": "Effective date, validity window and repeal on one timeline (illustrative)",
    "caption": (
        "Illustrative, synthetic dates. A window derived from “valid for 3 years” is marked derived "
        "and is unknown within 15 days of its nominal end. Anything weaker than a definite, whole, "
        "effective repeal of the same identity yields repeal_unresolved."
    ),
    "sources": ["backend/app/policy_intelligence/temporal.py",
                "backend/app/policy_intelligence/extraction.py",
                "docs/research/phase5/POLICY_INTELLIGENCE_RESEARCH.md"],
}

X0, X1 = 196, 740
D0, D1 = date(2024, 7, 1), date(2030, 1, 1)


def X(dt: date) -> float:
    return X0 + (X1 - X0) * (dt - D0).days / (D1 - D0).days


COL = {
    "not_yet_effective": ("#F2F4F7", "#667085"),
    "within_stated_validity": ("#ECFDF3", "#067647"),
    "unknown": ("#FFFFFF", "#98A2B3"),
    "expired_per_validity": ("#F2F4F7", "#344054"),
    "repealed_per_statement": ("#EEF4FF", "#1D4ED8"),
    "repeal_unresolved": ("#FFFAEB", "#B54708"),
}


def _seg(d: Diagram, y: float, a: date, b: date, status: str, basis: str | None = None) -> None:
    fill, txt = COL[status]
    x, w = X(a), X(b) - X(a)
    dash = "3 2.5" if status in ("unknown", "repeal_unresolved") else None
    d.rect(x, y, w, 26, fill=fill, stroke=txt, r=4, sw=0.9, dash=dash)
    label = status if basis is None else f"{status} ({basis})"
    from lib import text_width
    if text_width(label, 8.8, 600, True) + 8 < w:
        d.text(x + w / 2, y + 16.5, label, 8.8, 600, txt, "middle", mono=True)
    elif text_width(status, 8.8, 600, True) + 8 < w:
        d.text(x + w / 2, y + 16.5, status, 8.8, 600, txt, "middle", mono=True)


def build() -> Diagram:
    d = Diagram(height=360)
    d.pill(14, 8, "Illustrative · synthetic dates", kind="accent")
    d.pill(196, 8, "Research Preview · off by default", kind="off")
    # axis
    ay = 70
    d.line(X0, ay, X1, ay, color="#98A2B3", sw=1)
    for yr in range(2025, 2031):
        dt = date(yr, 1, 1)
        if D0 <= dt <= D1:
            d.line(X(dt), ay - 4, X(dt), ay + 4, color="#98A2B3", sw=1)
            d.text(X(dt), ay + 17, str(yr), SMALL, 500, MUTED, "middle")
    eff, end = date(2025, 7, 10), date(2028, 7, 9)
    lo, hi = date(2028, 6, 24), date(2028, 7, 24)
    rep = date(2027, 1, 1)
    events = [(date(2025, 6, 20), "signed 06-20", -26, "start"),
              (eff, "effective 07-10", -12, "start"),
              (rep, "repealing notice effective", -12, "middle"),
              (end, "nominal end (derived)", -12, "middle")]
    for dt, lab, dy, anc in events:
        d.raw(f'<circle cx="{X(dt):.1f}" cy="{ay}" r="3.4" fill="{ACCENT}"/>')
        d.text(X(dt) + (2 if anc == "start" else 0), ay + dy, lab, SMALL, 500, INK_2, anc)
    # rows
    rows = [
        ("No repeal statement", None),
        ("Definite, whole repeal", "stated"),
        ("Repeal reported, conditional", "unresolved"),
    ]
    ry = 104
    for i, (name, kind) in enumerate(rows):
        y = ry + i * 50
        d.text(14, y + 12, name, 10, 600, INK)
        sub = {None: "status from own dates", "stated": "same identity, already effective",
               "unresolved": "or undated"}[kind]
        d.text(14, y + 26, sub, SMALL, 400, MUTED)
        _seg(d, y, D0, eff, "not_yet_effective")
        if kind == "stated":
            _seg(d, y, eff, rep, "within_stated_validity", "derived")
            _seg(d, y, rep, D1, "repealed_per_statement")
        elif kind == "unresolved":
            _seg(d, y, eff, lo, "repeal_unresolved", "basis unknown")
            _seg(d, y, lo, hi, "unknown")
            _seg(d, y, hi, D1, "expired_per_validity")
        else:
            _seg(d, y, eff, lo, "within_stated_validity", "derived")
            _seg(d, y, lo, hi, "unknown")
            _seg(d, y, hi, D1, "expired_per_validity")
    # 15-day band callout
    by = ry + 3 * 50 + 4
    d.path([(X(end), by), (X(end), by + 14), (X(end) - 40, by + 14)], color=MUTED, head=False)
    d.text(X(end) - 44, by + 18, "± 15 days around the nominal end: unknown, counting rule not "
           "stated", SMALL, 500, INK_2, "end")
    # rules strip
    sy = by + 40
    d.rect(14, sy, 732, 74, fill="#F7F8FA", stroke="#E4E7EC", r=8)
    lines = [
        "Never inferred from dates, issuer rank or a newer version: repeal, priority, “currently in force”.",
        "Inside a stated validity the answer still adds: no repeal seen; the corpus is incomplete.",
        "“Now” is only accepted with a caller-supplied reference date; the system clock is never used.",
    ]
    for i, ln in enumerate(lines):
        d.text(28, sy + 22 + i * 18, ln, SMALL + 0.2, 500 if i == 0 else 400, INK if i == 0 else INK_2)
    d.height = sy + 74 + 10
    _ = STATUS
    return d

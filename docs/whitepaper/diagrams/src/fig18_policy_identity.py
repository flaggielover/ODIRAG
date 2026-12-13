from lib import INK, INK_2, MUTED, SMALL, STATUS, Diagram

META = {
    "id": "fig18",
    "number": 18,
    "title": "Policy identity and version relations (illustrative)",
    "caption": (
        "Illustrative, synthetic records. Identity is title plus document number plus jurisdiction, "
        "so same-titled records from other regions differ. Only a stated repeal changes status; other"
        " relations add an uncertainty note."
    ),
    "sources": ["backend/app/policy_intelligence/identity.py",
                "backend/app/policy_intelligence/models.py",
                "backend/app/policy_intelligence/temporal.py",
                "docs/research/phase5/POLICY_INTELLIGENCE_RESEARCH.md"],
}


def build() -> Diagram:
    d = Diagram(height=470)
    off = STATUS["off"]
    d.pill(14, 8, "Illustrative · synthetic records", kind="accent")
    d.pill(208, 8, "Research Preview · off by default", kind="off")
    # left: clustering
    d.group(14, 36, 360, 300, "Identity resolution", ic="tag")
    recs = [("r1", "“Operating Measures”", "No. A-2024-5 · Region A"),
            ("r2", "“Operating Measures”", "No. B-2024-9 · Region B"),
            ("r3", "“Operating Measures”", "no number · no region")]
    y = 70
    for bid, lab, sub in recs:
        d.box(bid, 28, y, 168, 52, lab, sub, kind="store")
        y += 64
    d.box("i1", 226, 70, 134, 52, "Identity 1", "Region A policy", kind="core")
    d.box("i2", 226, 134, 134, 52, "Identity 2", "Region B policy", kind="core")
    d.box("un", 226, 198, 134, 52, "Unattributed", "title has 2 identities", kind="off")
    d.connect("r1", "r", "i1", "l")
    d.connect("r2", "r", "i2", "l")
    d.connect("r3", "r", "un", "l", color=off["stroke"], dash="4.5 3")
    d.text(28, 280, "Identity = normalised title + document number", SMALL, 600, INK)
    d.text(28, 294, "+ jurisdiction. Unattributed records join no merge,", SMALL, 400, INK_2)
    d.text(28, 308, "comparison or conflict check; a query without a", SMALL, 400, INK_2)
    d.text(28, 322, "region returns unknown with both candidates.", SMALL, 400, INK_2)
    # right: relations
    d.group(388, 36, 358, 300, "Relation kinds", ic="branch")
    rows = [
        ("repeals", "“X is repealed at the same time”", "May set repealed_per_statement, "
         "only if definite, whole, same identity, dated and already effective.", "live"),
        ("revises", "“the revised X”", "New version noted; repeal not stated, so no status "
         "change.", "default"),
        ("based_on", "“formulated on the basis of X”", "Not a repeal. Adds: “cannot presume X "
         "has lapsed”.", "default"),
        ("legal_basis", "“in accordance with X”", "Records the legal basis only.", "default"),
    ]
    y = 70
    for name, quote, effect, kind in rows:
        st = {"fill": "#EEF4FF", "stroke": "#2563EB", "text": "#1D4ED8"} if kind == "live" else None
        d.rect(402, y, 330, 52, fill=st["fill"] if st else "#fff",
               stroke=st["stroke"] if st else "#D0D5DD", r=8)
        d.text(414, y + 18, name, 10, 700, st["text"] if st else INK, mono=True)
        d.text(500, y + 18, quote, 9.2, 400, MUTED, italic=True)
        from lib import wrap
        for i, ln in enumerate(wrap(effect, 9.4, 304)[:2]):
            d.text(414, y + 34 + i * 12.5, ln, 9.4, 400, INK_2)
        y += 60
    # target identity strip
    ty = 352
    d.text(14, ty, "WHEN A RELATION NAMES ITS TARGET", SMALL, 600, MUTED, spacing=0.6)
    items = [
        ("named", "A different title, or a same title already told apart: link normally."),
        ("distinct_version", "Same title, different document number: another version, not this "
                             "policy."),
        ("unresolved", "Same title, number missing on one side: noted, never used to infer a "
                       "repeal."),
    ]
    x = 14
    for name, desc in items:
        d.box(f"t_{name}", x, ty + 10, 236, 70, name, desc, kind="muted", align="left")
        x += 248
    d.height = ty + 10 + 70 + 12
    _ = (INK_2,)
    return d

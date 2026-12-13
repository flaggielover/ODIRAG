from lib import ACCENT, INK, INK_2, MUTED, SMALL, STATUS, Diagram

META = {
    "id": "fig17",
    "number": 17,
    "title": "Policy fact extraction with evidence (illustrative)",
    "caption": (
        "Illustrative, synthetic notice shown in English. Every fact is stated (with span and quote),"
        " derived by a named rule, or unknown; page publication time is kept apart from the issue "
        "date. Research Preview, off by default."
    ),
    "sources": ["backend/app/policy_intelligence/extraction.py",
                "backend/app/policy_intelligence/models.py",
                "docs/research/phase5/POLICY_INTELLIGENCE_RESEARCH.md"],
}

TEXT = [
    ("Notice on Issuing the Measures for", None),
    ("the Synthetic Grant Programme", None),
    ("(SYN Fin. [2025] No. 3)", "a"),
    ("These Measures take effect on 10 July 2025", "b"),
    ("and are valid for 3 years.", "c"),
    ("The Interim Measures (SYN Fin. [2021] No. 8)", "d"),
    ("are repealed at the same time.", "d"),
    ("Synthetic Provincial Finance Department", "e"),
    ("20 June 2025", "f"),
    ("[Page published: 21 June 2025]", "g"),
]

FACTS = [
    ("document_number", "SYN Fin. [2025] No. 3", "stated", "a"),
    ("effective_on", "2025-07-10 · definite", "stated", "b"),
    ("validity_period", "3 years", "stated", "c"),
    ("validity_window", "2025-07-10 → 2028-07-09 (nominal)", "derived", "b+c"),
    ("relation: repeals", "Interim Measures · whole · definite", "stated", "d"),
    ("issuers", "Synthetic Provincial Finance Dept.", "stated", "e"),
    ("admin_level", "provincial", "derived", "e"),
    ("issued_on", "2025-06-20 · event: signed", "stated", "f"),
    ("page_published", "2025-06-21 (not an issue date)", "stated", "g"),
    ("scope", "not stated in the text", "unknown", "—"),
]

STATUS_COLOR = {"stated": "#1D4ED8", "derived": "#344054", "unknown": "#98A2B3"}


def build() -> Diagram:
    d = Diagram(height=470)
    d.pill(14, 8, "Illustrative · synthetic notice", kind="accent")
    d.pill(206, 8, "Research Preview · off by default", kind="off")
    # text panel
    px, py, pw = 14, 36, 284
    ph = 34 + len(TEXT) * 22 + 10
    d.rect(px, py, pw, ph, fill="#FFFFFF", stroke="#D0D5DD", r=10)
    d.text(px + 14, py + 22, "SOURCE TEXT (ENGLISH RENDERING)", SMALL, 600, MUTED, spacing=0.6)
    y = py + 46
    for line, tag in TEXT:
        if tag:
            d.rect(px + 10, y - 13, pw - 44, 18, fill="#EEF4FF", stroke="none", r=4)
            d.text(px + pw - 20, y, tag, 9.5, 700, ACCENT, "middle", mono=True)
        d.text(px + 16, y, line, 9.6, 600 if tag is None else 400, INK if tag is None else INK_2)
        y += 22
    # facts table
    tx, tw = 318, 428
    th = 34 + len(FACTS) * 24 + 8
    d.rect(tx, py, tw, th, fill="#FFFFFF", stroke="#D0D5DD", r=10)
    cols = [(tx + 14, "FIELD"), (tx + 132, "VALUE"), (tx + 318, "STATUS"), (tx + 378, "SPAN")]
    for x, t in cols:
        d.text(x, py + 22, t, SMALL, 600, MUTED, spacing=0.6)
    y = py + 46
    for field, value, status, span in FACTS:
        d.line(tx + 10, y - 15, tx + tw - 10, y - 15, color="#F2F4F7")
        d.text(tx + 14, y, field, 9.2, 500, INK, mono=True)
        d.text(tx + 132, y, value, 9.4, 400, INK_2)
        col = STATUS_COLOR[status]
        d.text(tx + 318, y, status, 9.2, 600, col, mono=True)
        d.text(tx + 378, y, span, 9.2, 600, ACCENT, mono=True)
        y += 24
    # arrow
    d.path([(px + pw, py + ph / 2), (tx, py + ph / 2)], color=INK_2)
    d.text(746, 20, "extractor: policy-facts-v2", SMALL, 500, MUTED, "end")
    # explanation strip
    ey = py + max(ph, th) + 16
    boxes = [
        ("core", "stated", "Value written in the cited span. Evidence: document ID, start and end "
                           "offsets, quote."),
        ("muted", "derived", "Computed by a named rule (here effective_plus_period, issuer_names); "
                               "all premises cited; never promoted to stated."),
        ("default", "unknown", "The text does not say. Reported as “not stated”, never guessed."),
    ]
    x = 14
    for kind, name, desc in boxes:
        d.box(f"k_{name}", x, ey, 236, 72, name, desc, kind=kind, mono_sub=False)
        x += 248
    d.height = ey + 72 + 12
    _ = INK
    return d

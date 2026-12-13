from lib import INK, INK_2, MUTED, SMALL, STATUS, Diagram, wrap

META = {
    "id": "fig23",
    "number": 23,
    "title": "Data governance: corpus withdrawal and controlled restore",
    "caption": (
        "Corpus text was inventoried, classified and withheld from the current tree by hash while "
        "keeping evaluations reproducible; restore is local and explicitly authorised only. Git "
        "history was not rewritten, pending the owner's legal review."
    ),
    "sources": ["docs/governance/DATA_GOVERNANCE.md",
                "scripts/governance/corpus_exposure_scan.py",
                "scripts/governance/withheld_text.py",
                "backend/app/benchmark/withheld.py",
                "data/evaluation/v2/legacy_phase_j/withheld.json"],
}

STEPS = [
    ("inv", "Inventory", "corpus_exposure_scan.py: 16-character windows against a local "
     "reference; reports positions, lengths and hashes, never text"),
    ("cls", "Classify", "T1 passages · T2 copied or reworded clauses · T3 bibliographic "
     "identifiers · personal names"),
    ("wh", "Withhold", "value → withheld:sha256:<hex>; every other byte unchanged; registry "
     "records original and new file hashes"),
    ("ver", "Verify", "a test fails if any tracked file still holds a withheld value"),
]


def build() -> Diagram:
    d = Diagram(height=520)
    off, live = STATUS["off"], STATUS["live"]
    x, w = 14, 174
    rh = max(d.measure(w, a, b) for _, a, b in STEPS)
    for bid, lab, sub in STEPS:
        d.box(bid, x, 14, w, rh, lab, sub, kind="core")
        x += w + 12.7
    for a, b in zip(STEPS, STEPS[1:], strict=False):
        d.connect(a[0], "r", b[0], "l")
    # tiers table
    ty = 14 + rh + 22
    d.text(14, ty, "CLASSIFICATION RULES", SMALL, 600, MUTED, spacing=0.6)
    tiers = [
        ("T1", "Passages of corpus text", "Leave the tree; become external inputs with a hash, or "
         "offset + hash anchors"),
        ("T2", "Any copied or reworded body clause", "Tests and examples become synthetic; answer "
         "keys published only as hashes"),
        ("T3", "Bibliographic identifiers", "Kept only to say which document was studied; listed "
         "for legal review"),
        ("—", "Personal names", "Never in any published artefact"),
    ]
    y = ty + 10
    for t, what, rule in tiers:
        d.rect(14, y, 732, 28, fill="#FFFFFF", stroke="#E4E7EC", r=6)
        d.text(28, y + 18, t, 10, 700, INK, mono=True)
        d.text(64, y + 18, what, SMALL + 0.3, 600, INK)
        d.text(300, y + 18, rule, SMALL + 0.3, 400, INK_2)
        y += 32
    # restore panel
    ry = y + 14
    d.group(14, ry, 732, 116, "Controlled restore (owner-authorised local use only)", ic="lock")
    d.box("rs", 28, ry + 32, 340, 70, "restore",
          "--texts-dir DIR --authorized-local-use · reads only that directory · byte-exact · "
          "whole-file sha256 check", kind="off", mono_sub=False)
    d.box("ax", 392, ry + 32, 340, 70, "archive-extract",
          "--commit <pinned> · local clone only · no network · refuses to run in CI",
          kind="off", mono_sub=False)
    # outcomes
    oy = ry + 132
    d.text(14, oy, "OUTCOMES (RECORDED 2026-12-12)", SMALL, 600, MUTED, spacing=0.6)
    cards = [
        ("90", "excerpt values withheld in 2 evaluation files; all other bytes identical"),
        ("2,706", "overlapping characters left across 14 files, all bibliographic identifiers "
                  "(about 35,000 per branch before)"),
        ("36", "longest remaining overlap, in characters"),
        ("0", "personal names in the processed tree"),
    ]
    x = 14
    for big, desc in cards:
        d.rect(x, oy + 10, 174, 78, fill=live["fill"], stroke=live["stroke"], r=8)
        d.text(x + 12, oy + 38, big, 20, 700, live["text"])
        for i, ln in enumerate(wrap(desc, 9.2, 152)[:3]):
            d.text(x + 12, oy + 54 + i * 11.5, ln, 9.2, 400, INK_2)
        x += 186
    d.text(14, oy + 106, "Boundary: earlier commits still contain the original text; rewriting "
           "history is an owner decision pending legal review.", SMALL, 600, off["text"])
    d.height = oy + 116
    return d

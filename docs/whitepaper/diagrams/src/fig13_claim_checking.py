from lib import INK, INK_2, MUTED, SMALL, STATUS, Diagram, wrap

META = {
    "id": "fig13",
    "number": 13,
    "title": "Atomic claim splitting and claim-level fact checking (illustrative)",
    "caption": (
        "Illustrative, synthetic example of the claims-rules-v2 research verifier, which runs offline"
        " and is not on the chat path. One unsupported or contradicted factual or hedge "
        "claim rejects the whole answer."
    ),
    "sources": ["backend/app/rag/verification/claims.py",
                "backend/app/rag/verification/claim_verifier.py",
                "backend/app/rag/verification/semantics.py",
                "docs/research/phase3/VERIFICATION_RESEARCH.md"],
}

CLAIMS = [
    ("C1", "factual", "[1]", "First-time recognised firms receive a one-off grant of 300,000.",
     ["coverage", "values", "exclusive sets"], "contradicted",
     "evidence says “two instalments”; one-off / instalments are exclusive"),
    ("C2", "factual", "[2]", "Applications must be filed by 30 June.",
     ["coverage", "dates", "modality"], "supported", "date and obligation match the cited text"),
    ("C3", "hedge", "—", "The notice does not state a validity period.",
     ["hedge topic"], "supported", "no definite validity value in the evidence"),
]

EVIDENCE = [
    ("[1]", "Enterprises recognised for the first time receive 300,000, paid in two instalments."),
    ("[2]", "Applications shall be submitted no later than 30 June."),
]


def build() -> Diagram:
    d = Diagram(height=520)
    off, live = STATUS["off"], STATUS["live"]
    d.pill(14, 8, "Illustrative · synthetic example", kind="accent")
    d.pill(200, 8, "Research Preview · offline", kind="off")
    # answer + evidence
    d.box("ans", 14, 34, 452, 78, "Answer to verify",
          "“First-time recognised firms receive a one-off grant of 300,000 [1]. Applications "
          "must be filed by 30 June [2]. The notice does not state a validity period.”",
          align="left", kind="muted")
    d.rect(482, 34, 264, 78, fill="#F2F4F7", stroke="#98A2B3", r=8)
    d.text(494, 52, "Cited evidence", 11, 600, INK)
    yy = 67
    for tag, txt in EVIDENCE:
        lines = wrap(txt, 9, 214)
        d.text(494, yy, tag, 9, 600, INK_2, mono=True)
        for ln in lines:
            d.text(516, yy, ln, 9, 400, INK_2)
            yy += 11.5
    # extractor
    d.box("ext", 14, 130, 732, 36, "AtomicClaimExtractor (atomic-v2): sentences → clauses → "
          "factual / hedge / meta claims with their citation indices", kind="core", align="left")
    d.connect("ans", "b", "ext", "t", fa=0.5, fb=0.31)
    # columns header
    hy = 190
    for x, t in [(14, "CLAIM"), (318, "RULE FAMILIES"), (520, "VERDICT")]:
        d.text(x, hy, t, SMALL, 600, MUTED, spacing=0.6)
    y = hy + 10
    for cid, kind, cite, text, checks, verdict, why in CLAIMS:
        h = 62
        d.rect(14, y, 290, h, fill="#fff", stroke="#D0D5DD", r=8)
        d.text(26, y + 18, cid, 10, 700, INK, mono=True)
        d.text(52, y + 18, kind, 9, 600, MUTED)
        d.text(292, y + 18, f"cites {cite}", 9, 500, MUTED, "end")
        for i, ln in enumerate(wrap(text, 10, 264)[:2]):
            d.text(26, y + 36 + i * 13, ln, 10, 400, INK_2)
        d.chips(318, y + 8, 190, checks, size=9.4, h=19, gap=4)
        st = off if verdict == "contradicted" else live
        d.rect(520, y, 226, h, fill=st["fill"], stroke=st["stroke"], r=8,
               dash="4.5 3" if verdict == "contradicted" else None)
        d.text(532, y + 20, verdict, 10.5, 600, st["text"], mono=True)
        for i, ln in enumerate(wrap(why, 9.4, 204)[:2]):
            d.text(532, y + 36 + i * 12.5, ln, 9.4, 400, INK_2)
        d.path([(304, y + h / 2), (318 - 2, y + h / 2)], color=INK_2, head=False)
        d.path([(508, y + h / 2), (520, y + h / 2)], color=INK_2)
        y += h + 10
    # decision
    d.box("dec", 520, y + 6, 226, 46, "Answer rejected",
          "reason: claim_contradicted:<rule>", kind="off")
    c1y = hy + 10 + 31
    d.path([(746, c1y), (752, c1y), (752, y + 29), (746, y + 29)], color=off["stroke"],
           dash="4.5 3", radius=4)
    d.text(14, y + 22, "Decision rule: accept only if every factual and hedge claim is supported;",
           SMALL, 500, INK_2)
    d.text(14, y + 36, "meta claims are not checked. Unknown is never treated as support.",
           SMALL, 500, INK_2)
    # rule families legend
    ly = y + 70
    d.text(14, ly, "RULE FAMILIES IN claims-rules-v2", SMALL, 600, MUTED, spacing=0.6)
    fams = ["coverage", "values (exact / cap / floor / range)", "dates (directional)",
            "exclusive sets", "exceptions", "polarity", "modality", "condition strength",
            "dropped qualifier", "roles", "relations", "citation binding"]
    end = d.chips(14, ly + 10, 732, fams, size=9.4, h=19, gap=5, mono=False)
    d.height = end + 12
    return d

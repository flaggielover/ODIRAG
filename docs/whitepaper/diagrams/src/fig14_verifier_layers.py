from lib import INK, INK_2, MUTED, SMALL, STATUS, Diagram

META = {
    "id": "fig14",
    "number": 14,
    "title": "How the rule, NLI and LLM verifiers relate",
    "caption": (
        "In production only the lexical verifier decides, in LLM mode; the shadow hook is empty by "
        "default and never changes an answer. Everything above it is Research Preview; the NLI and "
        "LLM judges have never run against a real model."
    ),
    "sources": ["backend/app/services/chat.py", "backend/app/runtime.py", "backend/app/config.py",
                "backend/app/rag/verification/lexical.py",
                "backend/app/rag/verification/composite.py",
                "backend/app/rag/verification/rules.py",
                "backend/app/rag/verification/shadow.py",
                "backend/app/rag/verification/claim_verifier.py",
                "backend/app/rag/verification/hybrid.py",
                "backend/app/rag/verification/nli.py",
                "backend/app/rag/verification/llm_judge.py",
                "docs/research/phase3/VERIFICATION_RESEARCH.md"],
}


def build() -> Diagram:
    d = Diagram(height=560)
    off, lim, live = STATUS["off"], STATUS["limited"], STATUS["live"]
    # tier 1
    d.group(14, 10, 732, 102, "Production path", ic="shield")
    d.box("chat", 28, 42, 170, 56, "ChatService", "answer validation stage", kind="core")
    d.box("lex", 256, 42, 234, 56, "LexicalAnswerVerifier",
          "lexical-constraint-v1 · decides accept / refuse", kind="live")
    d.box("note1", 508, 42, 224, 56, "LLM mode only",
          "extractive answers skip this stage", kind="muted")
    d.connect("chat", "r", "lex", "l", label="primary", label_at=0.5)
    # tier 2
    d.group(14, 126, 732, 112, "Shadow hook", ic="eye")
    d.box("sh", 28, 158, 250, 66, "run_shadow_verifiers",
          "same input · never changes the answer · 250 ms timeout · 24,000-char cap",
          kind="off")
    d.box("v0", 308, 158, 424, 66, "lexical+rules-v0 (the only configurable shadow)",
          "lexical + numeric_consistency + negation_polarity + actor_binding · default: none",
          kind="off")
    d.connect("sh", "r", "v0", "l")
    c = d.boxes["chat"]
    d.path([(c.x + c.w - 14, c.y + c.h), (c.x + c.w - 14, 158)], color=off["stroke"],
           dash="4.5 3")
    # tier 3
    d.group(14, 252, 732, 222, "Research verifiers (offline evaluation)", ic="flask")
    d.box("cr", 28, 286, 214, 74, "claims-rules-v2",
          "atomic claims · deterministic rule families · citation binding", kind="off")
    d.box("hy", 272, 286, 214, 74, "hybrid-v2 escalation",
          "≤ 4 claims per answer · 30 s per call · error or timeout → not_supported",
          kind="off")
    d.box("nli", 516, 286, 216, 74, "NLI judge",
          "entail / neutral / contradict · conflict → not_supported", kind="limited")
    d.box("llm", 516, 378, 216, 82, "LLM judge (llm-judge-v2)",
          "≤ 8 calls · 6,000 prompt chars · 300 output tokens · 20 s · cited evidence only",
          kind="limited")
    d.connect("cr", "r", "hy", "l")
    d.connect("hy", "r", "nli", "l")
    h = d.boxes["hy"]
    d.path([(h.x + h.w * 0.6, h.y + h.h), (h.x + h.w * 0.6, 419), (516, 419)], color=INK_2)
    d.text(28, 386, "Escalate a claim only if it is factual, its citations", SMALL, 500, INK_2)
    d.text(28, 400, "are valid or absent, and either", SMALL, 500, INK_2)
    d.text(36, 416, "• supported with score < 0.9, or", SMALL, 500, INK_2)
    d.text(36, 430, "• not supported on lexical findings only.", SMALL, 500, INK_2)
    d.text(28, 452, "Citation failures are never escalated to a model.", SMALL, 600, off["text"])
    # results strip
    ry = 490
    d.rect(14, ry, 732, 56, fill="#F7F8FA", stroke="#E4E7EC", r=8)
    d.text(28, ry + 20, "Offline result (held-out v2, exposed, synthetic):", SMALL + 0.3, 600, INK)
    d.text(28, ry + 38, "gate + claims-rules-v2 correct on 35/45 vs 24/45 for lexical+rules-v0 "
           "(McNemar p = 0.00098); false accepts 3/25 vs 11/25, false rejects 7/20 vs 10/20.",
           SMALL, 400, INK_2)
    d.height = ry + 56 + 30
    d.legend(14, ry + 66, [("live", "Production path (lexical verifier: LLM mode only)"), ("off", "Implemented, off by default"),
                           ("limited", "Implemented, never run on a real model")])
    _ = (MUTED, lim, live)
    return d

# ODIRAG 2.0 — Advanced RAG Research (Phases 2–5)

Baseline: master `e3bac84` (ODIRAG 2.0 Foundation). Each phase is developed on its own branch
and reviewed as its own pull request; experimental components are off by default and never
change production answers.

| Phase | Topic | Directory | Branch |
|---|---|---|---|
| 2 | Benchmark V2: traceable corpus, candidate set, legacy audit | `phase2/` | `claude/charming-goodall-0yhiuo-p2-benchmark` |
| 3 | Claim-level semantic verification | `phase3/` | `claude/charming-goodall-0yhiuo-p3-verification` |
| 4 | Adaptive retrieval | `phase4/` | `claude/charming-goodall-0yhiuo-p4-adaptive-retrieval` |
| 5 | Policy intelligence | `phase5/` | `claude/charming-goodall-0yhiuo-p5-policy-intelligence` |

Rules that apply to every phase:

- AI-written or AI-labelled data is marked as candidate or synthetic development data and is
  never reported as independent human evaluation.
- Held-out sets are hash-pinned and used for reporting only, never for tuning.
- Simulated experiments are labelled as such; a method that could not run is reported as not
  run, with the reason, and no numbers.
- Decision records continue the Foundation log (DL-01 … DL-32): Phase 2 uses DL-33–39,
  Phase 3 DL-40–49, Phase 4 DL-50–59, Phase 5 DL-60–69.

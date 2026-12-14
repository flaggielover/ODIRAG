# AI-assisted development records

ODIRAG was built with AI coding agents (Codex and Claude) working from written briefs, design
specs and session checkpoints. Those records are kept: they explain why the code looks the way it
does, and several decisions in `docs/v2/DECISION_LOG.md` and the reports cite them. They are
grouped here by what they are still useful for, not hidden.

None of these files describes current status. Current status is in
[`PRODUCTION_READINESS_REPORT.md`](../../PRODUCTION_READINESS_REPORT.md),
[`ROADMAP.md`](../../ROADMAP.md) and the engineering improvement register in [`docs/v2/`](../v2/).

| Folder | What it holds | Long-term value | Retention |
|---|---|---|---|
| [`specs/`](specs/) | Design specs approved before implementation (Coze batch crawl contract, fresh-runtime compatibility, evidence sufficiency and citation safety, Phase N-O-P closure, attachment/OCR closure) | **High.** Design rationale for code that is still live, in particular the evidence sufficiency gate (`backend/app/rag/evidence.py`). Treat as architecture decision records. | permanent |
| [`plans/`](plans/) | Step lists that turned a spec into commits | **Medium.** Shows the intended order and scope of a change; useful when auditing whether the spec was fully implemented. | permanent |
| [`briefs/`](briefs/) | The original build mandate given to the coding agent (`ODIRAG_CODEX_MASTER_EXECUTION_GUIDE.md`, 2026-08) and the production Phase 1 execution plan | **Medium.** Records the original requirements and acceptance bar. Must not be read as status; each file carries a banner saying so. | permanent |
| [`checkpoints/`](checkpoints/) | Hand-off notes written at the end of agent sessions (2026-08-15 Gold quality closure) | **Low–medium.** Explains a pause state and what was verified at that moment; the SHA-256 lists inside describe files as they were on that date. | permanent, no further additions expected |

## Rules for new records

- New design specs go in `specs/` as `YYYY-MM-DD-<topic>-design.md`; their implementation plans in
  `plans/` with the same date and topic. Decisions that outlive the change also get an entry in
  `docs/v2/DECISION_LOG.md`.
- Session checkpoints are only committed when the next session or another person needs them to
  resume. Throw-away scratch notes and agent transcripts are not committed.
- Records written by or with an AI agent say so in their header. They are not presented as
  independent review, human annotation or acceptance evidence.
- Do not put credentials, host-level infrastructure details or restricted corpus text in these
  files (see `docs/governance/DATA_GOVERNANCE.md`).

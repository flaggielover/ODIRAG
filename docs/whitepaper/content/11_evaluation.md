# Evaluation as a quality tool

<p class="lede">In ODIRAG, evaluation is part of quality assurance: it runs the production answer
path, is reproducible, and is itself checked for the shortcuts that make a benchmark look better
than the system is.</p>

### The problem

A good score should mean the system used evidence well. Hand-made sets drift towards patterns
(refusal questions phrased one way, answerable ones quoting a title, near-duplicates on both sides
of a split), so a system can score well by reacting to wording.

### Why the usual approach falls short

Random splits put questions about the same document or template on both sides, and nobody checks
whether labels can be predicted from the question text alone.

## Evaluation runs {LIVE}

The evaluation service drives the API's own `ChatService` under a production protocol against a
pinned corpus version, as Celery jobs with per-question checkpoints, a heartbeat lease and
resumption (Chapter 9). Per-question results are stored, compared across runs and experiments, and
kept as audit artefacts.

## A benchmark that checks itself

The first finding came from auditing the existing 100-question hand-labelled (Gold) set. A
deliberately weak naive Bayes classifier that reads **only the question text** predicted whether
the system should refuse with 0.99 accuracy (95% confidence interval 0.95–1.00); always guessing
the majority answer scores 0.90. Cross-validation was grouped by source document, and 98 of 100
questions quoted a title. The
set rewarded wording cues, not evidence use.

Benchmark V2 was built in response, as tooling with a versioned schema:

- **Leakage-free splits.** Items sharing a document, evidence chunk, document family, template or
  variant family, or with near-duplicate questions (word-overlap similarity ≥ 0.85) form one component,
  assigned whole to one split (train 60%, dev 20%, test 20% by default).
- **Independence by provenance.** Items that are synthetic, LLM-generated or imported from legacy
  sets are never assigned to the test split.
- **Deterministic checks** (integrity, duplicates, leakage, temporal cutoff, evidence spans,
  coverage, template coupling, annotator agreement); errors block a release, warnings need a human.
- **The shortcut baseline** above, run routinely with cross-validation grouped by leakage component.

::fig fig26

<div class="verified" markdown="1">
<span class="callout-head">What was measured</span>
On the new 61-item candidate set the question-only classifier reached 0.59 against a majority
baseline of 0.87: no refusal shortcut was detected, which does not prove there is none (a weak
signal remains under one grouping). No candidate quotes a title in brackets, but 69% still name
the policy. Both must be re-checked on the human-annotated set.
</div>

<div class="boundary" markdown="1">
<span class="callout-head">Boundaries</span>
{LIMITED} The human-annotated Benchmark V2 test split has zero items so far; all Research Preview results in
this document come from development or synthetic sets. The last live quality evaluation (pre-2.0,
100 legacy Gold questions) was recorded as partial, with the answer-quality guard failing.
</div>

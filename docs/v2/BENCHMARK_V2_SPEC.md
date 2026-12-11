# ODIRAG Benchmark V2 Specification

Status: the infrastructure is implemented (Phase 1, task D). No V2 human-annotated data exists yet.
Code: `backend/app/benchmark/` · CLI: `scripts/eval/benchmark_v2.py` · Tests: `backend/tests/unit/test_benchmark_v2.py`

## 1. Goals

The legacy Gold set (`data/evaluation/phase_j_draft.json`) cannot support claims about production quality:

- It is AI-generated and has no human verification.
- 90% of its questions come from 8 templates.
- Its 10 refusal items reveal the label in their wording.
- Historical runs injected Gold filters into retrieval.

Benchmark V2 makes the following properties checkable by machine rather than by convention:

1. **Provenance is explicit, and test-split independence is enforced by the schema.**
2. **No leakage across splits** at the document, template-family, variant-family or near-duplicate level.
3. **Phenomenon coverage** is tagged, so failures can be attributed: paraphrase, negation, numeric change, entity substitution, multi-evidence, temporal, unanswerable.
4. **Multi-annotator labels** keep their disagreements and adjudications. Agreement is measured.
5. **Versioned, hash-pinned releases** can be compared statistically (Wilson CIs, paired McNemar and bootstrap).

## 2. Item schema (`BenchmarkItem`, `schema_version = benchmark-v2.0`)

| Field | Meaning |
|---|---|
| `item_id` | Stable identifier `[A-Za-z0-9][A-Za-z0-9_.:-]*`. |
| `question` | The user-facing question text. It is the only thing sent to the system under the production protocol. |
| `split` | `train` / `dev` / `test`. |
| `provenance` | `human_authored`, `human_verified_draft`, `synthetic_author_written`, `llm_generated` or `legacy_import`. |
| `status` | `candidate` / `accepted` / `rejected`. |
| `should_refuse` | Gold label: the corpus does not support an answer. |
| `expected_answer_points` | Facts a correct answer must state. |
| `evidence_chunk_ids` | Chunks that support the answer. Required when the item is accepted and answerable. |
| `source_document_ids` | Documents the item was written from. Used for leakage grouping. |
| `phenomena` | Tags from `Phenomenon`. Should-refuse items must carry `unanswerable`. |
| `template_family` | Generator template id, or `freeform`. Items in one family are not independent. |
| `variant_of` | Base item of a perturbation family, e.g. a negated version of another item. |
| `annotations[]` | Independent judgements: pseudonymous `annotator_id`, `verdict` PASS/FIX/REJECT, `should_refuse`, evidence and phenomena. |
| `adjudication` | Required when annotators disagree on a test item: adjudicator, verdict, rationale. |
| `legacy` | Unmodified fields of an imported legacy record. |

### Schema-enforced rules (validation errors, not warnings)

- `test` items must:
  - have a provenance that is not `synthetic_author_written`, `llm_generated` or `legacy_import`;
  - be `accepted`;
  - have at least two distinct annotators;
  - be adjudicated when their annotations disagree on verdict, refusal or evidence.
- Accepted answerable items need evidence. Accepted should-refuse items must be tagged `unanswerable`.
- An item cannot be a variant of itself.

Synthetic and LLM-generated items therefore cannot be reported as independent human evaluation (Phase 1 rule).

## 3. Release manifest (`BenchmarkManifest`)

The manifest records:

- `benchmark_id` and a semver `version`;
- `status` (e.g. `LEGACY_BENCHMARK`, `DRAFT`, `RELEASED`);
- `items_file` and `items_sha256`;
- `item_count`, plus counts by split, provenance, status and phenomenon;
- `parent` (source file and its sha256, or the previous version), `created_at` and a changelog.

`check --manifest` fails when the items file does not match the recorded hash or count.

Evaluation runs record `dataset_version` separately. It is a hash of the exact question snapshot, labels included, from `app/evaluation/protocol.py`. A relabelled item therefore changes it, and a resume across relabelling is refused.

## 4. Splits and leakage

`assign_splits(items, seed=...)` (`app/benchmark/splits.py`) works as follows:

1. **Grouping.** Items form connected components (union-find) when they share:
   - a source document,
   - a non-freeform template family,
   - a variant family, or
   - near-duplicate question text (character 3-gram Jaccard ≥ 0.85).
2. **Assignment.** Each component goes to a single split. Components are ordered by `sha256(seed:root)`, so the assignment is reproducible, and filled greedily toward the 60/20/20 ratios.
3. **Test eligibility.** Only components whose every member is test-eligible can go to `test`: independent provenance, accepted, two annotators, disagreements adjudicated. Test can therefore come out smaller than requested. That shortfall is reported, not padded.

`run_checks` reports any document, template, variant or near-duplicate overlap between splits as a blocking error.

## 5. Quality checks (`run_checks`)

| Check | Blocking errors | Warnings / statistics |
|---|---|---|
| Integrity | Duplicate ids; dangling `variant_of`. | Answerable items without evidence or answer points; should-refuse items that list evidence. |
| Duplicates | Identical normalized questions. | Near-duplicate pairs; `duplicate_rate`. |
| Leakage | Any cross-split sharing (see §4). | `independence.groups` / `largest_group`, the upper bound on the effective sample size. |
| Template coupling | none | Share of templated items. `label_purity` (only reported when both labels occur). `phenomenon_purity` (1.0 means per-phenomenon scores are per-template scores). Templates whose every item is should-refuse. |
| Agreement | none | Cohen's κ on `should_refuse` and on `verdict` over double-annotated items; disagreement and unadjudicated counts. |

## 6. Statistical reporting

Evaluation reports (`app/evaluation/reports.py`) include:

- **Wilson 95% intervals** for chunk/document hit rate, refusal accuracy, refusal miss rate and supported-answer recall, each with its denominator.
- **`GET /api/evaluations/compare?baseline=&candidate=`** for paired comparison on the shared questions:
  - exact McNemar p-values and seeded paired-bootstrap CIs for binary per-question outcomes;
  - refuses pairs of runs that use different protocols;
  - warns on dataset or corpus differences.

Reporting rules:

- Small sets must report the intervals. With n = 10 refusal items, a 10/10 result has a Wilson lower bound of 0.72.
- A difference is not called an improvement unless the paired test supports it.
- Results on synthetic, legacy or LLM-generated items are labelled with that provenance.

## 7. Legacy Benchmark

The legacy set is imported read-only into `data/evaluation/v2/legacy_phase_j/`, with manifest status `LEGACY_BENCHMARK`. All items are `legacy_import` / `candidate` / `dev`.

Measured on the real file (`check_report.json`, sha256 `4cd1a2f8…5969`):

| Statistic | Value |
|---|---|
| Items | 100 (90 answerable, 10 should-refuse), 93 distinct source documents |
| Templated share | 0.90 (8 templates of 11–12 items; 18 skeletons in total) |
| Template ↔ category | 1:1 for all 8 templates (`phenomenon_purity` 1.0) |
| Independent groups | 15; the largest has 35 items; 9 singletons |
| Near-duplicate pairs (≥ 0.85) | 1 (`phase-j-draft-006` / `phase-j-draft-072`), duplicate rate 0.02 |
| Should-refuse items listing evidence | 3 (008, 009, 016): labels to recheck |
| Double-annotated items | 0, so agreement cannot be measured |

## 8. Building V2 data (needs people; not done in Phase 1)

1. **Authoring.** Annotators write questions from documents sampled across sources, years and regions. Include deliberate perturbation families (`variant_of`): paraphrase, negation, numeric change, entity substitution. Also include genuinely unanswerable questions whose wording does not reveal the label: write each one as a minimal edit of an answerable question.
2. **Annotation.** At least two independent annotators per test item. Annotators do not see each other's labels.
3. **Adjudication.** A third person resolves disagreements and writes a rationale.
4. **Assignment and checks.** Run `split`, then `check`. Release only when `check` passes with zero errors. Record κ, and publish the manifest hash.
5. **Synthetic sets** (e.g. `verifier_challenge_v0.jsonl`) stay in `dev` and are used for regression only.

## 9. v2.1 additions (Phase 2 research)

Additive and backward compatible: v2.0 items re-serialise byte-identically. Details, results
and decisions (DL-33–39): `docs/research/phase2/BENCHMARK_V2_RESEARCH.md`; annotation rules:
`docs/research/phase2/ANNOTATION_GUIDELINES.md`.

- Item fields: `question_type`, `expected_behavior` (answer / refuse / correct_premise /
  answer_with_uncertainty), `evidence_spans` (document, character offsets, exact quote),
  `answerability_scope` (full_document / excerpt), isolation keys `document_family`, `topic`,
  `published_on`. New phenomena: comparison, subject, exception, conflict, hard_negative,
  counterfactual.
- Source-document registry (`app/benchmark/corpus.py`): provenance, document kind, candidate
  license assessment, content hash, excerpt vs full text, corpus version; `check --corpus`
  verifies every evidence span against it.
- Isolation: `split --isolate-by document_family topic`; temporal hold-out
  `split --temporal-cutoff YYYY-MM-DD` (late documents only in test; ineligible, undated or
  straddling groups are excluded and reported).
- Agreement adds question-type κ and evidence-span character F1.
- Rule: an excerpt-scoped unanswerable label cannot be accepted.

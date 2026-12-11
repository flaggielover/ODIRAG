# Phase 3 — Claim-level semantic verification

Branch `claude/charming-goodall-0yhiuo-p3-verification`, based on master `e3bac84`.
Status: research prototype. **Nothing in this phase changes production answers**: the new
verifiers are not wired into `ChatService`; they run offline (and can run through the existing
shadow-verifier hook). The production verifier remains the lexical validator in
`app/rag/evidence.py`.

All numbers below come from `docs/research/phase3/results/verifier_layers_v1.json`, produced by
`scripts/eval/verifier_layers.py` at commit `b60c092` (rules frozen at `ca78946`). Every
evaluation set is synthetic (single author, an AI assistant) or rule-generated. **None of these
results is an independent human evaluation**; they measure whether the rules handle the
phenomena the author wrote down, not production accuracy.

## 1. Research questions and hypotheses

| ID | Question | Hypothesis (stated before the held-out run) |
|---|---|---|
| RQ3.1 | How much of the production validator's error comes from the query-coverage gate versus the claim checks? | H1: on answer-verification sets the gate dominates false rejects, because it is answer-independent. |
| RQ3.2 | Does claim-level verification (atomic claims + deterministic semantic rules) reduce false accepts *and* false rejects compared with lexical+rules-v0? | H2: both rates fall on held-out data; false rejects remain on free paraphrase. |
| RQ3.3 | Which phenomena remain hard for deterministic rules? | H3: paraphrase, long-distance scope (comparators, negation), relation structure and abbreviations. |
| RQ3.4 | Can NLI / LLM verification close the remaining gap without lowering the refusal bar? | Not testable here (no model, no approved endpoint); interfaces and a fail-closed hybrid policy are provided. |

## 2. Data

| Set | Role | Items | Labels | sha256 (prefix) |
|---|---|---|---|---|
| `verifier_claims_dev_v2.jsonl` | development (tuning allowed) | 73 / 30 passages | 33 S / 32 C / 8 N | `194646215dd4` |
| `verifier_phenomena_dev_v1.jsonl` (Phase 1) | development | 41 / 14 passages | 17 S / 21 C / 3 N | `f6b699c9dccc` |
| real perturbations of `candidate_corpus_v1` (Phase 2) | development stress, rule-generated labels | 177 / 74 docs | 74 S / 29 C / 74 N | corpus `8f6abd75a38f` |
| `verifier_claims_heldout_v2.jsonl` | **held-out, report only, hash-pinned** | 45 / 20 passages | 20 S / 20 C / 5 N | `6d56d53866b7` |
| `verifier_challenge_v0.jsonl` (Phase 1) | **held-out, report only, hash-pinned** | 60 / 10 passages | 20 faithful / 40 unfaithful | `fa8e3b04184e` |

S = supported, C = contradicted, N = not supported. The v2 sets were committed (`0175a8a`)
before any Phase 3 verifier code. The held-out sets were read once, after the rules were frozen
(`ca78946`); see §6 for the one bug fix made afterwards and how it is reported.

**Fix of the Phase 1 dev-set flaw** (`docs/v2/VERIFIER_RESEARCH.md` §1.3): in the v1 sets the
production query-coverage gate rejected most passages before any claim check ran, so negatives
were "caught" for the wrong reason. In v2 the questions reuse evidence wording, the gate is
measured as its own layer (per passage, because it never sees the answer), and the claim layer
is measured without it. Queries were **not** edited to pass the gate: even so the gate still
rejects 14/30 dev passages and 6/20 held-out passages (§4.1).

**Real-text stress set.** For each real policy excerpt of the Phase 2 candidate corpus the
script builds, with a fixed seed: an extractive answer (a sentence copied verbatim → supported),
the same answer against a different document (→ not supported), a changed Arabic-numeral value
(x2 or +1, absent from the document → contradicted) and a shifted date (→ contradicted). Labels
follow from construction, not from judgement. No excerpt contained 不得, so the negation-flip
perturbation produced no items. One construction artefact is known: an "other document" item
whose boilerplate sentence (现将《办法》有关内容解读如下) is nearly identical in both documents.

## 3. Methods

### 3.1 Layers compared

| Strategy | What it is |
|---|---|
| `gate` | `EvidenceSufficiencyGate.assess(query, hits)` — production query-coverage gate |
| `lexical` | `validate_answer` — production validator (gate, then lexical claim checks) |
| `lexical+rules-v0` | Phase 1 composite: lexical + targeted rule checks (baseline) |
| `claims-rules-v1` | this phase: atomic claims + deterministic semantic rules, **without** the gate |
| `gate+claims-rules-v1` | production-shaped pipeline: gate and claims-rules-v1 must both accept |
| `nli`, `llm-judge-v1`, `hybrid-v1` | implemented interfaces, **not run** (§7) |

### 3.2 claims-rules-v1

Code: `app/rag/verification/{semantics,claims,claim_verifier}.py`.

1. **Atomic claims** (`atomic-v1`): sentences split into claims at connectors (并/并且/同时/此外/但/也/还 …),
   so an unsupported addition appended to a correct fact is judged on its own; hedge clauses
   (文件未明确/没有说明/无法确定 …) become *hedge claims*; citation markers `[n]`, `[n,m]`, `【n】` and
   inline UUID notes are bound to the claims of their sentence.
2. **Normalisation** (`semantics.py`): quantities with unit class, scale and bound (Arabic and
   Chinese numerals, 万/亿, 百分之X, X分之Y, X成, 4:3:3 ratios; 工作日 ≠ 日; 不超过/不得低于/以上/以内
   …); dates (absolute, ISO, year-less); double negation rewritten before polarity
   (未经X不得Y → 须经X方可Y; 未经X也可以Y → 无须X即可Y); bound expressions and lexicalised negatives
   (不超过, 不合格, 未成年 …) excluded from negation parity; exceptions (除X外 / 但X除外 / X不适用);
   modality; necessary vs sufficient conditions; universal quantifiers vs restrictive modifiers;
   actor–duty bindings; closed exclusive sets (首次/重新, 博士/硕士, 省级/市级, 一次性/分N年, regions);
   content-word bigrams after a small general synonym map.
3. **Checks per factual claim**, against all cited evidence together (cross-sentence and
   cross-document), in order of severity:
   - *values*: each number/date is aligned to the evidence *value unit* (clause carrying a value,
     with its preceding value-less clauses) that best matches the words around that value; a
     different value or unit there → contradicted; an opposite bound → contradicted; a value
     stated nowhere → not supported, unless it is a one-step derivation (amount × stated ratio,
     amount ÷ stated number of years/instalments); 每年X needs evidence that states X per year;
   - *entities* outside the evidence's member of an exclusive set → contradicted;
   - *exceptions*: a claim about an excluded group must have the opposite polarity of the rule;
   - *polarity* and *modality* per aligned clause (clauses and adjacent clause pairs);
   - *condition strength* (sufficient claimed, necessary stated), *dropped conjunctive
     condition*, *或 for 且*, *over-generalisation* (所有 vs 符合条件的 / an upper bound) → not supported;
   - *role binding*: the same duty bound to another actor → contradicted;
   - *coverage*: every clause must reach content-bigram recall ≥ 0.5 → else not supported.
4. **Hedge claims** are contradicted when the evidence states a definite value for the hedged
   topic (topic recall ≥ 0.6 and a number, date or role in the aligned sentence), else supported.
5. **Citation binding**: a claim supported by the evidence set but not by the documents it cites
   is not supported (`citation_binding`); a citation to a non-existent item is not supported.
6. An answer is accepted only if every factual and hedge claim is supported. A continuous score
   (contradicted 0; not supported ≤ 0.25; supported 0.5 + 0.5·coverage; minimum over claims)
   supports risk–coverage analysis.

Thresholds (`Thresholds` dataclass): clause coverage 0.5, alignment 0.5, value alignment 0.3,
exception subject 0.75 / predicate 0.5, hedge topic 0.6 — all chosen on development data.

### 3.3 LLM judge and hybrid (implemented, not run)

`llm_judge.py`: one claim per call, numbered evidence, Chinese JSON prompt; a supported or
contradicted verdict must quote the evidence verbatim, otherwise it is downgraded to not supported
(`ungrounded_quote`); call, prompt-length and timeout budgets; every failure mode rejects.
`hybrid.py` (`hybrid-v1`): rule contradictions are final (veto); rule support with score ≥ 0.9 is
final; other claims (weak support, or lexical-only lack of support) are escalated to an NLI or LLM
judge within a per-answer budget (default 4). Without a judge the hybrid equals claims-rules-v1
by construction, so no separate numbers are reported for it.

## 4. Results

### 4.1 Gate layer (per passage; answer-independent)

| Set | Passages passing the gate | Reject reasons |
|---|---|---|
| dev v2 | 16 / 30 | answer shape 6, relevance 8 |
| phenomena v1 | 3 / 14 | answer shape 2, relevance 9 |
| held-out v2 | 14 / 20 | answer shape 3, relevance 3 |
| held-out v0 | 4 / 10 | relevance 6 |

Every answer variant of a rejected passage is rejected, faithful ones included. On these sets the
gate is the dominant source of false rejects (supports H1): on held-out v2 the pipeline's FRR is
0.35 versus 0.05 for the claim layer alone, and on held-out v0 0.70 versus 0.30.

### 4.2 Answer-level results (FAR = false-accept rate on unsupported answers, FRR = false-reject rate on supported answers; Wilson 95% CI)

**Held-out v2** (45 items; 25 unsupported / 20 supported)

| Strategy | FAR | FRR | Balanced acc. |
|---|---|---|---|
| lexical (production) | 0.52 [0.34, 0.70] | 0.45 [0.26, 0.66] | 0.52 |
| lexical+rules-v0 | 0.44 [0.27, 0.63] | 0.50 [0.30, 0.70] | 0.53 |
| **claims-rules-v1** | **0.12 [0.04, 0.30]** | **0.05 [0.01, 0.24]** | **0.92** |
| gate+claims-rules-v1 | 0.12 [0.04, 0.30] | 0.35 [0.18, 0.57] | 0.77 |

**Held-out v0** (60 items; 40 unfaithful / 20 faithful)

| Strategy | FAR | FRR | Balanced acc. |
|---|---|---|---|
| lexical (production) | 0.30 [0.18, 0.45] | 0.75 [0.53, 0.89] | 0.48 |
| lexical+rules-v0 | 0.13 [0.05, 0.26] | 0.80 [0.58, 0.92] | 0.54 |
| **claims-rules-v1** | **0.10 [0.04, 0.23]** | **0.30 [0.15, 0.52]** | **0.80** |
| gate+claims-rules-v1 | 0.05 [0.01, 0.17] | 0.70 [0.48, 0.85] | 0.63 |

**Development** (claims-rules-v1 was designed on these; the numbers are optimistic by construction)

| Set | Strategy | FAR | FRR |
|---|---|---|---|
| dev v2 | lexical+rules-v0 | 0.25 (10/40) | 0.58 (19/33) |
| dev v2 | claims-rules-v1 | 0.00 (0/40) | 0.00 (0/33) |
| phenomena v1 | lexical+rules-v0 | 0.04 (1/24) | 0.88 (15/17) |
| phenomena v1 | claims-rules-v1 | 0.04 (1/24) | 0.00 (0/17) |
| real perturbations | lexical+rules-v0 | 0.04 (4/103) | 0.03 (2/74) |
| real perturbations | claims-rules-v1 | 0.01 (1/103) [0.002, 0.05] | 0.00 (0/74) [0, 0.05] |

The drop from dev (perfect) to held-out v2 (FAR 0.12, FRR 0.05) and v0 (FAR 0.10, FRR 0.30) is
the overfitting one expects from rules written while looking at the dev sets.

### 4.3 Paired comparison: claims-rules-v1 vs lexical+rules-v0

| Set | Correct only baseline / only candidate | McNemar exact p | Accuracy diff. (passage-clustered bootstrap 95%) | Cohen's h FAR / FRR |
|---|---|---|---|---|
| held-out v2 | 0 / 17 | 1.5e-5 | +0.38 [0.27, 0.49], 20 clusters | −0.74 / −1.12 |
| held-out v0 | 2 / 13 | 0.0074 | +0.18 [0.10, 0.27], 10 clusters | −0.08 / −1.06 |
| real perturbations | 0 / 5 | 0.0625 | +0.03 [0.01, 0.05], 74 clusters | −0.20 / −0.33 |

The held-out improvement is large and survives clustering by passage. On held-out v0 the
false-accept improvement is small (h = −0.08: 5/40 → 4/40); the gain there is almost entirely
fewer false rejects. Small, few-cluster sets: the intervals, not the point estimates, are the
result.

### 4.4 Risk–coverage (claims-rules-v1 score)

| Set | AURC | Optimal AURC | Excess AURC |
|---|---|---|---|
| dev v2 | 0.193 | 0.193 | 0.000 |
| phenomena v1 | 0.236 | 0.227 | 0.008 |
| held-out v2 | 0.258 | 0.201 | 0.057 |
| held-out v0 | 0.409 | 0.306 | 0.103 |
| real perturbations | 0.236 | 0.219 | 0.017 |

The score is coarse (one claim's minimum), so the curves have few operating points; excess AURC
on held-out v0 comes from paraphrases rejected for coverage.

### 4.5 Latency (pure Python, single thread, no model)

claims-rules-v1 median 0.14–0.63 ms per answer, p95 ≤ 2.7 ms (the larger values are on longer
real excerpts); lexical+rules-v0 median 0.28–0.58 ms. Cost per answer: zero external calls.

## 5. False rejects versus false accepts

- The claim layer alone lowers **both** error rates against the baseline on both held-out sets;
  it does not buy answer rate by accepting more unsupported answers.
- Most remaining false rejects in the production-shaped pipeline come from the query gate. This
  phase does **not** propose relaxing the gate: it measures it. Whether the claim layer can carry
  more of the rejection decision is a question for shadow measurement on real traffic with
  independent labels (§8), not for these synthetic sets.
- The remaining claim-layer false rejects are paraphrases (held-out v0: 6/10 paraphrases
  rejected, 0/10 extractive). They are the escalation target of `hybrid-v1`; without a judge the
  verifier stays conservative (reject).

## 6. Error analysis (held-out, analysis only — no rule was changed in response, except E-10)

| ID | Category | Example (held-out) | Outcome | Cause |
|---|---|---|---|---|
| E-01 | exception predicate matching | 物流企业均可申报，但已享受同类补助的项目除外 → 已享受同类补助的项目不能再申报 | FR + FA (h06) | the exception check requires the general rule's predicate words (incl. its subject 物流企业) in the claim; when they are absent, plain polarity runs against the wrong clause |
| E-02 | numeral coverage | 半年以上 vs 一年以上 | FA (h13) | 半年 is not parsed as a quantity |
| E-03 | hedge topic lexicon | 文件未说明拨付方式 vs 按季度拨付 | FA (h15) | the topic word 方式 does not occur in the evidence; the stated mode is not recognised as an answer |
| E-04 | paraphrase coverage | 成立需满一年 / 六成 / 一月初到十一月底 / 每次最多租三年 | FR ×4 (v0) | content-bigram coverage below 0.5 on free paraphrase |
| E-05 | long-distance comparator | 原则上可以超过该机具市场销售均价的30% vs 不超过…30% | FA (v0 p04) | the bound word is more than 6 characters before the number, so neither side gets a bound; 可以超过 vs 不超过 is not seen as a polarity change either |
| E-06 | relation direction | 由主管部门向企业报告 vs 企业向主管部门报告 | FA (v0 p07) | role patterns do not model 向X报告 direction |
| E-07 | relation structure | 与本市用人单位的配偶签订合同 | FA (v0 p09) | all content words present; compositional change invisible to bigrams |
| E-08 | normalisation gaps | 分两次 vs 分两期; 市住建局 vs 市住房城乡建设局 | FR ×2 (v0 p10, p06) | exclusive-set members and actor names compared as strings; no abbreviation map |
| E-09 | condition negation | 未通过绩效评价的城市仍可获得剩余资金 | FA (v0 p10) | clause alignment recall 0.43 < 0.5, so polarity was not compared |
| E-10 | tokenisation bug | 可获得 → 获得得 | contributes to E-09 | synonym order bug; **fixed after the held-out run (v1.1)** |

E-10 is a plain bug. It was fixed in a separate commit after the held-out run; dev results are
unchanged by the fix (dev v2 0/0, phenomena v1 1/0, real perturbations 1/0 false accepts/rejects).
**The held-out numbers above are for v1 (`ca78946`) and are not re-reported for v1.1**: both
held-out sets have now been inspected and no longer give an unbiased estimate for any later
version. E-01 to E-09 are left as recorded limitations; fixing them needs new development data
and a fresh held-out set (§8).

## 7. Not run, and why

| Method | Status | Reason |
|---|---|---|
| NLI (`nli:<model>`, `hybrid-v1 → nli`) | not run | no local NLI model, no torch/GPU; huggingface.co / hf-mirror.com / modelscope.cn are blocked by the network policy |
| LLM claim verification (`llm-judge-v1`, `hybrid-v1 → llm`) | not run | no research LLM endpoint configured; paid APIs not approved for this work |

No numbers are reported for them. The code paths are covered by tests with fake backends
(`tests/unit/test_llm_judge_hybrid.py`), which test plumbing only.

## 8. Limitations and threats to validity

- **Single author, synthetic data.** Dev and held-out v2 were written by the same author (an AI
  assistant) who also wrote the rules; held-out protects against fitting individual items, not
  against shared blind spots. Real-text perturbations have construction labels but only cover
  value/date/document swaps.
- **Small samples.** 45 and 60 held-out items in 20 and 10 passages; wide intervals.
- **Rules are language- and domain-specific.** They encode Chinese policy-document conventions;
  new phrasing (E-01 … E-09) will produce errors until covered.
- **Held-out sets are now spent** for claims-rules-v1.x; a new held-out set must be written and
  pinned before evaluating any change.

## 9. Decision records

| ID | Decision | Rationale |
|---|---|---|
| DL-40 | Measure the query-coverage gate as a separate, per-passage layer; never edit queries to pass it. | Fixes the v1 dev-set flaw where gate rejections masked the claim layer. |
| DL-41 | New verifiers stay offline/shadow; production answers are unchanged. | Requirement; no independent evidence yet that they are better on real traffic. |
| DL-42 | Deterministic rules before models: claims-rules-v1 is the high-precision layer, models only adjudicate lexical uncertainty. | Rules are auditable and cost nothing; models can be added where the error analysis shows lexical limits (E-04). |
| DL-43 | Contradictions found by rules are final in the hybrid (veto). | A judge must not overrule an explicit value/entity mismatch; keeps the hybrid at least as strict as the rules on contradictions. |
| DL-44 | The LLM judge must quote the evidence verbatim; every failure rejects. | Prevents acceptance on invented justification; fail-closed under budgets and errors. |
| DL-45 | Absence of a detected error is not support: unknown values are `not_supported`, never `supported`. | Keeps the refusal bar; matches the Phase 1 `ClaimCheck` contract. |
| DL-46 | Held-out v2 and v0 are run once, after the rules were frozen; post-hoc fixes are versioned and not re-scored on them. | Requirement "不得使用既有 held-out 数据进行调参". |
| DL-47 | Real-text perturbations are labelled by construction and reported as development stress data. | Provides real-text coverage without pretending to be human annotation. |

## 10. Acceptance criteria and reproduction

- `pytest tests/unit/test_claim_verifier.py tests/unit/test_llm_judge_hybrid.py` — 34 tests:
  normalisation (values, units, bounds, dates, double negation, exceptions, modality, roles,
  sets), claim extraction and citation binding, verifier verdicts per phenomenon, LLM-judge
  fail-closed parsing/budgets/timeouts, hybrid veto/escalation/budget, NLI-judge adapter.
- Full backend suite: 993 passed, 10 skipped, 6 xfailed; `ruff`, `black --check`, `mypy app`
  clean.
- Experiment (repo root; the corpus file comes from the Phase 2 branch):

```bash
PYTHONPATH=backend python scripts/eval/verifier_layers.py --corpus data/evaluation/v2/candidate_corpus_v1/documents.jsonl --include-heldout --json docs/research/phase3/results/verifier_layers_v1.json
```

## 11. Resources needed to go further

1. **Independent annotation**: ≥ 2 annotators (policy/legal background) for a claim-level set
   drawn from real ODIRAG answers on the Phase 2 corpus; adjudication; a new pinned held-out set.
2. **A local NLI model** (e.g. a multilingual MiniCheck/AlignScore-style checker) with CPU
   inference, or approval and budget for an LLM endpoint, to run `hybrid-v1` on the escalated
   claims.
3. **Shadow deployment** of claims-rules-v1 next to the production validator to measure
   agreement and latency on real traffic before any decision role is considered.

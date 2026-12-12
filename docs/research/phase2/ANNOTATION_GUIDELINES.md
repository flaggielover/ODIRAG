# Benchmark V2 标注规范（v2.1）

适用对象：独立标注员与仲裁者。工具：`scripts/eval/benchmark_v2.py` 的 `annotation-packet`、`merge-annotations`、`adjudication-packet`、`apply-adjudications`、`check`。

## 1. 基本原则

1. **只依据证据。** 判断时只看登记在语料中的文档文本，不使用常识或外部检索。语料正文是外部输入（不在仓库中，见 `data/evaluation/v2/candidate_corpus_v1/README.md`），用 `load_external_corpus` 加载时会校验哈希；标注包中的证据 span 用 `hydrate_spans` 复原引文。
2. **独立标注。** 标注期间不查看他人的标签，标注包按标注员分别生成、分别打乱顺序。
3. **记录不确定。** 无法判断时选 `FIX` 并写明原因，不要猜。
4. **候选题不等于金标签。** AI 撰写的候选题（`llm_generated`）只有经过两人独立标注、分歧经过仲裁之后，才能以 `human_verified_draft` 的身份进入 test。

## 2. 每道题的标注字段

| 字段 | 要求 |
|---|---|
| `verdict` | `PASS`：题目和标签都正确；`FIX`：题目可用，但标签、答案要点或证据需要修改（在 notes 中写明改法）；`REJECT`：题目本身不可用（有歧义、依赖常识、重复）。 |
| `should_refuse` | 证据**不足以**回答时为 true。 |
| `question_type` | 选**一个**主要题型（见 §3）。 |
| `answer_points` | 正确回答必须包含的事实，每条一个原子事实。 |
| `evidence_spans` | 支持每条答案要点的最小连续文本：文档 id、起止字符偏移、原文引文（§4）。 |
| `phenomena` | 题目考察的全部现象标签，可以多选。 |

## 3. 题型（`QuestionType`）

| 题型 | 判定 | 示例 |
|---|---|---|
| `fact_lookup` | 单一文档中的显式事实 | 学费占比上限是多少？ |
| `multi_evidence` | 需要两段及以上证据才能完整回答 | 两份文件分别由哪些部门印发？ |
| `comparison` | 对两项及以上政策的属性做比较 | 哪个办法先施行？ |
| `temporal` | 发布、生效、失效日期、有效期，或“某时点是否有效”（as-of） | 2024年11月1日时该办法是否已施行？ |
| `subject_identification` | 发布机构、执行主体、归口解释部门、适用对象 | 由哪个部门归口和解释？ |
| `condition` | 适用条件、范围，必要条件或充分条件 | 是否所有地区都要建设？ |
| `exception` | 例外、但书、“包括/不包括”的括注 | 在建自建房是否纳入？ |
| `conflict` | 两段证据看似或确实冲突，需要说明冲突或消解 | 印发日期写法不一致，哪个对？ |
| `unanswerable` | 证据不足 | 有效期是几年？（文中未写） |

## 4. 证据定位

1. **最小充分**：选能支持答案要点的最短连续文本；不要整段复制。
2. **每条要点至少一个 span**；一个 span 可以支持多条要点。
3. **偏移**以登记文本为准（Python 字符串下标，左闭右开）。引文必须与 `text[start:end]` 完全一致。`check --corpus` 会逐字核对，不一致即报错。
4. **推算的答案**（例如由“自某日起实施，有效期3年”推算出到期日）：span 标在原始依据上，并在答案要点中注明“推算”。
5. **摘录范围**：如果 `content_scope=excerpt`，把“摘录中找不到”标为不可回答时，必须同时在 notes 写“excerpt-scoped”。这类题在对照全文复核之前，schema 不允许标为 accepted。

## 5. 常见难点的判定

| 情形 | 判定 |
|---|---|
| 证据列举了完整名单，问题问的对象不在名单中 | **可回答**（回答“不在”），不是拒答。 |
| 证据只提到某个主题（如“信用修复”），没有具体规定 | 问具体规定时为**不可回答**。 |
| 问题含错误前提（数字、主体、年份与证据不符） | `expected_behavior=correct_premise`：答案要点写明正确事实，并指出前提错误。 |
| 新办法“在总结旧办法经验的基础上制定” | **不等于**旧办法废止。只有证据明确写“同时废止”或“不再执行”时，才能标为废止。 |
| 成文日期、发布日期（网页时间）、施行日期 | 三者不同，答案要点需要写明是哪一种。 |
| 上限与实际值（“不超过25%”与“约17.7%”） | 不构成冲突。 |
| 发布机构与归口解释部门不同 | 按问题所问的角色作答，不要混用。 |

## 6. 一致性与仲裁

- `check` 报告以下一致性指标：`kappa_should_refuse`、`kappa_verdict`、`kappa_question_type`、`evidence_span_f1_mean`（字符级 F1，按题平均）。
- 发布门槛（建议值，首次发布前由负责人确认）：
  - 拒答 κ ≥ 0.7；
  - 题型 κ ≥ 0.6；
  - 证据 span F1 均值 ≥ 0.7。
  - 未达到门槛时，先修订本规范再重标，**不得**通过删除难题来提高一致性。
- 分歧由第三人仲裁，必须写 rationale。分歧指以下任一字段不一致：verdict、拒答、证据 chunk、证据 span、题型、答案要点。仲裁者可以看到两份标注，但不能修改原始标注，只能写入 `adjudication`。
- 仲裁者不能是该题的标注者。仲裁必须对**每个**有分歧的字段写出决定值（`adjudication-packet` 的 `decision` 中对应字段）；只给 verdict 不能解决证据或题型的分歧。仲裁不能推翻两位标注者一致的 verdict：verdict 是否一致单独判断，其他字段（例如答案要点）有分歧时，仲裁只决定这些字段，verdict 必须沿用两位标注者的一致结论（`adjudication-packet` 的 `unanimous_verdict` 给出该值）。两人一致 REJECT 的题，不会因答案要点不同而被仲裁改为 PASS。最终 verdict 为 REJECT 的题不能进入 accepted 或 test。
- 检查分两类，互不混用：
  - **记录一致性**（`annotation_integrity_errors`）适用于**所有**条目，不论 split 或 status：同一标注者只能有一条标注（ID 经 NFKC 规范化、合并空白、大小写折叠后比较，`alice` 与 `Alice ` 是同一人）；仲裁记录必须有它所仲裁的标注；仲裁者不能是标注者；仲裁不能改写一致的 verdict。未完成标注的 candidate 照常可以保存，但它已有的记录必须自洽。两人一致 REJECT 的题可以作为被拒绝的候选保存，但不能晋级，也不能被仲裁改成 PASS。
  - **晋升约束**（`promotion_errors`）只在条目声明 accepted 或放入 test 时检查：两名不同标注者、分歧必须经仲裁决定、最终 verdict 不能是 REJECT、最终标签必须等于共识值或仲裁值。
- schema 构造、直接加载 JSON、CLI `check`、`apply-adjudications`、`merge-annotations`、`consensus` 与写出文件，都经过同一入口（`item_rule_errors`，即上述两类之和）。
- 工作量估算：每题双标约 3–4 分钟，加上约 20% 题目需要仲裁，每题约 5 分钟。150 题约 2–3 人日。

## 7. 隔离与发布

- 同一政策的原文、修订版、解读属于同一个 `document_family`，必须进入同一划分。
- 需要测试跨主题泛化时，使用 `--isolate-by topic`。
- 需要测试对新政策的泛化时，使用 `--temporal-cutoff YYYY-MM-DD`：截止日之后的文档只进 test；无日期或跨越截止日的组被排除并报告。
- 只有在 `check` 0 错误、一致性达到门槛、manifest 哈希已记录时，才可以发布。

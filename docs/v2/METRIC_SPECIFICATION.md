# 评测指标规范（Metric Spec 2.1.0）

- 实现：`backend/app/evaluation/metric_spec.py`（`METRIC_SPEC_VERSION = "2.1.0"`）
- 统计方法：`backend/app/evaluation/statistics.py`
- 报告接入：`backend/app/evaluation/reports.py::metrics_v2`
- 配对比较：`backend/app/evaluation/comparison.py::compare_reports`（`paired_v2`）
- 单元测试：`backend/tests/unit/test_metric_spec_v2.py`、`backend/tests/unit/test_evaluation_statistics.py`
- 管线测试：`backend/tests/integration/test_metric_spec_v2_pipeline.py`

旧版指标（`metrics.py`，即 spec 1）为保持 API 和已存报告的兼容而原样保留，并在每份报告中标注为 spec 1。所有比较与结论都应使用 spec 2。

## 1. 为什么需要 spec 2（spec 1 的缺陷）

| 编号 | spec 1 的问题 | 后果 | spec 2 的处理 |
|---|---|---|---|
| M-01 | Recall@K 在**最终上下文**列表上计算，而生产深度是 5 | Recall@10 恒等于 Recall@5，被当作“更深的召回”报告 | 每个排序指标都注明**阶段**及该阶段的配置深度；K 超过深度时为 `None`（原因 `k_beyond_stage_depth`），不会给出被截断的数 |
| M-02 | 没有 chunk 标注的题回退到文档 id | 同一个“recall@5”混合了 chunk 级与文档级的值 | 级别（`document`、`chunk`）分开计算，不回退 |
| M-03 | recall 按位置计数，而 MRR/nDCG 先去重 | 列表中有重复项时，各指标互相矛盾 | 所有排序指标先去重（保留首次出现） |
| M-04 | 未定义的值有时记 1.0、有时记 0.0 | 均值被不可测的题拉高或拉低 | 未定义的值为 `None`，并附原因；聚合时报告分母和各原因的计数 |
| M-05 | 融合列表按“未截断”记录（修正于 b923e45） | fusion Recall@10/@20 又在截断列表上计算 | 融合深度取自每次请求的实际配置：混合模式为 `max(rerank_top_k, final_top_k)`，单路模式为该路的深度 |
| M-06 | 2.0.0 对文档列表使用 chunk 深度（修正于 8e2e15e，即 2.1.0） | 5 个 chunk 只来自 2 个文档时，仍然报告 Document Recall@5 | 见 §3.2 |

## 2. 阶段与级别

每题记录各执行阶段的排序 id 列表和配置深度（`_stage_lists`，写入 retrieval trace 的 `stages` 字段）：

| 阶段 | 深度（`depth_limit`） |
|---|---|
| `bm25` | `bm25_top_k` |
| `vector` | `vector_top_k` |
| `fusion` | 混合模式为 `max(rerank_top_k, final_top_k)`；单路模式为该路的 top_k |
| `rerank` | `rerank_top_k` |
| `final` | `final_top_k` |

本次检索模式中没有执行的阶段不记录（`final` 除外）。指标名的格式为 `<stage>.<level>.<metric>@<K>`，例如 `final.chunk.recall@5`、`bm25.document.ndcg@10`。

## 3. 可测性规则

### 3.1 chunk 级

`RankedList.measurable(k)` 定义为 `depth_limit is None or k <= depth_limit`。

如果列表短于它的深度（系统只找到这么多），K 不超过深度时仍然可测，缺少的位置算作未命中。

如果 K 超过深度，结果为 `None`，原因是 `k_beyond_stage_depth`。这时系统可能在深度之外还有相关项，而我们看不到。这个处理是保守的：即使列表短于深度、实际已穷尽，也不报告超出深度的 K。

### 3.2 文档级（2.1.0）

文档列表是 chunk 列表按首次出现顺序去重得到的，而截断发生在 chunk 层面。

- 如果 chunk 列表**达到**深度（被截断），只能确定已经出现的 m 个文档是前 m 名：一个在截断点之后才首次出现的文档，一定排在它们后面。因此文档级的可测深度为 `min(chunk 深度, m)`。
- 如果 chunk 列表**短于**深度，说明没有被截断，可测深度仍取 chunk 深度。
- 实现见 `reports.document_depth_limit`；手算用例见 `test_metric_spec_v2.py` 最后两个测试。

手算示例：final 深度为 5，chunk 依次为 c1(d1)、c2(d1)、c3(d2)、c4(d1)、c5(d2)，相关文档为 {d1, d3}。

- Document Recall@1 = 1/2；
- Document Recall@3 与 @5 为 `None`，因为 d3 可能是第 6 个 chunk，在文档排名中位列第 3；
- 2.0.0 对 @5 会报告 0.5。

## 4. 样本规则

| 类型 | 判定 | 排序指标 | 引用指标 | 拒答混淆矩阵 |
|---|---|---|---|---|
| `evaluation_failed` | 运行出错 | 排除（`None`），计数 | 排除 | 排除（`excluded_evaluation_failed`） |
| `unanswerable` | `should_refuse=true` | `None`（原因 `unanswerable`） | `None` | 计入 |
| `unlabeled` | 可答，但该级别没有证据标注 | 该级别为 `None`（原因 `unlabeled`），计数 | `None` | 计入 |
| 空结果 | 有标注，但没有检索到任何内容 | 计 0（这是可观察的失败） | 计 0 或为 `None`，见下 | 计入 |
| 多证据 | `evidence_groups` 列出每个必需证据的可接受 id | `evidence_coverage@K`、`full_evidence@K` | — | — |

- 多证据：没有给出 `evidence_groups` 时，每个标注 id 都是必需的（合取）。
- 引用：
  - precision = |引用 ∩ 相关| / |引用|，没有引用时为 `None`（原因 `no_citations_emitted`）；
  - recall = |引用 ∩ 相关| / |相关|；
  - 可答题被错误拒答时，recall 计 0。
- 子串答案点覆盖（`diagnostic.answer_point_substring_coverage`）**只作诊断**：报告中标记 `diagnostic_only`，不参与任何比较。它奖励逐字复制，漏掉改写（审计 D-05）。

## 5. 公式

令 `U` 为去重后的列表，`R` 为相关集合，`U_k` 为 U 的前 k 项。

- Recall@k = |U_k ∩ R| / |R|
- Precision@k = |U_k ∩ R| / k（返回少于 k 项时，空位计为未命中）
- Hit@k = 1[U_k ∩ R ≠ ∅]
- RR = 1 / 首个相关项的名次；深度内没有相关项时为 0。由于深度之后不可见，实际是 MRR@depth。
- nDCG@k（二值增益）= Σ_{i≤k, U_i∈R} 1/log2(i+1) ÷ Σ_{i=1}^{min(k,|R|)} 1/log2(i+1)
- EvidenceCoverage@k = 前 k 项中至少命中一个可接受 id 的必需证据数 / 必需证据总数
- FullEvidence@k = 1[EvidenceCoverage@k = 1]

聚合：对每个指标，取**该指标有定义的题**的均值，并报告 `n` 和各未定义原因的计数（`aggregate`）。

## 6. 统计方法（全部纯 Python，可以由逐题记录复现）

| 函数 | 用途 | 备注 |
|---|---|---|
| `wilson_interval` | 二项比例的 95% 区间 | 测试用 Wilson 得分方程验证端点 |
| `mcnemar_exact` | 配对二值的精确 McNemar 检验 | **假设题目独立** |
| `paired_bootstrap_ci` | 配对差的 bootstrap CI | 题目级重抽样，同样假设独立 |
| `cluster_bootstrap_ci` | 按簇整体重抽样的差值 CI | **报告时的首选区间**；簇大小为 1 时与 paired bootstrap 相同（测试验证） |
| `intraclass_correlation` | ICC(1)，单因素方差分析，用 n0 修正不等簇大小 | |
| `design_effect` | Kish 设计效应 1+(m−1)·ICC，以及有效样本量 | |
| `cluster_robust_mean_ci` | CR1 簇稳健标准误下的均值 CI | 正态近似 |
| `cohen_h` | 两个比例的效应量 | |
| `discordant_odds_ratio` | 条件（McNemar）优势比，带 log-Wald CI | |
| `cohens_dz` | 配对差的标准化均值 | |
| `cohen_kappa` | 两名标注者的一致性 | 期望一致率 p_e=1（两人都只用一个标签）时**抛出 ValueError**，不再返回 1.0（0de85e9） |

簇的定义：优先使用题目元数据中的 `cluster`；没有时用“期望文档集合”；再没有时每题自成一簇。

共享文档或模板的题不是独立样本：item bootstrap 和 McNemar p 值会高估确定性，因此 `paired_v2` 把它们标为 unclustered，主区间用 cluster bootstrap。簇少于约 30 个时，所有区间都只是近似。

## 7. 版本规则

- `METRIC_SPEC_VERSION` 写入每份报告的 `metrics_v2` 块和 `paired_v2` 比较块。
- 会改变某些值是否有定义、或改变数值的修改，至少提升次版本号（例如 2.0.0 → 2.1.0）；更改公式定义时提升主版本号。
- 不同版本的报告不应直接比较；需要比较时，用同一版本的代码从逐题记录重新计算。逐题记录由 `metrics_v2.questions` 保存。

## 7.1 配对的样本身份（item identity v2）

- 配对比较（`compare_reports`、`paired_v2`）只使用**同一个样本**的结果。样本身份由报告中每道题的以下字段确定：`question`、`expected_document_ids`、`expected_chunk_ids`、`expected_answer_points`、`gold_expected_filters`、`should_refuse`。标签列表与顺序无关。
- `gold_expected_filters` 是 Gold filter 标签。`retrieval_filters`（旧字段名为 `expected_filters`）是检索实际收到的 filter，属于实验设置，不属于样本身份。
- 缺少任一身份字段的题目（例如在 `gold_expected_filters` 出现之前生成的报告）记为不可验证，列入 `excluded_from_pairing.unverifiable_question_ids`，原因写在 `unverifiable_reasons` 中。这些题目不参与任何配对统计。
- 比较输出带有 `item_identity_version`（当前为 2）。版本 1 曾把 `expected_filters` 当作标签，见 `FINAL_STABILIZATION_REPORT.md` §7。
- 样本身份不等于实验可比性：协议、语料版本和配置是否可比，由 `EvaluationApplicationService.compare` 另行检查。

## 8. 可验证性

单元测试中的期望值全部手算或来自定义性质（注释中给出推导），不是调用被测实现得到的。例如：

- nDCG 的 1/log2 推导；
- Wilson 端点满足得分方程；
- 把同一簇内的题目复制多份，不会让 cluster bootstrap 区间变窄；
- κ 的 2×2 表手算值为 0.4（`test_benchmark_annotation.py`）。

# ODIRAG 2.0 实验设计

本文件规定 2.0 阶段的数据集构建、标注协议、指标定义、统计方法、防泄漏规则，以及实验 E1–E9 的具体设计。只有按本文件执行并留存产物的实验结论，才可以写入发布说明。

## 1. 原则

1. **预注册**：每个实验在运行前，先在 `data/experiments/v2/registry.yaml` 中写明假设、主指标、判定规则和样本集，然后才运行。运行后不得更改主指标或判定规则。
2. **单变量**：每次只改变一个受控因素；多因素实验使用完全析因设计，并报告交互效应。
3. **配置一致**：被比较的两臂除实验变量外，`config_fingerprint` 必须一致；主结论使用与生产一致的配置（`top_k=production`，不注入 oracle 过滤）。
4. **集合隔离**：
   - D-DEV 可以用于失败分析与调参；
   - V-SET 和 R-SET 的 dev 部分可以用于阈值校准；
   - D-TEST 以及 V-SET、R-SET 的 test 部分**只能**在发布评审时各运行一次。
5. **如实报告**：所有比例都附带 95% 置信区间；结果为负或不显著时同样入档。不允许“多跑几次挑最好的一次”。

## 2. 数据集

| 集合 | 规模 | 构成 | 用途 | 访问规则 |
| --- | --- | --- | --- | --- |
| **D-DEV** | ≈150 题 | 自然问句；≤10% 包含完整标题；类别覆盖事实、日期、数值（含中文数字）、条件、适用范围、列表、多证据（人工确认关联）、跨地区；支持题与拒答题约 4:1 | 开发、失败分析、调参 | 开放 |
| **D-TEST** | ≈300 题 | 与 D-DEV 同分布，按文档分层抽样，**与 D-DEV 文档不重叠**，以免同一文档在两个集合中出现造成泄漏 | 发布评审 | 内容放在受控存储；仓库只放 manifest 和 sha256；每个发布候选运行 1 次 |
| **R-SET** | ≥100 题（dev 40 / test 60） | 越界（知识库无相关内容）、部分证据、时间或地区不匹配（**写在题面中**，不使用 oracle 过滤）、编造或越权要求、未解析附件、非官方来源，以及**每类意图至少 3 种措辞**；另含 10–20 条注入载荷（放入合成文档） | 拒答召回与注入防护 | dev 开放，test 受控 |
| **V-SET** | ≥300 对（dev 210 / test 90） | (claim, evidence span, chunk) 三元组，标注为 entail、neutral 或 contradict。来源包括：系统真实输出（从 D-DEV 运行中采样）、人工改写的忠实答案，以及四类受控篡改（否定、数字、角色、新增事实），每类 ≥ 30 对 | 校验器与判定器校准 | dev 开放，test 受控 |
| legacy Gold | 100 题 | 现有 phase_j，只读 | 历史对比 | 结论中必须标注 “legacy，存在泄漏” |

### 2.1 构建流程（D-DEV / D-TEST）

1. **抽样**：按“来源 × 文档类型 × 年份”分层，从已审核语料中抽取文档。D-DEV 与 D-TEST 按文档划分。
2. **出题**：两类出题者分别出题。
   - 人工出题者：阅读文档全文后，以“业务人员会怎么问”的方式出题，**禁止复制标题**；
   - LLM 辅助出题：只用于 D-DEV；生成后必须人工改写，并剔除含标题的问题。
3. **支持集合标注**：标注者在系统检索候选池（取 BM25、dense 和 rerank 前 30 的并集）**之外**，还要使用全文搜索工具检查，以降低“只标系统能找到的证据”这一偏差。标出全部支持 chunk，并区分 must 与 optional。
4. **参考要点**：每题写 1–5 个原子要点，供 Answer Correctness 评分使用。
5. **拒答标签**：如果整个语料中都没有支持依据，标为 should_refuse。

### 2.2 标注协议

- 每条样本由 2 名标注者独立标注，分歧由第 3 人仲裁。
- 一致性门槛：should_refuse 与 V-SET 三态标签的 Cohen's κ ≥ 0.7；支持集合以 must 集合的 Jaccard ≥ 0.6 作为一致。未达门槛时修订指南并重新标注该批次。
- 先用 20 条样本试标，再修订指南，然后才进入正式标注。
- 标注者不得查看系统对该题的输出，V-SET 中采样自系统输出的 claim 除外（这类样本标注者只看 claim 和证据）。
- 产物：`manifest.json`（版本、sha256、条数、κ、指南版本、冻结日期）。

### 2.3 样本量依据

比例型指标的 95% 置信区间半宽约为 1.96·√(p(1−p)/n)。在 p≈0.5 的最坏情况下：

| n | 半宽 |
| ---: | ---: |
| 96 | ±0.10 |
| 196 | ±0.07 |
| 384 | ±0.05 |

当前 Gold 的拒答题只有 10 道，“10/10”对应的置信区间是 [0.72, 1.00]，无法支持“拒答召回不下降”这样的结论。因此 R-SET test 至少需要 60 题；非劣效界取 −2 个百分点时，需要依赖配对设计（McNemar）来提高检验功效。D-TEST 取约 300 题，是在标注成本与 ±0.06 精度之间的折中。

## 3. 指标

### 3.1 主指标（发布门槛）

| 指标 | 定义 | 方向 |
| --- | --- | --- |
| **Contradiction Rate（安全主指标）** | 已回答题中，至少含 1 个被判定为 contradict 的 claim 的比例 | 越低越好，任何改动都必须非劣 |
| **Supported Answer Recall** | 支持题中被回答，且 Answer Correctness ≥ 0.5 的比例 | 越高越好 |
| **Refusal Recall（R-SET）** | 应拒答题被拒答的比例 | 必须非劣 |
| **Faithfulness** | 已回答题中，entail 的 claim 数除以 claim 总数 | 越高越好 |

### 3.2 次级与诊断指标

- **Citation Recall / Precision（ALCE 定义）**：
  - Recall：claim 的引用集合能否蕴含该 claim；
  - Precision：去掉某条引用后蕴含是否仍成立，以此判断该引用是否必要。
- **Support-set 检索指标**：Recall@k、nDCG@k（k = 5、10、20），以 must 集合为相关集；**只在有证据的题上计算**。
- **Answer Correctness**：答案覆盖参考要点的比例，由判定器评分并经人工抽检校准。
- **误拒归因分布**：retrieval miss、policy、verifier 或 model refusal。
- **运行指标**：P50/P95 延迟（冷缓存与热缓存分开报告）、每题 token 数与费用、rerank 应用率、`model_output_invalid` 比例。
- **legacy 指标**：保留旧指标以便连续对比，标注为 legacy，不作为门槛。

### 3.3 判定器

- 默认判定器必须与被测系统的 verifier **不同**（模型不同或方法不同）。
- 每次正式运行前，先在 V-SET test 上报告判定器的混淆矩阵。若 contradiction 召回 < 0.9 或 entail 精度 < 0.9，该次运行的 Faithfulness 和 Contradiction 结论降级为“需人工复核”，并对全部已回答题做人工评估。
- 每次正式运行随机抽取 30 条结果做人工复核，报告判定器与人工的一致率。

## 4. 统计方法

| 场景 | 方法 |
| --- | --- |
| 单个比例 | Wilson 95% 置信区间 |
| 两臂同题的二元结果（回答或拒答、是否矛盾） | McNemar 精确检验（双侧，α=0.05）；非劣效用配对差的单侧 95% 置信区间 |
| 连续或排序指标（nDCG、Faithfulness） | 配对 bootstrap，10,000 次重采样，以题为单位；报告差值的 95% 置信区间 |
| 多重比较 | 同一实验内多臂比较使用 Holm 校正 |
| 随机性 | LLM 温度固定为 0（若 provider 支持）。如果不能保证确定性，每臂重复 3 次，报告均值与跨次标准差，以题级多数票作为二元结果 |

**非劣效界（预设）**：

- Contradiction Rate：+1 个百分点；
- Refusal Recall：−2 个百分点；
- legacy 指标：不设门槛，只报告。

## 5. 防泄漏与防过拟合规则

1. D-TEST 的内容不进入 Git 明文；CI 检查测试文件和规则文件中不包含 D-TEST 题目哈希对应的字符串。实现方式：manifest 中保存题目文本的 n-gram 哈希，CI 扫描 `backend/` 和 `config/`。
2. 规则、prompt、阈值的任何修改，其 PR 描述中必须写明依据的是哪个集合（只允许 D-DEV 或各集合的 dev 部分）。
3. 自定义词典与停用词只能从语料中自动抽取，或来自公开资源，不得从任何评测集抽取。
4. 运行 D-TEST 需要发布评审标记；同一发布候选只能运行一次。若因故障需要重跑，必须记录原因，并作废前一次结果。
5. 发现某条规则只能用某个题目的措辞来解释时，在 PR 评审中直接拒绝。

## 6. 实验清单

每个实验都写明假设、自变量、控制、主指标、判定规则和产物。

### E1 评测泄漏量化

- **假设 H1**：在无标题、无 oracle 过滤的自然问句上，现系统的 Recall@5 和 Supported Answer Recall 显著低于 legacy Gold 上的数值。
- **自变量**：评测集与评测协议，分四臂：
  1. legacy Gold 加 oracle 过滤（复现 run 16 的协议）；
  2. legacy Gold 去掉 oracle 过滤；
  3. legacy Gold 题面去掉标题，改写为“该文件”等指代（只用于诊断）；
  4. D-DEV。
- **控制**：使用同一系统和同一配置指纹。
- **主指标**：Recall@5（只计有证据的题）、Supported Answer Recall。
- **判定**：报告各臂差值及置信区间。该实验不涉及合并决策，只用于量化泄漏。
- **产物**：`runs/e1/*` 与报告。
- **阻塞**：需要语料快照与 provider（QUALITY_BASELINE B-1、B-2）。

### E2 判定器选型（服务 P0-2）

- **自变量**：判定器 ∈ {LLM-judge A, LLM-judge B, NLI 或事实校验小模型, 两级组合}。
- **数据**：V-SET dev 用于选型与 prompt 调整，V-SET test 用于报告。
- **主指标**：contradiction 召回、entail 精度、三态 macro-F1、每对样本的成本与延迟。
- **判定**：选择 contradiction 召回 ≥ 0.9 且 entail 精度 ≥ 0.9 的方案中成本最低者；若没有方案达标，则采用人工评估。

### E3 校验器对比（服务 P0-3）

- **自变量**：`VERIFIER_MODE` ∈ {lexical（基线）, nli, llm_judge, 两级组合}；E3b 再加判定单位因子 {仅 span, span+chunk}。
- **两阶段**：
  1. 离线：在 V-SET test 上比较校验器本身（注意：校验器不得与 E2 选出的判定器使用同一配置）；
  2. 端到端：在 D-DEV 上运行，之后在 D-TEST 上运行一次。
- **主指标**：
  - 端到端：Contradiction Rate（非劣）、Supported Answer Recall（McNemar）、R-SET 拒答召回（非劣）；
  - 运行：P95 延迟增量。
- **判定**：满足 ROADMAP P0-3 的全部 5 条验收标准。
- **消融**：L1 精确值检查（中文数字、否定极性）单独开或关，量化它的边际贡献。

### E4 模板规则替换（服务 P0-4）

- **设计**：2×2 析因，因子为 legacy 模板规则 {开, 关} × 通用安全机制 {无, 有}。
- **数据**：R-SET（按“原措辞”和“改写措辞”分层报告）、D-DEV 支持题。
- **主指标**：R-SET 拒答召回（总体与改写子集）、D-DEV 支持题误拒率。
- **判定**：“规则关 + 通用机制”相对“规则开 + 无通用机制”，在总体拒答召回上非劣、在改写子集上显著更高，并且误拒不增加。

### E5 Prompt v2（服务 P1-1）

- **自变量**：grounded prompt {v1, v2（不可信数据声明 + 定界 + 禁止链接与图片）}。
- **数据**：D-DEV 和 R-SET 注入子集。
- **主指标**：注入子集中出现外链或图片的比例（目标为 0）、Supported Answer Recall（非劣，界 −2 个百分点）、Contradiction Rate（非劣）。

### E6 上下文选择（服务 P1-2）

- **设计**：2×2，因子为上下文选择 {gate, rerank_topk} × 校验器 {lexical, E3 胜出者}。
- **数据**：D-DEV（多证据子集单独报告）。
- **主指标**：多证据子集 Citation Recall（配对 bootstrap）、Contradiction Rate（非劣）、输入 token 数。
- **预期交互效应**：rerank_topk 只有在语义校验器下才会显出收益 [H]。

### E7 归因输出格式（服务 P1-3）

- **自变量**：输出 schema {v1: answer+ids, v2: claims+spans}。
- **主指标**：span 有效率、`model_output_invalid` 比例、Citation Precision；另做人工“可核对性”评分（2 人，5 分量表，Wilcoxon 符号秩检验）。

### E8 Lexical 与 contextual 检索（服务 P1-4、P2-3）

- **设计**：
  - Lexical 臂：{unigram, bigram, jieba+领域词典, BGE-M3 sparse} × 停用词 {开, 关}；
  - Dense 臂：嵌入文本 {正文, +标题, +标题+机关+章节}。
- **数据**：D-DEV（只计有证据的题）；legacy Gold 只作对照。
- **主指标**：BM25-only 与 hybrid 的 Recall@20、nDCG@10（配对 bootstrap，Holm 校正）、检索 P95。
- **控制**：rerank 关闭，以隔离检索本身的效果；之后用胜出配置开启 rerank 复测一次。

### E9 融合候选池与 rerank 弹性（服务 P1-5）

- **设计**：`fusion_top_k` ∈ {8, 20, 30, 50} × rerank {关, 开}。
- **数据**：D-DEV；另在 staging 环境做 10 分钟恒定 QPS 负载，测 fail-open 比例。
- **主指标**：nDCG@10、rerank 费用与延迟、负载下的 fail-open 比例。
- **判定**：选择 nDCG 显著提升的最小候选数；若各取值都不显著，则保持 8。

## 7. 运行与记录规范

- 每次运行产出以下文件：
  - `evaluation.json`（逐题明细，含 claim 级判定）；
  - `config.json`（完整配置与指纹）；
  - `judge_report.json`（判定器在 V-SET test 上的表现）；
  - `stats.json`（置信区间与检验结果）；
  - `report.md`。
- 实验登记表 `registry.yaml` 的字段：`id`、`hypothesis`、`primary_metric`、`decision_rule`、`datasets`、`arms`、`status`（planned、running、done、abandoned）、`result_summary`、`artifacts`。
- 负面结果和放弃的实验同样保留在登记表中。

## 8. 当前可执行与阻塞状态

| 实验 | 当前状态 | 所需条件 |
| --- | --- | --- |
| 校验器离线探针（E2/E3 的雏形） | **已执行**（`scripts/audit/probe_answer_validator.py`，18 例，见 QUALITY_BASELINE §2.1） | — |
| 拒答模板耦合探针（E4 的雏形） | **已执行**（`scripts/audit/probe_refusal_template_coupling.py`） | — |
| E2、E3 离线阶段 | 阻塞 | V-SET 标注，以及 verifier 和判定器的模型访问 |
| E1、E3 端到端阶段，E4–E9 | 阻塞 | 语料快照或 staging 环境、provider 凭据（非生产密钥）、D-DEV、R-SET |

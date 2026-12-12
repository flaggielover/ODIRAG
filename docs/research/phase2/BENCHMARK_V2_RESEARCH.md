# Phase 2 — Benchmark V2 研究：可追溯语料、候选评测集与 Legacy 审计

> 状态：**候选数据 + 工具**。本阶段没有产生任何人工验证的评测数据；所有新题目都是 AI 撰写的候选题（`provenance=llm_generated`、`status=candidate`、`split=dev`），schema 禁止它们进入 `test`。
>
> 基线：master `e3bac84`。分支：`claude/charming-goodall-0yhiuo-p2-benchmark`。

> **第二轮审阅更正（2026-12，B6-01 至 B6-05）。** §0–§7 是 1.0.0 版本的原始记录，正文未改动。以下结论已被 §8 更正，引用时以 §8 为准：
>
> - §0 第 1 条与 §3.1 中的 p = 0.005 只在“按第一个源文档分组 + 逐题置换”下成立。在模板整体留出和完整泄漏分量下，组级置换**无法检验**（§8.4）。
> - §0 第 3 条与 §3.2 的“0 题引用书名”只统计了《》符号。实际上 58 道有登记标题的候选题中，有 40 道直接写出了政策名称，只是没有书名号（§8.4）。
> - RQ2.2 的“在候选集上成立”改为**未证实**：弱分类器低于多数类不能证明不存在捷径；完整分量下 p = 0.10（§8.4）。
> - 候选集 1.0.0 的四个标签有错误（§8.5）；1.0.0 的 `published_on` 取最早文档日期（§8.3）。
> - 候选语料与 1.0.0 候选集的原文引文已从 HEAD 撤出，改为外部输入（§8.1、§9）。
> - 数据治理轮（§10）：构建脚本里的引文也改为“偏移 + 哈希”锚点；具名人员是 2 篇而不是 1 篇（§10.3）。

## 0. 结论摘要

1. **Legacy Gold 集的拒答标签几乎可以只凭问题文本预测。** 一个只看问题、按源文档分组交叉验证的朴素贝叶斯分类器，预测 `should_refuse` 的准确率为 **0.99**（Wilson 95% 0.95–1.00），多数类基线 0.90，置换检验 p = 0.005（200 次置换的下限）。遮蔽书名后仍为 1.00。预测 legacy 类别的准确率为 0.90，多数类基线 0.12。这把审计结论 D-01（模板与标签耦合）从定性描述变成了可复现的测量。
2. **98% 的 legacy 问题直接引用文档标题**，检索分数因此在很大程度上衡量的是标题匹配。
3. 新的候选集 `candidate_v1`（61 题）在同样的测试下：只看问题预测拒答的准确率 0.59，**低于**多数类基线 0.87，没有检测到拒答捷径；0 题引用书名；没有模板族。但样本小、作者单一，见 §6。
4. 真实政府网站在本环境不可访问（代理拒绝，阻塞 R2-B1）。候选语料只能使用仓库中 legacy 草稿已经引用的 91 段**摘录**，因此所有“不可回答”标签都是摘录范围内的判断，接受前必须对照全文复核——这一规则已写入 schema。

## 1. 研究问题与假设

| 编号 | 研究问题 | 可检验假设 | 本阶段状态 |
|---|---|---|---|
| RQ2.1 | legacy 集的分数在多大程度上反映措辞捷径而非证据使用？ | H2.1：只看问题的弱分类器预测 `should_refuse` 显著高于多数类基线 | **成立**（§3.1） |
| RQ2.2 | 最小编辑式不可回答题能否消除拒答措辞捷径？ | H2.2：在候选集上，同一分类器不高于多数类基线 | 在候选集上成立（§3.2），但样本小，需人工集复验 |
| RQ2.3 | 按文档族、主题、时间隔离后，有效样本量还剩多少？ | — | 已可测量（`independence.groups`）；候选集 12–27 组 |
| RQ2.4 | 独立标注者对证据位置的一致性如何？ | 证据 span 字符 F1 ≥ 0.8 时可以用自动 span 匹配评分 | **未测**：没有标注员（R2-B2） |

## 2. 交付内容

| 内容 | 位置 |
|---|---|
| schema v2.1（向后兼容）：`QuestionType`、`ExpectedBehavior`、`EvidenceSpan`、`AnswerabilityScope`、隔离键 `document_family` / `topic` / `published_on`，以及 6 个新现象标签 | `backend/app/benchmark/schema.py` |
| 来源文档登记：来源 URL、发布机构、发文字号、日期、文档类型、许可评估、内容哈希、摘录或全文、语料版本 | `backend/app/benchmark/corpus.py` |
| 隔离划分：按文档族或主题分组；时间留出（截止日之后的文档只进 test，不合格的排除而不是挪进调参集） | `backend/app/benchmark/splits.py` |
| 检查项：文档族泄漏、时间违规、证据 span 与语料逐字核对、题型与期望行为分布、题型 κ 与证据 span F1 | `backend/app/benchmark/checks.py` |
| 只看问题的捷径审计（分组交叉验证 + 置换检验） | `backend/app/benchmark/shortcut.py`、`scripts/eval/legacy_audit.py` |
| 候选语料 v1（91 段摘录） | `data/evaluation/v2/candidate_corpus_v1/` |
| 候选评测集 v1（61 题） | `data/evaluation/v2/candidate_v1/` |
| 标注规范（证据定位、题型、仲裁） | `docs/research/phase2/ANNOTATION_GUIDELINES.md` |
| 测试 | `backend/tests/unit/test_benchmark_v21.py`（25 项） |

兼容性：v2.0 条目用 v2.1 代码重新序列化后**逐字节相同**（测试 `test_v20_items_serialise_byte_identically`），legacy 的 manifest 哈希与 `check_report.json` 都没有变化。新增字段默认 `None` 而不是 `[]`，正是为此。

## 3. 实验结果

运行：`PYTHONPATH=backend python scripts/eval/legacy_audit.py`，结果在 `results/legacy_audit_v1.json` 与 `results/candidate_v1_audit.json`。分类器：多项式朴素贝叶斯，字符 1–2 gram，只输入问题文本；5 折分组交叉验证；200 次标签置换。

### 3.1 Legacy 集（100 题）

| 标签 | 问题视图 | 分组方式 | 准确率 | Wilson 95% | 多数类 | p |
|---|---|---|---|---|---|---|
| should_refuse | 原问题 | 按源文档 | **0.99** | 0.95–1.00 | 0.90 | 0.005 |
| should_refuse | 遮蔽书名 | 按源文档 | **1.00** | 0.96–1.00 | 0.90 | 0.005 |
| should_refuse | 原问题 | 按问题骨架（模板整体留出） | 0.79 | 0.70–0.86 | 0.90 | — |
| category | 原问题 | 按源文档 | **0.90** | 0.83–0.94 | 0.12 | 0.005 |
| category | 原问题 | 按问题骨架 | 0.00 | 0.00–0.04 | 0.12 | 1.0 |

解读：

- 按源文档分组是常规设定：新题来自同一分布。在这个设定下，问题措辞几乎完全决定标签。
- 按骨架分组时类别准确率为 0，原因是类别与模板一一对应（`phenomenon_purity`=1.0）。模板整体留出后，分类器在训练集中从未见过该类别的措辞。这从另一面说明：**每个类别的分数就是该模板的分数。**
- 按骨架分组时，拒答准确率低于多数类，不能解读为“没有捷径”：10 道拒答题各自是单题骨架，整体留出后训练集中没有对应措辞。
- 弱分类器失败不能证明更强的模型也学不到捷径；反之，弱分类器成功就足以说明捷径存在。

其他测量：98/100 题含书名（`title_mentions`）；答案要点被问题覆盖的字符 bigram 召回率均值 0.21（不严重）；3 道拒答题列出了证据（008、009、016，沿用 B-04 的待复核项）；只有 15 个独立组，最大组 35 题。

### 3.2 候选集 v1（61 题）

| 标签 | 分组 | 准确率 | Wilson 95% | 多数类 | p |
|---|---|---|---|---|---|
| should_refuse | 按源文档 | 0.59 | 0.47–0.70 | 0.87 | — |
| question_type | 按源文档 | 0.33 | 0.22–0.45 | 0.25 | 0.015 |
| question_type | 按骨架 | 0.46 | 0.34–0.58 | 0.25 | 0.005 |

- 拒答：低于多数类，没有检测到措辞捷径。原因在设计：8 道不可回答题都是可回答题的最小编辑（改年份、改地区、改指标），措辞与可回答题同分布。
- 题型可以部分从问题预测：这是**预期的、合理的**信号（“哪天开始实施”本来就是时间题），不是泄漏。题型用于错误归因，不是被预测的金标签。
- 0 题引用书名；问题与答案的重合度均值 0.18。
- 覆盖：事实 15、时间 14、主体识别 12、条件 3、例外 2、比较 2、多证据 3、冲突 2、不可回答 8；期望行为：回答 50、拒答 8、纠正前提 2、带不确定性回答 1。
- 检查：0 错误；65 个证据 span 全部与语料逐字吻合；按主题隔离时 12 个独立组（最大 14 题），只按文档族时 27 组。

## 4. 设计决定

| 编号 | 决定 | 理由 | 回滚 |
|---|---|---|---|
| DL-33 | v2.1 新字段全部可选、默认 `None` | 让 v2.0 数据逐字节不变，legacy 哈希与已有报告保持有效 | 删除新字段即可，旧数据不受影响 |
| DL-34 | 证据以“文档 + 字符偏移 + 原文引文”表示，并用语料逐字核对 | chunk id 随切分策略变化；字符 span 加内容哈希可以在语料变动时检测漂移，而不是悄悄错配 | 继续只用 `evidence_chunk_ids`（字段保留） |
| DL-35 | 摘录范围内的“不可回答”标签不能被标为 accepted | 摘录看不到的内容可能在全文中存在；否则会把“检索不到”误当作“不可回答” | — |
| DL-36 | 时间留出中不合格的组被**排除**，而不是放进 train/dev | 放进调参集会把截止日之后的信息泄漏给调参 | — |
| DL-37 | 许可只记录“候选判断 + 依据”，不下法律结论 | 著作权法第五条覆盖规范性文件，但解读、访谈、新闻和标准不当然适用 | — |
| DL-38 | 捷径审计使用弱模型加分组交叉验证加置换检验，并在报告中写明“失败不能证明不存在捷径” | 结论方向是单向的，必须写明，避免被误用为“数据集干净”的证据 | — |
| DL-39 | 候选题全部标 `llm_generated`，状态 `candidate`，划分 `dev` | 题目由 AI 撰写；不得冒充独立人工测试集 | — |

## 5. 阻塞项

| 编号 | 阻塞 | 影响 | 替代做法 | 解除条件 |
|---|---|---|---|---|
| R2-B1 | 政府网站（gov.cn、省厅站点、flk.npc.gov.cn）被网络策略拒绝 | 无法抓取全文，无法核对发布日期和许可条款 | 使用仓库内已有的 91 段摘录，全部标为 excerpt | 在网络策略中放行目标站点，或在有网络的机器上运行抓取，之后用 `register_document(content_scope=FULL)` 登记 |
| R2-B2 | 没有独立标注员（延续 B-04 / B-11） | κ、证据 span F1、仲裁流程都只有工具，没有数据 | 标注包、合并、仲裁、一致性统计已就绪 | 至少 2 名标注员和 1 名仲裁者，按 `ANNOTATION_GUIDELINES.md` 执行 |
| R2-B3 | 没有法务意见 | 许可状态只能是候选判断 | 记录依据和不确定性 | 法务确认第五条的适用范围，以及解读类文本的使用条款 |

## 6. 局限（必须随结果一起引用）

- 候选集只有 61 题，由同一个 AI 作者撰写；8 道拒答题的样本量不足以支撑任何拒答率结论。
- 语料只有每篇文档的第一个切块，题目因此偏向文件头部的信息（发文机关、日期、文号）。条件、例外和真正的政策冲突在摘录中很少：`conflict` 两题都是“表面冲突”（印发日期与网页发布时间；上限与实际值），真正的跨政策冲突需要全文。
- `published_on` 取自 legacy 记录的 `temporal_constraint`，没有回源核对；有 23 篇文档没有日期，时间留出会把它们排除。
- 捷径审计的结论只对朴素贝叶斯这一种弱模型成立。

## 7. 后续真实实验所需资源

1. 网络放行或离线抓取包：约 100–300 篇全文（国家部委与四川省厅），按文档族成组（原文、修订版、解读）。
2. 两名标注员、一名仲裁者，约 2–3 人日完成 150 题的双标与仲裁（按 `ANNOTATION_GUIDELINES.md` §6 的估算）。
3. 在人工集上复验 H2.2，并用 `assign_temporal_splits` 建立时间留出 test。

## 8. 第二轮审阅修正（Research Integrity，PR #6）

代码与数据提交：B6-02 `0a02d3b`，B6-01 `41f81f3`、`83fd53c`、`d52ab72`，B6-03 `8a7820c`，B6-04 `021eddf`。回归测试：`backend/tests/unit/test_benchmark_integrity.py`。复现脚本与修复前后的输出存在研究环境的 scratchpad（`review/p2_repro.py`、`p2_before.json`、`p2_after_b602_b603.json`），关键数字已抄录在下文。

### 8.1 B6-01：可公开访问、来源已核验、具备再分发依据是三件不同的事

- 修复前：语料只有一个 `license_status`（第五条候选判断），“政府网站可访问”被默认当作可以再分发；没有记录谁、何时、用什么方法核验过什么。
- 修复后（`corpus.py`）：
  - 每篇文档分别记录 `access_status`、`source_verification`、`published_on_status`、`redistribution_status`（`candidate_basis` 不等于 `approved`）与 `sensitivity_review`。
  - 任何非“未检查”状态都必须有对应的 `verification_records`，写明核验人、方法和时间。
  - 批准再分发必须有依据、批准人，以及由批准人签名的记录。
  - 隐私审查“通过”必须有人工记录；自动扫描只能记为 `automated_scan_only`。
- 发布闸门 `release_blockers()` 逐条列出缺失项。当前 91 篇**全部被阻止**（manifest `release_gate`）：
  - 91 篇来源未检查、正文未核验；
  - 36 篇只有候选依据，55 篇未评估；
  - 91 篇只做过自动扫描；
  - 91 篇缺 publisher，91 篇缺 retrieved_at。
- 不伪造的字段：`publisher`、`retrieved_at`、授权依据和核验结果全部留空，或标为未核验。
- 审阅者（Codex）的 URL 检查结果是 30 个返回 200 且内容一致、61 个返回 503。这是汇总数，没有逐 URL 明细；本环境无法访问政府站点，无法复核。因此只作为审阅记录写在这里，**没有**写入任何文档的 `access_status`。
- 处置：
  - 语料 1.1.0 只提交不含正文的 `documents.metadata.jsonl`。
  - 正文作为外部输入，重建到已 gitignore 的 `data/external/` 下，并用 sha256 钉住（`f363045b…`）。`load_external_corpus` 在缺失、哈希不符或内容哈希不符时直接失败。
  - 1.0.0 的 `documents.jsonl`（`8f6abd75…`）和 1.0.0 候选题 `items.jsonl`（`cce39fd5…`）从 HEAD 撤出，记入 manifest 历史。
  - 没有改写 git 历史。
- 证据 span 改为只带 `quote_sha256`；`hydrate_spans` 从外部语料复原引文，并在复原前逐条核对哈希。
- 自动扫描结果：1 篇（`503e3928`，四川住建厅视频解读）出现具名人员，是以职务身份公开出镜的专家。人工判断待项目所有者决定，见 §9。

### 8.2 B6-02：晋级规则只有一套

- 修复前复现：以下情形都能进入 accepted/test：
  - 两个 REJECT 标注；
  - 仲裁人是原标注者；
  - 直接加载 JSON；
  - 证据 span 或题型分歧未经仲裁；
  - 条目标签与两位标注者都不一致。
- 修复后：`promotion_errors()` 是唯一规则，以下路径都执行它：
  - schema 校验（因而包括 `load_items`）；
  - `apply_adjudications` 与 `apply_consensus`；
  - `items_to_jsonl` 写出前的重新校验。
- 具体约束：
  - 最终标签必须来自两位不同标注者的一致意见，或者来自独立仲裁；仲裁必须对每个争议字段给出决定。
  - 仲裁人不能是标注者；仲裁不能推翻一致的裁决。
  - 最终裁决为 REJECT 的条目不能晋级。
  - 拒答、证据 chunk、证据 span、题型、答案要点，每个都必须等于共识值或仲裁值。
- 修复前列出的 6 类情形，修复后全部被拒绝（测试见 `test_benchmark_integrity.py` B6-02 部分）。

### 8.3 B6-03：时间与文档族泄漏

- 修复前复现：
  - 一道同时引用 2023 年与 2025 年文档的题目，`published_on` 记为 2023，在截止日 2024-01-01 下被分到 train；
  - `2024-02-30`、截止日 `2024-13-45` 都被接受；
  - 文档族只看条目自己的标签。
- 修复后：
  - `temporal_side()` 用注册表中**全部**来源与证据文档的日期判定，结果分为：
    - 早于截止日；
    - 晚于截止日；
    - 跨截止日；
    - 缺日期；
    - 日期不确定；
    - 未登记；
    - 无注册表的多文档题。
  - 只有整个泄漏分量都早于截止日才进 train/dev。只有整个分量都晚于截止日、且都具备 test 资格，才进 test。其余分量**排除**并按原因报告，绝不挪进 dev。
  - 日期严格按日历解析。
  - 泄漏分量由以下关系连接：
    - 全部来源与证据文档；
    - 共享 chunk；
    - 注册表中的文档族；
    - 模板与变体；
    - 近重复问题。
  - `run_checks` 报告条目文档族与注册表不一致的情况。
- 数据侧：候选集 1.1.0 的 `published_on` 改为最晚文档日期；有文档缺日期时为未知。4 题因此改变（`rnd-vs-aid-compare`、`construction-compare`、`renewal-multi`、`procurement-multi`）。

### 8.4 B6-04：捷径统计

- 方法修正（`shortcut.py`；数学说明见模块文档字符串）：
  - **置换方式：** 置换在“同规模、可交换的组”之间整组移动标签向量。不同标签向量少于 100 种时标为 exploratory；没有可交换的组时标为 not_testable，不给 p 值。p 值下限为 1/(1+B) = 1/201。
  - **区间：** Wilson 区间只作逐题描述。考虑相关性的区间用组级 bootstrap。
  - **基线：** 增加训练折多数类基线。
  - **混杂：** 记录测试项标签在训练折中未出现的数量，用于发现分组与标签的混杂。
- 1.0.0 的逐题置换方法保留（`--report v1`），已复现 `legacy_audit_v1.json`，逐数一致。新结果在 `results/legacy_audit_v2.json` 与 `results/candidate_v1_1_audit_v2.json`。

Legacy 集，预测 should_refuse（多数类 0.90）：

| 问题视图 | 分组 | 组数 | 正确 | 组级 bootstrap 95% | p（组级置换） |
|---|---|---|---|---|---|
| 原问题 | 第一个源文档（1.0.0） | 100 | 99/100 | 0.97–1.00 | 0.005（下限） |
| 遮蔽书名 | 第一个源文档 | 100 | 100/100 | 1.00–1.00 | 0.005（下限） |
| 原问题 | 模板整体留出 | 18 | 77/100 | 0.68–0.86 | 无法检验 |
| 原问题 | 问题骨架整体留出 | 18 | 79/100 | 0.68–0.90 | 无法检验 |
| 原问题 | 完整泄漏分量 | 15 | 65/100 | 0.55–0.85 | 无法检验 |
| 遮蔽书名 | 完整泄漏分量 | 15 | 10/100 | 0.04–0.27 | 无法检验 |

解读：

- “按第一个源文档分组下问题文本几乎决定拒答标签”这一描述性事实仍然成立。但这一分组没有把共享模板和近重复的题目分开，p 值只对这个分组有效。
- 按更强的分组，组级置换无法检验：15 个分量的规模各不相同，没有可交换的组。准确率低于多数类同样**不能**说明没有捷径。
- legacy 的 category 标签与模板完全混杂：留出时 100/100 的测试标签从未在训练中出现，准确率 0 是结构性的。

候选集 1.1.0（多数类 0.87）：完整分量下拒答预测为 30/61，组级置换 p = 0.10（142 种不同置换）。这是“未检测到”，不是“不存在”。按第一个源文档分组为 36/61，p = 0.01，低于多数类，但高于标签无关的置换。这说明问题文本中存在弱信号，需要在人工集上复验。

书名与政策名称：

| 集合 | 含《》的问题 | 写出源文档政策名称的问题（有登记标题的） | 其中不带《》 |
|---|---|---|---|
| legacy | 98/100 | 81/90 | 0 |
| 候选 1.1.0 | 0/61 | **40/58** | 40 |

“候选集 0 题引用书名”只对《》符号成立。按真实政策名称计，候选集 69% 的问题写出了政策名称，检索评测中同样存在标题匹配的捷径。

### 8.5 B6-05：候选标签更正（候选集 1.1.0）

每条更正的旧值、新值和理由在 `data/evaluation/v2/candidate_v1_1/corrections.json`。1.0.0 可以用 `build_candidate_items.py --version 1.0.0` 逐字节重建（sha256 `cce39fd5…`），没有被静默修改。

| 条目 | 问题 | 更正 |
|---|---|---|
| storage-issuers | 证据“研究制定了”只支持起草，不支持印发 | 证据改为通知标题、“现予印发”和落款 |
| recycled-count | “……等部门”是开放列表，不能推出总数 | 答案改为按落款计数，证据改为落款 |
| eproc-repeal-unstated | 答案包含生效日期，但 span 只覆盖沿革句 | 增加覆盖生效日期子句的 span |
| tuition-no-conflict | 上限与其范围内的取值，是比较推理，不是冲突 | 题型改为 comparison，现象加 comparison 和 hard_negative，不计入冲突类聚合 |

### 8.6 对 Phase 3–5 的影响

- Phase 3、4 已提交的结果不含语料引文（前缀扫描 0 命中）。Phase 5 的 `policy_intelligence_v1.json` 中有 41 处语料原文，需要在 PR #9 去除引文，并改用 1.1.0 输入重跑。各 PR 保留历史输入哈希。
- 语料 1.1.0 的 `corpus_version` 与 1.0.0 相同（正文未变），只是发布方式变化。候选集 1.1.0 的 `items_sha256` 为 `ff9f4454…`。

### 8.7 决定记录

| 编号 | 决定 | 理由 |
|---|---|---|
| DL-B6-01 | 访问、核验、再分发、隐私分开建模，每个都要求核验记录；未全部通过闸门的正文不进仓库 | 公开可访问不等于获准再分发；没有记录的“已核验”无法审计 |
| DL-B6-02 | 撤出而不改写历史；1.0.0 文件以哈希和提交号保留在 manifest 历史中 | 遵守“不擅自改写 git 历史”，同时停止在 HEAD 中继续传播 |
| DL-B6-03 | 晋级规则单一，并在所有写入路径重新校验 | `model_copy` 与属性赋值会绕过 pydantic 校验 |
| DL-B6-04 | 时间判定用注册表中所有文档的日期；无法判定的分量排除 | 用最早日期会把未来信息带进调参集 |
| DL-B6-05 | 捷径 p 值采用组级可交换置换，无法置换时不给 p 值 | 逐题置换忽略组内相关，会低估 p |
| DL-B6-06 | 候选题更正以新版本发布，并附逐条变更记录 | 禁止静默修改旧数据 |
| DL-B6-07 | 答案要点一律只发布 `withheld:sha256`，全文作为本地外部输入（第四轮，§10.4） | 答案要点取自或改写自未获再分发许可的语料；篇幅短不构成可再分发的依据 |

### 8.8 技术债与剩余风险

- `scripts/eval/build_candidate_items.py` 的 `SPECS` 中仍以源码形式包含 68 段证据引文（约 2.2k 字），用于定位 span。它们是 master 上 `phase_j_draft.json` 已有文本的子集，本 PR 没有扩大暴露范围。若项目所有者决定 master 上的原文也要撤出，需要把这些引文改为“偏移 + 哈希”或外部输入（见 §9）。
- 答案要点（`expected_answer_points`）保留了短事实片段（机构名、日期、文号），最长 60 字，用于评分。
- 组级置换在 legacy 集上无法检验。要做有效检验，需要更多独立组（更多文档族和模板），也就是需要真实的人工标注集。
- 政策名称检测是启发式的（核心标题，或 ≥8 字公共子串），可能漏检改写后的简称。

## 9. 向项目所有者报告：再分发与敏感信息

本仓库是公开仓库。按要求在此记录，并停止进一步传播。**没有改写 git 历史。**

1. **已公开的内容：**
   - master 的 `data/evaluation/phase_j_draft.json`（基线 `e3bac84` 之前已存在），以及 master 的 `data/evaluation/v2/legacy_phase_j/items.jsonl`，含 91 篇政府文档首切块的原文摘录。
   - 本分支历史提交 `1e341cc`：`candidate_corpus_v1/documents.jsonl` 与 `candidate_v1/items.jsonl`。
2. **风险：**
   - 再分发方面：36 篇只有“著作权法第五条候选”判断，55 篇（解读、访谈、新闻、标准）没有任何依据，也没有法律审核。
   - 隐私方面：自动扫描发现 1 篇含具名人员（以职务身份公开出镜的专家），没有发现电话、身份证号、邮箱。真人姓名与上下文的人工审查**未做**。
3. **本 PR 已做：**
   - 从 HEAD 撤出语料正文和带引文的 1.0.0 候选题；
   - 新数据只提交元数据，引文改为哈希；
   - 合并本 PR 不会再增加一份原文副本。
4. **需要项目所有者决定（本 PR 不擅自处理）：**
   - 是否在 master 上撤出 `phase_j_draft.json` 与 `legacy_phase_j/items.jsonl` 中的原文；
   - 是否需要清理 git 历史（需要所有者授权，并协调所有克隆）；
   - 是否请法务确认第五条的适用范围和解读类文本的使用条款；
   - 是否安排人工隐私审查。

## 10. 数据治理轮：发布边界（第三轮，只处理数据，不改算法）

项目所有者要求：不改写历史、不 force push、不改 master；清点语料原文在仓库中的分布，把无法确认再分发依据的文本改为外部输入，并保留全部功能和复现能力。全仓库清点、风险分级和 master 的单独方案见数据治理 PR（`docs/governance/DATA_GOVERNANCE.md`，分支 `claude/charming-goodall-0yhiuo-data-governance`）。本节只记录本分支的改动。

### 10.1 构建脚本中的原文引文

- 修复前：`scripts/eval/build_candidate_items.py` 用 `(文档前缀, 原文引文)` 写证据 span，共 71 处引文字面量（`SPECS` 65 处、`CORRECTIONS_1_1` 6 处），去重后 57 段。HEAD 虽已不含语料正文，脚本本身仍带着这些原文。
- 修复后：每处改为锚点 `Q(文档前缀, start, end, 引文 sha256)`。构建时从外部语料切出引文并核对哈希，不符即失败（语料版本错或文档被改）。偏移由旧代码的 `locate_span` 算出，所以 span 与原来完全相同。
- 复现：用改动前后的脚本各构建一次 1.0.0 和 1.1.0。`items.jsonl` 与 `corrections.json` 逐字节相同：1.0.0 为 `cce39fd5…`，1.1.0 为 `ff9f4454…`，corrections 为 `12cd139b…`。
- 曝光扫描（16 字窗口，参照为 91 篇摘录；方法见数据治理 PR 的 `scripts/governance/corpus_exposure_scan.py`）：

  | 指标 | 修复前 | 修复后 |
  | --- | --- | --- |
  | 与语料重合的字符（不含仅为文件标题的片段） | 3167 | 909 |
  | ≥ 64 字的连续重合 | 2 | 0 |
  | 最长连续重合 | 69 | 41 |
  | 涉及文档数 | 37 | 28 |

  剩下的 909 字全部来自答案要点（`answer_points`），与已提交的 `candidate_v1_1/items.jsonl` 中的答案要点相同。~~答案要点是评测标签本身，暂时保留，待所有者的法律审核决定（数据治理文档的 T3 类）。~~ 〔第四轮更正：本段原把这些答案要点概括为“文件名称、文号、日期、发文机关列表等简短答案键”而保留。逐条复核后，其中有逐字照录的正文子句，例如经费分担原则、园区改造部署、适用对象范围、生均成本比例等，并非只有标识信息；按项目所有者决定，不能因内容较短就认定可再分发。已按 §10.4 处理。〕

### 10.2 与 master 历史文件解耦

- `_legacy_chunks()` 以前钉住整份 `phase_j_draft.json` 的 sha256；现在只读取并钉住其中的“题号 → 文档 → chunk”映射（`5c724c67…`）。master 上撤出原文的版本（数据治理 PR）映射不变，本脚本照常可用。
- 依赖 master 历史文件的两个测试，在文件不在本地时跳过并说明原因，不再失败：`test_v20_items_serialise_byte_identically`、`test_legacy_draft_is_read_only_for_its_id_mapping`。因此本 PR 与数据治理 PR 的合并顺序互不影响。
- 新增 `backend/tests/unit/test_benchmark_release_boundary.py`（6 个）：脚本中所有证据都是锚点；锚点只接受哈希一致的文本；变更记录只发布哈希；映射钉住；有外部语料时构建复现两个钉住的哈希。

### 10.3 对 §8.1、§9 的更正

- §8.1、§9 写“自动扫描发现 1 篇含具名人员”。本轮按职务称谓再查，**共 2 篇**：`503e3928`（视频解读中的专家）和 `c48b8dd6`（在线访谈中的厅级官员），两人都以职务身份出现在政府网站。这两个姓名只出现在 master 的 `phase_j_draft.json` 和 `legacy_phase_j/items.jsonl`（以及本分支已撤出的 1.0.0 语料文件，历史提交 `1e341cc`）中；本分支 HEAD 的提交文件不含任何姓名。语料 manifest 的 `limitations` 仍写 1 篇，它是已提交的数据，本轮没有改动，以本节为准。
- 处理建议见数据治理文档：姓名没有研究用途，公开产物一律不含；本地语料保持原样以保证偏移和哈希不变。

### 10.4 第四轮：答案要点不再随仓库发布（DL-B6-07）

项目所有者第四轮决定：核查剩余的答案要点、实验结果和测试夹具是否仍含需要限制发布的原文，**不得因为内容较短就自动认定允许再分发**；公开版本不得自动恢复、下载或传播未核实授权的原文。

- 复核结论：61 题共 99 处答案要点（去重 97 段）。其中一部分是标识信息（文件名称、文号、日期、机关名），另一部分是逐字照录或轻度改写的正文子句。逐条区分两类后再分别处理，标准本身难以审计；而且答案要点整体就是从语料抽取的答案键。因此**全部**答案要点统一处理，不按长度或类别保留。
- 构建脚本：每处答案要点改为 `A(答案要点 sha256)`，共 99 处。全文是本地外部输入 `data/external/benchmark_v2/candidate_v1/answer_points.json`（gitignored），用规范化映射的哈希 `ANSWER_POINTS_SHA256 = f42c0ad8…` 钉住。
- 已提交的 `candidate_v1_1/items.jsonl` 改为公开视图：每个答案要点写作 `withheld:sha256:<hex>`，其余字节与完整文件一致。manifest 的 `items_sha256` 指向公开视图 `7214c6a3…`，changelog 记录完整文件 `ff9f4454…` 与本决定。`corrections.json` 中的答案要点同样只发布哈希。
- 复现，均已实测：
  - 带 `--answer-points` 构建，1.0.0 得到 `cce39fd5…`，1.1.0 得到 `ff9f4454…`，与钉住的完整文件逐字节相同。
  - 不带它构建，得到与已提交公开视图逐字节相同的文件。
  - `benchmark_v2.py check` 在公开视图和完整文件上输出完全相同；在公开视图上重跑的 `check_report.json` 与已提交版本逐字节相同。原因是检查只用题面、文档和 span，不读答案文本。
- 本地答案要点文件的来源：项目所有者在**确认获准本地使用后**，自行从历史提交取出两份完整文件，即 1.0.0 `1e341cc` 与 1.1.0 `635eaf3` 的 `items.jsonl`，再运行 `build_candidate_items.py --extract-answer-points <两个文件> --authorized-local-use --out data/external/benchmark_v2/candidate_v1/answer_points.json`。
  - 脚本只接受两个钉住哈希的完整文件，缺少 `--authorized-local-use` 时拒绝运行。
  - 脚本本身不读取 git、不联网下载。
  - 只给 1.1.0 文件不够：缺一条被更正替换掉的 1.0.0 答案要点。
- 守卫测试（`test_benchmark_release_boundary.py`，共 14 个，外部文件缺失时跳过其中 3 个复现测试）：
  - 脚本中 99 处都是 `A(64 位十六进制)`；
  - 公开视图与 corrections 中的每个答案要点都是已登记哈希的 `withheld` 形式；
  - **只用哈希**检查已提交的候选文件与构建脚本中没有任何答案要点原文（对改动前的文件，这项检查分别查出 96 段和 97 段）；
  - 抽取命令需要授权标志，并且只接受钉住的完整文件。
- 依赖方：Phase 4/5 离线脚本用 sha256 钉住完整文件（`ff9f4454…` / `cce39fd5…`）。若误传公开视图，它们会直接报“not a pinned input”并退出，不会静默算出错误结果。
- `scripts/eval/legacy_audit.py` 的 `answer_overlap` 会读答案文本。在公开视图上运行会静默得出不同数值，所以现在遇到 `withheld` 答案要点即拒绝运行（有测试覆盖）。在本地完整文件上重跑，`candidate_v1_1_audit_v2.json` 的全部统计与已提交结果一致，只有 `meta.items_file` 路径和 `code_version` 不同。冻结结果未改动。
- 曝光扫描（16 字窗口）：构建脚本和 `items.jsonl` 从各 909 字降到各 44 字，全部是题面中出现的文件名称；`corrections.json` 从 82 字降到 0。
- 测试夹具同时改写：`test_benchmark_v21.py` 中的一条新闻导语、一个真实标准号、一个真实文号和一处实施期限子句，以及 `test_benchmark_integrity.py` 中两条真实文件标题，都换成合成文本，测试语义不变。
- 本轮发现的既有不一致（**不是**本轮引入）：`candidate_v1_1/README.md` 写的检查命令带 `--isolate-by topic`，但已提交的 `check_report.json` 是不带该参数生成的，其 `independence` 为 27 组、最大组 6、单例组 11；带该参数时为 12 组、最大组 14、单例组 4。§3.2 两个数字都报告了。README 已改为与已提交报告一致的命令，并注明按主题隔离的结果。

## 11. 第五轮定向整改（只处理 B6-02-R、B6-07-R）

### 11.1 B6-02-R：一致的 verdict 不能被仲裁改写

- 缺陷（`backend/app/benchmark/schema.py`，修复前约第 405 行）：判断“仲裁能否改变 verdict”时，用的是**任一**标签字段是否有分歧，而不是 verdict 本身是否一致。两名标注者都给 REJECT、只是答案要点写法不同，这道题就算“有分歧”；第三方仲裁给 PASS 后，`promotion_errors()` 返回空，条目可以进入 accepted/test。
- 修复前复现（旧 HEAD `6819219`，脚本 `r5/repro_b602.py`）：
  - REJECT+REJECT，答案要点不同，仲裁 PASS：`model_validate` 与 `load_items` 都接受，`promotion_errors=[]`；
  - PASS+PASS，答案要点不同，仲裁 FIX：同样被接受。
- 修复（最小改动）：
  - 新增 `unanimous_verdict()`，只看 verdict 是否一致；新增 `adjudication_verdict_error()`，verdict 一致时仲裁必须沿用该 verdict。
  - `promotion_errors()`（schema 校验，因而包括 `load_items` 和 CLI `check`）和 `apply_adjudications()`（CLI `apply-adjudications`，在写出任何文件之前）都调用这同一条规则。
  - `adjudication-packet` 每个任务增加 `unanimous_verdict` 字段，告诉仲裁人 verdict 是否已锁定。
  - 其他字段的分歧仍然必须由仲裁逐项决定；独立标注、最终标签必须等于共识值或仲裁值、证据校验、最终 REJECT 不得晋级等约束都没有改动。
- 修复后：上面两种情况都被拒绝，报错为 `an adjudication cannot overturn a unanimous verdict (annotators: REJECT, adjudication: PASS)`。
- 回归测试（`test_benchmark_integrity.py`，B6-02-R 部分）：
  1. REJECT+REJECT，答案要点不同，仲裁 PASS：schema、`load_items`、CLI `check` 都拒绝晋级（test 和 dev 两种 split）；仲裁沿用 REJECT 时，因最终 verdict 为 REJECT 仍不能晋级。
  2. PASS+PASS，证据不同，仲裁改成 FIX 或 REJECT：拒绝；仲裁沿用 PASS 并决定证据：通过。工作流和 CLI `apply-adjudications` 在写出之前就拒绝，输出文件不会生成。
  3. PASS+REJECT：没有仲裁时要求仲裁；独立仲裁 PASS 通过（schema、`load_items`、CLI、工作流都通过）；仲裁 REJECT 不能晋级；仲裁人是原标注者时拒绝。
  - 在旧代码上运行，这三个测试都失败：前两个因为缺陷本身；第三个是因为它断言了新增的 `unanimous_verdict` 字段，它涉及的合法仲裁路径在旧代码上本来就能通过。

### 11.2 B6-07-R：读取完整答案要点的入口都先检查授权

- 缺陷（`scripts/eval/build_candidate_items.py`，修复前约第 1676 行）：`--extract-answer-points` 会检查 `--authorized-local-use`，但 `--answer-points` 不检查，会直接读取、解析输入文件，并在哈希匹配时生成完整题目。
- 修复前复现（合成文件，没有恢复任何真实语料）：
  - 不带授权参数，传入合成文件：脚本读取并解析它，报 `answer-point texts do not match ANSWER_POINTS_SHA256`；
  - 传入不存在的路径：报 `FileNotFoundError`。两种结果都说明，读取发生在任何授权检查之前。
- 修复：
  - CLI 解析参数后立即检查：只要给了 `--answer-points` 或 `--extract-answer-points` 而没有 `--authorized-local-use`，就以 argparse 错误（退出码 2）结束，不打开、不解析、不写出任何文件。
  - 函数入口 `load_answer_points()`、`extract_answer_points()` 增加必填关键字参数 `authorized_local_use`，在读取文件之前先检查。
  - CLI help、脚本 docstring、`candidate_v1_1/README.md` 都已写明：该参数只表示操作者确认可以本地使用，**不等于已取得法律授权**，也不使文本可以再分发。
  - 没有外部答案文件时，公开视图照常构建：重新构建与已提交的 `items.jsonl` 逐字节相同。带授权参数的完整构建仍得到 `ff9f4454…`。
- 回归测试（`test_benchmark_release_boundary.py`）：
  - 三条 CLI 路径不带授权参数都以退出码 2 结束；两个函数入口在未授权时都报错；用监视器确认整个过程没有读取任何文件，也没有生成输出目录。
  - 带授权参数时，合成文件会被读取，但仍要过哈希固定检查。
  - 把哈希固定值临时换成合成映射的摘要后，授权路径能正确加载合成文件。
  - help 和 README 中，每条读取完整答案要点的命令都带有授权参数，并写明“不是法律授权”。

## 12. 第六轮：标注记录一致性与晋升约束分离

### 12.1 问题

§11.1 的修复只放在 `promotion_errors()` 里，而这个函数在条目既不是 accepted、也不在 test 时提前返回。结果：

- accepted/test 条目会拒绝越权仲裁；
- dev/train 的 candidate 或 rejected 条目，在 schema 构造、直接加载 JSON 和 CLI `check` 时，仍然**接受**改写一致 verdict 的仲裁记录；
- `apply-adjudications` 对同样的操作却会拒绝。

同一种仲裁记录，在不同入口得到不同结论。

修复前复现（旧 HEAD `a162190`，合成数据）：REJECT+REJECT→PASS、PASS+PASS→REJECT、FIX+FIX→PASS 三种情况，在 dev/candidate 和 dev/rejected 下，构造、JSON 加载、CLI `check` 全部接受，只有 `apply_adjudications` 拒绝；accepted/test 下四个入口都拒绝。

### 12.2 不变量

两类性质不同的约束分开实现：

- **A. 记录一致性**（`annotation_integrity_errors(annotations, adjudication)`），适用于**所有** split/status：
  1. 同一标注者只能有一条标注（与 `merge_annotations` 的现有规定一致）；
  2. 仲裁记录必须有它所仲裁的标注；
  3. 仲裁者不能是该题的标注者；
  4. 标注者 verdict 一致时，仲裁必须沿用该 verdict；只有 verdict 本身存在分歧时，独立仲裁者才能决定 verdict。
- **B. 晋升约束**（`promotion_errors(item)`），只在条目声明 accepted 或放入 test 时检查：
  - 非独立来源不能进入 test，test 必须是 accepted；
  - 需要两名不同标注者；
  - 有分歧必须经仲裁逐项决定；
  - 最终 verdict 不能是 REJECT；
  - 最终标签必须等于共识值或仲裁值。
- `item_rule_errors(item)` = A + B。`BenchmarkItem` 的校验器调用它，因此构造、`load_items`、CLI `check`、`items_to_jsonl` 写出都走这条路径。`apply_adjudications` 在修改条目之前，先对拟写入的仲裁记录调用 A，再整体重新校验。`merge_annotations` 现在也会重新校验合并结果。`splits._test_eligible` 改用 A + B，因为 `model_copy` 会跳过校验器。
- 不强制未完成标注的候选满足 accepted 的要求：无标注、单人标注、有分歧但尚未仲裁的 candidate 照常可以保存。一致 REJECT 的题可以作为被拒绝的候选保存，但不能晋级，也不能被仲裁改成 PASS。
- 不在本轮范围内、也没有改动的：verdict 以外字段的仲裁规则，仍按原有晋升约束检查（有分歧的字段必须由仲裁决定，最终标签等于共识值或仲裁值）。

### 12.3 验证

- 新增 `backend/tests/unit/test_benchmark_adjudication_integrity.py`，共 350 个参数化用例：
  - 合法的 split/status 组合共 7 种：train、dev 各配 candidate、accepted、rejected，加上 test/accepted；
  - 标注组合：REJECT+REJECT、PASS+PASS、FIX+FIX、PASS+REJECT；
  - 其他字段：一致、答案要点分歧、证据分歧；
  - 仲裁：无、合法、改写一致 verdict、非独立仲裁者；
  - 入口：schema 构造、`load_items`、CLI `check`、`apply_adjudications`、CLI `apply-adjudications`。
  - 断言：各入口给出的 A 类结论相同，且与直接调用 `annotation_integrity_errors` 一致；不声明晋升的条目只要记录自洽就一律接受；工作流被拒绝时不生成输出文件。
  - 另外覆盖：重复标注者、无标注的仲裁记录、`merge_annotations` 拒绝重复标注、`_test_eligible` 识别被 `model_copy` 伪造的仲裁记录。已跟踪的 candidate_v1_1 和 legacy_phase_j 数据仍能加载，重新序列化逐字节相同，哈希与 manifest 一致。
- 修复前，旧代码上这组测试有 156 个失败。旧代码没有 `annotation_integrity_errors`，运行时用返回空列表的桩代替；关键证据仍是 §12.1 的复现表。
- 修复后，本分支全量测试：1405 passed / 10 skipped / 6 xfailed。
- 已有测试只改了一处：`apply_adjudications` 拒绝非独立仲裁者时，报错文字统一为 schema 的 `the adjudicator must not be one of the item's annotators`，拒绝行为不变。
- B6-07-R 的授权机制没有改动。

### 12.4 独立审查后的补充

本轮最后由一个独立审查子 Agent 逐一检查直接调用路径。它没有发现各入口结论不一致的情况，但指出两处缺口，已修复：

- **标注者 ID 逐字节比较。** `"alice"` 与 `"alice "`、`"Alice"`、全角写法会被当成两名独立标注者，一个人就能满足晋升所需的“两名独立标注者”；仲裁者 ID 写成标注者 ID 的变体，也能通过独立性检查。
  - 现在所有身份比较都经过 `annotator_key()`：NFKC 规范化、合并空白、大小写折叠。覆盖重复标注者、仲裁者独立性、晋升所需的不同标注者数，以及 `annotation_packet`、`merge_annotations`、`adjudication_packet` 中的检查。
  - 存储的 ID 保持原样。现有数据没有标注记录，不受影响。
- **`run_checks()` 不重新检查标注规则。** 构造后被直接改写属性、或用 `model_construct` 生成的条目，会以 `passed=True` 通过。CLI `check` 和写出路径本来就会重新校验，这只影响直接的 Python 调用。
  - 现在 `run_checks()` 对每个条目调用 `item_rule_errors()`，问题记为 `annotation_rules` 错误。

新增测试 7 个：5 种 ID 写法在构造、JSON 加载、CLI `check`、`merge_annotations`、`adjudication_packet`、`apply_adjudications` 中都被识别为同一人；不同的人仍然不同；`run_checks` 能发现被改写或 `model_construct` 生成的问题条目。

## 13. 第七轮：批量操作的完整性后置条件

### 13.1 问题（在 `354053c` 上复现，合成条目）

`apply_adjudications()` 只对实际应用了裁决的条目调用 `revalidated()`，最后把 `by_id` 中的全部条目原样返回。构造后被改坏的条目（追加重复标注者、改写一致判定、`model_construct` 绕过）会在以下两种情况下原样返回，且未经任何校验：

- 空仲裁包；
- 任务未填写 verdict。

另外，`apply_consensus()` 对非法输入抛出的是 pydantic 的 `ValidationError`，而不是 `AnnotationError`。三个批量操作都没有拒绝重复的 item id。复现脚本只用合成条目：在旧代码上返回 1 个仍有规则错误的条目，修复后全部拒绝。

### 13.2 契约

`merge_annotations`、`apply_adjudications`、`apply_consensus` 共用同一契约，由 `_checked_inputs` 和 `_checked_outputs` 实现。两者都只调用已有的 `revalidated()`，即 schema 校验加统一的完整性规则，没有另建一套验证逻辑。

- **前置条件**：每个输入条目在处理前都重新校验，且 item id 不能重复。只要有一个非法输入，整批拒绝（`AnnotationError`），不会产生部分结果。
- **后置条件**：每个返回条目都经过 `revalidated()`，无论是否被修改。返回集合的 id 和顺序与输入一致。
- **不修改输入**：操作只在 `revalidated()` 返回的新副本上进行，调用成功或失败都不会改动输入对象。

其他批量操作的情况见 §13.4。（本节初稿曾写“其他批量操作已满足同一后置条件”，独立审查证明这一说法不成立，已更正。）

### 13.3 验证

新增 `backend/tests/unit/test_benchmark_batch_contract.py`，共 59 个用例，每个用例都检查整个返回集合：

- 7 种操作情形：空仲裁包、未填写 verdict 的任务、一个真实裁决、无 packet 的合并、未填写的合并、一条新判定、consensus；
- 6 种非法条目：构造后追加标注、重复标注者 id 变体、构造后改写一致判定、改写标注 verdict、`model_construct` 绕过、裁决人即标注者。每种都与无关的合法条目混在一起；
- 重复 item id；
- 合法未完成候选；
- 正常裁决路径；
- 合法决定与非法决定混在同一个包里时，不产生部分结果；
- 输入在调用前后逐字段相同。

在 `354053c` 的 `annotation.py` 上，有 31 个用例失败（24 个非法批次，7 个重复 id）；修复后全部通过。

### 13.4 独立审查后的补充（第七轮内）

独立审查子 Agent 针对本节契约给出的反例，以及本轮的处理：

| 发现 | 旧行为（`5f55123`） | 修复 |
|---|---|---|
| 畸形 packet（`None`、`tasks` 不是列表、task 或 judgement/decision 不是对象、缺少 `item_id`）和 `None` 输入 | 抛出原始的 `AttributeError` 或 `TypeError` | 处理任何条目之前，先由 `_filled_tasks` 检查整个 packet 的结构，问题一律报 `AnnotationError`；输入不是条目序列时也报 `AnnotationError` |
| 标注者 id 中夹带不可见字符（零宽空格、零宽连接符、软连字符、BOM） | 被当作另一个人，可以冒充第二名独立标注者或独立裁决人 | `annotator_key` 先做 NFKC，再去掉 Unicode Cf 类字符 |
| 空白 id（`"   "`、全角空格、零宽空格）和非字符串 id | `merge_annotations` 和 `apply_adjudications` 接受，非字符串 id 被 `str()` 转换后存入 | schema 规定 `annotator_id` 和 `adjudicator_id` 经 `annotator_key` 规范化后不能为空；packet 中的 id 必须是字符串 |
| `redact_spans`、`hydrate_spans`、`assign_splits`、`assign_temporal_splits` | 不检查输入，不拒绝重复 id；`redact_spans` 会原样返回输入对象；非法条目抛出原始的 pydantic 错误 | 契约提升到 `app.benchmark.schema.checked_batch` / `checked_results`（报 `BatchError`，`AnnotationError` 是它的子类），这四个操作全部改用它。`assign_temporal_splits` 的结果会剔除被排除的条目，所以只共享前置条件，返回的每个条目仍经过重新校验 |

能力边界：只比较规范化后的可见字符，没有引入同形字表。西里尔字母 `а`、带组合重音的 `á` 与拉丁字母 `a` 视为不同的 id，测试中写明了这一点。重新校验沿用 pydantic 的宽松模式，例如构造后把布尔字段赋值为字符串 `"no"`，会被转换而不是被拒绝。这是现有 schema 规则本身的行为，本轮没有改动。

新增用例：

- 其他 4 个批量操作的契约；
- 9 种畸形 packet；
- 6 种不可见字符或兼容字符变体；
- 可见字符不同的 id 视为不同；
- 7 种空白或非字符串 id。

测试文件共 86 个用例。全部 benchmark 测试仍然通过，真实数据文件仍能通过重新校验。

## 14. 第八轮：外部 packet 字段类型

`merge_annotations` 和 `apply_adjudications` 在载入记录前共用外部字段检查。布尔标签只接受 JSON 布尔值，列表标签只接受数组及对应类型的元素，证据 span 对象中的偏移必须是整数。值为 `0`、`false` 或 `{}` 的答题要点、证据列表和现象字段会触发 `AnnotationError`。CLI 与直接调用使用同一检查，失败时保留输入且不写出部分批次。

生成器用 `null` 表示尚未填写的标签。省略可选字段或保留这个占位值都允许，填了 verdict 的标注仍需布尔型 `should_refuse`，裁决仍需字符串理由。历史记录的模型、序列化方式和已跟踪的数据保持原样。

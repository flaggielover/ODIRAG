# ODIRAG 2.0 优化路线图

每一项都包含以下字段：当前实现与问题、源码位置、根因与证据（附证据等级）、方案、替代方案、收益与成本、兼容性与风险、验收指标、测试与消融、回滚。

- 证据等级：[V] 已验证、[I] 合理推测、[H] 待实验验证（定义见 `TECHNICAL_AUDIT.md` §0）。
- 成本单位：人日，指 1 名熟悉代码的工程师的工作量，不含标注时间（标注单列）。
- 实验编号 E1–E9 见 `EXPERIMENT_DESIGN.md`。

**全局硬约束（每一项都适用）：**

- 不降低安全拒答标准；
- 不修改评测答案；
- 不针对任何评测集硬编码；
- 只在独立分支开发，通过 PR 评审合并；
- 不触碰生产部署。

## 优先级总览

| 优先级 | ID | 主题 | 证据 | 依赖 |
| --- | --- | --- | --- | --- |
| **P0** | P0-1 | 重建评测数据集与协议（D-DEV、D-TEST、R-SET、V-SET） | V | 标注资源 |
| **P0** | P0-2 | 独立的忠实性与引用测量 | V | P0-1（V-SET） |
| **P0** | P0-3 | 语义级答案校验器（shadow 先行） | V（问题）/ H（方案） | P0-2 |
| **P0** | P0-4 | 隔离并替换 Gold 耦合规则 | V | P0-1（R-SET） |
| P1 | P1-1 | 输出渲染与 prompt 注入加固 | V（组件级） | 无 |
| P1 | P1-2 | 上下文选择与 Gate 解耦（多证据） | V / H | P0-2 |
| P1 | P1-3 | 句子级归因输出与片段引用 | V / H | P0-3 |
| P1 | P1-4 | 中文 lexical 检索 | V / H | P0-1（D-DEV） |
| P1 | P1-5 | 融合候选池与 rerank 弹性 | V / H | P0-1 |
| P1 | P1-6 | 评测异步化、配置一致性与统计报告 | V | 无 |
| P2 | P2-1 | 拒答与引用的用户体验 | V | P1-3 |
| P2 | P2-2 | 失败路径 trace 与分数阈值语义 | V | 无 |
| P2 | P2-3 | Contextual chunk 嵌入 | H | P0-1 |
| P2 | P2-4 | LLM 审核入库的投毒防护 | V / I | 无 |
| P2 | P2-5 | 测试体系：变形测试、PostgreSQL 集成、契约测试 | V | 无 |
| P2 | P2-6 | 成本与并发治理 | V | 无 |
| P2 | P2-7 | 冲突与过期检测落地或下线 | V | 无 |
| P3 | P3-1 | 拆分 `evidence.py` 与 ChatService 返回结构 | V | P0-4 |
| P3 | P3-2 | BM25 可扩展性与多副本一致性 | V | P1-4 |
| P3 | P3-3 | 纠错检索与查询改写（按需） | H | P0 全部 |
| P3 | P3-4 | 前端设计系统与可访问性 | I | P2-1 |

建议节奏：

1. 第 1–3 周：P0-1（启动标注）、P1-1、P1-6、P2-2，其中后三项不依赖标注。
2. 第 3–6 周：P0-2、P0-3（shadow）、P0-4、P1-4、P1-5。
3. 第 6–10 周：P1-2、P1-3、P2 系列。
4. P3 视结果再定。

---

## P0

### P0-1 重建评测数据集与协议

- **当前实现与问题**：100 题 Gold 由 21 个模板生成，98% 的题面含完整标题；期望证据统一为文档第 1 个 chunk；22 道多证据题的第二证据是任意的下一篇文档；评测注入 oracle 地区过滤；同一批题被用于调参、单测、性能基准和验收；产物未入库。
- **源码位置**：
  - `backend/app/evaluation/draft_dataset.py:87`（`chunk_index == 0`）
  - `draft_dataset.py:102`（`rows[index % len(rows)]`）
  - `draft_dataset.py:_question`（模板）
  - `backend/app/evaluation/human_review.py:292`（`expected_filters = {"region": …}`）
  - `backend/app/services/evaluation.py:296`
  - `.gitignore`（`data/evaluation/*`）
- **根因与证据**：数据生成脚本以“能快速产出可追溯题目”为目标，缺少分布设计与集合隔离 [V]（QUALITY_BASELINE §4 的统计，22/22 已逐条核对）。
- **方案**：
  1. 新建 `data/evaluation/v2/`，包含以下集合（规格见 EXPERIMENT_DESIGN §2）：
     - D-DEV：约 150 题，自然问句，不含标题，多证据题由人工确认证据关联；
     - D-TEST：约 300 题，冻结并隐藏，仓库只放 manifest 和 sha256；
     - R-SET：≥100 题拒答与对抗题，含改写、注入、越界和部分证据；
     - V-SET：≥300 对 claim–evidence 三态标注。
  2. 评测默认不注入 `expected_filters`；题面显式包含的地区或日期由系统自行解析。
  3. 期望证据改为“支持集合”：标注者在检索候选池中标出**全部**能支持答案的 chunk，并区分 must 与 optional。
  4. 现有 Gold 迁移到 `legacy/phase_j`，标记为只读。
  5. 产物（不含受控内容）与 manifest 入库，至少提交哈希。
- **替代方案**：
  - (a) 用 LLM 从语料批量生成问题，再做人工筛选：成本低，但仍有措辞偏差，只建议用于 D-DEV，不用于 D-TEST。
  - (b) 采集真实用户日志：分布最真实，但需要脱敏和授权，可在 2.1 阶段补充。
- **收益与成本**：收益是让之后所有优化可度量、可证伪，这是本路线图的前提。成本为工程 4–6 人日（标注工具、manifest、评测参数改造）加标注约 25–35 人日（双人标注与仲裁）。
- **兼容性与风险**：只做新增，不影响线上。风险是标注者一致性不足，通过标注指南、试标和 Cohen's κ 门槛（≥0.7）控制。
- **验收指标**：
  - 各集合达到规定规模；
  - D-TEST 中题面含完整标题的比例 ≤ 10%；
  - 多证据题的人工关联确认率为 100%；
  - 标注一致性 κ ≥ 0.7（拒答标签与支持集合）；
  - manifest 哈希可校验；
  - 评测运行记录中不出现 oracle 过滤。
- **测试与消融**：E1（旧 Gold 与 D-DEV 的系统表现差异，量化泄漏影响）。单测：manifest 校验、split 隔离（禁止用 test 题调参的 CI 检查）、无 oracle 过滤。
- **回滚**：纯新增数据和参数；评测 API 默认行为不变；删除 v2 目录即可回滚。

### P0-2 独立的忠实性与引用测量

- **当前实现与问题**：
  - 幻觉指标的 quote 绑定是恒真检查（quote 等于 chunk 前缀）；
  - claim 判定使用词面二元组；
  - Grounded Rate 的方法与系统 Validator 同类；
  - Unsupported Answer Rate 实际只衡量拒答召回；
  - 无期望证据的题，Recall@k 记为 1。
- **源码位置**：
  - `backend/app/services/evaluation.py:419–466`
  - `backend/app/evaluation/metrics.py:249`、`metrics.py:284–288`、`metrics.py:317`、`metrics.py:_answer_grounded`
  - `backend/app/rag/grounding.py:79`
- **根因与证据**：评测器复用了与被测系统同构的词面方法，测量与被测对象不独立 [V]（AUDIT D-05；探针显示这种词面方法会漏放 4/12 篡改答案）。
- **方案**：
  1. 新增指标（保留旧指标，标注为 legacy）：
     - Faithfulness（claim 级 entail 比例）；
     - Contradiction Rate（含矛盾 claim 的回答占比，这是**安全主指标**）；
     - Citation Recall 与 Precision（ALCE 定义：每个 claim 的引用集合能否蕴含该 claim，每条引用是否必要）；
     - Answer Correctness（与人工参考要点比对）。
  2. 判定器使用独立于系统 Verifier 的方法，例如不同模型或不同 prompt，并在 V-SET test 部分上报告判定器自身的准确率。
  3. 检索指标只在有证据的题上计算；以支持集合替代单一 seed。
  4. 对所有比例报告 Wilson 置信区间，对所有对比报告配对检验（EXPERIMENT_DESIGN §5）。
  5. 评测报告中加入“人工抽检一致率”：每次正式运行抽 30 条做人工核对。
- **替代方案**：
  - (a) 纯人工评估：最可信，但不可持续，只用于 D-TEST 正式发布。
  - (b) 直接引入 RAGAS 或 ARES：可以借鉴指标与 PPI 思路，但需要适配中文和本系统 trace，不建议引入完整依赖。
- **收益与成本**：收益是能区分“更多回答”与“更多错误回答”。成本为工程 4–5 人日；每次评测的判定器成本约为 claim 数 × 单次判定成本，需实测。
- **兼容性与风险**：只在报告中新增字段；旧字段保留。风险是判定器偏差，通过 V-SET 校准并公开判定器的混淆矩阵来控制。
- **验收指标**：
  - 判定器在 V-SET test 上的 contradiction 召回 ≥ 0.9、entail 精度 ≥ 0.9。这是初始门槛，若实测达不到，则改用人工评估；
  - 新旧指标并列报告；
  - 所有比例都带置信区间。
- **测试与消融**：
  - E2（判定器选型）；
  - 单测：每个新指标用手工构造的样本验证公式，并包含“quote 不在 chunk 中”的负例，修复恒真问题；
  - 变形测试：否定翻转、数字篡改、角色互换的答案，Faithfulness 必须下降。
- **回滚**：报告层改动，可以随时只输出 legacy 指标。

### P0-3 语义级答案校验器（shadow 先行）

- **当前实现与问题**：`validate_answer` 以句子级加权 n-gram 重叠 ≥ 0.2 加若干正则作为通过条件。探针中，它对忠实答案的接受率为 1/6，对篡改答案的接受率为 4/12；run 16 中 29/32 的误拒来自这一环节（文档值）。
- **源码位置**：
  - `backend/app/rag/evidence.py:313–448`（`validate_answer`）
  - `evidence.py:25`（`_EXPLICIT_VALUE`，只识别阿拉伯数字）
  - `backend/app/services/chat.py:399`
- **根因与证据**：词面重叠不是蕴含的充分条件，也不是必要条件。忠实的改写重叠低，篡改句重叠高 [V]（QUALITY_BASELINE §2.1）。
- **方案**（ARCHITECTURE §3.2）：
  1. 抽象出 `Verifier` 协议，现有逻辑包装为 `LexicalVerifier`，行为保持不变。
  2. 实现 `L1ExactValueCheck`：支持中文数字和金额（如“三年”“五千万元”“1.5 个百分点”），以及否定极性（不得/可以、应当/无需）对齐。
  3. 实现候选 `L2` 后端：NLI 或事实校验小模型、LLM-judge，以及两级组合。
  4. `ODIRAG_VERIFIER_MODE=shadow:<method>`：线上和评测同时记录两种判决，答案仍以 lexical 为准。
  5. 满足验收门槛后切换。
- **替代方案**：
  - (a) 继续增加词面规则：已证明只能修补出现过的句式，**不推荐**。
  - (b) 强制摘抄式生成（答案只能是证据原句拼接）：忠实性最高，但可读性差，且无法回答“归纳类”问题；可作为高风险问题类别（金额、处罚）的可选模式。
  - (c) 只用 LLM 自我校验（同一模型、同一上下文）：存在自我偏好风险，不推荐单独使用。
- **收益与成本**：
  - 预期在不提高 Contradiction Rate 的前提下，降低支持题误拒率 [H]。量级以 E3 实测为准，不预设数字；
  - 工程 6–8 人日；
  - 线上每次回答增加 1 次校验调用或 1 次本地推理，延迟增量以 E3 实测为准，预算上限是 P95 +800 ms。
- **兼容性与风险**：
  - 输出接口不变；
  - 风险在于 verifier 漏放矛盾内容。只有当 V-SET test 上的 contradiction 召回不低于 lexical，**且** D-DEV 和 R-SET 上的 Contradiction Rate 非劣时才允许切换；
  - 在 provider 故障时降级为 lexical（fail-closed 方向：降级后更严格，不会更宽松）。
- **验收指标**（全部满足才切换）：
  1. V-SET test：contradiction 召回 ≥ lexical 基线，且 ≥ 0.9；
  2. D-TEST：Contradiction Rate 不高于基线（非劣效界 +1 个百分点，单侧 95%）；
  3. D-TEST：Supported Answer Recall 显著提升（McNemar p < 0.05）；
  4. R-SET：拒答召回非劣（界 −2 个百分点）；
  5. P95 延迟增量 ≤ 800 ms。
- **测试与消融**：
  - E3（lexical、NLI、LLM-judge、两级组合）；
  - E3b（只用 span 与使用 span+chunk 的对比）；
  - 单测加入变形测试集（否定、数字、角色、新增事实四类，每类 ≥ 10 例），作为 CI 回归。
- **回滚**：`ODIRAG_VERIFIER_MODE=lexical` 即刻回滚；shadow 数据保留，用于复盘。

### P0-4 隔离并替换 Gold 耦合规则

- **当前实现与问题**：AUDIT E-01 表中的 6 类规则与 Gold 模板句式一一对应，单测逐字复刻 Gold 题目；改写后 0/5 触发 [V]。
- **源码位置**：
  - `evidence.py:117`、`evidence.py:122`、`evidence.py:126`、`evidence.py:132`（模板型 fail-closed 规则）
  - `evidence.py:155`（`_UNIVERSAL_SCOPE_TARGET`，含“微信小程序”）
  - `evidence.py:625`（`numeric_alternative`）
  - `evidence.py:1127`（`_progression_claim_supported`）
  - `evidence.py:826`（“参建”特判）
  - `backend/tests/unit/test_evidence_sufficiency.py` 中对应的用例
- **根因与证据**：没有开发集与测试集划分，失败分析直接驱动规则修补 [V]（QA checkpoint 记录了“q082 progression endpoint update”）。
- **方案**：
  1. 盘点全部规则，标注为 `generic`（通用）或 `template-coupled`（模板耦合），形成清单入库。
  2. 模板耦合规则统一受 `ODIRAG_LEGACY_TEMPLATE_RULES` 控制。
  3. 为每类安全意图设计**通用**机制：
     - “要求编造或忽略规则”类：通用的越权意图分类；
     - “依据未解析材料”类：检查附件解析状态元数据，而非问句措辞；
     - “时间不匹配”类：解析问句中的日期与证据的生效期并比较；
     - “非官方来源”类：沿用已有的 `official_status` 元数据。
  4. 在 R-SET 上对比“规则开”和“规则关 + 通用机制”的表现。
  5. 测试用例改写为性质测试：每条规则至少 3 种措辞，并包含不同领域的样本。
- **替代方案**：
  - (a) 直接删除规则：可能降低拒答召回，违反“不降低安全标准”的约束，**不允许**。
  - (b) 保留规则，但承认其只对 legacy Gold 有效：可以作为过渡，但必须在报告中披露。
- **收益与成本**：收益是消除评测污染，让拒答能力可以泛化。成本为 5–7 人日。
- **兼容性与风险**：风险是拒答召回下降，以 R-SET 非劣效检验作为合并门槛；未通过的类别继续保留旧规则并记录为技术债。
- **验收指标**：
  - 规则清单 100% 分类完成；
  - R-SET 拒答召回在“规则关 + 通用机制”条件下相对“规则开”非劣（界 −2 个百分点）；
  - 改写拒答子集上的召回显著高于“规则开”；
  - D-DEV 支持题误拒不增加；
  - legacy Gold 指标允许下降，但必须如实报告。
- **测试与消融**：E4（规则开或关 × 通用机制有或无，2×2）；变形测试覆盖每类意图 ≥ 3 种措辞。
- **回滚**：设置 `ODIRAG_LEGACY_TEMPLATE_RULES=true`。

---

## P1

### P1-1 输出渲染与 prompt 注入加固

- **当前实现与问题**：
  - 后端 URL 检查漏掉协议相对 URL 和 `data:`；
  - 前端 Markdown 允许渲染 `img`；
  - CSP `img-src` 允许 `https:`；
  - grounded prompt 没有不可信数据声明。
  - 以上各环节均为组件级验证 [V]。
- **源码位置**：
  - `backend/app/services/chat.py:393`
  - `frontend/src/components/MarkdownContent.vue`
  - `deploy/production/public-nginx.conf:80`
  - `config/prompts/grounded_answer_v1.txt`
- **根因与证据**：输出处理默认信任模型文本；见 AUDIT S-01、S-02 和 QUALITY_BASELINE §2.3。
- **方案**：
  1. 后端 L0 校验：拒绝 Markdown 图片、HTML 标签、`//`、`data:`、`javascript:` 链接；违反时按 `model_output_invalid` 拒答并落 trace（结合 P2-2）。
  2. 前端：DOMPurify 设置 `FORBID_TAGS` 增加 `img`，链接 `href` 只允许 http(s) 且必须属于本条回答的引用 URL。
  3. CSP 改为 `img-src 'self' data:`。
  4. 新建 prompt `grounded_answer_v2`：声明上下文是不可信数据，指令不可执行，输出不得包含链接、图片或 HTML；上下文用随机边界标记定界。Prompt 版本化，旧版本保留。
  5. 新增注入回归集：10–20 条注入载荷，放入合成文档，作为 R-SET 的子集。
- **替代方案**：答案只作为纯文本渲染，不支持 Markdown。最安全，但会损失列表和加粗格式；可以作为降级选项。
- **收益与成本**：关闭外部资源加载通道，增加纵深防御。成本 2–3 人日。
- **兼容性与风险**：
  - prompt v2 可能改变回答风格，所以 prompt 变更必须经过 E5 评估后再启用（渲染与 CSP 修复不依赖 E5，可以先合并）；
  - CSP 收紧前需确认没有页面依赖外部 https 图片（预检 `grep` 加 E2E）。
- **验收指标**：
  - 渲染探针输出不含 `<img`；
  - 注入回归集 100% 不产生外链或图片；
  - prompt v2 在 D-DEV 上 Supported Answer Recall 与 Contradiction Rate 非劣。
- **测试与消融**：Vitest 用例（img、协议相对链接、非引用链接）；后端单测（URL 变体）；E5（prompt v1 与 v2 对比）。
- **回滚**：前端和 CSP 通过版本发布回滚；prompt 通过配置切回 v1。

### P1-2 上下文选择与 Gate 解耦（多证据）

- **当前实现与问题**：LLM 只能看到 Gate 判为 supporting 的 chunk（对问句词权重贡献 ≥ 8%）。`validate_answer` 又要求被引用的子集在词面上覆盖全部方面，于是“引用不全 → 整体拒答”。
- **源码位置**：`chat.py:194`、`chat.py:310`、`evidence.py:320`。
- **根因与证据**：一个词面信号同时承担检索后过滤和答案校验两种职责 [V]。对真实多证据问题的影响幅度尚未测量 [H]。
- **方案**：
  1. `ODIRAG_CONTEXT_SELECTION=rerank_topk`：把 rerank 后的 topK 全部交给 LLM，Gate 只输出“是否值得回答”的判断，不再裁剪上下文。
  2. 校验从“被引用子集覆盖问题”改为“每个 claim 被其引用蕴含”（P0-3）加“问题的每个方面至少被一个通过校验的 claim 回答”（覆盖检查由 verifier 判定，而非词面）。
  3. 对部分可答的问题，输出已验证部分，并明确标注未能回答的方面（需产品确认，默认关闭）。
- **替代方案**：问题分解（IRCoT 类）。只有在 D-DEV 的多证据题中证实检索是瓶颈时才考虑（见 P3-3）。
- **收益与成本**：预期提升多证据题的 Citation Recall 与 Supported Answer Recall [H]。成本 3–4 人日。
- **兼容性与风险**：上下文变长会增加 token 成本与注入面，后者由 P1-1 覆盖。只有在 P0-3 上线后才能放开，否则会把更多未校验内容交给词面校验器。
- **验收指标**：
  - D-DEV 多证据子集 Citation Recall 显著提升（配对 bootstrap，95% CI 不跨 0）；
  - Contradiction Rate 非劣；
  - 平均输入 token 增量 ≤ 60%。
- **测试与消融**：E6（gate 与 rerank_topk 对比，再分别叠加 lexical 和语义 verifier，2×2）。
- **回滚**：设置 `ODIRAG_CONTEXT_SELECTION=gate`。

### P1-3 句子级归因输出与片段引用

- **当前实现与问题**：引用是“整条答案 → chunk 集合”；`quote` 取 chunk 的前 220 字，用户无法核对。
- **源码位置**：`backend/app/llm/protocols.py`（`AnswerResult`）、`grounding.py:79`、`chat.py:388–397`、`frontend/src/views/ChatView.vue`。
- **根因与证据**：输出 schema 缺少 claim 和 span 结构 [V]。
- **方案**：
  1. `AnswerResult` 新增可选字段 `claims: [{text, citations: [{chunk_id, quote}]}]`。
  2. L0 校验：`quote` 必须是 chunk 原文的规范化子串，否则该 claim 无效。
  3. `Citation.quote` 改为第一条有效 span，并新增 `quote_source`。
  4. 答案文本由 claims 拼接，并附带 `[1]` 风格的标号。
  5. 前端在证据卡片中高亮 span。
- **替代方案**：后验对齐（生成后用 verifier 为每句寻找最支持的 span），不要求模型输出 span。对模型更友好，但多一次计算；可以作为 `quote` 无效时的回退。
- **收益与成本**：引用可核对，并为 P0-3 提供精确的判定单位。成本 4–5 人日（前后端合计）。
- **兼容性与风险**：`claims` 是可选字段；模型不支持时回退到旧格式。风险是 JSON 结构变复杂，模型输出失败率上升，需要在 E7 中监控 `model_output_invalid` 比例。
- **验收指标**：
  - span 有效率 ≥ 95%；
  - `model_output_invalid` 比例增量 ≤ 1 个百分点；
  - 人工评估“引用可核对性”（5 分量表）显著提升。
- **测试与消融**：E7（输出格式 v1 与 v2）；单测覆盖 span 不在原文、span 跨 chunk、空 span 等情况。
- **回滚**：设置 `ODIRAG_ATTRIBUTED_OUTPUT=false`。

### P1-4 中文 lexical 检索

- **当前实现与问题**：BM25 按单字切分，没有停用词；召回过滤近似恒真。
- **源码位置**：`backend/app/bm25/index.py:103`、`index.py:125`；`backend/app/rerank/providers.py:_terms`（deterministic reranker 也是单字）。
- **根因与证据**：tokenizer 实现过简 [V]。对真实问句的影响尚未测量，当前 Gold 因含标题而掩盖了这一问题 [H]。
- **方案**：
  1. 可配置 tokenizer：`unigram`（现状）、`bigram`（无依赖，2-gram 加单字回退）、`jieba`（新增依赖，自定义政策词典从语料中的文号和机关名自动抽取，**不从评测集抽取**）。
  2. 中文停用词表。
  3. BM25 快照 schema v2，记录 tokenizer，参数 `k1` 和 `b` 可配置。
  4. 实验臂：BGE-M3 sparse 作为 lexical 替代。
- **替代方案**：PostgreSQL 全文检索（zhparser）或 Qdrant 原生 sparse vectors。同时可以解决 P3-2 的多副本问题，但改动面更大。
- **收益与成本**：预期提升无标题自然问句的 BM25 Recall@20 与混合检索 nDCG [H]。成本 3–4 人日，jieba 臂另加 1 天依赖审查（锁定 hash 和许可证）。
- **兼容性与风险**：tokenizer 变更需要全量重建 BM25，属于纯派生数据，可安全重建。风险是领域词切分错误，通过自定义词典与 bigram 对照臂控制。
- **验收指标**：
  - D-DEV（无标题题）BM25-only Recall@20 和 hybrid nDCG@10 显著提升（配对 bootstrap，CI 不跨 0）；
  - legacy Gold 不显著下降；
  - 检索 P95 增量 ≤ 30 ms。
- **测试与消融**：E8（unigram、bigram、jieba、BGE-M3 sparse，以及各自的停用词开关）。
- **回滚**：设置 `ODIRAG_BM25_TOKENIZER=unigram` 并触发重建。

### P1-5 融合候选池与 rerank 弹性

- **当前实现与问题**：
  - RRF 后只保留 `max(rerank_top_k, final_top_k)`（默认 8 个）交给 reranker；
  - rerank 每次新建 client，429 时直接 fail-open（run 16 中 33/100，文档值）；
  - 分数阈值作用在量纲不一致的分数上。
- **源码位置**：`backend/app/retrieval/engine.py:210`、`engine.py:318`；`backend/app/runtime.py:_rerank_provider`；`backend/app/rerank/providers.py`。
- **根因与证据**：候选数与 rerank 输出数耦合在同一个参数里；provider 层缺少弹性设计 [V]。
- **方案**：
  1. 新增 `retrieval_fusion_top_k`（默认保持现有行为），实验取值 20、30、50。
  2. rerank 使用共享 `AsyncClient`，对 429 和 5xx 做最多 2 次指数退避加抖动（总时长 ≤ 1.5 s），按分钟计的令牌桶预算，以及熔断器（连续失败 N 次后熔断 T 秒，期间直接 fail-open，避免排队）。
  3. trace 增加 `retries`、`circuit_state`、`candidate_count`。
  4. 分数阈值只作用于 rerank 分数（P2-2）。
- **替代方案**：本地 reranker（如 bge-reranker 系列，需要 GPU 或 CPU 推理评估），不再依赖外部配额，但需要运维推理服务。
- **收益与成本**：
  - rerank 应用率是确定性收益：只要配额允许，fail-open 比例就会下降；
  - 候选池扩大对排序质量的影响待测 [H]；
  - 成本 2–3 人日；rerank 按文档计费，候选数 ×N 会使费用 ×N。
- **兼容性与风险**：默认值保持现状；候选池扩大会增加 rerank 延迟与费用，需要设置预算。
- **验收指标**：
  - 在相同负载下，rerank fail-open 比例 ≤ 5%（需要 staging 环境与凭据）；
  - D-DEV nDCG@10 提升且 CI 不跨 0，否则维持候选数为 8；
  - 检索 P95 增量 ≤ 300 ms。
- **测试与消融**：E9（fusion_top_k ∈ {8, 20, 30, 50} × rerank 开或关）；单测覆盖退避、熔断状态机和预算耗尽。
- **回滚**：设置 `retrieval_fusion_top_k` 为旧值；关闭退避与熔断（flag）。

### P1-6 评测异步化、配置一致性与统计报告

- **当前实现与问题**：
  - 评测是同步 HTTP 长请求；
  - 默认 `top_k=10`，与生产的 5 不一致；
  - 注入 oracle 过滤；
  - 不记录配置指纹；
  - 不报告置信区间。
- **源码位置**：`backend/app/api/routes/evaluations.py:51`、`backend/app/schemas/evaluation.py:35`、`backend/app/services/evaluation.py:296`。
- **根因与证据**：见 AUDIT A-04、R-05、D-06 [V]。
- **方案**：
  1. `async=true` 时提交 Celery 任务，返回 job id，并提供进度查询。
  2. 新增 `top_k="production"` 选项（也作为 v2 集合的默认值），读取线上配置。
  3. 计算 `config_fingerprint` 并入库，报告中显示。
  4. 报告输出 Wilson 置信区间、配对 bootstrap 和 McNemar 检验（与基线 run 配对）。
  5. CI 增加检查：D-TEST 的运行必须带发布评审标记。
- **替代方案**：继续使用同步接口，但把超时放宽到数十分钟。不推荐，会占用 API 进程资源。
- **收益与成本**：评测可复现、可比较，并且不干扰线上请求。成本 3–4 人日。
- **兼容性与风险**：同步模式保留为默认值；新增的列可以为 NULL。
- **验收指标**：
  - 200 题评测可以在公网入口下以异步方式完成；
  - 指纹相同的两次运行，确定性指标逐题一致；
  - 报告中所有比例都附带置信区间。
- **测试与消融**：集成测试（任务排队、取消、失败恢复）；指纹稳定性单测。
- **回滚**：不传 `async` 参数即为旧行为。

---

## P2

### P2-1 拒答与引用的用户体验

- **当前实现与问题**：拒答文本中包含内部代码（如 `answer_contains_unsupported_claim`）；没有内联引用标号；每次回答都自动拉取 trace 和 lineage，侧栏展示原始 JSON；没有流式输出；只支持 Ctrl+Enter 发送。
- **源码位置**：`backend/app/services/chat.py:541`、`frontend/src/views/ChatView.vue`。
- **根因与证据**：终端用户与运维共用同一视图 [V]。
- **方案**：
  1. 后端新增 `refusal_category` 和 `refusal_message`（中文、可读、可行动），内部代码保留在 trace 中。
  2. 拒答时返回“相关文档”列表，只包含标题、链接和日期，**不生成结论**。
  3. 前端拆分 `/chat` 与 `/chat/inspect/:traceId`；检查器改为按需加载。
  4. 内联引用标号与 span 高亮（依赖 P1-3）。
  5. SSE 阶段性进度展示：答案只在校验通过后显示，不流式输出未校验的文本。
  6. 发送方式改为 Enter 发送、Shift+Enter 换行，或做成可配置；页面明确提示“单轮问答，不记忆上下文”。
- **替代方案**：保留现有视图，只翻译拒答原因。成本最低，但无法解决引用不可核对的问题。
- **收益与成本**：提升可理解性与信任度，减少每次回答 2 次额外请求。成本 5–6 人日。
- **兼容性与风险**：新增字段向后兼容；拒答消息的措辞需要业务方确认。
- **验收指标**：
  - 5 名用户的任务化可用性测试：从拒答页面找到相关文档的成功率 ≥ 80%；
  - 核对某句结论来源的平均用时较现状下降（基线需先测）；
  - 每次回答的 API 调用数从 3 降到 1。
- **测试与消融**：Vitest 与 Playwright 测试拒答映射、引用标号和 span 高亮；可访问性检查（键盘可达、对比度）。
- **回滚**：前端版本回滚；新增的后端字段可以保留，不影响旧前端。

### P2-2 失败路径 trace 与分数阈值语义

- **当前实现与问题**：
  - 模型引用非法或出现未知 URL 时抛出 `ProviderResponseError`，不落 trace；
  - `score_threshold` 作用在 rerank 和 RRF 两种量纲不一致的分数上。
- **源码位置**：`chat.py:390`、`chat.py:395`、`chat.py:250`；`engine.py:318`；`grounding.py:48`。
- **方案**：
  1. 把这两类错误改为 `model_output_invalid` 拒答（与已有的 malformed-output 处理一致），并保证 `_persist` 在 `finally` 中执行，或单独写入失败 trace。
  2. 阈值只在 rerank 成功时生效；fail-open 时跳过阈值并写入 warning；配置校验时，若阈值大于 0 且 rerank 为 none，直接报错。
- **替代方案**：保持抛异常，但在异常处理器中补写 trace。
- **收益与成本**：补齐可观测性，消除潜伏的“全拒答”配置陷阱。成本 1–2 人日。
- **兼容性与风险**：原先返回 5xx 的少数请求会变为 200 加拒答。API 语义变化需要写入 CHANGELOG，客户端更容易处理。
- **验收指标**：所有 chat 请求 100% 有 trace（包括错误）；阈值配置组合的单测全覆盖。
- **测试与消融**：单测覆盖非法引用、未知 URL、协议相对 URL，以及阈值与 fail-open 的组合。
- **回滚**：回退提交。

### P2-3 Contextual chunk 嵌入

- **当前实现与问题**：chunk 嵌入只使用正文，不含文档标题、发文机关和章节路径。正文以“各省、自治区……”开头的 chunk 语义信息很弱。
- **源码位置**：`backend/app/services/indexing.py`（`embedding_batcher.embed([draft.content …])`）。
- **根因与证据**：属于设计选择；影响幅度待测 [H]。外部参考：Anthropic Contextual Retrieval（2024-09-19）报告，contextual embedding 使 top-20 检索失败率降低 35%，叠加 contextual BM25 降低 49%，再加 rerank 降低 67%（其数据集上的结果，不能直接外推）。
- **方案**：嵌入文本使用 `{标题} | {发文机关} | {章节路径}\n{正文}`，存储的正文不变。使用新 collection，蓝绿切换（沿用 active/rollback 机制）。暂不使用 LLM 生成上下文，因为成本高，留作后续实验臂。
- **替代方案**：只在 BM25 侧拼接标题，零嵌入成本。
- **收益与成本**：预期提升自然问句检索效果 [H]。成本 2 人日，外加一次全量重嵌入费用（821 个 chunk，成本很小）。
- **兼容性与风险**：需要新 collection。chunk ID 的派生输入中包含模型名，需确认重嵌入不改变 chunk ID 规则，或同步更新 lineage。
- **验收指标**：D-DEV dense-only Recall@20 和 nDCG@10 显著提升；legacy Gold 不下降。
- **测试与消融**：E8 的扩展臂（正文、正文+标题、正文+标题+机关+章节）。
- **回滚**：切回旧 collection。

### P2-4 LLM 审核入库的投毒防护

- **当前实现与问题**：LLM 返回 approve 且规则通过时，文档直接入库。LLM 的输入就是不可信的文档全文，审核 prompt 中没有注入防护。
- **源码位置**：`backend/app/services/review.py:146–154`、`config/prompts/document_review_v1.txt`。
- **根因与证据**：LLM 成为审核单点 [V]；被利用的可能性取决于来源白名单的强度 [I]。
- **方案**：
  1. 审核 prompt 加入不可信数据声明和定界标记。
  2. 入库前做确定性的注入特征扫描（指令性语句、隐藏文本、异常 Unicode），命中时强制转人工审核。
  3. 新来源（source discovery 新激活的来源）的前 N 篇文档强制人工审核。
  4. 审核记录中保存扫描结果。
- **替代方案**：所有文档都走人工审核。最安全，但吞吐不可接受。
- **收益与成本**：降低语料投毒风险。成本 2–3 人日。
- **兼容性与风险**：扫描误报会增加人工审核量，需监控转人工率。
- **验收指标**：注入样本集（≥ 20 条合成样本）100% 转人工；真实语料的转人工率增量 ≤ 5%（使用快照离线回放）。
- **测试与消融**：单测加离线回放。
- **回滚**：通过 flag 关闭扫描。

### P2-5 测试体系

- **当前实现与问题**：
  - RAG 测试逐字复刻 Gold；
  - 没有变形测试或属性测试；
  - 集成测试运行在 SQLite 上；
  - E2E 全部基于模拟 API。
- **源码位置**：`backend/tests/unit/test_evidence_sufficiency.py`、`backend/tests/conftest.py:19`、`frontend/e2e/fixtures.ts:497`。
- **方案**：
  1. 变形测试库：同义改写不变性（应保持接受或拒答）、否定和数字篡改敏感性（必须改变判决）。
  2. Hypothesis 属性测试：RRF 单调性、chunker 不丢字符、指标的取值边界。
  3. CI 增加 PostgreSQL service container，运行标记为 `integration` 的子集（原子认领、迁移）。
  4. OpenAPI 契约测试：前端类型由 OpenAPI 生成或校验。
  5. 测试中禁止出现 D-TEST 内容（CI 检查哈希）。
- **收益与成本**：测试能发现泛化退化，而不只是锁定既有行为。成本 5–6 人日。
- **兼容性与风险**：CI 时长增加约 2–3 分钟。
- **验收指标**：变形测试 ≥ 60 例并纳入 CI；PostgreSQL 集成子集 ≥ 20 例；契约检查在 CI 中通过。
- **回滚**：CI 配置回退。

### P2-6 成本与并发治理

- **当前实现与问题**：
  - 没有按用户的 LLM 或 rerank 预算；
  - BM25 是同步计算，与嵌入、向量检索串行；
  - 评测与线上请求共用同一进程（由 P1-6 解决）。
- **源码位置**：`backend/app/rate_limit.py`、`backend/app/retrieval/engine.py:138`。
- **方案**：
  1. 按用户和按日的 token 与费用预算，超出时返回 429 并附带原因。
  2. BM25 放到线程池执行，与 embed→vector 并行。
  3. trace 中的成本字段要求 provider 上报或按价目表估算，并标注计量方式（已有 `cost_measurement`，需补齐估算）。
- **收益与成本**：成本可控；检索阶段延迟小幅下降 [H]。成本 2–3 人日。
- **验收指标**：预算超限时可靠拒绝（单测）；检索阶段 P50 不升。
- **回滚**：flag 关闭。

### P2-7 冲突与过期检测落地或下线

- **当前实现与问题**：`_detect_conflicts` 依赖的 `policy_status` 和 `policy_key` 从未被写入，是死代码；文档却宣称具备冲突检测。
- **源码位置**：`backend/app/rag/grounding.py:92`。
- **方案**：二选一。
  - (a) 在审核或结构化抽取阶段写入 `policy_key`（如文号或政策族）和 `policy_status`（有效、废止、修订），并补充测试；
  - (b) 从文档中删除“冲突检测”的声称，代码标记为未启用。
  建议先选 (b) 保持诚实，再评估 (a) 的数据可得性。
- **成本**：(b) 0.5 人日；(a) 4–6 人日，外加数据标注。
- **验收指标**：文档与实现一致；若选择 (a)，需在 ≥ 20 对真实新旧政策上验证。
- **回滚**：回退提交。

---

## P3

### P3-1 拆分 `evidence.py` 与 ChatService 返回结构

- **问题**：1194 行，32 个正则，混合四种职责；`_grounded_answer` 返回 12 元组 [V]。
- **方案**：拆分为 `policy/`、`shape.py`、`relations.py`、`scope.py`、`verifiers/`；12 元组改为 dataclass。**纯重构，行为不变**。在 P0-4 完成后进行，避免同时改动行为与结构。
- **验收**：测试全部通过；legacy Gold 离线回放（使用存储的 trace）逐题判决一致。
- **成本**：3–4 人日。
- **回滚**：回退提交。

### P3-2 BM25 可扩展性与多副本一致性

- **问题**：每次索引全量重建；索引在进程内；快照冗余存放全部正文 [V]。
- **方案**：迁移到 Qdrant sparse vectors 或 PostgreSQL 全文检索，与 P1-4 的结论一起决策；引入增量更新。
- **验收**：语料规模 10 倍时，索引延迟和检索 P95 达标；多副本检索结果一致。
- **成本**：5–8 人日。
- **回滚**：保留 JSON 快照路径作为回退选项。

### P3-3 纠错检索与查询改写（按需）

- **前提**：只有 P0 测量证实“检索不足”是剩余失败的主要来源（D-DEV 失败归因占比 ≥ 30%）时才启动。
- **候选**：CRAG 式检索质量评估加补检索；对显式多部分问题做分解。**不**引入通用 Agent 框架。
- **验收**：D-TEST 主指标显著提升，Contradiction Rate 非劣，P95 增量 ≤ 1 s。

### P3-4 前端设计系统与可访问性

- **问题**：`main.css` 有 32 KB 全局样式，缺少设计 token 与组件规范（推断）[I]。
- **方案**：抽取颜色、间距、字号 token；完成 WCAG 2.1 AA 检查。
- **验收**：axe 自动检查零严重问题；完成关键流程的键盘可达测试。

---

## 不建议做的事（附理由）

| 提议 | 不建议的理由 |
| --- | --- |
| 下调 `minimum_answer_overlap` 或 `minimum_confidence` 来提高回答率 | 探针表明词面校验本身已经会漏放篡改答案；降低阈值只会增加漏放，违反安全约束。 |
| 继续针对失败题逐条增加正则 | 已证明不可泛化（E-01），并且会污染评测。 |
| 引入 GraphRAG | 语料只有 182 篇政策文件，实体关系不是已验证的瓶颈；构建与维护成本高。 |
| 引入通用 Agentic RAG 框架 | 多步编排会放大不可验证性，与“有证据才回答”的目标相悖；当前瓶颈不在编排。 |
| 用 run 16 作为 2.0 的改进起点 | 不可复现，且存在泄漏，只能作为历史参照。 |

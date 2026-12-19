# Phase 6 集成架构：现状审查与目标架构（A04 / A05 / I01–I05）

- 基线：master `8e633ae`。本文合并了任务书中的"集成审查"与"生产架构"两份文档：§1–§3 为只读审查结果，§4–§8 为目标架构。实施计划与验收矩阵见 [`PHASE_6_IMPLEMENTATION_PLAN.md`](PHASE_6_IMPLEMENTATION_PLAN.md)。
- 本轮不修改默认问答链路。所有接入点都位于 Codex 持有的问答主链路文件中，须在 Codex 的证据门、Grounding 和回答校验修复合并之后，按 §9 的所有权约定实施。
- **第二版（2026-12-14）修订：** (1) Phase 6 不以正式生产部署为前置条件，也不包含正式生产部署。WP-0 改为隔离环境或 Staging 中可复现的 2.0 基线，未经验证的高级能力默认关闭；生产 SLO、灰度发布和长期稳定性验证移到 Phase 7（§7）。(2) 新增 §4.9–§4.14，纳入 PR #15 Round 2 新增的 `rag/requirements.py`、`rag/timing.py`、`services/starter_budget.py`、`starter_metrics.py`，以及对 `policy_intelligence/extraction.py` 的修改，并规定它们与 Phase 6 组件的边界，避免重复实现。

**阶段顺序（第二版）：** 核心问答修复 → 工程债务治理 → 隔离基线 → 高级能力集成 → 真实模型验证 → 独立评测 → Staging 验收 → 正式发布与生产部署（Phase 7）。

## 1. 生产现状

| 项 | 事实 | 来源 |
|---|---|---|
| 线上版本 | `v0.1.0-r6`（标签提交 `31694f7`，2026-08-17） | `PRODUCTION_READINESS_REPORT.md` |
| 与 master 的距离 | master 比 `v0.1.0-r6` 多 164 个提交，包含 ODIRAG 2.0 的全部 PR（#5–#14） | `git rev-list --count v0.1.0-r6..origin/master` |
| 结论 | **线上运行的是 2.0 之前的版本。**2.0 的稳定化改动（输出安全、trace、评测租约、BM25 性能等）尚未部署；研究模块即使接入 master 也不会立刻影响线上。 | |

因此 Phase 6 的第一步不是接入研究模块，而是在**隔离环境或 Staging** 中建立可复现的 2.0 基线（WP-0：固定版本、配置快照和语料版本，所有未验证的高级能力为 `off`），然后在这个基线上渐进启用各项能力。把 2.0 部署为新的生产版本属于 Phase 7，并以 Phase 6 的 Staging 验收（AC-STG）为前置条件。Phase 6 期间不进行任何生产环境操作。

## 2. 默认请求路径（master 实测）

```mermaid
flowchart LR
  Q["用户问题"] --> R["QueryRouter.analyze\n(SQL / RAG / 组合)"]
  R --> S["RetrievalEngine.search\nBM25 + 向量 → RRF → 重排"]
  S --> G1["EvidenceSufficiencyGate.assess\n(确定性证据门)"]
  G1 -->|不足| X["拒答 + 原因码"]
  G1 --> GR["GroundingService.assess"]
  GR -->|不足| X
  GR --> UC["Untrusted content 处理\n(默认 off)"]
  UC --> GEN["LLM 生成"]
  GEN --> OS["输出安全检查"]
  OS -->|违规| X
  OS --> V["LexicalAnswerVerifier\n(唯一的主校验器)"]
  V -->|不支持| X
  V --> SH["影子校验器\n(默认无)"]
  SH --> A["回答 + 引用"]
  X --> T["QueryTrace 持久化"]
  A --> T
```

## 3. 模块实际运行状态

| 模块 | 代码位置 | 测试 | 默认状态 | 生产调用方 | 真实模型验证 |
|---|---|---|---|---|---|
| 词法答案校验 | `rag/verification/lexical.py` | 有；6 个 xfail 记录其已知误放/误拒 | **开（主校验器）** | `ChatService._grounded_answer` | 不需要模型 |
| 影子校验框架 | `rag/verification/shadow.py`、`composite.py` | 有 | 关（`answer_shadow_verifiers=[]`；可选值只有 `lexical+rules-v0`） | `ChatService` | — |
| 声明抽取 + 规则校验 | `rag/verification/claims.py`、`claim_verifier.py`、`semantics.py`、`rules.py` | 有 | **未接入**（仅 `rules-v0` 可作影子） | 离线脚本 `scripts/eval/verifier_*.py` | 不需要模型；只在合成/AI 撰写集上测过 |
| NLI 后端 | `rag/verification/nli.py`（`TransformersNLIBackend`） | 有（无模型时的接口测试） | 未接入 | 无 | **从未运行**（模型主机在研究环境不可达，`docs/v2/BLOCKERS.md`） |
| LLM Judge | `rag/verification/llm_judge.py`（带调用预算） | 有（桩客户端） | 未接入 | 无 | **从未用真实模型运行** |
| 混合校验 `hybrid-v2` | `rag/verification/hybrid.py` | 有 | 未接入 | 无 | 无 judge 时等价于规则校验 |
| 自适应检索 | `retrieval/adaptive/*` | 有 | 未接入（包注释："off by default, not wired into chat"） | 离线 `adaptive_retrieval_offline.py` | 仅词法模拟；研究结论（§10.6）是**不启用**，固定检索加大 final k 同样或更完整 |
| 政策智能 | `policy_intelligence/*` | 423 个用例 | 未接入（`app/` 内无导入方） | 离线 `policy_intelligence_offline.py` | 不需要模型；已核实 6 个语义问题（`POLICY_REFACTORING_PLAN.md` §5） |
| Benchmark V2 | `benchmark/*` | 有 | 离线工具 | `scripts/eval/benchmark_v2.py` | — |
| 数据治理（撤出版/还原） | `benchmark/withheld.py`、`scripts/governance/*` | 有 | 离线工具 + 测试守护 | — | — |
| 不可信内容处理 | `rag/untrusted_content.py` | 有 | `untrusted_content_mode=off` | `ChatService` | 未用真实模型测过（`DECISION_LOG`） |
| OCR | `ocr/base.py`（只有协议） | — | **无实现** | `ParsingService` 支持注入但无调用方注入 | — |
| Design 2.0/2.1 前端 | `frontend/` | Vitest + Playwright | 已在 master，未部署 | — | — |

结论：2.0 中的高级能力**全部是离线或关闭状态**。这本身是正确的工程状态（研究结论不支持默认启用），Phase 6 的目标不是"全部打开"，而是给每个能力一条**可度量、可回滚**的上线路径。

## 4. 目标架构：一个编排、两条管线、一个 trace

原则：

1. **不新增第二套检索器、证据判断或声明校验器。** 自适应检索通过已有的 `EngineSearchBackend` 包装 `RetrievalEngine`；声明级校验通过已有的 `AnswerVerifier` 协议接入；政策智能以"证据增强器"的身份接入证据门之前，而不是另做一个回答通道。
2. **每个能力有三档：`off` → `shadow` → `enforce`。** `shadow` 只写 trace，绝不改变回答；`enforce` 必须有独立评测证据（见实施计划验收矩阵）。
3. **失败隔离。** 新能力的异常、超时、预算耗尽都转为"该能力不可用"，回到上一档行为，不得让请求失败；但若该能力处于 `enforce` 且属于校验类，失败按 fail-closed 处理为拒答（与现有 `hybrid-v2` 设计一致）。

```mermaid
flowchart TB
  subgraph Orchestrator["ChatService（编排，保持现有接口）"]
    direction TB
    RP["RetrievalPipeline"] --> EG["EvidenceSufficiencyGate（唯一证据门）"]
    EG --> GS["GroundingService（唯一 grounding）"]
    GS --> GEN["生成"]
    GEN --> AP["AnswerPipeline"]
  end
  subgraph RP_detail["RetrievalPipeline：策略选择"]
    FIX["FixedStrategy（默认；RetrievalEngine.search）"]
    ADA["AdaptiveStrategy（off/shadow/enforce；EngineSearchBackend → RetrievalEngine）"]
    POL["PolicyEnricher（off/shadow/enforce；为命中附加 PolicyRecord 与 as-of 状态）"]
  end
  subgraph AP_detail["AnswerPipeline：有序阶段"]
    OS2["OutputSafety"] --> PV["PrimaryVerifier（lexical → hybrid-v2 候选）"]
    PV --> SV["ShadowVerifiers（rules-v0 / hybrid-v2 / NLI / judge）"]
  end
  RP -.-> RP_detail
  AP -.-> AP_detail
  Orchestrator --> TR["QueryTrace（单一 trace：每阶段 status、耗时、能力档位、预算消耗）"]
```

### 4.1 共享数据模型

| 契约 | 现有类型 | Phase 6 约定 |
|---|---|---|
| 检索结果 | `RetrievalHit`、`RetrievalTrace`（`app/retrieval/models.py`） | 自适应策略输出同一类型；在 `RetrievalTrace` 中增加 `strategy`、`calls`、`termination` 字段（可选，默认空） |
| 证据决策 | `EvidenceSufficiencyDecision`（`rag/evidence.py`）与 `EvidenceDecision`（`rag/grounding.py`） | 政策增强只能**增加**证据元数据（文号、施行/废止状态、as-of 判定），不能绕过证据门 |
| 校验 | `VerificationInput` / `VerificationResult` / `ClaimVerdict`（`rag/verification/base.py`） | 所有校验器（词法、规则、hybrid、NLI、judge）只通过此协议接入 |
| 政策事实 | `PolicyRecord`、`PolicyFact`、`StatusAssessment` | 在线使用前必须完成 `POLICY_REFACTORING_PLAN.md` 的 PI-2（语义修复 S1–S6，含有效期冲突和合并顺序问题） |
| Trace | `QueryTrace` 的 `stage_status_json` | 每个新能力写自己的键：`{"policy": {...}, "adaptive": {...}, "verification_shadow": [...]}`，结构版本化 |

### 4.2 配置与 Feature flags

在 `Settings` 中按能力分组，命名统一为 `ODIRAG_<CAPABILITY>_MODE ∈ {off, shadow, enforce}`：

| 能力 | 开关 | 默认 | 关联参数 |
|---|---|---|---|
| 声明级校验 | `ODIRAG_CLAIM_VERIFICATION_MODE` | off | `..._JUDGE_PROVIDER`（none/direct_llm）、`..._JUDGE_MAX_CALLS`（8）、`..._TIMEOUT_MS` |
| NLI | `ODIRAG_NLI_MODE` | off | `..._MODEL`、`..._DEVICE`、`..._MAX_PAIRS` |
| 自适应检索 | `ODIRAG_ADAPTIVE_RETRIEVAL_MODE` | off | `..._MAX_CALLS`、`..._LATENCY_BUDGET_MS`、`..._FINAL_K` |
| 政策增强 | `ODIRAG_POLICY_ENRICHMENT_MODE` | off | `..._AS_OF`（默认请求日期） |
| 不可信内容 | 已有 `ODIRAG_UNTRUSTED_CONTENT_MODE`（off/observe/enforce） | off | 保持现有命名 |

生产配置校验（`Settings.validate_security` 同级）增加：`enforce` 档需要对应的验收记录版本号（`ODIRAG_<CAPABILITY>_ACCEPTANCE_ID`），否则启动失败。这样"未经验收就启用"在配置层被拒绝。

### 4.3 资源预算、超时与并发

| 能力 | 每请求预算（初值，需实测调整） | 超时行为 | 并发控制 |
|---|---|---|---|
| 声明级规则校验 | 输入 ≤ 24,000 字符（与影子上限一致）；在线程池执行 | 超时 → shadow 记 `timeout`；enforce 记 `verification_unavailable` 并拒答 | 进程级线程池上限（例如 4），满载时直接 `unavailable` |
| LLM Judge | ≤ 8 次调用、提示 ≤ 6,000 字符、输出 ≤ 300 token、单次 20 s（`JudgeBudget` 默认值） | fail-closed（`hybrid-v2` 已实现） | 与生成共用提供方限流；单独的并发信号量 |
| NLI | ≤ 64 个（声明 × 证据）对；CPU 推理需实测 | 超时 → 该声明 `NOT_SUPPORTED`（enforce）或记录（shadow） | 模型单例 + 批处理；独立 worker 优先 |
| 自适应检索 | ≤ 3 次检索调用、额外延迟 ≤ 400 ms | 剩余预算不足 → 返回已得结果（DL-80） | 复用 `RetrievalEngine` 的连接池 |
| 政策增强 | 只读内存知识库；≤ 20 ms | 失败 → 不附加元数据 | 知识库按语料版本构建，原子替换 |

影子模式也要计入资源：影子校验在线程中运行、超时后线程不能被取消（`shadow.py` 已说明），所以影子档位同样需要线程池上限。

### 4.4 降级与错误隔离

```mermaid
stateDiagram-v2
  [*] --> enforce
  enforce --> degraded: 错误率 > 阈值 / 预算耗尽 / 依赖不可用
  degraded --> shadow: 运维手动或自动熔断
  shadow --> off: 回滚
  degraded --> enforce: 健康检查恢复（需人工确认）
```

- 熔断以能力为单位，按 5 分钟窗口的错误率与 p95 延迟判断，状态写入 Prometheus 指标 `odirag_capability_state{capability, mode}`。
- 校验类能力在 `enforce` 下降级时，**回到上一档主校验器（词法）**，而不是直接放行；检索与政策增强降级时回到固定检索/无增强。

### 4.5 Trace 与可观测性

- 每个能力在 trace 中记录：档位、是否执行、耗时、预算消耗（调用次数/字符/token）、结果摘要、错误类型。不记录提示全文和模型原始输出（隐私与体积），只记录哈希与长度。
- Prometheus：`odirag_capability_latency_seconds`、`odirag_capability_errors_total`、`odirag_judge_calls_total`、`odirag_shadow_disagreement_total{capability}`（影子与主校验结论不一致的次数，是从 shadow 晋升到 enforce 的关键证据）。
- Grafana 在现有 `RAG_PIPELINE` 面板下增加"能力档位与分歧"一行。

### 4.6 安全边界

- LLM Judge 只接收声明文本与绑定证据片段（`build_prompt` 已限制），不接收用户身份、会话历史和其他文档。
- 证据片段视为不可信输入：Judge 提示使用与生成相同的 spotlight 边界（`untrusted_content.assemble_spotlighted_context`）。
- NLI 模型在本地运行，不向外部发送文本；模型文件需要固定版本与哈希。
- 受限语料（`DATA_GOVERNANCE.md`）不得作为 Judge 的提示示例或评测样例发送给外部提供方，除非已确认授权。

### 4.7 数据一致性

- 政策知识库与检索索引必须来自同一语料版本（`corpus_version`）；trace 记录两者的版本号，不一致时政策增强自动降级为 off。
- 评测运行固定能力档位与配置快照（已有 `evaluation_run_reproducibility` 机制），保证回放一致。

### 4.8 前后端能力映射

| 能力 | 后端输出 | 前端（Design 2.0/2.1）展示 | 备注 |
|---|---|---|---|
| 声明级校验 | 每条声明的判定与依据（enforce/shadow 均写 trace） | trace 详情页的"声明核验"折叠区；回答页只在拒答时显示原因码 | shadow 结果不得在回答页出现，避免用户误以为已核验 |
| 政策增强 | 命中文档的文号、施行/废止状态与 as-of 判定 | 引用卡片上的状态徽标（"现行/已废止/状态未知"），附证据位置 | "状态未知"必须显示说明文字 |
| 自适应检索 | 策略、调用次数、终止原因 | 仅管理端 trace 视图 | 不面向普通用户 |
| 推荐问题、拒答交互 | — | Codex 本轮负责（PR #15） | Phase 6 不修改 |

### 4.9 PR #15 Round 2 组件的定位（不重新实现）

| 组件 | 职责 | Phase 6 如何使用 | 不做的事 |
|---|---|---|---|
| `rag/requirements.py` | **查询约束解析**：从问题中识别主体（书名号、标题、并列实体）、比较意图、事实类型（金额、比例、截止、适用范围），并把每个主体绑定到自己的证据池（`Requirement`）。`answer_complete` 检查回答是否给每个主体分配了正确的值和必要限定 | 作为 AnswerPipeline 中声明级校验的“必需事实”来源（§4.12）；政策增强器为它提供结构化事实，而不是另写一套解析 | 不另建第二个问题解析器 |
| `rag/timing.py` | **问答侧施行事件判定**：`TimingKind`（absolute/relative/interval/conditional/unknown）、停用和条件信号、引文跨度定位。对单个子句复用 `PolicyFactExtractor` 抽取施行日 | 与政策智能的时间事实统一为一份事件契约（§4.11）；PI-1 重构必须保留它依赖的接口 | 不在请求路径上跑整篇抽取 |
| `services/starter_budget.py` | Redis Lua 原子滑动窗口预算、单候选租约、完成回执（只有持有者能写） | 作为“共享预检预算”的唯一实现；Phase 6 的影子校验、Judge 预检需要全局预算时复用它，不再新建 | — |
| `starter_metrics.py` | 预检独立指标：通过 ContextVar 在 transport 层记录实际 HTTP 调用、供应商用量和缺失用量 | 是统一计量层（§4.13）的第一个实例，Phase 6 的能力计量按同一模式实现 | 未报告的用量不得记为 0 |
| `policy_intelligence/extraction.py` 的 `parse_calendar_date` | 用政策抽取器的规则解析单个日历日期 | 成为共享日期解析的公开入口（CX-2 的一部分） | PI-1 不得改变其签名或行为 |

### 4.10 职责边界：查询约束解析 vs 政策事实抽取

| | 查询约束解析（`rag/requirements.py`，Codex） | 政策事实抽取（`policy_intelligence/*`，Claude） |
|---|---|---|
| 输入 | 用户问题 + 检索命中 | 文档全文（离线，按语料版本） |
| 输出 | 必需事实列表：`(主体, 方面, 期望值形态)` 与每个主体的证据池 | `PolicyRecord`：带原文跨度的事实（施行、失效、废止、适用对象、条件、例外） |
| 何时运行 | 每次请求 | 索引后离线构建，请求时只读 |
| 判断依据 | 问题的措辞 | 文档的措辞 |
| 交汇点 | 证据门用 `PolicyRecord` 中**已抽取的事实**满足 `Requirement`；没有记录时退回现有的段落级判定 | 不解释问题，不决定拒答 |

两边的正则不得互相复制。共用的底层工具（中文数字、日历日期、标题归一化）只保留一份，放在共享文本工具模块（CX-2）中，两边都通过它调用。

### 4.11 主体与文档身份、时间事件契约

**主体与文档身份。** 现状：`_pool` 以“标题完全相同，或标题包含名称”匹配，并要求 `(document_id, document_version)` 唯一，否则拒答。目标是一个 `SubjectRef`：

| 字段 | 来源 | 用途 |
|---|---|---|
| `canonical_title` | 标题归一化（去书名号、去“关于印发…的通知”外壳） | 显式点名的匹配 |
| `document_family` | 语料清单 | 同一政策的版本、解读、修订归为一族 |
| `document_id` / `document_version` | 索引 | 证据归属，判断是否为同名异版本 |
| `issuer` / `region` | 元数据或抽取 | 同名不同地域的消歧 |
| `entity`（可选） | 问题中的并列对象（如“小微企业”“科研机构”） | 同一文档内的多主体绑定 |

无法唯一确定 `SubjectRef` 时拒答，并给出“需要指定文件或地区”的原因（F02）。

**时间事件契约。** `timing.py` 与 `policy_intelligence` 统一为一个 `TemporalEvent`：

| 字段 | 取值 |
|---|---|
| `event` | commencement / expiry / repeal / suspension / postponement / deadline / project_start / other |
| `subject` | `SubjectRef`；“本办法”解析为所在文档 |
| `kind` | absolute / relative / interval / conditional / unknown（沿用 `TimingKind`） |
| `value` / `anchor` | 绝对日期，或相对锚点（印发、公布、批复）加偏移；**不得用发布日期把相对日期换算为绝对日期** |
| `modality` | asserted / negated / conditional / proposed |
| `span` | 原文跨度 |
| `status` | known / unknown / conflict |

判定规则：停用、否定、条件信号只作用于**同一事件子句及其主语**，不能按整切片或整个文件屏蔽（复审 NEW-01）。如果另一文件点名本政策并给出 postponement、suspension 或 repeal 事件，应判为 `conflict`，不能静默丢弃（NEW-02）。

### 4.12 多主体必需事实、声明级验证与回答完整性

1. `requirements()` 输出必需事实矩阵：主体 × 方面。每个单元格须绑定**最终可见引文**中的一个跨度，否则拒答（现有协议没有“部分成功”状态）。
2. `answer_complete()` 移入 `rag/verification/`，作为 `AnswerVerifier` 的一个实现（暂名 `requirements-v1`），由 CompositeVerifier 调用。这样“完整性”和 I01 的“声明级支持”由同一个管线、同一份 trace 负责，不在 `evidence.py` 中另写一条校验路径。
3. 必要限定（条件、例外、排除）从 `PolicyRecord` 或段落中提取为“限定声明”。回答缺少任一限定声明即判为不完整。限定声明的识别不能依赖封闭词表（NEW-03）：引文被截断，且截掉的部分含否定或限定成分时，一律视为不完整。

### 4.13 统一成本计量

| 层 | 现状 | 目标 |
|---|---|---|
| 调用计数 | `starter_metrics.record_attempt`（预检）；`app.metrics`（正式问答） | 同一个 `Metering` 接口，通过 ContextVar 绑定当前用途（chat / preflight / shadow / judge / evaluation），在 transport 层计数 |
| 用量与费用 | `record_usage` 复用适配器的归一化；未报告时计入 `unreported` | 同上，并增加币种与价目表版本；持久化账本归 C2 |
| 标签 | operation 归一为 llm / embedding / rerank / other | 再加 `purpose`（固定枚举），禁止使用自由文本标签 |

### 4.14 缓存、知识库版本与模型修订号

| 缓存或产物 | 现有键或指纹 | 缺口 | 目标 |
|---|---|---|---|
| 查询向量缓存 | provider、模型名、端点指纹、`embedding_version`、文本哈希；读取时校验维度 | 无模型修订号（E06） | 增加 `model_revision` |
| 向量索引 | 点上记录 `embedding_version` | 同上 | 记录 `model_revision` 与 `corpus_generation` |
| 推荐预检结果 | settings 摘要 + 提示词 + 证据门模型名 + BM25 `retrieval_fingerprint`；Redis 中只存偏移和摘要 | 无模型修订号、无语料代次 | 指纹加入 `model_revision` 与 `corpus_generation` |
| 政策知识库 | （尚未上线） | — | 按 `corpus_generation` 构建；与索引代次不一致时，增强自动降为 off（§4.7） |

`model_revision` 取提供方公开的修订号；拿不到时取本地模型文件哈希；两者都拿不到时记为 `unknown`，并在 trace 中标出。`corpus_generation` 在每次全量或增量重建索引时递增，写入 trace 与评测运行快照。

## 5. 各能力的接入方案

### 5.1 声明级语义校验（I01）与真实 NLI / LLM Judge（I02）

1. **影子接入。** 在现有 `_shadow_verifiers` 中增加 `hybrid-v2(rules->none)` 与 `hybrid-v2(rules->judge)` 两个可选值；不新建框架。
2. **真实模型验证。** 在隔离环境用真实 Judge 模型（与生成模型不同的提供方或不同模型，避免自评偏差）跑 `verifier_claims_heldout_v2` 与独立人工集的声明子集；NLI 同样。记录误放率/误拒率（Wilson 区间）、调用次数、费用、p95 延迟。
3. **晋升条件。** 见实施计划验收矩阵 AC-I01：独立集上误放率显著低于词法校验、误拒率不高于词法校验 + 预设容差，且影子期分歧样本经人工复核。
4. 6 个词法校验 xfail 用例在 `hybrid-v2` 为主校验时应转为通过，作为回归证据。

### 5.2 自适应检索（I03）

- 研究结论是不启用（`ADAPTIVE_RETRIEVAL_RESEARCH.md` §10.6）。Phase 6 只做两件事：(a) 在真实混合检索（向量 + BM25 + 重排 + Qdrant）上，以影子模式比较"固定 k=5"、"固定 k=10/15"与自适应策略的证据完整性与生成侧成本；(b) 根据结果决定是调整固定 final k（更便宜），还是对特定题型（复合问题）启用自适应。
- 不得为了"体现技术"而把自适应设为默认。

### 5.3 政策智能（I04）与有效期/冲突/废止（I05）

- 前置：`POLICY_REFACTORING_PLAN.md` 的 PI-0 至 PI-2 完成（至少修复有效期冲突与合并顺序问题，否则在线 as-of 判断会给出确定但错误的状态）。集成本身是 PI-3。
- 接入位置：检索之后、证据门之前的 `PolicyEnricher`，为命中文档附加政策事实；对含时间条件的问题（"截至某日是否有效"）由证据门使用 `StatusAssessment` 作为额外证据，`UNKNOWN` 状态时证据门应要求回答说明不确定性。
- 知识库构建：索引任务完成后离线构建，按语料版本缓存；不在请求路径上抽取。

### 5.4 OCR（P05）

见 [`SECURITY_AND_OCR_READINESS.md`](SECURITY_AND_OCR_READINESS.md) §4；它属于摄取链路，不在问答路径上，但会改变可回答的题目范围，独立评测的"扫描件"层依赖它。

## 6. 与 Codex 当前工作的接口

Codex 本轮修改证据门、Grounding、检索与回答校验接口（PR #15 已触及 `rag/evidence.py`、`services/chat.py`、`vector_store/store.py`）。为避免重复实现：

| 接口 | Codex 本轮 | Phase 6 依赖方式 |
|---|---|---|
| `EvidenceSufficiencyDecision` | 修改中 | Phase 6 只读取其结果；政策增强以附加字段的方式提交，需 Codex 预留扩展点（建议：`EvidenceSufficiencyDecision.annotations: Mapping[str, Any]`） |
| `AnswerVerifier` 协议 | 稳定 | 直接复用 |
| `ChatService._grounded_answer` | 修改中 | Phase 6 的 AnswerPipeline 重构（CX-5）在 Codex 合并后进行，由 Codex 主导或明确移交 |
| `RetrievalEngine.search` / `RetrievalTrace` | 修改中 | 自适应策略只通过 `EngineSearchBackend` 调用；`RetrievalTrace` 新字段需 Codex 同意 |
| 评测核心接口（`services/evaluation.py`） | 后续 R 类工作包 | Phase 6 评测只使用现有公开接口与独立工具，不改动 |

## 7. 渐进式启用与回滚（第二版：Phase 6 只到 Staging）

| 阶段 | 环境 | 内容 | 退出条件 |
|---|---|---|---|
| S0 | 隔离 / Staging | 可复现的 2.0 基线（WP-0）：固定提交、配置快照、语料代次，全部高级能力 `off` | 两套全新环境按清单重建，结果一致；CI 全绿；基线指标记录在案 |
| S1 | Staging | 单一能力 `shadow`，对回放流量或测试流量采样 | 资源与延迟在预算内；分歧样本人工复核 |
| S2 | Staging | 真实模型验证（WP-JDG，需批准费用） | 报告给出模型修订号、费用、延迟、误放与误拒率；不可用时写“未验证” |
| S3 | Staging | 独立评测（WP-EVAL）与 `enforce` 候选 | AC 矩阵满足；各能力有验收记录 ID |
| S4 | Staging | Staging 验收（AC-STG） | 联合验收门 G1–G4 通过；回滚演练成功 |
| — | **Phase 7** | 正式发布、生产部署、灰度、生产 SLO、真实负载与长期稳定性 | 不在 Phase 6 范围内 |

回滚：通过环境变量把档位降一级并滚动重启，无需重新部署镜像；所有档位切换都写入审计日志。每次启用都对应一个验收记录 ID（§4.2）。Staging 中启用的能力**不会**因此自动在生产中启用。生产中的启用决策在 Phase 7 单独做出。

## 8. 真实模型测试要求

- 必须使用计划用于生产的提供方、模型名与版本、温度和超时，并记录模型修订号（§4.14）。测试在隔离环境或 Staging 中进行，不使用生产环境。
- 费用上限事先确定（例如单次验证 ≤ 一定金额），由项目负责人批准；本仓库与 Agent 不得自行产生费用。
- 结果文件与运行配置一起保存在 `docs/v2/results/`（只含指标与哈希，不含受限语料）。
- 如果真实模型不可用，结论写"未验证"，不得用桩模型结果代替。

## 9. 文件所有权（Phase 6 实施期）

| 文件/目录 | 主要所有者 | 另一方的权限 |
|---|---|---|
| `services/chat.py`、`rag/evidence.py`、`rag/grounding.py`、`retrieval/engine.py`、`router/` | Codex | Claude 只读；接入点改动由 Codex 实施或书面移交 |
| `rag/requirements.py`、`rag/timing.py`（PR #15 新增） | Codex | Claude 只读；§4.12 的校验器迁移由 Codex 主导 |
| `services/starters.py`、`services/starter_budget.py`、`starter_metrics.py`、`QuestionStarters.vue` | Codex | Claude 只读；§4.13 的统一计量须经 Codex 审阅 |
| `policy_intelligence/extraction.py` 的 `parse_calendar_date`、`date_pattern` 及 `PolicyFactExtractor.extract(...)` 返回的 `effective_on` / `conditional_effective_on` | **共享接口**（实现属 Claude） | `rag/timing.py` 依赖它们；PI-1 必须保持签名与行为不变，变更须 Codex 审阅 |
| `rag/verification/*`（除 `lexical.py`） | Claude | Codex 审阅 |
| `retrieval/adaptive/*` | Claude | Codex 审阅 |
| `policy_intelligence/*` | Claude | — |
| `config.py`、`runtime.py` | 共享 | 每次改动在 PR 中 @ 对方；新开关集中在一个分组 |
| `services/evaluation.py`、`evaluation/*` | Codex | Claude 只通过公开接口使用 |
| `scripts/eval/independent_set.py`、`docs/v2/*`（本轮新增文件） | Claude | — |

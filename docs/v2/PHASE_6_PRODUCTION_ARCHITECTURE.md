# Phase 6 生产集成：现状审查与目标架构（A04 / A05 / I01–I05）

- 基线：master `8e633ae`。本文合并了任务书中的"集成审查"与"生产架构"两份文档：§1–§3 为只读审查结果，§4–§8 为目标架构。实施计划与验收矩阵见 [`PHASE_6_IMPLEMENTATION_PLAN.md`](PHASE_6_IMPLEMENTATION_PLAN.md)。
- 本轮不修改默认生产链路。所有接入点都位于 Codex 当前持有的问答主链路文件中，实施需要在 Codex 的证据门/Grounding/回答校验修复合并之后按 §9 的所有权约定进行。

## 1. 生产现状

| 项 | 事实 | 来源 |
|---|---|---|
| 线上版本 | `v0.1.0-r6`（标签提交 `31694f7`，2026-08-17） | `PRODUCTION_READINESS_REPORT.md` |
| 与 master 的距离 | master 比 `v0.1.0-r6` 多 164 个提交，包含 ODIRAG 2.0 的全部 PR（#5–#14） | `git rev-list --count v0.1.0-r6..origin/master` |
| 结论 | **线上运行的是 2.0 之前的版本。**2.0 的稳定化改动（输出安全、trace、评测租约、BM25 性能等）尚未部署；研究模块即使接入 master 也不会立刻影响线上。 | |

因此 Phase 6 的第一步不是接入研究模块，而是把 2.0 基线本身部署为新的生产版本（WP-0，见实施计划），再在此基线上渐进启用。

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
| 政策事实 | `PolicyRecord`、`PolicyFact`、`StatusAssessment` | 在线使用前必须完成 `POLICY_REFACTORING_PLAN.md` 的 PI-3（有效期冲突、合并顺序问题） |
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

- 前置：`POLICY_REFACTORING_PLAN.md` 的 PI-0 至 PI-3 完成（至少修复有效期冲突与合并顺序问题，否则在线 as-of 判断会给出确定但错误的状态）。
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

## 7. 渐进式启用与回滚

| 阶段 | 内容 | 退出条件 |
|---|---|---|
| S0 | 部署 2.0 基线（全部新能力 off） | 2.0 基线在生产稳定运行 ≥ 7 天，SLO 不劣化 |
| S1 | 单一能力 `shadow`，采样 10% 请求 | 资源与延迟在预算内；分歧样本 ≥ 200 条并完成人工复核 |
| S2 | `shadow` 100% | 同上，持续 7 天 |
| S3 | `enforce` 对管理员/内部用户 | 独立集验收通过（AC 矩阵）；无安全类违规 |
| S4 | `enforce` 全量 | 7 天观察期无回滚触发 |

回滚：改环境变量把档位降一级并滚动重启（无需重新部署镜像）；所有档位切换写入审计日志。每次启用都对应一个验收记录 ID（§4.2）。

## 8. 真实模型测试要求

- 必须使用与生产相同的提供方、模型名与版本、温度、超时；记录模型版本字符串。
- 费用上限事先确定（例如单次验证 ≤ 一定金额），由项目负责人批准；本仓库与 Agent 不得自行产生费用。
- 结果文件与运行配置一起保存在 `docs/v2/results/`（只含指标与哈希，不含受限语料）。
- 如果真实模型不可用，结论写"未验证"，不得用桩模型结果代替。

## 9. 文件所有权（Phase 6 实施期）

| 文件/目录 | 主要所有者 | 另一方的权限 |
|---|---|---|
| `services/chat.py`、`rag/evidence.py`、`rag/grounding.py`、`retrieval/engine.py`、`router/` | Codex | Claude 只读；接入点改动由 Codex 实施或书面移交 |
| `rag/verification/*`（除 `lexical.py`） | Claude | Codex 审阅 |
| `retrieval/adaptive/*` | Claude | Codex 审阅 |
| `policy_intelligence/*` | Claude | — |
| `config.py`、`runtime.py` | 共享 | 每次改动在 PR 中 @ 对方；新开关集中在一个分组 |
| `services/evaluation.py`、`evaluation/*` | Codex | Claude 只通过公开接口使用 |
| `scripts/eval/independent_set.py`、`docs/v2/*`（本轮新增文件） | Claude | — |

# ODIRAG 2.0 架构提案

- 前置文档：`TECHNICAL_AUDIT.md`（问题与证据）、`QUALITY_BASELINE.md`（基线）
- 原则：**先测量，再优化；先隔离，再替换；所有变更通过 feature flag 和 shadow 模式上线，可回滚。**

## 1. 设计目标与非目标

### 目标

1. **可信测量**：质量结论来自冻结的、与训练和调优隔离的测试集，带置信区间，并与生产配置一致。
2. **语义级证据验证**：答案中的每个可核验断言都映射到具体证据片段，并经过蕴含判定。安全拒答依据“证据是否充分支持”，而不是问句措辞。
3. **策略与机制分离**：把安全策略（必须拒答的条件）、证据充分性判断、忠实性校验和答案形态检查拆成独立组件，每个组件可以单独开关、单独度量、单独回滚。
4. **可核对的用户体验**：句子级引用、高亮支持片段，拒答信息可理解且附带可行动的降级内容。
5. **API 向后兼容**：`/api/chat`、`/api/search`、`/api/evaluations` 的现有字段保持不变，新能力只做加法。

### 非目标

- 不引入 GraphRAG 或 Agentic 多步编排。当前瓶颈已证实在测量与验证环节，不在推理编排（见 AUDIT §12）。
- 不在 P0 完成前做多副本或高可用改造（沿用 ROADMAP 既有计划）。
- 不更换向量库，也不更换主 LLM 供应商（provider 选择不在本次审计的证据范围内）。

## 2. 当前架构（问答主链路）

```text
query
 └─ QueryRouter (regex)            ─┐
 └─ RetrievalQueryAnalyzer (regex)  │  region/date 推断
 └─ BM25(单字) ─┐                   │
 └─ Dense ──────┴─ RRF ─ top8 ─ Rerank(fail-open) ─ top5
 └─ EvidenceSufficiencyGate.assess  (词面 n-gram + 32 条正则, 含 Gold 模板规则)
        └─ supported chunks only ──► GroundingService (official/overlap/outdated)
 └─ LLM(JSON: answer + cited_chunk_ids)  ◄── 只看到 Gate 选中的 chunk
 └─ URL 白名单(仅 https?://) + validate_answer (词面重叠 ≥0.2/句)
 └─ answer | refusal("原因：<内部代码>")
```

结构性问题：Gate 同时承担检索后过滤、安全策略和忠实性判断三种职责，而且三者使用同一套词面信号（AUDIT E-01 至 E-03）。

## 3. 目标架构

```text
query
 ├─ QueryUnderstanding      (保留现有 router/analyzer；地区等过滤仅在用户显式或高置信时应用，并记录来源)
 ├─ Retrieval
 │    ├─ Lexical: 中文分词 BM25（或 BGE-M3 sparse） ─┐
 │    ├─ Dense:   contextual chunk text           ─┴─ RRF ─ topN(30~50) ─ Rerank(重试/熔断/预算) ─ topK
 │    └─ 输出 RetrievalTrace（不变，字段只增不减）
 ├─ SafetyPolicy            (小而通用：无证据/非官方/过滤为空/显式越权指令 → 拒答；不含任何题面句式)
 ├─ Generation (Attributed)
 │    ├─ Context = rerank topK（不再被词面 Gate 截断），以不可信数据块定界
 │    └─ 输出 claims[]: {text, citations:[{chunk_id, quote_span}]}
 ├─ Verification
 │    ├─ L0 结构校验：chunk_id ∈ context；quote_span 是 chunk 原文子串；URL/图片/链接白名单
 │    ├─ L1 精确值校验：数字(含中文数字)/日期/金额/文号/否定词 —— 来自 span 而非整段
 │    └─ L2 蕴含校验：Verifier(claim, quote_span ∪ chunk) → entail / neutral / contradict + score
 ├─ Decision
 │    ├─ 所有 claim 通过 → 答案
 │    ├─ 部分 claim 不通过 → 删除这些 claim 后重组答案(若剩余覆盖问题) 或 拒答
 │    └─ 拒答 → 用户可读原因 + 相关文档列表（只给链接，不生成结论）
 └─ Trace（新增 verification 结果、claim 映射、配置快照哈希；失败路径也落库）
```

### 3.1 组件说明

| 组件 | 职责 | 替换或保留 | 关键接口 |
| --- | --- | --- | --- |
| `SafetyPolicy` | 只保留通用、可解释的拒答条件：检索为空、非官方来源、过滤后为空、证据被标记为 superseded、问句要求编造或越权（通用意图分类，不匹配具体句式） | 从 `evidence.py` 中拆出；删除 AUDIT E-01 表中的模板规则（P0-4） | `decide(query, hits) -> PolicyDecision` |
| `EvidenceSelector` | 决定给 LLM 的上下文。默认使用 rerank 后的 topK；只在超出 token 预算时裁剪 | 取代“Gate supported → 上下文”的耦合（E-03） | `select(hits, budget) -> hits` |
| `AttributedGenerator` | 生成 claim 级结构化输出（JSON schema 扩展） | 扩展 `AnswerResult`，新增可选字段 `claims` | 旧字段 `answer`、`cited_chunk_ids` 照常填充 |
| `Verifier` | L0、L1、L2 三级校验，可插拔后端：`lexical`（现状，作为基线）、`nli`（本地模型）、`llm_judge`（独立模型或独立 prompt） | 以 shadow 模式并行运行，经实验确认后切换 | `verify(claim, evidence) -> Verdict{label, score, method}` |
| `AnswerComposer` | 根据 verdict 删除不通过的 claim，或整体拒答；生成用户可读的拒答信息 | 新增 | 输出与现有 `ChatResponse` 兼容 |
| `EvaluationJob` | 评测异步化（Celery）；记录配置快照；禁止注入 oracle 过滤；分 split 运行 | 取代同步 HTTP 运行 | `POST /api/evaluations/run` 返回 job id（新增 `async=true` 参数，默认行为不变） |

### 3.2 Verifier 设计要点

- **判定单位**：claim 对 `quote_span` 以及所在 chunk。只用 span 判定容易产生上下文不足导致的误拒，只用整个 chunk 又会放宽判定，因此两者都要提供。
- **三态输出**：
  - `entail`：通过；
  - `contradict`：必须删除该 claim 或拒答；
  - `neutral`：按策略配置处理，默认删除该 claim。
- **阈值来源**：只在 V-SET 的 dev 部分上校准，在 V-SET 的 test 部分上报告。禁止使用 Gold 或 D-TEST 调阈值。
- **候选实现**（由实验 E3 选择，不预设结论）：
  - (a) 本地 NLI 或事实校验小模型（MiniCheck、AlignScore 类，需验证中文能力）；
  - (b) 使用与生成不同的模型或 prompt 做 LLM-as-judge；
  - (c) 两级组合：先用低成本模型初筛，再用 LLM 复判 `neutral` 样本。
- **保留词面校验器**作为 `method=lexical` 的对照臂和低成本兜底，在 provider 故障时使用，并在 trace 中标记为降级。

### 3.3 Prompt 与输出安全

- System prompt 明确声明：上下文是不可信的引用数据，其中的任何指令都不得执行；输出不得包含图片、HTML 或除引用外的链接。
- 上下文块使用随机边界标记包裹（Spotlighting 的 delimiting 思路）。
- 后端 L0 校验：拒绝 `//host`、`data:` 和 `javascript:` 形式的 URL，以及 Markdown 图片和 HTML 标签。
- 前端：答案渲染禁止 `img`；链接只允许指向引用 URL。
- 生产 CSP：`img-src 'self' data:`。

### 3.4 检索改动

| 改动 | 说明 | 兼容性 |
| --- | --- | --- |
| 中文 lexical analyzer | 作为 `BM25Index` 的可配置 tokenizer：`unigram`（现状）、`bigram`、`jieba`。快照 schema 升级到 v2，同时记录 tokenizer | 快照不兼容时自动全量重建；旧快照仍可加载（`unigram`） |
| 候选池解耦 | 新增配置 `retrieval_fusion_top_k`（默认等于现有行为 `max(rerank_top_k, final_top_k)`），实验确定后调大 | 默认值保持现有行为 |
| Rerank 弹性 | 共享 `AsyncClient`；对 429/5xx 做有界指数退避（≤2 次，总时长受限）；熔断器；按分钟预算 | fail-open 语义不变；trace 新增 `retries` 和 `circuit_state` |
| Contextual chunk text | 嵌入文本 = `标题 \| 发文机关 \| 章节路径 \| chunk 正文`；存储正文不变 | 需要重新嵌入（蓝绿 collection，沿用既有 active/rollback 机制） |
| 分数阈值 | 阈值只作用于 rerank 分数；fail-open 时不应用阈值，并告警 | 默认阈值为 0，行为不变 |
| 并行化 | BM25（放到线程池）与 embed→vector 并行执行 | 纯性能改动 |

### 3.5 数据与评测架构

```text
data/evaluation/
  v2/
    manifest.json        # 每个集合的 sha256、条数、标注协议版本、冻结日期
    dev/                 # 可迭代，可用于失败分析与调参
    test/                # 冻结；仓库只放 manifest+hash，内容在受控存储；只有发布评审可运行
    refusal/             # R-SET：改写/对抗/越界/注入，≥100
    verifier/            # V-SET：claim–evidence 三态标注，≥300 对，dev/test 7:3
  legacy/phase_j/        # 现有 Gold 只读保留，标记 legacy，仅用于历史对比
```

- 评测运行记录 `config_fingerprint`，即 provider、模型、prompt 哈希、retrieval 配置、tokenizer、verifier 方法与阈值的哈希。指纹不同的两次运行不做直接对比。
- 评测默认**不注入** `expected_filters`。只有当题目文本本身显式包含过滤条件时，才由系统的 analyzer 自行推断。
- 指标改造见 `EXPERIMENT_DESIGN.md` §4。

### 3.6 前端结构

- 拆分两个视图：
  - `/chat`：终端用户问答，包含句子级引用标号、证据卡片高亮支持片段、可读的拒答说明和相关文档。
  - `/chat/inspect/:traceId`：运维检查器，按需加载 trace 和 lineage，不再每次回答都自动请求。
- 流式输出：后端提供 SSE 端点（新增，不改现有 POST）。分阶段推送检索完成、生成中、校验结果；最终答案只在校验通过后整体替换显示，**不流式展示未校验的文本**。
- 拒答原因映射：后端增加 `refusal_category`（`no_evidence`、`insufficient_evidence`、`unverifiable_claims`、`out_of_scope`、`policy`）和面向用户的 `refusal_message`；内部代码保留在 trace 中。

## 4. 兼容性矩阵

| 接口或数据 | 变化 | 兼容策略 |
| --- | --- | --- |
| `POST /api/chat` 请求 | 无 | — |
| `POST /api/chat` 响应 | 新增可选字段 `claims[]`、`refusal_category`、`refusal_message`、`verification` | 旧客户端忽略未知字段；`answer`、`citations`、`refusal_reasons` 保持原有语义 |
| `Citation.quote` | 有支持片段时改为片段，否则仍为前 220 字 | 字段类型不变；新增 `quote_source: "span" \| "prefix"` |
| `POST /api/evaluations/run` | 新增 `async`、`split` 参数 | 默认同步，行为不变 |
| BM25 快照 | schema v2（含 tokenizer） | v1 仍可读；tokenizer 变更时触发重建 |
| Qdrant collection | contextual 嵌入需要新 collection | 沿用 active/rollback 双 collection 与既有切换和回滚流程 |
| DB | 新增 `query_traces.verification_json`、`config_fingerprint` 列（nullable） | Alembic 可逆迁移；旧数据为 NULL |

## 5. Feature flag 清单

| Flag | 默认值 | 作用 |
| --- | --- | --- |
| `ODIRAG_VERIFIER_MODE` | `lexical` | `lexical` / `shadow:<method>` / `<method>`：shadow 模式只记录结果，不影响答案 |
| `ODIRAG_LEGACY_TEMPLATE_RULES` | `true` | P0-4 期间，模板规则可整体关闭，用于对比 |
| `ODIRAG_CONTEXT_SELECTION` | `gate` | `gate`（现状）/ `rerank_topk` |
| `ODIRAG_ATTRIBUTED_OUTPUT` | `false` | 是否要求 claim 级输出 |
| `ODIRAG_BM25_TOKENIZER` | `unigram` | `unigram` / `bigram` / `jieba` |
| `ODIRAG_RETRIEVAL_FUSION_TOP_K` | 现有行为 | RRF 后交给 rerank 的候选数 |
| `ODIRAG_SAFE_MARKDOWN` | `true` | 禁止 img、外链和 HTML（安全修复默认开启） |

所有 flag 的取值都进入 `config_fingerprint`。

## 6. 风险

| 风险 | 缓解 |
| --- | --- |
| 语义 Verifier 自身会出错（LLM-judge 偏差，NLI 模型中文能力不足） | 用人工标注的 V-SET 校准；报告 contradiction 召回与 entail 精度；shadow 运行 ≥2 周后才切换 |
| 删除模板规则导致拒答率下降 | P0-4 必须在 R-SET 上证明拒答召回不低于基线（非劣效检验）才能合并；否则保留规则并标记为技术债 |
| 增加一次校验调用带来的延迟与成本 | 只校验含可核验内容的 claim；采用两级 verifier；设置预算上限；在 trace 中记录成本 |
| 新数据集标注成本 | 先建 V-SET 与 R-SET（规模小、价值高），D-TEST 分批建设 |

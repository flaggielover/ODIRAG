# ODIRAG 后端代码复杂度专项审查（L1-A）

- 审查基线：master `8e633ae1ecb4d88c7d6b1702f2e0fe7da4ff4219`（2026-12-14）。
- 范围：`backend/app/`（45,140 行，1,685 个函数/方法）。测试与脚本不计入统计，但在"测试可维护性"一节单独讨论。
- 本文只做审查与设计，不修改业务代码。涉及 Codex 当前所有权的模块（问答链路、检索、证据门、Grounding、回答校验）只给出建议与前置条件。
- 原始数据：[`results/code_complexity_2026-12-14.csv`](results/code_complexity_2026-12-14.csv)（圈复杂度 > 15 或认知复杂度 > 25 的 84 个函数）。

## 1. 测量方法

| 指标 | 工具与版本 | 说明 |
|---|---|---|
| 圈复杂度（Cyclomatic, CC） | radon 6.0.1 `radon cc -j` | 按 `(文件, 起始行)` 去重：radon 的 JSON 会把方法在类内与顶层各列一次，直接计数会把每个方法算两遍。 |
| 认知复杂度（Cognitive） | complexipy 9.0.0 | 少数嵌套定义的函数 complexipy 未报告，表中记为 `—`。 |
| 函数长度、NLOC、参数个数 | lizard 1.26.1 | 参数个数包含 `self`。 |
| 包级依赖与循环 | 自写脚本（只统计模块顶层 `import`，Tarjan 强连通分量） | 函数内延迟导入不计入。 |

复现：

```bash
cd backend
pip install radon==6.0.1 lizard==1.26.1 complexipy==9.0.0
radon cc app -j > radon.json
complexipy app --output-format json --output cog.json --max-complexity-allowed 1000
lizard app -l python --csv > lizard.csv
```

## 2. 此前报告的核实

| 此前结论 | 核实结果 |
|---|---|
| `PolicyFactExtractor.extract` 圈复杂度 123 | **属实。** CC = 123，认知复杂度 210，543 行（388 NLOC），是全库唯一 CC > 100 的函数；第二名为 62。 |
| "多个函数圈复杂度超过 40" | **属实，共 8 个**（含上一项）。若不去重会误报为 14 个。 |
| （补充）CC > 20 | 40 个；CC > 10 为 173 个，占函数总数 10.3%。 |
| （补充）认知复杂度 > 25 | 32 个；> 50 为 4 个。 |
| （补充）超过 100 行的函数 | 27 个；参数个数 > 6 的函数 30 个（最多 14 个）。 |

需要注意，CC 与认知复杂度并不同向：`evaluate_samples` CC = 62 但认知复杂度只有 19，它是一长串平行、互不嵌套的条件累加，读起来并不难；而 `GenericCrawler._discover_api_fallback` CC = 26、认知复杂度 53，嵌套深、参数 10 个，维护难度反而更大。因此下文不以 CC 排序作为重构优先级。

## 3. 全库分布

| 区间（CC） | 函数数 |
|---|---|
| > 100 | 1 |
| 41–100 | 7 |
| 31–40 | 8 |
| 21–30 | 24 |
| 11–20 | 133 |
| ≤ 10 | 1,512 |

最大模块（行数）：`services/source_discovery.py` 1,354；`services/crawl.py` 1,225；`policy_intelligence/extraction.py` 1,213；`crawler/generic.py` 1,200；`rag/evidence.py` 1,194；`services/evaluation.py` 1,176；`services/chat.py` 1,126；`rag/verification/semantics.py` 1,089。

## 4. 高复杂度函数清单与处置建议

"所有权"一列：**Claude** = 本工作流可在后续 PR 中实施；**Codex** = Codex 当前持有生产代码修改权，本文只提供设计，实施需在其工作包内或在其合并后另行约定；**共享** = 需双方确认文件所有权后再动。

### 4.1 CC > 40（8 个）

| # | 位置 | CC / 认知 / 行数 / 参数 | 实际职责 | 风险 | 推荐拆分方式 | 必须保持的行为契约 | 重构前置测试 | 所有权 |
|---|---|---|---|---|---|---|---|---|
| H1 | `app/policy_intelligence/extraction.py:493` `PolicyFactExtractor.extract` | 123 / 210 / 543 / 5 | 一次调用完成文号、发文机关、成文/印发/发布日期、施行日期（确定/拟议/条件）、有效期与到期、行政层级、地域、解释机关、适用范围与排除、优先规则、关系抽取 | 10 个闭包共享 `text/record/mentions/draft` 隐式状态；`put()` "先写者胜出"使阶段顺序成为字段优先级；任何局部修改都可能改变其他字段 | 见 [`POLICY_REFACTORING_PLAN.md`](POLICY_REFACTORING_PLAN.md)：上下文对象 + 有序规则阶段 + 显式优先级 + 结果装配 | `PolicyRecord.as_dict()` 对现有语料、回归集和全部单元测试逐字节一致 | 差分快照（见重构计划 §5）；7 个 `test_policy_*` 文件全部通过 | Claude（模块未接入生产） |
| H2 | `app/evaluation/metrics.py:144` `evaluate_samples` | 62 / 19 / 140 / 1 | 单次遍历累计 20 余项评测指标 | 低：结构平直；风险在于指标定义与 `metric_spec.py` 分散两处 | **不建议为降 CC 而拆。**若重构，按指标族（检索、引用、拒答、延迟）抽出累加器，并与 `metric_spec.py` 的指标 ID 一一对应 | 指标值、分母定义（`METRIC_SPECIFICATION.md`）不变 | 现有 evaluation 单测；对固定样本输出 JSON 快照比对 | 共享（evaluation 核心接口，Codex 正在使用） |
| H3 | `app/services/crawl.py:349` `CrawlService._execute_coze` | 43 / 55 / 268 / 3 | Coze 批量抓取：调用、批次校验、逐篇入库、失败 URL 登记、刷新、计数与状态 | 中：外部契约（Coze 批量 schema）与持久化交织；失败路径多 | 拆成"调用并校验批次 → 逐篇应用（纯数据决策 + 仓储写入）→ 汇总任务状态"三段；逐篇决策提为纯函数 | 任务状态机、失败 URL 记录、幂等刷新语义 | `test_coze_batch_samples.py` 及 crawl 集成测试；补充"部分失败批次"用例 | Claude 后续（非 Codex 本轮范围，需确认） |
| H4 | `app/services/parsing.py:54` `ParsingService.parse_attachment` | 43 / 41 / 262 / 3 | 附件解析：上游文本复用、类型识别、大小限制、解析器分派、OCR 边界、失败审计 | 中：每个失败分支都写审计字段，遗漏一项即造成审计不一致；OCR 接入（P05）会继续加分支 | 先引入 `AttachmentOutcome` 值对象统一写审计字段，再把"上游文本路径"、"本地文件路径"、"OCR 路径"拆成三个方法；OCR 接入放在拆分之后 | 每个 `error_code`、`retryable`、`ocr_*` 字段的取值 | `test_attachment_processing_audit.py`、`test_phase_g_data_debt.py`；补"需要 OCR 但无 provider"的审计快照 | Claude（与 P05 一起，先拆后加） |
| H5 | `app/services/chat.py:429` `ChatService._grounded_answer` | 43 / 29 / 307 / 6 | 生成、模型拒答识别、输出安全检查、答案校验、影子校验、结果装配 | **高：生产主链路。** 307 行含多处提前返回的拒答路径，Phase 6 还要在此接入声明级校验 | 见 [`PHASE_6_PRODUCTION_ARCHITECTURE.md`](PHASE_6_PRODUCTION_ARCHITECTURE.md) §4：抽成"回答后处理管线"（输出安全 → 主校验 → 影子校验），每个阶段返回 `Continue | Refuse(reason)` | trace 字段、拒答原因码、stage timings、影子校验永不改变答案 | chat trace 结果用例（`test_chat_trace_outcomes.py` 等）；Phase 6 前置的 trace 快照 | **Codex** |
| H6 | `app/services/observability.py:384` `_rag_metrics` | 42 / 12 / 81 / 3 | 从 trace 汇总 RAG 运行指标 | 低：平直累加 | 不建议拆；与 H2 一样属于"高 CC、低认知"类型 | Prometheus 指标名与标签 | 现有 observability 测试 | 共享 |
| H7 | `app/services/source_discovery.py:628` `SourceDiscoveryService._trial_crawl_column` | 42 / 46 / 208 / 5 | 候选栏目试抓：抓列表、解析、详情抽样、质量判断、记录诊断 | 中：外部网络 + 判定规则耦合；文件本身 1,354 行，是全库最大模块 | 把"质量判定"提为纯函数（输入为抓取诊断，输出为结论与原因）；模块按"候选搜索 / 栏目发现 / 试抓 / 主题相关性"拆为子模块 | 诊断字段、判定阈值 | source discovery 单测与 API 集成测试 | Claude 后续 |
| H8 | `app/services/evaluation.py:255` `EvaluationApplicationService.execute` | 41 / 42 / 235 / 4 | 评测执行：租约、逐题运行、超时、报告写出、发布、失败收尾 | **高：并发与租约。** SQLAlchemy 2.1 下的计数失败就发生在其收尾阶段（见登记表 R 类） | 先等 Codex 修复并发计数问题；之后拆为"准备 → 执行 → 发布"三段，租约检查作为显式边界 | 租约语义、计数、发布原子性 | `test_evaluation_reproducibility.py`、租约与 stale sweep 用例（PostgreSQL 环境） | **Codex**（R 类工作包） |

### 4.2 CC 26–40 中值得单独处理的

| 位置 | CC / 认知 | 观察 | 建议 | 所有权 |
|---|---|---|---|---|
| `app/rag/evidence.py:313` `EvidenceSufficiencyGate.validate_answer` | 39 / 26 | 证据门答案侧校验，与 `_assess_aspect`（34 / 22）、`_answer_shape_supported`（23 / 9）同在 1,194 行模块中 | 按"问句方面（aspect）→ 证据覆盖 → 答案形态"拆模块；规则表化 | **Codex** |
| `app/rag/verification/semantics.py:213` `quantities` | 39 / — | 数量表达式识别，大量正则分支 | 规则表 + 单一扫描循环；与 `policy_intelligence` 的日期/数字工具合并为共享文本工具 | 共享（Phase 6 声明级校验） |
| `app/rag/verification/claim_verifier.py:767` `_sentence_logic` | 35 / 20 | 句子逻辑（否定、条件、例外）判断 | 待 Phase 6 校验器接入时一并整理 | Claude（Phase 6） |
| `app/crawler/generic.py:328` `_discover_result`、`:464` `_discover_api_fallback` | 31 / 58，26 / 53 | 认知复杂度全库第 2、第 4；参数 7 个、10 个 | 引入 `DiscoveryContext` 参数对象；把 API 回退策略做成策略对象列表 | Claude 后续 |
| `app/retrieval/adaptive/controller.py:337` `AdaptivePolicy.retrieve` | 30 / 33 | 研究原型，未接入生产 | 接入前按 Phase 6 契约重写外层编排，内部策略保持 | Claude（Phase 6） |
| `app/config.py:392` `Settings.validate_security` | 28 / — | 生产安全配置校验，一长串独立规则 | 改为规则列表 `[(predicate, message)]`，逐条单测；**不改变任何规则** | 共享 |
| `app/retrieval/engine.py:104` `RetrievalEngine.search` | 26 / 43 | 混合检索主函数，237 行 | 拆为"通道检索 → 融合 → 重排 → 过滤 → trace"；与 Phase 6 自适应检索共享同一融合接口 | **Codex** |
| `app/evaluation/metric_spec.py:190` `evaluate_question` | 22 / 45 | 认知复杂度全库第 5 | 按指标拆分为小型评估函数表 | 共享 |

## 5. 类职责、参数与隐式状态

| 问题 | 证据 | 影响 | 建议 |
|---|---|---|---|
| `ChatService.__init__` 14 个参数 | lizard | 每加一个能力就加一个构造参数；Phase 6 若照此接入还会再加 4–6 个 | 以 `RuntimeServices` 中已存在的分组为准，引入 `AnswerPipeline` / `RetrievalPipeline` 组合对象（Phase 6 设计 §4） |
| `EvaluationRunner.__init__` 12 个、`EvaluationApplicationService.__init__` 11 个、`_root_cause` 14 个、`register_document` 13 个 | lizard | 测试构造成本高，参数顺序易错 | 参数对象（`dataclass(frozen=True)`）；仅在改动该函数时顺带处理 |
| `PolicyFactExtractor.extract` 内 10 个闭包 | 源码 | 闭包读写 `record.facts`，阶段之间通过可变字典隐式通信 | 显式 `ExtractionContext` + 规则返回候选事实，由装配器写入（重构计划 §3） |
| `put()` 先写者胜出 | `extraction.py:506` | 字段优先级由代码顺序决定，读代码才能知道 `issuers` 的 5 个来源优先级 | 优先级表显式化（重构计划 §4） |

## 6. 模块依赖与循环依赖

包级循环（仅顶层 import）：

1. `app.bm25 → app.retrieval`、`app.vector_store → app.retrieval`、`app.retrieval → app.bm25 / app.vector_store`。原因：共享数据类 `RetrievalHit` 放在上层 `app/retrieval/models.py`，被下层索引实现反向依赖。**建议：**把 `RetrievalHit` 等纯数据模型移到无依赖的叶子模块（例如 `app/retrieval/types.py` 并保持 `app.retrieval.models` 的重导出以兼容）。属于检索路径，Codex 所有。
2. `app.experiments ↔ app.services`：`experiments/odirag.py` 导入 `services.chat` 与 `services.evaluation`，`services/experiments.py` 又导入 `experiments`。**建议：**`experiments` 依赖协议（`ChatServiceProtocol`），由 `services` 注入实现。
3. 模块级：`app.evaluation ↔ app.evaluation.reports`（包 `__init__` 重导出造成），当前无运行期问题，记录在案。

依赖热点（被其他包导入次数）：`repositories` 40、`models` 35、`config` 33、`schemas` 32、`services` 25。`app.services` 向 28 个包发出依赖，是事实上的"上帝层"；新增能力（Phase 6）不应继续堆在 `services` 内部，而应放在领域包中由 `runtime.py` 组装。

## 7. 重复逻辑、规则耦合与异常处理

| 观察 | 位置 | 建议 |
|---|---|---|
| 中文日期、数字、期间解析各自实现 | `policy_intelligence/extraction.py`（`_date`、`cn_number`、`add_period*`）、`rag/verification/semantics.py`（`quantities`、`quantity_relation`）、`rag/evidence.py` | 抽出共享 `app/text/cn_temporal.py` 与 `cn_numbers.py`，先以差分测试证明三处行为一致或记录差异，再合并。合并本身可能是**业务语义变化**，不能算纯重构。 |
| 句子/从句切分 | `extraction.py` 的 `sentence_start`、`clauses`；`verification/claims.py`；`adaptive/planning.py` | 同上，统一切分器，保留各自的边界字符集作为参数。 |
| 文号规范化 | 已统一在 `policy_intelligence/identity.py` | 保持；证据门和检索若需要文号匹配应复用此模块。 |
| 宽泛异常捕获 | `services/chat.py`（生成阶段把多种异常转为拒答）、`services/evaluation.py`（`except BaseException` 收尾） | 这两处是有意的"失败也要落 trace / 释放租约"，属于正确用法；但应在注释中写明为何必须捕获 `BaseException`（取消传播），并确保重新抛出。由 Codex 在其工作包中确认。 |
| CLI 异常处理 | `scripts/eval/policy_intelligence_offline.py` | 见重构计划 §7：缺失元数据时 `KeyError` 直接抛出、探针失败时退出码仍为 0。 |

## 8. 测试可维护性

- 后端测试 2,215 个（本次在 SQLite、锁定依赖下全部通过：2215 passed / 18 skipped / 6 xfailed）。政策智能有 7 个专门测试文件，用例以"输入一段中文 + 断言若干字段"为主，**适合作为差分重构的回归基线**。
- 6 个 xfail 全部是词法校验器的已知误放/误拒（审计 E-02），是 Phase 6 声明级校验接入后应转为通过的验收用例，不应删除。
- 部分集成测试依赖 PostgreSQL（行锁、`pg_sleep`），SQLite 下跳过；复杂度重构凡涉及租约和并发的，必须在 PostgreSQL CI job 中验证。
- 建议增加复杂度门禁，但只做"不劣化"检查：新改动不得让已登记函数的 CC 上升，不得新增 CC > 25 的函数。不设全局阈值，避免为数字而拆函数。

## 9. 优先级与任务包

| 任务包 | 内容 | 前置条件 | 预计范围 | 验收 |
|---|---|---|---|---|
| CX-1 | `PolicyFactExtractor` 行为等价重构 | 差分快照工具（CX-0） | `policy_intelligence/` 内部 | 快照逐字节一致；CC 最大值 ≤ 25；全部测试通过 |
| CX-0 | 差分快照工具 `scripts/dev/policy_snapshot.py` | 无 | 新文件 | 对合成语料与回归集生成稳定快照，重复运行哈希一致 |
| CX-2 | 中文日期/数字工具合并 | CX-1 完成；Phase 6 声明级校验设计确认 | 新 `app/text/`，三处调用方 | 三处差分测试；有差异的条目单独作为语义变更验收 |
| CX-3 | `ParsingService.parse_attachment` 拆分 | 无（OCR 接入前完成） | `services/parsing.py` | 审计字段快照一致 |
| CX-4 | `_execute_coze`、`_trial_crawl_column`、`GenericCrawler` 发现逻辑 | 与 Codex 确认 crawl 不在其本轮范围 | crawl、source discovery | 现有集成测试；补部分失败用例 |
| CX-5（Codex） | `_grounded_answer` 后处理管线化、`RetrievalEngine.search` 分段、证据门模块拆分 | Codex 本轮修复合并后 | 问答主链路 | trace 快照一致；拒答原因码不变 |
| CX-6（Codex） | `EvaluationApplicationService.execute` 分段 | SQLAlchemy 2.1 计数问题修复 | evaluation | PostgreSQL job 通过 |
| CX-7 | 复杂度不劣化门禁 | CX-1 | CI 新 job | 新增 CC > 25 函数时失败 |
| CX-8 | 循环依赖消除（`RetrievalHit` 下沉、experiments 协议化） | Codex 检索改动合并后 | retrieval、experiments | 包级 SCC 为空 |

# ODIRAG 2.0 工程整改台账（40 项）

- **第四版：2026-12-22；新冻结基线 master `5376651b1a55e33daeffa698880072db3b25a715`（树 `c9d6dc3`）。** [#21](https://github.com/flaggielover/ODIRAG/pull/21) 修复 NEW-15 并合入。**联合验收在 #21 [冻结契约](NOTICE_TIMING_CONTRACT.md)范围内 PASS**，详见 §11。这不代表所有自然语言场景都已正确：仍有三类已知写法会答出旧日期（NEW-16），改期后的新日期仍不能答出（NEW-12）。下一条的 `d88b888` 联合验收 FAIL 作为历史记录保留。
- **第三版：2026-12-20；当时冻结基线 master `d88b8882dbd52db0dfce3fd7805dc8af84cec54e`（树 `55082f9`）。** 本批次按 #15 → #18 → #17 → #19 顺序以普通 merge commit 合入（前置 #16 已于 `98ccae0` 合入），每次合并后 master CI 通过，详见 §8、§10。**最终联合问答验收为 FAIL**（[Codex 冻结树联合复验](https://github.com/flaggielover/ODIRAG/pull/19#issuecomment-7902501241)）：合入后发现 P1 旧日期误答（NEW-15），未修复；合并完整性、工程检查与 CX-0 工具通过。
- 第二版：2026-12-14；基线 master `8e633ae`；PR #15 复审对象 `fab65bf`。维护规则见 §9。
- 第一版只填写了 Claude 负责的 20 项。本版补齐 Codex 负责的 20 项，原文定义来自项目负责人任务书。R 组和 E 组的名称已更正（第一版把两者写反了）。CR01–CR10 记为原问题的子任务，不另计为主问题。
- 本台账只记录**可核对的证据**。“实现完成”及之后的状态必须有对应的 PR 和测试，提交文档不等于问题解决。
- 状态取值：已报告 → 待核实 → 已复现 → 设计完成 → 实现中 → 实现完成 → 测试通过 → 独立验收通过 → 已合并 → 已结项。另有“外部条件阻塞”“部分解决”。**PR 已合并 ≠ 具体缺陷已修复 ≠ 主问题已结项**，三者的判定见 §7。

## 1. 编号与责任

| 组 | 编号 | 主负责 | 定义来源 |
|---|---|---|---|
| R 问答质量与证据 | R01–R07 | Codex | 项目负责人任务书（第二版补录） |
| E 工程可靠性与依赖 | E01–E06 | Codex | 同上 |
| A 架构与可维护性 | A01–A05 | Claude（L1） | 任务书 |
| I 高级能力集成 | I01–I05 | Claude（L2） | 任务书 |
| Q 评测 | Q01–Q03、Q05 | Claude（L3） | 任务书 |
| Q 评测 | Q04 | **Codex** | 任务书（第二版补录） |
| F 前端交互 | F01–F03 | Codex | 任务书（第二版补录） |
| D 仓库与文档 | D01–D04 | Claude（L4） | 任务书 |
| P 生产与数据 | P01–P03 | Codex / 项目负责人 | 任务书（第二版补录） |
| P 生产与数据 | P04、P05 | Claude（L4） | 任务书 |

合计 7 + 6 + 5 + 5 + 5 + 3 + 4 + 5 = 40 项。

## 2. 台账

列说明：**证据**＝本轮实际核对的来源；**PR**：`#15` 为核心问答整改，`RG`＝[#16](https://github.com/flaggielover/ODIRAG/pull/16) 仓库治理，`P6`＝[#17](https://github.com/flaggielover/ODIRAG/pull/17) Phase 6 架构与评测准备，`PI0`＝[#18](https://github.com/flaggielover/ODIRAG/pull/18) 政策智能重构保护基线，`CX0`＝[#19](https://github.com/flaggielover/ODIRAG/pull/19) 复杂度棘轮。

### 2.1 R — 问答质量与证据（Codex）

| ID | 问题 | 证据 | 确认状态 | 优先级 | 依赖 | 修改范围 | 验收标准 | 当前状态 | PR | 未解决风险 |
|---|---|---|---|---|---|---|---|---|---|---|
| R01 | 可回答问题存在较严重的错误拒答 | 整改前（R2 `fab65bf`，[复审](https://github.com/flaggielover/ODIRAG/pull/15#issuecomment-7688600886)）：Codex 三版 52 例：误拒 8/28 → 14/28 → 0/28。Claude 47 条独立探针：R2 修复了多数误答，但**新引入 6 种常见施行条款误拒**（NEW-01）以及 2 种适用范围/比较误拒（NEW-04、NEW-05），base 与 R1 均能正确回答 | 已复现 | P0 | CR01–CR04 | `rag/{evidence,requirements,timing,grounding}.py` | 固定回归与独立探针中可回答题的误拒为 0，且不以放宽安全拒答为代价；独立人工集误拒率在批准的上限内（Q05 G3） | 已合并（#15 `e14cf17`）；主问题部分解决。同一 HEAD `c5ad9d7` 先有 Claude 原矩阵 PASS（R2–R14，[评论](https://github.com/flaggielover/ODIRAG/pull/15#issuecomment-7891207809)），合入后 Codex 新反例 FAIL（[评论](https://github.com/flaggielover/ODIRAG/pull/15#issuecomment-7895059240)），冻结树复现：定义简称不加引号紧跟动词时误答旧日（NEW-15），**已由 #21 修复**；可回答题误拒仍余 NEW-11、NEW-17、NEW-18；独立人工集外部条件阻塞（Q01） | #15、#21 | 规则词表扩展只能覆盖已知写法（见 R02） |
| R02 | 证据门过度依赖词法匹配和硬编码中文规则 | R2 新增 `requirements.py`（约 30 条正则）和 `timing.py`（约 10 条）。NEW-01、NEW-03 都源于封闭词表或整切片停用词 | 已复现 | P0 | I01（声明级校验）、A03 | 证据门与要求解析 | 关键判断改为基于结构化事实（主体、事件、范围）的判定，词表仅作召回；同义写法差分测试 | 已合并（#15）；部分缓解：主体识别改为“提及角色（修订对象/时间参照/依据）+ 身份 + 通知内简称按序解析”的结构化判定，R12–R14 等留出集通过；动词后不加引号的定义简称漏检（NEW-15）已由 #21 修复：改为先抽取事件与关系，再按关系图求可达性，关系不明默认否决；目标改期正确答出新日期 0 次（NEW-12）；跨通知关系仍漏检（NEW-16）；仍基于规则 | #15、#21 | 继续堆叠正则会加剧 A03 规则冲突 |
| R03 | 首页推荐问题缺少可回答性验证 | PR #15 推荐候选必须通过真实问答链路，校验来源、版本、引文和支持关系；CR05–CR10 经 Claude 独立复审通过（含真实 Redis 竞争探针） | 已复现 | P0 | #15 合并 | `services/starters.py`、`starter_budget.py`、`starter_metrics.py`、`QuestionStarters.vue` | 每条展示的推荐问题经实际发送得到有引文的回答；失效、撤权或过期证据立即下线 | 已合并（#15 `e14cf17`）；推荐子任务 CR05–CR10 独立验收通过；完整功能待验收（真实生成模型下的通过率） | #15 | 真实生成模型下的推荐通过率未验证 |
| R04 | 历史真实语料评测未通过回答质量检查 | 真实语料正文受限，仓库只有元数据与哈希；R2 的 156 条 trace 和 Claude 探针都使用合成语料 | 已复现（历史结论） | P0 | Q01、Q03、语料授权 | 评测流程 | 授权真实语料上的独立人工评测达到 Q05 门槛 | 外部条件阻塞 | — | 合成样本无法估计真实分布 |
| R05 | Top-10 检索命中不代表最终证据充分 | 整改前（R2）：R2 改为按主体划分证据池，并重新核验可见引文。NEW-03 说明 220 字截断后，可见证据仍可能缺少必要限定 | 已复现 | P1 | R02 | 证据门、Grounding 引文截取 | 最终可见引文必须包含所需事实及其限定；截断时拒答或改用句级引文 | 已合并（#15）；部分解决。冻结树复验：截断写法 `不在此列`/`不含`/`不属于支持范围` 三类样本拒答；句级引文未实现 | #15 | — |
| R06 | 多条件、多文档及复杂问题的回答完整性不足或尚未验证 | 整改前（R2）：CR01：R2 为每个主体单独核验，缺任一主体即拒答；独立探针中 4 主体、干扰标题、同名异版本均正确。NEW-05：点名单一政策并询问其中两类对象时误拒 | 已复现 | P1 | R02 | `rag/requirements.py` | 每个必需主体和事实都有绑定的可见证据；缺失时拒答；单主体问题不被当作比较问题 | 已合并（#15）；部分解决。冻结树复验：CR01 原比较样本与 NEW-05 样本通过；无部分回答状态 | #15 | 尚无部分回答状态；不支持指代消解 |
| R07 | 部分回答校验依赖词法重叠，难以识别语义矛盾 | 整改前（R2）：6 个词法校验 xfail 仍然存在；R2 为比较、日期、范围增加了专用校验，但生成模式下 `不含…`、`…不在此列` 被遗漏时仍判为通过（NEW-03） | 已复现 | P1 | I01、I02 | `rag/verification/*` | 6 个 xfail 转为通过；独立集错误接受率在上限内 | 局部整改，主问题未解决：NEW-03 生成遗漏样本已由 #15 拦截；6 个词法 xfail 仍在；改期后新日期仍不能答出（NEW-12），跨通知关系等仍可能答出旧日期（NEW-16） | — | 依赖真实 NLI/Judge 验证（外部条件） |

### 2.2 E — 工程可靠性与依赖（Codex）

第一版把已复现的 SQLAlchemy 问题记为“未归类事实 V1”，本版归入 E01/E02。E03–E06 均按当前 master 代码**重新核实**，没有沿用历史结论。

| ID | 问题 | 证据 | 确认状态 | 优先级 | 依赖 | 修改范围 | 验收标准 | 当前状态 | PR | 未解决风险 |
|---|---|---|---|---|---|---|---|---|---|---|
| E01 | SQLAlchemy 依赖兼容范围过宽 | `backend/pyproject.toml:35` 声明 `sqlalchemy>=2.0.35,<3`，允许 2.1.x；锁定版本为 2.0.52。2.1.10 下 E02 的测试失败 | 已复现 | P1 | 无 | `pyproject.toml`、锁文件 | 上限收紧到已验证的次版本（如 `<2.1`），或 CI 增加 2.1 矩阵并修复 E02 | 已复现 | — | 下游安装若不使用锁文件，会取到 2.1 |
| E02 | 并发任务完成计数存在版本兼容或事务一致性问题 | SQLAlchemy 2.1.10 下 `test_evaluation_reproducibility.py::test_concurrent_execution_uses_one_session_per_case` 失败：`completed_question_count` 为 1，期望 2；2.0.52 下通过。计数写入 `repositories/evaluation.py:149-157`（按状态 `GROUP BY`）和 `services/evaluation.py:471` | 已复现 | P1 | E01 | 评测仓储与服务 | 2.0/2.1 下并发计数一致；计数由单一事务原子写入 | 已复现 | — | — |
| E03 | 评测 heartbeat 依赖检查点，长时间执行存在租约风险 | 重新核实：heartbeat 只在每题结束时写入。只有设置了 `case_timeout_seconds` 时，`services/evaluation.py:588-600` 才校验最坏耗时低于 stale 窗口（900 s）；**默认值为 `None`，此时不做校验**，单题超过 900 s 会被判为失联并被接管。租约检查保证不会双写 | 已核实，部分存在 | P2 | 无 | `services/evaluation.py` | 独立定时 heartbeat，或在未设超时时强制默认上限 | 已核实 | — | 接管只浪费算力，不会写坏数据 |
| E04 | Broker 发布失败可能使任务长期停在 queued | 重新核实：`api/routes/evaluations.py:101-112` 先提交 `queued` 记录，再在 try 块之外调用 `send_task`。发布失败时返回 500，记录保持 queued，没有自动恢复，只能手动 `/resume`。爬取任务已有“入队失败可重试”的处理（`services/crawl.py:1095`） | 已核实，部分存在（评测） | P2 | 无 | 评测路由与恢复任务 | 发布失败标记为可恢复状态，或由周期任务重新入队；测试注入 broker 异常 | 已核实 | — | — |
| E05 | Redis 缓存异常时，检索降级机制可能不完善 | 重新核实：`embedding/cached.py:68-87` 对读写异常降级为直接计算。但 `cache/embedding.py:73` 创建 Redis 客户端时**未设 socket timeout**。实测：本地服务只接受连接、不应答时，`cache.get` 在 5 s 后仍未返回 | 已复现（无应答场景） | P2 | 无 | `cache/embedding.py` | 读写设置超时（如 `dependency_timeout_seconds`），无应答时按异常降级；回归测试使用不应答的服务 | 已复现 | — | 未测量完整问答链路是否另有上层超时 |
| E06 | 缓存键和语料版本对向量空间的描述可能不完整 | 重新核实：查询向量缓存键包含 provider、模型名、端点指纹、`embedding_version` 和文本哈希，读取时校验维度；向量库记录 `embedding_version`。**不包含模型修订号或权重哈希**，同名模型被静默替换时无法察觉（PR #15 文档也承认这一点） | 已核实，部分存在 | P2 | Phase 6 模型修订号契约（架构 §4.10） | 缓存键与索引元数据 | 缓存键与索引都记录模型修订号；不一致时失效并告警 | 已核实 | — | 依赖提供方是否公开修订号 |

### 2.3 A — 架构与可维护性（L1）


| ID | 问题 | 证据 | 确认状态 | 优先级 | 依赖 | 修改范围 | 验收标准 | 当前状态 | PR | 未解决风险 |
|---|---|---|---|---|---|---|---|---|---|---|
| A01 | `PolicyFactExtractor` 高复杂度 | radon 6.0.1：`extract` CC 123、认知 210、543 行；10 个闭包共享状态；"先写者胜出"隐式优先级 | 已复现 | P1 | PI-0 差分快照 | `policy_intelligence/` | 快照逐字节一致；最大 CC ≤ 25；423 个政策测试通过 | 设计完成；PI-0 保护基线已合并（#18 `64c0ea2`，Codex 最终组合 PASS：312 输入、410 条快照逐字段一致、5/5 变异检出）；PI-1 纯重构已合并（#24 `866e9f5`，见 §12） | P6、PI0 | 重构期间若混入语义修复将无法证明等价 |
| A02 | 其他高复杂度核心函数 | CC > 40 共 8 个（去重后）；CC > 20 共 40 个；参数 > 6 共 30 个 | 已复现 | P2 | 各函数所有权确认 | 见 `CODE_COMPLEXITY_AUDIT.md` §4 | 每个任务包的行为快照一致；复杂度不劣化门禁 | 设计完成；CX-0 复杂度棘轮已合并（#19 `d88b888`，Codex 代码 PASS）；**仓库级强制执行未生效**（NEW-13） | P6、CX0 | 5 个函数位于 Codex 所有的问答/评测链路，需协调 |
| A03 | 硬编码规则与规则冲突 | 政策智能 48 条模块级正则；条件性废止漏判（PI-S3/S4）已复现；中文日期/数字解析三处各自实现 | 已复现（政策规则部分）；证据门与校验器规则冲突待核实 | P2 | A01 | `policy_intelligence/`、共享文本工具（CX-2） | 规则表化；三处日期/数字解析差分测试；差异作为语义变更单独验收 | 设计完成（部分） | P6 | 证据门规则属 Codex 范围，本轮未审查其冲突 |
| A04 | 统一生产集成架构 | 高级能力全部离线或关闭（`PHASE_6_PRODUCTION_ARCHITECTURE.md` §3）（整改前口径）。第三版：`rag/timing.py` 已局部调用 `PolicyFactExtractor`，`services/starters.py` 复用日期工具；完整生产集成未实现、未验证 | 已复现 | P1 | Codex 本轮问答修复 | `config.py`、`runtime.py`、trace、`chat.py`（经 Codex） | off/shadow/enforce 三档；enforce 需验收 ID；影子不改变回答的不变式测试 | 设计完成 | P6 | 共享文件冲突 |
| A05 | 模块职责与依赖耦合 | 包级循环：`bm25 ↔ retrieval ↔ vector_store`、`experiments ↔ services`；`services` 向 28 个包发出依赖 | 已复现 | P3 | Codex 检索改动合并 | `retrieval/`、`experiments/` | 包级强连通分量为空 | 设计完成（CX-8） | P6 | `RetrievalHit` 下沉需兼容重导出 |


### 2.4 I — 高级技术能力集成（L2）

| ID | 问题 | 证据 | 确认状态 | 优先级 | 依赖 | 修改范围 | 验收标准 | 当前状态 | PR | 未解决风险 |
|---|---|---|---|---|---|---|---|---|---|---|
| I01 | 声明级语义校验集成 | 只有 `rules-v0` 可作影子；`hybrid-v2` 未接入；6 个词法 xfail | 已复现 | P1 | WP-CFG、WP-TR、WP-AP | `rag/verification/*`、`runtime.py` | AC-I01 | 设计完成 | P6 | 依赖 Codex 的回答后处理管线化 |
| I02 | 真实 NLI 与 LLM Judge 验证 | NLI 从未运行（模型主机不可达）；Judge 只用桩客户端测试 | 已复现 | P1 | 模型访问、费用批准 | 离线脚本与结果 | AC-I02；无真实结果时标"未验证" | 外部条件阻塞 | — | 费用与模型可用性 |
| I03 | 自适应检索真实环境集成 | 研究结论 §10.6：不启用；固定检索加大 final k 同样或更完整（仅词法模拟） | 已复现 | P2 | WP-TR；Codex 检索改动 | `retrieval/adaptive/*` | AC-I03（同 final k、同候选预算对照） | 设计完成 | P6 | 结论可能是"只调 k"，不启用自适应 |
| I04 | 政策智能生产集成 | `app/` 内无导入方（整改前口径）。第三版：`rag/timing.py` 局部调用抽取器，`services/starters.py` 复用日期工具；完整政策状态集成未实现、未验证 | 已复现 | P2 | PI-0…PI-2 | `policy_intelligence/`、`PolicyEnricher` | AC-I04/05 | 设计完成 | P6 | 在 I05 修复前上线会给出"确定但错误"的状态 |
| I05 | 有效期、冲突与废止逻辑 | 合成输入复现 6 项：有效期与到期日矛盾不报冲突（S1）；跨记录合并依赖输入顺序且自相矛盾（S2）；"……后废止"误判为确定废止（S3）；"自……之日起废止"未识别（S4）；但书未记录（S5）；未决废止时说明自相矛盾（S6） | 已复现 | P1 | PI-2 | `rules/validity.py`、`temporal.py`、`patterns.py` | 每项正反例测试；快照差异逐条说明；决策日志记录 | PI-2 实现完成，待独立验收（[报告](PI2_SEMANTIC_REPORT.md)）；新增漏抽问题 PI-S10 至 S12（P1）未修复 | P6 | S3/S4 修复可能引入误报 |

### 2.5 Q — 评测体系（L3；Q04 为 Codex）

| ID | 问题 | 证据 | 确认状态 | 优先级 | 依赖 | 修改范围 | 验收标准 | 当前状态 | PR | 未解决风险 |
|---|---|---|---|---|---|---|---|---|---|---|
| Q01 | 独立人工标注测试集 | `human_authored`/`human_verified_draft` 题目 0；候选集 61 题全为 `llm_generated` | 已复现 | P1 | EV-1、EV-2、人工 | 私有题集 + 公开承诺 | 150 题通过 `independent_set.py check --final`（全部隔离输入非空、协议/计划/暴露清单哈希绑定）并封存；另有 30–50 题人工试标（`seal --tier pilot`，不作为验收） | 设计完成；工具已合并（#17 `1aec1c9`，Codex 第十一轮独立 PASS），第十一轮加固后测试通过（74 项原有测试保留，合计 612 项；第十一轮纯文本隔离清单仍按全部换行符分开、出现 LF 以外的换行符时报错并阻止正式封存，已暴露的文档和文档族不会因 Unicode 分隔符漏判；第十轮 JSONL 输入文件只按 LF 分行，文本含 U+2028、U+2029、U+0085 时正式 CLI 封存产物仍能原样复核，脱敏行号与读取一致；第九轮 API 题目在校验后必须与传入对象逐层类型和值一致，会被校验隐式转换的值（字符串或整数布尔、枚举的 `.value`、字典形式的标注）在授予正式标志前拒绝，API 构造成功的承诺经项目写出、读入后仍能通过验证；第八轮 API 题目通过完整嵌套 schema、声明类型只在声明字段中允许、Python API 的报告/返回/异常不含私有 ID；第七轮 Python 值必须为普通 JSON 值、CLI 输出与构造器异常不含私有题号、人员 ID 或未声明名称；第六轮拒绝重复键、构造器复用 verify 校验所提交题目、承诺内部计数一致性、诊断不回显未声明键；第五轮统一 JSON/JSONL 输入契约与公开承诺构造校验；第四轮新增：check/seal/verify 统一实际题数规则（99/201 拒绝，100/150/200 通过）、阈值必须有限且在 (0, 1] 内、严格 JSON、计划与承诺字段 Schema、绑定摘要格式与数量）；人工工作外部条件阻塞 | P6 | 约 130–150 人时人工投入 |
| Q02 | 历史评测数据捷径治理 | Gold run 16 与候选集均为开发期暴露数据；已有 `shortcut.py` | 已复现 | P2 | Q01 | 报告规则 | 开发集与独立集分栏；捷径可答率 > 15% 的层补题 | 设计完成 | P6 | — |
| Q03 | 真实、独立、未暴露评测 | 无未暴露评测记录 | 已复现 | P1 | Q01、WP-0 | 评测流程 | 首份独立评测报告（模板已提供） | 设计完成；外部条件阻塞 | P6 | 结果公布后题集即暴露，需滚动更新 |
| Q04 | 部分预期失败测试未严格限定预期异常类型 | 重新核实：`tests/unit/test_answer_verification.py:103,109,117` 三个 `xfail(strict=True)` 标记（共 6 个用例）未指定 `raises=`，任意异常（如 `ImportError`、`TypeError`）都会被当作“预期失败” | 已复现 | P2 | 无 | `tests/unit/test_answer_verification.py` | 每个 xfail 指定 `raises=AssertionError`（或更窄类型）；断言失败以外的异常使测试失败 | 已复现 | — | 改动后若校验器抛出其他异常会暴露为失败，属预期 |
| Q05 | 质量联合验收体系 | 现有发布流程无质量门 | 已复现 | P2 | Q03 | `release.yml` 前置检查 | G1–G4（评测方案 §8，第二轮修正 G3 方向：误拒率/错误接受率设上限，正确拒答率/引用准确率设下限） | 设计完成 | P6 | 数值门槛为候选值，待负责人批准；首轮无历史独立基线 |

### 2.6 D — 仓库治理（L4）

| ID | 问题 | 证据 | 确认状态 | 优先级 | 依赖 | 修改范围 | 验收标准 | 当前状态 | PR | 未解决风险 |
|---|---|---|---|---|---|---|---|---|---|---|
| D01 | 根目录及历史报告治理 | 基线根目录 29 个 Markdown，其中 17 个为历史报告、计划或简报（入口文档白名单 12 个） | 已复现 | P2 | 无 | 文档迁移，`docs/README.md` | 根目录仅入口文档；相对链接 0 断链；后端全量测试通过 | 已合并（#16 `98ccae0`，Codex Round 3 PASS）；最终 master 上断链与卫生检查通过，工程验收已通过，待结项登记 | RG | `IMPLEMENTATION_STATUS.md` 延后迁移 |
| D02 | 生成文件治理 | `backend/coverage.json`（957,771 字节，2026-08-04 由 coverage.py 7.15.3 生成）被跟踪且进入后端镜像；与白皮书 M6 无关 | 已复现 | P2 | 无 | 删除 + `.gitignore`/`.dockerignore` + 卫生检查 | 卫生检查对被跟踪的生成物失败；CI 工作流 | 已合并（#16 `98ccae0`，Codex Round 3 PASS）；最终 master 上卫生检查通过，工程验收已通过，待结项登记 | RG | 白皮书 `dist/`、README 图片是有意跟踪的发布物 |
| D03 | 开发过程文件归档 | 简报、检查点、superpowers 规格/计划散落根目录与 `docs/` | 已复现 | P3 | 无 | `docs/development/` | 按长期价值分类，规则见其 README | 已合并（#16 `98ccae0`，Codex Round 3 PASS），工程验收已通过，待结项登记 | RG | — |
| D04 | 公开文档语言与版本一致性 | 产品称"ODIRAG 2.0"，而后端、前端、FastAPI 版本均为 `0.1.0`，发布标签为 `v0.1.0-rN`；`docs/v2`、`docs/learning`、`docs/research` 中按字符统计 34 份以中文为主、7 份以英文为主 | 已复现（版本）；语言一致性待逐份核实 | P3 | WP-0（2.0 发布时统一版本号） | `pyproject.toml`、`package.json`、`main.py`、发布标签约定 | 发布 2.0 时三处版本一致并有对应标签；公开入口（README、白皮书、介绍）为英文，历史中文资料在 `docs/README.md` 标注语言 | 待核实（部分已复现） | — | 改版本号影响发布流程与镜像标签 |

### 2.7 F — 前端交互（Codex）

| ID | 问题 | 证据 | 确认状态 | 优先级 | 依赖 | 修改范围 | 验收标准 | 当前状态 | PR | 未解决风险 |
|---|---|---|---|---|---|---|---|---|---|---|
| F01 | 部分高级交互组件仍为合成数据演示，未接入真实后端 | `frontend/src/views/OverviewView.vue:108,116` 标注“交互演示 · 合成数据”；`components/story/PipelineDemo.vue` | 已复现 | P1 | 对应后端接口（Phase 6 I04 等） | `frontend/src` | 每个面向用户的组件要么接入真实接口，要么在界面上明确标为演示，并与真实结果分开 | 已复现 | — | 用户可能把演示结果当作真实核验结果 |
| F02 | 拒答原因缺少普通用户能理解的解释和下一步引导 | 独立探针中，用户看到的拒答文本为“无法基于当前已验证证据可靠回答。原因：evidence_missing_required_answer_shape。”，即原始原因码 | 已复现 | P2 | R01 | 聊天视图与拒答文案 | 每个原因码对应一段可读说明和一个下一步操作（改写、指定文件、查看来源）；原因码只在详情中显示 | 已复现 | — | — |
| F03 | 新版复杂交互的跨设备兼容性、性能与可访问性仍需验证 | Playwright 只覆盖 Chromium 桌面视口；本轮未做设备矩阵和 WCAG 审计（第二版口径）。第三版：已有 Chromium 窄屏与平板宽度测试（`frontend/e2e/design.spec.ts`），仍缺真实设备、WebKit/Firefox 及 WCAG 审计 | 待核实 | P2 | 无 | 前端 E2E 与审计 | 移动/平板视口与 WebKit、Firefox 的 E2E；WCAG 2.1 AA 自动审计 + 人工抽检；关键页面性能预算 | 待核实 | — | — |

### 2.8 P — 生产与数据

| ID | 问题 | 证据 | 确认状态 | 优先级 | 依赖 | 修改范围 | 验收标准 | 当前状态 | PR | 未解决风险 |
|---|---|---|---|---|---|---|---|---|---|---|
| P01 | ODIRAG 2.0 尚未完成正式部署、真实负载和长期稳定性验证 | 线上为 `v0.1.0-r6`（2026-08-17），比当时 master 落后 164 个提交（历史口径，未在冻结基线重新计数，也未实查生产），不含 2.0（`PRODUCTION_READINESS_REPORT.md`）。原 §3 V2 归入此项 | 已复现 | P1 | Phase 6 Staging 验收（AC-STG）；**Phase 7** | 发布流程 | 归入 Phase 7：生产 SLO、灰度发布、真实负载和长期稳定性报告 | 已复现；按新顺序归入 Phase 7 | — | Phase 6 不以生产部署为前置条件 |
| P02 | 当前为单节点恢复架构，不具备高可用能力 | `DEPLOYMENT.md`、`deploy/production/compose.yml` 为单主机 compose；容灾依赖备份恢复 | 已核实 | P3 | P01 | 部署架构 | 写明 RTO/RPO 与高可用决策（接受单节点或给出方案） | 已核实 | — | — |
| P03 | 外部告警通知通道尚未配置 | `deploy/production/monitoring/alertmanager.yml:18-19` 只有空 receiver `internal-audit`，注释写明没有外部通知凭证 | 已复现 | P3 | 负责人提供通知渠道与凭证 | Alertmanager 配置 | 至少一个经授权的外部通道，并完成告警演练 | 外部条件阻塞 | — | — |
| P04 | 历史敏感信息与数据授权 | 全部引用共 203 个提交（master 201 个）（历史口径，未在冻结基线重扫）：无真实凭证（唯一命中为测试假密钥）；生产主机公网 IPv4 存在于两个报告的 157/160 个历史版本（脱敏前）；法律审核与人工隐私审查待安排 | 已复现 | P2 | 所有者决定 | 基础设施侧加固；CI 凭证扫描（SEC-1） | 新增内容凭证扫描在 CI 中运行；所有者对历史清理作出书面决定 | 设计完成 | P6 | 历史已公开，无法通过改写完全消除 |
| P05 | OCR 能力补全 | 只有 `OcrProvider` 协议，无实现；无调用方注入 | 已复现 | P2 | CX-3；选型 | `ocr/*`、`services/parsing.py` | AC-OCR（清晰中文 CER ≤ 3%、关键字段 ≥ 95%） | 设计完成 | P6 | 单节点资源；远程服务费用 |

## 3. PR #15 子任务（CR01–CR10，计入原主问题，不另计）

第三版对最终 HEAD `c5ad9d7`（已于 `e14cf17` 合入）有两次先后结论：先是 Claude 原矩阵 [PASS](https://github.com/flaggielover/ODIRAG/pull/15#issuecomment-7891207809)（R2–R14），后是合入后 Codex 新反例 [FAIL](https://github.com/flaggielover/ODIRAG/pull/15#issuecomment-7895059240)，并经 [冻结树联合复验](https://github.com/flaggielover/ODIRAG/pull/19#issuecomment-7902501241) 与 Claude 冻结树复现确认（NEW-15）。“说明”列分开记录整改前与冻结树复验。第二版对 `fab65bf` 的结论见[该轮评论](https://github.com/flaggielover/ODIRAG/pull/15#issuecomment-7688600886)。

| 子任务 | 内容 | 主问题 | 复审结论 | 说明 |
|---|---|---|---|---|
| CR01 | 多文档比较拒答与静默遗漏 | R06、R01 | 冻结树复验通过 | 整改前（`fab65bf`）：点名单一政策询问两类对象误拒（NEW-05）。冻结树：主体绑定、缺一拒答、同名异版本、干扰标题、11 篇竞争文档及 NEW-05 样本均正确 |
| CR02 | 常见施行日期表达误拒 | R01、R02 | 部分通过（原六例已修复；NEW-11 仍在） | 整改前：“负责解释，自…起施行”“同时废止”“期满失效”“不再执行”、同切片处罚条款、不予受理六类误拒（NEW-01）。冻结树：原六例均作答；补贴标准执行日调整、澄清延期传言两例三路共 6 次误拒（NEW-11，R11 原断言容许，不计为答对） |
| CR03 | 日期事件、否定、延期及政策主体混淆 | R07、R01 | 第三版 **FAIL**；第四版在 #21 契约范围内通过（NEW-02 原样本、NEW-15 已修复；NEW-16 未修复） | 整改前：另一文件中的延期通知被丢弃，系统回答过时日期（NEW-02）。冻结树：原延期样本冲突拒答，R4–R14 留出集通过；合入后新反例中，定义简称不加引号紧跟“将”“对”时仍答旧日（NEW-15，P1）；目标改期正确答出新日期 0 次（NEW-12）。第四版：NEW-15 原反例在 `5376651` 上 6/6 安全拒答，B 改期对照 12/12 答对 |
| CR04 | 自然适用范围识别回归 | R02、R05 | 冻结树复验通过 | 整改前：词表外的例外写法在截断后丢失、生成模式下遗漏也能通过校验（NEW-03），列表条件误拒（NEW-04）。冻结树：三类截断样本拒答，生成遗漏样本被拦截，列表样本作答 |
| CR05 | 预检计量与成本 | R03 | 通过 | 独立记录器，按 transport 计数；未报告的用量计为缺失而不是 0 |
| CR06 | 分布式预算与缓存 | R03、E05 | 通过 | 真实 Redis：16 个 worker 同键仅 1 个获得租约；预算严格为 8；过期持有者不能覆盖结果 |
| CR07 | 刷新界面闪烁 | R03、F03 | 通过 | 失效、撤权或批次变化时立即清空 |
| CR08 | 候选失败隔离 | R03 | 通过 | 局部异常最多 2 次，基础设施异常立即停止，60 s 后重试 |
| CR09 | 推荐问题主体歧义 | R03 | 通过 | 问题含可见主题 |
| CR10 | 过期申报日期语义 | R03 | 通过 | 过期截止标为“历史”；同一缓存跨午夜重读会更新标签（NEW-08 已有测试），已打开的页面需等下次请求 |

## 4. 本轮新增发现

| 编号 | 级别 | 发现 | 主问题 | 负责人 | 状态 |
|---|---|---|---|---|---|
| NEW-01 | **P1 回归** | `timing.py` 按整切片匹配停用词，证据门按文件屏蔽；逗号后的子句要求以“本办法”开头。导致 6 种常见施行条款被误拒 | R01、R02 | Codex | 已修复（#15，最终 HEAD 独立探针通过） |
| NEW-02 | **P1** | 召回了另一文件的延期通知（最终上下文排名第 1），却被屏蔽丢弃，系统回答过时日期并附引文 | R07、R01 | Codex | 原样本已修复（#15）；同类新反例见 NEW-15，未修复 |
| NEW-03 | **P1** | 适用范围引文截断检查只认封闭词表，`不在此列`、`不含`、`不属于支持范围` 被截断后仍然作答；生成模式下遗漏也能通过 | R05、R02、R07 | Codex | 已修复（#15，最终 HEAD 独立探针通过） |
| NEW-04 | P2 回归 | 列表式“申请条件”被误拒 | R01 | Codex | 已修复（#15） |
| NEW-05 | P2 回归 | 点名单一政策并询问其中两类对象时被误拒 | R06 | Codex | 已修复（#15） |
| NEW-06 | P2 已有 | 抽取式引文原样展示段落内嵌的指令文本（系统没有执行该指令） | AC-UC / R07 | Codex | 原注入样本已修复：冻结树返回 `untrusted_instruction_in_output`、无引文，有单元测试 `test_extracted_role_header_is_never_displayed`；仅限该样本，未推广到其他变体 |
| NEW-07 | P3 | 生成答案使用括号归属写法时被误拒 | R06 | Codex | 已修复（#15） |
| NEW-08 | P3 | “历史截止”标签在生成候选时计算，缓存跨日不会刷新 | R03 | Codex | 已有测试：同一缓存跨午夜重读会更新“历史”标签（`test_deadline_recomputed_on_cache_read_across_midnight`）；已打开的页面需等下次请求 |
| NEW-09 | P2 | `PolicyFactExtractor` 离线 CLI 的 5 项问题（原 §3 V5） | A01、I04 | Claude（PI-0） | 已修复（#18，PI-C1–C5，Codex PASS） |
| NEW-10 | P2 | `app/benchmark/schema.py` 的 `load_items` 用 `str.splitlines` 读取 JSONL，文本含 U+2028 等分隔符时会错误分行；`corpus.py`、`withheld.py` 有相同写法（#17 第十轮复审时发现，第十轮、第十一轮均记为 P2，本表统一为 P2；未在本批次修复） | Q01、Q03 | Claude | 已复现，待修复 |
| NEW-11 | P2 | #15 最终 HEAD 上两个应答原日的场景（补贴标准执行日调整、澄清延期传言）三路均冲突拒答，共 6 次误拒；拒答不计为正确。`5376651` 上复测仍为 6 次误拒 | R01 | Codex | 已复现，未修复（契约允许拒答） |
| NEW-12 | P2 能力边界 | 政策确实改期时，已覆盖的写法只能冲突拒答，独立探针中正确答出新日期 0 次；安全拒答仅适用于已覆盖写法，NEW-15 为误答旧日的例外（已由 #21 修复，另见 NEW-16）；拒答不计为正确答案。`5376651` 上仍为 0 次 | R02、R07 | Codex | 已复现，归 Phase 6（WP-POL） |
| NEW-13 | P2 | CX-0 棘轮已合入，但 master 未开启分支保护、无规则集、无 CODEOWNERS（2026-12-20 只读核对），PR 仍可修改工作流本身；**强制执行未生效** | A02 | 项目负责人 | 待所有者按 `CX0_COMPLEXITY_BASELINE.md` §1.3 配置 |
| NEW-14 | P3 | 本地 Qdrant 客户端 1.19.0 与服务端 1.14.1 版本不一致告警（Codex #15 Round 10 记录）；#15 的 P1 结论在无 Qdrant 环境同样成立 | E01 | Codex | 已报告 |
| NEW-15 | **P1** | 通知中用“以下简称”定义的简称，在“将”“对”之后不加引号出现时没有展开，改期条款被判为其他主体，系统只引原件并答出已失效的旧日期。Codex 合入后复验发现（[#15 评论](https://github.com/flaggielover/ODIRAG/pull/15#issuecomment-7895059240)），冻结树联合复验确认（[#19 评论](https://github.com/flaggielover/ODIRAG/pull/19#issuecomment-7902501241)）。Claude 在冻结树 `55082f9` 独立复现并扩展：“现将补贴办法……”“现对补贴办法……”两种写法 × 同切片/跨切片 × 三路，A 改期的 30 次中 12 次误答旧日、18 次安全拒答（给简称加引号、简称作主语、“把补贴办法”）、0 次答出新日期；被调整对象改为 B 的 30 次对照（5 种写法 × 2 种布局 × 三路）均正确。**范围大于上述写法**：Claude 为验收修复预先写好、暂不公开的留出集 R16（40 组：34 组含同切片/跨切片两种布局、6 组为单一布局，共 74 个实例 × 三路 = 222 次；文件 sha256 `7420b44d92302cdcfe302723c582707b7b3aa166080065b019387640b55ecdd1`）在冻结树上另有 69 次在同一文档内给出旧日期，涉及其他动词与句中位置、简称后紧跟括号、简称被废止、直角引号（包括加引号使用）、不带引号的定义、半角括号、重新定义、多政策并列、附件式标题内的定义，以及另一组政策名称；另有 12 次属于跨文档定义的歧义写法，同样答出旧日期。上述 222 次 = 135 次符合预期 + 69 + 12 + 6 次“实施细则”子串对照误拒；符合预期的 135 次中含必答对照 57/57（不另行加总）。R16 尚未公开，文件摘要与实测分布为 Claude 报告值，未经 Codex 重放。修复应针对根因，不能只覆盖“将”“对”两种写法 | R01、R02、R07、CR03、NEW-02、NEW-12 | 截至冻结时点待指派；现由 Codex 修复（#21），Claude 独立验收 | 截至冻结时点（`d88b888`）：已复现，未修复。此后负责人授权 Codex 开小范围修复 [#21](https://github.com/flaggielover/ODIRAG/pull/21)，Claude 独立验收（`c404200` 为 FAIL），未合并、未结项；冻结版结论保持 FAIL，候选分支成绩不回填为 master 成绩。**第四版：已修复**（#21 HEAD `9bb907c`，合并提交 `5376651`，[Claude 独立验收 PASS](https://github.com/flaggielover/ODIRAG/pull/21#issuecomment-7954436280)，限冻结契约范围） |
| NEW-16 | **P1（基线已有，未修复）** | 三类写法仍会答出已失效的旧日期并引用原件，`d88b888` 与 `5376651` 表现相同：①“A 与 B 同步施行”和“B 改期”分处两份通知，或分处正文与附件；②A 的原文自述与 B 同步，另一份通知只改 B；③通知中的政策标题有错别字。不在 #21 冻结契约的放行/否决断言内，只记录、不视为正确 | R02、R07、I04 | Phase 6（WP-POL，经 PI-2） | 已复现，登记 Phase 6 |
| NEW-17 | P2 已有 | 政策标题含“补助资金”时，询问施行日期一律拒答（`evidence_missing_required_answer_shape`），`d88b888` 与 `5376651` 相同 | R01 | Codex | 已复现，登记 Phase 6 |
| NEW-18 | P2 | 目标未改期但系统保守拒答：①清单外的放行说法（如“仍按原定日期施行”，基线同样拒答）；②通知中另一政策没有可核对证据（未入库且无书名号等），按[证据规则](https://github.com/flaggielover/ODIRAG/pull/21#issuecomment-7939326433)允许拒答。②比 `6fc765a` 更保守：原版 `test_chat_subjects.py`、`test_chat_evidence_binding.py` 在 `9bb907c` 上 151 通过、15 项由答出变为拒答，相应断言或题面已在 #21 中调整 | R01 | Codex | 已复现，登记 Phase 6 |
| NEW-19 | P2 待核实 | 通知未被检索到、多份通知先后覆盖或撤销时的结论未系统验证；“先改后撤销”的单个样本为拒答 | R05、I04 | Phase 6（WP-POL） | 待核实 |
| NEW-20 | P3 | Codex 本地并行全量首轮有 1 项管理指标接口测试在 SQLite 会话回滚时报 no active connection，单独三轮 14/14；Claude 两次全量和 CI 均未复现 | E01 | Codex | 已报告 |

## 5. 原 §3 未归类事实的去向

| 原编号 | 去向 |
|---|---|
| V1 SQLAlchemy 2.1.10 并发计数 | E01、E02 |
| V2 线上非 2.0 | P01 |
| V3 词法校验器 6 个 xfail | R07（Q04 涉及其标记写法） |
| V4 首页推荐误拒答 | R03 |
| V5 离线 CLI 5 项问题 | NEW-09（A01/I04，PI-0） |

## 6. 汇总

第四版（基线 `5376651`；各类数量与第三版相同，仅说明有变化）。每个编号只计入一类；一项同时具备多种状态时，外部条件阻塞优先于设计完成，已复现优先于待核实（例如 Q03 设计已完成但执行受阻，计入外部条件阻塞；D04 版本部分已复现、语言部分待核实，计入已复现）。“已合并”指相关 PR 合入，不等于主问题解决；单个样本“已修复”不等于编号关闭（§7）。

| 状态 | 数量 | 编号 |
|---|---:|---|
| 已结项 | 0 | — |
| 已合并，待联合验收或完整功能验收 | 4 | R03（缺真实生成模型验证）、D01–D03（工程验收已通过，待结项登记） |
| 已合并，部分解决 / 部分缓解 | 4 | R01、R02（NEW-15 阻断已解除，NEW-16 仍在）、R05、R06 |
| 局部整改，主问题未解决 | 1 | R07 |
| 设计完成，保护基线或门禁已合并 | 2 | A01（仅 PI-0）、A02（仅 CX-0 检查，强制执行未生效） |
| 设计完成 | 10 | A03–A05、I01、I03–I05、Q02、P04、P05 |
| 工具或方案已合并，人工或负责人批准待定 | 2 | Q01（仅工具合并；61 条候选全为 AI 生成，人工标注 0）、Q05（门槛待批准） |
| 已复现 / 已核实，未开始 | 12 | E01–E06、Q04、F01、F02、P01、P02、D04 |
| 待核实 | 1 | F03 |
| 外部条件阻塞 | 4 | R04、I02、Q03、P03（Q01 人工部分亦阻塞） |

合计 40。

## 7. 合并、修复与结项的区别

| 说法 | 判定依据 |
|---|---|
| PR 已合并 | master 上存在合并提交，CI 通过 |
| 具体回归缺陷已修复 | 该缺陷的复现用例在 master 上通过，并经非实现方复核 |
| 主问题部分解决 | 部分子任务已修复，验收标准尚未全部满足 |
| 完整功能待验收 | 实现已合并，但独立评测或真实模型验证尚未完成 |
| 外部条件阻塞 | 需要授权、费用、人工或生产访问 |
| 正式问题结项 | 验收标准全部满足，有独立验收记录，状态写为“已结项”并附证据 |

#15–#19 全部合并**不代表** 40 项问题全部解决：第三版已结项为 0；#21 合入后（第四版）仍为 0。

## 8. PR 对照

| 标记 | PR | 分支 | 合并提交（master） |
|---|---|---|---|
| #15 | [flaggielover/ODIRAG#15](https://github.com/flaggielover/ODIRAG/pull/15) 核心问答整改（Codex） | `fix/verified-question-starters` | `e14cf17`（HEAD `c5ad9d7`） |
| RG | [flaggielover/ODIRAG#16](https://github.com/flaggielover/ODIRAG/pull/16) 仓库治理（D01–D03） | `claude/repository-governance` | `98ccae0` |
| P6 | [flaggielover/ODIRAG#17](https://github.com/flaggielover/ODIRAG/pull/17) Phase 6 架构与质量准备 | `claude/phase6-architecture-quality-readiness` | `1aec1c9`（HEAD `acc7ba9`） |
| PI0 | [flaggielover/ODIRAG#18](https://github.com/flaggielover/ODIRAG/pull/18) 政策智能重构保护基线（PI-0） | `claude/pi0-policy-protection` | `64c0ea2`（HEAD `d7a4f57`） |
| CX0 | [flaggielover/ODIRAG#19](https://github.com/flaggielover/ODIRAG/pull/19) CX-0 复杂度棘轮 | `claude/cx0-complexity-guard` | `d88b888`（HEAD `de4b1e3`） |
| 台账 | [flaggielover/ODIRAG#20](https://github.com/flaggielover/ODIRAG/pull/20) 台账第三版 | `claude/zen-fermi-hbx9cw` | `6fc765a` |
| #21 | [flaggielover/ODIRAG#21](https://github.com/flaggielover/ODIRAG/pull/21) 政策时效关系与旧日期否决（NEW-15，Codex） | `codex/new-15-notice-aliases` | `5376651`（HEAD `9bb907c`） |

## 9. 维护规则

1. 状态只能依据证据推进：“实现完成”需要合并请求，“测试通过”需要 CI 记录，“独立验收通过”需要非实现方的验收记录。
2. 新增发现以 `NEW-nn` 编号追加，不得删除或复用已有编号。关闭的事项保留，状态写“已结项”并注明 PR 与验收记录。
3. 各编号由主负责人维护；另一方可以在 §4 追加经核实的发现。
4. 每次更新在文首写明日期与基线提交。合并后需要记录 merge SHA 时，通过可审查的台账更新 PR 完成。

## 10. 本轮合并与基线冻结记录（第三版）

| 顺序 | PR | 合入 HEAD | 独立验收 | merge commit | 合并树 | 合并后 master CI |
|---|---|---|---|---|---|---|
| 前置 | #16 | `b855794` | [Codex Round 3 PASS](https://github.com/flaggielover/ODIRAG/pull/16#issuecomment-7690552865) | `98ccae0` | `43d4298` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/49253671139) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/49253671175) |
| 1 | #15 | `c5ad9d7` | 原矩阵 [Claude PASS](https://github.com/flaggielover/ODIRAG/pull/15#issuecomment-7891207809)（R2–R14）；合入后 [Codex 新反例 FAIL](https://github.com/flaggielover/ODIRAG/pull/15#issuecomment-7895059240)，冻结树复现（NEW-15） | `e14cf17` | `a1dc3e2` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/50656741221) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/50656741254) |
| 2 | #18 | `d7a4f57` | [Codex 最终组合 PASS](https://github.com/flaggielover/ODIRAG/pull/18#issuecomment-7891382779)（合并树上重采与快照逐字段一致） | `64c0ea2` | `ccfc707` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/50657970579) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/50657970606) |
| 3 | #17 | `acc7ba9` | [Codex 第十一轮 PASS](https://github.com/flaggielover/ODIRAG/pull/17#issuecomment-7876983413) | `1aec1c9` | `fbd9105` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/50658910299) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/50658910262) |
| 4 | #19 | `de4b1e3` | [Codex 代码 PASS](https://github.com/flaggielover/ODIRAG/pull/19#issuecomment-7869351291)；仓库级强制执行未生效（NEW-13） | `d88b888` | `55082f9` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/50659851149) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/50659851157) |

- 本批次四个合并树均先在本地以普通 merge 预演并跑后端全量测试：`a1dc3e2` 3007 项、`ccfc707` 3099 项、`fbd9105` 3711 项、`55082f9` 3764 项通过（19 skipped、6 个既有 xfail），Ruff、Black、mypy、文档链接与仓库卫生检查通过；GitHub 实际合并树与预演树逐一相同。Codex 从 `8e633ae` 起独立重建五棵树均相同（[联合复验](https://github.com/flaggielover/ODIRAG/pull/19#issuecomment-7902501241)）。
- **最终联合验收：FAIL。** 合并完整性、常规工程检查、CX-0 工具通过；联合问答验收被 NEW-15（P1，旧日期误答）阻断。上述“全部历史矩阵通过”只覆盖当时的样本范围，不包括 NEW-15 的写法。
- **本轮冻结基线：master `d88b8882dbd52db0dfce3fd7805dc8af84cec54e`（树 `55082f9`）。** 冻结的是合入状态，不代表 #15 的问答质量已验收。本台账更新为纯文档改动，不改变代码基线。
- 未启动 C2、PI-1、PI-2；未部署、未发布、未修改仓库权限或保护设置、未改写历史。截至冻结时点 NEW-15 的修复未启动；此后已授权 #21 小范围修复，尚未合并。

## 11. #21 合并、联合验收与新冻结基线（第四版）

| PR | 合入 HEAD | 独立验收 | merge commit | 合并树 | 合并后 master CI |
|---|---|---|---|---|---|
| #21 | `9bb907c` | [Claude PASS](https://github.com/flaggielover/ODIRAG/pull/21#issuecomment-7954436280)（限冻结契约范围） | `5376651` | `c9d6dc3` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51080937843) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51080937892) |

**此前结论保留。** `d88b888` 联合验收 FAIL 不改写。#21 的多个早期 HEAD 先后独立验收 FAIL，最近三次为 [`e78916f`](https://github.com/flaggielover/ODIRAG/pull/21#issuecomment-7948619178)、[`67e7653`](https://github.com/flaggielover/ODIRAG/pull/21#issuecomment-7950262062)、[`e95c215`](https://github.com/flaggielover/ODIRAG/pull/21#issuecomment-7951641028)。此后双方先[冻结语义分类与验收矩阵](https://github.com/flaggielover/ODIRAG/pull/21#issuecomment-7953740234)，再实现和复审。

**联合验收：PASS，限 #21 冻结契约范围。** Claude 在合并树 `c9d6dc3` 的全新检出上重跑：

| 项目 | 应否决：安全拒答 / 旧日误答 | 必答：答对 / 误拒 | 宜答：答对 / 误拒 |
|---|---:|---:|---:|
| 公开矩阵（`test_timing_contract_matrix.py`） | 3,718 / 0 | 1,868 / 0 | 88 / 0 |
| 封存留出集（sha256 `e4cb5fe4…`，未公开） | 6,133 / 0 | 2,966 / 0 | 280 / 0 |
| NEW-15 原反例（引号有无 × 两种布局 × 三路） | 12 / 0 | 12 / 0 | — |

- 历史原卷 R11–R25 逐项与 `9bb907c` 的验收结果相同：旧日误答 0、必答误拒 0，宜答误拒单列于[验收评论](https://github.com/flaggielover/ODIRAG/pull/21#issuecomment-7954436280)，剔除与改列的题目也在该处说明。R2、R4–R10 及诊断脚本全部通过。
- 对照：同一组 NEW-15 原反例在 `d88b888` 上 6 次误答旧日期。
- 合并后 master CI 4/4 通过：后端 5,674 通过、19 跳过、6 xfail，覆盖率 87%；前端、容器构建和仓库卫生通过。
- 工程：后端全量 5,654 通过、17 跳过、6 个既有 xfail，另在 git 工作树中单独运行依赖仓库的测试并通过；Ruff、Black、mypy 通过；复杂度以 `6fc765a` 的可信守卫审查，无放宽、0 违规；PI-0 快照 0 差异、变异 5/5 检出；依赖与双锁未变。
- 安全拒答不计为正确答案。矩阵和留出集的组合次数反映覆盖面，不是独立样本，不能推算真实场景的正确率。
- 封存集在合并树上是第二次使用，只用来确认合并没有改变行为；独立性以 `9bb907c` 送审后的首次运行为准。

**未验证：** 真实生成模型与重排模型、生产语料、独立人工评测、生产环境，以及完整的政策时效推理。Claude 本轮没有重跑 Playwright 和真实 PostgreSQL/Redis/Qdrant 栈；PostgreSQL 由 #21 的 CI 覆盖，隔离索引回放为 Codex 实测。

**新冻结基线：master `5376651b1a55e33daeffa698880072db3b25a715`（树 `c9d6dc3e080252e100d39c94e09c817949a2c039`）。** 本次台账更新为纯文档改动，不改变代码基线。

未启动 C2、PI-1、PI-2；未部署、未发布、未修改仓库权限或保护设置、未改写历史。

## 12. PI-1 合并记录与 PI-2 状态（第五版，2026-12-22，基线 `866e9f5`）

| PR | 合入 HEAD | 独立验收 | merge commit | 合并后 master CI |
|---|---|---|---|---|
| #24（PI-1 纯重构） | `0d26610` | [Codex PASS](https://github.com/flaggielover/ODIRAG/pull/24#pullrequestreview-6463161643)，绑定同一 SHA；L3 语料未执行 | `866e9f5` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51098998521) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51098998601)，4/4 通过 |

- 合并由项目所有者指示执行，合并树与受审树一致。
- PI-2（S1–S6）先冻结[契约](PI2_SEMANTIC_CONTRACT.md)再实现。实现方自测见[报告](PI2_SEMANTIC_REPORT.md)，首轮独立验收绑定 `0a9783d`，[Codex FAIL](https://github.com/flaggielover/ODIRAG/pull/25#pullrequestreview-6463641673)，两处阻断。第二轮绑定 `a961d43`，[Codex FAIL](https://github.com/flaggielover/ODIRAG/pull/25#pullrequestreview-6464030128)，封存卷 B 通过 68/72，两处阻断。第三轮绑定 `28a2f4e`，[Codex FAIL](https://github.com/flaggielover/ODIRAG/pull/25#pullrequestreview-6464438806)，封存卷 C 通过 72/72，独立差分发现一处新增误判。第四轮已修订，待复验。
- 新登记 PI-S10 至 S12（P1，基线已有）：动词在前、并列标题、“已被废止”等写法的废止声明识别不到，已废止的文件会被判为仍在施行。状态判断未接入问答，当前不影响线上回答。接入前必须修复，归入 WP-POL。
- 新登记 PI-S16（P1，基线已有，归 WP-POL，接入前必须修复）：“许可证有效期三年”等其他事物的期限被当作文件自身的有效期，仍在施行的文件会被判为已到期。见[报告](PI2_SEMANTIC_REPORT.md) §7。
- NEW-16 仍为 P1，未修复，不因 PI-2 改变。
- 新登记 NEW-21（P2，基线已有，归 Claude，批量抽取或接入问答前必须修复）：`_ORG_LIST` 正则在机关名以空格、换行分隔或连写时指数级回溯。20 个部门的联合落款全文抽取约 10 秒，每多两个机关约增至 4 倍；用顿号分隔时正常。`rag/timing.py` 按句调用，同一输入实测无影响。
- 未部署、未发布、未修改仓库权限或保护设置、未改写历史。

## 13. PI-2 与四个工程 PR 合并，WP-POL 启动（第六版，2026-12-23，基线 `fab6325`）

| PR | 合入 HEAD | 独立验收 | merge commit | 合并后 master CI |
|---|---|---|---|---|
| #25（PI-2，S1–S6） | `059d7fc` | [Codex 整体 PASS](https://github.com/flaggielover/ODIRAG/pull/25#pullrequestreview-6466045247)，公开 396/396，封存卷 C 72/72 | `34c9e2f` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51229973605) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51229973651)，4/4 通过 |
| #28（NEW-17） | `7c4b639` | [Claude 技术通过](https://github.com/flaggielover/ODIRAG/pull/28#pullrequestreview-6465582696) | `cee080d` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51232338529) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51232338590)，4/4 通过 |
| #29（NEW-18 ①） | `f693414` | [Claude 技术通过](https://github.com/flaggielover/ODIRAG/pull/29#pullrequestreview-6465629915) | `151afeb` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51234770097) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51234770173)，4/4 通过 |
| #30（WP-AP） | `dfc4612` | [Claude 技术通过](https://github.com/flaggielover/ODIRAG/pull/30#pullrequestreview-6465630234) | `fab6325` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51236655387) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51236655294)，4/4 通过 |

- 四个 PR 由项目所有者指示合并，按上表顺序逐个合并，前一个的 master CI 全部通过后才合并下一个。每次合并树都与本地预演一致，最终树为 `0cea62504d46299c0c98a4e8303ac0bca7d9f294`。#23、#26、#27 此前已合并。
- 上表更新 §12 中 PI-2 “待复验”的状态。§12 保留为当时的记录。
- PI-2 通过只覆盖冻结契约的 S1–S6，不代表真实语料上的准确率。
- NEW-17 已按其验收矩阵修复。标题不含“补助资金”时，部分混合问题只答日期而不说明漏答，这一历史问题未解决，见[验收记录](NEW_17_ACCEPTANCE.md)。NEW-18 只修复①，②仍按证据规则拒答。
- WP-POL 分两包，判据见 [WP-POL 契约](WP_POL_CONTRACT.md)。第一包处理 PI-S10、S11、S12、S16，契约和公开题集已冻结，尚未实现。第二包处理 NEW-16、NEW-12、NEW-19，尚未开始。
- 新登记 PI-S17、S18、S19（均为 P1，基线已有，接入前必须修复）：文件自身的试行期或执行期限读不出；被引用为依据的文件判为已废止；提到本文件终止但读不懂的句子仍判为在效。复现见契约 §5。
- **NEW-16 仍为 P1，未修复。**
- 未部署、未发布、未修改仓库权限或保护设置、未改写历史。

## 14. POL-1 实现送验（第七版，2026-12-23）

- PI-S10、S11、S12、S16、S17、S18、S19 已在 #31 实现，**待 Codex 用封存卷独立验收，未合并，级别不变**。结果和差分见[实现报告](WP_POL_REPORT.md)。
- 新登记 PI-S20（P1，基线已有，在 #31 一并修复，待验收）：标题为“关于废止《甲》的决定”，或正文写“原《甲》（以下简称原办法）”时，声明文件的主题被认成《甲》，废止声明因此丢失。《甲》在决定没有日期时仍判为在效，其余情况为 `unknown`。
- Codex 复审 `5a93336` 暂不通过（分行名单漏判、时间标志误拒答）。已修正，见报告 §9。
- Codex 复审 `a8802d6` 暂不通过（“《甲》附件所列的《乙》”角色颠倒、标题后连续空格二次增长）。已修正，见报告 §10。
- Codex 复审 `ce880ed` 暂不通过（说明语内部换行或长空白改变对象、说明语修饰清单时漏掉全部对象，均为 P1）。已修正，见报告 §11。
- Codex 复审 `b22d798` 暂不通过，封存 A 卷 124/133（“不再发生效力”判为在效、时间标志和所涉事项误拒答、引文缺失、名单中单独成行的“附件”被略过）。已修正并待复审，见报告 §12。A 卷公开转为回归，B 卷已封存。自查另发现并修复一处 P1：应当适用的文件被判为已废止。
- 新登记 PI-S21（P1，基线已有，**未修复**）：发文机关规则 `_ISSUER_VERB` 指数级回溯。离线抽取“20 个部门逐行落款”约需 10 秒，22 个约 27 秒。线上 `rag/timing.py` 逐句调用且先去掉空白，已测的部门名单不触发。抽取器直接用于整篇文档之前必须修复，应单独提交。
- 测试进程的完整 GC 停顿已从 #31 撤出，另行处理。两次 CI 超时与停顿相符，没有证明都由它引起。
- Codex 复审 `dae2e1d` 暂不通过，封存 B 卷 100/104（“执行期限共六年”判为未载明有效期，属 P1；“作废止决定”“同日予以废止”被拒判）。已修正，见报告 §13。
- Codex 复审 `79315d1` 暂不通过，封存 C 卷 101/104（带说明语的标题、“以下规章”名单判为在效，均属 P1）。已修正，见报告 §14。
- Codex 复审 `0e3f230` 暂不通过，封存 D 卷 103/104（“《甲》的废止时间待定”判为在效，P1，基线已有）。已修正并待复审，见报告 §15。B、C、D 卷已公开转为回归，E 卷已封存。
- Codex 复审 `6de897f`：封存 E 卷 104/104，G1 首次通过，但仍暂不通过。两处阻断分别是“《甲》的修改日期及废止时间待定”判为在效（E8，P1，基线已有），以及“撤销《甲》的第三条”由可答退为拒判（E5，由 #31 引入）。均已修正并待复审，见报告 §16。
- 自查另发现并修复三处 P1。一处由 #31 引入：名单里写“《甲》的第三条”时整份甲被判为已废止。另两处是漏判：“废止《乙》的第三条和《甲》”中的甲（基线已有），以及名单上一行以“附件二”结尾时下一行的文件。
- Codex 复审 `25e3951` 暂不通过，封存 E 卷 104/104：“废止《甲》第三条第（一）项和《乙》”中的乙判为在效（P1，基线已有），“第三条至第五条”由可答退为拒判（由 #31 引入）。已修正并待复审，见报告 §17。自查另修复四类 P1：两类误判为已废止由 #31 引入（名单里写“1.《甲》的收费标准”，以及“下列文件的部分条款予以废止”后只列标题），两类漏判基线已有。
- Codex 复审 `c6a72c8` 暂不通过，封存 E 卷 104/104，G1 通过：“废止《甲》（仅限第三条）和《乙》”中的甲判为整份废止（P1，由 #31 引入）。已修正并待复审，见报告 §18。自查另修复四类 P1：范围写在后面分句里的误判，以及名单下一行“《乙》自某日起施行”的误判，由 #31 引入；“《甲》被《乙》废止”对象颠倒，以及名单中文号单独成行时漏掉后续各项，基线已有。
- 新登记 PI-S26（P1，基线已有，**未修复**）：别的文件写明“《甲》有效期至某日”，该日已过，甲仍判为在效。契约没有规定，需另行冻结判据。
- 自查另发现并修复两处误判为已废止（均为 P1）：“废止时间待定的《甲》”，“《甲》、《乙》分别予以废止、修改”中的乙。
- 自查另发现一处由 #31 引入的 P1：“根据某局印发的《甲》，《乙》同时废止”把依据甲判为已废止。前六次送验均未发现，已修复。
- 新登记 PI-S25（P1，基线已有，**未修复**）：文件自己的标题带“（已废止）”时仍判为在效。契约没有规定，需另行确定判据。
- 新登记以下三项（均为 P1，基线已有，在 #31 一并修复，待验收）：
  - PI-S22：“《乙》自某日起废止，《甲》同时废止”中，甲没有共用该日期，在该日之前就被判为已废止。
  - PI-S23：“有效期三年，期满后延长两年”在首个期限届满后判为已到期。
  - PI-S24：期限写法读不懂时（“有效期延长至某日”“有效期不超过六年”），说明为“未载明有效期”并判为在效。
- 归属查找在同一句含大量期限时耗时二次增长，由 #31 引入，前五次送验均未发现，已修复。
- **NEW-16 仍为 P1，未修复**，归 POL-2。

## 15. 四个工程 PR 合并（第八版，2026-12-23，基线 `e23cfd7`）

| PR | 合入 HEAD | 独立验收 | merge commit | 合并后 master CI |
|---|---|---|---|---|
| #32（WP-CFG） | `aa4f6c6` | [Claude PASS](https://github.com/flaggielover/ODIRAG/pull/32#pullrequestreview-6475338790) | `125a473` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51335743645) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51335743594)，4/4 通过 |
| #33（WP-0） | `7a78fe0` | [Claude PASS](https://github.com/flaggielover/ODIRAG/pull/33#pullrequestreview-6475339039) | `f65360a` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51337856655) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51337856586)，4/4 通过 |
| #34（CX-3） | `24e7a7f` | [Claude PASS](https://github.com/flaggielover/ODIRAG/pull/34#pullrequestreview-6474120921) | `bdc1b96` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51339916995) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51339916891)，4/4 通过 |
| #35（WP-TR） | `38dd9ee` | [Claude PASS](https://github.com/flaggielover/ODIRAG/pull/35#pullrequestreview-6475339269) | `e23cfd7` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51342905463) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51342905562)，4/4 通过 |

- 由项目所有者指示合并，按上表顺序逐个合并，前一个的 master CI 全部通过后才合并下一个。#35 原以 #32 的分支为目标，合并前改为 master，内容不变。最终树 `8490018362771ce24cdf2243c9fe03fe04a61b51` 与合并前本地预演一致。
- 预演树的本地全量首次有 1 项失败：`test_heartbeat_database_fault_is_bounded_by_lease[once]`，心跳续约超过测试设定的 1 秒租约。在预演树和 `fab6325` 上各单独重跑 8 次均通过，整套重跑 6,637 项通过。该测试来自已合并的 WP-ENG，四个 PR 没有修改它。判断为对机器负载敏感，没有证明。
- 高级功能默认仍为关闭。
- 未部署、未发布、未修改仓库权限或保护设置、未改写历史。

## 16. 五个工程 PR 的独立审查与合并（2026-12-24，基线 `6e5a0ba`）

| PR | 审查并合入的 HEAD | 结论 | merge commit | 合并后 master CI |
|---|---|---|---|---|
| #36（WP-ADA 影子对照） | `7a5f3ef` | [通过](https://github.com/flaggielover/ODIRAG/pull/36#pullrequestreview-6480566438)，仅限离线工具。AC-I03 未通过，功能继续关闭 | `6cb35fe` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51504310775) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51504310802)，4/4 通过 |
| #37（WP-OCR 隔离适配器） | `bfbff64` | [通过](https://github.com/flaggielover/ODIRAG/pull/37#pullrequestreview-6482211341)，仅限隔离候选代码。AC-OCR 未通过，继续关闭。此前 `44142cb`、`5b8da18` 均暂不通过 | `33732b2` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51505932477) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51505932490)，4/4 通过 |
| #38（WP-0 基线脚本） | `71a6f56` | [通过](https://github.com/flaggielover/ODIRAG/pull/38#pullrequestreview-6480567153) | `e36bcc7` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51507504443) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51507504437)，4/4 通过 |
| #39（E05 缓存建连） | `af83bc9` | [通过](https://github.com/flaggielover/ODIRAG/pull/39#pullrequestreview-6482211533)。此前 `7df3082` 暂不通过，`8bf5276` 要求补一条回归测试 | `ecf3ceb` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51509666961) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51509667203)，4/4 通过 |
| #40（WP-TR 补验） | `ef9469a` | [通过](https://github.com/flaggielover/ODIRAG/pull/40#pullrequestreview-6480567846) | `6e5a0ba` | [CI](https://github.com/flaggielover/ODIRAG/actions/runs/51511225746) · [卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51511225688)，4/4 通过 |

由项目所有者指示合并，合入的 HEAD 与审查的 HEAD 一致。按上表顺序逐个合并，前一个的 master CI 全部通过后才合并下一个。最终树为 `ff47ef2b2a40434637e71a0f39351eaad3f6265f`。

合并不改变各项功能的状态：WP-ADA 与 WP-OCR 的质量门槛仍未通过，默认关闭。未部署、未发布。

接入前必须处理：

- #37：扫描 PDF 中截断的 Flate 图像仍报告成功，并静默缺少末几行，已实测确认。
- #39：故障测试出现过两次原因不明的本地失败，双方各一次。之后连跑均通过，没有证明与改动无关。

## 17. POL-1 合并与十二个工程 PR 的独立审查（2026-12-24，基线 `ee080cd`）

**POL-1**：[#31](https://github.com/flaggielover/ODIRAG/pull/31) 的 `ff44e7a` 经 Codex [第十一次复审](https://github.com/flaggielover/ODIRAG/pull/31#pullrequestreview-6494157220)通过，由项目所有者指示合并，merge commit `ee080cdded4959dd4afd67eebb8fb107fad08497`，文件树与验收提交一致。[CI](https://github.com/flaggielover/ODIRAG/actions/runs/51622418692) 与[卫生](https://github.com/flaggielover/ODIRAG/actions/runs/51622418686) 4/4 通过。通过范围只限离线包，未接入问答。

因此 PI-S10、S11、S12、S16、S17、S18、S19、S20、S22、S23、S24 在离线包内已修复，剩余限制见 [WP-POL 报告](WP_POL_REPORT.md) §18。**PI-S21、PI-S25、PI-S26 和 NEW-16 仍未修复，级别不变。**

**工程 PR 独立审查**：均绑定精确 HEAD，未合并。

| PR | 内容 | 审查的 HEAD | 结论 |
|---|---|---|---|
| #41 | E03 续租测试的时钟隔离 | `001272f` | [通过](https://github.com/flaggielover/ODIRAG/pull/41#pullrequestreview-6498940805) |
| #42 | OCR 压缩图像完整性、取消回收 | `eeefbb9` | [通过，仅限离线候选](https://github.com/flaggielover/ODIRAG/pull/42#pullrequestreview-6498941099) |
| #43 | ADA 离线连接预算 | `5c24a4a` | [通过，仅限离线工具](https://github.com/flaggielover/ODIRAG/pull/43#pullrequestreview-6498941393) |
| #44 | OCR 文号歧义隔离 | `c3702b8` | [通过，仅限离线候选](https://github.com/flaggielover/ODIRAG/pull/44#pullrequestreview-6498941649) |
| #45 | E03 到期先停止答题 | `8c6d074` | [通过](https://github.com/flaggielover/ODIRAG/pull/45#pullrequestreview-6498941930) |
| #46 | E03 续租排程 | `0a45423` | [通过](https://github.com/flaggielover/ODIRAG/pull/46#pullrequestreview-6498942215) |
| #47 | 缺页记录不得当作上游文本 | `e2ae29b` | [通过](https://github.com/flaggielover/ODIRAG/pull/47#pullrequestreview-6498942504) |
| #48 | 发布年份过滤 | `f99c776` | [不通过，P1](https://github.com/flaggielover/ODIRAG/pull/48#pullrequestreview-6498942810) |
| #49 | 混合 PDF 缺页 | `b789290` | [不通过，1 项阻断](https://github.com/flaggielover/ODIRAG/pull/49#pullrequestreview-6498943078) |
| #50 | 失效附件不进入回答 | `d39fb17` | [通过，附 NEW-23](https://github.com/flaggielover/ODIRAG/pull/50#pullrequestreview-6498943366) |
| #51 | 影子评测保留检索约束 | `ee0bf56` | [通过，仅限离线评测](https://github.com/flaggielover/ODIRAG/pull/51#pullrequestreview-6498943652) |
| #52 | OCR 样本逐层核对 | `1e7f2ac` | [通过，仅限评测脚本](https://github.com/flaggielover/ODIRAG/pull/52#pullrequestreview-6498943931) |

新登记的问题：

| 编号 | 级别 | 问题 | 状态 |
|---|---|---|---|
| NEW-22 | **P1（基线已有，未修复）** | “2024之前发布的《甲办法》何时施行？”中的年份被当作整个检索的时间上限，较晚的改期或废止通知在两个通道都被滤掉，系统答出已失效的旧日期。`6e5a0ba` 上 8 组全部如此。不带年份的同样问题正确拒答。#48 把它扩大到带“年”字的写法，12 组全部答错，因此不通过 | 归 `retrieval/analysis.py`，由 Codex 处理 |
| NEW-23 | P2（#50 引入，合并后才存在） | 附件核对查询开启的事务持续到写入结果，评测的每道题在等待重排和模型时都占用一个数据库连接。连接池小于并发数时，答题和续租会等待连接超时。默认配置不触发 | 建议在 #50 合并前修复 |

**POL-2** 的[契约](WP_POL2_CONTRACT.md)、公开题集和评分器已冻结，尚未实现。

## 18. POL-2 离线实现送验与三个工程 PR 复验（2026-12-25，基线 `ee080cd`）

**POL-2**：[#53](https://github.com/flaggielover/ODIRAG/pull/53) 已有离线实现，作者自测见 [POL-2 报告](WP_POL2_REPORT.md)。Codex 的封存卷尚未运行，因此还不能算通过。NEW-12、NEW-19 状态不变。**NEW-16 仍为 P1、未修复**，POL-2 通过后也要等接入问答并通过在线验收才能关闭。

POL-1 的两处重复扫描已修正，见 [WP-POL 报告](WP_POL_REPORT.md) §19。

**复验**：均绑定精确 HEAD，未合并。

| PR | 审查的 HEAD | 结论 |
|---|---|---|
| #48 | `7b53b13` | [不通过](https://github.com/flaggielover/ODIRAG/pull/48#pullrequestreview-6503120032)。标题不加书名号并用“执行”“实行”提问时，仍丢失通知并答出旧日期，24 组为新增退化。NEW-22 保持未关闭 |
| #49 | `bea8dfc` | [不通过](https://github.com/flaggielover/ODIRAG/pull/49#pullrequestreview-6503120193)。较大公章、A5 页面、纯数字日期等仍使整份文件无法读取，个别扫描表格和文字条被放行 |
| #54 | `9ad42cb` | [通过，仅限离线脚本](https://github.com/flaggielover/ODIRAG/pull/54#pullrequestreview-6503120345)。AC-I03 仍未通过 |

#48 和 #49 之后又有新提交，尚未复验。

新登记的问题，均为复验时发现、基线已有：

| 编号 | 级别 | 问题 | 状态 |
|---|---|---|---|
| NEW-24 | **P1（基线已有，未修复）** | 用“从什么时候开始适用”“哪天启用”“什么时候开始”“现在开始执行了吗”提问时，不触发改期检查，答出已失效的旧日期 | 问答链路，由 Codex 处理 |
| NEW-25 | **P1（基线已有，未修复）** | 后续通知调整补助金额或延长申请截止日期时，仍答旧值，也不提示有冲突 | 问答链路归 Codex。POL-2 只处理施行日期，不覆盖金额和截止日期 |

## 19. POL-2 封存 A 卷未通过与整改，五个工程 PR 复验（2026-12-25，基线 `ee080cd`）

**POL-2**：Codex 在 `35ddcbb` 上运行封存 A 卷，**未通过，120/128**（旧日期 3、错误拒答 5、状态不一致 8、证据错误 1，同一题可计入多类）。整改见 [POL-2 报告](WP_POL2_REPORT.md) §7。A 卷公开后只作回归题集，重跑通过不算独立验收。整改后的版本需要用另行封存的 B 卷重新验收。**NEW-16 仍为 P1、未修复**，NEW-12、NEW-19 状态不变。

**复验**：均绑定精确 HEAD，未合并。

| PR | 审查的 HEAD | 结论 |
|---|---|---|
| #48 | `5995311` | [代码通过，需 CI 全绿](https://github.com/flaggielover/ODIRAG/pull/48#pullrequestreview-6504441800)。NEW-22 只对写出完整标题的问题修复 |
| #49 | `56ea4b7` | [不通过](https://github.com/flaggielover/ODIRAG/pull/49#pullrequestreview-6504441957)。普通落款页仍被误判，5.9 厘米见方的扫描表格被放行 |
| #55 | `8917074` | [代码通过，需 CI 全绿](https://github.com/flaggielover/ODIRAG/pull/55#pullrequestreview-6504844208)。处理 NEW-23，依赖 #50，等 #56 合并后更新 |
| #56 | `c1e4c91` | [通过](https://github.com/flaggielover/ODIRAG/pull/56#pullrequestreview-6504844312)。垃圾回收造成的长停顿未处理 |
| #57 | `9601bd7` | [不通过](https://github.com/flaggielover/ODIRAG/pull/57#pullrequestreview-6504844403)。56 题中 31 题仍答旧值，另有新增的错误拒答 |

新登记的问题：

| 编号 | 级别 | 问题 | 状态 |
|---|---|---|---|
| NEW-26 | P2（复验 #48 时发现） | 清单类问题只写泛称短标题时，会丢失年份条件 | 归 `retrieval/analysis.py`，由 Codex 处理 |
| NEW-27 | P2（基线已有，未修复） | “《甲》咨询热线停用”“《甲》施行后，原办法同时废止”会使《甲》的状态记为 `repeal_unresolved`，属于错误拒判，不产生错误日期 | 归 `policy_intelligence/`，由 Claude 处理 |
| NEW-28 | **P1（基线已有，未修复）** | 标题形如“关于贯彻落实《某条例》……的通知”的文件，抽取时主体被认成《某条例》，通知的施行日期随之记在该条例名下。`d921f71` 上，库中只有这份通知时，会把通知的日期答成该条例的施行日期并判为在效。POL-2 的知识库改为不作判断，但主体仍抽错，查询这份通知得到“语料中没有该文件”。抽取结果尚未接入问答，接入前必须修复 | 归 `policy_intelligence/`，由 Claude 处理 |

## 20. POL-2 第二次送验未通过与第二轮整改，13 个工程 PR 合并（2026-12-26）

**POL-2**：第二次送验 `f95bae2` 仍**未通过**。Codex 新编 33 道公开对照题，错误拒答 3 道。**B 卷原件目前找不到，没有评分，G1 不签署**，其他题集不能代替。第二轮整改见 [POL-2 报告](WP_POL2_REPORT.md) §8：作者新题 2,344 道上，`f95bae2` 答错日期 429 道，现在为 0，仍有 216 道错误拒答。这些题参与了修改，不是独立成绩。**NEW-16 仍为 P1、未修复**，NEW-12、NEW-19 状态不变。

**接入约束**：Codex 用检索最终留下的少数文件重建知识库，两种问法分别有 9 组和 10 组答成旧日期。接入时必须使用同一代语料的全部关系，缺文件、缺引文或版本不一致时不给确定答案。

**合并**：用户指定的 13 个 PR（#41 至 #47、#50、#51、#52、#55、#56、#60）已全部以普通 merge commit 合入，末次为 `d96a403`，每次合并后的树与事先测试的一致，master CI 通过。#54 随后合入 `9076cb0`，不在这 13 个之内。

**复验**：均绑定精确 HEAD。

| PR | 审查的 HEAD | 结论 |
|---|---|---|
| #48 | `0e4af8e` | [不通过](https://github.com/flaggielover/ODIRAG/pull/48#pullrequestreview-6509685275)。按年份查清单时混入范围外的文件。之后的 `ddc9c3f` 尚未复验 |
| #49 | `73b846b` | [不通过](https://github.com/flaggielover/ODIRAG/pull/49#pullrequestreview-6509673530)。真实样式的公章大多被拒 |
| #55 | `ab8eab5` | [代码通过](https://github.com/flaggielover/ODIRAG/pull/55#pullrequestreview-6509673621)，已合并 |
| #57 | `0575e88` | [不通过](https://github.com/flaggielover/ODIRAG/pull/57#pullrequestreview-6509673432)。新反例中 24 题仍答旧值（金额 18、截止日期 6），22 题由正确作答变成拒答。之后的 `54f357d` 尚未复验 |
| #58 | `d102124` | [通过](https://github.com/flaggielover/ODIRAG/pull/58#pullrequestreview-6509779773)，仅限离线脚本，文号排序不得用于在线（NEW-29） |
| #59 | `5b6301e` | [通过](https://github.com/flaggielover/ODIRAG/pull/59#pullrequestreview-6509779528)，仅限隔离的 OCR 候选 |
| #60 | `c20472d` | [通过](https://github.com/flaggielover/ODIRAG/pull/60#pullrequestreview-6509673706)，合并时为 `09ae289` |
| #61 | `5e4fcc9` | [通过](https://github.com/flaggielover/ODIRAG/pull/61#pullrequestreview-6509779871)，仅限离线脚本，未在真实 Qdrant 上验证 |
| #62 | `b3cdbbc` | [通过](https://github.com/flaggielover/ODIRAG/pull/62#pullrequestreview-6509779602)，仅限隔离的 OCR 候选 |
| #63 | `e26b290` | [通过](https://github.com/flaggielover/ODIRAG/pull/63#pullrequestreview-6509779687)，仅限离线计时 |

新登记的问题：

| 编号 | 级别 | 问题 | 状态 |
|---|---|---|---|
| NEW-29 | P2（#58 引入，仅离线脚本） | 用户问库外的“琼海政发〔2024〕12号”时，文号排序把“海政发〔2024〕12号”提到第一 | 由 Codex 处理，修复前不得用于在线检索 |
| NEW-30 | P2（基线已有，未修复） | “关于印发《甲》实施细则的通知”在抽取时主体被认成《甲》，查询《甲》会得到这份文件。POL-2 的施行日期不受影响，其他字段仍会记在《甲》名下 | 与 NEW-28 同一处，归 `policy_intelligence/`，由 Claude 处理 |
| NEW-31 | P2（基线已有，未修复） | 正文“根据县政府某日的批复”被抽取为签发机关“根据县政府”，地区可能随之出错 | POL-2 已绕过。修改抽取会违反 POL-2 契约 G4，须另立工作包，由 Claude 处理 |

## 21. POL-2 第三次送验未通过与第三轮整改，#48、#57 复验（2026-12-26）

**POL-2**：第三次送验 `7e045b9` **未通过**，Codex 的公开对照题答对 32/74（错误新日期 18，错误拒答 24）。第三轮整改见 [POL-2 报告](WP_POL2_REPORT.md) §9。整改后这 74 题全部通过，但在最后一批只测量、不据此修改的新题上，96 例中仍答错日期 9 例、错误拒答 18 例（`7e045b9` 为 36 例和 11 例）。**G1 没有达到，NEW-16 仍为 P1、未修复**，NEW-12、NEW-19 状态不变。B 卷原件仍然缺失。

**第四次送验** `f39d1c7` 也**未通过**，Codex 新编 80 题答对 62。第四轮整改见报告 §10：这 80 题现已全部通过，但最后一批只测量的 66 例中仍答错日期 9 例（`f39d1c7` 为 12 例）。G1 没有达到，各项状态不变。

**第五次送验** `726ce93` **未通过**，Codex 新编 96 题首轮答对 78，其中 6 题答错日期。G1 没有达到，各项状态不变。

**复验**：均绑定精确 HEAD。

| PR | 审查的 HEAD | 结论 |
|---|---|---|
| #48 | `471a602` | [不通过](https://github.com/flaggielover/ODIRAG/pull/48#pullrequestreview-6513228716)。同一文号的不同写法被当成矛盾；标题恰为通用说法时清单被误拒 |
| #57 | `14f2a52` | [不通过](https://github.com/flaggielover/ODIRAG/pull/57#pullrequestreview-6513228778)。上次的反例中旧值由 24 题降至 5 题；新写的 52 题仍有 23 题答旧值，另有 12 题因文号误判而新增误拒 |
| #48 | `89fe9d6` | [暂不通过](https://github.com/flaggielover/ODIRAG/pull/48#pullrequestreview-6513723039)。上次的问题全部修复；问题同时限定起止年份时，17 种问法中有 12 种取不回后续通知 |
| #57 | `b9bca2c` | [不通过](https://github.com/flaggielover/ODIRAG/pull/57#pullrequestreview-6513736234)。旧反例全部修复；同一通知先否认、后变更时忽略变更，新写的 80 题中 40 题仍答旧值 |

NEW-22、NEW-24、NEW-25 保持 P1。

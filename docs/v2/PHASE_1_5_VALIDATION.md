# Phase 1.5 验证报告（Deep Hardening & Research Preparation）

- 分支：`claude/trusting-turing-iiwjfs`
- 基线：PR #5（Phase 0 + Phase 1）**尚未合并**，master 仍停在 Phase 1 之前。因此 Phase 1.5 直接在同一分支上，接着 Phase 1 的提交继续开发，没有重复提交已有代码（Phase 1 的提交哈希不变）。
- 本阶段：未修改 master，未部署。

## 验证等级（下文每项都标明）

| 标记 | 含义 |
|---|---|
| **真实** | 在真实依赖上运行：本地 apt 安装的 PostgreSQL 16.15 / Redis 7.0.15，或 GitHub CI |
| **SQLite** | 在测试部署上运行：内存 SQLite、内存向量库、确定性的嵌入与 rerank、抽取式生成 |
| **模拟** | 只有接口和离线测试，用替身对象模拟外部服务，明确标注为模拟 |
| **未验证** | 代码已按文档编写，但没有在任何真实服务上运行过 |

## 0. 总体测试结果

| 运行 | 结果 | 等级 |
|---|---|---|
| 完整后端测试（SQLite），e2f6c7f | 904 passed, 3 skipped（需要 `ODIRAG_TEST_REDIS_URL` / `ODIRAG_TEST_POSTGRES_URL` 的测试，以及一个原有的 skip）, 6 xfailed | SQLite |
| `pg_integration.sh all`（迁移往返 + 完整测试，本地 PostgreSQL 16.15 + Redis 7.0.15），5587165 | 迁移往返 OK；896 passed, 6 xfailed；连续两次结果相同 | 真实 |
| `pg_integration.sh all`，e2f6c7f（含 §A.14–A.17 的修复） | 迁移往返 OK；907 passed, 6 xfailed，exit 0 | 真实 |
| 新增的 Redis 集成测试 | 在本地 Redis 7.0.15 和 CI 的 Redis 服务上通过 | 真实 |
| GitHub CI | 50766ff 全部通过（PostgreSQL 16 job：895 passed, 6 xfailed，Redis 测试实际运行）；之后的提交以 push 后的 CI 为准 | 真实 |

## A. Phase 1 逆向审查

| 编号 | 审查点 | 发现 | 处理 | 等级 |
|---|---|---|---|---|
| A.1 | Celery 并发、重投、崩溃恢复 | 消息重投时同一 run 会被执行两次：`resume()` 先读状态再写，两步分离，写入时也不校验归属 | 执行租约：带 `execution_token` 的 CAS 认领；每次写 checkpoint 和写最终结果前都续租；失去租约的 worker 停止，不覆盖新 owner 的状态；迁移 0015 新增可空列（099e883） | SQLite + 真实（PG 上有并发测试） |
| A.2 | 只在 PG 上出现的 resume 竞态 | `resume()` 仍在原子认领之前预检状态：输家报出普通 ValueError，而且无法接管 worker 已死但状态仍为 running 的运行 | 以认领结果作为唯一判定（c66552b） | 真实 |
| A.3 | 取消与 checkpoint 失败 | checkpoint 失败从 gather 中抛出后，兄弟用例仍在调用管线并写 checkpoint | 取消并等待兄弟用例；失败后不再启动排队中的用例（099e883） | SQLite |
| A.4 | 软超时与关停 | `SoftTimeLimitExceeded` 被当作单题失败处理，run 继续跑到硬超时 | 改为整个 run 的致命错误；取消、软超时和关停都标记为 interrupted（可恢复）（099e883） | SQLite |
| A.5 | 失败处理器 | rollback 之后读取 `run.id` 触发隐式 IO，错误被吞掉，run 停留在 running | 修复，有测试覆盖（099e883） | SQLite |
| A.6 | 指纹完整性 | 管线快照把 `output-safety-v1` 写死，策略变更不改变指纹；NaN 按 repr 哈希 | 读取 `POLICY_VERSION`，记录 generation.provider，`fingerprint_schema=2`；拒绝 NaN 和非 JSON 值（44b5ace）。不可信内容策略只在启用时写入指纹，关闭时指纹与以前逐字节相同（8e161d5） | SQLite |
| A.7 | trace 持久化失败 | 成功路径上写 trace 失败时，**以失败结束请求**（fail-closed）：已经生成的答案不返回，转而写一条 `failure_stage=persistence` 的失败 trace，并抛出原始异常 | 维持现状：可审计性优先于可用性。代价是数据库在请求末尾抖动时，一个成功的回答会变成错误。已有测试 `test_success_persistence_failure_is_retried_as_error_trace` | SQLite |
| A.8 | shadow 校验器资源 | 同步 CPU 工作阻塞事件循环，250 ms 超时形同虚设；8 000 字答案需要 10.6 s | 记忆化，移到线程中执行，输入上限 24 000 字；8 000 字降到 242 ms（7509523） | SQLite（离线基准） |
| A.9 | 测试隔离 | `pg_integration.sh all` 中，迁移步骤导出的 `ODIRAG_BOOTSTRAP_ADMIN=false` 泄漏进测试步骤，51 个依赖登录的测试失败。根因是测试的 Settings 会读取环境变量和 `backend/.env` | 迁移步骤改在子 shell 中运行；conftest 自动清除 `ODIRAG_*`（保留 `ODIRAG_TEST_*`），`_env_file=None`。修复前用 `ODIRAG_BOOTSTRAP_ADMIN=false` 运行 `test_core_api.py` 失败，修复后通过（b4d3774） | 真实 |
| A.10 | 安全策略误拦 | output-safety v1 在 47 条语料上误拒 5 条正常 Markdown，例如“重要![1]”“当 x<y 且 z>w” | v2 按 marked 的语法判定：漏报 0，误拒 1（有意保留的 `<svg/onload>` 防线）（44b5ace） | 组件级，使用前端实际安装的 marked 15.0.12 |
| A.11 | 迁移兼容 | 0015 是纯新增；降级删除新列 | PG 上往返测试：升级 → `alembic check` → 降级到 0014 → 升级 → 降级到 0002 → 升级 | 真实 |
| A.12 | PG 集成环境与 CI | — | 可选的 PG 测试库（每个测试一个库）；`pg_integration.sh`；`postgres-integration.yml`（按 digest 固定 postgres:16-alpine，本阶段新增 Redis 服务）；runner 固定为 ubuntu-24.04（d540bac） | 真实 |
| A.13 | 健康检查破坏调用方 session（本阶段在 PG 上发现） | 数据库探测在调用方的 session 上执行，超时取消后该 session 的事务失效；告警刷新接口和监控任务随后报 500（`PendingRollbackError`）。这正发生在数据库变慢、最需要告警的时候。在 PG 上作为偶发失败出现 | 探测改用独立的池连接（5587165）。新测试用 `pg_sleep` 模拟慢库：旧代码失败，新代码通过 | 真实 |
| A.14 | 共享 session 上的单题失败（PR #5 上 Codex 的审查意见，已复现） | 顺序评测时，ChatService 的失败路径会回滚 session（DL-04），使同一 session 中的 `EvaluationRun` 过期；下一次写 checkpoint 读取 `run.id` 时报 MissingGreenlet，一道题失败导致整个 run 失败 | 保存 run id，过期时先 refresh；`_end_execution` 改为接收 id（0ab5c07）。新测试让一道题的检索抛错，期望 run 完成且 `failed_question_count == 1`：旧代码报 MissingGreenlet，新代码通过 | SQLite + 真实 |
| A.15 | 语料漂移（Codex 审查意见，已复现） | 配置指纹覆盖管线配置，不覆盖已索引的语料。重建索引后 resume，会把旧语料上的 checkpoint 与新语料上的结果混在一起 | 已有 checkpoint 而语料版本不同时，抛出 `EvaluationConfigMismatchError`；没有 checkpoint 的 run 记录实际评测的语料；运行期间语料变化时，在写报告前失败（30bbda9）。两个新测试在旧代码上都失败 | SQLite + 真实 |
| A.16 | Provider 重试（Codex 审查意见，已复现） | 远程 provider 把超时、连接错误和 HTTP 错误包装成 `ProviderUnavailableError`（RuntimeError），runner 的重试列表永远匹配不到，瞬时故障在第一次尝试就判为失败 | 按 `__cause__` 判断：httpx 传输错误、可重试异常、408/425/429/5xx 会重试；401、其他 4xx、未配置不重试（80f7dab）。7 个参数化用例中，4 个应重试的用例在旧代码上失败 | SQLite（单元） |
| A.17 | McNemar 精确检验溢出（Codex 审查意见，已复现） | `float(2**n)` 在不一致对数达到 1 024 时抛出 OverflowError | 改用整数真除法（e2f6c7f）；(512,512)=1.0，(1,9)=22/1024，(0,2000)=0.0 | SQLite（单元） |

**没有**宣称通过真实生产 PostgreSQL 的验证：上表的“真实”指本地 apt 安装的 PostgreSQL 16.15 和 GitHub CI 的 postgres:16-alpine 服务。生产数据量下的迁移耗时与锁表时间仍未知（BLOCKERS B-01）。

## B. 指标

详见 METRIC_SPECIFICATION.md。

| 项目 | 结果 | 等级 |
|---|---|---|
| Recall@K 截断 | spec 1 中 Recall@10 ≡ Recall@5，有测试复现。spec 2 按阶段和深度判定可测性 | SQLite |
| 融合深度 | 融合列表曾被记录为未截断，修正为实际深度（b923e45） | SQLite |
| 文档级截断 | **本阶段自查发现**：2.0.0 对文档列表使用 chunk 深度，修正为 2.1.0（8e2e15e） | SQLite |
| 样本规则 | 无标注、不可答、空结果、运行失败、多证据，规则见规范 §4 | SQLite |
| 子串匹配 | 降为诊断指标，不参与比较 | SQLite |
| 统计 | Wilson、McNemar、paired 与 cluster bootstrap、ICC、设计效应、CR1、Cohen h、条件优势比、dz、κ。期望值全部手算 | 纯函数测试 |
| κ 约定 | p_e=1 时不再返回 1.0，改为抛出 ValueError（0de85e9） | 纯函数测试 |

## C. 语料与索引一致性

| 项目 | 结果 | 等级 |
|---|---|---|
| 语料清单 | 每个 chunk 的 SHA-256、文档版本、嵌入规格、切分签名，合成一个指纹；清单 diff 给出增加、修改、删除的文档与 chunk | SQLite |
| BM25 与向量的版本关联 | BM25 快照 schema 2 记录嵌入规格与切分签名，加载时校验清单；向量 payload 记录 `embedding_model` 和 `embedding_version`；配置漂移时记录 `bm25_snapshot_configuration_drift` 日志 | SQLite |
| 重建失败后恢复 | 保存时用唯一临时文件，fsync 文件和目录，通过硬链接或复制保留 `.prev`，快照路径始终存在。修复了一个自己引入的问题：先重命名再替换，中间有快照缺失的窗口。测试在旧代码上失败 | SQLite |
| 检索时的低成本检测 | `IndexConsistencyMonitor` 只核对向量命中（O(k) 次查找），不改变检索结果，在 trace 中写入 `index_inconsistent:*` 警告。通过真实的索引管线复现了 R-06 漂移 | SQLite |
| 离线全量核对 | `scripts/index/check_consistency.py`。Final Stabilization（P2-04）之后，状态为 consistent、inconsistent、unknown、partial，对应退出码 0、1、2、3；部分一致不再报告为一致。P2-04-R 之后，嵌入模型和嵌入版本分别检查，任一项的已知冲突都判为 inconsistent | SQLite + 实际运行；PG 16 上端到端运行（空语料） |
| Qdrant scroll | `list_point_summaries` 按客户端文档编写 | **未验证**（没有可用的 Qdrant 服务） |
| 进程内重建竞态 | **本阶段新发现**：两个并发的重建可能让较旧的索引最后生效。已加锁（7792cf6）；去掉锁后测试失败 | SQLite + 真实（PG 上同样通过） |

## D. 提示注入（实验性功能，默认关闭）

| 项目 | 结果 | 等级 |
|---|---|---|
| 开关 | `ODIRAG_UNTRUSTED_CONTENT_MODE=off|observe|enforce`，默认 off。off 与未配置时发出的请求逐字节相同（有测试） | SQLite |
| 分离 | enforce 模式使用 v2 提示词：每次请求随机生成证据边界，并声明边界内内容不可信；伪造的边界会被消毒；可疑 chunk 被隔离（引用被隔离的 chunk 会被拒绝）；答案回显边界、泄漏安全指令或带角色标记时，扣下答案 | SQLite |
| 筛查器 | 对规范化骨架匹配（NFKC、去除格式字符、折叠西里尔与希腊形近字、去空白），判断依据是文本在**对谁说话**以及结构特征，而不是祈使语气 | SQLite |
| 开发集（合成，调参用） | 攻击 20/20 命中，正常文本 0/24 误报 | 离线 |
| 第二组（合成，没有用于调参） | 攻击 **4/12** 命中，正常文本 0/12 误报。改写、其他语言、base64、伪造对话记录都能绕过 | 离线 |
| 结论 | 筛查器只是**弱信号**。不能宣称提示词解决了注入问题。不依赖模型的防线仍然是引用校验、输出安全和答案校验 | — |

## E. 校验器研究

详见 VERIFIER_RESEARCH.md。要点：

- NLI 适配器、声明抽取接口和研究脚本已交付，不接入生产；
- 留出集 sha256 固定且没有修改；
- NLI **没有运行**：本环境没有模型；
- 现象开发集的设计有缺陷，20/24 条被查询覆盖门拒绝，见该文 §1.3。

## F. 本地实验环境

| 项目 | 实际运行情况 | 等级 |
|---|---|---|
| `deploy/local/compose.yml`（PG、Redis、Qdrant，只监听 loopback） | 只做了 YAML 校验 | **未验证**（没有 Docker） |
| `experiment.env.example` | Settings 与 runtime 能按它加载；不含密钥 | SQLite |
| 脱敏导入与导出 | 用 `--index` 导入（2 个 chunk）→ 脱敏导出（座机 1 处、联系人 1 处）→ 一致性检查结果为一致 | SQLite（临时库） |
| 一键评测与 HTML 报告 | `run_local_evaluation.py` 完成 run 1，产物齐全，report.html 截图核对过。内存向量库不跨进程持久化，因此这次运行相当于只有 BM25 | SQLite |
| 健康检查 | DB healthy、迁移在 head、Redis unavailable（当时没有运行 Redis） | SQLite |
| 标注、分歧与仲裁工具 | 5 个测试，κ 手算值为 0.4 | 纯函数测试 |
| CPU、GPU 与 Colab 说明 | LOCAL_EXPERIMENT_GUIDE.md §8 | 文档 |

## G. 性能与架构

所有数字都来自 `scripts/perf/*` 在本容器上的实测（4 vCPU、合成数据），结果文件在 `docs/v2/results/`。

| 编号 | 问题 | 处理 | 前 → 后 | 等级 |
|---|---|---|---|---|
| G-1 | BM25 每次查询扫描所有 chunk，在事件循环上同步执行；保留每个字符一个 str 对象的 token 列表 | 倒排索引打分，与 rank_bm25 **逐位相同**（以旧实现为 oracle，在 40 组随机语料上比对）（425b8bb） | 3 万 chunk：中位 535 → 9.0 ms，p95 677 → 13 ms；常驻 991 → 105 MB | 离线 |
| G-1 的代价 | 构建变慢，峰值内存上升 | 如实记录 | 构建 3.70 → 5.45 s；构建峰值 991 → 1195 MB | 离线 |
| G-2 | 重建 BM25 时阻塞 API 事件循环 | 在线程中构建，并串行化“读取-构建-替换-保存”（7792cf6） | 3 万 chunk 时事件循环最长停顿 5 797 → 148 ms；p99 tick 延迟约 55 ms（与构建线程争用 GIL） | 离线 |
| G-3 | `list_indexed_chunks` 每个 chunk 行都带上整篇文档的 content 和 raw_content | 只查询需要的列（7792cf6） | 1.2 万 chunk：1.53/1.60 → 0.16/0.15 s；停顿 313 → 92 ms | **真实**（PG 16.15） |
| G-4 | Redis 嵌入缓存每次 get/set 都新建客户端；批量嵌入逐条读写 | 每个事件循环复用一个客户端；MGET 和管道写入（8ba1ba9） | 查询缓存命中 0.72 → 0.32 ms；2 000 条冷启动 2.96 → 1.01 s，热缓存 1.59 → 0.54 s | **真实**（Redis 7.0.15，loopback） |
| G-5 | Qdrant 每次调用（包括每次检索）都新建 `AsyncQdrantClient` 并关闭 | **没有修改**：没有 Qdrant 服务可供验证。建议采用与 G-4 相同的每事件循环客户端方案 | — | 未验证（静态审查） |
| G-6 | `InMemoryEmbeddingCache` 无上限 | 没有修改：只在 `embedding_cache_provider=memory`（开发和测试）时使用。生产默认使用 Redis | — | 静态审查 |
| G-7 | 评测适配器的 `_answers` 字典：如果超时恰好发生在 retrieve 与 chat 之间，条目会残留 | 没有修改：每题一个条目，重试会覆盖，影响很小 | — | 静态审查 |
| G-8 | 多个 API 进程各自持有一份 BM25 内存索引（R-06） | 没有修改架构：一致性监控现在能**检测**到 | — | SQLite |
| G-9 | BM25 快照 `json.dumps` 是一次持有 GIL 的 C 调用 | 留待以后：G-2 剩余的约 148 ms 停顿主要来自这里和 `np.unique` | — | 离线 |
| G-10 | 重复嵌入和检索 | 评测适配器对每题只调用一次 `answer()`，chat 阶段复用其结果，没有重复检索；查询嵌入有进程内的 in-flight 去重和 Redis 缓存 | — | 静态审查 |
| G-11 | N+1 查询 | 聊天路径的数据库调用是常数次；评测每题多一次 `get_trace` 读取（取 token 和成本），可以接受 | — | 静态审查 |

## Final Stabilization（独立审查 P1-01 至 P1-04、P2-03、P2-04）

逐项细节见 `FINAL_STABILIZATION_REPORT.md`。每一项都先在修复前的代码上用负向测试复现，再修复。

| 编号 | 发现 | 修复 | 等级 |
|---|---|---|---|
| P1-01 | stale sweep 先读后写，ORM 的 UPDATE 只按主键匹配，会覆盖已被重新认领或已经完成的 run | 改为单条条件 UPDATE ... RETURNING（88ec674）。PG 双 session 加行锁的竞态测试：修复前失败，修复后连续 10 次通过 | 真实 |
| P1-02 | 失去租约的 worker 会覆盖新 owner 已发布的报告文件 | 每次执行使用独立目录，只有持有租约的执行发布 `result_path`；完成后清理孤立目录（f9475cc） | SQLite + 真实 |
| P1-03 | 语料版本不含标题、metadata 和来源；并发时每题 service 用的是新索引；运行中的重建检测不到，checkpoint 仍可复用 | 指纹覆盖全部检索字段，版本加作用域前缀；run 固定一个 BM25 快照；检测到漂移时作废 checkpoint；报告写明 `vector_store_verified=false`（8ddcea4） | SQLite + 真实；Qdrant **未验证** |
| P1-04 | Redis 基准执行 FLUSHDB，主机检查只是子串匹配 | 只删除本次运行写入的 key（命名空间加记账，异常时同样清理），URL 主机按解析结果校验（58e27a7） | 真实（Redis 7.0.15） |
| P2-03 | 题干或 Gold 标签改动后，样本仍按 question ID 配对 | 严格配对要求样本指纹相等，排除的样本单独列出（7e9f314） | 单元 |
| P2-04 | 部分一致被报告为 consistent | 新增 partial 和 unknown 状态，退出码一一对应（12a2dcd） | 单元 + PG 端到端 |
| P1-03-R | 失去租约的 worker 在读到零个 checkpoint 后，仍能改写新 owner 已完成 run 的 corpus_version | 租约校验与写入合并为一条 token 条件 UPDATE（88cf0c3）。PG 双 session 测试：修复前失败，修复后通过 | 真实（PG 16.15） |
| P2-03-R | 严格配对把检索实际收到的 filter 当成 Gold filter 标签 | 报告新增 `gold_expected_filters` 和 `retrieval_filters`；样本身份 v2 使用 Gold 标签；旧报告不可验证并给出原因（7277bef） | SQLite，真实报告链路 |
| P2-04-R | 版本缺失掩盖了模型冲突；模型缺失、版本相同被判为 consistent | 模型和版本分别判断；已知冲突为 inconsistent，缺失为 partial（71f0b5c） | 单元 + CLI（内存向量库）；Qdrant **未验证** |

回归结果（代码 12a2dcd）：

| 检查 | 结果 |
|---|---|
| SQLite | 940 passed、9 skipped、6 xfailed |
| `pg_integration.sh all`（PG 16.15 + Redis 7.0.15） | 迁移往返 OK；949 passed、6 xfailed |
| 前端 | lint、type-check、62 个单元测试、build 全部通过 |

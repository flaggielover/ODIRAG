# ODIRAG 2.0 Phase 1.5 Final Stabilization 修复报告

- 分支：`claude/trusting-turing-iiwjfs`（PR #5，未合并）
- 审查对象：`f0dae5ac5cc8973f46dfa5b8d458adfde0f01c1c`。独立审查报告由 Codex 生成，没有提交到 GitHub，因此 PR 上没有与 P1 编号对应的审查线程。
- 本轮定位：只修复合并阻塞项 P1-01 至 P1-04，以及与 P1-03 直接相关的 P2-03 和 P2-04。其余发现登记为技术债（§4）。没有开启新功能，没有修改 master，没有部署，没有新增迁移；Alembic head 仍为 `0015_evaluation_execution_lease`。
- 署名：本轮所有提交的 Author 均为 flaggielover，并带有 `Co-Authored-By: Claude Opus 5.5` 行。

## 0. 验证方法与环境

每一项都按同一流程处理：

1. 阅读审查对象的源码，确认报告描述的机制存在；
2. 编写确定性的负向测试，在**修复前**的代码上运行，记录失败；
3. 做最小修复；
4. 重新运行同一组测试，再运行全量回归。

| 环境 | 说明 |
|---|---|
| PostgreSQL | 本地 apt 安装的 PostgreSQL 16.15（非生产库）；每个测试使用独立数据库 |
| Redis | 本地 Redis 7.0.15，测试使用一次性 DB 15 |
| SQLite | 测试部署：内存 SQLite、内存向量库、确定性嵌入与 rerank、抽取式生成 |
| GitHub CI | PR #5 的四个 workflow，包括 PostgreSQL 16 + Redis 服务 |

没有使用 Mock 冒充真实模型、Qdrant 或生产环境。竞态测试中被注入的只有**竞争者开始行动的时间点**；竞争本身都是真实执行：第二个 session、第二次评测执行，或运行时替换索引。

## 1. 逐项结果

### P1-01 Stale sweep 的 TOCTOU 竞态

| 项 | 内容 |
|---|---|
| 是否复现 | **是**，在 PostgreSQL 16 上用两个 session 复现 |
| 根本原因 | `mark_stale_runs_interrupted` 先 SELECT 出过期的 run，再通过 ORM 写 `interrupted`。ORM 发出的 UPDATE 只按主键匹配，写入时不再检查 `status` 和 `heartbeat_at` |
| 修复前证据 | 竞争者持有一个未提交的「重新认领」或「完成」写入（即持有行锁）；观察到 sweep 在等这把锁；随后竞争者提交。两种情况下，sweep 都把 run 覆盖成 `interrupted` 并返回了它的 id（`assert 1 not in [1]` 失败） |
| 修复方案 | 改成单条条件更新：`UPDATE ... SET status='interrupted', error_summary=..., execution_token=NULL WHERE status='running' AND (heartbeat_at IS NULL OR heartbeat_at < :cutoff) RETURNING id`。PostgreSQL 的 UPDATE 在等到并发写入提交后，会基于已提交的行重新判断 WHERE 条件 |
| 修复后结果 | 竞态测试在 PostgreSQL 上连续 10 次全部通过；行为测试在 SQLite 和 PostgreSQL 上都通过：只中断过期的 run，并返回实际被更新的 id |
| 涉及文件 | `backend/app/repositories/evaluation.py`、`backend/app/services/evaluation.py`、`backend/tests/integration/test_evaluation_stale_sweep.py` |
| Commit | `88ec674` |
| 剩余限制 | 竞态测试只在 PostgreSQL 上运行（需要行锁）；SQLite 的写入是串行的，不存在这个时间窗口 |
| 是否达到验收条件 | **是** |

### P1-02 报告文件写入不受执行租约保护

| 项 | 内容 |
|---|---|
| 是否复现 | **是**，在 SQLite 和 PostgreSQL 16 上都复现 |
| 根本原因 | 同一个 run 的所有执行都写入 `<root>/<run id>/`，而且先写文件、后校验租约。把租约检查挪到写文件之前，只会缩小时间窗口，不能消除它 |
| 修复前证据 | worker A 写完最后一个 checkpoint 后暂停，租约过期；worker B 真实地 resume 并完成了这个 run；A 恢复执行后，用自己的 `evaluation.json` 覆盖了 B 已发布的报告（`started_at` 变成了 A 的值），而数据库仍指向这个路径 |
| 修复方案 | 每次执行写自己的目录 `<root>/<run id>/<execution token>/`，其他执行不会写这个目录。只有通过续租（在 PostgreSQL 上持有行锁直到提交）的执行，才会在最终事务里写入 `result_path`。发布之前失败的执行会删除自己的目录。run 以 `completed` 提交之后，会清理该 run 早先执行留下的目录：`completed` 是终态，不可能再被认领；清理只匹配名称是 32 位十六进制 token 的目录 |
| 修复后结果 | B 已发布的文件逐字节不变；A 的目录被删除；数据库指向 B 的执行目录。清理测试确认：孤立的 token 目录被删除，旧布局下的 `evaluation.json` 和其他文件夹保留 |
| 兼容性 | 历史 run 通过 `result_path` 访问报告，读取逻辑没有变化；没有任何调用方依赖固定路径 |
| 涉及文件 | `backend/app/services/evaluation.py`、`backend/tests/integration/test_evaluation_report_ownership.py` |
| Commit | `f9475cc` |
| 剩余限制 | ① 如果最终提交本身抛出异常，结果不确定，此时保留文件；② 执行在清理前崩溃、而该 run 之后一直没有完成时，孤立目录会一直留着（TD-06） |
| 是否达到验收条件 | **是** |

### P1-03 语料版本不能保证 resume 的实验一致性

| 项 | 内容 |
|---|---|
| 是否复现 | **是**，三个缺陷都复现了（SQLite 与 PostgreSQL 16） |
| 根本原因 | ① `corpus_version` 只覆盖 chunk id 和正文哈希，但 BM25 还会对标题分词、按 metadata 过滤，引用还会带上 document id 和来源 URL；② 并发模式下，每道题新建的 ChatService 拿到的是 runtime **当时**的索引，而漂移检测读的是 run 自己那个从不变化的 ChatService；③ 顺序模式的结尾检查同样读这个不变的对象，所以运行中的重建永远检测不到，已经写入的 checkpoint 也一直可以复用 |
| 修复前证据 | 单元测试：只改标题、metadata 或来源后，检索结果确实不同，但版本都是 `bm25:2:45107fb7a5174fc4`。诊断：并发运行中替换索引后，两道题搜的都是新索引（`searched_pinned=[False, False]`），run 却以开始时的语料版本完成。集成测试：5 个用例在两种后端上都是 `DID NOT RAISE` |
| 修复方案 | `BM25Index.retrieval_fingerprint()` 覆盖 chunk id、document id、标题、正文哈希、来源 URL 和 metadata，与顺序无关，每次构建只算一次；`fingerprint()` 保持不变，以兼容快照。新的版本格式是 `bm25-retrieval-v2:<数量>:<哈希>`，带有作用域前缀，与旧格式 `bm25:...` 永远不会相等：带旧版本 checkpoint 的 run 在 resume 时会被拒绝并说明原因，历史数据不做任何改写。run 开始时固定 runtime 当前的 BM25 索引对象，每道题都使用它，包括并发模式下的每题 service。每个 checkpoint 和结尾都会比较当前的 live 索引；一旦发现变化，本 run 已完成的 checkpoint 改为 `invalidated`（保留以供审计，resume 时重测），run 标为失败。报告元数据记录 `corpus_version_scope` 和 `vector_store_verified=false` |
| 修复后结果 | 5 个单元测试和 5 个集成用例全部通过；重建后 resume，会在新语料上重测全部题目（`resumed_question_count=0`） |
| 涉及文件 | `backend/app/bm25/index.py`、`backend/app/evaluation/protocol.py`、`backend/app/services/evaluation.py`、`backend/app/repositories/evaluation.py`、`backend/app/api/routes/evaluations.py`，以及测试 `tests/unit/test_corpus_version.py`、`tests/integration/test_evaluation_corpus_snapshot.py`。原有测试 `test_evaluation_reproducibility.py` 断言的是旧前缀 `bm25:`，现改为断言新前缀，因为版本格式本身就是这次修复要改的内容 |
| Commit | `8ddcea4` |
| 剩余限制 | ① 向量库（Qdrant）没有纳入版本，向量库单独变化检测不到，报告中明确写为 `vector_store_verified=false`；② 每个进程只比较本进程的 BM25 对象，多进程之间的索引同步（R-06）不在本轮范围内；③ 并发场景的那个测试只在 PostgreSQL 上运行：中止 run 时会取消正在查询中的兄弟题，内存 SQLite 在连接失效后会换成一个空库，这是测试环境的限制，不是产品行为 |
| 是否达到验收条件 | **是**（Qdrant 部分按要求记录为验证限制） |

### P1-04 Redis 基准可能清空业务数据库

| 项 | 内容 |
|---|---|
| 是否复现 | **是**，在 Redis 7.0.15 上复现 |
| 根本原因 | 脚本开始和结束时都执行 `FLUSHDB`；主机检查只是看 URL 里有没有 `127.0.0.1` 或 `localhost` 子串 |
| 修复前证据 | 预先写入哨兵 key（一个字符串、一个哈希、一个格式与其他部署的缓存 key 完全相同的 key）。正常结束后 keyspace 为空；中途失败时，哨兵已被清空，而基准自己写入的 65 个 key 留了下来。旧的子串检查接受 5 个非 loopback 的 URL，例如 `redis://cache.prod.example:6379/0?note=127.0.0.1` 和 `redis://admin:127.0.0.1@cache.prod.example:6379/0` |
| 修复方案 | 不再使用 FLUSHDB，也不按模式删除。一个包装层给基准写入的每个 key 加上随机的本次命名空间，写入前先记账；结束时在 finally 中只删除这些 key（失败时同样执行）。基准 key 的 TTL 为 1 小时。`validate_redis_url` 解析 URL：只接受 redis 和 rediss 协议，主机必须是 `localhost` 或 loopback IP |
| 修复后结果 | 正常结束和中途失败两种情况下，所有 key 的 DUMP 与运行前完全相同；14 个 URL 边界用例全部通过。实际运行 2000 条文本的基准，结束后数据库里只剩哨兵 key，值不变 |
| 涉及文件 | `scripts/perf/embedding_cache_roundtrips.py`、`backend/tests/integration/test_embedding_cache_benchmark_safety.py` |
| Commit | `58e27a7` |
| 剩余限制 | 被强制终止（SIGKILL）的运行会留下 key，最多保留 1 小时（TTL） |
| 是否达到验收条件 | **是** |

### P2-03 不同数据集版本按 question ID 配对（与 P1-03 相关的最小修复）

| 项 | 内容 |
|---|---|
| 是否复现 | **是** |
| 修复前证据 | 在 `58e27a7` 的代码上：一道题的题干和 Gold chunk 都改了，却仍被计为配对，n=3、only_candidate=2；正确结果应为 n=2、only_candidate=1 |
| 修复方案 | `item_fingerprint()` 对报告中每道题的题干和 Gold 标签计算哈希（期望文档和 chunk、答案要点、过滤条件、是否应拒答；标签列表与顺序无关）。只有两边都具备这些字段且完全相等，才算严格配对。改动过的和无法验证的样本列入 `excluded_from_pairing`，不进入任何配对统计；同时输出 `paired_question_count`，并在服务层发出警告。不修改任何报告或 benchmark 标签 |
| 修复后结果 | 4 个新测试通过。已有比较测试的夹具补上了真实报告中本来就有的题干和标签字段，断言不变 |
| Commit | `7e9f314` |
| 剩余限制 | 题干的任何字符差异（包括空白）都会视为不同样本，这是保守的选择 |

### P2-04 索引检查把未验证的部分算作一致（与 P1-03 相关的最小修复）

| 项 | 内容 |
|---|---|
| 是否复现 | **是** |
| 修复前证据 | 在 `7e9f314` 的代码上：只比较 BM25（跳过向量库）时 `consistent=True`；什么都没比较时也是 `consistent=True`；CLI 在 BM25 一致时退出码为 0 |
| 修复方案 | 新增 `status`，取值为 consistent、inconsistent、partial 或 unknown。`consistent` 只在三方都已比较、结果一致、并且嵌入空间检查完整时为真。CLI 退出码与状态一一对应：0、1、2，以及新增的 3（partial）；`--allow-partial` 可以把 partial 映射为 0，但报告中的状态不变 |
| 修复后结果 | 7 个新测试通过；原有断言「什么都没比较也算一致」的单元测试，改为断言 `unknown`。在 PostgreSQL 16 上（迁移到 head、空语料）端到端运行 CLI：unknown 退出 2，partial 退出 3（`--allow-partial` 时为 0），consistent 退出 0 |
| Commit | `12a2dcd` |
| 兼容性 | 调用方如果以前把「只检查 BM25」当作成功，现在会得到退出码 3，需要显式加上 `--allow-partial` |

## 2. 全量回归（修复后的代码 `12a2dcd`）

| 检查 | 结果 |
|---|---|
| Ruff、Black、Mypy（199 个源文件） | 通过 |
| 后端完整测试（SQLite） | 940 passed、9 skipped、6 xfailed。跳过的 9 个都需要 PostgreSQL 或 Redis |
| 后端完整测试（PostgreSQL 16.15 + Redis 7.0.15，`pg_integration.sh all`） | 迁移往返与 `alembic check` 通过；949 passed、6 xfailed、0 skipped |
| Redis 集成测试 | 包含在上一行中，全部实际运行；结束后测试库为空 |
| 前端 | `npm ci`、lint、type-check（vue-tsc 加 e2e tsconfig）、vitest 62 passed、production build，全部通过 |
| 6 项语义校验 strict xfail | 全部保留，仍为 xfail |
| GitHub CI | 见 §5 |

本轮没有改动前端代码，也没有重新运行 Playwright。

## 3. 新发现

本轮没有发现新的合并阻塞问题。修复过程中注意到的相关事项，已登记为 TD-06 至 TD-09。

## 4. 技术债清单（本轮不处理）

| 编号 | 来源 | 内容 | 建议 |
|---|---|---|---|
| TD-01 | P2-01 | 心跳只在每题 checkpoint 时续写，没有独立的续租。同步评测可以不设超时；checkpoint、连接等待和报告生成的耗时都不在预算之内。目前只保证数据库层面单一 owner 写入，不保证外部调用 exactly-once | 增加独立的心跳任务，处理长时间阻塞 |
| TD-02 | P2-02 | 异步提交先创建 queued run，再 `send_task()`；参数检查（超时 × 重试次数是否小于租约窗口）发生在执行时，可能产生永远停在 queued 的 run；broker 发布失败也没有明确的可恢复状态 | 入队前校验；发布失败时写入明确的状态 |
| TD-03 | P2-05 | Redis 缓存异常时，以 `ProviderUnavailableError` 让检索失败；缓存 key 不包含向量维度和部署命名空间 | 明确降级策略；把向量空间标识写入 key |
| TD-04 | P3-01 | 6 项 strict xfail 没有限定异常类型，不相关的运行时异常也会被当作预期失败 | 改用 `raises=AssertionError` 等方式缩小范围 |
| TD-05 | P3-02 | 部署发布说明 `deploy/production/releases/README.md` 写的是 `ODIRAG_ALEMBIC_HEAD=0012_attachment_processing_audit`，这是生产环境的当前状态，本轮不改。根目录下的历史报告保留当时的版本号 | 部署本 PR 时，把发布说明更新为 `0015_evaluation_execution_lease`。本轮交付涉及的文档已改为 0015 |
| TD-06 | P1-02 | run 一直没有完成时，崩溃执行留下的目录不会被清理 | 增加一个只处理终态 run 的离线清理命令 |
| TD-07 | P1-03 | 向量库没有纳入语料版本；多进程 BM25 同步（R-06） | 先完成 Qdrant 全量一致性验证（B-10），再考虑把向量库纳入版本 |
| TD-08 | P1-03 | 如果 retrieval engine 没有 BM25 索引，版本为 `unknown`，两个 `unknown` 会被视为相等（只影响没有 BM25 的实验引擎） | 把 `unknown` 视为不可比较 |
| TD-09 | 审查范围外 | `app/services/experiments.py` 的实验产物目录按 experiment id 命名，本轮**没有**审查它是否存在类似 P1-02 的问题 | 下一轮定向审查 |

以下事项需要外部资源，本轮不要求（见独立审查报告 §9）：

- Qdrant 全量一致性验证；
- 真实 NLI 推理；
- Docker Compose 实验环境的完整运行；
- 双人标注的 Benchmark V2 test 集；
- 真实 LLM 与真实语料评测；
- 真实模型下的提示注入验证；
- 生产规模的迁移；
- 生产边缘代理的 CSP 实测；
- 完整的 Celery kill / redelivery 故障实验。

另外，语料脱敏是启发式的，不是完整匿名化，不得把真实业务数据导出到未经授权的环境。

## 5. GitHub CI

代码修复的最后一个提交 `12a2dcd` 上，四项检查全部通过：

| 检查 | 结果 |
|---|---|
| Backend quality and tests | success：940 passed、9 skipped、6 xfailed，覆盖率 84.62%（[job](https://github.com/flaggielover/ODIRAG/actions/runs/48739486422/job/149827926076)） |
| Backend on PostgreSQL 16 | success：949 passed、6 xfailed、0 skipped，其中包括只在 PG 上运行的竞态测试和 Redis 测试（[job](https://github.com/flaggielover/ODIRAG/actions/runs/48739486404/job/149827926213)） |
| Frontend lint and build | success（[job](https://github.com/flaggielover/ODIRAG/actions/runs/48739486422/job/149827926526)） |
| Container build | success（[job](https://github.com/flaggielover/ODIRAG/actions/runs/48739486422/job/149828851588)） |

本报告所在的文档提交，是之后 PR 的 HEAD，其 CI 结果在 PR #5 的修复总结评论中确认。

## 6. 复核范围

请 Codex 只针对 `f0dae5a..HEAD` 的差异做定向复核，不需要重新审计整个仓库。代码改动集中在：

- `backend/app/services/evaluation.py`
- `backend/app/repositories/evaluation.py`
- `backend/app/bm25/index.py`
- `backend/app/evaluation/protocol.py`
- `backend/app/evaluation/comparison.py`
- `backend/app/corpus/consistency.py`
- `backend/app/api/routes/evaluations.py`
- `scripts/perf/embedding_cache_roundtrips.py`
- `scripts/index/check_consistency.py`

开发到此暂停，不开启新阶段。

## 7. 定向收尾（Targeted Closure）

Codex 对 `27dbc7052ab26cd0c042d26341d054e59bea0f66` 复核，结论为 REQUEST CHANGES，确认 P1-01、P1-02、P1-04 已关闭，并指出三项未完全关闭：P1-03-R、P2-03-R 和 P2-04-R。本节只处理这三项，流程与 §0 相同：先在 `27dbc70` 上复现并保存失败证据，再做最小修复。没有新增迁移，Alembic head 仍为 `0015_evaluation_execution_lease`；P1-01、P1-02、P1-04 的代码没有改动。

### P1-03-R 失去租约的 worker 仍能写入 corpus_version

| 项 | 内容 |
|---|---|
| 是否复现 | **是**（PostgreSQL 16.15，两个真实 session） |
| 机制 | 执行在读取到零个已完成 checkpoint 后，用 ORM 赋值 `run.corpus_version = ...` 再 commit。ORM 的 UPDATE 只按主键匹配，事务中也没有续租，因此不受租约保护 |
| 复现步骤 | run 在语料 X 上创建。Worker A 在语料 A 上认领 run，读到零个 checkpoint 后暂停。A 的租约过期后，Worker B 在语料 B 上重新认领，完成评测并发布报告。随后 A 恢复，写入 corpus_version |
| 修复前证据 | B 已完成并发布（报告 `metadata.corpus_version` 为语料 B）后，数据库中 run 的 `corpus_version` 被 A 改成了语料 A（`bm25-retrieval-v2:2:a2f7…`，而 B 的版本是 `bm25-retrieval-v2:3:ec76…`），同时状态仍为 completed。数据库和已发布的报告从此互相矛盾 |
| 修复方案 | 新增 `EvaluationRepository.record_corpus_version(run_id, token, corpus_version)`，执行单条条件 `UPDATE ... WHERE id AND execution_token = token AND status = 'running'`，租约校验和写入在同一条语句中完成。rowcount 不为 1 时抛出 `EvaluationLeaseLostError`；异常路径回滚，并且失去租约时不写任何状态 |
| 相邻写路径 | 逐一核对：checkpoint（`save_question_result`）、`invalidate_completed_results` 和 `finish_run`，都在同一事务内的 `renew_lease` 之后执行。PG 上续租的 UPDATE 持有行锁直到 commit，竞争者的认领必须等待；续租失败时这些写入都不会发生。`release_run` 本身就是 token 条件 UPDATE。`_record_lineage` 只新增 lineage 行，与 `finish_run` 在同一事务；失去租约时整体回滚。没有发现其他缺口 |
| 修复后结果 | 同一测试通过：A 收到 `EvaluationLeaseLostError`。数据库的 corpus_version 仍为语料 B，状态为 completed，run 的**每一列**与 B 完成时完全相同，已发布报告的 `metadata.corpus_version` 也是语料 B |
| 测试 | `backend/tests/integration/test_evaluation_corpus_version_lease.py`（仅在 PG 上运行；SQLite 门禁中显示为 skipped） |
| Commit | `88cf0c3` |

### P2-03-R 严格配对用的是实际检索 filter，不是 Gold filter 标签

| 项 | 内容 |
|---|---|
| 是否复现 | **是**（SQLite 测试部署，通过真实报告生成链路） |
| 机制 | 报告中 `expected_filters` 的值来自 `case.expected_filters`，而它是 `request_filters()` 的结果：production 协议下是实验 filter，legacy_oracle_filters 协议下是 Gold 加实验 filter。第一轮的 `item_fingerprint` 把这个运行时设置当成了 Gold 标签 |
| 修复前证据（`27dbc70`） | A. 只改 Gold filter：仍然配对（`changed_question_ids == []`）。B. Gold 相同、实验检索 filter 不同：两道题全部被排除（配对数 0，应为 2）。D. 缺少 Gold filter 标签的报告：仍被当成可验证的样本并参与配对。E. 同一数据集分别用 production 和 legacy_oracle 运行：答案题被排除（配对数 1，应为 2）。C. 改动期望证据：修复前已经能正确排除 |
| 修复方案 | `EvaluationCase` 新增 `gold_filters` 字段，由 service 从题目的 Gold 标签填入。它只写进报告，不进入检索。报告的每道题新增 `gold_expected_filters`（Gold 标签，未知时为 null）和 `retrieval_filters`（检索实际收到的 filter）；`expected_filters` 保持原值，以保证兼容。样本身份改为 v2（`ITEM_IDENTITY_VERSION = 2`，写入每次比较的输出），由题干、期望文档、期望 chunk、答案要点、`gold_expected_filters` 和是否应拒答组成。缺少 Gold filter 标签的报告列入 `unverifiable_question_ids`，`unverifiable_reasons` 给出逐题原因 |
| 修复后结果 | 6 个端到端测试通过：保存题目 → 按协议构造 case → ChatService/RetrievalEngine → `write_evaluation_reports` → `report()` → `compare_reports`。覆盖 A 至 E 五种情形，并断言 `paired` 和 `paired_v2` 中所有 McNemar 和 bootstrap 统计的 n 都不超过严格配对数。另有 1 个单元测试 |
| 身份与可比性 | 样本身份只说明两份结果测量的是同一个题。两次 run 是否是可比较的实验，仍由服务层单独判断：协议不同时 `compare()` 直接拒绝；数据集版本或语料版本不同时给出警告。情形 E 中两次 run 的题目可以配对，但这两次 run 不能直接比较 |
| 测试 | `backend/tests/integration/test_comparison_item_identity.py`；`backend/tests/unit/test_comparison_strict_pairing.py` |
| Commit | `7277bef` |

### P2-04-R 嵌入空间检查把未验证的点报告为一致

| 项 | 内容 |
|---|---|
| 是否复现 | **是** |
| 机制 | 循环先判断「版本缺失」并直接跳过，模型冲突因此被掩盖；模型缺失也不计入不完整 |
| 修复前证据（`27dbc70`） | 模型不同、版本缺失 → `partial`，加 `--allow-partial` 时退出码为 0；模型缺失、版本相同 → `consistent`，退出码 0。CLI `_run` 在测试部署上得到相同结果 |
| 修复方案 | 模型和版本分别判断。任一项存在已知冲突，即为 inconsistent；只有缺失、没有冲突，为 partial；所有点的两项都已验证且匹配，才是 consistent。新增 `vector_points_without_embedding_model` 计数，写入 JSON 报告。`--allow-partial` 只把 partial 映射为 0，inconsistent 始终退出 1 |
| 修复后矩阵 | 模型和版本都相同 → consistent / 0；模型不同、版本相同 → inconsistent / 1；模型相同、版本不同 → inconsistent / 1；模型不同、版本缺失 → inconsistent / 1；模型缺失、版本不同 → inconsistent / 1；模型缺失、版本相同 → partial / 3；模型相同、版本缺失 → partial / 3；两者都缺失 → partial / 3。加 `--allow-partial` 时，只有 partial 变为 0 |
| 测试 | `backend/tests/unit/test_consistency_status.py`：8 格矩阵，以及混合点（多个点的模型和版本缺失或冲突，其中只要一个冲突就是 inconsistent）；`backend/tests/integration/test_check_consistency_cli.py`：CLI 的退出码、`--allow-partial` 和 JSON 输出 |
| 限制 | CLI 测试使用测试部署的内存向量库，交给 CLI 的只是 settings、database 和 runtime 句柄。**真实 Qdrant 仍未验证**（B-10） |
| Commit | `71f0b5c` |

### 7.1 全量回归（代码提交 `71f0b5c`）

| 检查 | 结果 |
|---|---|
| Ruff、Black、Mypy（199 个源文件） | 通过 |
| 后端完整测试（SQLite） | 959 passed、10 skipped、6 xfailed。比上一轮多 19 个通过的测试；多 1 个跳过的测试，即只在 PG 上运行的 P1-03-R 测试 |
| 后端完整测试（PostgreSQL 16.15 + Redis 7.0.15，`pg_integration.sh all`） | 迁移往返与 `alembic check` 通过；969 passed、6 xfailed、0 skipped |
| 前端 | lint、type-check、vitest 62 passed、build，全部通过。本轮没有改动前端 |
| 6 项 strict xfail | 全部保留，仍为 xfail |

修复前后的输出保存在本地会话中，没有提交。上表的修复前证据是从这些输出中摘录的。

### 7.2 兼容性变化

- **报告格式**：每道题新增 `gold_expected_filters` 和 `retrieval_filters` 两个字段，只增加不删除。`expected_filters` 的值不变，仍然是检索收到的 filter（名称沿用历史）。CSV 导出没有改动。
- **比较输出**：`compare_reports` 和 `paired_v2` 新增 `item_identity_version: 2`；`excluded_from_pairing` 新增 `unverifiable_reasons`。在此之前生成的报告缺少 `gold_expected_filters`，与任何报告比较时，相关题目都会被列为不可验证，不进入配对统计。需要配对时，用当前代码在同一份数据集上重新运行。不会改写任何历史报告或 benchmark 标签。
- **指标**：没有改变任何指标的数值或定义，因此 `METRIC_SPEC_VERSION` 仍为 2.1.0。
- **一致性检查**：JSON 新增 `vector_points_without_embedding_model`。在修复前被判为 consistent 或 partial 的两类情形，现在分别是 partial（退出码 3）和 inconsistent（退出码 1）。
- **评测执行**：失去租约的执行在写入语料版本时，会更早地收到 `EvaluationLeaseLostError`。持有租约的执行，行为没有变化。

### 7.3 技术债更新

本轮没有处理的事项仍按 §4 登记，包括：

- `unknown == unknown` 的语料版本（TD-08）；
- 孤立执行目录（TD-06）；
- 语料版本不含 Qdrant（TD-07）；
- 未审查的实验产物目录（TD-09）；
- 独立心跳（TD-01）；
- broker 入队前校验（TD-02）；
- Redis 降级策略（TD-03）；
- 6 项 strict xfail（TD-04）；
- 真实 NLI、标注和 RAG 评测。

新增一项：

| 编号 | 来源 | 内容 | 建议 |
|---|---|---|---|
| TD-10 | P2-03-R | CSV 导出只有 `expected_filters` 一列（检索实际收到的 filter），没有 Gold filter 列。JSON 报告是配对的唯一依据，不受影响 | 需要用 CSV 审阅时，增加 `gold_expected_filters` 列 |

另外，单次请求的 `IndexConsistencyMonitor` 只报告已知冲突，不对缺失字段下结论；它只发出告警，不判定语料一致。这是原有设计，本轮没有改动。

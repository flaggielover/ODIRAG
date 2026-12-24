# WP-ENG 第一轮验证与运行约束

2026-12-22，基于 master `f39409401e7d3812a6f7bac15172a961577446d3`，见 [PR #23](https://github.com/flaggielover/ODIRAG/pull/23) 和[先行验收矩阵](WP_ENG_ACCEPTANCE.md)。此文记录实现与复验方法。以 PR 上精确 HEAD 的 CI、实现方报告和独立验收记录分别判定状态。

## E01、E02 与 NEW-20

两份锁均保留 2.0.52。声明由 `>=2.0.35,<3` 调整为 `>=2.0.52,<2.2`。验证点是 2.0.52 和 2.1.10，不能外推到所有补丁版本。2.1 已无 sqlalchemy.ext.mypy 插件，改用 ORM 原生类型。查询使用列名映射和筛选条件，避免 2.0/2.1 不同的 Select 泛型和宽行元组推断。严格 mypy 在两个版本上执行。

旧代码在 2.1.10 上实际有一条题目的 trace 提交失败。两个 AsyncSession 从 StaticPool 得到同一条 SQLite 连接，另一条语句仍在执行。题目以 OperationalError 进入失败统计，结果为成功 1、失败 1。2.0.52 上同一并发测试通过，但独立会话能提交另一会话的未提交工作。PostgreSQL 原测试两版都通过，未观察到 PG 丢计数。

同一连接也解释了 NEW-20 的故障注入结果。管理指标事务和超时探针通过不同 SQLAlchemy 连接对象访问同一物理连接。取消探针可使调用方回滚时遇到 no active connection，或让下一条查询发现内存库已丢失。原 14 项测试串行及并行未自然复现，无法据此认定历史运行的具体超时诱因。

匿名内存 SQLite 采用独立命名的 memdb VFS 和连接池，保持一条保活连接直到 DatabaseManager 释放。要求 SQLite 支持共享 memdb VFS（3.36+），仍为单进程、单写者，长写事务可能阻塞其他连接。文件 SQLite 和 PG 不走此路径。SQLAlchemy 2.0.52 的 SQLite 写入在 RETURNING 时取消可能遗留活动游标并持续锁库，单独 rollback 仍可复现。两个 SQLite 库型均在驱动线程关闭连接前显式释放活跃游标。PG 使用默认 READ COMMITTED。各题独立会话写 trace，检查点回调串行，并在同一事务中条件更新租约、持有任务行锁、写唯一明细和按状态计数。发布事务重新从明细取数，核对总数与失败数。报告文件按执行令牌隔离，失租者不能发布。

## E03、E04 与恢复边界

- 独立会话每 min(60 秒, 失联窗口 / 3) 续租，条件更新为 0 行时立即取消。续租遇到数据库连接中断、池超时或可恢复事务冲突时，只在最近确认的租约内用新会话重试。SQLAlchemy 2.0 连接阶段可能直接抛出 asyncpg 异常，2.1 则可能包装为 DBAPIError。两条路径均按 SQLSTATE 区分恢复中（57P03）、连接耗尽（53300）等暂时错误与认证失败（28P01）、数据库不存在（3D000）等永久错误。后两类立即上抛。间隔取 1 秒和半个续租周期中的较小者。单调时钟限制挂起和退避，到期未能确认则停止。保留显式超时校验。N6 独立补丁对服务端取消本条续租语句（57014）、空闲会话被关闭（57P05）、只读事务（25006）也在剩余租约内换会话重试。应用任务取消仍立即向上传播。此分类只用于幂等续租，不重放题目或其他业务写入。事件循环停顿、数据库长期不可达仍可造成失租。
- 先迁移到 0016，确保 API、worker 和单实例 Celery Beat 运行相同代码。切换前排空旧 worker 和旧消息。不要在有待投递任务时降级，降级会移除投递状态。旧 queued 任务缺提交参数，不能区分同步运行和任务队列，需核对后通过现有 resume 接口恢复。同步评测和矩阵不自动入队。
- /jobs 和 /resume 提交任务、参数、代次及下次投递时间后返回 202。响应后尝试发送。丢失确认也保留同一条投递意图。Beat 每 60 秒调度一次，单次以条件 UPDATE 预留最多 32 项，提交后才接触 Broker。预留后崩溃，下一周期可重新领取。Broker 故障期间 Beat 自身也无法发布，恢复依赖 Beat、Broker 和 worker 都可用。仅持久投递使用独立 Broker 连接，连接和读写各限 0.5 秒，关闭即时重试和结果订阅。发布方每进程最多 4 个并发发送线程，每条等待上限 1 秒。慢 DNS 等可能让线程晚于调用者返回，迟到的消息仍须通过代次和租约校验。即使 Broker 健康，4 个槽位都占用时也会立即跳过本次发送。突发提交中的部分任务要等到期后再由 Beat 扫描，可能多等一个或多个周期。60 秒是调度间隔，不能当作启动时限。排查 evaluation_publish_deferred、evaluation_publish_timeout、evaluation_publish_busy、到期积压和最早到期时间。
- 以代次和当前租约共同防止旧消息执行。按本轮用户决定，只自动恢复可确认安全的任务。预检时取消保留投递意图。第一道未完成题开工前以持有者身份撤销自动重投，所有进行中的题均已成功落库且无失败记录时与最后一个检查点同事务恢复投递意图。此时失联可由过期扫描和补投恢复，已完成题不会重跑。有未确认调用时，失联标为 interrupted 且 dispatch_after 为空，须先核对外部调用与费用再显式 resume，复用已完成检查点。已发出但未提交检查点的外部请求结果无法由本地数据库推断。没有供应商幂等协议时，不保证跨系统恰好一次扣费。永久配置错误转为 failed，核对题集与管线后再处理。
- 积压检查仅需任务号、状态、代次和到期时间。不得输出凭证、问题正文或完整配置。

### 续租清理期间的截止时间

SQLite 池在健康检查中等待游标，或 PostgreSQL 新连接在握手期间无响应时，续租可能来不及在原有租约内提交。原实现把超时放在续租协程内，而驱动接到取消后可能仍在清理。直到清理完成，另一个执行答题的任务仍能运行，甚至有机会先返回过期结果。独立复现使用 1 秒租约，取消时清理等待 0.2 秒，答题在清理开始后才返回。

监督任务现在持有单调截止时间。仅在续租按期成功后，才按该次开始时间重设截止点。到期同时取消答题和续租，再等待二者退出。即便答题先完成，清理跨过租约也不返回结果。业务自身的 TimeoutError 不归类为失租。保留单独调用心跳时的计时、原退避与异常分类。与 #41 的测试时钟补丁独立。

复验覆盖清理中迟到的结果、正常结果等待清理时过期、调用方取消、业务超时及既有长任务和所有权变化。没有改变生产租期、连接池、计数、入队或核账策略。事件循环停顿仍会延后取消，驱动清理耗时也可能令调用返回时间晚于截止点。无法撤回已经外发的调用。结果未知时仍应暂停并核账，显式恢复复用已完成检查点。

### 正常续租的开始间隔

先前以本次开始时间计算新期限，却从提交成功后再等待一整个间隔。以 1 秒租约为例，第一次在 0.335 秒开始，0.824 秒确认，第二次直到 1.158 秒才开始。第二次事务即使只需 0.32 秒，也会超过 1.335 秒的截止点。两次事务都成功写入并不等于都已提交。

现在以成功事务的开始时间计算下一次计划。成功时扣除已用时间。已到计划时先让出事件循环，再开始一次续租，不累计补发。故障仍用原退避，超期确认不延长租约。长时间阻塞、失去所有权和数据库离线仍应安全停工。

复验用 `tests/unit/test_heartbeat_cadence.py` 检查未耗时、部分耗时、慢提交、连续慢事务、退避和到期边界。另在原 `test_long_case_renews_while_blocked` 的前两次心跳更新后、提交前依次注入 480 和 320 毫秒的数据库等待，PostgreSQL 使用 pg_sleep，SQLite 使用连接线程中的自定义函数。两套 SQLAlchemy 均复现。未修改原断言。历史联合专项只有监督任务到期的堆栈，缺少逐事务记录，不能把历史失租全部归因于此。

## E05 与 E06

每个事件循环的向量缓存连接池上限 16，池满时最多用一半操作预算等待空闲连接，余下时间留给实际读写，避免超时连接在同一批积压请求中被反复重建。连接、读写和整个操作各受 min(250 ms, dependency_timeout_seconds) 限制，禁用超时重试。读失败直接计算且跳过本次写回。普通未命中可分别花费一次读和一次写预算。日志只标记异常类型。该降级仅适用于可选查询向量缓存，不改变限流、预检预算、索引构建失败策略、证据门和 grounding。

**E06 仅为待实现契约。** 修订身份优先使用提供方可验证的不可变版本，否则使用本地权重及相关配置清单的内容摘要。两者均不可得时标记 unknown，trace 和运行快照显式记录，禁止用名称、时间戳或维度冒充已验证身份。可靠修订号恢复前不得认证缓存与索引一致。

1. 向量空间身份包括提供方、端点指纹、模型名、修订号、维度、归一化和 embedding_version。查询和文档缓存分别加用途、输入摘要与键格式版本。只对可靠身份复用已验证缓存。
2. 索引清单、点元数据、BM25 快照、推荐预检指纹和评测快照绑定相同身份及 corpus_generation。每次重建生成新代次。完成校验后原子切换，回滚时成套切换。
3. 修订不匹配时失效旧缓存、隔离不兼容向量并告警，重建后再启用。未知修订或代次缺失不得当作相等。政策增强遇到代次不一致保持关闭。用同名同维换权重、不同端点、旧键、缺修订、增量重建、并发切换与回滚验证。当前没有可靠模型修订数据，以上均未验收。

## 复验步骤

在仓库根目录，按 [PostgreSQL 工作流](../../.github/workflows/postgres-integration.yml) 建立两套 Python 3.12 环境。每套独立执行下列命令。仅使用可创建和删除测试库的隔离 PostgreSQL 16 管理 URL，以及专用 Redis 测试库。旧版本脚本会解包固定基线到 .test-data 下，预期 pytest 失败。脚本只捕获测试数据库语句前缀，不应与生产数据混用。

```bash
bash scripts/dev/wp_eng_before.sh
```

```bash
cd backend
python -m ruff check . && python -m black --check . && python -m mypy app
env -u ODIRAG_TEST_POSTGRES_URL python -m pytest -q
../scripts/dev/pg_integration.sh all
python -m pytest -v tests/integration/{test_wp_eng,test_evaluation_dispatch,test_embedding_cache_faults}.py
python -m pytest -q ../deploy/production/tests/test_release_integrity.py
cd ..
python -I scripts/dev/complexity_guard.py review --base f39409401e7d3812a6f7bac15172a961577446d3
python scripts/dev/policy_snapshot.py check && python scripts/dev/policy_snapshot.py mutate
python scripts/repo/check_doc_links.py && python scripts/repo/check_repo_hygiene.py
cd frontend
npm ci && npm run lint && npm run type-check && npm test
npx playwright install chromium && npm run test:e2e && npm run build
```

公开问答矩阵在全量测试内。可另设 MATRIX_OUT 为全新文件记录各组合。封存题与历史私有原卷须由持有人独立复核。保留[冻结契约](NOTICE_TIMING_CONTRACT.md)和[历史台账](ENGINEERING_IMPROVEMENT_REGISTER.md)的 PASS、FAIL、已知误答和误拒。

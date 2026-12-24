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

### E05 补充复现 · 错峰到达的静默连接

[CI 158598439763](https://github.com/flaggielover/ODIRAG/actions/runs/51337031227/job/158598439763) 在 SQLAlchemy 2.1.10 作业的 SQLite 步骤失败，原饱和用例记录 26 次 TCP 接入，预期 16。此时 PostgreSQL 步骤尚未执行。缓存实现与 f65360a 相同。

**根因**　池限制同时借出的连接数。每次获取连接的等待截止点相对于自己的开始时间。当第 11 个请求前事件循环停顿 200 ms，先到的 10 个请求在约 250 ms 超时，后到请求各自 125 ms 的等待预算仍未耗尽。redis-py 已将断开的连接对象归还，唤醒的排队请求会在这些对象上新建 TCP 连接。实测累计接入 26，借出峰值仍为 16。第 17 个请求前停顿时累计为 32。无停顿的对照为 16。调度延迟可重现实验，CI 原机的具体延迟来源不明。

**处理**　按事件循环将客户端与 16 个操作名额绑定。排队前记下当前代次，已借出操作发生 Redis 错误、连接异常或取消时，在归还名额前更新代次。已经排队且跨过故障的请求直接走原有不可用降级路径，不使用断开的连接补位。新请求可立即探测恢复，不设固定冷却时间。保留原连接池、半预算等待、整次超时和禁用重试。外部取消仍向调用者传播。该策略会让同一客户端部分排队的健康键也改走无缓存路径，不改变回答、证据及 grounding 规则。

**复验**　在 backend 下设置 ODIRAG_TEST_REDIS_URL 指向专用实例，分别用两个锁定环境执行以下命令。SQLite 无需设置数据库变量，PostgreSQL 16 使用独立的 ODIRAG_TEST_POSTGRES_URL。

```bash
python -m pytest -q tests/integration/test_embedding_cache_faults.py \
  tests/integration/test_redis_embedding_cache.py tests/unit/test_embedding_cache_batching.py
```

新增故障试验使用服务端事件确认 16 条命令已到达，另有 32 个操作排队，此时主动断开前一批。原实现 get、get_many、set、set_many 均累计 32 条连接，修复后各为 16。新发的单独探测允许第 17 条连接。另验排队及在途取消、两轮健康并发与恢复。原饱和断言保持不变。一次高负载调试在新用例预热阶段就发生了建连超时，另一次只读 GC 观察记录到超过 250 ms 的停顿。两者不能直接归因，仍保留为风险。事件循环被阻塞时无法保证墙钟截止点，未改 GC、超时、重试或既有断言。

### E05 独立复验后的故障隔离

[复验](https://github.com/flaggielover/ODIRAG/pull/39#pullrequestreview-6480567519)在 7df3082 发现单个请求失败会使其余排队操作失去命中。连接代次原先随所有 RedisError 和取消一起变化。现在只在 Redis 连接错误、I/O 超时、系统 I/O 故障或本操作自己的总截止点到达时推进代次。键类型不匹配、拒绝写入、调用方取消只影响原请求。连接故障期间仍可能使健康键降级。连接池、等待及总预算、禁用重试和问答证据门不变。

SQLAlchemy 两版分别连接独占 Redis 7.4.7，用 64 个并发操作复现。五轮单个类型错误下健康命中由 75/315 恢复到 315/315。单独的无 TCP 监听进程限内存后，每轮八次写入收到真实 OOM，五轮其余读取由 40/280 恢复到 280/280。二十轮主动取消下由 300/1260 恢复到 1260/1260。48 个不应答请求，无停顿及第 6、11、17、31 个请求前停顿 200 ms，十组均累计 16 个连接，结束时无占用。

对上述三个文件执行原命令即可运行新增探针。它使用真实 Redis 和独立随机键，模拟写满错误，避免改动共享 Redis 设置。探针移回 7df3082 时三项均在健康命中断言处失败。开发期间在同一解释器发现一次健康读取超时。另一次观测中，类型错误用例内有 295.143 ms 的全代回收，超过 250 ms 总预算，未收到预期类型错误。新增探针改为在独立解释器运行，每次只测试一类故障，保留全部 64 个操作和原预算，未关闭 GC。历史失败保留，调度阻塞仍可导致降级。

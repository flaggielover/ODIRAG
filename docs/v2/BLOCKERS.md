# ODIRAG 2.0 Phase 1 阻塞项与需要人工处理的事项

每项包括：阻塞内容、影响、本阶段的替代做法，以及解除阻塞需要的条件。

## B-01 没有 Docker 或生产数据库（PostgreSQL 已在本地验证）

- **已解除的部分**：在本地 apt 安装的 PostgreSQL 16 上完成了以下验证（PHASE_1_VALIDATION §1）：
  - 迁移升级、`alembic check`、降级与再升级；
  - 0013、0014 对历史数据的回填；
  - 全部后端测试（695 passed），包括每题独立 session 的并发评测。
- **仍未覆盖**：
  - 生产 PG 的版本、扩展和数据量下的迁移耗时与锁表时间。0013 给 `query_traces` 增加列和索引，大表上需要评估维护窗口。
  - 仓库 CI 的迁移冒烟测试使用 SQLite，PostgreSQL 不在 CI 覆盖范围内。
  - `scripts/validate-nginx-configs.sh` 与容器构建需要 Docker，本地未运行，交给 PR 上的 CI。
- **解除条件**：
  1. 在预发 PG 的生产数据副本上执行 `alembic upgrade head`（当前 head 为 `0015_evaluation_execution_lease`，Final Stabilization 没有新增迁移），记录耗时；
  2. 运行一次 `POST /evaluations/jobs`，设置 `concurrency=2`。

## B-02 没有真实 LLM、嵌入或 rerank 服务，也没有凭据

- **影响**：
  - 所有端到端测试运行在测试部署上：SQLite、本地向量存储、确定性的嵌入与 rerank、抽取式生成。
  - 没有任何真实模型评测数字。本阶段**没有**用 mock 冒充模型评测结果。
- **解除条件**：在预发环境配置模型服务后，用 `protocol=production` 跑一次 legacy 集，与历史 oracle 结果配对比较（`GET /evaluations/compare` 会拒绝跨协议比较，需要先用 `legacy_oracle_filters` 重跑一次作为基线）。

## B-03 没有真实语料快照

- **影响**：
  - `corpus_version` 只对 BM25 快照计算指纹，向量库内容没有纳入。BM25 与向量库不一致时，它检测不到（审计 R-06 相关）。
  - legacy 集引用的 chunk id 是否仍存在于当前语料中，无法验证。
- **解除条件**：
  1. 在预发环境运行评测，读取 `corpus_version`；
  2. 增加向量库 point 数与 payload 哈希的离线核对脚本（后续阶段）。

## B-04 没有人工标注员

- **影响**：
  - Benchmark V2 只有基础设施，没有人工题目。
  - legacy 集 0 条双标注，κ 无法计算。
  - 校验器原型只能在单一作者编写的合成数据上评估。
- **需要人工完成**：
  1. 按 `BENCHMARK_V2_SPEC.md` §8 编写题目，包括扰动族，以及措辞不暴露标签的不可答题；
  2. 每道 test 题至少两人独立标注，由第三人仲裁；
  3. 复核 legacy 集中 3 条“拒答题却列了证据”的标签（008、009、016）。

## B-05 没有 NLI 或语义校验模型

- **影响**：`NLIBackend` 只有协议，没有实现。rules-v0 是规则原型，无法处理改写，在 held-out 上有 3 条忠实改写被数字检查误拒。
- **解除条件**：选定可离线部署的中文 NLI 或 MiniCheck 类模型（审计 §7）。在 V2 dev 集上通过 shadow trace 收集配对证据，再决定是否切换（DECISION_LOG DL-05）。

## B-06 无法端到端验证的攻击路径

已验证：

- 后端拦截（单元测试与 chat 集成测试）；
- 前端 DOMPurify 白名单（vitest）；
- CSP 对图片和 fetch 的拦截：在 Chromium 中加载本地 nginx 托管的构建产物，并注入测试载荷。

未验证：

1. **真实 LLM 被检索内容注入后的实际输出。** 需要真实模型。
2. **生产 edge 代理与 CDN 是否改写或去掉 CSP 头。** 需要访问生产环境。
3. **CSS 注入类数据外泄。** `style-src 'unsafe-inline'` 被保留，属性选择器加 `url()` 的路径受 `img-src` 和 `font-src` 限制，但未做浏览器实测。
4. **管理端其他页面中由文档内容控制的字段。** 只修复了 `href` 绑定；纯文本插值由 Vue 转义，但没有逐页审计。
5. **爬取入库链路的投毒（审计 S-03）。** 不在本阶段范围内。

## B-07 部署注意事项（需要运维执行）

- 发布前必须执行迁移到 `0014_evaluation_reproducibility`。新代码读取 `query_traces` 和 `evaluation_runs` 的新列。
- worker 需要加载 `app.tasks.evaluation`，已加入 `celery_app.include`。beat 新增 `mark-stale-evaluations` 任务，周期 300 秒。
- 镜像构建时传入 `--build-arg ODIRAG_SOURCE_REVISION=<sha>`，否则 `code_version` 会退回 git 或 `unknown`。
- 新的 CSP 去掉了 `https:` 图片和 `ws:`/`wss:` 连接。前端代码中没有 WebSocket 或外部图片的使用（已 grep 确认），但 CDN 或第三方嵌入如果依赖这些来源，会被拦截。

---

# Phase 1.5 阻塞项（更新）

| 编号 | 阻塞 | 影响 | 本阶段的替代做法 | 解除条件 |
| --- | --- | --- | --- | --- |
| B-08 | 模型站点（huggingface.co、hf-mirror.com、modelscope.cn）不可访问；没有 torch，没有 GPU（4 vCPU / 15 GB） | NLI、cross-encoder 和 LLM 判定器都**没有运行**；模型许可证与参数量未核对 | 适配器加 toy backend 测试管道；研究脚本把无法运行的方法报告为 not run | 提供可以离线加载的模型目录，或允许访问模型站点；需要 GPU 时提供 Colab 或工作站 |
| B-09 | 没有 Docker | `deploy/local/compose.yml` 没有启动过；容器构建交给 CI | 用 apt 安装的 PostgreSQL 16.15 与 Redis 7.0.15 做真实验证 | 在有 Docker 的机器上执行 `make experiment-up` 和 `make experiment-health` |
| B-10 | 没有 Qdrant 服务；本会话不能下载 Qdrant 发行包（仓库访问范围限制） | Qdrant scroll（`list_point_summaries`）、一致性全量核对的向量部分、Qdrant 客户端复用都未验证 | 内存向量库加接口测试，标注为模拟或未验证 | 在实验栈中启动 Qdrant v1.14.1，运行 `scripts/index/check_consistency.py`，并补一个集成测试 |
| B-11 | 没有人工标注员（延续 B-04） | Benchmark V2 test 集为空；κ 无法计算；校验器只有单一作者的合成数据 | 标注、分歧与仲裁工具已就绪 | 至少两名标注员和一名仲裁者，按 LOCAL_EXPERIMENT_GUIDE §5 执行 |
| B-12 | 没有真实模型与真实语料（延续 B-02、B-03） | enforce 模式的安全效果、检索与生成的实际效果都没有数字 | 确定性 provider，只用于验证管线 | 在预发环境配置模型服务和脱敏语料，运行 `make experiment-eval` |
| B-13 | 没有生产规模的 PG | 迁移 0015 在大表上的耗时与锁表时间未知（列为可空，预计只改元数据，但未测） | 本地 PG 上做了迁移往返 | 在生产数据副本上执行 `alembic upgrade head` 并计时 |

B-01 更新：PostgreSQL CI 已经存在（`postgres-integration.yml`，本阶段增加了 Redis 服务）。原文中“PostgreSQL 不在 CI 覆盖范围内”一句已经过时。

## Final Stabilization 之后

- 未处理的审查发现已登记为技术债 TD-01 至 TD-10，见 `FINAL_STABILIZATION_REPORT.md` §4 和 §7.3。
- B-03 更新：评测的 `corpus_version` 现在覆盖 BM25 中所有影响检索和引用的字段，但仍**不包含**向量库；报告中写明 `vector_store_verified=false`。解除条件不变：先完成 B-10 的 Qdrant 验证。
- 生产发布说明中的 `ODIRAG_ALEMBIC_HEAD` 仍为 0012，这是生产环境的实际状态；部署本 PR 时需要更新为 0015（TD-05）。

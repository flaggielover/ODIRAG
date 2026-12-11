# ODIRAG 2.0 Phase 1 阻塞项与需要人工处理的事项

每项包括：阻塞内容、影响、本阶段的替代做法，以及解除阻塞需要的条件。

## B-01 没有 PostgreSQL、Docker 或生产数据库

- **影响**：
  - 迁移 0013、0014 只在 SQLite 上验证过：升级、`alembic check` 无漂移、降级到 0002 再升级。
  - PostgreSQL 特有行为（并发写 `evaluation_question_results`、`server_default` 的 JSON 字面量、索引）未在真实 PG 上执行。
  - `scripts/validate-nginx-configs.sh` 需要 Docker，未能运行。
- **替代做法**：用本地 apt 安装的 nginx 1.24 执行 `nginx -t`。由于沙箱不支持 IPv6 listen，测试时去掉了 `[::]` 行。
- **解除条件**：
  1. 在 CI 或预发 PG 上执行 `alembic upgrade head`，当前 head 为 `0014_evaluation_reproducibility`；
  2. 执行 `alembic check`；
  3. 运行一次 `POST /evaluations/jobs`，设置 `concurrency=2`。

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

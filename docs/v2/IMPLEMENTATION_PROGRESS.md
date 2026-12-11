# ODIRAG 2.0 Phase 1 实施进度

- 分支：`claude/trusting-turing-iiwjfs`。审计基线：`c6f3153`。未修改 `master`，未部署。
- 证据等级沿用审计约定：**[V]** 本会话中由代码或命令验证；**[I]** 推断；**[未验证]** 环境不具备条件。
- 运行结果与前后对比见 `PHASE_1_VALIDATION.md`。决策理由见 `DECISION_LOG.md`。阻塞项见 `BLOCKERS.md`。

## 提交一览

| 提交 | 任务 | 内容 |
| --- | --- | --- |
| `d3bbd44` | A（P1-1，S-02） | 统一输出 URL 策略、安全 Markdown 渲染、严格 CSP、安全回归测试 |
| `e061885` | C（P2-2，A-03） | 每个 chat 请求（含失败请求）都落 trace：outcome、失败分类、分阶段状态、聚合接口 |
| `2f4c1f2` | E（预注册） | 合成校验器挑战集 v0（60 条），在原型实现之前提交并记录 sha256 |
| `4b5d6af` | E | 可替换的答案校验策略、rules-v0 原型、shadow 模式、审计误放与误拒用例回归 |
| `206c9dd` | B（P1-6，D-05） | 评测 runner 的并发、超时、重试与断点；指标分母修正；带标签的结果分类 |
| `f5b399a` | B（P1-6，D-02、R-05、A-04、D-07） | 生产评测协议、可复现记录、异步任务与续跑、配置对比、配对比较 |
| `2fe802e` | D | Benchmark V2 schema、泄漏检查、按组划分、Legacy 导入 |
| `435dfa7` | 文档 | 进度、决策、阻塞、验证报告；校验器离线实验结果 |
| 本提交 | 文档 | 提交署名改写后的哈希对照；PostgreSQL 16 与 e2e 补充验证 |

## A. 输出安全（P1-1）：已完成，组件级验证

- **[V] 协议相对 URL 漏洞修复。** 后端 `app/rag/output_safety.py` 统一拦截以下内容：
  - Markdown 图片、HTML 标签、引用式链接定义；
  - `javascript:` / `data:` / `vbscript:` 等危险 scheme；
  - 协议相对 URL `//host`、相对链接目标；
  - 不在引用集合中的 URL（按边界匹配，`https://a.cn` 不会覆盖 `https://a.cn.evil`）。

  违反时：
  - URL 或富文本类违规按 `unsafe_model_output` 拒答；
  - 引用类违规按 `model_citation_invalid` 拒答。

  两种情况都写入 trace。此前它们抛出 502，且不记录 trace。
- **[V] 前端纵深防御。**
  - `utils/safeMarkdown.ts` 使用独立的 DOMPurify 实例和白名单标签，没有 img、svg 或媒体标签。链接只允许出现在引用 URL 中，并统一加上 `rel=noopener noreferrer nofollow`。
  - `utils/safeUrl.ts` 用于所有 `href` 绑定：引用卡片、来源、发现任务、爬取任务、文档详情。
- **[V] CSP。** 两套 nginx 配置统一为严格 CSP：`img-src 'self' data:`、`connect-src 'self'`、`object-src 'none'`、`frame-ancestors 'none'` 等。
  - 修复了已验证的缺陷：前端容器的 location 级 `add_header` 会导致 HTML 响应完全没有 CSP 和 X-Frame-Options。
  - 修复了 edge CSP 中 `img-src https:` 放行外部图片的问题。
- **安全回归测试。**
  - `test_output_safety.py`：64 个用例，覆盖正常、恶意与边界情况。
  - `test_deploy_security_headers.py`：CSP 固化，以及 location 级 header 继承规则。
  - `test_chat_grounding.py`：外泄 payload 被拒答，合法引用 URL 放行。
  - `safeUrl.spec.ts` 与 `MarkdownContent.spec.ts`。
- **[V] 真实浏览器验证。** 本地 nginx 加 Chromium 的验证结果见 PHASE_1_VALIDATION §3。
- 无法端到端验证的攻击路径见 BLOCKERS B-06。

## B. 评测基础设施（P1-6）：已完成，SQLite 与本地向量库验证

- **[V] 移除 oracle 过滤泄漏（D-02）。**
  - `protocol=production` 为新默认值：只把问题文本和实验级过滤条件传给检索；`top_k` 默认取部署的 `final_top_k`。
  - `legacy_oracle_filters` 只用于复现历史数据，并在 run、报告和 UI 中标注为 ORACLE。
  - 迁移 0014 把全部历史 run 回填为 `legacy_oracle_filters`。
- **[V] 可复现记录。** 每个 run 记录以下信息，并提供 `GET /evaluations/{id}/config-diff` 与 `GET /evaluations/deployment-config`：
  - `protocol`；
  - pipeline 快照，不含密钥：检索参数、Gate、Grounding、生成模型、prompt sha256、校验器、输出策略；
  - `config_fingerprint`；
  - `dataset_version`：题目快照的哈希，包含标签；
  - `corpus_version`：BM25 内容指纹；
  - `code_version`：构建 revision 或 git HEAD。
- **[V] 异步执行与故障恢复。**
  - `POST /evaluations/jobs` 投递 Celery 任务 `odirag.evaluation.execute`。worker 端每题使用独立的 DB session，因此 `concurrency>1` 是真实并发。
  - 每题有超时控制，瞬时错误有限次重试并指数退避。
  - 每题结果写入 `evaluation_question_results`。
  - `POST /evaluations/{id}/resume` 复用已完成题目；pipeline 或题目标签变化时拒绝续跑。
  - beat 任务把失去心跳的 run 标为 `interrupted`，不会自动续跑。
  - 原同步接口 `POST /evaluations/run` 保持兼容。
- **[V] 区分失败类型。** 报告中每题都带 `outcome` 与 `refusal_cause`：
  - `correct_refusal`、`missed_refusal`、`false_refusal`。其中 `false_refusal` 再按原因细分：`retrieval_empty`、`insufficient_evidence`、`model_refusal`、`generation_error`、`citation_error`、`unsafe_output`、`answer_validation_rejected`。
  - `runtime_exception`、`citation_mismatch`、`retrieval_miss`。
  - `answered_correctness_not_established`：词面指标不能证明答案正确，因此不称为“正确”。
- **[V] 修正无效或恒真指标（D-05）。**
  - 检索排序指标只在有相关 id 的题上平均，新增 `retrieval_assessed_questions`。
  - 删除恒为 False 的 `citation_unbound`。
  - `hallucination_rate` 标注为词面代理指标，不再让实验用例失败，也不再作为对比门槛。
  - 新增 `refusal_miss_rate`。
  - 报告给出 Wilson 95% 区间。
- **[V] 跨 run 比较。** `GET /evaluations/compare` 对共同题目做配对 McNemar 精确检验和固定种子的 bootstrap 区间。协议不同时拒绝比较；数据集或语料不同时给出警告。
- **[V] 错误信息脱敏。** runner 只记录 `异常类型:类别`，不记录原始 message。

## C. 可观测性（P2-2）：已完成

- **[V] 失败请求也落 trace。**
  - 每个 chat 请求，包括检索、生成、持久化等阶段的异常，都写入 trace。
  - trace 字段：`outcome`、`failure_stage`、`failure_category`、`failure_reason`、`request_id`、`stage_status_json`。
  - `stage_status_json` 覆盖 routing、retrieval、rerank、evidence_gate、evidence_selection、generation、citation_validation、output_safety、answer_validation、persistence。
- **[V] 按失败原因聚合。**
  - `GET /chat/traces?outcome=&failure_category=`；
  - `GET /chat/traces/failure-summary?since=`。
- **[V] 敏感信息。** 异常只记录类型、`classify_error` 类别和 provider 标签，不记录 message、URL 或凭据。测试断言了这一点。

## D. Benchmark V2：基础设施已完成；V2 人工数据为 0

- **[V] 已实现。**
  - schema 与 manifest。schema 禁止合成、LLM 生成和 legacy 条目进入 test；test 条目要求至少两名标注员，有分歧时必须有仲裁。
  - 质量检查：完整性、重复、四类跨集合泄漏、模板耦合、Cohen's κ。
  - 按组、固定种子的划分器。
  - Legacy 只读导入与 CLI。
- **[V] 现有 Gold 已标记为 Legacy Benchmark。**
  - `data/evaluation/v2/legacy_phase_j/` 下有 manifest（`LEGACY_BENCHMARK`）、真实检查报告和 README。
  - `data/evaluation/LEGACY_BENCHMARK.md` 给出说明。
  - 原文件未修改。
- 规范：`BENCHMARK_V2_SPEC.md`。
- **尚未进行**：真实 V2 题目的编写与标注。这一步需要人工，见 BLOCKERS B-04。

## E. 语义校验器准备：原型完成，生产策略未切换

- **[V] 可替换的校验策略。**
  - `app/rag/verification/` 包含：`AnswerVerifier` 协议、`LexicalAnswerVerifier`、`ClaimCheck`、`NLIBackend`（只有接口）、`CompositeAnswerVerifier`、`run_shadow_verifiers`。
  - 生产默认仍是 `lexical-constraint-v1`。等价性测试覆盖全部 60 条挑战集。
- **[V] rules-v0 原型。** 包括数字（含中文数字）、否定极性、主体绑定三类检查。composite 只能在 lexical 接受时追加拒绝，不能推翻 lexical 的拒绝。
- **[V] shadow 模式。**
  - 通过 `ODIRAG_ANSWER_SHADOW_VERIFIERS` 开启，默认关闭。
  - 超时时间 250 ms。shadow 校验器抛错或超时都不影响答案。结果写入 trace 的 `shadow_verification`。
- **[V] 审计用例回归。** 4 个 lexical 误放、1 个改写误拒、1 个中文数字编造，以 strict xfail 固定。lexical 一旦被修好，测试会提示移除 xfail。
- **离线实验。** 见 PHASE_1_VALIDATION §6。差异不显著，数据是单一作者编写的合成数据，**因此不切换生产策略**。

## 未完成或延后

| 项目 | 状态 | 原因 |
| --- | --- | --- |
| S-01 prompt 增加不可信数据声明 | 延后 | 会改变生成行为，需要真实模型评测才能判断影响（DECISION_LOG DL-09） |
| R-04 分数阈值量纲 | 延后 | 默认 `retrieval_score_threshold=0.0`，当前不生效（DL-10） |
| D-05 Recall@10 基于截断后的 `final_results` | 未修 | 需要从检索引擎暴露独立的 top-10 排序，改动检索接口（DL-11） |
| D-05 answer point 子串匹配 | 未修 | 需要人工答案点或语义匹配，依赖 V2 标注（DL-11） |
| 真实语料与真实模型上的评测数字 | 阻塞 | 见 BLOCKERS B-01 到 B-03 |

## 提交哈希对照（署名改写）

这 9 个提交最初的 author 是 `Claude <noreply@anthropic.com>`，因为容器内的 git 配置如此，导致提交无法关联到仓库所有者的 GitHub 账号。合并前按所有者要求，把 author 改写为 `flaggielover <147484578+flaggielover@users.noreply.github.com>`（GitHub noreply 地址）。

改写时保持不变的内容：
- committer：仍为 Claude；
- author 日期与 committer 日期；
- 提交说明，包括 `Co-Authored-By: Claude` trailer；
- 每个提交的文件树，已逐一核对完全相同。

因此只有哈希改变。文档中的引用已改为新哈希，旧哈希如下，便于对照已有讨论记录：

| 旧哈希 | 新哈希 | 提交 |
| --- | --- | --- |
| `9abc7ef` | `c6f3153` | 审计文档（审计基线） |
| `eddf797` | `d3bbd44` | A 输出安全 |
| `e94d23a` | `e061885` | C 可观测性 |
| `a90f712` | `2f4c1f2` | E 预注册挑战集 |
| `95a53c7` | `4b5d6af` | E 校验器与 shadow |
| `46523e2` | `206c9dd` | B runner 与指标 |
| `eeeb6bb` | `f5b399a` | B 协议与可复现评测 |
| `e3250af` | `2fe802e` | D Benchmark V2 |
| `50de927` | `435dfa7` | Phase 1 文档 |

`docs/v2/results/verifier_shadow_offline_v0.json` 中的 `code_version` 是实验运行时记录的旧哈希 `95a53c7…`。它对应新提交 `4b5d6af`，两者文件树相同。这是原始实验输出，因此保留原值不改。


---

# Phase 1.5 实施进度（Deep Hardening & Research Preparation）

- 基线：PR #5 未合并，master 没有变化。因此 Phase 1.5 在同一分支上紧接 Phase 1 的提交继续开发，没有重做或重复任何已有提交。未修改 master，未部署。
- 验证细节见 `PHASE_1_5_VALIDATION.md`，指标规范见 `METRIC_SPECIFICATION.md`，校验器研究见 `VERIFIER_RESEARCH.md`，本地实验环境见 `LOCAL_EXPERIMENT_GUIDE.md`。

## 提交一览

| 提交 | 任务 | 内容 |
| --- | --- | --- |
| `099e883` | A | 评测执行租约（CAS 认领与续租）、兄弟用例取消、软超时致命、失败状态如实记录；迁移 0015 |
| `7509523` | A / G | shadow 校验器的超时真正生效（线程执行、记忆化、输入上限） |
| `44b5ace` | A | output-safety-v2 按 marked 语法判定（误拒 5→1）；管线指纹 schema 2 |
| `c66552b` | A | 可选的 PG 测试库、`pg_integration.sh`、PG CI；修复只在 PG 上出现的 resume 竞态 |
| `d540bac` | A | CI runner 固定为 ubuntu-24.04 |
| `6bf6c68` | B | metric spec 2：区分阶段与级别、明确样本规则、簇统计 |
| `b923e45` | B | 记录融合列表的实际深度 |
| `9d2173c` | C | 语料清单、索引一致性检查、BM25 快照 schema 2、`.prev` 保留 |
| `8e161d5`, `20cf987` | D | 不可信检索内容策略（默认 off）及筛查结果 |
| `8a3a383`, `4ddba6a` | E | NLI 适配器、现象开发集、研究脚本及结果（只有 lexical 与 rules） |
| `0de85e9` | B / F | κ 在 p_e=1 时无定义 |
| `b407344` | F | 盲标、分歧与仲裁工作流 |
| `c5b42b3` | F | 脱敏的语料导出，以及带校验的导入 |
| `1048cdb` | F | 一键本地评测与 HTML 报告、实验环境健康检查 |
| `29b6a83` | F | 本地实验 compose（只监听 loopback）、env 模板、Makefile 目标 |
| `425b8bb`, `4b9dac9` | G | BM25 倒排打分（结果逐位相同）及基准结果 |
| `8e2e15e` | B | metric spec 2.1.0：文档级截断修正 |
| `8ba1ba9`, `2f79a92` | G | Redis 嵌入缓存：每个事件循环复用一个客户端，批量往返；PG workflow 增加 Redis 服务 |
| `7792cf6`, `50766ff` | G / C | BM25 重建放到线程、串行化，只读取需要的列；PG 实测结果 |
| `b4d3774` | A | 测试与环境变量和 `.env` 隔离；迁移步骤放进子 shell |
| `5587165` | A | 健康检查使用独立连接，超时不再破坏调用方的 session |
| `0ab5c07` | A | 评测中单题失败回滚共享 session 后，run 不再因 MissingGreenlet 失败（Codex 审查意见） |
| `30bbda9` | A / C | 语料变化后拒绝把旧 checkpoint 与新结果混合（Codex 审查意见） |
| `80f7dab` | A | 按 cause 重试 provider 的瞬时故障（Codex 审查意见） |
| `e2f6c7f` | B | McNemar 精确检验不再溢出（Codex 审查意见） |
| 本提交 | 文档 | Phase 1.5 文档 |

## 状态

| 任务 | 状态 |
| --- | --- |
| A 逆向审查 | 完成。自查发现并修复 9 个缺陷，其中 3 个只在 PostgreSQL 上出现；另外复现并修复了 PR #5 上 Codex 审查指出的 4 个缺陷。没有在生产 PG 上验证 |
| B 指标 | 完成：spec 2.1.0；统计方法的期望值全部手算 |
| C 语料与索引一致性 | 完成；Qdrant 部分未验证 |
| D 提示注入 | 实验功能，默认关闭；第二组只命中 4/12，属于弱信号 |
| E 校验器研究 | 接口与研究脚本完成；NLI 未运行（没有模型） |
| F 本地实验环境 | 脚本已实际运行；compose 未运行（没有 Docker） |
| G 性能与架构 | 4 项改进有实测；Qdrant 客户端复用只给出建议 |

## 未完成或延后（更新）

| 项目 | 状态 |
| --- | --- |
| D-05 Recall@10 截断 | **已修**（spec 2 / 2.1.0）。Phase 1 的 DL-11 中关于这一项的“暂不修”由本阶段取代 |
| D-05 子串匹配 | 已降为诊断指标；语义匹配仍依赖人工标注 |
| S-01 不可信数据声明 | 以实验开关形式实现（默认 off）；启用前需要真实模型评测（DL-18） |
| Qdrant 客户端复用（G-5） | 建议，未实施：没有服务可供验证 |
| 多进程 BM25 一致性（R-06） | 可以检测，没有改架构 |

# Phase 1.5 Final Stabilization

只处理独立审查（对象 f0dae5a）中的合并阻塞项，没有开启新阶段。详见 `FINAL_STABILIZATION_REPORT.md`。

| 提交 | Finding | 内容 |
| --- | --- | --- |
| `88ec674` | P1-01 | stale sweep 改为单条条件 UPDATE |
| `f9475cc` | P1-02 | 每次执行使用独立报告目录，只有租约持有者发布 |
| `8ddcea4` | P1-03 | 语料版本覆盖全部检索字段；run 固定 BM25 快照；漂移时作废 checkpoint |
| `58e27a7` | P1-04 | Redis 基准只删除自己写入的 key；按解析结果校验 URL 主机 |
| `7e9f314` | P2-03 | 严格配对要求题干和 Gold 标签相同 |
| `12a2dcd` | P2-04 | 一致性检查区分 partial 和 unknown |
| 本提交 | 文档 | 最终修复报告；更新验证报告、决策记录和阻塞项 |

状态：P1-01 至 P1-04 已复现并修复，P2-03 和 P2-04 已做最小修复；P2-01、P2-02、P2-05、P3-01，以及 P3-02 的其余部分，登记为技术债 TD-01 至 TD-05。开发暂停，等待 Codex 对本轮修复的差异做定向复核。

## Final Stabilization 定向收尾

Codex 复核 `27dbc70` 后指出三项未关闭（详见 `FINAL_STABILIZATION_REPORT.md` §7）。三项都先在 `27dbc70` 上复现，再修复：

| 提交 | Finding | 内容 |
| --- | --- | --- |
| `88cf0c3` | P1-03-R | 语料版本只在持有租约时写入（单条 token 条件 UPDATE） |
| `7277bef` | P2-03-R | 样本身份使用 Gold filter 标签，不使用检索实际收到的 filter；报告新增 `gold_expected_filters` 和 `retrieval_filters` |
| `71f0b5c` | P2-04-R | 嵌入模型和嵌入版本分别检查 |
| 本提交 | 文档 | 修复报告 §7、指标规范 §7.1、实验指南、决策记录 |

状态：三项均已关闭。新增技术债 TD-10。开发停止。

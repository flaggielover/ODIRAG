# ODIRAG 2.0 Phase 1 决策记录

每条决策的格式：背景 → 决定 → 理由 → 回滚方式。

## DL-01 输出违规改为“拒答并落 trace”，不再返回 502

- **背景**：模型输出含未知引用或 URL 时，原实现抛出 `ProviderResponseError`，接口返回 502，且不写 trace。
- **决定**：
  - 引用类违规按 `model_citation_invalid` 拒答；
  - URL 或富文本类违规按 `unsafe_model_output` 拒答；
  - 两者都写 trace，`output_safety` 报告写入 `evidence_decision_json`。
- **理由**：
  - 对用户来说，这与其他证据不足的拒答一致；
  - 对运维来说，可以按原因统计；
  - 不降低安全标准：违规答案仍然不会返回给用户。
- **兼容性**：`/chat` 的响应 schema 不变。拒答原因中新增的两个枚举值已加入 metrics 白名单。
- **回滚**：revert `d3bbd44`。

## DL-02 URL 策略不做 NFKC 折叠，按边界匹配允许的 URL

- **决定**：
  - 不对模型输出做 NFKC 归一化；
  - 允许的引用 URL 用边界前瞻匹配，避免前缀放行，例如 `https://a.cn` 不会放行 `https://a.cn.evil`。
- **理由**：折叠只会让全角字符构造的“看似 URL”被识别为违规，增加误拒；这类字符串在浏览器中也不会成为可点击的 URL，前端还有白名单渲染作为第二层。

## DL-03 CSP 取最严的可用集合，两套 nginx 配置一致

- **决定**：
  - `img-src 'self' data:`（去掉 `https:`）、`connect-src 'self'`（去掉 `ws: wss:`），并新增 `object-src 'none'`、`form-action 'self'`、`font-src 'self'`；
  - `style-src 'self' 'unsafe-inline'` 沿用基线配置。本阶段没有验证移除 `'unsafe-inline'` 对 UI 的影响，因此不改动；列为后续收紧项。样式注入不能执行脚本，外部资源加载又已被 `img-src`、`connect-src`、`font-src` 限制，剩余风险低；
  - 每个带 `add_header` 的 location 必须重复全部安全头，由测试强制。
- **理由**：nginx 中 location 级的 `add_header` 会丢弃继承的 header。这个行为是 HTML 响应缺少 CSP 的根因。

## DL-04 失败 trace 的持久化是尽力而为，不能掩盖原始异常

- **决定**：`_persist_failure` 先 rollback 再写 trace。写 trace 失败时只记录一条告警，然后重新抛出原始异常。
- **理由**：可观测性不能改变请求的失败语义；用户仍然收到原来的错误。

## DL-05 生产校验器保持 lexical，rules-v0 只在 shadow 中运行

- **背景**：离线实验结果见 PHASE_1_VALIDATION §6：
  - held-out 集上 composite 把误放从 12/40 降到 5/40，但忠实答案接受数从 5/20 降到 4/20；
  - McNemar p = 0.07，不显著；
  - 数据由单一作者合成，不是独立人工评测。
- **决定**：不切换生产策略。提供 shadow 配置项，默认关闭。
- **理由**：Phase 1 规定，在缺乏可信评测证据时不得切换生产策略。
- **切换前提**：
  1. 在人工标注的 V2 dev 集上，以 trace 中的 shadow 数据作为配对证据，误放显著下降；
  2. 误拒不显著上升。
- **补充**：composite 被设计为只能追加拒绝。即使将来启用，也不会放行 lexical 拒绝的答案。

## DL-06 held-out 挑战集先注册，不在其上调参

- **决定**：
  - `verifier_challenge_v0.jsonl` 在 rules-v0 实现之前提交（`2f4c1f2`），并记录 sha256；实验脚本运行前会校验这个哈希。
  - held-out 上暴露的误拒（“两次/两期”、“上一年度”、“近三个会计年度”）被记录为已知局限，没有针对它们修改规则。
- **理由**：避免在同一份数据上既调参又报告结果。审计 D-04 中的适应性过拟合就是这样产生的。

## DL-07 评测默认协议改为 production，historical run 回填为 legacy

- **背景**：历史评测把 Gold 的 `expected_filters` 注入检索（审计 D-02），并使用 `top_k=10`，而生产使用 `final_top_k`（审计 R-05）。
- **决定**：
  - 新增 `protocol` 字段，默认值为 `production`；
  - `top_k` 不填时，按协议取部署值或历史值 10；
  - 迁移 0014 把已有 run 标为 `legacy_oracle_filters`；
  - 不同协议的 run 拒绝做配对比较。
- **API 兼容性**：
  - 请求中的 `top_k` 仍可显式传入；
  - 响应只新增可选字段；
  - `EvaluationMatrixResponse.top_k` 改为可空，前端已同步。
- **行为变化**：
  - 不传 `protocol` 的调用方，得到的指标会与历史值不同，预计更低。这是修正，不是回退。
  - 实验框架的 `metadata_filters` 属于实验配置，不属于 Gold 标签，因此两种协议下都保留。
- **更正**：提交 `f5b399a` 的说明中把 oracle 过滤写成了审计 D-01，正确编号是 D-02。代码注释已在文档提交中改正。已推送的历史不改写。

## DL-08 评测并发只在“每题独立 session”时启用

- **决定**：
  - 同步 API 路径固定 `concurrency=1`。runner 在并发槽内执行 checkpoint，所以共享 session 是严格串行的。
  - Celery worker 为每道题创建独立 session，可以设置 `concurrency>1`。
  - 未提供工厂却要求并发时，在创建 run 之前就拒绝，不会留下孤儿 run。
- **理由**：`ChatService` 通过 session 写 trace，一个 `AsyncSession` 不能被并发任务共用。实现过程中复现过“Session is already flushing”，已修复，并有回归测试。

## DL-09 S-01（prompt 不可信数据声明）延后

- **理由**：
  - 修改 prompt 会改变生成行为；
  - 没有真实模型和人工评测时，无法判断它对忠实性和拒答率的影响；
  - 当前输出侧已有 L0 拦截和渲染白名单两层防护。
- **前提**：在 V2 dev 集上用真实模型做 A/B，并纳入 `prompt_sha256` 指纹对比。

## DL-10 R-04（分数阈值量纲）延后

- **理由**：默认 `retrieval_score_threshold=0.0`，阈值当前不生效，没有正在发生的错误。
- **记录**：如果有部署将阈值设为非零，需要先把它限定为只作用于 rerank 分数。

## DL-11 D-05 中两项指标暂不修

- **Recall@10**：基于截断后的 `final_results`。要修正，需要从检索引擎暴露独立的 top-k 排序，涉及检索接口改动，且依赖 V2 数据才有意义。
- **answer point 子串覆盖**：需要人工答案点或语义匹配，依赖 V2 标注。
- **当前处理**：报告说明中已写明这些指标的含义；结果分类不把已作答题称为“正确”。

## DL-12 Benchmark V2 用 schema 强制规则，而不是靠约定

- **决定**：
  - provenance、test 集准入、双标注与仲裁要求写进 pydantic 校验；
  - 泄漏检查写进 `run_checks` 的阻断错误；
  - 划分器按“共享文档、模板族、变体族或近重复”的连通分量整体分配。
- **理由**：Phase 1 规定合成样本不得冒充独立人工评测数据。约定可以被绕过，校验不能。
- **代价**：test 可能小于目标比例。规范要求报告这个缺口，而不是用不合格条目补足。

## DL-13 Legacy Gold 只读导入，不改原文件

- **决定**：`phase_j_draft.json` 保持原样，sha256 为 `4cd1a2f8…5969`。V2 导入物的 manifest `parent` 字段固定这个哈希。
- **理由**：
  - 保留历史，满足不删除历史的要求；
  - 不修改评测答案来提高指标；
  - 导入时不纠正任何标签。疑似问题（3 条拒答题列了证据）只作为警告报告。

## DL-14 评测错误信息只保留类型和类别

- **决定**：runner 与 run 的 `error_summary` 只写 `ExceptionType:category`。
- **理由**：provider 异常的 message 可能包含 URL 或凭据，不满足不在日志或 trace 中泄漏凭据的要求。
- **测试更正**：`test_evaluation_phase9.py` 原本断言了未脱敏的 message。已改为断言脱敏后的格式，并断言原 message 不出现。

---

# Phase 1.5 决策

## DL-15 评测执行使用单一 owner 租约

- **决定**：run 通过带 `execution_token` 的 CAS UPDATE 认领；每次写 checkpoint 和写最终结果前都续租；失去租约的 worker 立即停止，不写任何状态；心跳超过 stale 窗口的 running 状态的 run 可以被接管。
- **理由**：Celery 的 `acks_late` 加上重投，会导致同一 run 被执行两次。按 owner 判定的单一认领是唯一不依赖时序的做法。
- **回滚**：revert `099e883`；迁移 0015 是纯新增列，可以降级。

## DL-16 trace 写入失败时以失败结束请求

- **决定**：保持现状（见 PHASE_1_5_VALIDATION A.7）：成功路径上 trace 写入失败时，不返回已经生成的答案，改写失败 trace，并抛出原始异常。
- **理由**：每个回答都必须可审计。代价是数据库在请求末尾抖动时，一次本来成功的请求会失败。

## DL-17 metric spec 版本化，逐题记录可重算

- **决定**：
  - spec 1 原样保留，以兼容 API 和已存报告；
  - spec 2 带版本号；改变某些值是否有定义的修改，提升次版本号（2.0.0 → 2.1.0）；
  - 主区间用 cluster bootstrap；
  - κ 在 p_e=1 时无定义。
- **理由**：截断与级别混用，会让历史数字不可比；逐题记录让任何版本的指标都可以重算。

## DL-18 不可信内容策略默认 off，enforce 模式属于实验功能

- **决定**：
  - off 时，请求、上下文与指纹都与以前逐字节相同；
  - observe 只在 trace 中记录；
  - enforce 需要显式开启，并且必须先在真实模型上做安全评测。
- **理由**：第二组未参与调参的合成攻击只命中 4/12，筛查器不能作为防线；提示词隔离的效果依赖具体模型，必须实测。不降低拒答标准，也不宣称已经解决注入问题。

## DL-19 NLI 等语义校验只做研究接口，不设生产开关

- **决定**：`nli.py` 不接入 chat 管线；运行时不下载模型（`local_files_only`）；留出集 sha256 固定，不用于调参。
- **理由**：没有在留出集上得到证据之前，不能切换生产策略（Phase 1 规则）。

## DL-20 BM25 改为倒排打分，接受构建变慢

- **决定**：采用与 rank_bm25 逐位相同的倒排打分。构建慢约 50%、构建峰值内存高约 20%，这两项代价如实记录并接受。
- **理由**：检索是请求路径，构建是离线路径或后台线程；以旧实现为 oracle 的等价性测试防止检索质量发生变化。

## DL-21 进程内 BM25 重建：在线程中构建，按 runtime 加锁串行化

- **决定**：在线程中构建；读取、构建、替换、保存四步串行执行；不改变多进程架构（R-06 仍然存在，但可以检测）。
- **理由**：消除事件循环的长时间停顿，以及旧索引覆盖新索引的竞态；多进程一致性需要共享索引服务，超出本阶段范围。

## DL-22 Qdrant 客户端复用暂不实施

- **决定**：只记录为建议（G-5）。
- **理由**：没有可用的 Qdrant 服务来验证改动；不修改无法验证的生产路径。Redis 上同类改动的实测结果（G-4）可以作为参考。

## DL-23 健康检查的数据库探测使用独立连接

- **决定**：用 session 所属 engine 的独立池连接执行 `SELECT 1`。
- **理由**：超时取消会破坏调用方 session 的事务，导致告警刷新在数据库变慢时报 500。代价是每次健康检查多借用一个池连接。
- **回滚**：revert `5587165`。

## DL-24 语料变化时拒绝 resume，而不是自动合并或丢弃 checkpoint

- **决定**：run 已有 checkpoint 且语料版本与当前索引不同时，resume 失败并提示开新 run；没有 checkpoint 的 run 记录实际评测的语料；运行期间语料变化时，在写报告之前失败。`allow_config_change` 保留为显式的人工覆盖。
- **理由**：不同语料上测得的结果混合后，指标没有可解释的含义。静默丢弃 checkpoint 会浪费已付出的模型调用；自动合并会让报告失真。显式失败最容易审计。
- **回滚**：revert `30bbda9`。

## DL-25 Provider 重试按异常的 cause 判定

- **决定**：只有 `ProviderUnavailableError` 的 cause 是传输错误、可重试异常或 408/425/429/5xx 时，才重试。
- **理由**：认证失败、请求错误和缺少配置，重试只会浪费时间和额度，还会掩盖配置问题。重试次数和退避策略不变。
- **回滚**：revert `80f7dab`。

## DL-26 Stale sweep 用单条条件 UPDATE，不加应用层锁（P1-01）

- **决定**：在 WHERE 中写明「仍为 running 且心跳过期」，依靠 PostgreSQL 在等待并发写入后重新判断条件的机制；同时清空 execution_token。
- **理由**：这是最小的正确改动，不需要重新设计 Celery 或租约体系。
- **回滚**：revert `88ec674`。

## DL-27 每次执行使用独立报告目录，而不是提前检查租约（P1-02）

- **决定**：目录名为执行 token；发布动作就是在持有租约的事务里写入 `result_path`；只在 run 进入终态 completed 之后清理其他 token 目录。
- **理由**：检查和写入之间总有时间窗口，只有「不共享写入目标」才能真正消除竞态。历史 run 通过 `result_path` 访问报告，不受影响。
- **回滚**：revert `f9475cc`。

## DL-28 语料版本改为带作用域前缀的新格式，旧格式不视为等价（P1-03）

- **决定**：采用 `bm25-retrieval-v2:` 前缀；带旧版本 checkpoint 的 run 在 resume 时拒绝并说明原因；检测到运行中漂移时，把 checkpoint 标为 `invalidated`（保留，不删除）；报告明确写 `vector_store_verified=false`。
- **理由**：旧指纹无法证明标题、metadata 和来源相同，宁可拒绝，也不把不可比较的结果混在一起。不改写任何历史记录。
- **回滚**：revert `8ddcea4`。回滚后，用新格式记录的 run 在 resume 时会因版本不一致被拒绝。

## DL-29 严格配对与一致性状态（P2-03、P2-04）

- **决定**：配对必须是同一个样本（题干和 Gold 标签都相同），无法验证的样本不参与配对；一致性检查区分 partial 和 unknown，partial 的退出码为 3，可以用 `--allow-partial` 显式接受。
- **理由**：不能把无法验证的部分说成已经验证。
- **回滚**：revert `7e9f314` 和 `12a2dcd`。

## DL-30 语料版本的写入与租约校验放在同一条语句中（P1-03-R）

- **决定**：使用 `UPDATE ... WHERE id AND execution_token AND status='running'`，不采用「先检查、再写入」。
- **理由**：分开的检查总会留下竞态窗口。条件 UPDATE 与 stale sweep（DL-26）采用同一种模式，不需要应用层锁。
- **回滚**：revert `88cf0c3`。

## DL-31 样本身份使用 Gold filter 标签，报告同时记录实际检索 filter（P2-03-R）

- **决定**：报告新增 `gold_expected_filters` 和 `retrieval_filters`；`expected_filters` 保持原值，以兼容旧的读取方；没有 Gold 标签的旧报告一律视为不可验证，不按协议推断其中的 Gold。
- **理由**：在 legacy_oracle 协议下，旧的 `expected_filters` 是 Gold 与实验 filter 的合并结果；在 production 协议下，它根本不含 Gold。两种情况都无法可靠地还原出 Gold 标签。指标数值没有变化，因此不提升 `METRIC_SPEC_VERSION`，只在比较输出中写入 `item_identity_version: 2`。
- **回滚**：revert `7277bef`。

## DL-32 嵌入空间检查：已知冲突优先于信息缺失（P2-04-R）

- **决定**：模型和版本分别判断；任一项有已知冲突即为 inconsistent，`--allow-partial` 不能接受。
- **理由**：缺失一项信息并不能抵消另一项的冲突。
- **回滚**：revert `71f0b5c`。

## DL-33 Legacy 摘录文本撤出 HEAD，原文件可逐字节还原（数据治理，修订 DL-13）

- **决定**：
  - `phase_j_draft.json` 与 `legacy_phase_j/items.jsonl` 不再提交，改为提交“撤出版”：只把 90 个摘录文本值替换为 `withheld:sha256:<哈希>` 占位，其余字节不变。
  - 原文件内容不改，sha256 仍为 `4cd1a2f8…5969` 和 `dd265dac…`，可用 `scripts/governance/withheld_text.py restore` 逐字节还原并校验。manifest 的 `parent` 与 `items_sha256` 不变。
  - 只读取题面、标签的工具在原文件缺失时改读撤出版；需要摘录文本的工具必须先还原，不会悄悄读到占位符。
- **理由**：
  - 摘录来自政府网站页面，再分发依据未经确认，也没有法律审核；可公开访问不等于可再分发。
  - 其中 3 个摘录含以职务身份出现的个人姓名，没有研究用途。
  - DL-13 要求不改历史数据：原内容和所有历史哈希都保留，变化的只是仓库是否继续分发这段文本。
- **未做**：没有改写 git 历史，没有 force push。历史提交中的同一文本是否清理，由项目所有者决定（`docs/governance/DATA_GOVERNANCE.md` §8）。


## DL-34 发布边界按性质判定，不按长度；还原需显式授权；发布前置条件登记（数据治理第四轮）

- **决定**：
  - 正文子句只要复制或改写了语料的表达，不论长短都不进入公开 HEAD：
    - 测试夹具和文档举例改为纯合成文本；
    - 答案键和结果值只发布哈希。
  - 保留的只有书目标识（文件名称、文号、标准号、机关、日期、行政区划），用来指明结果针对的是哪份文件。它们不视为已获授权，列入法律审核范围。
  - 撤出文本的还原与答案要点的抽取都必须带 `--authorized-local-use`。没有任何 CI、setup 或测试调用它们，也没有任何工具联网下载。
  - 语料再分发许可、法律审核、人工隐私审查（以及研究数据所需的独立人工标注）登记为正式数据发布的前置条件，当前状态如实记为“未取得 / 未进行”（`docs/governance/DATA_GOVERNANCE.md` §11.5）。
- **理由**：项目所有者第四轮决定。“短”不构成再分发依据；按长度设阈值无法审计，也会把逐字的正文子句当成标识。
- **影响**：
  - PR #6 的候选答案要点全部撤出；
  - PR #9 的夹具和 5 个“正文开头”主体改为合成文本或哈希；
  - master 的 `test_evidence_sufficiency.py` 夹具改为合成文本。
  - 所有完整数据仍可在本地逐字节复现，冻结结果的指标没有重算或改动。
- **未做**：不改写历史，不 force push，不伪造任何审核结果。

## DL-35 撤出版不能当作答案；常规恢复只读显式本地输入（第五轮，DG-R）

- **背景**：Codex 第五轮复核发现，`import-legacy` 会把 `phase_j_draft.withheld.json` 的 90 个哈希占位符当作答案要点导入；常规恢复命令 `restore --from-git` 仍能直接从 git 历史恢复原文。
- **决定**：
  - 需要真实答案或证据文本的入口（`import-legacy`、本地评测）遇到 `withheld:sha256` 占位符时，以明确错误拒绝，不输出文件；只读题面和标签的功能不变。
  - `restore` 只读所有者显式指定的本地文本目录。读取 git 历史改为单独受控的 `archive-extract`：必须给出完整钉住提交号和授权参数，CI 中拒绝运行，git 只读本地对象，只写文本文件。`restore --from-git` 移除。
  - 哈希守卫扩展到 Markdown 的整值片段，并用合成测试写明它无法发现嵌入片段。
- **理由**：一份看似完整、实际用哈希评分的 benchmark 比报错更危险；从历史恢复原文必须是有意的、受控的单独操作。
- **未做**：没有恢复真实原文，没有扩展不设边界的扫描，没有改写历史。

- 第六轮补充：归档条件集中到 `require_archive_extract_allowed`，由 `archive_extract()` 在函数入口执行，直接调用与 CLI 受同样约束。`CI`、`GITHUB_ACTIONS` 按变量是否存在判断，空值也拒绝。git 另加 `GIT_ALLOW_PROTOCOL=none`。先核对全部 artifact 再写出，被拒绝时不留输出（DATA_GOVERNANCE.md §13）。独立审查后又补了三处：只接受已提交登记表中的 artifact；`withhold --write-texts` 需要显式授权；暴露扫描的 git 调用只读本地对象库（§13.4）。
- 第七轮补充：归档只信任代码中固定的登记表锚 `TRUSTED_REGISTRY`。锚记录完整提交号、git blob id 和 SHA-256，从本地对象库读取并核对。工作树登记表只要与受信内容不同就拒绝。调用方不能另指版本。锚只能通过经审查的代码改动更新。威胁模型写明：这个机制防止正常工具信任被篡改的数据登记表，但不能对抗任意代码执行或被篡改的工具本身（DATA_GOVERNANCE.md §14）。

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

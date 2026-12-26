# WP-JDG 合成费用预检

Codex 基于 `62b80b1` 新增离线脚本、专测和本文，交 Claude 独立复核。工具只核对合成记录，零外呼，不读取凭据，不派发请求，不授予执行或发布权限。与 #67 的字符计数预演分开，字符数不能直接换算费用。正式执行仍由 Claude 负责，依赖 WP-VER、负责人批准费用、可用模型及授权数据。未批准预算为零。

## 使用

在仓库根目录用 Python 3.12 运行。PLAN_SHA256 应从独立冻结记录取得。两个 UTF-8 JSON 文件各不超过 16 MiB。只允许下述字段，摘要均为 64 位小写十六进制 SHA-256。不得填入题面、原文、提示、密钥或真实用户标识。

```bash
python -I scripts/eval/jdg_budget_preflight.py plan.json ledger.json --plan-sha256 "$PLAN_SHA256"
(cd backend && python -m pytest -q tests/unit/test_jdg_budget_preflight.py)
```

完整合成例见专测的 `sample()`。计划摘要按文件原始字节计算，含换行。由审查人独立确认计价口径、版本及每个提示的证据范围。不可用待核清单反填受信摘要。

|记录|字段和约束|
|---|---|
|计划|schema 固定为 `jdg-simulation-v1`。model_revision、tokenizer_revision 是版本摘要。currency 为三个大写字母。cap_micros 是非负整数预算，每单位货币等于一百万微单位。input_micros_per_million、output_micros_per_million 为每百万 token 的微单位正整数单价。claims 是非空数组。|
|每个声明|answer、claim 为回答和声明摘要，二者组合唯一。prompt 是包含系统指令、用户消息和模板的完整请求内容摘要，计划中唯一。evidence 是按实际编号排序的已绑定片段摘要，非空且不可重复。prompt_chars 至多 6000，input_tokens 对应指定分词器的完整输入，max_output_tokens 至多 300，attempts 包括所有可能重试。四项均为正整数。|
|清单|plan_sha256 绑定独立冻结的计划，rows 列出每次模拟尝试。每行 id 为全局唯一的尝试摘要，prompt、evidence 与计划逐项匹配，attempt 按同一提示从 1 连续编号。state 可为 timeout、pending 或 planned。同一提示中，历史未结算尝试须排在未来计划之前。|

逐笔对输入、最大输出分别乘单价、除以一百万并向上取整，再求和。超时及账单待定的预留不释放，unsettled_micros 已包含在 reserved_micros 内。按 #67 预演口径，同一回答所有声明合计最多两次，重试也计入。AC-I02 另须独立统计真实平均调用数。仅支持上述双费率模型，阶梯费、起收额、附加税或不可确定的计费项需要另行审核。

退出 0 表示本次模拟未超出所给限额，1 表示超额或超次，2 表示输入不完整、错绑或无效。所有审核结果均含 `execution_authorized=false`。测试例中两次尝试各预留两个微单位，第一次超时后仍需四个微单位。预算为三时必须阻断。

脚本只检查两份记录的一致性，无法认证计划签发人、片段的合法来源、实际发送的内容、分词器输出或真实账单。正式验证还需独立核对这些来源、复用既有共享预算和传输层计量、核验提示防护与超时、报告错误率、费用、延迟及误放误拒。真实 LLM Judge 和 NLI 均未验证，AC-I02 仍阻断。

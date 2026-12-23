# WP-CFG · 能力配置

冻结起点为 `fab6325940570ae47ec3043e5a374ef3f6147010`。依据[实施计划](PHASE_6_IMPLEMENTATION_PLAN.md)和[架构](PHASE_6_PRODUCTION_ARCHITECTURE.md)。

## 验收矩阵

- 范围。校验五类模式、预算、验收记录标识与环境。未接线的档位不能伪装成已执行，默认关闭，保留 observe。
- 专项。逐项覆盖环境变量、越界值、非法 ID、非 Staging 强制档、无副作用及启动审计。
- 共同门槛。Ruff、Black、mypy、复杂度、SQLite 与 PostgreSQL 16 全量、前端和发布完整性检查通过。保留原有跳过、预期失败与历史限制。需要真实模型或人工证据的格子单独记录，缺少时标明未验证。
- 交叉验收。以精确 HEAD 和 Claude 独立结论为准。未授权启用、生产部署或发布。

## 配置与回滚

环境变量前缀为 ODIRAG_。CLAIM_VERIFICATION、NLI、ADAPTIVE_RETRIEVAL、POLICY_ENRICHMENT 的 _MODE 接受 off、shadow、enforce。UNTRUSTED_CONTENT_MODE 保留 observe 拼法。字段和硬上限见 [CapabilitySettings](../../backend/app/capabilities.py)，NLI 非 off 时须指定模型。五项默认都关闭，既有词法门、证据门和限流不变。

每个 enforce 仅可在 staging 配置，须有本项 _ACCEPTANCE_ID。首字符为 ASCII 字母或数字，总长最多 96，后续可用字母数字、点、下划线、冒号和短横线。这里只校验引用格式，签署和记录真实性仍需按实施计划核对。四项新能力尚未接线，运行时拒绝其 enforce，shadow 只记录请求档位，不执行推理或调用供应商。旧的不可信内容 enforce 增加环境和记录校验。上线前须检查原有环境变量，回滚时先降档再重启，启动日志 capability_configuration 只记录环境与请求档位。

未配置的可选环境变量应删除整行。留空仍表示提供了值，`ODIRAG_*_ACCEPTANCE_ID`、`ODIRAG_NLI_MODEL` 和 `ODIRAG_POLICY_ENRICHMENT_AS_OF` 即使在 off 档也会校验格式。开发、测试和生产环境均不能配置 enforce。

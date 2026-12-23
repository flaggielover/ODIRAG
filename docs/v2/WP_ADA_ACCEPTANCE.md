# WP-ADA · 自适应检索评测

冻结起点为 `fab6325940570ae47ec3043e5a374ef3f6147010`。依据[实施计划](PHASE_6_IMPLEMENTATION_PLAN.md)和[架构](PHASE_6_PRODUCTION_ARCHITECTURE.md)。

## 验收矩阵

- 范围。依赖 WP-0、WP-TR 与固定检索。只做离线影子对照，复用 EngineSearchBackend，不接入回答。
- 专项。同候选预算和 final k 比较固定 5、10、15 与自适应。核对失败、超时、预算、证据覆盖、上下文代价及主结果不变。真实混合检索未验不得晋级。
- 共同门槛。Ruff、Black、mypy、复杂度、SQLite 与 PostgreSQL 16 全量、前端和发布完整性检查通过。保留原有跳过、预期失败与历史限制。需要真实模型或人工证据的格子单独记录，缺少时标明未验证。
- 交叉验收。以精确 HEAD 和 Claude 独立结论为准。未授权启用、生产部署或发布。

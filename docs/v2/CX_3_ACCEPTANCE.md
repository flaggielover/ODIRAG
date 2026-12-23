# CX-3 · 附件解析拆分

冻结起点为 `fab6325940570ae47ec3043e5a374ef3f6147010`。依据[实施计划](PHASE_6_IMPLEMENTATION_PLAN.md)和[架构](PHASE_6_PRODUCTION_ARCHITECTURE.md)。

## 验收矩阵

- 范围。先冻结当前上游文本、原生解析、缓存、OCR、缺失与错误分支的审计输出，再拆解 parse_attachment。
- 专项。对照全部字段和提交次数，比较时归一化时钟与路径。现有缓存键、错误码、异常及解析顺序保持不变。
- 共同门槛。Ruff、Black、mypy、复杂度、SQLite 与 PostgreSQL 16 全量、前端和发布完整性检查通过。保留原有跳过、预期失败与历史限制。需要真实模型或人工证据的格子单独记录，缺少时标明未验证。
- 交叉验收。以精确 HEAD 和 Claude 独立结论为准。未授权启用、生产部署或发布。

# 附件引用中的来源更名

Codex 从 #60 合并后的 `d96a40387010c9412c6543fad1ce134ff3f7ed90` 修复，待 Claude 独立复验。依赖[附件候选核对](ATTACHMENT_EVIDENCE.md)与[解析快照](ATTACHMENT_SNAPSHOT.md)。本次仅调整读取附件命中时的名称核对，新增专用集成测试及本记录。

## 复现与修复

本地测试应用中先重建已批准文件的索引。第 1 页的问答引用带有来源名 Fixture。管理员用 `PUT /api/sources/{id}` 把名称更新为 Updated agency，响应已返回新名，问答仍引用 Fixture。重建后恢复。旧版会核对官方状态，但名称变化不会改变文档版本或附件解析快照。原基线新增三项测试均失败。

现在在原有批量查询中同时读取当前名称。每个含 source_name 的附件候选必须原样匹配。任何一侧有旧名称都排除该命中，记录 stale_attachment_excluded。另一侧有独立有效命中时保留它。没有适用证据时拒答，重新索引并刷新两路候选后才恢复相应命中。未绑定来源的文档不得借用旧名。未携带名称的历史候选仍按原有字段核对，不补写来源或提升官方状态。

## 验证

在 backend 目录执行以下命令。

```bash
python -m pytest -q tests/integration/test_attachment_source_name.py tests/integration/test_attachment_snapshot.py tests/integration/test_attachment_read_lifetime.py tests/integration/test_attachment_evidence.py tests/unit/test_attachment_evidence_guard.py
```

SQLite 合成验证 30 项通过，PostgreSQL 专用锁等待测试 1 项跳过。覆盖正常引用、管理员更名、四种检索模式、问答拒绝旧名、重建恢复、无来源、同 ID 不同来源名。监听 SQLAlchemy 连接池与语句事件，单独读取普通正文时零借用零 SQL，两路附件共享一次借用和一次 SQL。独立验收仍须在 PostgreSQL 16 复跑并核对真实负载。

范围限于附件候选在数据库核对时的来源名称。普通正文、同名来源的身份变更、文档标题或链接的未版本化直接改写、核对之后的并发变更均不在此保证内。没有修改索引写入、解析器、OCR 门槛或缺页契约。两页合成 PDF 的异常识别槽位与全文不一致仍须另行处理。

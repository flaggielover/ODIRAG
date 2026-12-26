# NEW-24 单句否定的来源核验原型

Codex 负责本地实现，Claude 待独立复验。联合基线 `b29fb74` 在 #57 `a780b42` 上合入 #60 `09ae289`。此分支仅用于隔离实验。**不具备合并或发布条件。**

## 变更与约束

- `repositories/indexing.py` 在 BM25 重建时，通过原有查询内的 EXISTS 检查第一片的正文与库内正文完全一致、无其他分片、无附件且无遗留附件标记。未取回原文件或正文副本，未新增检索 SQL。只比较已经入库的正文，不能证明源网站没有遗漏。
- `services/bm25.py` 将核对过的数据库记录绑定到进程内的元数据对象。搜索元数据字典、排序、检索指纹、跟踪 JSON 和持久化快照均不增加键。客户端或存储的 JSON 即使声明完整也不能建立此绑定。当前证明只覆盖重建时的状态，无法感知未同步的并发变更。
- `rag/notice_events.py` 与 `rag/notice_denial.py` 检查证据来源、标识、版本、标题和内容。只对完整的单项否定免除本条变更，其他文书、并存变更、不同主体、截断、带附件或未核实的片段不能据此豁免。`rag/revision_conflict.py` 删除了局部按召回段数推定的否定逻辑，保留逐字更正检查。
- `test_revision_conflict.py` 保留原断言，给否定用例补齐可信记录，追加伪造场景。`test_revised_notice.py` 增测原有明确问法。`test_notice_denial.py` 检查单次读、截断、缩进、未召回的后续段、附件、混合事件、记录错配、旧快照和伪造元数据。

## 结果和未解风险

执行日期复验采用 [同一组 144 问](NEW_24_25_REVISION_GATE.md)。13 组已改期，11 组未改期，每组六种问法。各次请求的双路召回都包含该组全部文档。

| 版本 | 78 问中答旧日 | 78 问中冲突拒答 | 66 问中引用原日 | 66 问中误拒 |
|---|---:|---:|---:|---:|
| master `23c357d` | 42 | 36 | 54 | 12 |
| #57 `63b7bd9` | 6 | 72 | 42 | 24 |
| #57 `a780b42` | 0 | 78 | 54 | 12 |
| 本地原型，刚完成库内重建 | 0 | 78 | 66 | 0 |

首版在列清单里直接比较文件正文，未通过原有 `test_indexed_chunk_read_selects_no_document_bodies`。已将正文约束放入 EXISTS 的条件，只让数据库返回存在性。旧断言保留。

**跨进程存在结果差异。** 旧快照和新快照都能加载。进程内证明不随 JSON 持久化。快照重载后、仅有向量结果时，以及段落拆分、缩进被归一化等正文无法逐字验证的情况，继续按既有时效门拒答。同一检索指纹在重启前后可能产生不同的问答结果。上线前须解决重建与重载的一致性、旧索引和多进程的可验证来源问题，验证数据库重建成本并完成独立复验。此次仅有离线功能测试，未计作能力验收。

SQLite 复跑 13 份测试文件，1,785 通过，1 项 PostgreSQL 锁等待测试未运行，另有 crypt 弃用警告。Ruff、Black、mypy 和复杂度检查通过。复跑命令在 backend 目录执行。

```bash
python -m pytest -q tests/{unit/test_revision_conflict,unit/test_notice_ownership,unit/test_evidence_sufficiency,unit/test_timing_relations,integration/test_timing_contract_matrix,integration/test_revised_notice,integration/test_notice_denial,integration/test_bm25_rebuild_path,unit/test_bm25_postings,unit/test_attachment_evidence_guard,integration/test_attachment_read_lifetime,integration/test_attachment_snapshot,integration/test_attachment_evidence}.py
```

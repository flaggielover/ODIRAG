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

## 可选的离线重载核验

以 `20502ee` 为基线，Codex 新增 `backend/app/experiments/bm25_verified_reload.py`、专用集成测试和本节。Claude 待复核。仅测试显式调用，未注册到应用启动或重载路径。

`verified_reload` 先在字节和分段数预算内读取文件，拒绝重复键与缺少第 2 版清单的旧格式。使用传入的可信 `BM25RebuildService` 执行一次数据库重建。按顺序比较每个分段的文档身份、来源、版本、标题、正文、全部元数据及 JSON 类型，再核对清单、嵌入空间和分段配置。把同一批字节交给标准加载器，在进程私有的临时目录内复核其输出、内容指纹和检索指纹。任一比较失败即抛出异常。唯一可返回的对象是数据库重建结果。旧格式仍可直接加载，但无法据此授予完整性证明。

**比较范围**限于快照实际记录的字段。原始整份文件不在快照中。若仅库内整文变化而未更新分段或版本，分段和检索指纹可能仍与快照一致。此时只使用数据库重建时的完整性判断，不继承先前的证明。该情况单独测试，仍触发冲突拒答。不会修复上游漏重建、非同步更新或跨进程切换。重建中断或数据库失败不得退回未验证的快照。

重载后复跑上述 24 组六问。每题的问法、答案全文、拒答原因和两路文档身份记录与刚重建的 144 条记录逐字节相同，78 次冲突拒答和 66 次原日引用。直接调用 `BM25Index.load` 仍按原测试保守拒答。明确禁止把这一结果外推为默认启动时的表现。

SQLite 本地微测使用 100 个单段合成文档、70,433 字节快照，每种路径各执行 5 次。计时包括调用到返回，排除数据准备与初次写入。常规加载中位 5.833 ms，数据库重建 14.692 ms，重建并核验 47.825 ms。前者不读数据库，后两者各读一次。仅记录一次机器上的观测，不是性能门槛或生产容量结论。字节和分段预算限制快照输入，不能限制数据库原有重建的内存开销。超时只阻止接收迟到结果，不能保证立即停下已经开始的同步工作。核验读取 BM25Index 的内部文档列表，后续索引实现变更需要同步复核。

在 backend 目录运行 `python -m pytest -q -s tests/integration/test_verified_bm25_reload.py` 复跑一致性、数据库变化、伪造、超时及成本检查。

### PostgreSQL 补测及计时标签

在 `0f5e77e` 上使用仓库工作流指定摘要的 PostgreSQL 16.16 一次性容器，SQLAlchemy 2.0.52，专用重载与完整否定测试 43 项通过。原测试打印语句写死了 SQLite，导致该次 PostgreSQL 计时误标，应用日志中的驱动为 postgresql+asyncpg。保留此记录，修正为从数据库引擎读取方言。对同一 100 文档、70,433 字节用例单独复跑，两端各通过一次，观测如下。

|方言|直接加载中位 ms|数据库重建中位 ms|重建核验中位 ms|
|---|---|---|---|
|sqlite|12.325|11.876|42.833|
|postgresql|5.717|15.675|32.428|

分别在两个进程运行，机器上另有测试负载。不能据此推断数据库优劣。直接加载仍没有可信整文证明。尚缺大规模内存与延迟、运行时原子切换、旧索引兼容和独立复核。未接入启动路径。

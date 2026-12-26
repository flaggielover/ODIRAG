# EV-1 开发暴露清单

按[隔离设计](INDEPENDENT_EVALUATION_PLAN.md#3-隔离设计)在获授权的私有环境离线处理。此工具不接数据库，不接收题面、标签或原始 trace。先由保管人从独立的开发运行台账核定查询范围和索引代次，再用只读导出投影 ID。若有丢失、截断、未落 trace 或历史 ID 映射不完整，停止封存，不能靠缩小台账取得通过。

## 输入

UTF-8 JSONL，每行仅有指定字段，标识符按原值精确比较。导出方应先统一跨版本 ID 并核对行数与摘要，禁止把授权待确认的数据提交到仓库。

| 参数 | 每行内容 |
|---|---|
| --registry | document_id 和 document_family 两个非空字符串。全量文档及历史版本、解读、修订，每个文档恰好一行，不得用临时自造的族填空 |
| --development | 仅 document_id，可重复传文件。覆盖 candidate_corpus_v1 元数据、Phase J/Gold、研究集和回归集，包含所有 source_document_ids 及 evidence_spans 引用 |
| --manifest | 仅 trace_id，来自预期开发查询清单，不能从待校验结果复制 |
| --traces | trace_id 和下述五个 QueryTrace 字段，必须与预期清单一一对应。每个阶段均为数组，每个元素只保留 document_id。无命中保留空数组，不得把未知阶段当空数组 |
| --out | 预先创建的私有目录，不能存在同名文件 |

以下只展示格式，不能用作评测数据。

```json
{"trace_id":"t1","bm25_results_json":[{"document_id":"d1"}],"vector_results_json":[],"fusion_results_json":[],"rerank_results_json":[],"final_context_json":[]}
```

```bash
PYTHONPATH=backend python scripts/eval/ihs_exposure.py \
  --registry "$PRIVATE/registry.jsonl" --manifest "$PRIVATE/expected.jsonl" \
  --development "$PRIVATE/corpus.jsonl" --development "$PRIVATE/other.jsonl" \
  --traces "$PRIVATE/projected.jsonl" --out "$PRIVATE"
```

先取开发文档与五阶段所有命中的并集，再按注册表扩展到整族。成功后把 0600 的 documents.txt、families.txt 分别传给 independent_set.py 的 --exposed-documents、--exposed-families。保管人另存源清单摘要、查询范围、索引代次、时间和授权记录。工具只能验证给定投影，不能证明上游导出完备或族划分正确。输入或写入失败返回 2，不覆盖旧文件。不要在已有产物的目录重跑。

## 本地验证

在 backend 下运行 `python -m pytest -q tests/unit/test_ihs_exposure.py`，合成夹具 23 项通过。覆盖裁剪前命中、兄弟版本、登记冲突、重复键、缺失或多余 trace、原文混入与写入回退。尚无授权生产投影，EV-1 实际清单、EV-2、独立人工评测及 G3 均待验。

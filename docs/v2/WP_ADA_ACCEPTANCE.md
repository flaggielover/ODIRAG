# WP-ADA · 自适应检索评测

冻结起点为 `fab6325940570ae47ec3043e5a374ef3f6147010`。依据[实施计划](PHASE_6_IMPLEMENTATION_PLAN.md)和[架构](PHASE_6_PRODUCTION_ARCHITECTURE.md)。

## 验收矩阵

- 范围。依赖 WP-0、WP-TR 与固定检索。只做离线影子对照，复用 EngineSearchBackend，不接入回答。
- 专项。同候选预算和 final k 比较固定 5、10、15 与自适应。核对失败、超时、预算、证据覆盖、上下文代价及主结果不变。真实混合检索未验不得晋级。
- 共同门槛。Ruff、Black、mypy、复杂度、SQLite 与 PostgreSQL 16 全量、前端和发布完整性检查通过。保留原有跳过、预期失败与历史限制。需要真实模型或人工证据的格子单独记录，缺少时标明未验证。
- 交叉验收。以精确 HEAD 和 Claude 独立结论为准。未授权启用、生产部署或发布。

## 试验与决策

仅作离线准备，未接入 chat，未打开 shadow。前置项 #33、#35 未独立验收。采用已有 EngineSearchBackend 与两个策略；按同一 BM25 和向量通道的各 60 条总上限，固定调用一次，每通道 60 条，自适应最多三次，每次每通道 20 条。单独构造限深引擎，避免 search 按默认深度扩张。两者最多重排 60 条，取相同 final_k（5、10、15）。400 ms 包含重排，协作式取消不能中断阻塞的同步操作，事后超预算照记失败。降级样本保留，证据覆盖留空。上下文字符量是成本代理值，不能当作 token 或账单。

在独占的空 Qdrant 运行，下列命令写入全新随机集合，脚本结束后随一次性容器回收。不得指向现有服务。

```bash
docker run --rm -d --name isolated-ada -p 127.0.0.1:16333:6333 -e QDRANT__TELEMETRY_DISABLED=true qdrant/qdrant:v1.14.1
# 等待本机 16333 端口的 /readyz 可用
python scripts/eval/ada_isolated.py > ada.jsonl
docker stop isolated-ada
```

[隔离结果](results/ada_isolated.jsonl)使用 74 条合成文本，两个题型，交换先后顺序。Qdrant 服务版本 1.14.1 与锁定客户端 1.19.0 产生兼容性警告，保留该限制。固定策略 12/12 证据齐全，中位 37.72 ms；自适应 6/12 证据齐全，复合问题 6 次达到调用上限，中位 151.61 ms。两边上下文字符数中位数均为 151。向量和重排为确定性替身，只有 Qdrant 与 BM25 为实际引擎。没有真实模型、生成费用和独立题集证据。决策为保留既有固定 k，自适应继续 off。不得用本结果支持晋级。

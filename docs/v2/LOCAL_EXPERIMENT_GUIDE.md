# 本地实验环境指南

本指南面向在自己机器上做检索、校验器和评测实验的开发者。复用生产技术栈：PostgreSQL 16、Redis 7、Qdrant、FastAPI 后端代码和同一套评测服务。实验环境与生产完全隔离：

- 只监听 127.0.0.1；
- 独立的 compose 项目名 `odirag-experiment` 和独立数据卷；
- 只使用一次性凭据；
- 脚本拒绝在 `ODIRAG_ENVIRONMENT=production` 下运行。

> 验证状态（本会话）：
>
> - 本环境没有 Docker，`deploy/local/compose.yml` **没有**启动过，只做了 YAML 校验。
> - 以下命令中的 Python 脚本，已在 SQLite、本地 apt 安装的 PostgreSQL 16.15 和 Redis 7.0.15 上实际运行过，见 PHASE_1_5_VALIDATION.md §F。
> - Qdrant 没有在任何真实服务上运行过。

## 1. 组件与端口

| 服务 | 镜像 | 本机端口 | 用途 |
|---|---|---|---|
| PostgreSQL | postgres:16-alpine | 55432 | 业务库、评测运行与逐题记录 |
| Redis | redis:7-alpine | 56379 | 嵌入缓存（db 0）、Celery broker 与结果（db 1、2） |
| Qdrant | qdrant/qdrant v1.14.1 | 56333 | 向量库 |

模型配置默认全部是确定性或离线的：嵌入为 `deterministic`，rerank 为 `deterministic`，生成为 `extractive`。这样不需要任何密钥就能跑通全流程。这些结果**只能**用于验证管线本身，不能当作模型效果。

## 2. 首次准备

```bash
cp deploy/local/experiment.env.example deploy/local/experiment.env
```

`experiment.env` 已加入 `.gitignore`。模板中没有任何真实密钥。需要接入真实模型时，只在本地的 `experiment.env` 中填写，不要提交。

```bash
make experiment-up
```

```bash
make experiment-migrate
```

```bash
make experiment-health
```

`experiment-health` 输出 JSON：数据库、Redis 和 Qdrant 各自的状态，以及 alembic 当前版本是否等于 head。任一项不健康时退出码非 0。

## 3. 语料导入与导出（脱敏）

从一个已有环境导出语料。默认脱敏：邮箱、18 位身份证号、手机号、座机（含全角括号和分机号）、“联系人/经办人”等后面的人名都会被替换为占位符。每条记录附带 `content_sha256`。

```bash
python scripts/corpus/export_corpus.py --out data/experiment/corpus.jsonl
```

只有在确认数据可以离开原环境时，才加 `--raw` 导出原文。

导入到实验库：校验 `content_sha256`，跳过已存在的 id，并以“已批准、待索引”状态写入。加 `--index` 会立即建立索引：切分、嵌入、写入向量库并重建 BM25。

```bash
python scripts/corpus/import_corpus.py --in data/experiment/corpus.jsonl --index
```

检查数据库、BM25 快照与向量库三者是否一致。报告中的 `status` 与退出码一一对应：0 = `consistent`（三方都已比较且完全一致），1 = `inconsistent`（已执行的比较发现差异，或者某个向量点记录的嵌入模型或嵌入版本与预期不同，即使另一项缺失），2 = `unknown`（没有任何比较能够执行），3 = `partial`（已比较的部分一致，但有未比较的部分，例如跳过了向量库、缺少 BM25 快照，或向量点缺少嵌入模型或嵌入版本，且没有已知冲突）。部分一致不等于三方一致。

```bash
python scripts/index/check_consistency.py --output data/experiment/consistency.json
```

向量库不可用时加 `--skip-vectors`，只核对数据库与 BM25，结果最多是 `partial`（退出码 3）。如果明确接受只核对这一部分，再加 `--allow-partial`，此时退出码为 0，但报告中的 `status` 仍是 `partial`。`--allow-partial` 只作用于 `partial`，`inconsistent` 始终退出 1。

## 4. 一键评测

```bash
make experiment-eval QUESTIONS=data/evaluation/v2/your_questions.jsonl RUN=baseline-2026-12
```

- 输入可以是 `EvaluationQuestionInput` 格式的 JSONL，也可以是 Benchmark V2 条目。V2 条目只取状态为 accepted 的，其余计数后跳过。
- 输出目录为 `data/experiment/evaluation/runs/<run_id>/`，包括逐题记录、汇总报告，以及 `report.html`。`report.html` 是一个自包含页面：CSP 为 `default-src 'none'`，所有值都经过转义，可以直接用浏览器打开。
- 指标采用 metric spec 2.1.0（docs/v2/METRIC_SPECIFICATION.md）。比较两次运行用 `GET /evaluations/compare`，或调用 `compare_reports`。报告的主区间是 cluster bootstrap。

## 5. Benchmark V2 标注流程

```bash
python scripts/eval/benchmark_v2.py annotation-packet --items items.jsonl --annotator A --seed 1 --out packet_A.jsonl
```

```bash
python scripts/eval/benchmark_v2.py annotation-packet --items items.jsonl --annotator B --seed 2 --out packet_B.jsonl
```

```bash
python scripts/eval/benchmark_v2.py merge-annotations --items items.jsonl --packets packet_A.jsonl packet_B.jsonl --out merged.jsonl
```

```bash
python scripts/eval/benchmark_v2.py adjudication-packet --items merged.jsonl --adjudicator C --out adjudicate_C.jsonl
```

```bash
python scripts/eval/benchmark_v2.py apply-adjudications --items merged.jsonl --packet adjudicate_C.jsonl --out adjudicated.jsonl
```

```bash
python scripts/eval/benchmark_v2.py consensus --items adjudicated.jsonl --out final.jsonl
```

- 标注包是盲的：看不到其他人的判断；每位标注者的题目顺序按各自的 seed 打乱；已经判断过的题会被跳过。
- 合并时逐字段列出分歧，并报告 κ。两人都只用了一个标签时，κ 无定义，会明确报错，不会报告 1.0。
- 参与过标注的人不能担任同一批的仲裁者，脚本会拒绝。
- 合成或模型生成的条目不能进入 test 集，由 schema 校验强制（DECISION_LOG DL-12）。

## 6. 性能基准（离线，可复现）

| 脚本 | 测什么 | 依赖 |
|---|---|---|
| `scripts/perf/bm25_search_latency.py` | BM25 检索延迟、内存和结果摘要（用于确认改动前后结果一致） | 无 |
| `scripts/perf/bm25_rebuild_loop_lag.py` | 重建 BM25 时事件循环的最大停顿 | 无 |
| `scripts/perf/list_indexed_chunks_pg.py` | 读取全部已索引 chunk 的耗时（真实 PostgreSQL） | `ODIRAG_BENCH_POSTGRES_URL`，指向一次性服务器的管理连接 |
| `scripts/perf/embedding_cache_roundtrips.py` | 嵌入缓存的往返耗时（真实 Redis，会清空所用 db） | 只允许 loopback 地址 |
| `scripts/perf/shadow_verifier_latency.py` | shadow 校验器延迟 | 无 |

这些脚本使用合成数据，结果只说明本机上的相对差异。已有结果见 `docs/v2/results/*.json`。

## 7. 在 PostgreSQL 与 Redis 上跑测试

```bash
ODIRAG_TEST_POSTGRES_URL=postgresql://USER:PASS@127.0.0.1:55432/postgres ODIRAG_TEST_REDIS_URL=redis://127.0.0.1:56379/15 scripts/dev/pg_integration.sh all
```

- 每个测试使用一个新建的数据库，会话结束时删除。脚本不会打印 URL。
- 测试会清除环境中的 `ODIRAG_*` 变量（`ODIRAG_TEST_*` 除外），并且不读取 `backend/.env`，所以结果不受当前 shell 影响。

## 8. CPU、GPU 与 Colab

| 场景 | 可行的实验 | 说明 |
|---|---|---|
| 仅 CPU（4 核 / 16 GB，本会话环境） | 全部管线测试；BM25 与规则校验器；小型 NLI（mDeBERTa-base 或 MiniLM），每对约数十到一百多毫秒（估计，未实测） | 不建议运行 7B 级别的模型 |
| 单 GPU，≥8 GB | NLI-large、AlignScore、bge 系列 rerank | 安装 torch 与 transformers，**不加入**后端依赖，单独建虚拟环境 |
| 单 GPU，≥16 GB，或使用 int4 量化 | 7B LLM 判定器（例如 Qwen2.5-7B-Instruct） | 判定稳定性需要校准；固定模型版本与提示词 |
| Colab | 适合一次性跑 NLI 校验器研究 | 把模型目录与 `verifier_phenomena_dev_v1.jsonl` 上传；运行 `python scripts/eval/verifier_research.py --nli-model <dir> --json out.json`；**不要**上传任何未脱敏语料或凭据 |

NLI 适配器使用 `local_files_only=True`，运行时不会联网下载。模型需要事先放到本地目录。

## 9. 清理

```bash
make experiment-down
```

数据卷会保留。需要彻底清除时，执行下面的命令，再删除 `data/experiment/`。

```bash
docker compose -f deploy/local/compose.yml --env-file deploy/local/experiment.env down -v
```

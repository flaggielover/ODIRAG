# PI-0 政策智能重构保护基线

> 状态：**待独立验收**。本文件与同一 PR 中的工具、测试一起提交；作者自查不等于独立验收。
> 基线提交：master `8e633ae`（PR #15 尚未合并）。本 PR 不修改 `backend/app/policy_intelligence/` 下任何文件。

## 1. 目的

`PolicyFactExtractor.extract` 是一个 544 行的单函数（圈复杂度 123）。在纯重构（PI-1）之前，先把当前行为完整固化，使重构 PR 只需证明“快照未变、契约测试通过”。语义修复（PI-2）则必须逐条列出快照差异并说明原因。

PI-1 的启动条件（PR #15 已合并、master CI 通过、本 PR 通过独立验收并合并）**当前均未满足**，因此本 PR 不做任何重构。

## 2. 组成

| 层次 | 内容 | 位置 |
|---|---|---|
| L0 | 现有 423 个政策智能单元测试（未修改） | `backend/tests/unit/test_policy_*.py` |
| L1 | 合成回归集 25 例（未修改） | `data/evaluation/v2/policy_intelligence/regression_dev_v1.jsonl` |
| L2 | 差分快照 v2：410 条条目、每字段一个哈希（含输出 `document_id`） | `scripts/dev/policy_snapshot.py`，`data/evaluation/v2/policy_intelligence/snapshot/` |
| L4 | 变异检查：5 个变异全部被检出（均为输出值变化，不是异常） | `policy_snapshot.py mutate`，`test_policy_snapshot.py` |
| 契约 | 规则优先级、先写者胜出、确定性、输入顺序、边界与异常（57 项）；快照与变异 14 项 | `backend/tests/unit/test_policy_behaviour_contract.py` |
| CLI | PI-C1–C5 修复、安全错误输出与输入预检（19 项） | `scripts/eval/policy_intelligence_offline.py`，`backend/tests/unit/test_policy_offline_cli.py` |

L3（离线实验在授权语料上重跑并与已发布结果一致）需要受限语料，只能在授权的本地环境执行，本 PR 未执行。

### 2.1 快照来源

| 来源 | 条目 | 说明 |
|---|---:|---|
| `unit-tests` | 312 | 用 `capture-tests` 运行 7 个 L0 政策单元测试文件（`CAPTURE_FILES` 显式列出；PI-0 自己的契约、快照、CLI 测试不采集，测试检查每个 `test_policy_*.py` 都已归类，且重跑 `capture-tests` 结果与已提交输入逐字节相同），记录每一次不同的 `extract` 调用输入（全部为仓库内合成文本） |
| `contract` | 38 | 手写的边界、优先级与 PI-S1–S6 复现输入 |
| `regression` | 35 | 回归集中的全部文档 |
| `regression-case` | 25 | 回归集每例全部期望的实际值（知识库层：`status_as_of`、冲突、废止属性） |

快照文件只含哈希与合成 ID，不含输入文本（有测试检查）。当前快照为 `snapshot_v2.json`，摘要 `5e052a32…9055c9`（`odirag-policy-snapshot-v2`）。

PI-2 起快照逐步留存（v3、v4），当前快照与逐条归因见 [PI-2 报告](PI2_SEMANTIC_REPORT.md) §3。本文件其余内容描述 PI-0 时的状态。

### 2.1.1 v1 → v2：新增输出归属字段

第三轮复验发现：一个变异只把 `record.document_id` 改成另一个 ID、保留全部原文证据，v1 快照检测不到（差异为 0）。`input_sha256` 只能证明输入不变，不能证明输出归属正确；而知识库、关联和冲突都以输出 `document_id` 建索引。v2 为每条记录级条目增加字段 `document_id`（输出 ID 的 sha256）。

v1 文件 `snapshot_v1.json`（摘要 `e790a9c9…b359a3`）原样保留作对照。`policy_snapshot.py explain-v1` 逐条比较 v1 与当前输出，结果：

| 项 | 数量 | 说明 |
|---|---:|---|
| 只多出 `document_id` 字段的条目 | 385 | 312 `unit-tests` + 38 `contract` + 35 `regression`，即全部记录级条目 |
| 未变化的条目 | 25 | `regression-case` 是知识库层断言，不含记录，不加此字段 |
| 其他差异（字段值变化、增删条目） | 0 | 即原有字段的值逐条与 v1 相同 |

所以 v1 → v2 的摘要变化完全来自新增字段，没有行为变化。`--corpus` 产生的本地条目 ID 改为 `local-` 加文档 ID 哈希前 16 位，内容说明标记为 LOCAL；`generate --corpus` 拒绝把输出写进仓库目录（有测试检查）。

### 2.2 变异检查（L4）

| 变异 | 含义 | 值变化条目 |
|---|---|---:|
| `last_writer_wins` | `put()` 改为覆盖已有事实 | 240 |
| `conditional_before_proposed` | 无确定日期时，条件施行日优先于拟施行日 | 2 |
| `signature_issuer_before_notice_header` | 阶段交换：落款机关先于通知标题机关 | 222 |
| `issuer_verb_before_notice_header` | 阶段交换：“X印发《…》”先于通知标题机关 | 240 |
| `document_id_reassigned` | 返回前把 `record.document_id` 改为另一 ID，证据不变 | 385 |

复验中的子类变异（继承抽取器、`super().extract` 后改 `document_id`）对 v2 产生 385 条差异，且每条只在 `document_id` 字段（有测试检查）；对 v1 为 0。

对照组“恒等变异”（未修改源码，经同一机制编译）差异为 0。另有一组候选变异“标题括号文号与页首文号阶段交换”未被检出。经核实，两条规则在结构上不可能同时触发，所以这是等价变异，已替换，不算漏检。PI-1 拆分 `extraction.py` 后，这些锚点会失效，测试会有意失败；届时须按相同意图改写变异。

## 3. 复杂度基线（radon 6.0.1 / complexipy，临时环境测量，未加入依赖）

| 对象 | 圈复杂度 CC | 认知复杂度 | 行数 |
|---|---:|---:|---:|
| `PolicyFactExtractor.extract` | 123（F） | 210 | 544 |
| `PolicyFactExtractor._relations` | 20（C） | 64 | — |
| `PolicyFactExtractor` 类 | 53（F） | — | — |
| `extraction.py` 文件 | — | — | 1213 LOC / 1010 SLOC，MI 3.76（C） |
| `policy_intelligence` 包平均 | 6.99（B） | — | — |
| 离线 CLI `main`（修改前 → 后） | 29 → **20** | — | — |
| 离线 CLI `changes_vs_v1`（前 → 后） | 15 → 16 | — | — |
| 离线 CLI `load_documents`（前 → 后） | 7 → 11 | — | — |

PI-1 的目标（见 `POLICY_REFACTORING_PLAN.md`）：`extract` CC ≤ 25，拆分出的新函数 CC ≤ 15（与 CX-0 复杂度守护一致，以更严者为准）。

## 4. CLI 修复（PI-C1–C5）

| ID | 修复 | 默认行为是否改变 |
|---|---|---|
| C1 | 收集全部缺少元数据的文档 ID，以 `SystemExit("…: N documents have no metadata: …")` 退出 | 否（原来是 `KeyError` 回溯） |
| C2 | v1 中没有的文档记为新增（`documents:added` 与逐字段 `added`） | 否（原来是 `KeyError`） |
| C3 | 报告 `路径:行号: invalid JSON` | 否（原来回溯中没有文件和行号） |
| C4 | 新增 `--fail-on-probe-failure`，探针失败时退出码为 1 | 否（默认仍为 0，不改变研究流程） |
| C5 | 逐文档捕获异常，列出全部失败文档后以退出码 1 结束，且**不写 `--out`** | 否（原来第一个异常即中止） |

C5 与计划原文（“记入结果的 `extraction_errors`”）有一处不同：部分结果不写入 `--out`，避免不完整的结果覆盖已发布的结果；错误报告改为输出到标准输出。正常运行的输出格式不变（有测试检查）。

第三轮复验后的补充：

| 问题 | 修复 |
|---|---|
| 抽取异常的 `str(exc)` 原样进入标准输出，可能带出文档文本或隐私标记 | 每个失败文档只报告 `document_id`、`code: extraction_failed` 与异常类型，不输出异常消息（测试用合成隐私标记验证） |
| 空 items 时真实 `run_probes` 触发 `AssertionError`（原 C4 测试用替身，未覆盖） | 运行前预检：输入文件存在、可读、非空，否则 `input_unavailable`；items 缺探针条目时 `missing_probe_items`；探针读取不到文档时 `probe_input_missing`。均以退出码 1 结束、不写 `--out`，且使用真实 `run_probes` 测试 |

## 5. 写契约测试时发现的候选问题（只固化、不修复）

| 编号（候选） | 现象 | 测试 | 建议处理 |
|---|---|---|---|
| PI-S7 | “本办法经批准后自…起施行”被判为确定施行：`_CONDITION_CUE` 要求“经”与“批准”之间至少有一个字 | `test_known_candidate_jing_pizhun_hou_is_read_as_definite` | 并入 PI-2b（与 S3 同属条件识别召回问题，须给出反例） |
| PI-S8 | 《》标题独占一行时，其下一行的文号未被读出：`normalize_title` 先去掉《》、再去空白，`"《甲办法》\n"` 永远不等于主题 | `test_known_candidate_header_number_after_a_bracketed_title_line_is_missed` | PI-2，小修复；须评估对已发布结果的影响 |
| PI-S9 | 自 2 月 29 日起算的有效期，名义终止日比周年前一日再早一天（2021-02-27） | `test_known_candidate_leap_day_window_ends_two_days_before_the_anniversary` | 低优先级；临界日期本已按 `VALIDITY_MARGIN_DAYS` 视为不确定 |
| — | 冲突内部 `facts` 的排列跟随记录输入顺序（冲突集合本身与顺序无关） | `test_known_the_facts_inside_a_conflict_follow_record_order` | 外观问题，可在 PI-2a 处理 S2 时一并排序 |

带 `KNOWN` 标记的测试只固化现状，不代表认可现状；PI-2 修改它们时须单独提交，并列出快照差异。

## 6. 使用方法

```bash
cd backend
python ../scripts/dev/policy_snapshot.py check      # 与已提交快照比较，差异时退出码 1
python ../scripts/dev/policy_snapshot.py mutate     # L4：每个变异都必须被检出
python ../scripts/dev/policy_snapshot.py generate --out /tmp/new.json
python ../scripts/dev/policy_snapshot.py compare ../data/evaluation/v2/policy_intelligence/snapshot/snapshot_v2.json /tmp/new.json
python ../scripts/dev/policy_snapshot.py explain-v1   # v1 对照：只应多出 document_id 字段
python ../scripts/dev/policy_snapshot.py capture-tests   # 测试输入变化后刷新
```

`generate --corpus PATH` 可把本地语料加入比较；这类条目标记为 `local`，不得提交（有测试检查）。

## 7. 与 PR #15 的关系

PR #15 给 `extraction.py` 增加了 `parse_calendar_date`，`rag/timing.py` 也开始逐子句调用抽取器。本 PR 的快照基于 master；PR #15 合并后需要：

1. 重新运行 `capture-tests` 与 `generate`。PR #15 新增的抽取器调用（若有）会成为新条目；已有条目应无差异，若有差异须逐条说明。
2. 在契约测试中补充 `parse_calendar_date` 的契约。本 PR 中的 `test_single_clause_extraction_interface` 已覆盖 `timing.py` 依赖的单子句调用方式。

# PI-1 政策抽取器纯重构：结构与等价性记录

> 状态：**待 Codex 独立验收**。本文是作者自查记录，不等于独立验收。
> 对比基线：master `f394094`（代码与冻结基线 `5376651` 相同，两者之间只有文档改动）。
> 验收契约沿用 [`POLICY_REFACTORING_PLAN.md`](POLICY_REFACTORING_PLAN.md) §4 和 §7，本次没有修改。

## 1. 范围

只改变 `PolicyFactExtractor` 的内部结构。输出、公开接口、字段语义、规则名和正则内容都不变。PI-S1–S9 的已知语义问题**原样保留**，留给 PI-2。

不涉及 `rag/`、`services/`、`temporal.py`、`conflicts.py`、`identity.py`、`models.py`、依赖和锁文件。

## 2. 新结构

`extraction.py` 保留为唯一公开入口（1,219 行 → 91 行），组件位于新的内部包 `policy_intelligence/fact_extraction/`：

| 职责 | 位置 | 取代的旧写法 |
|---|---|---|
| 文档上下文、证据跨度、句子边界、语气 | `context.py`（不可变） | 闭包 `evidence`、`sentence_start`、`hard_sentence_start`、`modality`、`sentence_bounds` |
| 主体选择 | `subject.py` | `_subject` |
| 子句归属 | `binding.py`（`SubjectBinder`） | 6 个绑定闭包；原来在调用时读取正在构建的 `record`，现在显式传入本文件文号 |
| 规则 | `rules/*.py`，只返回 `Candidate`，不能写事实 | `extract` 中的各段代码、`_relations` |
| 冲突处理 | `resolution.py`（`settle`、`settle_effective_on`，纯函数） | 闭包 `settle`；施行日“先写入、冲突时再删除”的流程 |
| 来源优先级与装配 | `assembly.py`（`FIELD_PRIORITY`、`FactAssembler`，唯一写入点） | 闭包 `put` 加代码顺序 |
| 阶段顺序与读写声明 | `stages.py`（`STAGES`） | 隐式的代码顺序 |
| 正则与查找表 | `patterns.py`，文本逐行相同 | 模块级常量 |
| 纯函数工具 | `values.py`、`bodies.py` | 同名函数 |

原有优先级契约现在是显式的，并有测试固定：

- `issuers`：`notice_header_issuer` > `lead_header_issuer` > `signature_issuer` > `narrative` > `issuer_verb`。
- `document_number`：`title_paren_number` > `header_number`。
- 同级候选先写者胜出。没有确定施行日时，拟施行日优先于条件施行日。
- 阶段只能读取它声明的字段，且这些字段只由更早的阶段写入。测试在全部 385 条快照输入上核对声明与实际读写一致。

## 3. 验收结果

| 项 | 标准 | 结果 |
|---|---|---|
| 快照（L2） | 410 条零差异，快照文件不变 | 0 差异；摘要 `5e052a32…9055c9`，文件未改动 |
| 采集输入 | 312 项不变 | 重新采集后与已提交文件逐字节相同 |
| 变异（L4） | 5 项继续有效 | 5/5 检出，见 §4；另增 1 项 |
| L0 / L1 | 423 个政策单元测试、25 例回归集 | 全部通过，测试代码未改 |
| 契约与 CLI 测试 | PI-0 的契约测试、CLI 测试 | 全部通过，测试代码未改 |
| 圈复杂度 | `extract` ≤ 25，新函数 ≤ 15 | `extract` 123 → 1；新包最高 15（`SubjectBinder._topic`）；守护检查 0 违规 |
| 问答矩阵与全量测试 | 全部通过 | 5,695 通过、19 跳过、6 个既有 xfail，即 master CI 的 5,674 加新增 21 项 |
| `rag/timing.py` 等调用方 | 接口兼容 | 旧模块的全部公开名称仍可从 `extraction.py` 导入，调用方零改动 |
| 工程检查 | Ruff、Black、mypy、仓库卫生、文档链接 | 通过 |

L3（授权语料离线重跑）需要受限语料，**未执行**。

### 3.1 快照之外的差分模糊测试

快照只有 410 条，所以另外随机拼接合成输入，对同一输入分别运行 `f394094` 的旧模块和新实现，比较完整对象的 `repr`（事实、证据、属性、写入顺序、关系）以及异常类型。

- 种子 1–4（Python 3.13）共 283,503 条，种子 11、12（Python 3.12）共 147,036 条，**差异 0**。
- 命中了 5 种发文机关来源、全部冲突字段和废止关系的全部语气 × 身份组合。`released_on_conflict` 与 `promulgated_on_conflict` 命中很少（种子 11 中各 1 次），它们与 `issued_on_conflict` 共用同一段代码。
- 对照：把旧模块的一个字段名改掉后，同一工具立即报告差异，说明它确实能发现变化。
- 这些输入由模板拼接而成，只证明新旧实现一致，不说明抽取本身正确。

脚本附在 PR 正文，没有加入仓库：它依赖旧模块文件，合并后不再有用途。

### 3.2 性能

模糊测试的总耗时约增加 4%。`rag/timing.py` 使用的单个短子句抽取由约 56 µs 增至约 66–70 µs，来自阶段调度的固定开销。

## 4. 变异检查的迁移

PI-0 预先说明了拆分后锚点会失效，需要按相同意图改写。命中的条目数与 PI-0 记录逐项一致：

| 变异 | PI-0 | PI-1 | 改写方式 |
|---|---:|---:|---|
| `last_writer_wins` | 240 | 240 | 装配器总是覆盖 |
| `conditional_before_proposed` | 2 | 2 | 交换 `TENTATIVE_PRIORITY` 两行 |
| `signature_issuer_before_notice_header` | 222 | 222 | 交换优先级表中的两项（原为交换两段代码） |
| `issuer_verb_before_notice_header` | 240 | 240 | 同上 |
| `document_id_reassigned` | 385 | 385 | 改写返回记录的 ID |
| `effect_stage_before_events`（新增） | — | 68 | 交换两个真实阶段，验证阶段依赖 |

另外把同一变异分别施加到旧、新代码并比较两者输出：三项完全相同；两项优先级交换各有 2 条只在 `fact_names_in_write_order` 上不同，字段值全部相同。原因是优先级不再由写入顺序决定，交换优先级不会移动写入位置。

变异体在独立的临时包中构建，包内导入重定向到变异副本；对照组“恒等变异”差异为 0。

## 5. 与计划的差异

| 计划 | 实际 | 原因 |
|---|---|---|
| 组件放在 `extraction/` 包，同时保留 `extraction.py` | 包名为 `fact_extraction/` | Python 中同名模块与包不能并存；保留 `extraction.py` 可以保证导入路径和文档引用不变 |
| `Candidate` 带 `origin`，写入调试输出 | 未加入 | 目前没有使用者；决策过程的追溯属于 PI-2 的要求，届时一并设计 |
| — | `complexity_baseline.json` 只删除本次消除的 2 项 | `update` 还会下调 Codex 所属文件的 5 项，不在本次范围 |

## 6. 复现

```bash
cd backend
python ../scripts/dev/policy_snapshot.py check
python ../scripts/dev/policy_snapshot.py mutate
python ../scripts/dev/policy_snapshot.py capture-tests --out /tmp/inputs.jsonl
cmp /tmp/inputs.jsonl ../data/evaluation/v2/policy_intelligence/snapshot/inputs_unit_tests_v1.jsonl
python ../scripts/dev/complexity_guard.py review --base origin/master
python -m pytest tests/unit/test_policy_*.py
```

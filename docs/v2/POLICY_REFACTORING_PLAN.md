# Policy Intelligence 重构方案（A01 / I04 / I05）

- 基线：master `8e633ae`。对象：`backend/app/policy_intelligence/`（2,943 行，8 个模块）。
- 现状：模块**未接入生产**——`backend/app/` 中除本包外没有任何导入方；调用方只有 `scripts/eval/policy_intelligence_offline.py`、`app/policy_intelligence/regression.py` 和 7 个单元测试文件（423 个用例，本次运行全部通过）。因此重构不影响线上回答，但其输出是 Phase 5 研究报告和白皮书所引用结果的来源，必须可证明行为等价。
- 本文区分两类工作：**纯重构**（输出逐字节不变）和**语义修复**（输出改变，单独验收）。二者不得在同一 PR 中混合。

## 1. 现状结构

`PolicyFactExtractor.extract`（`extraction.py:493–1035`，CC 123，认知复杂度 210）在一个函数体中依次完成：

| 顺序 | 阶段（源码中的位置） | 读取 | 写入 `record.facts` |
|---|---|---|---|
| 0 | 主题与别名 `_subject`、草案判定 | title、text | —（`record.subject`、`mentions`、`draft`） |
| 1 | 文号（`:656`） | 标题括注、前 200 字的发文字号 | `document_number` |
| 2 | 发文机关与成文日期（`:692`） | 通知标题前缀、导语、落款 | `issuers`、`signed_on` |
| 3 | 叙述性印发/发布/公布事件（`:727`） | `_NARRATIVE_ISSUE` + 标题绑定 | `issued_on`/`published_on`/`promulgated_on` 或其 `_conflict`、`*_subject_unresolved`、`issuers` |
| 4 | 发文动词、网页发布时间（`:767`） | | `issuers`、`page_published` |
| 5 | 施行日期（`:782–888`） | 显式施行句、"自印发之日起施行"、阶段 3 的事件 | `effective_on`（STATED 或 DERIVED）、`proposed_effective_on`、`conditional_effective_on`、`effective_rule`、`effective_on_conflict` |
| 6 | 有效期与到期（`:889–964`） | 有效期句、"有效期至" | `validity_period`、`validity_years`、`validity_period_conflict`、`expires_on`/`_conflict`、`validity_window` |
| 7 | 层级、地域、解释、范围、优先规则（`:966–1028`） | 阶段 1、2 的结果 | `admin_level`、`jurisdiction`、`interpreter`、`scope`、`scope_exclusions`、`precedence_rule` |
| 8 | 关系抽取 `_relations`（`:1076`） | 阶段 1 的文号、`mentions` | `record.relations`、`revised_version` |
| 9 | 关系补发文机关（`:1033`） | 阶段 2 | `relations[*].issuers` |

隐式契约（重构必须保持）：

1. **先写者胜出。** `put()` 只在字段不存在时写入，所以阶段顺序即字段优先级。例如 `issuers` 的来源优先级是：通知标题前缀 > 导语 > 落款 > 叙述性事件 > 发文动词。
2. **阶段间依赖。** 主题绑定（`title_binding`）读取阶段 1 的 `document_number`；阶段 5 读取阶段 3 的事件日期；`validity_window` 只在没有 `expires_on` 和 `expires_on_conflict` 时由阶段 5、6 推出；阶段 7 读取阶段 1、2；阶段 8 读取阶段 1。
3. **冲突不择一。** 同一主题的多个陈述不一致时写 `*_conflict`（`FactStatus.UNKNOWN`），并且不写值。
4. **证据。** 每个事实携带 `Evidence(document_id, start, end, quote)`，`quote == text[start:end]`（离线脚本的 `integrity` 检查依赖此性质）。
5. **规则名。** `PolicyFact.rule` 的取值（如 `title_paren_number`、`signature_date`、`effective_on_event_date`）出现在已发布的结果文件中，是对外契约。

## 2. 目标结构

```text
policy_intelligence/
  extraction/                      # 由 extraction.py 拆分；extraction.py 保留为兼容入口
    __init__.py                    # PolicyFactExtractor（编排层），normalize_title 等重导出
    context.py                     # ExtractionContext：document_id, text, title, kind, mentions,
                                   #   draft, repealed_numbers；sentence/clause 工具；evidence()
    binding.py                     # SubjectBinder：title_binding / clause_topic / subject_binding /
                                   #   referent_binding / modality（原 10 个闭包中的 6 个）
    patterns.py                    # 48 条模块级正则，按阶段分组，不改内容
    candidates.py                  # Candidate(name, value, status, evidence, rule, note, attributes)
    rules/
      identity.py                  # 阶段 1：文号
      issuers.py                   # 阶段 2、4：发文机关、成文日期、网页时间
      events.py                    # 阶段 3：印发/发布/公布事件
      effect.py                    # 阶段 5：施行日期
      validity.py                  # 阶段 6：有效期、到期、名义窗口
      attributes.py                # 阶段 7：层级、地域、解释、范围、优先
      relations.py                 # 阶段 8：废止、依据、修订、法律依据
    resolution.py                  # 冲突解决：settle()、effective/validity 的一致性判断
    assembly.py                    # 按优先级表把候选写入 PolicyRecord
  temporal.py, conflicts.py, identity.py, asof.py, models.py, render.py, regression.py  # 不动
```

### 2.1 编排层

```python
class PolicyFactExtractor:
    name = "policy-facts-v2"

    def extract(self, document_id, text, *, title="", kind=None) -> PolicyRecord:
        ctx = ExtractionContext.build(document_id, text, title=title, kind=kind)
        record = PolicyRecord(document_id, ctx.subject)
        for stage in STAGES:                     # 有序；顺序即契约 2
            stage.apply(ctx, record)             # 每个阶段只能通过 Assembler 写 record
        return record
```

`STAGES` 是显式列表，每个阶段声明 `reads: frozenset[str]` 与 `writes: frozenset[str]`。单元测试校验"任何阶段读取的字段都由排在它前面的阶段写入"，使契约 2 从隐式变为可检查。

### 2.2 规则组件

每条规则是一个纯函数：`(ctx, record_view) -> list[Candidate]`。规则不直接写 `record.facts`。这使得：

- 每条规则可以单独测试（输入一段文字，断言候选列表），不必构造整个抽取过程；
- 规则来源可追溯：`Candidate.rule` 即现有 `PolicyFact.rule`，另加 `origin`（模块与函数名），只写入调试输出，不写入 `as_dict()`，以保证结果文件不变。

### 2.3 优先级与冲突解决（契约 1、3 显式化）

`assembly.py` 持有优先级表，取代"代码顺序即优先级"：

| 字段 | 优先级（高 → 低） | 同级多个候选 |
|---|---|---|
| `document_number` | `title_paren_number` > `header_number` | 取第一个 |
| `issuers` | `notice_header_issuer` > `lead_header_issuer` > `signature_issuer` > `narrative` > `issuer_verb` | 取第一个 |
| `issued_on` / `published_on` / `promulgated_on` | 只有 `narrative_issue_date` | 全部一致取第一个；不一致 → `*_conflict` |
| `effective_on` | 显式 DEFINITE 陈述 > 由事件推出（DERIVED） | 跨来源不一致 → `effective_on_conflict`，删除值 |
| `validity_period` / `expires_on` | 各自唯一来源 | 不一致 → `*_conflict` |

纯重构阶段，表中的顺序必须与现有代码顺序完全一致；单元测试对每个字段构造"多个来源同时出现"的输入，锁定优先级。

## 3. 数据模型

`models.py` 中的 `PolicyRecord`、`PolicyFact`、`PolicyRelation`、`Evidence`、`FactStatus`、`EffectModality`、`RepealScope`、`TargetIdentity` **不变**。新增的 `Candidate` 与 `ExtractionContext` 是内部类型，不导出到 `__init__.__all__`。

## 4. 行为等价性验证（纯重构的验收）

| 层次 | 内容 | 通过标准 |
|---|---|---|
| L0 | 现有 423 个政策智能单元测试 | 全部通过，测试代码不修改 |
| L1 | 合成回归集 `regression_dev_v1.jsonl`（25 例） | `regression.py` 结果不变 |
| L2 | **差分快照**：新增 `scripts/dev/policy_snapshot.py`，对 (a) 全部单元测试中出现的输入文本、(b) 回归集文档、(c) 本地可用时的候选语料，输出 `sha256(json.dumps(record.as_dict(), sort_keys=True))` 列表 | 重构前后快照文件逐字节一致；快照只含哈希与文档 ID，不含语料文本，可以提交 |
| L3 | 离线实验 `policy_intelligence_offline.py` 在固定输入上重跑 | `records`、`coverage`、`integrity`、`conflicts_in_corpus` 与已发布结果一致（受限语料只在授权的本地环境运行） |
| L4 | 变异检查：随机交换两个阶段的顺序 | 至少一个 L0/L2 检查失败（证明快照对阶段顺序敏感，可以发现优先级被意外改变） |

差分快照工具与 L4 变异检查应在重构**之前**的独立 PR 中合入（任务 PI-0），这样重构 PR 只需证明“快照未变”。

## 5. 已核实的业务语义问题（单独验收，不并入纯重构）

以下问题均用合成输入在当前 master 上复现（复现脚本见 §8）。修复会改变输出，需要更新快照、补测试并在决策日志中记录。

| ID | 问题 | 复现输入（合成） | 当前行为 | 期望行为 | 修复位置 |
|---|---|---|---|---|---|
| PI-S1 有效期冲突 | 施行日 + 有效期与明示到期日互相矛盾时不报冲突 | "本办法自2020年1月1日起施行，有效期5年。本办法有效期至2022年12月31日。" | 只记 `expires_on=2022-12-31`，`validity_period` 保留，无任何冲突事实；`status_as_of(2024-06-01)` 判定 `expired_per_validity`，说明中不提矛盾 | 当 `effective_on + period - 1 天` 与 `expires_on` 不同（超出名义窗口容差）时，写 `validity_inconsistent`（UNKNOWN，证据含三处）；`_own_status` 在冲突区间内返回 `UNKNOWN` 并说明 | `rules/validity.py`、`temporal._own_status` |
| PI-S2 跨记录合并 | 同一政策（同文号）的多条记录事实不一致时，`merged()` 按输入顺序取第一个，结果依赖顺序，且可能自相矛盾 | 记录 A：施行 2020-03-01、有效期 3 年；记录 B：施行 2021-03-01 | 顺序 A,B：合并结果为 2020-03-01；顺序 B,A：`effective_on=2021-03-01` 但 `validity_window.from=2020-03-01`；`status_as_of(2020-06-01)` 给出确定的 `within_stated_validity`。`detect_conflicts` 能发现，但 `status_as_of` 不使用它 | `_merge` 对 STATED 事实的跨记录分歧生成 `*_conflict`（与单文档规则一致）；派生事实（`validity_window`）在合并后**重新推导**，不从单条记录复制；结果与输入顺序无关（加顺序无关性性质测试） | `temporal._merge` |
| PI-S3 条件性废止漏判 | 条件只用"……后"而无"待"字时被判为确定废止 | "新系统上线后，《丁办法》（…）废止。" | `modality=definite`，目标被判 `repealed_per_statement` | 识别为 `conditional`，状态 `repeal_unresolved` | `_CONDITION_CUE`（扩展前置时间条件从句）；需同步审查误报 |
| PI-S4 条件日期废止漏抽 | "自〔事件〕之日起废止"未被识别为废止关系 | "《丁办法》（…）自省级平台建成之日起废止。" | 没有废止关系，目标被判为 `effective_no_end_stated` | 抽出废止关系，`modality=conditional`，条件为事件；状态 `repeal_unresolved` | `_REPEAL` |
| PI-S5 但书未记录 | 废止句后的"但……除外"没有作为过渡/例外记录 | "《丁办法》同时废止，但本办法施行前已批准的项目除外。" | 确定整体废止，`transition` 为空，说明中不提例外 | 记入 `transition`（或新增 `exceptions`），状态说明"附有例外条款" | `_TRANSITION` |
| PI-S6 说明自相矛盾 | 存在未决（条件/转述/文号不全）废止声明时，仍附加"本库未见废止或修改声明" | PI-S3 的 A 型输入（"待新系统上线后……废止"） | 说明依次为"……声明在条件满足后废止本文件"和"本库未见废止或修改声明" | 有未决废止时改用"另有未能认定的废止声明，见上" | `temporal.status_as_of` 中 `CORPUS_CAVEAT` 的拼接条件 |

PI-S3 / S4 是召回问题，修复可能引入误报（例如把"上线后废止原流程"中的"原流程"当作政策）。修复 PR 必须同时提交正例和反例各不少于 10 条的合成用例，并在离线实验上报告新增/消失的废止关系数量。

## 6. CLI 异常处理（`scripts/eval/policy_intelligence_offline.py`）

| ID | 问题 | 位置 | 建议 |
|---|---|---|---|
| PI-C1 | `--corpus-metadata` 缺少某文档时 `meta[row["document_id"]]` 抛 `KeyError` 并打印回溯 | `load_documents` | 收集全部缺失 ID，以 `SystemExit("…: N documents have no metadata: …")` 退出 |
| PI-C2 | v1 结果缺少文档时 `old[record.document_id]` 抛 `KeyError` | `changes_vs_v1` | 缺失文档记为 `added`，不中断 |
| PI-C3 | JSONL 某行格式错误时 `json.loads` 回溯中没有文件名和行号 | `load_jsonl` | 捕获 `JSONDecodeError`，报告 `path:line` |
| PI-C4 | 探针（probe）失败只打印 `FAIL`，进程退出码仍为 0 | `main` | 新增 `--fail-on-probe-failure`（CI 使用），默认保持现状以免改变研究流程 |
| PI-C5 | 单个文档抽取异常会中止整次运行 | `main` 中的列表推导 | 逐文档捕获异常，记入结果的 `extraction_errors` 并以非零码退出；不静默跳过 |

这些属于工具健壮性修复，不改变任何已发布数字，与 PI-0 合并为一个 PR。

## 7. 任务包与顺序（第二版编号）

第二版按任务书统一编号：PI-0 为保护基础，PI-1 为纯重构（合并了第一版的 PI-1 与 PI-2），PI-2 为语义修复（合并了第一版的 PI-3 与 PI-4），PI-3 为集成（第一版的 PI-5）。

```mermaid
flowchart LR
  PI0["PI-0 保护基础：差分快照、行为契约、确定性与边界测试、CLI 修复"] --> GATE{"PR #15 已合并\n且 master CI 通过？"}
  GATE -->|是| PI1["PI-1 纯重构（PI-1a 拆出 context / binding / patterns；PI-1b 规则组件、优先级表、装配器）"]
  PI1 --> PI2["PI-2 语义修复（PI-2a：S1 / S2 / S6；PI-2b：S3 / S4 / S5，需反例）"]
  PI2 --> PI3["PI-3 集成（Phase 6 WP-POL）"]
```

| 任务 | 类型 | 启动条件 | 修改范围 | 验收 |
|---|---|---|---|---|
| PI-0 | 保护测试与工具 | 无（不修改 `extraction.py`，不受 PR #15 影响） | `scripts/dev/policy_snapshot.py`（新）、`backend/tests/unit/test_policy_behaviour_contract.py`（新）、`scripts/eval/policy_intelligence_offline.py` | 快照重复生成逐字节一致；L4 变异检查确实能失败；先写者胜出与规则优先级契约、确定性、输入顺序、边界条件、异常处理均有测试；PI-C1–C5 各有测试 |
| PI-1 | 纯重构 | PR #15 已合并、master CI 通过、PI-0 合并 | `policy_intelligence/extraction*` | §4 L0–L2 全部一致（差分快照无差异）；`extract` CC ≤ 25 且拆分出的新函数 CC ≤ 15（与 CX-0 复杂度守护一致，以更严者为准）；数据模型、公开接口和 §9 的共享接口不变 |
| PI-2 | 语义修复 | PI-1 行为等价验证通过 | `rules/validity.py`、`temporal.py`、`patterns.py`、`rules/relations.py` | 每项正向、负向和组合用例；S3/S4 正反例各 ≥ 10；快照差异逐条列出并解释；`DECISION_LOG.md` 记录；用独立提交或独立 PR，不混入 PI-1 |
| PI-3 | 集成 | PI-2；Phase 6 WP-TR | 见 `PHASE_6_PRODUCTION_ARCHITECTURE.md` §5.3 | Phase 6 验收矩阵 AC-I04/05 |

预计规模：PI-0 约 1 人日；PI-1 约 3–4 人日；PI-2 约 4 人日（含反例构造）。

**PR #15 尚未合并时**只开展 PI-0，不在旧基线上大规模重构。原因是 PR #15 给 `extraction.py` 增加了 `parse_calendar_date`，`rag/timing.py` 也开始依赖抽取器的公开行为（§9）。

## 9. 与问答链路共享的接口（PR #15 之后）

`rag/timing.py`（Codex）在请求路径上对单个子句调用 `PolicyFactExtractor().extract(document_id, clause, title=...)`，并读取 `record.get("effective_on")`（要求恰好一条证据跨度）和 `record.get("conditional_effective_on")`；同时导入 `date_pattern`、`parse_calendar_date`。PI-1 必须保持这些名称、签名和行为不变。PI-0 的契约测试会覆盖这些调用方式，以 PR #15 合并后的接口为准。PI-2 若改变施行日的抽取结果（例如 S1 的冲突事实），须在 PR 中列出对 `timing.py` 的影响，并由 Codex 审阅。

## 8. 复现脚本

```python
# backend 目录下运行；全部为合成文本
from datetime import date
from app.policy_intelligence.extraction import PolicyFactExtractor
from app.policy_intelligence.temporal import PolicyKnowledgeBase

x = PolicyFactExtractor()
# PI-S1
r = x.extract("d1", "《甲管理办法》\n本办法自2020年1月1日起施行，有效期5年。\n本办法有效期至2022年12月31日。", title="甲管理办法")
assert not [k for k in r.facts if "conflict" in k or "inconsistent" in k]   # 当前：无冲突
# PI-S2
a = x.extract("a", "《乙办法》（国办发〔2020〕1号）\n本办法自2020年3月1日起施行，有效期3年。", title="乙办法")
b = x.extract("b", "《乙办法》（国办发〔2020〕1号）\n本办法自2021年3月1日起施行。", title="乙办法")
assert PolicyKnowledgeBase([a, b]).merged("乙办法").value("effective_on") != \
       PolicyKnowledgeBase([b, a]).merged("乙办法").value("effective_on")    # 当前：依赖顺序
```

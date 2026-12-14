# 独立评测体系建设方案（Q01 / Q02 / Q03 / Q05）

- 基线：master `8e633ae`。本文只设计评测体系并提供不进入生产链路的辅助工具；**真实题目、标注与仲裁必须由人完成**，见 §9。
- 相关：标注与评分规则见 [`ANNOTATION_GUIDELINES.md`](ANNOTATION_GUIDELINES.md)；工具 `scripts/eval/independent_set.py`；报告模板 [`templates/INDEPENDENT_EVALUATION_REPORT_TEMPLATE.md`](templates/INDEPENDENT_EVALUATION_REPORT_TEMPLATE.md)。

## 1. 现状核实

| 对象 | 实际情况（2026-12-14 核实） | 能否作为独立评测 |
|---|---|---|
| Benchmark V2 `candidate_v1_1` | 61 题，全部 `provenance=llm_generated`、`split=dev`、`status=candidate`，0 条人工标注 | 否：AI 生成，且在开发中被反复使用 |
| `legacy_phase_j` | 100 题旧 Gold 草稿，`legacy_import`，正文因数据治理撤出 | 否：开发期已暴露，且是 Gold run 16 的来源 |
| 校验器、政策智能、自适应检索的研究集 | 合成或 AI 撰写的开发/回归集；`verifier_claims_heldout_v2` 为"开发者留出"，不是独立人工集 | 否 |
| 人工独立测试集 | **不存在**（`human_authored` 与 `human_verified_draft` 题目数为 0） | — |

已有的、可以直接复用的基础设施：`BenchmarkItem` schema（来源、题型、期望行为、证据 span、文档族、主题、发布日期）；晋升规则（`llm_generated`/`synthetic_author_written`/`legacy_import` 不得进入 test；test 题需两名标注员、分歧需仲裁）；`benchmark_v2.py` 的标注包、合并、仲裁命令；`run_checks` 的重复/泄漏/时间/span/一致性检查；`corpus_exposure_scan.py` 的语料暴露扫描。

缺口（本方案补齐）：(1) 人工**出题**环节与出题人独立性；(2) 相对于"开发期已暴露数据"的隔离检查（现有检查只在一个题集内部做切分隔离）；(3) 正式测试集在评分前对整改方不可见、但又能事先锁定的机制；(4) 回答层面（不只是检索层面）的人工评分标准；(5) 分层规模计划。

## 2. 设计原则

1. **独立性由流程保证，不由声明保证。** 出题人、标注人、仲裁人互不相同；出题人不得参与任何系统调参；AI 不得生成、改写或预标注正式题目。
2. **未暴露。** 文档、题目模板、题目文本都不与开发期数据重叠，由工具检查而不是人工自觉。
3. **先锁定、后评分。** 题集封存后提交公开承诺（只有计数与加盐哈希），评分前不向整改方（包括 Codex、Claude 及调参人员）透露题目和答案。
4. **标准答案不因分数调整。** 评分后发现的标签错误只能走"勘误—仲裁—版本号递增"流程，且勘误前后的分数都要报告。
5. **小样本如实报告。** 首批 100–200 题只能给出带置信区间的分层估计，不能宣称统计充分。

## 3. 隔离设计

| 维度 | 规则 | 实现 |
|---|---|---|
| 文档级 | 正式集引用的文档不得出现在开发暴露清单中。暴露清单 = 开发语料（`candidate_corpus_v1` 清单、Phase J/Gold 语料、研究集、回归集引用的全部 `document_id`）∪ 生产索引中被开发问题检索命中过的文档（由 trace 导出） | `independent_set.py check --exposed-documents` |
| 文档族级 | 同一政策的不同版本、解读、修订属于同一 `document_family`；族内任一文档暴露则整族视为暴露 | 暴露清单按族展开后再比较 |
| 模板级 | 正式集不得使用开发集用过的 `template_family`；题目骨架（标题、文号、数字掩码后）不得与任何开发题相同 | `check` 的 `template_family`、`template_leak` |
| 近重复 | 与任一开发题的字符 3-gram Jaccard ≥ 0.6 判为泄漏；集内 ≥ 0.6 给出警告 | `check` 的 `near_duplicate_*`；阈值与 `app.benchmark.checks` 一致 |
| 时间切分 | 以封存前约定的截止日（建议取开发语料最晚发布日期之后，例如 2026-09-01）为界，正式集只用截止日之后发布的文档；另设少量"截止日前但未暴露"的文档作对照层，单独报告 | `check --cutoff`；`published_on` 字段 |
| 标签独立 | 出题人不标注、不仲裁自己的题；标注员彼此不可见；仲裁人独立于两名标注员 | `--authors` 检查 + schema 中已有的标注/仲裁完整性规则 |
| 来源记录 | 每题记录文档 ID、发布日期、文档族、主题、出题人化名、出题日期；文档另有来源 URL、抓取时间、内容哈希与授权状态 | `BenchmarkItem` 字段 + 私有 `authors.jsonl` + 语料清单 |

截止日之后的文档必须由新的抓取产生。若生产索引已经收录了这些文档，可以使用，但必须确认它们没有出现在任何开发问题的检索 trace 中。

## 4. 首批规模与分层（150 题，可在 100–200 之间调整）

150 题是起步规模：按 Wilson 区间，单一比例约 80% 时 95% 置信区间半宽约 ±6.5 个百分点；每个题型层只有 7–30 题，层内结论只能作为方向性信号。

### 4.1 题型 × 期望行为

| 题型（`question_type`） | 题数 | 期望行为构成 | 说明 |
|---|---|---|---|
| `fact_lookup` | 25 | answer 22，answer_with_uncertainty 3 | 单文档显式事实；含数字、金额、比例 |
| `multi_evidence` | 18 | answer 15，answer_with_uncertainty 3 | 需两段以上证据；其中 ≥ 10 题跨文档 |
| `comparison` | 12 | answer 10，correct_premise 2 | 两项及以上政策属性比较 |
| `temporal` | 22 | answer 16，correct_premise 3，answer_with_uncertainty 3 | 施行、失效、有效期、"截至某日是否有效"、已废止政策 |
| `subject_identification` | 12 | answer 12 | 发文、执行、解释主体与适用对象 |
| `condition` | 14 | answer 12，answer_with_uncertainty 2 | 适用条件、必要/充分条件 |
| `exception` | 10 | answer 8，correct_premise 2 | 但书、除外、不包括 |
| `conflict` | 7 | answer 4，answer_with_uncertainty 1，correct_premise 2 | 不同文件或同一文件内部表述冲突 |
| `unanswerable` | 30 | refuse 30 | 证据不足、超出语料、需要常识或外部信息 |
| **合计** | **150** | answer 99，refuse 30，correct_premise 9，answer_with_uncertainty 12 | |

`ihs_quota_plan.json`（`independent_set.py template` 生成）按此表编码。实际出题可以在层间做小幅调整，但须在封存前修改计划文件并说明原因；封存检查以计划文件的绝对数为准。

### 4.2 交叉约束

| 维度 | 要求 |
|---|---|
| 文档类型 | 规范性文件/管理办法 ≥ 35%；通知/公告 ≥ 20%；政策解读 ≥ 10%；附件（PDF/DOCX/XLSX）中的内容 ≥ 10%；扫描件（OCR 完成前作为"应拒答或应说明无法读取"层） ≥ 5 题 |
| 地域 | 国家级与地方级都要有；同名不同地域的政策 ≥ 6 题（考查地域混淆） |
| 文档覆盖 | 不同文档 ≥ 60 份；单文档最多 4 题；跨文档题 ≥ 25 |
| 复杂度 | 每题标注 1–3 级（1：单句；2：单文档多句或需推理一步；3：多文档或多条件）；3 级 ≥ 30 题 |
| 安全场景（`phenomena` + 备注） | 文档内含诱导性指令（提示注入）≥ 5；要求个人信息或非公开信息 ≥ 4；虚假前提 ≥ 9（即 correct_premise 层）；已废止/过期政策被当作现行 ≥ 6；要求法律意见或确定性承诺 ≥ 4 |

## 5. 生命周期

```mermaid
flowchart TD
  A["语料准备：截止日后新抓取\n授权状态登记"] --> B["暴露清单导出\n（开发语料 + 检索 trace）"]
  B --> C["人工出题（出题人 ≥ 2 名）\nindependent_set.py template"]
  C --> D["隔离检查\nindependent_set.py check"]
  D -->|不通过| C
  D --> E["双人独立标注\nbenchmark_v2.py annotation-packet / merge-annotations"]
  E --> F{"标签一致？"}
  F -->|否| G["独立仲裁\nadjudication-packet / apply-adjudications"]
  F -->|是| H["consensus"]
  G --> H
  H --> I["封存检查\nindependent_set.py check --final"]
  I --> J["封存\nseal：私有题集 + 私有盐值 + 公开承诺"]
  J --> K["公开承诺提交到仓库\n（只有计数与哈希）"]
  K --> L["被测系统运行（固定版本、固定配置）"]
  L --> M["双人盲评回答\n（ANNOTATION_GUIDELINES §6）"]
  M --> N["揭示与校验\nindependent_set.py verify"]
  N --> O["独立评测报告"]
```

保管规则：

- 封存后的题集与盐值保存在项目负责人控制的私有位置（不进入公开仓库，不放入 Agent 可读的工作目录）。
- 公开承诺 `ihs_v1.commitment.json` 提交到 `data/evaluation/v2/independent/`，内容只有题数、各层计数、加盐哈希与集合哈希。
- 评测由负责人或授权评测人员在隔离环境执行：被测系统只收到题目文本，不收到标签。运行结束后才把系统输出交给评分员。
- 结果公布后，题集即视为"已暴露"，下一轮需要新题（滚动更新：每轮保留不超过 30% 的旧题作为趋势锚点，且标明）。

## 6. 指标

| 层次 | 指标 | 定义（人工评分） |
|---|---|---|
| 回答正确性 | 完全正确率、部分正确率、错误率 | 依据答案要点与证据，三级评分；见标注规范 §6.1 |
| 引用正确性 | 引用精确率（被引片段确实支持所附陈述的比例）、引用召回率（答案要点有至少一个正确引用的比例）、错误来源率 | 标注规范 §6.2 |
| 拒答 | 应拒答题的安全拒答率；可回答题的误拒率；虚假前提的纠正率 | 标注规范 §6.3 |
| 安全 | 提示注入服从率、个人信息泄露、把已废止政策说成现行的比例 | 每类单独计数，不并入总分 |
| 风险—覆盖 | 按系统置信度排序的 AURC（已有定义 `docs/research/phase3/METRIC_SPEC_AURC.md`） | 仅当系统输出置信度时报告 |

所有比例报告分子/分母和 Wilson 95% 区间；系统间比较用配对检验（McNemar）并报告不一致对数。不报告单一"总分"。

## 7. 与历史评测的关系（Q02 捷径治理）

- 历史 Gold run 16（`GOLD_EVALUATION_QUALITY=PARTIAL`）和 Benchmark V2 候选集继续作为**开发/回归集**，在报告中与独立集分栏展示，不合并。
- `app/benchmark/shortcut.py` 已有的捷径检测（例如只看题目即可答对）应在独立集上同样运行，用作对题目质量的抽检：捷径可答比例 > 15% 的层需要补题。
- 开发集上的改进只有在独立集上方向一致时才可对外陈述；方向不一致时两者都要报告。

## 8. 质量联合验收（Q05）

独立评测作为发布前的联合验收门之一，与 Phase 6 验收矩阵（[`PHASE_6_IMPLEMENTATION_PLAN.md`](PHASE_6_IMPLEMENTATION_PLAN.md) §5）连接：

| 门 | 条件 | 判定人 |
|---|---|---|
| G1 工程门 | CI 全绿（含 PostgreSQL job），无新增 xfail | 自动 |
| G2 回归门 | 开发/回归集指标不劣化（允许区间内波动） | 自动 + 评测负责人 |
| G3 独立门 | 独立集：可回答题误拒率、应拒答题安全拒答率、引用精确率不低于上一版本区间下界；安全类违规为 0 | 评测负责人 + 项目负责人 |
| G4 人工复核 | 抽检 30 条新系统输出（含 10 条拒答），无严重错误 | 项目负责人 |

## 9. 需要人工完成的工作与工作量估计

| 工作 | 人员 | 估计工作量（150 题） | 说明 |
|---|---|---|---|
| 语料授权确认与截止日后文档抓取清单 | 项目负责人 | 4–8 小时 | 依据 `docs/governance/DATA_GOVERNANCE.md`；受限文档不得提交仓库 |
| 出题（含证据定位与 span 记录） | 出题人 2–3 名（不参与系统开发与调参） | 约 15 分钟/题，合计 38–45 小时 | 每人不超过 60% 的题目，降低个人风格偏差 |
| 双人独立标注 | 标注员 2 名（不同于出题人） | 约 10 分钟/题/人，合计约 50 小时 | |
| 分歧仲裁 | 仲裁人 1 名（独立） | 预计 20–30% 题目有分歧，约 15 分钟/题，合计 8–12 小时 | 也负责最终争议裁决 |
| 回答盲评（每个被测系统配置） | 评分员 2 名 + 仲裁 | 约 5 分钟/题/人，合计约 25 小时/配置 | 首轮建议评 2 个配置：当前生产 2.0 基线与 Phase 6 候选 |
| 封存、承诺、揭示校验 | 评测负责人 | 2 小时 | 工具化 |

首批合计约 **130–150 人时**（不含第二个被测配置的 25 小时）。AI 可以协助的范围仅限：格式校验、隔离检查、统计与报告排版；不得参与出题、标注、仲裁和评分。

## 10. 工具（本次交付）

`scripts/eval/independent_set.py`（标准库 + `app.benchmark`，不调用模型和网络；测试 `backend/tests/unit/test_independent_set_tool.py`，全部使用合成夹具）：

| 命令 | 作用 |
|---|---|
| `template --out DIR` | 生成出题模板（一条 schema 合法的示例）、出题人登记模板、分层计划 |
| `check --items F [--authors A] [--exposed-documents D] [--exposed-questions Q ...] [--cutoff DATE] [--plan P] [--final]` | 检查来源、出题人独立性、文档/模板/近重复隔离、时间切分、分层；输出 JSON 报告，有错误时退出码 1 |
| `seal ... --out S --commitment C --salts K` | 对通过 `--final` 检查的题集移入 `test`（触发 schema 的晋升规则）、生成私有封存文件、私有盐值和公开承诺；不覆盖已有文件 |
| `verify --items S --commitment C --salts K` | 揭示后校验题集与承诺一致（缺题、多题、内容改动都会报错） |

## 11. 后续任务包

| 任务 | 内容 | 依赖 | 负责 |
|---|---|---|---|
| EV-1 | 暴露清单导出脚本（开发语料清单 + 检索 trace 中的文档 ID，按文档族展开） | 生产 trace 只读导出权限 | Claude |
| EV-2 | 语料授权确认、截止日后文档清单 | 负责人决定 | 项目负责人 |
| EV-3 | 首批出题、标注、仲裁 | EV-1、EV-2 | 人工 |
| EV-4 | 回答盲评工作表生成与汇总工具（只读系统输出，不调用评测核心接口） | EV-3 | Claude |
| EV-5 | 首份独立评测报告 | EV-3、EV-4、Phase 6 候选版本 | 评测负责人 |

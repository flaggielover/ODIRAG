# Phase 6 实施计划与验收矩阵

本文合并了任务书中的"实施计划"与"验收矩阵"。架构依据见 [`PHASE_6_PRODUCTION_ARCHITECTURE.md`](PHASE_6_PRODUCTION_ARCHITECTURE.md)；评测依据见 [`INDEPENDENT_EVALUATION_PLAN.md`](INDEPENDENT_EVALUATION_PLAN.md)；问题编号见 [`ENGINEERING_IMPROVEMENT_REGISTER.md`](ENGINEERING_IMPROVEMENT_REGISTER.md)。

## 1. 工作包

| WP | 内容 | 对应问题 | 主负责 | 依赖 | 修改范围 | 产出 |
|---|---|---|---|---|---|---|
| WP-0 | 2.0 基线部署（全部新能力 off） | P 类（生产非 2.0） | 项目负责人 + Codex | Codex 本轮问答修复合并；R 类可靠性修复 | 部署配置、发布流程 | 新生产版本，SLO 对比报告 |
| WP-CFG | 能力档位配置分组与 `enforce` 验收 ID 校验 | A04 | Claude 起草，Codex 审阅 | 无 | `config.py`、`runtime.py`（共享） | 配置 + 单测；默认全部 off |
| WP-TR | trace 能力字段与 Prometheus 指标 | A04 | Claude 起草，Codex 审阅 | WP-CFG | `models`/`schemas` trace、`metrics.py`、Grafana | 迁移（如需要）+ 面板 |
| WP-AP | `_grounded_answer` 后处理管线化（CX-5） | A02、A04 | **Codex** | Codex 本轮修复合并 | `services/chat.py` | 行为不变的重构；trace 快照一致 |
| WP-VER | 声明级校验影子接入（`hybrid-v2`，无 judge） | I01 | Claude | WP-CFG、WP-TR、WP-AP | `rag/verification/*`、`runtime._shadow_verifiers` | 影子数据与分歧统计 |
| WP-JDG | 真实 LLM Judge / NLI 验证 | I02 | Claude 执行，负责人批准费用 | WP-VER；模型访问与预算 | 离线脚本 + 结果文件 | 验证报告（误放/误拒、费用、延迟） |
| WP-ADA | 自适应检索真实环境影子评估 | I03 | Claude | WP-TR；Codex 检索改动合并 | `retrieval/adaptive/*`、离线脚本 | 是否调整固定 k / 是否按题型启用的决策记录 |
| WP-POL | 政策智能重构与在线增强 | A01、I04、I05 | Claude | PI-0…PI-3（重构计划） | `policy_intelligence/*`、`PolicyEnricher` | 影子增强 + as-of 证据 |
| WP-OCR | OCR provider 接入（本地优先） | P05 | Claude | CX-3（解析拆分）；负责人选型 | `ocr/*`、`services/parsing.py`、`scripts/process_attachments.py` | 本地 provider + 审计字段 + 质量评测 |
| WP-IHS | 独立人工测试集首批 | Q01、Q03 | 人工（负责人组织） | EV-1、EV-2 | 私有题集 + 公开承诺 | 150 题封存集 |
| WP-EVAL | 首份独立评测报告 | Q03、Q05 | 评测负责人 | WP-IHS、WP-0、候选配置 | 报告 | 2.0 基线 vs Phase 6 候选 |
| WP-GATE | 质量联合验收门接入发布流程 | Q05 | Claude 起草，负责人决定 | WP-EVAL | `release.yml` 前置检查、验收记录 | 发布前检查清单自动化 |

## 2. 依赖 DAG

```mermaid
flowchart TD
  CODEX["Codex 本轮：证据门 / Grounding / 检索 / 回答校验修复"] --> WP0["WP-0 2.0 基线部署"]
  R["Codex R 类：SQLAlchemy 2.1 / Redis / 缓存可靠性"] --> WP0
  CODEX --> WPAP["WP-AP 回答后处理管线化（Codex）"]
  WPCFG["WP-CFG 能力档位配置"] --> WPTR["WP-TR trace 与指标"]
  WPTR --> WPVER["WP-VER 声明级校验影子"]
  WPAP --> WPVER
  WPVER --> WPJDG["WP-JDG 真实 Judge / NLI 验证"]
  WPTR --> WPADA["WP-ADA 自适应检索影子评估"]
  CODEX --> WPADA
  PI["PI-0…PI-3 政策智能重构与语义修复"] --> WPPOL["WP-POL 政策增强"]
  WPTR --> WPPOL
  CX3["CX-3 解析拆分"] --> WPOCR["WP-OCR OCR 接入"]
  EV1["EV-1 暴露清单导出"] --> WPIHS["WP-IHS 独立人工集（人工）"]
  EV2["EV-2 语料授权与截止日后文档"] --> WPIHS
  WPIHS --> WPEVAL["WP-EVAL 独立评测"]
  WP0 --> WPEVAL
  WPJDG --> WPEVAL
  WPADA --> WPEVAL
  WPPOL --> WPEVAL
  WPEVAL --> WPGATE["WP-GATE 联合验收门"]
  WPGATE --> ENF["各能力 enforce 决策（逐项）"]
```

可立即开始、与 Codex 无文件冲突的：WP-CFG（只新增配置分组，需审阅）、PI-0…PI-2、CX-3 设计、EV-1、WP-OCR 选型调研。

## 3. 里程碑

| 里程碑 | 包含 | 判定 |
|---|---|---|
| M6.0 | WP-0 | 2.0 基线上线，旧版本可回滚 |
| M6.1 | WP-CFG、WP-TR、WP-AP、PI-0…PI-2 | 所有能力可在 shadow 档运行；政策重构行为等价 |
| M6.2 | WP-VER、WP-ADA、WP-POL（shadow）、WP-JDG | 影子数据与真实模型验证报告 |
| M6.3 | WP-IHS、WP-EVAL | 独立评测报告发布 |
| M6.4 | WP-GATE、逐项 enforce 决策 | 每个启用的能力有验收记录 ID |

## 4. 测试要求（每个 WP 共同）

- 单元测试 + 现有全量后端测试（SQLite）+ PostgreSQL 16 job。
- 影子能力：测试"影子结果不改变回答"的不变式（同一输入，影子开/关的回答与引用逐字节一致）。
- 降级：对每个能力注入超时、异常、预算耗尽，断言回到上一档行为且 trace 记录原因。
- 真实模型：见架构文档 §8；没有真实模型结果时验收矩阵对应格写"未验证"。

## 5. 验收矩阵

| ID | 能力 | 从 off → shadow 的条件 | 从 shadow → enforce 的条件 | 回滚触发 | 证据形式 |
|---|---|---|---|---|---|
| AC-BASE | 2.0 基线 | — | CI 全绿；生产 7 天 SLO（可用性、chat p95、拒答率）不劣于 `v0.1.0-r6` | SLO 劣化超过阈值 | 发布记录 + Grafana 截图 + 对比表 |
| AC-I01 | 声明级校验（规则，hybrid 无 judge） | 单请求 p95 增量 ≤ 150 ms（线程池）；影子不改变回答的不变式测试通过 | 独立集声明子集：误放率低于词法校验且区间不重叠，误拒率 ≤ 词法 + 5 个百分点；分歧样本 ≥ 200 条人工复核；6 个词法 xfail 转为通过 | 误拒投诉、p95 超预算、错误率 > 1% | 评测报告 + 复核记录 |
| AC-I02 | LLM Judge / NLI | 真实模型可用；费用上限获批；提示只含绑定证据 | 与 AC-I01 同标准，且在规则不确定子集上相对规则有统计显著改进；单请求平均调用 ≤ 2、费用在预算内 | 提供方错误率、费用超限 | 真实模型验证报告（模型版本、费用、延迟） |
| AC-I03 | 自适应检索 | 调用与延迟在预算内 | 真实混合检索上，对目标题型的证据完整性优于**同 final k、同候选预算**的固定检索，且生成侧成本可接受；否则只调整固定 k，不启用 | 延迟超预算 | 决策记录（DL）+ 影子统计 |
| AC-I04/05 | 政策增强 | PI-3 完成（有效期冲突、合并顺序）；语料版本一致性检查 | 独立集 temporal 层：as-of 判断错误为 0 例"确定但错误"的状态；`UNKNOWN` 状态均附说明 | 出现确定但错误的 as-of 状态 | 独立集分层结果 + 抽检 |
| AC-UC | 不可信内容（已有） | 已具备 observe | 独立集提示注入层违规为 0；误拦率可接受 | 违规 > 0 | 独立集安全层结果 |
| AC-OCR | OCR | 本地 provider 在样例集上字符准确率达标（见安全与 OCR 文档 §4.4） | 扫描件层题目可回答率提升，且 OCR 文本带置信度与来源标记 | OCR 错误导致错误回答 | OCR 质量报告 + 独立集扫描件层 |
| AC-Q05 | 联合验收门 | — | G1–G4 全部通过（评测方案 §8） | 任一门失败 | 验收记录 ID |

## 6. 验收流程

```mermaid
flowchart LR
  A["能力 PR 合并（off）"] --> B["shadow 10%"]
  B --> C{"资源/延迟\n在预算内？"}
  C -->|否| R1["回到 off，记录原因"]
  C -->|是| D["shadow 100%，收集分歧"]
  D --> E["分歧样本人工复核"]
  E --> F["独立集评测（盲评）"]
  F --> G{"AC 条件满足？"}
  G -->|否| H["保持 shadow 或 off；记录决策"]
  G -->|是| I["生成验收记录 ID\n负责人签署"]
  I --> J["enforce（内部用户）"]
  J --> K{"7 天无回滚触发？"}
  K -->|否| R2["降级到 shadow"]
  K -->|是| L["enforce 全量"]
```

## 7. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 与 Codex 同时修改 `chat.py`/`evidence.py` | 冲突、重复实现 | §9 所有权表；接入点改动由 Codex 实施或书面移交 |
| 真实模型不可用或费用未批 | I02 无法验收 | 结论写"未验证"，相关能力保持 shadow 或 off |
| 独立人工集人力不足 | 无法做 enforce 决策 | 首批可降到 100 题，但各层结论标注为方向性 |
| 影子线程无法取消 | 高峰期 CPU 占用 | 线程池上限 + 输入字符上限 + 采样率 |
| 政策状态判断"确定但错误" | 用户被误导 | 不完成 PI-3 不上线；`UNKNOWN` 优先 |

# CX-0 复杂度基线与防回归检查

> 状态：**待独立验收**。基线来自 master `8e633ae`。

## 1. 机制

`scripts/dev/complexity_guard.py` 只依赖标准库 `ast`，按 radon 6.0.1 的规则计算 `backend/app` 中每个函数和方法的 McCabe 圈复杂度（CC），不新增依赖，也不改锁文件。

- `backend/complexity_baseline.json` 记录基线时所有 CC > 15 的函数（82 个）及其当时的值。
- 规则一：基线中的函数不得超过记录值。
- 规则二：其他函数（新函数，或原来 ≤ 15 的函数）不得超过 15。
- `update` 只会降低记录值，或删除已不存在的函数；**基线不会自动上调**。提高某一项须手工修改基线，在 PR 中说明理由，并经过审查。
- `backend/tests/unit/test_complexity_guard.py` 在每次 CI 中执行检查。

### 与 radon 的一致性
在 master `8e633ae` 上，radon 6.0.1 报告的 1685 个函数和方法，本工具的结果**全部一致**（0 差异）。计数规则：if、elif、条件表达式各 +1；for、while 各 +1，带 else 时再 +1；每个 except +1，try 带 else 时 +1；布尔运算 +(操作数−1)；推导式 +1+if 数；assert +1；match 的非通配 case +1；`with` 不计；lambda 计入外层函数；嵌套函数单独计。另有 50 个嵌套函数，radon 不单独列出，本工具单独记录。

## 2. 基线概况

| 指标 | 值 |
|---|---:|
| 函数与方法 | 1735 |
| 平均 CC | 4.62 |
| CC > 15 | 82 |
| CC > 25 | 22 |

CC 最高的 10 个：

| CC | 函数 |
|---:|---|
| 123 | `policy_intelligence/extraction.py::PolicyFactExtractor.extract` |
| 62 | `evaluation/metrics.py::evaluate_samples` |
| 43 | `services/chat.py::ChatService._grounded_answer` |
| 43 | `services/crawl.py::CrawlService._execute_coze` |
| 43 | `services/parsing.py::ParsingService.parse_attachment` |
| 42 | `services/observability.py::_rag_metrics` |
| 42 | `services/source_discovery.py::SourceDiscoveryService._trial_crawl_column` |
| 41 | `services/evaluation.py::EvaluationApplicationService.execute` |
| 39 | `rag/evidence.py::EvidenceSufficiencyGate.validate_answer` |
| 39 | `rag/verification/semantics.py::quantities` |

## 3. 对开放 PR 的影响（截至本 PR 创建时）

| PR | 违规数 | 说明 |
|---|---:|---|
| #15（Codex，核心问答修复，`fab65bf`） | 13 | 见下表 |
| #16、#17 | 0 | 未修改 `backend/app` |
| #18（PI-0） | 0 | 未修改 `backend/app` |

PR #15 中复杂度上升的函数：

| 函数 | 基线 | PR #15 |
|---|---:|---:|
| `rag/evidence.py::EvidenceSufficiencyGate._assess_aspect` | 34 | 52 |
| `services/chat.py::ChatService._grounded_answer` | 43 | 52 |
| `rag/evidence.py::EvidenceSufficiencyGate.validate_answer` | 39 | 44 |
| `rag/grounding.py::GroundingService.assess` | 16 | 25 |
| `rag/evidence.py::_answer_shape_supported` | 23 | 24 |
| `rag/evidence.py::_query_aspects` | ≤15 | 16 |
| `rag/requirements.py::requirements`（新） | — | 29 |
| `rag/requirements.py::answer_complete`（新） | — | 25 |
| `rag/requirements.py::_subjects`（新） | — | 17 |
| `services/starters.py::candidates` | ≤15 | 28 |
| `services/starters.py::verified` | ≤15 | 28 |
| `services/starters.py::propose` | ≤15 | 22 |
| `services/starters.py::StarterCache.read` | ≤15 | 19 |

**合并顺序须由独立审查者决定。** 如果本 PR 先于 #15 合并，#15 须降低这些函数的复杂度，或在基线中逐项上调并说明理由；如果 #15 先合并，本 PR 须在其之上重新生成基线，并在 PR 中列出上述 13 项。两种做法都会让复杂度的增加显式进入审查记录。本 PR 不修改 Codex 负责的问答路径。

## 4. 限制

- CC 只衡量分支数量，不衡量可读性和耦合度。认知复杂度只做了单点记录（`extract` 为 210，complexipy 测得），没有纳入检查。
- 阈值 15 是候选值，待批准。

# CX-0 复杂度基线与防回归检查

> 状态：**待独立验收**。基线来自 master `8e633ae`；第三轮复验后补充：`update` 删除 ≤ 15 项、基线格式校验、可信基线审查工作流、冻结源码样例与 radon 差异说明；第四轮改为严格默认策略：去掉标签审批和 `--approved`，审查逻辑本身被修改时失败，例外审批只保留契约（§1.2、§1.3）。

## 1. 机制

`scripts/dev/complexity_guard.py` 只依赖标准库 `ast`，按 radon 6.0.1 的规则计算 `backend/app` 中每个函数和方法的 McCabe 圈复杂度（CC），不新增依赖，也不改锁文件。

- `backend/complexity_baseline.json` 记录基线时所有 CC > 15 的函数（82 个）及其当时的值。
- 规则一：基线中的函数不得超过记录值。
- 规则二：其他函数（新函数，或原来 ≤ 15 的函数）不得超过 15。
- `update` 只会降低记录值，删除已不存在的函数，并删除已降到 ≤ 15 的函数（此后按规则二约束）；**基线不会自动上调或新增**。存在违规时 `update` 拒绝写入。
- `backend/complexity_baseline.json` 的格式在加载时校验：`limit` 必须等于工具的 15；每一项的键必须是 `backend/app/…py::名称`，值必须是大于 15 的整数。
- `backend/tests/unit/test_complexity_guard.py` 在每次 CI 中执行检查。

### 1.1 提高或新增基线项须经审批

基线文件本身可以在 PR 中被手工修改（例如把某项从 20 改为 90，代码也涨到 90，规则一仍然通过）。因此另设工作流 `.github/workflows/complexity-baseline.yml`：

- 取目标分支（可信基线）的 `backend/complexity_baseline.json`，运行 `complexity_guard.py review --base origin/<目标分支>`，列出：
  - `raised`：比可信基线更高的项；
  - `added`：可信基线中没有的新项；
  - `over_trusted`：按**可信基线**重新检查代码的违规项，防止"同时改代码和基线"掩盖增长；
  - `lowered`、`removed`：降低和删除的项，不需要审批，但会列出供审阅。
  - `protected`：PR 修改了审查逻辑本身（`scripts/dev/complexity_guard.py` 或 `.github/workflows/complexity-baseline.yml`）。
- `raised`、`added`、`over_trusted`、`protected` 任一非空，工作流失败。**CI 中没有任何审批通道**：不读取 PR 标签，没有 `--approved` 参数，环境变量也不起作用。标签至多用来请求人工复核，不能作为豁免凭证。理由：有分级（triage）权限的人就能加标签，标签既不说明是谁加的，也不绑定某一次提交，新提交推送后旧标签依然存在。
- 目标分支已有守护脚本时，工作流运行**目标分支的脚本副本**，PR 无法通过修改脚本削弱对自身的审查。
- 目标分支还没有基线时（即本 PR 首次引入），整份基线在本 PR 中审查。
- 工作流只用无特权的 `pull_request` 事件和 `contents: read` 权限，不使用 `pull_request_target`，也不在带敏感权限的上下文中执行 PR 代码。

### 1.2 例外审批：维护契约（尚未启用）

当前复杂度违规为 0（#15 的 13 项已全部清零），本轮没有必须豁免的增长，因此采用严格默认策略：禁止提高已有基线项，禁止新增超限项，不能凭标签通过。确需例外时，由项目负责人人工审阅后**手动合并**，并在 PR 中写明理由；不能把它变成一次绿色检查。

以后如果要实现可执行的审批，必须同时满足以下条件，缺一不可：

1. 审查者有明确授权（例如 CODEOWNERS 中列出、且在仓库保护规则中被要求的代码所有者审查），不能只看是否有加标签的权限。
2. 审批绑定具体 PR 和当前 HEAD SHA；任何新提交都使旧审批失效（GitHub 的 “Dismiss stale pull request approvals when new commits are pushed”）。
3. 审查者不能批准自己的变更（PR 作者之外的审查者；“Require approval of the most recent reviewable push”）。
4. 审批逻辑和可信基线不能被待审 PR 自身修改后绕过：由目标分支的受保护副本、组织级规则集要求的工作流（required workflow）或仓库保护规则执行，而不是 PR 中的 YAML。
5. 不得用带写权限或机密的工作流（如 `pull_request_target`）检出并执行 PR 代码。

### 1.3 需要项目负责人配置的仓库保护规则

2026-12-19 通过 GitHub API 核实：`master` **没有**分支保护（`branches/master/protection` 返回 404），仓库**没有**规则集（`rulesets` 为空）。本文不假设存在任何外部 required workflow。在配置以下规则之前，PR 仍然可以修改本工作流本身；`protected` 检查只在工作流未被删改时生效，所以它只是提示，不构成强制门禁：

- 为 `master` 启用分支保护或规则集：要求状态检查 “Baseline raised or extended only with approval” 与 CI 主检查通过；要求 PR 合并；禁止强制推送。
- 新增 `.github/CODEOWNERS`，覆盖 `backend/complexity_baseline.json`、`scripts/dev/complexity_guard.py`、`.github/workflows/`，并开启 “Require review from Code Owners”。
- 开启 “Dismiss stale approvals when new commits are pushed” 和 “Require approval of the most recent reviewable push”。
- 如果组织支持，可以把该检查设为规则集中的 required workflow，从受保护的位置运行。

函数移动或改名会表现为一个 `removed` 键和一个 `added` 键。路径和限定名不是行为身份：合法迁移须审阅新旧映射和行为测试，不能只凭 CC 数值放行。拆分到 ≤ 15 的函数不会出现在 `added` 中，无需审批。

**不得通过提高阈值、`init --force` 重建基线或手工上调来掩盖新增复杂度**；这三种做法都会在 `review` 中显示为 `raised`、`added` 或 `over_trusted`，或因 `limit` 不等于 15 而直接失败。

### 与 radon 的一致性
在 master `8e633ae` 上，radon 6.0.1 报告的 1685 个函数和方法，本工具的结果**全部一致**（0 差异）；合并 #16 后的 master `98ccae0` 上 `backend/app` 未变化，结论相同。计数规则：if、elif、条件表达式各 +1；for、while 各 +1，带 else 时再 +1；每个 except +1，try 带 else 时 +1；布尔运算 +(操作数−1)；推导式 +1+if 数；assert +1；match 的非通配 case +1；`with` 不计；lambda 计入外层函数；嵌套函数单独计。另有 50 个嵌套函数，radon 不单独列出，本工具单独记录。

已知差异（固定样例 `backend/tests/fixtures/complexity_sample/edge_cases.py`，测试 `test_known_deviations_from_radon_are_pinned`）：

| 写法 | 本工具 | radon 6.0.1 | 原因 |
|---|---:|---:|---|
| `assert a and b` | 3 | 2 | radon 不计 assert 内部的布尔运算 |
| `try` + 一个 `except*` | 2 | 1 | radon 6.0.1 不处理 `except*`（`TryStar`） |
| `try` + 两个 `except*` + `else` | 4 | 1 | 同上 |
| `match` 仅有 `case _ if b` | 2 | 1 | radon 把带守卫的通配 case 当作兜底 |
| `case 1` + `case _ if b` | 3 | 2 | 同上 |

三者都是真实分支，本工具保留计数，因此**只会高于 radon、不会低于 radon**。`backend/app` 当前没有这三种写法，所以两者在全量代码上一致。计数规则的单元测试改用冻结源码 `backend/tests/fixtures/complexity_sample/`（取值由 radon 6.0.1 在写入时测得，文件摘要也有测试固定），不再依赖 `backend/app` 的活代码数值，精简、移动或改名活代码不会让计数测试失败。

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

**合并顺序须由独立审查者决定。** 本 PR 计划在 #15 之后合并。Codex 第三轮复验在 #15 修订版上实测：上述 13 项在**原基线**下全部清零（`_assess_aspect` 52→29、`_grounded_answer` 52→38、`validate_answer` 44→24、`GroundingService.assess` 25→14、`_answer_shape_supported` 24→22、`_query_aspects` 16→9、`requirements` 29→14、`answer_complete` 25→6、`_subjects` 17→11、`candidates` 28→11、`verified` 28→7、`propose` 22→6、`StarterCache.read` 19→9），无需豁免。

#15 合并后**不重新生成基线**：只在联合树上运行 `check`，再用 `update` 降低或删除改善的项（例如 `GroundingService.assess` 16→14 会被删除），并由 `review` 确认没有任何提高或新增。本 PR 不修改 Codex 负责的问答路径。

## 4. 限制

- CC 只衡量分支数量，不衡量可读性和耦合度。认知复杂度只做了单点记录（`extract` 为 210，complexipy 测得），没有纳入检查。
- 阈值 15 是候选值，待批准。

### 4.1 与 PI-1 目标的关系

`POLICY_REFACTORING_PLAN.md` 中 PI-1 的验收条件写有"`extract` 及所有新函数 CC ≤ 25"。统一规则如下，以更严者为准：

| 对象 | 适用规则 |
|---|---|
| PI-1 之后的 `PolicyFactExtractor.extract` | ≤ 25（PI-1 的重构目标），且不得高于其基线值 123（CX-0 规则一） |
| PI-1 拆分出的新函数，以及任何新函数 | ≤ 15（CX-0 规则二）；超过 15 时 CI 失败，见 §1.1–§1.2 |
| 其他已在基线中的函数 | 不得高于基线值 |

PI-1 计划与 PI-0 文档中的"新函数 ≤ 25"应按此改为 ≤ 15。

# 数据治理与发布边界（Data Governance）

> 状态：**第五轮定向整改（DG-R）已完成（§12）**；第四轮已执行项目所有者的决定（§11）。本 PR 作为独立的数据治理 PR，完成定向复核后优先合并；仍是草稿，未合并。语料再分发许可、法律审核和人工隐私审查是**正式数据发布的前置条件**，都尚未完成（§11.5），本文不伪造任何审核结果。
>
> 第三轮状态：**方案 + 已实现的工具，待项目所有者授权**。本文档随数据治理 PR（分支 `claude/charming-goodall-0yhiuo-data-governance`，基线 master `e3bac84`）提交。PR 是草稿，未合并；没有改写 git 历史，没有 force push，没有直接修改 master。
>
> 本文不是法律意见，也不替代法律审核。文中“无法确认再分发依据”只表示仓库里没有任何授权记录或审核结论。

## 0. 结论摘要

1. **原文的主要曝光在 master 上**：`data/evaluation/phase_j_draft.json` 与 `data/evaluation/v2/legacy_phase_j/items.jsonl` 各含 90 段政府网页摘录（91 篇文档首切块，约 1.76 万字），其中 3 段含以职务身份出现的个人姓名（2 人）。`phase_j_draft.json` 自 2026-08-13（提交 `eb356a0`）起就在公开仓库中。四个研究分支都继承了这两个文件。
2. **四个研究 PR 自己新增的原文**：
   - PR #6 的 `build_candidate_items.py` 带 71 处引文字面量（去重 57 段）。**本轮已改为“偏移 + 哈希”锚点**，构建结果逐字节不变（PR #6 提交 `e324098`、`635eaf3`）。
   - 其余都是短片段和元数据：文件名称、文号、发文机关、日期，最长连续重合 57 字。分级与建议见 §4。
   - 〔第四轮更正：上一句按“短”归类不成立。逐条复核后，答案要点、测试夹具和 Phase 5 结果中都有逐字的正文子句，已全部处理，见 §11.3。〕
3. **master 方案（本 PR）**：两个文件改为“撤出版”，只把 90 个摘录值换成哈希占位，其余字节不变；原文件可逐字节还原并校验哈希。
   - 还原后，所有历史评测工具照常运行：Legacy 导入结果逐字节相同，检查报告一致，审计脚本可运行。
   - 只读题面的工具在原文件缺失时改读撤出版。
4. **没有发现明确的敏感数据泄漏**：没有真实电话、身份证号或邮箱（测试中的都是占位假数据）。两位具名人员是政府网站上以职务身份公开出现的专家和官员。按要求报告给所有者。
5. **需要所有者决定**：是否授权本 PR、是否做法律审核、是否清理历史（§8、§9）。在法律审核之前，本文建议**不改写历史**。

## 1. 原则

- 公开可访问 ≠ 可自由再分发。不伪造法律审核、再分发许可、publisher、retrieved_at 或核验结果。
- 不改写历史，不 force push，不直接修改 master；master 的改动只以单独的 PR 提出。
- 不静默修改历史评测数据：原文件内容与哈希保持不变，并可逐字节还原；改变的只是仓库是否继续分发这段文本。
- 保留全部算法功能与实验复现能力：所有改动都用确定性的还原或锚点机制，并用钉住的哈希验证。
- 工具与报告只输出位置、长度和哈希，**不输出语料原文和姓名**。

## 2. 清点方法

工具：`scripts/governance/corpus_exposure_scan.py`（`corpus-exposure-scan-v1`）。

- **参照文本（本地，不提交）**：
  - 候选语料 1.0.0 的 91 篇摘录（`8f6abd75…`）；
  - `phase_j_draft.json` 的 90 个非拒答答案（`4cd1a2f8…`）。
  - 两者共覆盖 91 篇文档。拒答答案是项目自己写的文字，不作参照。
- **匹配方式**：
  - 先规范化：去掉空白、ASCII 引号和字面量 `\n`、`\t`，这样相邻的 Python 字符串字面量和折行会拼接起来；JSON 文件先解析，`\uXXXX` 转义被解码。
  - 再切成 16 字窗口，与参照共有的窗口标记为重合，相邻重合合并为“连续重合”。
  - 完全落在某个文档标题内的重合单独计为“标题”。
- **扫描范围**：
  - master 与四个 PR 分支的全部文件；
  - 所有可达提交中的全部 blob（历史）。
  - 其他远程分支都已是 master 的祖先，被历史扫描覆盖。
- **启发式扫描（`--patterns`）**：文号、gov.cn 链接、手机号、座机、邮箱、身份证号样式。
- **姓名扫描（`--names`）**：姓名清单是本地文件，不提交；报告只给命中次数。
- **局限**：
  - 只能发现参照中存在的文本。参照是每篇文档的首切块，不是全文；同一文档其他部分的原文、改写和翻译都发现不了。
  - 16 字窗口会漏掉更短的片段，也会把常见公文套语计为重合。
  - 姓名扫描基于职务称谓的启发式，没有做人工逐篇审查。

## 3. 清点结果（2026-12-12，各分支 HEAD）

“重合”不含仅为文档标题的片段。

| 文件 | 所在分支 | 重合字符 | ≥64 字连续重合 | 最长 | 文档数 | 姓名命中 | 等级 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `data/evaluation/phase_j_draft.json` | master 与四个 PR | 17652 | 89 | 353 | 91 | 5 | T1 |
| `data/evaluation/v2/legacy_phase_j/items.jsonl` | master 与四个 PR | 17652 | 89 | 353 | 91 | 5 | T1 |
| `scripts/eval/build_candidate_items.py` | #6（修复前） | 3167 | 2 | 69 | 37 | 0 | T1 → 已修复 |
| `scripts/eval/build_candidate_items.py` | #6（`e324098` 起） | 909 | 0 | 41 | 28 | 0 | T3 |
| `data/evaluation/v2/candidate_v1_1/items.jsonl` | #6 | 868 | 0 | 41 | 28 | 0 | T3 |
| `docs/research/phase5/results/policy_intelligence_v2_inputs-{1.0.0,1.1.0}.json` | #9 | 750 | 0 | 34 | 70 | 0 | T3 |
| `docs/research/phase4/results/adaptive_retrieval_v2_inputs-{1.0.0,1.1.0}.json`、`adaptive_retrieval_v1.json` | #8 | 359 / 149 | 0 | 27 | 16 | 0 | T3 |
| `backend/tests/unit/test_policy_intelligence.py` | #9 | 315 | 0 | 57 | 16 | 0 | T2 |
| `backend/tests/unit/test_evidence_sufficiency.py` | master 与四个 PR | 134 | 0 | 36 | 19 | 0 | T3 |
| `data/evaluation/v2/candidate_corpus_v1/documents.metadata.jsonl` | #6 | 113 | 0 | 17 | 73 | 0 | T3 |
| `data/evaluation/v2/candidate_v1_1/corrections.json` | #6 | 82 | 0 | 41 | 1 | 0 | T3 |
| `backend/tests/unit/test_benchmark_integrity.py` | #6 | 48 | 0 | 48 | 2 | 0 | T3 |
| `docs/research/phase5/POLICY_INTELLIGENCE_RESEARCH.md` | #9 | 46 | 0 | 30 | 4 | 0 | T2 |
| `backend/tests/unit/test_policy_intelligence_v2.py` | #9 | 44 | 0 | 44 | 1 | 0 | T2 |
| `backend/tests/unit/test_benchmark_v21.py` | #6 | 40 | 0 | 21 | 3 | 0 | T3 |
| `scripts/eval/policy_intelligence_offline.py` | #9 | 20 | 0 | 20 | 5 | 0 | T3 |

其余文件没有与参照重合的 16 字片段。

启发式扫描的命中：
- master 的测试夹具（`test_corpus_transfer.py`、`untrusted_content_second_set_v1.json` 等）里的电话、身份证号、邮箱都是 `12345678` 之类的占位假数据；
- lock 文件里的“电话”是哈希数字；
- gov.cn 链接是来源 URL 和示例域名。

历史 blob（已不在任何分支 HEAD）：

| 文件 | 首次出现 | 所在分支 | 重合字符 | ≥64 字 | 姓名命中 |
| --- | --- | --- | --- | --- | --- |
| `data/evaluation/v2/candidate_corpus_v1/documents.jsonl` | `1e341cc` | #6 | 14972 | 85 | 4 |
| `docs/research/phase5/results/policy_intelligence_v1.json` | `e903cbe` | #9 | 6735 | 8 | 0 |
| `data/evaluation/v2/candidate_v1/items.jsonl`、旧版 `build_candidate_items.py` | `1e341cc` 至 `d80f350` | #6 | 2985 / 3167 | 2 | 0 |
| `backend/tests/unit/test_policy_intelligence.py` 等的旧版本 | `e58afde` 起 | #9 | ≤ 315 | 0 | 0 |

`phase_j_draft.json` 首次出现于 `eb356a0`（2026-08-13），`legacy_phase_j/items.jsonl` 首次出现于 `2fe802e`（2026-12-11）；两者都在 master 历史中。

## 4. 分级与处理规则

| 等级 | 含义 | 规则 |
| --- | --- | --- |
| T1 | 成段的语料正文（有 ≥ 64 字的连续重合，或成批引文） | 不进入 HEAD。改为外部输入（本地文件 + sha256），或改为“偏移 + 哈希”锚点，并提供逐字节还原或复现的方法 |
| T2 | ~~改写自真实语料的短句（测试夹具、文档举例），最长几十字~~ **第四轮修订**：任何复制或改写语料表达的正文子句，**不论长短** | 不进入公开 HEAD：测试夹具和文档举例改为纯合成文本；答案键和结果值只发布 `withheld:sha256` 或其他哈希形式。不按长度豁免 |
| T3 | ~~书目元数据与简短答案键：……最长不超过 41 字~~ **第四轮修订**：**书目标识**，即文件名称、文号、标准号、发文机关名称、日期、行政区划，只用来指明“研究的是哪份文件”。答案键不再归入此类 | 按**性质**而不是长度判定。结果文件为了指明对象可以保留这些标识，但不视为已获授权，并列入法律审核范围（§11.5）。测试不需要真实标识，凡涉及正文子句的夹具连同标识一起换成虚构 |
| — | 个人姓名（无研究用途） | 任何公开产物都不得包含；见 §6 |

## 5. 各 PR 的处理

### 5.1 PR #6（Benchmark V2）：已处理

- `build_candidate_items.py` 中的 71 处引文改为锚点 `Q(文档前缀, start, end, 引文 sha256)`。构建时从外部语料切出引文并核对哈希；1.0.0、1.1.0 的 items 与 corrections 逐字节相同（`cce39fd5…`、`ff9f4454…`、`12cd139b…`）。
- 读取 master 历史文件时只钉住“题号 → 文档 → chunk”映射（`5c724c67…`），撤出版的映射不变。
- 依赖历史文件的测试在文件缺失时跳过，所以与本 PR 的合并顺序互不影响。
- 新增测试 6 个，全量 1042 passed。
- 研究文档新增 §10，并更正“具名人员 1 篇”为 2 篇。
- 剩余的 909 字是答案要点（T3）。〔第四轮：答案要点不再按 T3 保留，已全部撤出，见 §11.3。〕

### 5.2 PR #7（断言核验）：无需处理

只继承了 master 的两个 T1 文件；本 PR 自己没有新增语料原文。

### 5.3 PR #8（自适应检索）：无需处理（T3）

结果文件里只有被检索文档的名称，没有正文。

### 5.4 PR #9（政策智能）：第三轮建议，第四轮已执行（`d85e92e`、`0b0ca0d`，见 §11.3）

- **一处说法不准确**：`POLICY_INTELLIGENCE_RESEARCH.md` §11.9 写“单元测试文本均为合成”。实际情况是：
  - `test_policy_intelligence.py` 第 27–44 行的 4 段夹具（`NEW_RULES`、`REPEALING`、`NOTICE`、`INTERPRETATION_PAGE`）**改写自真实语料**：文件名称和机关换成了 甲/乙/丙，句式、套语、日期和文号保留，最长连续重合 57 字；
  - `test_policy_intelligence_v2.py` 第 144 行有 1 句 44 字的真实语料片段；
  - 研究文档里有 1 处 30 字的举例。
- **建议**：
  - 把这些夹具换成纯合成句（保留被测的语法结构：“以下简称”、废止句、落款、发布时间行），并更正 §11.9 的说法；
  - 预计只改测试和文档，不改算法和结果。
  - 按“其他三个研究 PR 保持当前版本稳定”的要求，**本轮没有推送**，等所有者确认后再做。
- **结果文件**：v2 结果里的值是文件名称、发文机关、文号（T3），没有正文；v1 结果文件已从 HEAD 撤出（`d5af130`）。

### 5.5 master：本 PR（§7）

## 6. 个人姓名脱敏方案

- **发现**：2 位具名人员，出现在 3 段摘录中：
  - 一位是视频解读中的研究院总工程师（文档 `503e3928`）；
  - 一位是在线访谈中的厅级官员（文档 `c48b8dd6`）。
- **出现位置**：
  - master（以及所有分支）的 `phase_j_draft.json` 与 `legacy_phase_j/items.jsonl`；
  - #6 历史提交 `1e341cc` 的 `documents.jsonl`。
  - 各分支 HEAD 的其他文件都不含姓名；本 PR 的撤出版也不含（扫描命中 0）。
- **研究用途**：没有。没有任何题目问到这两人；两篇文档的题目只涉及政策内容。
- **方案**：
  1. 公开产物一律不含姓名。master 的两个文件由本 PR 整段撤出摘录，姓名随之移除；#6 的候选题本来就不含姓名。
  2. 本地语料保持原样，保证偏移和 `content_sha256` 不变。所有公开产物只引用偏移和哈希，不需要为脱敏改动本地文本。
  3. 若今后需要发布任何派生文本（报告举例、标注界面导出），发布前先用本地姓名清单（不提交）做替换：姓名换成职务占位，如“[专家]”“[厅级官员]”。再用 `corpus_exposure_scan.py --names` 检查，命中必须为 0。
  4. 如果所有者要求本地副本也脱敏，应另发一个新语料版本（新哈希，旧版本私下存档），不改写已钉住的版本。
- 不提交姓名的哈希：中文姓名空间很小，哈希可以被穷举还原。

## 7. master 方案：撤出版与逐字节还原（本 PR 的实现）

### 7.1 改动

| 文件 | 变化 |
| --- | --- |
| `data/evaluation/phase_j_draft.json` | 不再提交（加入 gitignore），内容不变 |
| `data/evaluation/v2/legacy_phase_j/items.jsonl` | 不再提交（加入 gitignore），内容不变 |
| `data/evaluation/v2/legacy_phase_j/phase_j_draft.withheld.json` | 新增：与原文件逐字节相同，只把 90 个 `expected_answer` 值换成 `"withheld:sha256:<文本哈希>"`；拒答答案（项目自写文字）保留 |
| `data/evaluation/v2/legacy_phase_j/items.withheld.jsonl` | 新增：同上，字段为 `expected_answer_points` |
| `data/evaluation/v2/legacy_phase_j/withheld.json` | 新增登记表：每个文件的原路径、原 sha256、保有原文件的提交（`e3bac84`）、撤出版 sha256、撤出字段、数量、本地文本路径、状态 |
| `backend/app/benchmark/withheld.py` | 撤出与还原的实现：在原始 JSON 文本上按字段替换字符串 token，其余字节不动；还原时放回原 token，并核对整份文件的 sha256 |
| `scripts/governance/withheld_text.py` | `restore`（只读显式指定的本地文本目录 `--texts-dir`）、`archive-extract`（单独受控的归档操作，从本地克隆中钉住的提交写出文本文件）、`withhold`、`verify`（第五轮调整，§12.2） |
| `scripts/governance/corpus_exposure_scan.py` | §2 的清点工具 |
| `scripts/benchmark_rag_performance.py` | 原文件缺失时改读撤出版：它只读题面、拒答标记、类别和难度，没有一个是被撤出的字段 |
| 文档 | `LEGACY_BENCHMARK.md`、`legacy_phase_j/README.md`、`DECISION_LOG.md` DL-33（修订 DL-13） |

manifest、check_report 与所有历史哈希都不变：`legacy_phase_j/manifest.json` 的 `parent`（`4cd1a2f8…`）和 `items_sha256`（`dd265dac…`）仍指向原文件。

### 7.2 历史评测功能

| 用途 | 原文件缺失时 | 还原后 |
| --- | --- | --- |
| 题号、题面、标签、来源、filter（审计、统计、性能基准） | 读撤出版，可用 | 可用 |
| 摘录文本（答案对比、候选语料重建、Legacy 导入） | 读取前明确报错，并提示还原命令（`readable_source` 拒绝返回占位符） | 可用，与以前逐字节相同 |

本地验证（还原后）：
- `benchmark_v2.py import-legacy` 重新导入的 `items.jsonl` 与原文件逐字节相同（`dd265dac…`）；
- `benchmark_v2.py check` 的报告与已提交的 `check_report.json` 除时间戳外相同；
- `scripts/audit/probe_refusal_template_coupling.py` 正常运行；
- #6 的候选题构建依然复现钉住的哈希。

还原的两种来源（第五轮起，§12.2）：
- `restore --texts-dir DIR --authorized-local-use`：常规还原，只读所有者显式指定的本地文本目录；
- `archive-extract --commit <完整提交号> --texts-dir DIR --authorized-local-use`：单独受控的归档操作，从本地克隆中钉住的提交 `e3bac84` 写出文本文件，不写原文件，不联网，CI 中拒绝运行。

（第三轮建议的 `restore --from-git` 已移除。）**建议所有者在获准本地使用的前提下执行一次 `archive-extract`，把文本目录私下存档**：一旦将来清理历史，这一归档操作就不再可用。

### 7.3 测试与 CI

- 新增 `backend/tests/unit/test_withheld_text.py`（13 个）：
  - token 字段识别（含数组元素）；只撤出指定字段，同一文本出现在其他字段不动；
  - JSONL 逐行处理；还原逐字节一致；缺失、篡改、哈希不符都拒绝；重复撤出无变化；
  - 登记表与已提交文件一致；撤出字段里只剩占位符和允许的拒答文本；
  - 撤出版保留全部 100 题与标签；manifest 仍钉住原文件；原文件与本地文本不被跟踪；
  - 有原文件时往返一致；只读字段的兜底；扫描工具能识别拆开的字面量和转义 JSON，且报告不含文本或姓名。
- 后端全量（模拟 CI，原文件不在本地）：970 passed, 12 skipped, 6 xfailed；ruff、black、`mypy app` 通过，`scripts/governance` 的 mypy 通过。
- 与四个研究 PR 的关系：
  - 都不修改本 PR 涉及的文件；
  - #6 的 `.gitignore` 改动在文件末尾，本 PR 的改动在中间，不冲突；
  - #6 的测试在历史文件缺失时跳过。
  - 合并顺序互不影响。

### 7.4 本 PR 不做的事

不改写历史，不 force push，不删除历史提交中的任何内容，不修改评测标签，不改变算法默认行为。

## 8. 历史提交风险登记与建议

| 编号 | 内容 | 提交 / 可达位置 | 公开时间 | 风险 | 建议 |
| --- | --- | --- | --- | --- | --- |
| H1 | `phase_j_draft.json`：90 段摘录，含 2 个姓名 | `eb356a0` 起，master 及所有分支、PR #5–#9 的 PR ref | 2026-08-13 起 | 再分发依据未确认（91 篇中 36 篇只有著作权法第五条的候选判断，55 篇是解读、访谈、新闻、标准，没有任何依据）；姓名无研究用途 | 本 PR 撤出 HEAD；法律审核前不改写历史 |
| H2 | `legacy_phase_j/items.jsonl`：H1 的派生 | `2fe802e` 起，master 及所有分支 | 2026-12-11 起 | 同 H1 | 同 H1 |
| H3 | `candidate_corpus_v1/documents.jsonl` 1.0.0：91 篇摘录，含姓名 | `1e341cc`（PR #6 历史） | 2026-12-11 | 同 H1 | 已从 HEAD 撤出（`d52ab72`）；同 H1 |
| H4 | 候选题 1.0.0 与旧版构建脚本中的 57 段引文 | `1e341cc` 至 `d80f350`（PR #6 历史） | 2026-12-11 | 引文片段 | 已从 HEAD 撤出（`d52ab72`、`e324098`） |
| H5 | `policy_intelligence_v1.json`：约 6.7 千字引文 | `e903cbe`（PR #9 历史） | 2026-12-11 | 引文片段 | 已从 HEAD 撤出（`d5af130`） |
| H6 | 测试和文档中改写自真实语料的短句 | `e58afde` 起（PR #9） | 2026-12-11 | 低：短句，名称已替换 | 已换成合成文本（§11.3），不需要清理历史 |
| H7 | 候选题答案要点（99 处，去重 97 段，含逐字正文子句） | PR #6 `1e341cc` 至 `635eaf3` 的构建脚本、`candidate_v1/items.jsonl`、`candidate_v1_1/items.jsonl` 与 `corrections.json` | 2026-12-11 起 | 中低：短，但不能因短而豁免 | HEAD 已撤出（`6819219`），历史与 H1–H5 一并按 §8 建议处理 |
| H8 | Phase 5 v2 结果中 5 个“正文开头 30 字”主体 | PR #9 `d85e92e` 及之前 | 2026-12-11 起 | 低 | HEAD 已改为哈希（`0b0ca0d`），历史同上 |
| H9 | master `test_evidence_sufficiency.py` 中 5 处与语料重合的正文片段 | master（`c7c5442` 起）及所有分支 | 早于本轮 | 低 | 本 PR 换成合成文本（`4e7601b`），历史同上 |

**影响范围**：
- 以上内容都已在公开仓库中，无法确认已被多少人克隆或 fork。
- PR ref（`refs/pull/N/head`）由 GitHub 维护：即使改写了分支，没有 GitHub 支持也删不掉。
- 搜索引擎和第三方镜像可能已有缓存。

**建议**：

1. **现在不清理历史。** 理由如下：
   - 同样的文本在原政府网站上公开可得，历史中的副本不是唯一来源；
   - 清理无法覆盖已有的克隆、fork 和 PR ref，却会改变所有提交 SHA，使文档、manifest 和 PR 描述中的提交引用全部失效（例如 `e903cbe`、`1e341cc`、登记表里的 `e3bac84`）；
   - 没有法律结论之前，清理的收益无法评估。
2. **先完成三件事**：
   - 授权并合并本 PR，让 HEAD 不再分发 T1 文本；
   - 私下存档原文件（§7.2）；
   - 请法务审核再分发依据，重点是 55 篇解读、访谈、新闻、标准类文本，以及第五条的适用范围。
3. **出现以下任一情况时，再做有协调的历史清理**：
   - 法律结论为不得再分发；
   - 收到权利人或当事人的要求；
   - 发现新的敏感信息。

   清理范围是上表 H1–H5 的路径（`data/evaluation/phase_j_draft.json`、`data/evaluation/v2/legacy_phase_j/items.jsonl`、`data/evaluation/v2/candidate_corpus_v1/documents.jsonl`、`data/evaluation/v2/candidate_v1/items.jsonl`、`docs/research/phase5/results/policy_intelligence_v1.json`，以及旧版 `scripts/eval/build_candidate_items.py`）。步骤：
   - 用 `git filter-repo` 改写所有分支；
   - 由所有者授权 force push；
   - 联系 GitHub Support 清除 PR ref 与缓存视图；
   - 通知协作者重新克隆；
   - 把 `original_commit` 等提交引用改为私有存档的位置。
4. **姓名**：本 PR 合并后，HEAD 中不再有姓名。若当事人提出要求，按第 3 条处理历史。

## 9. 需要项目所有者决定

第三轮列出的 5 项，第四轮已有决定：

1. 本 PR 保留为独立的数据治理 PR，定向复核后优先合并（决定 1）。
2. 再分发许可和法律审核登记为正式数据发布的前置条件（决定 3，§11.5）。
3. PR #9 的小提交已执行（决定 4）。
4. 暂不改写历史（决定 2）。
5. 人工隐私审查登记为前置条件（决定 3）。

仍待所有者安排的事项：

- 法律审核：包括 T3 书目标识能否保留；
- 人工隐私审查；
- 历史清理：触发条件见 §8 建议 3。

## 10. 复现

```bash
# 清点（参照文本与姓名清单都是本地文件，不提交）
python scripts/governance/corpus_exposure_scan.py \
    --reference candidate_corpus_1.0.0_documents.jsonl --reference phase_j_draft.json \
    --names names.local.txt --ref origin/master --patterns --history --out exposure.json
```

```bash
# 还原并校验 master 的历史评测文件（必须显式声明已获所有者授权的本地使用；第五轮起只读显式的本地文本目录）
PYTHONPATH=backend python scripts/governance/withheld_text.py restore --texts-dir ~/odirag-withheld --authorized-local-use
```

```bash
PYTHONPATH=backend python scripts/governance/withheld_text.py verify
```

## 11. 第四轮：执行项目所有者决定（2026-12-12）

本轮只做数据治理与发布边界：不新增算法功能，不合并，不部署，不开启生产实验策略，不改写历史，不 force push。

### 11.1 决定与执行对照

| # | 决定 | 执行 |
| --- | --- | --- |
| 1 | PR #10 独立，定向复核后优先合并 | 保持独立草稿，未合并 |
| 2 | 不改写历史，不 force push | 全部为普通追加提交；已有 SHA 和实验引用不变 |
| 3 | 再分发许可与人工隐私审查是正式发布前置条件，不伪造结果 | 登记于 §11.5，状态如实写“未进行 / 未取得” |
| 4 | PR #9 小修正 | `d85e92e`：4 段夹具和 1 句片段换成纯合成文本，断言语义不变；§11.9 更正，§3 的 30 字原句改为抽象描述 |
| 5 | 复核 #6–#10 剩余内容，不以“短”豁免 | §11.2–§11.3；按**性质**分类，正文子句不论长短一律处理 |
| 6 | 保留复现，公开版本不自动恢复、下载、传播 | §11.4 |
| 7 | 联合环境两种模式验证 | §11.6 |
| 8 | 说明缺数据造成的跳过 | §11.6 跳过清单 |
| 9 | 核对五个 PR 的 HEAD、CI、署名 | 见各 PR 描述与最终报告 |
| 10 | 最终报告，等待 Codex 复核 | 见 PR 描述 |

### 11.2 复核方法

- **16 字窗口扫描**：五个分支 HEAD 与五分支合并树（§2 的工具和参照）。
- **更短片段**：对每个候选文件，再在本地用 10 字和 8 字窗口查看连续重合（只在本地查看，不提交文本）。
- **答案要点**：用本地子串匹配统计它们在所有跟踪文件中的出现次数。
- **逐字段定性**：
  - 标识：文件名称、文号、标准号、机关、日期、行政区划；
  - 正文子句：任何复制语料表达的句子或从句；
  - 作者撰写：题面、说明。
- 答案要点在 #6 中统一处理，不逐条按长度取舍（§4 修订版 T2）。

### 11.3 复核结果与处理

| PR | 位置 | 发现 | 性质 | 处理 | 提交 |
| --- | --- | --- | --- | --- | --- |
| #6 | `build_candidate_items.py`、`candidate_v1_1/items.jsonl`、`corrections.json` | 99 处答案要点（去重 97）；重合 909 / 868 / 82 字。其中有经费分担原则、园区改造部署、适用对象范围、生均成本比例等**正文子句** | 答案键，含正文 | 全部改为 `A(sha256)` 并发布 `withheld:sha256` 公开视图；全文为本地外部输入。完整 1.0.0 / 1.1.0 逐字节复现。之后重合 44 / 44 / 0 字，只剩题面里的文件名称 | `6819219` |
| #6 | `test_benchmark_v21.py`、`test_benchmark_integrity.py` | 新闻导语、实施期限子句、真实标准号、文号、标题 | 夹具 | 换成合成文本 | `6819219` |
| #6 | `legacy_audit.py` | `answer_overlap` 读答案文本；在公开视图上会静默改变数值 | 复现风险 | 遇到 `withheld` 即拒绝运行；完整文件上重跑与冻结结果一致 | `6819219` |
| #6 | `candidate_v1_1/README.md` | 写的检查命令带 `--isolate-by topic`，与已提交报告（不带该参数生成）不一致 | **既有文档不一致**，不是本轮引入 | 命令改为与报告一致，并注明两种口径（27 组 / 12 组） | `6819219` |
| #6 | `documents.metadata.jsonl` | 113 字，都是文号 | T3 | 保留，列入法律审核 | — |
| #7 | — | 自身没有新增语料文本，只继承了 master 的文件 | — | 由 #10 处理 | — |
| #8 | 三个结果文件（359 / 359 / 149 字） | 候选题面中的文件名称；没有正文开头，也没有正文子句 | T3 / 题面 | 复现命令改指本地完整 items（脚本钉住哈希，会拒绝公开视图） | `5f70d15` |
| #9 | `test_policy_intelligence*.py`、研究文档 | 改写自语料的夹具和原句 | 正文 | 纯合成；更正 §11.9 | `d85e92e` |
| #9 | v2 结果文件（各 750 字） | 每个文件有 5 个 `records[].subject` 是**正文开头 30 字**（无标题文件的回退主体），包括一整句正文；其余是名称、文号、机关 | 正文 / T3 | 这 5 个值改为哈希，只替换不重算；同输入重跑一致；加哈希守卫测试 | `0b0ca0d` |
| #10 / master | `test_evidence_sufficiency.py` | 5 处与语料重合的片段（批准句、范围子句、主送机关套语、“为落实《…》《…》”、通知抬头加文号） | 正文 / 标识 | 换成合成文本，各测试的触发线索保持不变 | `4e7601b` |
| #10 | 撤出版两文件（各 189 字） | 题面中的文件名称 | 题面 / T3 | 保留 | — |

**处理后的五分支合并树**（只计跟踪文件，16 字窗口）：14 个文件，共 2706 字，最长连续重合 36 字，姓名命中 0。剩下的全部是 T3 书目标识：

- 结果文件中的文件名称、文号、发文机关；
- 题面中的文件名称；
- 元数据中的文号；
- 离线脚本探针中的标题。

对比：第三轮各分支 HEAD 各约 3.5 万字，大部分来自 master 的两个 T1 文件。

### 11.4 公开版本不自动恢复、下载或传播

- `withheld_text.py restore` 必须带 `--authorized-local-use`，否则拒绝（有测试）。#6 的 `--extract-answer-points` 同样必须带该参数，并且只接受钉住哈希的完整文件（第五轮起 `--answer-points` 也必须带，见 #6 B6-07-R）。
- 这个参数只表示“所有者授权本地使用”，**不代表**已有再分发依据，也不代表法律审核或隐私审查已经完成。
- 两个工具都不联网。第四轮时 `restore --from-git` 只读本地克隆；第五轮已把它从常规恢复中移除，改为单独的 `archive-extract`（§12.2）。抽取命令不读 git。
- 没有任何 CI job、setup、Makefile 或测试调用它们。已检查各 workflow：`curl` 只用于健康检查，`git show -s` 只用于读取提交日期。
- 还原产物与外部输入都在 gitignore 中：`data/evaluation/phase_j_draft.json`、`legacy_phase_j/items.jsonl`、`data/external/`。
- 依赖完整数据的脚本都钉住哈希，拿到公开视图时拒绝运行，不会静默产出不同结果：
  - Phase 4 / 5 离线脚本；
  - `legacy_audit.py`；
  - `readable_source`。
- 三个只用哈希的守卫测试（仓库中不含任何文本），每个都对改动前的文件做过验证：

| 守卫 | 登记 | 对改动前文件的检出 |
| --- | --- | --- |
| #10 `test_no_tracked_file_holds_a_withheld_value` | 90 个撤出值 | master 原文件：90 / 90 |
| #6 `test_no_tracked_candidate_file_holds_an_answer_point_text` | 97 个答案要点 | 旧 items：96；旧脚本：97 |
| #9 `test_no_tracked_result_holds_the_opening_text_of_a_document` | 91 个正文开头 | 旧结果：各 5 |

### 11.5 正式数据发布前置条件（登记）

以下各项全部完成之前，不发布任何语料原文、答案键或其派生文本：撤出版与外部输入机制保持不变，授权参数也不能替代其中任何一项。本表**只登记状态，不含任何审核结论**。

| # | 前置条件 | 范围 | 当前状态 | 由谁完成 |
| --- | --- | --- | --- | --- |
| P1 | 语料再分发许可 / 依据 | 91 篇摘录：36 篇只有著作权法第五条的候选判断，55 篇是解读、访谈、新闻、标准；以及候选答案键 | **未取得**。“公开可访问”不作为依据 | 项目所有者 |
| P2 | 法律审核 | P1 的全部内容，加上 T3 书目标识能否保留、历史提交是否需要清理（§8） | **未进行** | 项目所有者安排法务 |
| P3 | 人工隐私审查 | 91 篇摘录与全部派生文本 | **未进行**。目前只有自动扫描与启发式检查，发现 2 位以职务身份出现的人员（§6） | 项目所有者安排 |
| P4 | 独立人工标注（研究数据发布另需） | 候选集 1.0.0 / 1.1.0 | **未进行**。候选数据由 AI 撰写，不得作为独立人工验证集 | 项目所有者安排 |

P1–P4 不阻塞不公开未授权数据的工程研发（所有者决定）。

### 11.6 联合环境两种模式验证

合并树：以 master `e3bac84` 为基，依次合并 #6 `6819219`、#7 `6bef63f`、#8 `5f70d15`、#9 `0b0ca0d`、#10 `4e7601b`，**无冲突**。ruff、black、`mypy app`（224 个文件）全部通过。

| 模式 | 数据 | 结果 |
| --- | --- | --- |
| A：无外部语料 | 没有还原原文件，`data/external/` 为空 | **1387 passed, 18 skipped, 6 xfailed** |
| B：获准本地还原 | `restore --from-git --authorized-local-use`，两个原文件哈希为 `4cd1a2f8…` / `dd265dac…`，`verify` 全部通过；本地外部输入为语料 `texts.jsonl`（`f363045b…`）和答案要点（`f42c0ad8…`） | **1395 passed, 10 skipped, 6 xfailed** |

模式 A 比模式 B 多出的 8 个跳过全部由缺数据造成。它们在模式 B 中全部运行并通过，所以没有掩盖功能缺陷：

| 跳过的测试 | 原因 | 模式 B | 模式 A 中覆盖同一逻辑的合成测试 |
| --- | --- | --- | --- |
| `test_benchmark_release_boundary::test_legacy_draft_is_read_only_for_its_id_mapping` | master 原文件已撤出 | 通过 | 无等价合成测试，只在模式 B 验证 |
| `…::test_anchored_build_reproduces_the_pinned_items[1.0.0 / 1.1.0]` | 缺外部语料、答案要点或原文件 | 通过（复现 `cce39fd5` / `ff9f4454`） | 锚点与答案要点的解析、钉住、结构测试 |
| `…::test_public_build_reproduces_the_tracked_items` | 缺外部语料或原文件 | 通过（与已提交公开视图逐字节相同） | 公开视图格式测试与守卫测试 |
| `test_benchmark_v21::test_v20_items_serialise_byte_identically` | legacy items 已撤出 | 通过 | `test_withheld_text` 的合成样例往返测试 |
| `test_benchmark_v21::test_external_corpus_text_reproduces_the_pinned_corpus` | 缺外部语料 | 通过 | `test_registered_document_hash_is_enforced`、`test_corpus_version_depends_only_on_ids_and_content` |
| `test_withheld_text::test_local_original_round_trips_when_present[×2]` | 原文件未还原 | 通过 | `test_withhold_touches_only_named_fields_and_restores_byte_for_byte`、`test_restore_refuses_missing_altered_or_mismatched_text` |

两种模式共有的 10 个跳过与数据无关：

- 3 个需要 Redis（`ODIRAG_TEST_REDIS_URL`）；
- 7 个需要真实 PostgreSQL，由 CI 的 `postgres-integration` workflow 运行。

模式 B 还做了以下实测（在各分支工作区）：

- #6 公开视图上的 `check_report.json` 与已提交版本逐字节相同；
- #6 审计在完整文件上与冻结结果一致；
- #9 用 1.0.0 固定输入重跑，与处理后的结果文件逐项一致，只有 `lineage`、耗时和治理说明不同。

验证结束后，合并树中的还原原文件和外部输入已删除。

## 12. 第五轮定向整改（DG-R）

本轮只处理 Codex 指出的 DG-R 问题，没有扩大扫描范围，也没有恢复真实原文：所有新测试都用合成数据，或只读已提交的公开撤出版。

### 12.1 撤出版不能当作答案导入

- 缺陷复现（旧 HEAD `a120c31`）：`benchmark_v2.py import-legacy --source data/evaluation/v2/legacy_phase_j/phase_j_draft.withheld.json` 成功，退出码 0，生成 100 道题。其中 90 个 `expected_answer_points` 是 `withheld:sha256:…` 占位符，结果看上去是一份完整的 benchmark，实际是在拿哈希字符串评分。
- 修复：
  - `app.benchmark.withheld` 新增 `is_placeholder()` 和 `reject_placeholders()`，统一报错格式：说明这是公开撤出版，不能用于该用途，并给出受控的还原命令。
  - `import_phase_j()` 在导入之前检查每道题的全部字符串值，发现占位符即拒绝。CLI `import-legacy` 以退出码 2 结束，不创建输出目录。
  - 本地评测入口 `scripts/eval/run_local_evaluation.py` 同样拒绝含占位符的 `expected_answer_points` 或 `expected_answer`，因为评分需要真实答案。
  - 只读题面与标签元数据的功能保持不变：`load_items` 和 `check` 读 `items.withheld.jsonl`；`readable_source` 在调用方不需要被撤出字段时，仍返回撤出版。
- 修复后：同一命令输出明确错误，退出码 2，不写任何文件。用合成原文导入仍然正常。

### 12.2 原文恢复边界

- 常规恢复 `restore` 只接受显式的本地外部输入 `--texts-dir DIR`（所有者保管的文本文件），并且必须带 `--authorized-local-use`。它不读 git 历史，不联网，还原后逐字节核对 sha256。
- `restore --from-git` 已移除；传入时 argparse 报错，并提示改用归档操作。
- 历史读取改为单独受控的归档操作 `archive-extract`：
  - 必须带 `--authorized-local-use`，`--commit` 必须是登记表钉住的**完整**提交号（不接受缩写，也没有默认值），`--texts-dir` 必须显式给出；
  - 环境中有 `CI` 或 `GITHUB_ACTIONS` 时拒绝运行，git 根本不会被调用（第六轮起按变量是否存在判断，取值为空也拒绝，见 §13）；
  - git 以 `-c protocol.allow=never` 运行，并设置 `GIT_NO_LAZY_FETCH=1`（第六轮加 `GIT_ALLOW_PROTOCOL=none`，见 §13）：只读本地对象库，部分克隆缺少的对象也不会被拉取；
  - 只写文本文件，不写原文件；写之前核对原文件哈希，并确认它能重新生成已提交的撤出版。
- 授权参数只记录“操作者确认获准本地使用”，**不等于**法律授权，也不使文本可再分发。
- 没有任何默认流程、CI、发布任务或测试调用这两个操作。测试检查了 workflow、Dockerfile、docker-compose、Makefile、shell 脚本和 pyproject。
- 合法输入下仍可逐字节还原：测试用临时 git 仓库和合成登记表，依次走 `archive-extract` → `restore`，结果与合成原文逐字节相同。

### 12.3 哈希守卫的能力边界

`test_no_tracked_file_holds_a_withheld_value` 只用哈希工作，仓库中不存任何文本：

- 能发现：撤出值**完整地**出现在 JSON/JSONL 的值、Python 字符串常量，或 Markdown（第五轮新增）的整行、列表项、引用、标题、表格单元格、行内代码、引号内片段中。
- 不能发现：撤出值嵌在更长的字符串或句子中间，或只出现其中一个片段。整值哈希找不到子串；要找子串必须有文本本身，即在获准的本地环境里，用 `corpus_exposure_scan.py` 对照授权文本运行。
- 合成回归测试 `test_hash_guard_scope_on_synthetic_text` 逐项断言上面两类情形，并验证文本扫描能找出嵌入的副本。
- 自动扫描不能代替人工审核。本轮没有扩展成不设边界的全仓库扫描，P3 人工隐私审查和 P2 法律审核仍是正式发布的前置条件（§11.5）。

### 12.4 测试

- `backend/tests/unit/test_withheld_text.py` 新增或改写 6 个测试：恢复入口全部需要显式参数；归档操作在 CI 中、遇到错误提交时都拒绝，且不调用 git；合成数据的归档到还原逐字节一致；自动化文件中没有恢复调用；`import-legacy` 拒绝撤出版、接受合成原文、元数据读取不受影响；本地评测拒绝占位符答案。另加守卫的 Markdown 支持和边界测试。
- 在旧代码上运行，其中 5 个失败：缺陷本身，加上旧 CLI 中仍有 `--from-git`。

## 13. 第六轮：归档操作的 CI 禁止约束

### 13.1 问题（在旧 HEAD `560ff44` 上复现）

用临时 git 仓库和合成登记表复现：

| 情形 | 旧行为 |
|---|---|
| CLI，无 CI 变量 | 写出文本（合法路径） |
| CLI，`CI=true` / `CI=false` / `CI=0` | 拒绝 |
| CLI，`CI=""` 或 `GITHUB_ACTIONS=""` | **写出文本**：`os.environ.get(...)` 的真值判断把空字符串当作“不在 CI” |
| 直接调用 `archive_extract()`，`CI=true`，未授权 | **写出文本**：CI 检查和授权检查只在 `main()` 里 |
| 两个 artifact，第二个的 blob 不在本地 | 报错退出，但**第一个文本文件已写出** |

另外，`-c protocol.allow=never` 会被仓库或用户配置中的 `protocol.<name>.allow=always` 覆盖：在部分克隆里实测，只靠它会发生 lazy fetch。旧代码同时设置了 `GIT_NO_LAZY_FETCH=1`，本机 git 2.43 实测会遵守，所以这一点不构成实际绕过，本轮作为纵深防御加固。

### 13.2 不变量

受控归档的必要条件集中在一个可复用的 guard：`app.benchmark.withheld.require_archive_extract_allowed`。真正执行归档的 `archive_extract()` 在**函数入口**调用它，CLI 也走同一个函数，因此 CLI 和直接的 Python 调用受同样的约束。检查顺序如下，全部在调用 git、读取原文、创建输出之前完成：

1. 操作者授权：只有显式的 `True` 才算，字符串 `"yes"`、`1` 等真值都不行；
2. 不在 CI 或发布自动化中：只要存在 `CI` 或 `GITHUB_ACTIONS` 变量就拒绝，不看取值（`""`、`false`、`0` 同样拒绝）；`archive_extract()` 不接受替代环境参数，始终检查进程环境；
3. 至少选中一个登记的 artifact；
4. `commit` 是完整提交号（40 或 64 位十六进制），并且等于每个选中 artifact 登记的 `original_commit`。

执行阶段：

- git 只读本地对象库：`-c protocol.allow=never`，加上环境变量 `GIT_NO_LAZY_FETCH=1`、`GIT_ALLOW_PROTOCOL=none`、`GIT_TERMINAL_PROMPT=0`。`GIT_ALLOW_PROTOCOL` 优先于 git 配置，不会被 `protocol.<name>.allow` 重新放开；
- 先读取并核对所有 artifact（blob 存在、原文 sha256、能重新生成已提交的撤出版），全部通过后才写文本文件。任一项被拒绝，都不会留下输出；
- `restore()` 函数入口同样检查显式授权；CLI 行为不变（仍然只接受显式的 `--texts-dir`）。

`import-legacy` 拒绝撤出版、常规 `restore`、哈希守卫等其他机制没有改动。

### 13.3 测试

`backend/tests/unit/test_withheld_archive_guard.py`，31 个用例，只用合成文本和临时 git 仓库：

- 无 CI 变量时，合法的合成归档在 CLI 和直接调用下都成功，再 `restore` 能逐字节还原；
- `CI`、`GITHUB_ACTIONS` 分别取 `true`、`1`、`""`、`false`、`0`、`no`：CLI 和直接调用都拒绝，git 未被调用，原文未被读取，输出目录未创建；
- 直接调用未授权（`False`、`None`、`"yes"`、`1`、`"True"`）：拒绝；`restore()` 同样拒绝；
- 非登记 commit（空串、`HEAD`、缩写、其他完整提交号、大写、`None`）：拒绝，git 未被调用；
- 选中集合为空：拒绝；
- 缺失本地 blob：第一个 artifact 可读、第二个缺失时，CLI 和直接调用都报错，不留任何输出；
- git 调用参数和环境变量中带有上述本地只读设置；
- 真实的 blobless 部分克隆，且克隆自身配置了 `protocol.file.allow=always`：归档读取失败，对象数不变（没有 fetch），没有输出；
- guard 先检查授权，再检查环境。

在 `CI=true GITHUB_ACTIONS=true` 环境下运行，这组测试与原有的 withheld 测试同样全部通过（合法路径的测试会先移除这两个变量）。

### 13.4 独立审查后的补充（第六轮内）

独立审查子 Agent 又找到三条直接路径，可以绕开“未发布文本只在本地、经显式授权、只读本地对象库”这一不变量。本轮一并修复：

| 发现 | 旧行为（`79ce8e9`） | 修复 |
|---|---|---|
| `corpus_exposure_scan.py` 读历史 blob 时没有本地只读设置 | 在 blobless 部分克隆中扫描时，会从 promisor 远端补取缺失的 blob（复现：扫描返回 0，对象数增加） | 所有 git 调用改用与 `GIT_LOCAL_ONLY_ENV`/`GIT_LOCAL_ONLY_CONFIG` 相同的设置，并由测试保持两者一致。缺失 blob 时扫描报错退出（返回 2），不补取，也不写报告。扫描本身只输出位置、长度和哈希，不输出原文 |
| `withhold --write-texts` 无需授权 | 本地原文存在时，直接写出文本文件 | CLI 新增 `--authorized-local-use`。`withhold()` 在 `--write-texts` 时先调用 `require_authorized_local_use`（只认显式 `True`），然后才读写。只重新生成已提交的撤出版不需要授权 |
| 直接调用 `archive_extract` 可传入自造 artifact | 自造条目只要钉在登记的 commit 上，就能读取同一提交里的其他文件 | guard 新增 `registered` 参数：每个选中的 artifact 必须与已提交登记表中的条目逐字段相等。`archive_extract` 总是自己从 `REGISTRY` 读取登记表，不能由调用方替换 |

guard 的检查顺序变为：授权 → 自动化环境 → 选中集合非空且全部属于登记表 → 完整登记 commit。

验证：测试文件增至 38 个用例。新增和修改的 8 个用例在 `79ce8e9` 上全部失败，修复后全部通过。在 `CI=true GITHUB_ACTIONS=true` 下运行，这组测试与原有 withheld 测试同样全部通过。

## 14. 第七轮：登记表信任锚

### 14.1 问题（在旧 HEAD `adccc65` 上复现）

第六轮要求 `archive_extract` 只接受登记表中的 artifact，但这份登记表就是工作树里的 `data/evaluation/v2/legacy_phase_j/withheld.json`。谁能修改这个文件，谁就能决定可以读取哪份原文。复现脚本用临时 git 仓库和合成文本：在工作树登记表里加一条未经审查的条目 `secret`，让它指向同一提交里的另一个合成文件，然后带授权运行 `archive-extract --only secret`。旧代码返回 0，并写出 `secret.texts.jsonl`。修复后返回 2，报错“the working-tree registry … differs from the trusted registry”，不读取原文，也不写出任何文件。

### 14.2 契约

- **信任锚**：`app.benchmark.withheld.TRUSTED_REGISTRY` 是代码中固定的 `RegistryAnchor`。它记录登记表路径、完整提交号、该提交中登记表的 git blob id，以及内容的 SHA-256。锚只能通过经审查的代码改动更新。调用方没有任何参数、CLI 选项或环境变量可以另指版本：`archive_extract` 的签名不变，`trusted_registry()` 不接受参数。
- **读取与核对**：`trusted_registry()` 只读本地对象库，使用与归档读取相同的本地只读 git 设置。依次核对：
  1. `rev-parse {commit}:{path}` 等于锚定的 blob id；
  2. `cat-file blob` 读出的内容重新计算后，blob id 和 SHA-256 都与锚一致；
  3. 解析为登记条目；
  4. 工作树中的登记表必须与受信内容逐字节相同。
  不是简单比较工作树与当前 HEAD，所以把未经审查的条目提交到新的 commit 也无法通过。
- **拒绝条件**：工作树登记表被修改、新增了条目（无论是否提交）、被删除或被替换时一律拒绝。错误信息指向本节的更新流程。锚定的 commit 或 blob 不在本地（浅克隆、部分克隆、历史被改写）时同样拒绝，不进行任何 fetch。
- **检查顺序**：guard 依次检查授权 → 自动化环境 → 选中集合非空 → 完整提交号格式 → 读取受信登记表 → 每个选中 artifact 必须逐字段等于受信条目 → commit 必须等于登记的 `original_commit`。全部检查都在读取任何原文、创建任何输出之前完成。CLI 先按工作树登记表筛选 `--only`，再调用同一个 `archive_extract`，所以两条入口受同一个检查约束。
- **保留不变**：第五、六轮的显式授权、CI 禁止、git 本地只读、缺失 blob 时报错且不留输出、只接受外部恢复输入等约束都没有改动。本轮没有新增任何自动恢复行为。

### 14.3 受信登记表的更新流程

1. 在一个普通的 PR 中修改登记表，并提交审查；
2. 审查通过、提交合入后，在**另一个**经审查的代码改动中，把 `TRUSTED_REGISTRY` 的 `commit`、`blob`、`sha256` 更新为该提交中登记表的值。可以用以下命令获取：`git rev-parse <commit>:data/evaluation/v2/legacy_phase_j/withheld.json` 和 `git show <commit>:data/evaluation/v2/legacy_phase_j/withheld.json | sha256sum`；
3. 在锚更新合入之前，`archive-extract` 会一直拒绝运行。这是预期行为。

测试 `test_the_committed_registry_is_the_anchored_one` 会检查当前锚与仓库中的登记表一致。如果只改了登记表、没有更新锚，或者反过来，CI 会失败。

### 14.4 威胁模型与能力边界

这个机制防止的情形是：正常使用的工具（CLI 和库函数）因为数据登记表被篡改（工作树中修改、追加未批准条目，或在别的提交里替换）而去读取未经批准的原文。它依赖的前提是：执行检查的程序本身是可信的，代码中的锚经过了审查。

它**不能**保证以下情形：

- 能运行任意 Python 代码的人可以直接调用 git、修改模块属性（例如替换 `TRUSTED_REGISTRY`），或改写检查程序本身；
- 被篡改的工具代码本身。

这两类问题需要靠代码审查、分支保护和访问控制解决，不在本机制的范围之内。测试中通过替换锚来构造临时仓库，正是第一种情形的一个示例。

### 14.5 测试

新增 `backend/tests/unit/test_withheld_trusted_registry.py`（18 个用例），只用合成文本和临时 git 仓库：

- 合法的受信登记表：CLI 和直接调用都成功；
- 工作树登记表中的 `original_path`、`original_sha256`、`original_commit`、`texts_path`、`withheld_path` 分别被改动；
- 未提交的新条目；
- 在后续提交中加入的未批准条目；
- 工作树登记表被删除；
- 合法与伪造的 artifact 混合，两种顺序；
- 锚的 blob、commit、sha256、path 分别失配；
- 锚指向不含登记表的提交；
- `git_blob_id` 与 `git hash-object` 一致；
- 调用方不能另指版本：检查函数签名和 CLI 选项；
- 真实锚与已提交的登记表一致。

拒绝类用例都同时检查两点：没有读取任何原文（git 参数和文件读取被监视），输出目录没有被创建。

`test_withheld_archive_guard.py` 改为先提交合成登记表并钉住锚。透传检查现在包含读取受信登记表的两次本地 git 调用。部分克隆、缺失 blob 等原有用例保持不变。

在 `adccc65` 上，新测试文件在导入阶段就会失败，因为 `RegistryAnchor` 和 `trusted_registry_entries` 都不存在。行为上的差异由 §14.1 的复现脚本给出。在 `CI=true GITHUB_ACTIONS=true` 下运行，这组测试与原有的 withheld 测试同样全部通过。

### 14.6 独立审查后的补充（第七轮内）

独立审查子 Agent 针对本节契约找到以下问题，本轮一并修复：

| 发现 | 旧行为（`1f33900`） | 修复 |
|---|---|---|
| `refs/replace` 和继承的 `GIT_DIR`、`GIT_OBJECT_DIRECTORY` 等变量仍然生效 | 钉住的 commit 可以被替换对象或另一个对象库顶替。内容哈希仍会核对，所以不会读到被改动的登记表，但“从本仓库本地对象库读取钉住版本”并不严格成立 | `GIT_LOCAL_ONLY_ENV` 增加 `GIT_NO_REPLACE_OBJECTS=1`。新增 `git_local_env()`：先去掉所有继承的 `GIT_*` 变量，再加入本地只读设置。归档和暴露扫描的 git 调用都改用这套环境 |
| 工作树登记表是指向别处的符号链接 | 只要字节相同就会被接受 | 符号链接一律拒绝 |
| 原文不是 UTF-8 | 抛出 `UnicodeDecodeError`，CLI 打印 traceback | 改为抛出 `WithheldTextError`，退出码 2，不留下任何输出 |
| `withhold`、`restore`、`verify` 读取工作树登记表时不做结构检查 | 登记项可以把路径写成 `../`，可以把 `withheld_sha256` 留空以跳过核对，也可以令 `fields=[]`，使 `withhold` 生成与原文逐字相同的“撤出版” | `load_registry` 统一做结构检查：路径必须是普通的仓库相对路径（不能是绝对路径，不能含 `..`、`.` 或反斜杠），三个路径互不相同；两个 sha256 必须完整；至少撤出一个字段和一个值。CLI 读取登记表这一步移入错误处理，结构错误时退出码为 2 |

`withhold`、`restore`、`verify` 处理的是所有者在本地提供的输入，按设计不绑定信任锚：新增登记项时，必须先运行 `withhold` 才能得到待审查的登记表。上面的结构检查保证这三个命令不会读写仓库之外的位置，也不会把原文原样写进撤出版。

新增用例：

- 替换对象和 `GIT_*` 变量不改变读取结果；
- 符号链接形式的登记表被拒绝；
- 非 UTF-8 原文报错而不是打印 traceback；
- 9 类结构不安全的登记项：`withhold` 和 `verify` 都拒绝，并且不新增任何文件。

# 数据治理与发布边界（Data Governance）

> 状态：**方案 + 已实现的工具，待项目所有者授权**。本文档随数据治理 PR（分支 `claude/charming-goodall-0yhiuo-data-governance`，基线 master `e3bac84`）提交。PR 是草稿，未合并；没有改写 git 历史，没有 force push，没有直接修改 master。
>
> 本文不是法律意见，也不替代法律审核。文中“无法确认再分发依据”只表示仓库里没有任何授权记录或审核结论。

## 0. 结论摘要

1. **原文的主要曝光在 master 上**：`data/evaluation/phase_j_draft.json` 与 `data/evaluation/v2/legacy_phase_j/items.jsonl` 各含 90 段政府网页摘录（91 篇文档首切块，约 1.76 万字），其中 3 段含以职务身份出现的个人姓名（2 人）。`phase_j_draft.json` 自 2026-08-13（提交 `eb356a0`）起就在公开仓库中。四个研究分支都继承了这两个文件。
2. **四个研究 PR 自己新增的原文**：
   - PR #6 的 `build_candidate_items.py` 带 71 处引文字面量（去重 57 段）。**本轮已改为“偏移 + 哈希”锚点**，构建结果逐字节不变（PR #6 提交 `e324098`、`635eaf3`）。
   - 其余都是短片段和元数据：文件名称、文号、发文机关、日期，最长连续重合 57 字。分级与建议见 §4。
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
| T2 | 改写自真实语料的短句（测试夹具、文档举例），最长几十字 | 改为纯合成文本（换掉句式与套语，而不只是换名称）；做不到时明确标注“改写自真实语料” |
| T3 | 书目元数据与简短答案键：文件名称、文号、发文机关、日期、地区列表；最长不超过 41 字 | 暂时保留。它们是评测标签或结构化结果本身。是否需要处理，由法律审核决定 |
| — | 个人姓名（无研究用途） | 任何公开产物都不得包含；见 §6 |

## 5. 各 PR 的处理

### 5.1 PR #6（Benchmark V2）：已处理

- `build_candidate_items.py` 中的 71 处引文改为锚点 `Q(文档前缀, start, end, 引文 sha256)`。构建时从外部语料切出引文并核对哈希；1.0.0、1.1.0 的 items 与 corrections 逐字节相同（`cce39fd5…`、`ff9f4454…`、`12cd139b…`）。
- 读取 master 历史文件时只钉住“题号 → 文档 → chunk”映射（`5c724c67…`），撤出版的映射不变。
- 依赖历史文件的测试在文件缺失时跳过，所以与本 PR 的合并顺序互不影响。
- 新增测试 6 个，全量 1042 passed。
- 研究文档新增 §10，并更正“具名人员 1 篇”为 2 篇。
- 剩余的 909 字是答案要点（T3）。

### 5.2 PR #7（断言核验）：无需处理

只继承了 master 的两个 T1 文件；本 PR 自己没有新增语料原文。

### 5.3 PR #8（自适应检索）：无需处理（T3）

结果文件里只有被检索文档的名称，没有正文。

### 5.4 PR #9（政策智能）：建议一个小的后续提交（未推送，PR 冻结等待 Codex 复核）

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
| `scripts/governance/withheld_text.py` | `restore`（从 git 历史或本地文本文件）、`withhold`、`verify` |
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

还原的两种来源：
- `restore --from-git`：从 `e3bac84` 读原文件，需要完整克隆；
- `restore`：从本地文本文件读，由 `--write-texts` 生成，放在 gitignore 的 `data/external/withheld/` 下。

**建议所有者现在就执行一次 `restore --from-git --write-texts`，并把 `data/external/withheld/` 私下存档**：一旦将来清理历史，`--from-git` 就不再可用。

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
| H6 | 测试和文档中改写自真实语料的短句 | `e58afde` 起（PR #9） | 2026-12-11 | 低：短句，名称已替换 | 换成合成文本（§5.4），不需要清理历史 |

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

1. 是否授权合并本 PR（master 撤出 T1 文本）。
2. 是否请法务审核语料的再分发依据，以及 T3 元数据和答案键是否可以保留。
3. 是否同意 PR #9 的小提交（§5.4）：在 Codex 复核前做，或在复核后做。
4. 法律审核之前是否维持“不清理历史”（§8 建议 1）。
5. 是否安排对 91 篇摘录做人工隐私审查（当前只有自动扫描和启发式检查）。

## 10. 复现

```bash
# 清点（参照文本与姓名清单都是本地文件，不提交）
python scripts/governance/corpus_exposure_scan.py \
    --reference candidate_corpus_1.0.0_documents.jsonl --reference phase_j_draft.json \
    --names names.local.txt --ref origin/master --patterns --history --out exposure.json
```

```bash
# 还原并校验 master 的历史评测文件
PYTHONPATH=backend python scripts/governance/withheld_text.py restore --from-git --write-texts
```

```bash
PYTHONPATH=backend python scripts/governance/withheld_text.py verify
```

# 混合 PDF 缺页与错页引用的隔离重放

Codex 从主干 `9076cb0316900c93a91ebe8edbba399a6cb901e7` 制作。请 Claude 独立复测 [#49](https://github.com/flaggielover/ODIRAG/pull/49) 和 [#64](https://github.com/flaggielover/ODIRAG/pull/64)。仅新增此说明、`backend/tests/integration/replay_ocr_pages.py` 和 `backend/tests/unit/replay_ocr_comparator.py`。本分支专供重放，保留未通过的断言，不合入主干。实验依赖 #55、#60 和本地测试环境，比较器检查另依赖 #64。没有变更页级契约、解析器、证据门、现有测试或线上配置。

## 重放方法

使用仓库锁定的 Python 3.12 开发环境、干净配置和 SQLite。先检出这个实验提交，在它的根目录执行以下命令。两棵临时工作树均从实验提交创建，避免相互干扰。确认两个目标提交已在本地可用。只在受控目录保存测试日志。

```bash
unset ODIRAG_TEST_POSTGRES_URL
lab=$(mktemp -d)
git worktree add --detach "$lab/with49" HEAD
git worktree add --detach "$lab/with64" HEAD
git -C "$lab/with49" merge --no-edit 73b846bb97f094debff7b030c648fc6a670cc4c3
git -C "$lab/with64" merge --no-edit 19f6737248bcbeb7d86360ce3564f2c0c9b4c8cd

replay_pages() {
    (cd "$1/backend" && python -m pytest -q -s tests/integration/replay_ocr_pages.py \
        --tb=short --show-capture=no) > "$2" 2>&1
    result=$?
    grep -E '^(PAGE |FAILED |[0-9]+ (passed|failed))' "$2"
    return "$result"
}
replay_pages "$PWD" "$lab/baseline.log" || printf 'baseline pytest exit %s\n' "$?"
replay_pages "$lab/with49" "$lab/with49.log" || printf 'with49 pytest exit %s\n' "$?"
(cd "$lab/with49/backend" && python -m pytest -q \
    tests/integration/test_mixed_pdf_indexing.py tests/integration/test_signed_pdf.py \
    tests/unit/test_mixed_pdf.py tests/unit/test_pdf_decoration.py)
(cd "$lab/with64/backend" && python -m pytest -q \
    tests/unit/test_ocr_page_contract.py tests/unit/replay_ocr_comparator.py)
```

主干与 #49 对照命令目前应分别返回 pytest 退出码 1。退出码 2 或更高、缺失记录、用例未收集均需另查。实验文件需显式调用，不属于默认 CI 发现的套件。没有对失败做 xfail 标记。保留现有 #49 和 #64 测试。未使用付费服务、GPU、真实 OCR 或私有资料。

## 验证边界

PyMuPDF 在测试临时目录构造带文字层的原生页、独立的整页栅格图和含文字层及下方图像的页面。先重新打开原件，核验物理页数、文字层和图像位置所在页。合成提供方只接收文件与接口约定的参数，按场景返回指定页槽。再通过解析服务、重建索引接口、检索调试接口和普通问答接口核查。逐字依据由生成 PDF 前就确定的逐页标签提供，与提供方的返回数组分离。这种标签只适用于受控合成输入，不能外推真实识别准确率。

每行 PAGE 依次打印场景、提供方调用次数、解析和识别状态、保存页数、实际分块页号、两路检索页号、是否拒答、所有引用页号、目标引文页号、与物理标签不符的引用页号。检索页号取自单独的 search/debug 请求，不能当作 chat 的内部追踪。引用顺序可能变化。重建前旧问答必须拒答。重建后按三组断言分别判断。

1. isolate 组要求缺页、页文矛盾或定位错误时整件隔离，不得有附件分块、双路附件命中、回答或引用。
2. test_all_citations_bound 组按物理页核对每条引文，要求原件的正确文字全部进入对应分块，目标文字从正确页面引用，并允许普通问答附带其他已绑定的页。
3. sole 组保留最早的单引用假设，要求普通问答仅引目标页。普通问答本身允许多条引用。单独因额外正确引文而失败不能认定错页，也不能当作已实现了试验性的指定页摘录。

## 本地结果和留存

`9076cb0` 与 #49 合并的代码树为 `41745eba65b96db3a5c4cfaff91f2cf0c2b79d37`，与 #64 单独合并的树为 `233b6cd36de814ef03c3fa5ccdd256a8175cae61`。这些树号均在加入本实验测试和说明之前记录。验证命令只运行上述指定模块。

| 检查 | 主干 | 主干加 #49 |
| --- | --- | --- |
| 20 个应整件隔离的场景 | 5 通过，15 仍可答 | 12 通过，8 仍可答 |
| 7 个逐条引用绑定正对照 | 6 通过，密集正文夹扫描页漏检 | 7 通过 |
| 同一组正例的单引用强假设 | 7 失败 | 7 失败 |
| 34 项合计，含重复验证 | 11 通过，23 失败 | 19 通过，15 失败 |

新增实验前在主干复测少一槽、多一槽、无槽但有全文、页槽与全文不符，4 项均失败。首版回放包含 19 项，主干 5 通过、14 失败，合入 #49 的临时树 8 通过、11 失败。随后加入逐条引文核对和其他样式，28 项在两树分别为 10 通过、18 失败和 16 通过、12 失败。最终补入与 #64 无效类相同的三页布局，结果如表。保留这些阶段的数据与全部初始断言，不能将各版数量累加。

- 少槽、多槽及无槽但有全文时，#49 的数量检查使解析失败，未产生分块或引用。显式 partial 和首、中、末空槽已在两树正确隔离。不同位置允许相同原文，合法重复页的逐条绑定对照通过。
- #49 仍有 8 个应隔离场景可答。disagree、mixed-disagree 为全文与分槽结果矛盾。swapped、shifted 把第 2 页上的目标标到第 1 页，mixed-swapped 将原生第 1 页目标标到扫描第 2 页。duplicate 令同一目标同时引到两个页号。nonempty-replacement 的目标页虽正确，另一页替换文本也成为引文。dense-overlay 中原生文字足够多，页面另有含正文的栅格图却未触发提供方。
- #49 的四份原有测试在联合树 97 项通过。上述 8 项仍需独立整改。底层提供方是否实际产出这些异常需另测。不得通过只比较数量、只警告可见缺页或放宽 OCR 门槛解决。
- #64 比较器原有 21 项和新增 13 项控制均通过。向无效案例报告“完整且可引”及替换实际引用页号均可检出。保持声明页号不变、替换未传入的引文文本时，两种输入均可通过比较器。这里用预期记录回环验证工具边界，未向比较器冒充提交真实观察结果。必须在投影六字段前独立核实每个槽的原件、任务、页号与引文。

Claude 待对精确提交交叉复验。拟议页状态、指定页摘录和完整性警示均未接入运行时。仍缺独立契约确认、真实授权样本和正式质量、资源、双库与回滚证据，不能据此放行 #49 或 AC-OCR。

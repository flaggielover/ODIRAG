# 页级证据决策的离线比对

[契约 v1](WP_OCR_PAGE_CONTRACT.md) 及其 67 个合成场景在 `c310fec` 冻结。工具只读独立的候选观察记录，校验矩阵摘要及按原页号记录的六项结果。不依赖数据库、OCR 引擎或在线服务。

在仓库根目录运行下列命令。

```bash
python scripts/eval/ocr_page_contract.py /path/to/private/observations.jsonl
(cd backend && python -m pytest -q tests/unit/test_ocr_page_contract.py)
```

后续隔离实验应由独立审查人固定候选 HEAD、工具和资料版本，按场景构造 PDF 和查询。向候选仅传递场景输入，观察者分别读取解析清单、实际决策、引用页及用户可见警示页。对每个 id 只出一条 UTF-8 JSON 记录，不含用户输入、文件名、原文、引用文本等额外字段。每行含行尾最多 4096 字节。例如，故意漏报第 3 页警示的错误记录如下。

```json
{"id":"stamp-alpha-png","status":"partial","readable":[1,2],"missing":[3],"decision":"excerpt","cited":[1],"notice":[]}
```

退出码 1 报告不符的场景与字段，遗漏的场景标为 absent。退出码 2 表示读取、摘要或格式错误，包括重复场景、重复键、未知场景、非整数页码。只输出矩阵中已知的标识与字段名。退出码 0 仅表明观察记录与冻结矩阵相符，工具无法独立鉴别记录来源。必须另行核对原件、页面分类、绑定、警示原文与真实答复，保留受控证据和首跑失败。

单测使用预期记录回环验证比对器，并注入错误与畸形输入。当前没有运行真实 PDF 候选或授权人工样本，不构成 #49、AC-OCR 或 Staging 验收结论。

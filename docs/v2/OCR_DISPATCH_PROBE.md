# 混合 PDF 两代任务的故障注入

Codex 负责观察程序，Claude 独立复核。本分支为一次性实验，不合入主干，不改 #49、#62、#75 的运行时或 #64 拟议契约。临时合并的输入为 62b80b1、73b846b、b3cdbbc、89e102e，树 62e5d9512f9f16f002ab7ab6b2c70929391fb3f8。旧版任务回放原样保留。环境为锁定后端开发依赖、SQLite、PyMuPDF、模拟 OCR 和本地 ASGI，不调用真实识别或模型。

在 backend 目录逐项运行，保留退出码。脚本名称不由 pytest 默认发现。下列命令包含预期会失败的观测，禁止作为通过证据。

```bash
python -m pytest -q -s tests/integration/replay_receipt.py --show-capture=no --tb=short
for mode in plain dispatch witness
do
  PAGE_OBSERVER="$mode" python -m pytest -q -s tests/integration/replay_isolation.py --show-capture=no --tb=short
  echo "$mode $?"
done
```

第一代解析索引成功。第二代移动、删除或保留目标，再注入异常。记录解析状态、重建前拒答、重建后块数、重建后拒答和错页。两个正例包括同字同图的重复物理页。遇到异常必须在重建前后均拒绝，不可留下索引块，随后新任务可恢复当前页或维持删除。

|观测层|通过|失败|含义|
|---|---:|---:|---|
|旧双任务回放|2|4|保持原失败|
|plain|2|11|当前返回值没有派工记录，部分注入只改变外部记录，不代表真实错误率|
|dispatch|11|2|假设有独立保存的派工和工作端返回值，能拦截九种不一致|
|witness|13|0|额外比对合成原文标签才拦截两种工作端内部错误|

只核对原件、附件代次、任务、物理页序、光栅和返回值，无法识别工作端按当前任务交付的错文或旧文。独立原文仅用于实验，实际服务不具备此条件。不得把标签带进运行时，不得据此放宽识别门或启用局部回答。请复核任务绑定、物理页引文和撤销恢复，再独立验证真实扫描件、关键字段和用户提示。#49、#64、AC-OCR 仍阻断。

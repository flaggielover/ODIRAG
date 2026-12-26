# RP-6 · 英国最低工资条例第 4 条修订回放

本试点只问在指定有效日和已录入修订范围内，第 4 条最后一次可见的替换文本是否写入 **£12.21**。它不判定具体个人的年龄、学徒身份、工资期或应得工资。本试点由 AI 依据公开原文编码，未做独立人工标注或盲评。

## 来源和取证

2026-12-26 核对 legislation.gov.uk 的三份制定时 XML。修订对象为 [The National Minimum Wage Regulations 2015](https://www.legislation.gov.uk/uksi/2015/621/regulation/4)。金额列对应各修订文件第 2(2) 款。Contains public sector information licensed under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).

|模拟批次|修订文件原文|第 1(2) 款施行日|旧金额 → 新金额|
|---|---|---|---|
|1|[SI 2024/432](https://www.legislation.gov.uk/uksi/2024/432/made/data.xml)|2024-04-01|£10.42 → £11.44|
|2|[SI 2025/401](https://www.legislation.gov.uk/uksi/2025/401/made/data.xml)|2025-04-01|£11.44 → £12.21|
|3|[SI 2026/357](https://www.legislation.gov.uk/uksi/2026/357/made/data.xml)|2026-04-01|£12.21 → £12.71|

[源清单和读取器](policy_pilot.py) 固定每份 XML 的 SHA-256。按 P2 的 id 依次取 regulation-1-2、regulation-1-3、regulation-2-1、regulation-2-2 的 P2para/Text，分别含施行日、地域、修订对象和替换指令。各段内直接拼接 itertext()，四段间用单个换行符。Evidence 的字符偏移和证明内摘要针对这一投影。官方 XML 原始字节另行校验。任一文件变动须复核，包括仅上游元数据发生变化的情况。

真实录入时间未知，按修订顺序模拟 1、2、3 三批。每批在相同规则槽上覆盖自各自施行日起的区间。观察窗统一截断于 2026-04-02 当日开始，不代表法定届满。只读取表内三项和明确的替换指令，complete 仅指这个封闭范围。模拟批次 2 对 2026-04-01 仍返回 £12.21 对应的支持，批次 3 改为反对。该差异用于检查迟到知识和旧快照，不能把早期不完整视图当成实际适用金额。

## 对照与结果

在仓库根目录使用 Python 3.12 和锁定的后端开发依赖，运行离线测试。

```bash
PYTHONPATH=backend python -m pytest -q research/bitemporal/test_policy_pilot.py
```

- `pilot()` 返回可直接按批追加的 Log，`queries()` 给出 7 个边界查询。四个截止批次含空视图。28 个组合逐项核对预设的修订编号、结论、来源和证书，全部相符。另测异地、范围不全和输入变动。
- 本分支的 [PolicyKnowledgeBase.status_as_of](../../backend/app/policy_intelligence/temporal.py) 仅比较各修订文件的施行状态。外部按知识批次给定相同的资料前缀，从第 1(2) 款编码 effective_on，不测试英文抽取。84 次文件状态检查覆盖未入库、尚未施行和已施行未载明终期。外部按本试点既定顺序选择已施行的最后一份并截断观察窗，28 次与批量解释器的可见修订编号相同。顺序和截断由适配层提供，不归为 ODIRAG 原生双时态裁决能力。记录顺序和修订顺序不一致时不能套用该选择法。
- 只有一条修订链，反复查询不产生独立样本。没有性能比较、开放世界正确性或原创性结论。

可选联网取证只请求上表的政府 HTTPS 端点。本轮三份整文摘要、十二段文字均核对通过。日常专测不联网。

```bash
PYTHONPATH=backend:research/bitemporal python - <<'PY'
import subprocess
from policy_pilot import SOURCES
for source in SOURCES:
    raw = subprocess.check_output(["curl", "--fail", "--silent", "--show-error", "--max-time", "30", source.url])
    source.check_source(raw)
    print(source.instrument, "OK")
PY
```

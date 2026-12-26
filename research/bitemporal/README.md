# 双时态政策证明与增量推理

[任务与门禁](https://github.com/flaggielover/ODIRAG/issues/69) · [先冻结的有限语义](CONTRACT.md) · [实现与先前工作审计](AUDIT.md)

问题是已有来源规则在有效日 v、知识批次 k 下，能否在出现迟到更正、局部撤销、反证或例外变化后，保持与全量回放完全一致的证明，并减少重算量。初步假设仅针对局部更新。没有原创性或性能结论。研究目录不被 app 导入，不改数据库、向量索引、问答路径、配置和发布流程。

## 联合原型

1. 从 [RP-4 算法与边界](INCREMENTAL.md) 进入 [Indexed](incremental.py)。查询面板固定，追加按录入批次处理，失效按有效日定位。原参考解释器不导入增量实现。
2. [独立核证](CERTIFICATE.md) 检查完整证明。[证据搜索](COST_SEARCH.md) 只缩减已核验证书的展示来源，保留反证和未决义务。
3. [首轮对照与原始记录](BENCHMARK.md) 同时报告重算、延迟、峰值与退化。另有[朴素维护](NAIVE.md)、[日期过滤](DATE_FILTER.md)、[计数与 288 个保守案例](CONTROLS.md)、[外部对照](EXTERNAL.md)和[三次工资修订](POLICY_PILOT.md)。仅限研究开发自测，仍需独立复核。
4. [等量写入与步骤复用消融](SCALING.md) 比较相同重算量下的完整证明、历史读取与开销。

## 本地复现

在仓库根目录、Python 3.12、backend/requirements-dev.lock 环境执行

```bash
PYTHONPATH=backend python research/bitemporal/replay.py
PYTHONPATH=backend python -m pytest -q research/bitemporal
```

模型文件复用 app.policy_intelligence.models.Evidence，以字符半开区间校验明文。Event.slot 是稳定政策、条款和规则键，recorded 与槽共同标识规则修订，version 标识输入文本版本。事件只绑定一个已选定片段，digest 是 UTF-8 片段摘要。PolicyRecord 的 subject 可能指被解读政策，不能当作原文 ID。当前用 AI 按公开原文显式编码的开发夹具，不从 PolicyFact 自动生成规范性规则。证据不齐时应明确 complete=False。调用者只能追加新批次，原始 Log 构造器用于可信批次集合的乱序加载，不提供持久化防篡改。为比较历史输出，调用方需保留权限、事实及范围的同版输入。

### RP-6 公开历史文本试点

[英国 Value Added Tax Act 1994 第 2(1) 条 2005-01-01 版](https://www.legislation.gov.uk/ukpga/1994/23/section/2/2005-01-01/data.xml)与[2020-01-01 版](https://www.legislation.gov.uk/ukpga/1994/23/section/2/2020-01-01/data.xml)。来源 legislation.gov.uk，Contains public sector information licensed under the [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/)。2026-12-26 核对 XML 中 P2[id=section-2-1] 下 P2para 第一个 Text 的 itertext() 连缀内容，保留空格和标点。原始 XML SHA-256 分别为 dc8e66f9afeec29180d7ca6eb75783916cc179b33be3ad91063c3fdcbf27b69e 和 71237161bd153f95ebfa3638b86ea2fb6d200e05636971c04159a0cd3b857417。上游元数据可变化，需另核片段。

只检查指定日的这一行是否写明 20%。两条只覆盖各自一天，实际录入时间未知，用模拟批次 1、2 分别登记。两版明确字面值为 17.5% 和 20%。不推断交易适用税率、完整历史或跨日生效时间。探查 2011-01-03 与 2011-01-04 的同一接口都看到 20%，不以该对照定位切换日。

|有效日|只知第一版|两版均已录入|
|---|---|---|
|2005-01-01|oppose|oppose|
|2020-01-01|unknown|support|

该公开文本开发对照由 AI 编码，未经独立人工标注。合成规则、公开开发数据、独立试标和独立封存集分层，后两层尚未执行。禁止读取 Phase 6 私卷、使用公开回归题声称独立性或调参后继续使用原测试集作独立报告。

### 算法和实验协议

批量参考实现扫描所有事件，按有效日和知识截止过滤，选出每槽最新允许记录，再从原始事实重新判定全部条件，按槽排序并聚合裁决。此过程不依赖历史缓存。时间 O(N + S log S + L log(L+1))，N 为事件数，S 为可见槽数，L 为所检查条件数，另加读取用户事实的成本。辅助空间 O(S+L+事实数)。预先验证日志与哈希另计。无递归，不把最新知识反填到旧证书。

初轮测试包含独立列举的 64 个双槽符号和优先级组合、27 种联合条件、6 种输入排列、半开区间边界、跨区变更、替代证明存活、撤销、退回旧知识和证据位置错误。测试数不等于独立样本数。输出保留被阻止与未决步骤。核证器从可信账本自行检查全部正反步骤与条件，未获得独立人员验收。

RP-4 的变更范围按显式区间写入确定。区间缩短需要把不再适用的旧范围显式撤销。日期分区索引也覆盖没有旧依据的查询，避免漏掉新增反证。事实、权限或范围改变时重新建立面板。高扇出时可全量重算。若旧状态不可信，应从可信日志重放。

以下例子在固定的 2026-04-01 观察日上，检查英国修订文本是否写入 £12.21。录入第 3 批后查询旧批次，仍能核验当时的证明。不能据此计算个人应得工资。

```bash
PYTHONPATH=backend:research/bitemporal python - <<'END'
from certificate import verify
from incremental import Indexed
from policy_pilot import pilot, queries
from replay import export

panel = Indexed.replay(queries(), pilot())
for k in (2, 3, 2):
    proof = panel.proof(5, k)
    assert verify(export(proof), panel.log, queries()[5], k)
    print(proof.query.valid, k, proof.status, proof.steps[0].rule.version)
END
```

[对照实验](BENCHMARK.md) 按语义分组。全量、朴素和增量比较完整证明。ODIRAG 仅比施行状态，SQL 仅比选版，计数与 DRedMTL 仅比支持的关系投影。SAT-Graph 风格的层级检索尚未复现。若等语义强基线满足相同历史核证和成本要求，应缩小或撤销算法贡献主张。

G-R0 仍缺完整调研报告和部分原文复核。G-R1 有参考实现和两组公开试点，缺独立审查。G-R2 有开发差分、属性测试及历史回放记录，尚待交叉验证。G-R3 至 G-R5 均未通过。本目录不参与 2.0 构建或发布验收。

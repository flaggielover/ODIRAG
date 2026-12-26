# RP-0 · 双时态证明差距与可否证问题

取样日期 2026-12-26。基底 [d96a403](https://github.com/flaggielover/ODIRAG/tree/d96a40387010c9412c6543fad1ce134ff3f7ed90)。以下代码位置以 backend/app/ 为根。结论针对该版本，PR 单列。未取得 Perplexity 报告原件，以下按任务所列主题直接核源，不代表已复核报告的引用或完整性。

## 代码差距

|类别|对象与证据|决定|
|---|---|---|
|1 已实现且有限验收|policy_intelligence/identity.py:314,357、merge.py:48,151、temporal.py:339,439 及 docs/v2/PI2_SEMANTIC_REPORT.md 第五轮独立 PASS，059d7fc 合入 34c9e2f|沿用 PI-2 的身份、日期冲突和保守时效语义；该验收不含 WP-POL 在线增强|
|2 已实现待验|#53 f95bae2 的 temporal.py:306、commencement/network.py 和 test_policy_commencement_contract.py。前次 A 卷 120/128，公开回归不代替 B 卷。#67 14a539d 的 scripts/eval/claim_shadow_replay.py 与 runtime.py:338、rag/verification/shadow.py:20|保留跨通知和影子验证边界，未获正式独立结论，不启用。仅从最终上下文重建知识库已出现确定性错误，参见 #53 的裁剪对照|
|3 部分实现|policy_intelligence/models.py:36,52,114,200，extraction.py:83，fact_extraction/rules/relations.py:85,187，asof.py:48|Evidence 有字符偏移和原文，PolicyFact 有状态与依据，PolicyRelation 有修订、部分废止与生效信息，PolicyRecord 是抽取结果。已有 as-of 查询，未见用于双时间回放的不可变条款事件账本。模型层的部分废止提示不能直接当作对某一规则的撤销|
|3 部分实现|models/document.py:148、services/versioning.py:125、models/observability.py:144，迁移 0017_attachment_snapshot|有正文版本、摘要、变更字段、血缘和附件快照。外键可级联删除，唯一约束不等于不可篡改。文档 created_at、公布日、效力日期和知识可见批次不能混用|
|3 部分实现|rag/requirements.py:49,347,393、rag/evidence.py:270、rag/grounding.py:55、rag/verification/claim_verifier.py|已有主体、数值、答案完整性、来源约束与声明核验。还缺同一结论的联合前提、替代证明、例外缺口及被压制反证的版本化凭证|
|3 部分实现|retrieval/adaptive/controller.py:230,283、sufficiency.py 的 TermCoverageEstimator、#54 9ad42cb、#63 e26b290|已有固定及自适应策略、调用和时限。词项覆盖不能证明义务满足。#54 两侧同为 288/318，保留同预算对照和超时记录，暂停大规模 R3|
|4 确需新增|对照 temporal.py:160–339、models.py:200 和本目录 CONTRACT.md|区间覆盖、延迟知识、历史可见性、反证依赖、替代存活、证明差分与独立核证。首轮只做有限命题片段，不外推递归法律语义|
|5 无需重建|benchmark/splits.py:65、benchmark/checks.py:175、evaluation/risk_coverage.py、scripts/eval/independent_set.py:2055、scripts/eval/verifier_layers.py 中 SETS/EXPOSED|复用家族与近重复隔离、AURC 和严格读写。已暴露 heldout 不再独立。#66、#71 为工程评测工具，科研不读私卷。无需再写通用图库、拆分器或封存系统|
|6 潜在冲突|#48 ddc9c3f 的检索和 services/chat.py，#57 a780b42 的 rag/revision_conflict.py，#53 的模型及时间语义，#67 的验证器，#74 的双路探针|研究只通过只读 Evidence 输入，不改这些路径。磁盘一致不证明运行进程同代，正式适配须核实版本、出处、权限及每个工作进程的索引代次|

## 已核对的先前工作

正文核对限于下列问题相关段落。标注 arXiv 的条目只确认所读预印本，不能据此判定无正式出版。代码核查限阅读公开文件，尚未复现实验。

|工作与证据|已知能力与约束|对本项目的影响|
|---|---|---|
|Hudson de Martim，[SAT-Graph RAG](https://arxiv.org/abs/2505.00039) v5 与 [SAT-Graph API](https://arxiv.org/abs/2510.06002) v3，arXiv|巴西宪法案例区分 Work、Expression、组件版本、Action、时点查找和可审计遍历|条款版本复用与时态溯源已有先例。需要单独测迟到知识与例外证据变动，不把静态图检索称作创新|
|Governatori、Rotolo，[Computing Temporal Defeasible Logic](https://doi.org/10.1007/978-3-642-39617-5_13)，2013|仅核出版元数据，未取得完整正文，不能确认和本语义的等价关系|严格优先级与例外暂作受限输入，不宣称解决一般可废止推理|
|Wang、Cuenca Grau、Wałęga、Hu，[Practical Reasoning in DatalogMTL](https://doi.org/10.1017/S1471068424000164)，2024，出版摘要与 [MeTeoR](https://github.com/wdimmy/MeTeoR) 说明。Bienvenu 等 [IJCAI 2025](https://www.ijcai.org/proceedings/2025/0487.pdf) 正文|度量时间算子、物化与自动机。后者区分删除事实与调整区间等修复语义|本模型显式保留冲突，不等价于挑一个一致修复|
|Hu、Motik、Horrocks，[AAAI 2018](https://doi.org/10.1609/aaai.v32i1.11554) 摘要与[模块化物化](https://arxiv.org/abs/1811.02304)正文。Zhao、Chen、Wang、Hu，[AAAI 2026](https://doi.org/10.1609/aaai.v40i23.39025)、[DRedMTL 原文](https://arxiv.org/abs/2511.12169)和[源码](https://github.com/Horizon12275/DREDmtl-for-DatalogMTL/blob/main/code/DRED_mtl.py#L511)|删除后重推导、计数和反向查找已有研究。DRedMTL 针对有界区间及可能周期性表示，过删、重新推导、插入。基准含 LUBMt、iTemporal 和气象，预建表示加载后计时|不把脏区间或恢复替代证明单独视为创新。比较时分开计初始化和更新，另测例外、新反证以及历史证书|
|Green、Karvounarakis、Tannen，[Provenance Semirings](https://www.cs.ucdavis.edu/~green/papers/pods07.pdf)，PODS 2007；Palmirani 等编辑，[LegalRuleML 1.0](https://docs.oasis-open.org/legalruleml/legalruleml-core-spec/v1.0/os/legalruleml-core-spec-v1.0-os.html)，OASIS 2021 标准|正关系代数的替代与联合可按加法和乘法理解。标准有 OverrideStatement 和 TemporalCharacteristic|不将 AND/OR 证明或 XML 表达包装为自研推理；受压制反证、缺失和优先裁决需另定义|
|Li 等 [LexKairos](https://arxiv.org/abs/2608.09106)，Cymbler 等[法国税法版本评测](https://arxiv.org/abs/2608.09393)，Akarajaradwong 等 [NitiBench+](https://arxiv.org/abs/2611.03576)，arXiv|中国法条与案件时间结合、法国税法日期适用版本、泰国判决日与当前法条对照。法国评测有样本筛选限制|分别计文章身份、适用版本、数值和确定误答。引用同一条号不能证明引用了正确版本|
|Minghan Li 等，[S2G-RAG](https://aclanthology.org/2026.acl-long.1185/)，ACL 2026，[推理代码](https://github.com/nianaaa/S2G-RAG/blob/main/inference/inference_bm25.py)|充分性判断和 missing facts 构造下一轮检索，TriviaQA、HotpotQA、2Wiki。仓库说明发布的 LoRA 为重训版|缺口驱动检索已有强先例，先比固定预算再决定是否继续|
|Roh、Han 等，[HALT](https://arxiv.org/abs/2608.02009)，arXiv，[实现](https://github.com/Noverse0/HALT/blob/main/scripts/halt_selfask_agent.py)|依据各跳覆盖停止，区分预知和生成目标。脚本支持先保留轨迹再后验选择停止步。与 [HALT-RAG](https://arxiv.org/abs/2509.07475) 不同|单列实际节约和轨迹模拟，不混用 oracle 信息|
|Qiu、Han、Huang，[SURE-RAG](https://arxiv.org/abs/2605.03534)，[IEEE 2026 出版记录](https://doi.org/10.1109/PRAI70962.2026.11809116)|聚合覆盖、关系强度、不确定性和检索特征。受控 HotpotQA 与 HaluBench 的相对结果不同|域外适用性需另外验证，不能从合成得分推断政策正确率|
|Angelopoulos 等，[Conformal Risk Control](https://arxiv.org/abs/2208.02814) 定理 1，[Learn then Test](https://arxiv.org/abs/2110.01052) 与[实验说明](https://github.com/aangelopoulos/ltt)|前者使用交换性、单调、右连续和上界条件控制期望损失，后者按多重检验控制候选风险|条件错误率未必单调，不能直接套用前者。#73 是独立的有限网格统计对照，非原创主张|

待补齐报告原件、TDL 全文、更多论文的发表版本和官方代码复现。若等语义、同预算强基线已能达到相同证明可靠性与更新成本，优先交付回放基准及错误归因，不扩大算法主张。

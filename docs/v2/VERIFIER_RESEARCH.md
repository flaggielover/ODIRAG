# 答案校验器研究（Phase 1.5 任务 E）

> 状态：**研究与实验阶段**。不改变生产策略。生产校验器仍为 `lexical`；`lexical+rules-v0` 只在 shadow 中运行，默认关闭（DECISION_LOG DL-05）。
>
> 本文中所有模型许可证、参数量和显存数字都来自**本会话之前的知识**，没有在本会话中核对模型卡：模型托管站点（huggingface.co、hf-mirror.com、modelscope.cn）在本环境的网络策略下不可访问。选型前必须逐项核对。

## 1. 现有校验器在中文政策现象上的表现

- 运行代码版本：8a3a383
- 结果文件：`docs/v2/results/verifier_research_v1.json`
- 脚本：`scripts/eval/verifier_research.py`

### 1.1 数据

| 集合 | 用途 | 条目 | 说明 |
|---|---|---|---|
| `data/evaluation/v2/verifier_phenomena_dev_v1.jsonl` | **开发集**（本阶段新建） | 41 | 合成，单一作者；覆盖 14 类现象：数字、金额、中文数字、日期、期限、否定、双重否定、例外、主体/义务、条件、跨句、跨段、跨文档、无依据补充。标签分布：17 supported / 21 contradicted / 3 not_supported |
| `verifier_challenge_v0.jsonl` | **留出集**（Phase 1） | 60 | 只读，sha256 固定为 `fa8e3b04…a2`，本阶段没有用于调参，也没有修改 |

### 1.2 结果（假接受 = 接受了不被支持的答案；假拒绝 = 拒绝了被支持的答案）

| 集合 | 校验器 | 假接受 | 95% Wilson | 假拒绝 | 95% Wilson |
|---|---|---|---|---|---|
| 现象开发集 | lexical | 2/24 | 0.02–0.26 | 15/17 | 0.66–0.97 |
| 现象开发集 | lexical+rules-v0 | 1/24 | 0.01–0.20 | 15/17 | 0.66–0.97 |
| 留出 v0 | lexical | 12/40 | 0.18–0.45 | 15/20 | 0.53–0.89 |
| 留出 v0 | lexical+rules-v0 | 5/40 | 0.05–0.26 | 16/20 | 0.58–0.92 |

留出 v0 的结果与 Phase 1 完全一致，说明代码改动没有改变既有判定。

### 1.3 这组开发集实验的缺陷（如实记录为失败的实验设计）

24 条不被支持的答案中，有 **20 条**是被**查询覆盖门**（`citations_do_not_cover_query`）拒绝的，而不是被声明级检查识别出错误。被支持的 17 条中，也有 14 条因同一原因被拒。

原因在于开发集的问题用了口语表述（例如“能拿多少钱”），与证据用词不重合，于是 lexical 校验在比较声明之前就拒绝了。因此：

- 表中“假接受低”的主要原因是一律拒绝，不能说明声明级检查有效；
- 真正走到声明级检查的不被支持答案只有 4 条：2 条被识别，跨段定义违反（`cross_paragraph`）被两种校验器都接受，无依据补充被 lexical 接受、被 rules 拒绝；
- 下一版开发集（v2）应当让问题沿用证据的用词，以单独测试声明级能力；查询覆盖门另行用改写题评估。

### 1.4 按现象的观察（样本很小，只能用作定性观察）

| 现象 | lexical / rules 的表现 | 根因 |
|---|---|---|
| 数字、金额、中文数字、日期 | 被查询覆盖门拒绝，声明检查没有触达 | 开发集设计（§1.3） |
| 跨段定义违反 | 两者都**接受** | 按句检查找不到矛盾：“本办法所称 X 是指…”在另一段 |
| 无依据补充 | lexical 接受，rules 拒绝（`numeric_consistency`） | lexical 只看词重叠 |
| 留出集的忠实改写 | rules 在 3 条上误拒（Phase 1 记录） | 数字检查要求原样出现 |

结论：规则方法可以以很低的成本挡住数值篡改，但处理不了改写、跨段定义、否定和例外这类需要语义推理的现象。这正是 NLI 或 LLM 判定器要补的部分，但收益必须用实测证明（见 §4）。

## 2. 方法比较（基于设计分析；只有 lexical 和 rules 有实测）

| 方法 | 能处理的现象 | 处理不了的 | 延迟与成本 | 可解释性 | 本仓库状态 |
|---|---|---|---|---|---|
| lexical 词重叠 | 明显的无关回答 | 改写、否定、数值篡改（只要用词重叠） | <1 ms | 高 | 生产使用 |
| rules-v0 | 数值、金额、单位、日期一致性 | 改写、跨段、否定和例外的语义 | 中位 0.24 ms | 高 | 只在 shadow 中运行 |
| NLI（句对蕴含） | 改写、部分否定、部分数值 | 长前提截断、跨文档组合、中文法规的例外结构；数值比较能力不稳定 | 每个声明 × 前提一次前向，CPU 上约数十毫秒每对（估计） | 中（有蕴含概率） | 已有适配器，**未运行** |
| cross-encoder 相关性（例如 bge-reranker） | — | 训练目标是相关性，不是蕴含：会把“相关但矛盾”判为高分 | 低 | 低 | **不适合**作为校验器 |
| LLM 判定器 | 最宽：改写、条件、跨文档推理 | 自身也会幻觉；结果随提示词和模型版本漂移，需要固定版本并做校准 | 高（每题一次或多次生成） | 中（理由文本不保证可信） | 没有实现；需要付费或自托管的服务 |
| 混合（rules 一票否决 + NLI 或 LLM） | rules 负责数值，语义部分交给模型 | 叠加了两者的误拒 | 取决于模型 | 中 | `CompositeAnswerVerifier(NLIClaimVerifier(...))` 已经可以组合 |

## 3. 可离线部署的 NLI 与事实一致性模型调研（**未在本会话核对**）

参数量按公开架构估算；显存粗算为参数量 × 每参数字节数（fp16 为 2 字节，int4 约 0.5 字节），再加约 20% 的激活开销（batch=8，max_len=512）。

| 模型 | 类型 | 参数量（约） | fp16 显存 | CPU 可行性 | 许可证（待核对） | 中文 | 备注 |
|---|---|---|---|---|---|---|---|
| MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7 | 3 分类 NLI | 2.8 亿（大部分是嵌入层） | ~0.7 GB | 可行，每对约 50–150 ms | MIT（模型）；训练数据含 XNLI，许可为 CC BY-NC，商用需评估 | 支持 | 首选的低成本基线 |
| MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli | 3 分类 NLI | 1.1 亿 | ~0.3 GB | 可行，每对约 10–30 ms | MIT（待核对） | 支持 | 精度较低，可做快速版 |
| joeddav/xlm-roberta-large-xnli | 3 分类 NLI | 5.6 亿 | ~1.3 GB | 慢，每对约 0.3–1 s | MIT（待核对） | 支持 | |
| IDEA-CCNL/Erlangshen-Roberta-330M-NLI | 中文 NLI | 3.3 亿 | ~0.8 GB | 中等 | Apache-2.0（待核对） | 中文专训 | 需要核对它的 id2label 顺序 |
| AlignScore-large | 事实一致性 | 3.55 亿（RoBERTa-large） | ~0.9 GB | 中等 | MIT（待核对） | 以英文为主 | 中文效果未知 |
| MiniCheck-Flan-T5-Large | 事实核查 | 7.8 亿 | ~1.9 GB | 慢 | 待核对 | 以英文为主 | |
| Bespoke-MiniCheck-7B | 事实核查 | 70 亿 | ~17 GB（fp16），int4 约 5 GB | 不可行 | CC BY-NC 4.0（**非商用**） | 一般 | 许可证不适合生产 |
| Qwen2.5-7B-Instruct（作为 LLM 判定器） | 生成式 | 76 亿 | ~18 GB（fp16），int4 约 5–6 GB | 不可行 | Apache-2.0（待核对） | 强 | 需要 GPU；判定稳定性需要校准 |

本环境：4 vCPU、15 GB 内存，没有 GPU，没有安装 torch，模型站点不可访问。因此本阶段**没有运行任何模型**，§2 中模型方法的列都是设计分析，不是测量结果。

## 4. 已交付的实验接口（不接入生产）

`backend/app/rag/verification/nli.py`：

- `ClaimExtractor` 协议，以及 `SentenceClaimExtractor`（sentence-v1，去掉“根据检索到的官方文件：”这类引导语）；
- `build_premises`：句窗（默认 2 句）、整个 chunk、所有被引 chunk 拼接，分别覆盖跨句、跨段、跨文档；
- `NLIClaimVerifier`：
  - 某个前提蕴含该声明时判为 supported；
  - 有前提矛盾且没有前提蕴含时判为 contradicted；
  - 否则判为 not supported；
  - 答案中的所有声明都 supported 才接受；
- `label_indices`：兼容 3 分类和 2 分类模型的 id2label；
- `TransformersNLIBackend`：`local_files_only=True`，运行时不会下载模型。torch 和 transformers 不是后端依赖。

`scripts/eval/verifier_research.py`：输出每类现象的假接受和假拒绝率，附 Wilson 区间。模型无法运行时报告为“not run”，不会给出分数。

## 5. 建议的下一步实验（需要资源，见 BLOCKERS.md B-05）

1. 在有模型文件的机器上运行：

   ```bash
   python scripts/eval/verifier_research.py --nli-model /path/to/mdeberta-xnli --json out.json
   ```

   记录开发集与留出集的结果。留出集只能用来报告，不能据此调整阈值。
2. 先按 §1.3 修订开发集，得到 v2（问题沿用证据用词），并且**另立**一个新的留出集。
3. 只有在新留出集上，NLI 或混合方法的假接受率显著下降（cluster bootstrap 区间不跨 0），并且假拒绝率不上升时，才考虑在 shadow 中运行它，收集线上的配对证据。切换生产前还需要 DL-05 规定的人工复核。

## Phase 3 后续（ODIRAG 2.0 研发）

§1.3 的开发集缺陷已在 Phase 3 中处理：v2 开发集与新的留出集（`verifier_claims_*_v2.jsonl`）沿用证据用词，查询覆盖门控作为独立层按段落测量，声明层在不经过门控的情况下单独评估。声明级确定性校验器 `claims-rules-v1`、LLM 判定接口与混合策略、分层实验及留出集结果见 `docs/research/phase3/VERIFICATION_RESEARCH.md`。NLI 与 LLM 方法仍因缺少本地模型和已批准的端点而未运行。

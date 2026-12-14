# 历史敏感信息、数据授权与 OCR 准备（P04 / P05）

- 基线：master `8e633ae`，全部引用（`git rev-list --all`，203 个提交）。本审查只读：未改写历史、未上传语料、未调用或购买任何 OCR 服务。
- 本报告不复述任何凭证、主机地址或受限语料内容；发现项只给出文件、提交数量和类别。

## 1. 当前文件树中的凭证

| 检查 | 方法 | 结果 |
|---|---|---|
| 高置信度密钥特征 | `git grep` 匹配 OpenAI 风格 `sk-…`、GitHub `ghp_`/`github_pat_`、AWS `AKIA…`、私钥 PEM 头、Slack `xox?-`、Google `AIza…`、JWT 三段式 | 1 处命中：`backend/tests/unit/test_chat_trace_outcomes.py:149`，是测试故意构造的假密钥与假连接串，用于断言 trace 不泄露秘密。**不是真实凭证** |
| 被跟踪的环境/密钥文件 | 文件名匹配 `.env*`、`secret`、`credential`、`*.pem`、`*.key` | 只有 3 个 `.env.example` 与 `deploy/production/secrets/{.gitignore,README.md}`。示例文件中的密钥均为空值或 `REPLACE…` 占位符；根目录 `.env.example` 含开发默认值（数据库口令、管理员口令）。生产配置校验（`Settings.validate_security`）会拒绝 `change-me` 开头或短于 32 字符的 JWT 密钥、明文管理员口令；数据库口令的开发默认值只用于开发 Compose，生产使用 `deploy/production/secrets/` 中的文件 |
| 公网 IP | 提取全部 IPv4 并按 `ipaddress.is_global` 过滤 | 当前树有 4 个：依赖锁文件中的版本号误报、公共 DNS、文档示例地址、组播地址。**不含生产主机地址** |

结论：当前文件树未发现真实凭证，无需轮换。

## 2. 历史提交中的风险

| 发现 | 位置 | 类别 | 评估 |
|---|---|---|---|
| 高置信度密钥特征 | 全部 203 个提交 | 凭证 | 只有上述测试假密钥（出现在 158 个提交中）。**未发现真实凭证** |
| 生产主机公网 IPv4 | `PRODUCTION_READINESS_REPORT.md` 的 157 个历史版本、`PRODUCTION_PHASE_5_REPORT.md` 的 160 个历史版本（PR #13 `2d0da66` 脱敏之前） | 基础设施信息，非凭证 | 生产域名公开，DNS 解析即可得到该地址，单独暴露的增量风险低。PR #13 同时脱敏的 SSH 管理端口、部署目录、sudoers 路径等信息在历史版本中同样可见 |
| 工作站本地路径 | `docs/development/briefs/PHASE_1_EXECUTION_PLAN.md`（原根目录）仍含 Windows 仓库路径；`IMPLEMENTATION_STATUS.md` 已用占位符替换 | 环境信息 | 低风险；可在下一次修订时替换为占位符 |
| 受限语料文本 | 已由 `docs/governance/DATA_GOVERNANCE.md` §3、§8 清点；master 已撤出并提供本地还原工具 | 数据授权 | 历史清理"暂不改写"（所有者决定 2），触发条件见该文档 §8 |
| 生成产物进入镜像 | `backend/coverage.json` 曾随 `COPY backend` 进入后端镜像 | 信息暴露（源码路径、覆盖率） | 已在仓库治理 PR 中移除并加入 `.dockerignore` |

### 建议

1. **不改写历史。** 与所有者已有决定一致。若威胁模型要求隐藏主机信息，应从基础设施侧处理（更换 SSH 管理端口、确认仅密钥登录与来源 CIDR 限制、必要时更换主机地址），而不是只清理 Git 历史——历史已可能被克隆或缓存。
2. **把第 1 节的扫描固化为 CI 检查。** 建议在仓库卫生工作流中增加凭证特征扫描（只扫描新增内容），对测试中的假密钥使用显式允许列表。可直接使用 GitHub secret scanning（若仓库设置允许），或在工作流中运行固定版本的 gitleaks。
3. **公开报告继续使用"Public-copy note"占位符约定**（PR #13 已建立），新的生产报告在提交前按该约定脱敏。

## 3. 数据治理与授权（现有机制复核）

| 机制 | 现状 | 缺口 |
|---|---|---|
| 撤出与还原 | `scripts/governance/withheld_text.py`：公开版本只含哈希；本地还原需要显式声明已获授权；测试 `test_withheld_text.py`、`test_withheld_archive_guard.py` 守护 | 无 |
| 暴露扫描 | `scripts/governance/corpus_exposure_scan.py`：报告位置、长度、哈希，不输出文本 | 只检测与参照文本完全重叠的窗口；改写与翻译检测不到（文档已说明） |
| 正式数据发布前置条件 | `DATA_GOVERNANCE.md` §11.5：再分发许可、法律审核、人工隐私审查 | **法律审核与人工隐私审查仍待所有者安排**（§9）；在完成前，独立测试集的题目与证据也不得公开发布，只能公开承诺哈希（评测方案 §5） |
| 独立评测语料 | 尚无 | 截止日后新抓取的文档需逐份登记来源 URL、抓取时间、内容哈希与授权状态；授权状态未确认的文档只能用于私有评测 |

## 4. OCR 准备

### 4.1 现状

| 项 | 事实 |
|---|---|
| 接口 | `app/ocr/base.py` 定义 `OcrProvider` 协议与 `OcrResult`（文本、分页、状态、provider、版本、错误码） |
| 实现 | **无。**仓库中没有任何类实现该协议 |
| 注入点 | `ParsingService(…, ocr_provider=None)`；当前两个构造点 `scripts/process_attachments.py:85`、`app/services/data_quality.py:34` 都未传入 provider |
| 行为 | 需要 OCR 的附件被标记 `ocr_status=failed`、`error_code=OCR_PROVIDER_UNAVAILABLE`、不可重试；审计字段（`ocr_provider`、`ocr_version`、`ocr_page_count`、`ocr_text_length`、`ocr_latency_ms`）已在数据模型中 |
| 规模（2026-08-15 生产快照） | 123 个附件：60 已解析、8 失败（HTTP 404）、55 不支持（45 个不支持的文件类型 + 10 个旧格式，**不是**因缺少 OCR）；OCR 成功 0（`docs/reports/ATTACHMENT_OCR_REPORT.md`）。需要 OCR 的附件与扫描型正文的实际数量尚未统计，是 OCR-0 的第一项工作 |
| 图片附件 | 下载服务允许 `jpg/png/webp` 作为 OCR 类型（`attachment_download.py:197`） |

### 4.2 接入设计

```mermaid
flowchart LR
  A["附件下载（已有：SSRF 防护、大小与哈希校验）"] --> B["类型识别"]
  B -->|文本型 PDF / DOCX / XLSX| C["现有解析器"]
  B -->|扫描 PDF / 图片| D{"ODIRAG_OCR_PROVIDER"}
  D -->|disabled（默认）| E["OCR_PROVIDER_UNAVAILABLE（现状）"]
  D -->|local| F["LocalOcrProvider\n（进程外 worker）"]
  D -->|remote| G["RemoteOcrProvider\n（仅允许公开文档）"]
  F --> H["OcrResult + 置信度"]
  G --> H
  H --> I["审计字段 + 文本来源标记 extraction_method=ocr"]
  I --> J["分块与索引（OCR 文本带标记）"]
```

- **配置**：`ODIRAG_OCR_PROVIDER ∈ {disabled, local, remote}`（默认 disabled），`ODIRAG_OCR_LANGUAGES`（默认 `chi_sim+eng`）、`ODIRAG_OCR_MAX_PAGES`、`ODIRAG_OCR_TIMEOUT_S`、`ODIRAG_OCR_MIN_CONFIDENCE`。在 `runtime.py` 中构造 provider 并传给所有 `ParsingService` 构造点。
- **本地优先**：本地引擎在独立的 Celery 队列/worker 中运行，与 API 进程隔离（CPU 与内存占用、依赖体积）。候选：基于 ONNX 的 PaddleOCR 模型封装（中文识别较好、CPU 可运行）或 Tesseract（`chi_sim` 语言包，部署简单、中文质量较弱）。最终选型以 §4.4 的样例集结果为准，本文不预设结论。
- **远程 provider**：仅在项目负责人批准费用后启用；只允许发送数据分级为"公开"的文档；请求记录 provider、模型版本与费用；受限语料一律不得发送。
- **可追溯性**：OCR 文本在分块元数据中标记 `extraction_method=ocr` 与页级置信度；低于阈值的页不入索引，只记录。回答引用 OCR 文本时，前端可显示"识别文本"标记（Design 2.0 的引用卡片）。
- **先拆后加**：接入前先完成 `ParsingService.parse_attachment` 的拆分（复杂度审查 CX-3），把 OCR 路径作为独立方法加入，避免在 CC 43 的函数里继续增加分支。

### 4.3 资源与隐私

| 项 | 要求 |
|---|---|
| CPU/内存 | 需在目标主机上实测（单页耗时、峰值内存）；以单节点生产主机为前提，OCR worker 并发默认 1，且只在低峰时段批处理 |
| 镜像体积 | 本地引擎与模型文件放在单独的 OCR worker 镜像中，不进入 API 镜像 |
| 隐私 | 本地处理不出主机；远程处理需数据分级 + 负责人批准；OCR 输出与原文件同等对待（适用同一撤出/授权规则） |
| 失败处理 | 超时、低置信度、页数超限都写入审计字段，状态为 `partial` 或 `failed`，可重试标志按原因设置 |

### 4.4 质量评测

建立 OCR 样例集（由人工选取与校对，不使用受限语料或在授权范围内私有保存）：

| 层 | 页数 | 内容 |
|---|---|---|
| 中文扫描政策文件（清晰） | 15 | 正文、标题、文号、落款日期 |
| 中文扫描（低质量：倾斜、印章覆盖、低分辨率） | 10 | 同上 |
| 表格页 | 5 | 金额、比例、名单 |
| 英文或中英混排 | 5 | |
| 图片附件（jpg/png） | 5 | |

指标：字符错误率（CER，按层报告）；关键字段（文号、日期、金额）的精确匹配率；每页耗时与峰值内存。验收建议（AC-OCR）：清晰中文 CER ≤ 3%、关键字段精确匹配 ≥ 95%；低质量层单独报告，不设统一门槛但不得把低置信度页写入索引。

### 4.5 任务包

| 任务 | 内容 | 依赖 | 负责 |
|---|---|---|---|
| OCR-0 | 统计需要 OCR 的附件/页面数量（只读查询）；样例集选取与人工校对 | 负责人确认可用文档 | 人工 + Claude（只读统计） |
| OCR-1 | `LocalOcrProvider` + worker + 配置；默认 disabled | CX-3 | Claude |
| OCR-2 | 样例集评测脚本与报告；选型决策记录 | OCR-0、OCR-1 | Claude |
| OCR-3 | 统计生产中需要 OCR 的附件与扫描型正文，并在批准后回填 | OCR-2 通过 AC-OCR | 项目负责人批准，运维执行 |
| SEC-1 | 凭证特征 CI 扫描（新增内容） | 无 | Claude |

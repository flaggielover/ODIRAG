# EV-1 排除清单复算（离线草案）

正式封存可以绑定收到的文件，却无法仅凭文件本身证明文档和族的用途没有接反，也无法判断它们是否来自最新核准批次。独立保管人在完成原有私有 verify 后，再据核准的原始投影重算两类摘要，与正式承诺中的 bindings 按用途比较。复算失败时隔离该批材料，不进入评分或抽样。

## 交接

1. 在受控环境完成 [EV-1](WP_IHS_EXPOSURE.md) 的授权与范围核对。批准人记录导出时间、范围、索引版本、注册表版本、各开发集与完整追踪清单。只使用去除原文的 ID 投影。
2. **在生成排除文件之前**，保管人逐文件计算原始字节的 SHA-256，形成严格 UTF-8 JSON 对象 receipt。仅四个字段。registry、manifest、traces 分别为对应文件的摘要字符串，development 为所有开发文件的摘要数组，顺序不限，重复次数保留。均用小写 64 位十六进制。独立登记 receipt 文件的原始字节摘要并签署批次。禁止从待核副本重算信任值。
3. 由另一名复核人用预存的 receipt 摘要、正式公开承诺值和同批原始投影重放。原始输入只读一次，在私有临时目录内核对和解析同一副本。需配置受控本地 TMPDIR，空间至少容纳一批投影。不得将路径、原始输入、摘要参数或题文传入公共 CI。
4. 复算包含五个检索阶段和开发记录，并按登记的文档族展开。分别对去重、排序、每行一个标识符且带末尾换行的 UTF-8 文档和族列表计算 SHA-256，与承诺中的 exposed_documents、exposed_families 对比。保留独立核验记录，不能只看总量。

在仓库根目录使用后端锁定环境。以下示例含两个开发文件，按实际批次逐个传入。

```bash
PYTHONPATH=backend python scripts/eval/ihs_exposure_check.py \
  --receipt "$RECEIPT" --expect-receipt-sha256 "$RECEIPT_PIN" \
  --commitment "$PUBLIC" --expect-commitment-sha256 "$PUBLIC_PIN" \
  --registry "$REGISTRY" --manifest "$MANIFEST" --traces "$TRACES" \
  --development "$DEV_A" --development "$DEV_B"
```

成功返回 0，只输出 exposure_bindings_only 和 release_authorized=false。数据不一致或读写失败返回 2，不回显标识。复算使用现有投影算法，不改变封存格式。即使通过，也不能证明上游导出无遗漏、登记的文档族准确、审批人身份有效或题集独立。两批投影若产生相同排除清单，工具仅能证明绑定内容相同，批次来源仍需独立保管记录。不得替代完整私有复验、交叉审查、正式人评或签字。

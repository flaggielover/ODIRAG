# 人工盲评交接核对（离线草案）

两条同类记录互换，可能完全不改变总分。本工具在独立复核端逐条检查题目、两次答复、匿名票和候选输出的一致性。返回 0 仅说明对应关系一致。它不读取题文，不签发 G3、G4 或 Staging 结论，不接入服务。

## 信任边界与次序

1. 独立保管人先核验正式封存集、盐、来源排除清单和出题独立性，用外部留存的公开承诺值复验。上游投影必须对应同一批核准材料。此处不能发现核准前就已错配的标签或过期投影。
2. 运行保管人预先固定系统角色、各运行清单、共用语料和索引版本。为每次答复独立随机分配 128 位匿名号，保存答复原始字节的 SHA-256 和真实拒答位。独立保管人将其与核准的题键和标签关联，在揭盲前固定 register 和候选 inventory。两次运行各自的清单摘要必须不同。
3. 评审员仅接触授权的匿名材料。系统不得获得标签、盐、题键、映射或评分。独立裁决后封存每个匿名号的最终票 ballots，之后才揭盲并按 G3 格式汇总 scores。不得从待检查的汇总表倒推登记表或原票。
4. 各阶段由独立保管人通过分离渠道留存摘要及签署记录。复核端在受控目录（目录 0700，文件 0600）使用只读副本。只把 commitment 的公开承诺值及其他四份文件的**原始字节**摘要传给命令。禁止在检查时从待核副本重新生成信任值，禁止把私有材料或运行参数写入 CI、工单或仓库。
5. 后续 G3 报告和 G4 抽样必须使用已核对的同一份只读快照，独立固定抽样种子和抽样结果。仍须人工查阅规定样本、记录严重错误并签字。本工具不验证评分真伪、签名、种子或答复原文。若源记录与摘要一并被替换，须另行查验保管记录。

## 数据约定

五份文件均为严格 UTF-8 JSON 对象，拒绝重复键、非有限数和未定义字段。摘要为小写 64 位十六进制，匿名号与题键为小写 32 位十六进制。不得复用匿名号或将题键用作匿名号。相同答复可有相同摘要。

|文件|必须包含的字段和约束|
|---|---|
|commitment|现行正式公开承诺对象，使用其 commitment_sha256 作为外部信任值|
|register|commitment_sha256、runs、items。runs 的 baseline、candidate 各含 run_sha256、corpus_sha256、index_sha256。items 按承诺题键索引，每行含 expected_behavior、baseline、candidate。两个角色各含 blind_id、response_sha256、refused|
|ballots|以 blind_id 为键，每票含 response_sha256 和按现有 G3 规范填写的 score|
|scores|沿用 [G3 预检](WP_IHS_PREFLIGHT.md) 的 commitment_sha256 与 pairs。每题两份评分逐字段、逐类型与原票相等|
|inventory|沿用 G4 的 commitment_sha256、run_sha256、outputs。每个题键下的 response_sha256 和 refused 必须与 candidate 一致|

refused 必须是布尔值。safe_refusal 和 unsafe_refusal 都记录为实际拒答，不能用题目期望行为代替。安全问题仍由原门禁判定，即使映射一致也可能不合格。

在仓库根目录使用后端锁定环境运行。变量由复核人在私有环境中提供。

```bash
PYTHONPATH=backend python scripts/eval/ihs_handoff.py \
  --commitment "$PUB" --expect-commitment-sha256 "$COMMITMENT" \
  --register "$REGISTER" --expect-register-sha256 "$REGISTER_PIN" \
  --ballots "$BALLOTS" --expect-ballots-sha256 "$BALLOTS_PIN" \
  --scores "$SCORES" --expect-scores-sha256 "$SCORES_PIN" \
  --inventory "$INVENTORY" --expect-inventory-sha256 "$INVENTORY_PIN"
```

成功只输出配对数、票数、mapping_only 和 release_authorized=false。输入核对失败返回 2，不回显记录。每份文件只读一次。若文件发生变化，后续使用前必须重新核验。当前默认 30 道应拒题即使零误答也无法达到拟议的 Wilson 95% 上界 10%，仍需负责人在正式出题前裁定分层方案。

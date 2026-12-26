# G4 人工复核抽样与核对

Codex 从 `d96a40387010c9412c6543fad1ce134ff3f7ed90` 实现。Claude 独立审查工具，项目负责人完成人工复核并另行签署。仅新增本说明、`scripts/eval/ihs_g4_sample.py` 及 `backend/tests/unit/test_ihs_g4_sample.py`。依据[独立评测计划第 8 节](INDEPENDENT_EVALUATION_PLAN.md)，从候选系统实际输出抽检 30 条，含 10 条拒答，严重错误必须为零。该工具不会给人类打分、评定 G1 至 G3 或授权发布。

## 私有输入与保管顺序

1. 在受控目录持有正式公开承诺文件、全部候选输出、运行清单和原始记录。先验证来源和身份。承诺摘要取事前登记的 commitment_sha256，工具还会核对条目和集合摘要，拒绝试测集。运行清单应绑定候选提交、配置、语料代次、完整输出及追踪记录，用其原始文件 SHA-256 作为 run_sha256。
2. 独立保管人逐项核对题目与输出的映射。使用正式承诺的全部匿名条目标识，每条仅出现一次。refused 是候选的实际拒答行为，含本来应作答的拒答，不能按金标分组。response_sha256 是私存该条原始响应文件的字节摘要。以下是结构示意，省略的条目和占位符不能直接作为输入。

```json
{
  "commitment_sha256": "<正式承诺摘要>",
  "run_sha256": "<运行清单摘要>",
  "outputs": {
    "<匿名条目标识>": {
      "refused": true,
      "response_sha256": "<原始响应摘要>"
    }
  }
}
```

3. 在抽样前把清单原始字节的 SHA-256、承诺摘要、运行清单摘要和冻结时间写入独立保管记录。冻结后由负责人独立随机产生一次 32 字节种子，以 64 位小写十六进制记录。禁止试抽换种或修改清单重抽。任何输入变化均须保留原记录并重新走审批。样本不足 10 条拒答或 20 条其他输出即阻断。
4. 在仓库外的私有受控目录保存所有清单、样本和审阅记录，限制命令历史和进程参数的可见范围。不得提交私有内容或在 PR 中披露。工具不读取真实响应，也无法核实映射、上游摘要、保管过程或抽样人的身份。

## 执行与复核

在仓库根目录使用锁定的 Python 环境。先从事前登记记录取值，禁止从待检查文件临时计算预期值。

```bash
umask 077
args=(--commitment "$PUBLIC" --inventory "$PRIVATE" \
      --expect-commitment-sha256 "$COMMIT_PIN" \
      --expect-inventory-sha256 "$INV_PIN" --seed "$SEED")
PYTHONPATH=backend python scripts/eval/ihs_g4_sample.py "${args[@]}" --out "$PACKET"
```

按实际拒答与否分别将 `g4-v1/{清单摘要}/{种子}/{匿名条目标识}` 的 UTF-8 字节取 SHA-256，按摘要升序、同值按标识排序，依次取前 10 条和前 20 条。新建文件权限为 0600，拒绝覆盖。原件封存，负责人在单独副本中只将每项 serious_error 从 null 填为布尔值。逐条查看原始答复、依据及追踪，私下记录理由和签字。不得删除严重错误条目。

```bash
PYTHONPATH=backend python scripts/eval/ihs_g4_sample.py "${args[@]}" --review "$REVIEW"
PYTHONPATH=backend python -m pytest -q backend/tests/unit/test_ihs_g4_sample.py
```

核对会按同一输入重抽并检查全部字段。退出码 2 表示输入无效或审阅不完整，1 表示发现严重错误，0 仅代表本次抽样成功或人工填报零严重错误。输出始终不验证签名、不允许发布。正式清单、负责人复核和签署、其他门禁均独立阻断。仓库测试仅使用合成数据。

# G1 后端测试清单的离线核对

Codex 从 `9076cb0316900c93a91ebe8edbba399a6cb901e7` 实现，交 Claude 独立审查。仅新增本文、`scripts/eval/g1_inventory.py` 和 `backend/tests/unit/test_g1_inventory.py`。参见[独立评测计划第 8 节](INDEPENDENT_EVALUATION_PLAN.md)。G1 要求 CI 全绿、包含 PostgreSQL、无新增预期失败。该模块只辅助核对 pytest 清单，不更改收集、跳过、断言、默认 CI、发布或应用配置。

## 在独立受控环境收集

1. 由复核者分别核验基线和候选的完整提交、合并树、锁文件、运行命令、数据库及 CI 任务 ID。代码、工具与配置均需来自可核验的版本。两侧用相同版本的本工具，脚本目录须为可信绝对路径，不要用待审代码替换基线收集器。只用于公开工程测试，不处理私有题库。
2. 对 SQLite、一次性 PostgreSQL 16 搭配 SQLAlchemy 2.0 和 2.1 分别建立独立记录。每对使用同一数据库类别、依赖、资源及启动配置。PostgreSQL 和 Redis 测试需按现有工作流准备一次性实例。工具只核对测试数据库环境变量及 SQLAlchemy 版本系列，不能证明数据库连接和实际覆盖。禁止指向生产数据。
3. 在每个干净检出的 backend 目录执行以下命令。设置 LANE 为 sqlite、postgres-2.0 或 postgres-2.1，OUT 指向受控目录下不存在的新文件。清除非标准的 pytest 默认参数和插件，不并行分片，不加筛选。不要忽略非零退出码。

```bash
umask 077
PYTHONPATH="$TOOL_DIR" python -m pytest -p g1_inventory \
    --g1-lane "$LANE" --g1-output "$OUT" -q
sha256sum "$OUT"
```

4. 每次运行结束即将清单原始字节的摘要与第 1 步身份记录分别封存，保留 pytest 输出与失败历史。清单仅记录节点标识和预期失败原因的摘要、标记严格性及结果。摘要可被已知测试名称反查，不是匿名化或签名。使用独立保管记录中的摘要比对，勿从待审文件临时生成预期值。

```bash
python "$TOOL_DIR/g1_inventory.py" \
    --baseline "$BASE" --expect-baseline-sha256 "$BASE_PIN" \
    --candidate "$CANDIDATE" --expect-candidate-sha256 "$CANDIDATE_PIN"
```

## 判读

- 退出码 2 表示证据不完整、格式不符、运行失败、摘要不符或通道不一致。收集时发现重复节点、取消选择、未结束、异常标记、非断言原因的预期失败时也不能据此通过。工具不支持条件式标记、跳过测试体的 run=False 或动态更改预期失败。此约束取自当前六个 E-02 的无条件严格断言。它不更改 pytest 本身的结论。
- 退出码 1 表示需要核查。新增、替换、改原因或减弱严格性的预期失败，新增跳过或旧节点消失，均给出节点摘要。重命名、参数变更和合法新增的专用环境跳过也须核实。未标记的直接 pytest.xfail 不能使清单变绿。应根据原始日志和同一环境的收集输出逐项复核，不能只比较总数。真实去掉标记且通过的原节点单独统计。
- 退出码 0 仅表示两份清单比较未发现上述差异。只跑单文件或双方同时漏收集时，也可能得到相同清单。工具无法自行证实清单的来源、原始测试文件与断言没有被篡改、全部门禁任务已执行或预期失败指向同一行。所有结果都不授权 G1 或发布。实测还须复核源代码差异、完整收集范围、锁定的两版 PostgreSQL 工作流、前端及容器构建等其余 CI。G2–G4、回滚记录与负责人签署均独立阻断。

## 本地复验

从 backend 运行 `python -m pytest -q tests/unit/test_g1_inventory.py`。第一次测试揭示仅按标记摘要比较时，条件标记和 run=False 可能产生相同记录。第二次揭示一个保留原标记却调用 pytest.xfail 的提前退出。增加标记参数和调用阶段原始异常检查后，40 项专项通过。另在主干与含 #48、#57、#75 的联合树上对 test_answer_verification.py 单独收集，均为 39 通过、6 个严格预期失败，清单逐字节一致。该局部复验没有授予工程门通过。

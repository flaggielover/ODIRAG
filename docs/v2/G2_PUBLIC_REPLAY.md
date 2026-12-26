# WP-EVAL 公开基线的逐题对照

Codex 开发，交 Claude 独立复核。起点 40bb1bd。只读两个本地目录，无服务、模型、数据库和 GitHub 调用。适用范围是 WP-0 的六份公开 PI2 文件和三题演示的两种分块参数。公开文件名 codex_b 指仓库内的历史公开题，与 POL-2 私有封存材料无关。禁止在此工具中使用私有题、个人数据或未脱敏的服务记录。输出含公开题号。

## 在独立工作树采集

锁定 Python 3.12 和 backend/requirements-dev.lock。审查运行器、依赖和工作树后，在无网络、无凭据的本地隔离环境中运行。只允许已审查的固定配置。脚本不执行采集，也不能认证外部报告来源。负责人另存提交、树、受信镜像、命令、标准输出和退出码。每次都新建输出目录，保留全部历史失败。

设置 PY 为虚拟环境中 Python 的绝对路径，REF 和 TRIAL 为冻结提交与送验提交对应的干净仓库绝对路径。以下为 Bash 命令。

```bash
set -euo pipefail
frozen=fab6325940570ae47ec3043e5a374ef3f6147010
test "$(git -C "$REF" rev-parse HEAD)" = "$frozen"
out=$(mktemp -d)
collect_public_reports() (
  cd "$1"
  test -z "$(git status --porcelain)"
  git diff --exit-code "$frozen" HEAD -- scripts/eval/policy_semantics_score.py \
    scripts/run_experiment.py data/evaluation/v2/policy_intelligence/pi2*.jsonl \
    data/evaluation/demo_benchmark.yaml data/experiments/chunk_600_vs_800.yaml
  mkdir "$2"
  git log -1 --format='%H %T' >"$2/id"
  for s in codex_a codex_b dev_r2 dev_r3 dev_r4 dev_v1; do
    rc=0
    env -i PATH=/usr/bin:/bin LANG=C.UTF-8 "$PY" -I scripts/eval/policy_semantics_score.py \
      "data/evaluation/v2/policy_intelligence/pi2_semantic_${s}.jsonl" --json >"$2/$s.json" || rc=$?
    echo "$s $rc" >>"$2/exit.log"
    if ((rc > 1)); then exit "$rc"; fi
  done
  env -i PATH=/usr/bin:/bin LANG=C.UTF-8 "$PY" -I scripts/run_experiment.py \
    --config data/experiments/chunk_600_vs_800.yaml --output-directory "$2/demo"
)
collect_public_reports "$REF" "$out/ref"
collect_public_reports "$TRIAL" "$out/trial"
```

从本工具所在的仓库根目录运行。COMMIT 和 TREE 从独立送验记录取得，均为完整 40 位小写十六进制值，不能从待验报告反填。

```bash
"$PY" -I scripts/eval/g2_public_replay.py "$out/ref" "$out/trial" \
  --expected-commit "$COMMIT" --expected-tree "$TREE" >"$out/audit.json"
```

## 复核要点

- 逐组校验题号集合、逐题结果、失败、由正确作答转安全拒答的题号及完整公开政策报告的变化。冻结结果共 396 题。顺序变化也需解释。不能由总数相同推出逐题相同。
- 对照 docs/v2/results/wp0_replay.json。脚本中 POLICY 为 SUITES 顺序下六个完整报告数组的 SHA-256，DEMO 保留两组 cases 与非耗时 metrics，CONFIG 包含配置及两组实际应用参数。均使用 Python 的 json.dumps(sort_keys=True, allow_nan=False) 默认分隔符和转义后按 UTF-8 哈希。
- 单独报告各次两种分块的 p50、p95 和原报告回退。当前冻结配置容差为零。耗时未纳入内容相等判断。任一次出现回退都需复核。跨版本延迟、吞吐量和预算须在独立协议下另测。基线中 chunk_hit_rate 为 0，citation_accuracy 为 0.5，保持原值不代表质量达标。
- 退出码 0 表示本范围未触发复核，1 表示有变化、失败或回退，2 表示缺件、身份或结构校验失败。禁止把任何退出码解释为门禁签署。拒绝同路径或硬链接复用对应报告，无法识别伪造来源或逐字复制。不得以此替代独立对照、完整 L1 数据、人工评测、G1–G4、回滚演练或签署。

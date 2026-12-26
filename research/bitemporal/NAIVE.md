# RP-6 朴素增量对照

基于 9c10d9f 的 [v0 语义](CONTRACT.md)。仅处理固定的有限查询面板与不可变事件，不支持动态新增事实或递归规则。作为朴素基线，不替代独立的 RP-4 或证书验证。

## 问题与算法

给定可信初始空面板、查询集合 Q，逐批在 k 追加一组同批次、互异槽的事件 Δ，要求输出每个 q 的完整 Proof 与 batch(log,q,k) 相等，且历史截止点证明不变。每个查询保留所有当前可见槽及最后一次裁决。新事件在所写半开区间内覆盖同槽，删除通过 withdraw 表达，修改起止点时须显式撤去旧范围不再覆盖的部分。

```text
validate_append(log, Δ)
for q in Q:
    table = copy(previous visible slots for q)
    for e in Δ matching q.region, q.claim, q.valid:
        table[e.slot] = e
        mark q dirty
    if dirty:
        reevaluate all slots, including exceptions and counterevidence
        compare maximum active and unresolved ranks per sign
    else:
        reuse proof steps and status
    emit proof at the new knowledge cutoff
```

归纳基础为空面板，无可用支持。若旧表对每个槽都保留最新适用事件，则严格递增的追加批次使每个匹配的新事件成为该槽唯一最新记录；未命中事件不改变该槽。整表重算保留仍然可用的替代依据，新反证即使无旧依赖也会命中。两个方向的最高有效级相等且非空即冲突，否则只有严格高于反方向有效及未决级的胜者能给出确定结论。独立实现不导入批量裁决。旧 cutoff 排除未来记录。证明仅限契约所定义的受限语义与可信输入日志。

更新前 Log.append 仍全量验证版本摘要，时间与日志总字节 B 成正比。设 m 为查询数，d 为本批事件数，s 为单查询最大可见槽数，f 为事实数，l 为单规则条件数。普通路径时间上界 O(B + m(d + s + s log(s+1) + s(f + l² + l log(l+1))))，含复制表、元组成员测试、重建事实字典和排序。保存当前面板与日志空间 O(B + ms(1+l))，另计输入查询。保留所有历史面板还会累积存储成本。全局变更可显式选择 rebuild=True 对每题重新排序并遍历 N 条日志，另计 O(mN log(N+1))。未可信的旧缓存不可直接作为初始面板。全局更新、极小批次和长日志均可能无收益。重查槽数不包含验证、匹配与复制工作。

## 开发差分

在根目录以 Python 3.12 执行 `PYTHONPATH=backend python -m pytest -q research/bitemporal`，36 项通过，含 33 项参考用例。新增三个测试在同一 CPU 上比较整份证明，不仅比较状态。

- 两槽初始符号与一次修改各三选一，修改槽二选一，三条优先级各二选一，区间形状二选一。共 864 个世界，每个世界 9 条时间与条件查询，两批共 15,552 个新证明逐项一致。
- 固定种子 20261226 的 100 批次，每批 10 条查询，保留并在最终日志重放 1,000 个历史证明。无关地域更新的重查槽数为零。
- 英国两版公开片段每批仅重查一个槽。两批四份证明一致。知识时间模拟，未作税务判断。

均为同一作者编写的不同核心逻辑。测试共同使用输入类型、部分夹具与契约，不能排除共同建模错误。不计为独立评测、G-R2 或性能优势。遇到差异必须保留证据并停止收益判断。

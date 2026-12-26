# RP-5 / RP-6 · 外部对照的复现边界

只有下列显式命令需要可选第三方依赖。普通专测和应用均不导入求解器或 DRedMTL。使用仓库根目录、原有开发虚拟环境与额外的独立目录。下载后先核对代码，在不含凭据且关闭网络的环境中运行。无需生产服务、模型或私卷。

## 证据成本

[对照程序](solver_control.py) 从种子 20261226 产生 64 个面板，每个有 7 个证明义务及 4–10 个候选来源池中的若干来源。独立从原始关联关系构造布尔覆盖约束，按总成本、数量、来源字典序依次最小化。为每个面板另加一个不可删除、价格 10 的低优先级反证。外部解不依赖本地搜索生成的约束，强制项在外部目标中是常数。每个目标必须上下界相等且求解成功，超时或不确定时报错。

```bash
extra=$(mktemp -d)
uv pip install --target "$extra" z3-solver==4.13.4.0
PYTHONPATH="backend:$extra" python research/bitemporal/solver_control.py
```

Z3 4.13.4。节点预算 4096 时 64 组均证明最优，来源和成本与外部解一致。预算 3 时 57 组未证最优，5 组严格更贵。即使偶然命中同一代价，也不补发最优标记。只优化[已核验完整证书的展示索引](COST_SEARCH.md)，不允许删去反证、未决步骤或例外检查。另有 343 个小矩阵的独立幂集对照。不能据此推断开放文本库的全局最小证据。

## DRedMTL 投影

[适配程序](dred_control.py) 使用 [AAAI 论文对应实现](https://github.com/Horizon12275/DREDmtl-for-DatalogMTL/blob/a2a0960f11b0b9d4ba3bbd85128e644c5576ad7f/code/DRED_mtl.py#L511) 和作者指定的 [MeTeoR 分支](https://github.com/Horizon12275/MeTeoR/tree/d36ed60daf2fec8adfebf25003f791048e248819)。按函数签名依次传入 E、CR，周期信息按实际返回顺序取出。未改其代码，没有加载外部序列化对象。只需核心源文件，未下载论文大数据集。

```bash
ext=$(mktemp -d)
git clone --no-checkout https://github.com/Horizon12275/MeTeoR.git "$ext/meteor"
git -C "$ext/meteor" checkout --detach d36ed60daf2fec8adfebf25003f791048e248819
curl -fsSL https://raw.githubusercontent.com/Horizon12275/DREDmtl-for-DatalogMTL/a2a0960f11b0b9d4ba3bbd85128e644c5576ad7f/code/DRED_mtl.py -o "$ext/DRED_mtl.py"
echo "9fdbf779832ad946f4318e372edb3c9783de7a3811fd4102cb07d2c643637f53  $ext/DRED_mtl.py" | sha256sum -c -
uv pip install --target "$ext/support" line_profiler==4.2.0 networkx==3.4.2 rdflib==7.1.4 pyparsing==3.3.4
# Linux 上支持用户命名空间时，可按本轮方式隔离运行
env -i PATH=/usr/bin:/bin PYTHONPATH="backend:$ext:$ext/meteor:$ext/support" \
    unshare --user --map-root-user -n timeout 60s nice -n 10 "$(command -v python)" -B research/bitemporal/dred_control.py
```

采用 Python 3.12.14 和上述最小依赖，外部解析器有旧正则转义 SyntaxWarning。上游完整实验环境是 Python 3.7，本轮没有复现其 LUBMt、iTemporal、气象实验或论文时间。若无法创建命名空间，应在独立的断网环境中运行最后一步的 Python 命令。

- 两个正向来源、一个反向来源，各槽方向固定，单一实体、同一优先级、固定完整范围。每批同一份区间覆盖写入直接映射为正向事实的插入或删除。撤销只删除所指槽在该区间内的关系。另核对一个过去一单位时间的 Diamondminus 派生关系，对照为前一日是否有正向支持。
- 每批比对外部增量、MeTeoR 重新物化及 RP-4 当前步骤在三个基本关系、正反方向和前日关系上的真值。用正反两位投影出四态，另核对 RP-4 与批量及独立核证。包含部分删除、重叠插入、替代证明存活和同时增删。
- 运行种子 7、9803、20261226。每条流为初始快照及 31 次更新，每个快照检查 10 个整数日。三次共 960 个日与批次组合一致。前 8 批是重复使用的固定前缀，后 24 批为伪随机变更。不是 960 个独立政策样本。
- 知识批次由驱动程序控制。DRedMTL 的插入同一基本事实不会保留本任务要求的全部新来源版本。此映射也没有比较例外、优先级、未决事实、任意实数时点、递归或历史证明持久化。仅说明受限投影已能由既有算法表达，无成本或原创性结论。

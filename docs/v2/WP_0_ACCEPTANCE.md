# WP-0 · 隔离基线

冻结起点为 `fab6325940570ae47ec3043e5a374ef3f6147010`。依据[实施计划](PHASE_6_IMPLEMENTATION_PLAN.md)和[架构](PHASE_6_PRODUCTION_ARCHITECTURE.md)。

## 验收矩阵

- 范围。只用冻结提交、本地镜像和公开开发夹具。两个独立无网络环境不得复用数据、缓存或凭证。
- 专项。核对镜像、提交、语料代次、配置、固定回归和开发集结果。记录实测时延，遇到配置或结果漂移失败。不可用生成的摘要代替实际运行。
- 共同门槛。Ruff、Black、mypy、复杂度、SQLite 与 PostgreSQL 16 全量、前端和发布完整性检查通过。保留原有跳过、预期失败与历史限制。需要真实模型或人工证据的格子单独记录，缺少时标明未验证。
- 交叉验收。以精确 HEAD 和 Claude 独立结论为准。未授权启用、生产部署或发布。

## 隔离复跑

从仓库根目录执行以下命令。需要本地 Docker 和包含冻结对象的 Git 仓库。两个容器固定使用同一不可变镜像 ID，逐个以非 root 用户运行，断网、移除 capabilities、使用独立的内存数据库和临时目录，不读取主机 .env。容器内校验应用源码、配置、锁和运行脚本，再运行公开 PI-2 六套与内置开发集。镜像构建时只使用冻结提交的文件。

```bash
set -euo pipefail
rev=fab6325940570ae47ec3043e5a374ef3f6147010
git archive "$rev" | docker build --build-arg ODIRAG_SOURCE_REVISION="$rev" -f Dockerfile.backend -t odirag/wp0:fab6325 -
python scripts/dev/isolated_baseline.py odirag/wp0:fab6325 new-run
python scripts/dev/isolated_baseline.py odirag/wp0:fab6325 replay --reference new-run/manifest.json
```

首次生成清单并比较两次的逐题结果和所有非时延指标。指定 --reference 另核对提交、镜像 ID、输入代次、配置、源码、脚本和结果摘要。不同构建时间和构建器可能改变镜像 ID，必须单列差异，不能当作原镜像通过。摘要为本机 Docker image ID，不是注册表推送记录。运行不依赖仓库外的卷或密钥。

## 实测

[清单](results/wp0_manifest.json)与[两次结果](results/wp0_results.json)来自 fab6325。构建机代理的 CA 仅在临时 Dockerfile 的联网步骤通过 BuildKit secret 挂载，保留 wheel 哈希与 TLS 检查。运行镜像未写入此证书。两个全新实例各 396/396，开发集两种分块的每题结果与 13 项非时延指标分别一致，保留 chunk_hit_rate 0 与 citation_accuracy 0.5。实际时延和零容差回退标记单列，不推断生产性能。语料代次为冻结输入的内容摘要，不代表线上索引代次。

当时尚无新档位开关，未接线的能力未执行。既有不可信内容和影子校验关闭。仅代表公开夹具、确定性提供方和内存检索的隔离基线。真实模型、私有卷、Staging、生产均未验证。

## 复验记录

旧提交 2bb977b 的 [PostgreSQL 16 + SQLAlchemy 2.0.52](https://github.com/flaggielover/ODIRAG/actions/runs/51240742946/job/158276297723) 出现 test_long_case_renews_while_blocked 失败，长任务租约过期，根因待查。保留原租期、断言及失败记录。

另外，旧版只比较配置摘要字段，篡改快照而保留原摘要可以通过对照。新增负例在旧版失败。现对两份配置重新计算摘要，重放前检查镜像 ID，并强制 UID/GID 为 10001。重新运行两组共四个全新容器，第二组指定首组清单复验通过。该检查用于发现漂移，参考清单和镜像仍须来自可信来源。

## 失败清单与复验边界

3f87e9e 的 [PG 16 + SQLAlchemy 2.0.52](https://github.com/flaggielover/ODIRAG/actions/runs/51243115951/job/158284104339) 再次发现活跃租约失败，堆栈为 1 秒续期截止时仍在等待 1/3 秒的 sleep。本地单独运行原用例和 Redis 突发用例，SQLite 与 PostgreSQL 各两版均通过。另在隔离进程延迟首个续期 800 ms、释放连接 300 ms，原断言均按预期失败。该注入证明门禁有效，不能证明 GitHub 实例发生同类延迟的具体原因。本包不调整 GC、测试顺序、阈值、重试或生产心跳逻辑。

另经故障注入，旧重放逻辑会先写 manifest.json 再比较参考值，失败目录也可能被误当成新基线。新增负例原版失败。现在先校验进程内生效配置和参考结果，再原子发布清单，失败保留逐次原始结果。按冻结树批量读取源码，避免为每个文件单独启动 Git，实测源码、配置、语料与非时延结果四项摘要均保持不变。

开发过程一次测得候选 p50 从 2 ms 增至 3 ms，按零容差记录 has_regression=true。另一次在重放期间编辑了运行脚本，命中 runner_sha256 漂移，未发布清单。两者均不作为有效的成对复验。当前提交重新以不变脚本运行两组，四个容器均 396/396，非时延结果一致且四次时延回退标志均为 false。再故意改变参考 result_hash，保留两份原始文件且不产生成功清单。以上均不作为真实性能提升证据。

## 复审后重放

保留上文原始清单和结果。[本轮复跑](results/wp0_replay.json) 记录首次清单、第二组指定首次清单作参考的时延及标记，并提供可用脚本 digest 复核的非时延结果输入。两次执行使用同一份启动时读入的脚本字节，清单记录这份输入的 SHA-256。发布前再次读取文件，发现漂移即中止，未指定参考时也检查。

本机 Docker VFS 空间有限，本次将冻结版本的构建步骤合并到单层安装，镜像 ID 与历史清单不同。两组均使用本次固定镜像，四个断网容器均通过 396/396，源码、配置、语料及非时延结果摘要与历史值一致。第一组第二次候选 p50 从 2 ms 升至 3 ms，原样记录回退，另外三次没有触发。该复跑没有验证历史镜像可逐字节重建，也不证明时延改善。源码检查只覆盖清单中的文件，不排除镜像内额外文件或已安装包的漂移。

### CRLF 检出与容器内前置条件

在 f65360a 全新克隆中用 Git 的 core.autocrlf=true 检出，脚本实际摘要变为 f1cb020a3c257580e22bbb1c0312fec3a178afddc21354083fe9c9f5440794f8。原有清单测试正确报错。该脚本由 Git 强制以 LF 检出后，同样操作得到原清单的 eb88e324f7acf62f28293dddfa3dafa3d9fa1f56dacb9cc70f914f9f605b56eb。没有变更脚本、清单或摘要比较。此实验验证 Git 换行转换，不涵盖 Windows 宿主运行容器。

另补充 inside() 对非预期 UID、根目录 .env、backend/.env 的三个拒绝用例。各自要求在评分之前终止。隔离副本中移除该检查，新增用例全部失败。此前的回放时延和镜像限制不变。

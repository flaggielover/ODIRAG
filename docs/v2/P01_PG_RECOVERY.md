# P01-DR · 2.0 数据库升级与异库恢复演练

仅供隔离开发环境使用。基底 d96a403，起点取自[历史清单示例](../../deploy/production/releases/README.md)，目标为代码中的 0017_attachment_snapshot。未查询生产数据库，真实部署前须分别读取数据库、镜像和签署清单的唯一版本。

## 最小复现

在干净检出中使用 Python 3.12、backend/requirements-dev.lock 和可用的本地 Docker Unix socket。不要加载生产配置。根目录执行

```bash
bash scripts/dev/pg_recovery_drill.sh
```

脚本固定 PostgreSQL 16 镜像摘要，随机口令，仅暴露本地回环随机端口，不传入远程 URL。备份仅在新容器内，退出时关闭本次容器。先在 candidate 迁到 0012，写入合成文档、附件、分块和未结束的评测。用 pg_dump -Fc 备份，在原库升到 head，再用 pg_restore 单事务恢复到独立 recovery 库，检查旧版行与关系，最后重新应用迁移。两次升级均要求旧分块快照为空、旧评测标为 legacy_oracle_filters 和 interrupted、无新的调度或执行租约。如果 head 已前移，先审查新迁移和旧数据语义，再更新演练，不能只改版本串。

2026-12-26 本地 PG 16.16 两条路径均通过。在临时脚本中将升级后的旧快照写成 64 位非空字符串，演练以退出码 1 停在 candidate 检查。另按 CI 执行发布事务故障注入 26 场景通过，backend 下运行 `python -m pytest -p no:cacheprovider ../deploy/production/tests/test_release_integrity.py -q` 五项通过。后两项使用模拟或夹具。

## 发布前仍需解决

[发布校验器](../../deploy/production/scripts/release-common.sh)要求镜像、清单和数据库版本一致。[回滚入口](../../deploy/production/scripts/rollback-release.sh)也走同一校验。0017 数据库不能靠切回 0012 镜像完成回滚。不要编辑历史清单或跳过校验。

1. 经授权在 Staging 的同规模脱敏副本核对备份代次、可恢复点、磁盘余量、迁移锁等待、写入冻结和停止条件。明确迁移后写入的重放或对账方案，避免丢失备份后的变更。
2. 恢复到隔离目标，按同一代次验证 PostgreSQL、附件、Redis 与 Qdrant，重新核对旧附件重建前后的检索和引用。复用 cross-component-drill.sh 和已有运行手册，测量实际恢复时间与可容忍的数据损失。
3. 镜像、库版本和清单重新一致后才演练流量切换、业务复验和回退。保留失败现场与操作审计。AC-STG、授权、灰度、SLO 和长稳结果单列。

本次仅验证小规模逻辑备份和迁移语义。没有验证跨主机灾备、物理备份、WAL 连续性、生产 RPO/RTO 或真实发布。

# Home 已安装 PowerX 的维护命令

在 Home Docker 宿主机上，从部署此脚本的 XDocker checkout 运行。按 Compose 项目标识识别现有容器和挂载，范围是本机 linux/amd64、PostgreSQL/Redis 私网、同库向量和本地文件存储。命令需要 root、Python 3.11+、PyYAML、Docker 与 GNU tar。正式运行前确认目标镜像对、来源兼容报告、插件验收和维护时间。

`apps.sh migrate INSTANCE --action=status|plan ...` 把参数传给 Core 二进制。已安装实例切换使用下列分阶段命令。

```sh
INSTANCE=powerx-home
STATE=/data/workspace/X/XDocker/data/upgrade-rehearsals/powerx-home-window-YYYYMMDD-HHMM
upgrade() {
  sudo sh scripts/apps.sh upgrade "$INSTANCE" --state "$STATE" "$@"
}
upgrade inventory
upgrade status
```

`inventory` 从运行容器读取前后端完整 ID 和源码 SHA。`status` 执行只读 Core 状态检查。每次维护用一个新的私有状态目录，停写前检查磁盘空间。分阶段运行下列命令，每步成功后检查输出：

```sh
upgrade freeze --confirm "$INSTANCE"
upgrade backup --confirm "$INSTANCE"
upgrade plan --confirm "$INSTANCE" \
  --backend "$TARGET_BACKEND_IMAGE_ID" --web "$TARGET_WEB_IMAGE_ID" --target-sha "$TARGET_SHA"
upgrade apply --confirm "$INSTANCE" \
  --backend "$TARGET_BACKEND_IMAGE_ID" --web "$TARGET_WEB_IMAGE_ID" --target-sha "$TARGET_SHA" \
  --expected-plan "$FINAL_PLAN_HASH"
```

- `freeze` 停网关、前端和后端，核对数据网络仅剩 PostgreSQL 和 Redis。调用前在原入口进入维护。
- `backup` 要求两个数据容器正常退出后冷备 PostgreSQL、Redis 持久化文件、配置和密钥、运行目录、快照、后端归档及原镜像对。备份也保存当前部署文件和可见 Marketplace CA。校验清单在 `backup/backup.json`。
- `plan` 校验备份，启动两个数据容器，以固定目标镜像计算计划。取本次 `plan.json` 的 `result.plan_hash` 作为 `FINAL_PLAN_HASH`。
- `apply` 再核对一致备份、两套镜像、停写和实时计划，使用同一个计划哈希迁移。结果在 `apply.json`。异常或不明确的结果会保留维护状态，并禁止重复执行。只有核对迁移成功后才可安排成对启动目标镜像。

迁移期间需要回退时，在源容器仍为原有镜像对并继续停写的情况下执行：

```sh
upgrade restore --confirm "$INSTANCE"
upgrade status
```

恢复从同一份冷备提取到同盘新目录，保留被替换的数据目录供核对，启动数据服务并保留应用停写。共享网关、Compose 和 CA 沿用备份时的设置。目标应用镜像的成对切换和恢复流量属于后续维护步骤。

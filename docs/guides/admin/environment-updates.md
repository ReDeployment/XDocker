# 每台主机的工作环境与系统更新

## 安装时选择工作环境

工作站根目录与 XDocker 代码目录、管理端私有状态目录分开。新安装可执行以下三种命令之一。示例里的 `STATE` 是原生管理端私有状态目录，`PYTHON` 指向已安装管理端依赖的 Python。以下命令仅示意安装步骤，现有实例先核对登记、运行版本与备份。

```sh
"$PYTHON" -B scripts/admin-native.py init --state "$STATE"
"$PYTHON" -B scripts/admin-native.py init --state "$STATE" --interactive
"$PYTHON" -B scripts/admin-native.py init --state "$STATE" --workspace-root "$HOME" --prepare-directories
```

已有工作站先按原有约定读取。新装时，若当前用户已有 workspace 且 /data/workspace 不存在，推荐用户主目录。若 /data 已挂载或已有 /data/workspace，推荐 /data。其余普通用户默认使用主目录。根目录必须为规范的绝对路径，不能通过软链接或隐藏目录访问。使用独立磁盘时先核对真实挂载，防止在未挂载时把文件写入系统盘。

在「工作环境 → 存储体检」核对 Linux 或 WSL2、各目录所在挂载点、文件系统类型和当前权限。检查仅读取当前状态，缺失目录显示上级挂载。重启后需重新核对挂载与文件是否保留。

默认只保存配置。显式加 `--prepare-directories` 才创建缺失目录，保留原有权限和内容。先建好并核实根目录。构建根须为运行用户独占的 0700 目录。工作环境文件为 `$STATE/workstation/environment.json`，目录 0700，文件 0600。初始化不会打开调度、配置服务、改项目登记或打开清理策略。

| 用途 | root 为 /home/apple 时的示例 | 配置键 |
|---|---|---|
| 长期源码 | /home/apple/workspace | workspace |
| 任务工作树 | /home/apple/worktrees | worktrees |
| 运行目录 | /home/apple/runtime | runtime |
| 构建与缓存 | /home/apple/runtime/home-build-1000 | build |
| 备份 | /home/apple/backups | backups |
| 迁移资料 | /home/apple/backups/migrations | migrations |

需要分盘时使用 `--environment-file` 指定本机 JSON。相对路径按 root 展开，绝对路径独立。省略 build 会跟随 runtime，省略 migrations 会跟随 backups。UID 从运行账户读取。

```json
{"root":"/home/apple","paths":{"workspace":"workspace","build":"/mnt/build/home-build-{uid}"}}
```

## 调整运行中的目录

1. 原生节点的主机管理员先核对现有构建节点、标准目录、挂载、占用和使用者。旧版已启用的工作站第一次执行 `environment` 时保留旧布局和匹配的 build-node.json 构建路径。新目标由管理员在主机准备好并按用途授权。此前已授权路径继续有效。
2. 在「系统管理 → 工作环境 → 调整目录」选取已授权的根目录，必要时单独输入各用途路径。只有开放原生操作的实例允许写入。查看变更预览，确认旧位置、新位置和阻塞项。运行中或排队中的任务、未释放的引用、源码保护、盘点和待处理隔离项会阻止切换。变更前重新核对路径身份和配置版本。
3. 确认后，新构建、监测、盘点和体检读取新布局。旧报告失效，已启用的工作站排队做一次仅体检的盘点。原登记、受托的项目运行目录、已有备份范围和挂载保持原样。源码保护与代码同步的独立授权仍须分别核实。旧路径的制品、回退版本和待交接记录应继续保留。
4. 回退时进入「配置历史」，选择原配置，重新预览后确认。最近 20 次配置可查。回退只恢复路径选择，不移动新旧文件。不能访问旧路径时先恢复挂载。实际数据移动、服务重配和清理另行安排。

```sh
"$PYTHON" -B scripts/admin-native.py environment --state "$STATE" \
  --allow-root /srv/xdocker --allow-path build=/mnt/build/home-build-1000
```

请保持 build-node.json 的 state 与本实例一致。runtime 供旧节点使用，新节点读取环境配置里的 build。直接调度且状态目录在仓库外时，给 workstation-run.py 传 `--state "$STATE/workstation"`。已有物理盘标记继续生效，跨盘调整后须复核。选择 `auto` 时按构建根的 Linux 块设备采样。内核无法提供设备或压力指标时保持暂停。

## WSL2 与 naco-airside 接入

先核对 `findmnt -T "$HOME"`、`findmnt -T "$STATE"`、块设备、/proc/pressure/io、cgroup v2 的 cpu 与 memory、systemd 用户会话和实际 slice 限额。WSL2 的 Linux 主目录可以使用发行版的 ext4 存储。挂载现状不能证明重启后的服务与数据已经复验。维护窗口内应对比重启前后的路径、版本、项目数、健康结果和网关计划。没有 Docker 权限时，原生服务和单元生成器可使用 `--without-docker`。容器挂载无法核实的项目应保留，不能据此放行清理。旧的提权探针只认识原先授权的路径，其他目录仅使用当前用户可见证据，受限项保持待核实。

- 以 `naco-airside` 作为项目和调度标识。在项目管理核对实际主仓、集成分支、工作树、入口、服务、使用者与项目授权。源码例如 `<workspace>/naco-airside`，任务树例如 `<worktrees>/naco-airside/<任务>`。独立部署登记在 XDocker 的 `data/standalone/naco-airside/instances/default/`，运行根为 `<runtime>/naco-airside/`。历史路径沿用现场值。
- 在「任务调度 → 调度设置」添加项目策略。由项目维护者核实项目自己的构建、测试和交接命令。先用 `xdocker-build run --node office --project naco-airside --kind test --ref <已确认提交> --list` 复核快照，office 为本机已配置的节点名。检查 [构建节点](xdocker-build.md) 后再提交实际命令。只申请一次调度，沿用 XDOCKER_JOB_ID 和 [资源回执](resource-lifecycle.md)。
- 验收时核对实际项目、提交、构建节点、产物、盘点与体检。接入约定不授予移动项目、重配服务或删除资源的权限。

## 页面升级

「系统管理 → 系统更新」按实例选择正式版、预发布版、开发版或完整固定提交。默认每六小时检查并提示。也可只手动检查、自动下载或按主机本地时间自动安装。维护窗口按整点定义，允许跨午夜。安装会短暂重启管理端，同一服务控制组中的网关可能短暂中断。

登录后，点击页头的版本号可直接打开「系统更新」。例如 Beta 3 表示签名清单中的预发布渠道和序号 3。缺少匹配的签名版本信息时显示当前提交短号，完整提交号在「版本详情」中。发现可用更新时，页头显示目标版本，侧栏同步标记。页头读取本机更新状态，点击「检查更新」才会主动请求更新器检查渠道。

「可用版本」显示当前版本、当前渠道最新可用版本、来源和检查计划。时间按浏览器本地时区显示，维护时段按主机当地时间执行。下次检查按上次成功检查加 6 小时估算，实际执行取决于更新器唤醒和主机可用性。手动检查、回退暂停及更新器离线时不承诺检查时间。进度按请求、更新器和维护状态显示，短阶段可能在两次轮询之间完成。默认原生实例仅在更新配置与本机状态目录匹配时识别来源，其他来源若缺少信息则标为未提供。

每台主机由独立的更新器读取请求。未配置更新器时页面只读。更新器使用固定仓库 ReDeployment/XDocker 最近 100 个公开 GitHub Releases，或主机配置的本地签名包目录。私有分发需由受信任的渠道把签名包放进本地目录。普通分支提交不能直接安装。GitHub 的签名发布任务默认关闭。须先审核保护分支和 xdocker-signed-releases 环境，限制能部署的引用，配置审批人和专用环境密钥 XDOCKER_SIGNING_KEY。另行获准后才可把仓库变量 XDOCKER_SIGNED_RELEASES 设为 enabled。main 验证并发布双架构镜像后可签发正式包，develop 与 release 或 release/* 验证成功后仅签发原生开发版与预发布版。使用 GitHub run ID 作为序号，签名说明取提交标题。只允许满足无迁移协议、旧版可回退的变更通过环境审批。

### 签名包格式

发布维护者先独立验收不可变提交、依赖、迁移兼容性以及可选的多平台 Admin 镜像。只允许无需数据迁移且兼容旧版本的发布使用本协议。签名工具从 Git 对象读取白名单文件。通过受控密钥环境注入 XDOCKER_SIGNING_KEY（Base64 编码的原始 Ed25519 私钥），不要写入配置、日志或命令参数。各渠道共享严格递增的正整数发布序号。正式版、预发布版和开发版的渠道值分别是 stable、beta 和 development。

```sh
"$PYTHON" -B scripts/xdocker_release.py --sha "$VERIFIED_SHA" --channel stable \
  --sequence "$SEQUENCE" --image "$VERIFIED_IMAGE_DIGEST" --out "$NEW_OUTPUT"
```

原生发行可省略 --image。镜像须为 ghcr.io/redeployment/xdocker-admin 的固定 sha256 摘要，带同一提交的 OCI revision 标签。输出 release.json、xdocker-native.zip 和对应标签名 `xdocker-<渠道>-<序号>-<完整提交>`。本地源按标签名建目录放入这两个文件。上传和使用发布密钥须另行授权。不要覆盖已发布包或重用同一提交的不同清单。

### 独立主机更新器

更新器使用独立的、已审查的 XDocker 工具路径和 Python 环境，不能指向会切换的 current。以部署用户运行，禁止 root。配置文件 0600，放在网页状态目录之外。state 和 store 是两个互不包含的私有绝对目录。下例为专用原生安装，使用用户级 systemd，检查模式不允许安装。

```json
{
  "kind":"native", "state":"/srv/xdocker/state", "store":"/srv/xdocker/releases",
  "publicKey":"替换为独立核对过的32字节原始公钥的Base64编码",
  "port":19081, "unit":"xdocker-admin.service", "scope":"user",
  "allowInstall":false, "feed":"/srv/xdocker/feed"
}
```

- 省略 feed 使用公开 GitHub Releases。系统单元使用 scope 为 system，仅支持已授权非交互重启指定单元的账户。已启用原生网关时补上 `"gateway":{"listen":"192.0.2.10","port":80,"host":"xdocker.office.test"}`，按实际登记替换。更新器以监听地址访问默认站点，比对网关计划。管理域名使用 HTTP 直通时，填写 host 还会单独验证该域名转发的管理版本。
- 仅在新建的受管安装中，用 `"$PYTHON" -IB "$TOOLS/scripts/xdocker_update.py" --profile "$PROFILE" --bootstrap "$BASELINE"` 导入已签名基线包。原生安装通过 `<store>/current/scripts/admin-native.py` 执行 init 和 serve，启动脚本用稳定的 current 绝对路径，依赖环境和状态在版本目录之外。直接运行 Git 工作树的旧实例须先制定迁移方案，保留旧检出、私有配置、身份和服务单元。见下节。
- Docker 使用 kind 为 docker，checkout 为实际部署根，state 为其 data/admin，port 为实际回环端口。先核对现有 services/admin/.env 中 ADMIN_IMAGE 已锁定签名基线摘要，ADMIN_DEPLOY_REVISION 是同一完整提交。bootstrap 只校验与缓存基线，不重建容器。正式切换调用原有 hosting.sh，仅作用于 admin，保留其他服务与卷。
- 用独立的 systemd 用户定时器，每分钟执行一次 `"$PYTHON" -IB "$TOOLS/scripts/xdocker_update.py" --profile "$PROFILE"`。更新器心跳超过 5 分钟或实际健康版本不符时页面禁写。先核实公钥、基线、更新源、版本、空间、单元和恢复能力，再由主机管理员决定是否打开 allowInstall。没有定时器时，页面请求留在队列，超过 15 分钟失效。

### 首次接入已有原生实例

先核对原服务单元、网关计划、全部项目健康、状态目录、依赖和干净的固定提交。备份并验证旧单元、私有状态、SQLite 一致性、网关配置及所需的恢复材料。只在已批准的维护窗口执行以下操作。

1. 确认独立更新工具和原生依赖匹配。在可控环境校验基线签名和解包结果，预演原登记在新版本下的兼容性。使用与原实例相同的用户和原状态目录。系统单元默认使用非交互 systemctl。仅当主机已经授权指定单元的非交互重启时，可在主机私有配置中设置 scope 为 system、sudoRestart 为 true。工具不会修改 sudoers。
2. 停止更新定时器与原单元，保留旧 checkout 及注册信息。用 `"$PYTHON" -IB "$TOOLS/scripts/xdocker_update.py" --profile "$PROFILE" --bootstrap "$BASELINE" --adopt-from "$OLD_SHA"`。接管会拒绝运行中的单元、错误提交、未提交修改、依赖变化、活动任务或已有接管记录。核对 store 下 adoption.json 及其备份路径。
3. 通过原单元的覆盖配置，将 WorkingDirectory 和 ExecStart 中的检出根替换为稳定的 current 绝对路径。保留原端口、域名、配置、用户与启动参数。启动后核对版本响应头、项目、网关指纹与全部入口，确认再启用定时器。安装包目录与独立更新工具须分开。用户单元样例 scripts/xdocker-update.service 和 scripts/xdocker-update.timer 使用 ~/.local/share/xdocker-updater 下的 tools 和 venv 及 ~/.config/xdocker/update.json。
4. 首次接管失败时保持更新器与管理端停止，核对旧代码和数据兼容性。用同一更新器和配置执行 `--undo-adoption` 仅恢复旧检出登记。恢复旧单元并复验，必要时按一致性备份方案恢复状态，不能覆盖新增记录。后续版本切换优先使用更新页面的上一版回退。

### 切换与恢复

检查包签名、提交、依赖摘要和安装目录完整性。更新前核实任务、引用、后台操作、服务版本及可选的网关指纹。维护期间暂停管理端写操作和新调度。更新器在 store 下新建私有 before-* 目录，用 SQLite 在线备份管理库并保留切换配置。业务数据不进入发行包。保留旧版本和切换日志 switch.json，切换后复验管理端版本与网关计划。

健康检查失败时恢复上个受管版本，不覆盖业务数据。中断后更新器优先处理未完成日志。回退失败时保留维护标记，先恢复旧安装并核验服务，再处理日志和维护标记。回退后自动安装暂停，重新保存策略才恢复。手动回退只可选上一版本。升级工具、依赖变化、部署方式变化和数据迁移均需独立维护窗口。

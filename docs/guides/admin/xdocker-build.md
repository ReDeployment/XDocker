# xdocker-build · 项目构建入口

让项目提供编译、测试、打包的实际命令，XDocker 负责选定节点上的排队、限额和记录。终端、IDE、CI、Codex、Claude Code、AGY 都可以通过相同的命令行发起任务。前提是该工具允许执行命令，能找到客户端并访问节点。来源标签只用于查找记录，不能证明调用者身份或对应工具已经通过验收。

```text
项目任务或人工命令
    ↓
xdocker-build 客户端  →  读取本机节点设置、生成 Git 快照
    ↓ SSH 或明确选择的本机 Linux 节点
xdocker_build_node.py  →  验证主机、请求已有工作站队列
    ↓ 获得名额，返回就绪信号
客户端发送快照  →  校验、隔离执行、导出产物、回收目录
    ↓
原命令输出和退出码  +  XDocker 的任务队列与资源用量
```

每个节点有自己的资源预算。连接同一节点、同一服务用户和同一调度目录的任务共享队列。切换节点需要明确选择，不自动转移失败的任务。项目和执行命令需可信，Linux 控制组负责资源限额，任务仍能访问执行用户拥有的文件与网络。

## 在后台管理构建

打开「开发工作站 → 任务调度 → 调度设置」。需要 Linux 原生实例、已启用的工作站、服务用户私有的 build-node.json 和匹配的状态目录。未开放原生操作时只能查看。配置使用控制台原有登录、请求来源及 CSRF 验证，保存后可在操作记录中查找 build-config 操作。

| 分区 | 用法 |
|---|---|
| 构建节点（#workstation/nodes） | 查看本机主机名、构建空间、全工作站执行与排队数量、各类型的资源阻塞原因。点「刷新状态」更新当前读数。每台主机在自身的控制台管理 |
| 调整节点 | 接收或暂停新的快照和纳入管理的本机提交，选择允许的类型，设置排队上限。不会中止已排队或正在执行的任务 |
| 接入客户端 | 为 SSH 或本机 Linux 客户端生成 build.json 片段。在发起任务的机器上合并配置，运行 doctor 核对节点。控制台不会远程改客户端或探测其他节点 |
| 项目策略（#workstation/projects） | 显示已配置策略和工作站任务记录的并集。出现历史记录仅说明该项目名被调度过。点「新增项目策略」可提前配置尚无记录的项目 |
| 调整组策略 | 先在「项目策略」选择一个项目组。可跟随节点、限制类型及排队时长，或暂停接收。只作用于新提交，原本独立的本机任务仍按原规则执行 |
| 调整策略 | 对区分大小写的项目名选择适用范围，设置开关、类型和排队上限。移除策略时快照沿用节点和组限制，本机调度恢复只受工作站资源限制，历史记录保留 |
| 生成任务文件 | 按项目、任务、类型、目录和参数数组生成 JSON 形式的 YAML。只在浏览器预览，按下文合并进项目并审查，先用 --list 检查。命令不会发给后台 |

默认接收四类任务，不增加排队时限。节点、所属项目组和项目均须允许该类型。排队上限留空即不额外限制，填 0 只尝试一次，最大 86400 秒。实际采用客户端、节点、项目组和项目中最短的时限。例如客户端等待 1800 秒，节点上限 300 秒，项目上限 60 秒，则最多等 60 秒。排队超时仍返回 124。

组策略与组成员共同保存在本机登记库的 `registry_meta` 中，按当前任务标识与登记项目关联关系查找。没有单独设置组策略时沿用已有行为。更换分组或调整别名后，新提交可能适用不同的组策略。

节点和项目配置保存在当前工作站 usage.sqlite3 的 settings 第 2 项，纳入管理的本机项目名列表在第 3 项。两者在同一事务内写入，不改变表结构。全局限制独立保存在第 1 项。保存会校验版本，遇到冲突请关闭弹窗并刷新后核对。节点在申请名额前读取最新配置，暂停、类型不允许或配置损坏时退出 125，不上传快照、不登记新任务。暂停整个节点时 doctor 会返回非零，jobs 仍可查询。资源压力造成的暂缓则由原队列负责等待。

这些配置用于协调可信项目。项目名由调用方提供，可通过 --project 指定，不能充当权限凭证。直接使用 workstation-run.py 的任务需按项目明确纳入。原生定时源码备份和恢复继续按工作站资源预算调度。未经过调度器的命令不受这些开关影响。在「任务调度 → 调度设置 → 全局限制」管理 CPU、内存、磁盘保护与并发数。

## 已有项目工具怎样接入

打开「任务调度 → 调度设置 → 项目策略 → 调整策略」。选「仅 xdocker-build 快照」保留原有行为。选「快照 + 本机调度」后，同名项目通过 scripts/workstation-run.py 提交的前台任务也遵守节点、所属组和项目规则，包括通过 SSH 提交的这类任务。原先已经排队的任务保持原有时限。

两种入口使用同一个调度器，按项目名精确匹配，不根据目录或来源推断。项目工具继续负责自己的隔离、校验和回收。作用范围内的任务在登记前检查一次开关、类型和时限。被拒绝时没有任务记录，须保留客户端错误。命令的来源文字来自调用方，列表展示保留期内的历史来源，不能证明客户端版本或接入状态。

### PowerX Core 项目命令

已安装 PowerX 项目工具的开发机使用 `powerx-build`。它选择 Core 的源码目录、编译命令与校验步骤，调用 `xdocker-build` 1.1.0 或更新版本提交一次任务。XDocker 客户端负责读取节点设置、生成快照和提交任务。Linux 节点负责排队、资源限制、执行和回收。单独安装 XDocker 客户端不会安装 PowerX 的项目工具。

在 PowerX Core 的 Git 仓库中，先核对节点和快照，再按需要执行。下例的构建使用当前提交。正式交付请指定已经核准的完整提交号。

```sh
powerx-build doctor
powerx-build run --task build --ref HEAD --list
powerx-build run --task build --ref HEAD
powerx-build jobs --limit 5
```

| 项目命令 | XDocker 任务类型 | 行为 |
|---|---|---|
| `powerx-build test` | test | 默认执行存储预算单元测试，支持传入 Go 测试参数。全树测试或竞态检测等重型请求使用 build |
| `powerx-build web-test`、`powerx-build pg-test` | build | 管理端安装依赖后测试，或在已授权的情况下运行隔离数据库测试。后者会创建临时容器 |
| `powerx-build build`、`powerx-build web-build` | build | 后端或管理端试编译，不切换实例 |
| `powerx-build package COMMIT RELEASE_ID`、`powerx-build web-package COMMIT RELEASE_ID` | pack | 从指定提交打包并生成校验值，不自动发布 |
| `powerx-build dev-build`、`powerx-build dev-web-build` | build | 为已有开发实例更新流程准备工作区产物，使用八位标识 |

`powerx-build build HEAD` 和 `powerx-build run --task build --ref HEAD` 使用同一条路径。这里的任务名由项目工具解析。直接执行 `xdocker-build run --task` 仍需仓库提供 .xdocker/build.yaml。不要再用另一个调度命令包裹 powerx-build。

在「开发工作站 → 任务调度 → 任务队列」核对项目 PowerX 和来源 powerx-build。通过 `--source` 或 XDOCKER_BUILD_SOURCE 指定来源时，记录显示指定值。来源不会改变项目归属。节点拒绝、排队超时和命令失败都直接返回给调用方。

已迁移的开发机保留旧名 `powerx-home` 指向同一程序，兼容旧脚本的调用和产物校验。实例状态、切换和回滚继续由 Core 的开发脚本处理，只有需要构建的步骤排队。节点别名只在部署配置中选择。

### PowerX 对照表

| 使用场景 | 项目策略匹配项 | 入口与验收 |
|---|---|---|
| Core 后端或管理端 | PowerX | 使用 powerx-build，保留项目的缓存锁、版本、磁盘检查和打包校验。直接调用旧的通用 home-build 不会自动排队 |
| Framework 发布页编译工具 | PowerXPlugin | 采用此调度约定的 publisher-bootstrap 直接申请 build，等待不超过原来的 120 秒 |
| 已接入的独立插件开发构建 | 工具传入的插件 ID | px-plugin 直接申请 build。先核对已安装版本和项目登记，不能用仓库名代替插件 ID |
| 插件发布打包 | 每个插件各自的 PluginID | px-plugin 申请 pack。单独配置 PowerXPlugin 不会覆盖所有插件 |
| 插件产物归档 | 以对应工具实际传入的项目名为准 | 某些版本用 PowerXPlugin 申请 backup。限制类型时保留需要的归档能力 |

1. 在「任务调度 → 任务队列」核对真实项目名和来源。先用无业务影响的独立项目名验收暂停、允许和回读，再为确有需要的项目开启本机调度。每个插件按实际项目名独立设置。
2. 工具已有调度时复用有效的 XDOCKER_JOB_ID 和对应控制组，禁止在外层重复套用 xdocker-build。即使子进程丢失环境变量，调度器也会检查所在控制组并拒绝嵌套。系统服务和容器生命周期继续由原项目管理。
3. 回退时先把已启用的本机策略切回「仅 xdocker-build 快照」，核对队列和进行中的任务，再恢复旧版本。旧节点不支持新策略和短目录请求。

### 兼容已有的八位产物目录

客户端 1.1.0 起可为依赖八位标识的工具显式传入 `--artifact-layout short`。先同步支持该模式的节点与客户端。旧节点会在源码传输前拒绝该请求。默认 standard 保持完整调度号。

短目录模式使用相同的八位随机标识生成 job.标识 和 artifacts-标识，兼容使用 TMPDIR 尾段生成开发版本号的工具。成功且有产物时额外输出旧入口读取的 `Home artifacts:` 行。完整任务号仍在 XDOCKER_JOB_ID 和 .xdocker-receipt.json 中。不同标识不可混用。此选项不执行应用切换，不改变凭据过滤、产物校验和符号链接限制。

## 已配置节点后如何使用

在项目 Git 仓库里运行。以下前三项只读。第四项只在客户端列出文件和清单摘要，不连接节点。

```sh
xdocker-build node list
xdocker-build doctor
xdocker-build jobs --project XDocker --limit 10
xdocker-build run --task check-cli --list
xdocker-build run --task check-cli
```

最后两条使用 XDocker 自带的 [项目任务](../../../.xdocker/build.yaml)。只发送 scripts 目录，检查三份脚本的语法及调度编号。执行后在「开发工作站 → 任务调度 → 任务队列」按项目和编号核对结果。

通用项目支持直接传参数。例如在 Go 仓库中，先确认所选目录包含完整依赖定义，重型测试使用 build。

```sh
xdocker-build run --dir backend --list
xdocker-build run --dir backend --kind test -- go test ./internal/example
xdocker-build run --kind build -- go build ./...
xdocker-build run --kind pack --ref HEAD -- sh -ec 'go build -o "$XDOCKER_BUILD_OUT/server" ./cmd/server'
```

| 命令或选项 | 行为 |
|---|---|
| `node list [--json]` | 读取客户端配置，星号表示默认节点 |
| `doctor [--node NAME] [--json]` | 检查主机名、协议、调度启用状态、采样、资源配置和构建空间。当前负载是否允许各类任务见 blocked，最终额度仍在实际执行前核验 |
| `jobs [--node NAME] [--project NAME] [--limit N] [--json]` | 读取对应节点的登记记录，运行中优先，默认 20 项，可选 1 到 100。JSON 含完整编号、时间、退出码及用量 |
| `run --task NAME` | 显式选择项目任务，不能另传目录、类型或命令 |
| `run --kind KIND -- COMMAND [ARGS...]` | 不经隐式 shell 执行。允许 build、test、pack、backup。正常的备份和恢复沿用专用入口，快照目录不包含业务数据 |
| `--project NAME` | 覆盖项目名。默认依次取项目配置、Git 根目录名 |
| `--source NAME` | 覆盖 XDOCKER_BUILD_SOURCE，默认 terminal。名称限 80 字符，以字母、数字或下划线开头，其余还可含点、加号、@、短横线 |
| `--dir DIR` | Git 根目录内的子目录，同时决定快照范围和执行目录。默认整个仓库 |
| `--ref REV` | 只使用指定提交中的项目配置及源码。默认工作区包含修改和部分未跟踪源码，working@ 表示基线。正式构建传已核准的完整提交号 |
| `--list` | 预览筛选结果。提交前重新生成快照，请核对摘要是否一致 |
| `--node NAME` | 在本机登记的节点中选择。项目里的 node 只检查匹配，不能定义地址或偷偷切换目标 |
| `--artifact-layout standard 或 short` | 默认以完整调度号命名，short 用于要求八位任务标识的工具 |
| `--wait SECONDS` | 默认排队最多 1800 秒，0 表示只尝试一次。执行时间不计入排队超时 |

## 在项目里声明任务

仓库根的 `.xdocker/build.yaml` 可选。下例采用普通 YAML，客户端需已安装 PyYAML。自带示例使用 JSON 形式的 YAML，可直接用 Python 标准库读取。建议使用参数数组，字符串形式按 shell 引号规则拆成参数，不自动展开变量或管道。

```yaml
project: example
tasks:
  build:
    kind: build
    command: ["make", "build-local"]
  check:
    kind: test
    dir: backend
    command: ["go", "test", "./internal/example"]
```

配置只接受 project、可选的 node 和 tasks。每个任务只接受 kind、command、可选的 dir。项目内部选择已有的实际构建命令，禁止再次调用 xdocker-build 或 workstation-run.py。构建进程获得 XDOCKER_JOB_ID，外部工具不得自行设置。需要识别来源时，可以使用 `xdocker-build run --source ci --task check`。

**PowerX 接入边界**　Core 维护 Core 本身的编译、校验和打包。Framework 维护插件公共工具，插件维护自身任务。已有专用入口可在项目维护者确认后将一次执行交给 XDocker，保持原有参数、缓存和发布校验。控制台不会自动改写 Make、项目命令、px-plugin、现有 SSH 脚本或 AI 工具配置。直接执行的命令仍可绕过排队。不要包裹已经调度过的入口、持久服务或自动创建额外环境的测试。

## 第一次安装

1. 节点先按[工作站指南](workstation.md)启用现有 Linux 原生采集与用户控制组。需要 Python 3.11+、Git、systemd、可用的同一服务用户。使用当前版本的 XDocker 仓库，保留 scripts 与 services/admin 的相对位置。无需新增监听端口或数据库服务。
2. 构建节点以该用户创建 `~/.config/xdocker/build-node.json`，权限 0600。state 指向**已有**的原生工作站状态目录，runtime 是该用户的私有构建根，两者须为实际绝对目录、权限 0700。已初始化[工作环境](environment-updates.md)的节点以 build 为准，配置只需保留 state。旧节点继续读取 runtime，版本回退前应核对该值。节点自行设定目录，客户端无法传入。示例中的路径请按实际部署替换，{uid} 会展开为执行用户编号。

```json
{
  "state": "/srv/xdocker/data/native-admin/workstation",
  "runtime": "/srv/build-{uid}"
}
```

3. 客户端需要 Python 3.9+、Git，远程访问还需要 SSH。在客户端安装同版本的单文件命令，将其所在目录加入 PATH。先保存任何已存在的安装和配置。

```sh
mkdir -p "$HOME/.local/bin" "$HOME/.config/xdocker"
install -m 755 scripts/xdocker-build "$HOME/.local/bin/xdocker-build"
```

4. 客户端的 `~/.config/xdocker/build.json` 由当前用户持有，建议 0600。也可用 XDOCKER_BUILD_CONFIG 指向另一个绝对路径。示例中的 lab 是任意别名，ssh 是已有的 SSH 主机别名。确认主机密钥和免交互认证均已配置，hostname 必须匹配节点实际主机名，checkout 是节点上的 XDocker 根目录。运行 doctor 再提交任务。

```json
{
  "default": "lab",
  "nodes": {
    "lab": {
      "ssh": "build-host",
      "hostname": "build-01",
      "checkout": "/srv/xdocker"
    }
  }
}
```

在同一 Linux 节点的终端使用时，单独配置该客户端，将 ssh 字段换成 `"local": true`。本机模式也要检查主机和队列，不会在 Mac 上启动构建。

## 快照、回执与异常

- 客户端在内存中构造快照，最多 512 MiB、十万项。默认过滤常见密钥、私有配置、缓存、日志、数据库和产物，拒绝符号链接及私钥文本。未跟踪文件按源码后缀筛选。过滤无法识别所有自定义凭据，务必检查清单并缩小范围。依赖跨目录、子模块、特殊文件或大型仓库时，沿用项目已核实的节点端开发入口。
- 获得名额后，节点才接收源文件。进入私有 job.* 目录，核对文件类型、路径、逐文件 SHA-256 及清单摘要。任务在 src 内执行，临时文件使用 TMPDIR。标准输入关闭，输出和错误返回客户端。环境提供 XDOCKER_BUILD_REV、XDOCKER_BUILD_SHA256 和 XDOCKER_BUILD_OUT，同步提供 HOME_BUILD_REV、HOME_BUILD_SHA256、HOME_BUILD_OUT 供过渡。原有 home-build 命令独立保留，不会自动转入队列。
- 成功时只有非空输出目录导出到构建根下，默认使用 artifacts-任务编号，包含 .xdocker-receipt.json 和各文件大小及 SHA-256。只放必要交付内容。导出不代表已部署，不自动清理历史产物。不要把凭据、日志或运行数据放入输出目录。
- 成功、失败和任务现场被占用时，节点在收尾前对 `tmp` 与 `output` 做有限的候选文件核对。成功导出后也记录新路径，按调度号查询。成功且通过检查才收尾独占任务目录。失败或取消时保留现场，按失败保留期在「目录体检与清理 → 目录体检」复核，默认至少 24 小时。任务未走到收尾时用登记记录和后续盘点补查。
- 在「目录体检与清理 → 目录体检 → 体检历史 → 文件追踪」查看历史存量、后续发现和工具回执。文件名只提供核实线索。需要独立保留并允许 XDocker 管理的可丢弃输出，按[临时目录分配和回收规则](temporary-resources.md#托管临时目录)另行分配，不能混入源码或正式制品。
- 原命令退出码正常透传。排队超时会显示「排队超时，未发送快照」并返回 124。节点或回收失败一般为 125，启动错误也可能为 127。SSH 连接故障可能返回 255。失败不换节点、不回退到本机，也不会自动重放。断线后先用 jobs 查状态，再核对任务回执和目录。
- 快照节点自动为独占任务目录、共享 Go 缓存和非空导出产物建立[资源登记](resource-lifecycle.md)。产物导出后还会输出资源编号。进入「开发工作站 → 目录体检与清理 → 目录体检 → 按规范查看 → 按 Workspace 查看 → 核对资源登记」查使用者与归还记录。任务根收尾前另查独占登记和目录身份，失败时保留待核实目录。登记失效或超时不会触发后台删除。
- 任务根下 .home-task.json 记录项目、任务名、工具号、调度号、来源、提交和路径。前台命令结束后检查同组进程、可见文件引用、挂载、systemd 单元及容器引用，发现占用或检查失败时保留现场。使用者按项目策略复查，不据名称或时间批量删除。撤回客户端前先等待使用者退出，恢复之前的命令和配置，保留工作站队列、共享缓存和已有产物。

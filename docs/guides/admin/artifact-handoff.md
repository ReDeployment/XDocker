# 3.4.1 制品移交与回收确认接口 v1

用户入口为「开发工作站 → 目录体检与清理 → 目录体检 → 按规范查看 → 按 Workspace 查看 → 查看制品与版本」。主机执行工具使用 `scripts/xdocker-resource`，不依赖 Codex、Claude、AGY 或其他执行器。已有 `register / acquire / renew / release` 的调用保持不变。

## 先确认边界

1. 在已获调度的构建任务内创建产物。`xdocker-build` 已负责登记。其他工具按[任务回执](resource-lifecycle.md)写入 `.xdocker-receipt.json` 后调用 `"$XDOCKER_RESOURCE_CLI" register artifact "$dir"`。保存 `resource_id`、原始 `job_id`、`tool_id` 和 `revision`。仅有任务号不足以授权移交。
2. 所有借用者归还引用，调度器确认原任务已退出。此后由项目工具在节点本机、原执行 UID 下使用组件专属私有凭据。无需重新申请构建名额，无需保留任务环境。无 XDocker 的项目照常独立维护交付和回退。
3. 项目工具在自己的切换锁下核实文件清单、校验值、运行和回退情况。通用移交支持在同一文件系统内将整个原目录原样改名至已授权根下，保留原回执。不能用复制的目录冒充原目录。XDocker 只核实路径、设备、inode、属主和回执，内容验收由项目完成。
4. 项目负责删除。先检查任务引用、当前、上一和保护版本、实际服务、打开文件、挂载、发布保留与回退要求。删除后再提交确认。确认只记录时间，无删除命令，也不推算物理释放字节。没有回执的历史目录保留复核。

## 节点维护者授权一次

先核对 `~/.config/xdocker/build-node.json`、项目登记和目录。目录已存在且归本机执行用户所有，状态、构建根、版本根和凭据目录权限为 0700。以下命令只在可信任节点运行，示例项目和路径需换成实际已批准的值。维护者在调度任务外操作。

```sh
CLI=/data/workspace/X/XDocker/scripts/xdocker-resource
CLIENT="$HOME/.config/xdocker/example-dev-backend.json"
"$CLI" grant --project Example --instance dev --component backend \
  --root /data/runtime/example/dev/backend/releases --client "$CLIENT"
```

一份凭据仅绑定一个项目、实例、组件、运行根及其设备和 inode。一个根不能重复或嵌套绑定。轮换时保持这些参数和适配器完全相同，使用 `--rotate` 和**新的凭据文件名**，旧凭据立即失效。命令不会覆盖文件。保护 0600 的凭据文件，不放入仓库、源码快照、运行版本、构建回执、日志、命令参数或网页。只传文件名。工作站保存令牌的 SHA-256 摘要。基于可信本机 UID 的运维模型，不能隔离同 UID 下的恶意代码，需要强隔离时按账户隔离。客户端未取得授权时不能用任务号、来源标签或其他项目的凭据代替。

## 项目工具调用

`artifact --client FILE` 从标准输入读取一个 UTF-8 JSON 对象，至多 65536 字节。成功返回一行 JSON，`version=1`。查询不修改记录。先按任务号查询，匹配项目实际保存的路径、编号和摘要。一条任务可能对应多个制品，调用方不能随意取第一项。

```sh
report() { "$CLI" artifact --client "$CLIENT"; }
report <<'JSON'
{"action":"status","job_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}
JSON
report <<'JSON'
{"action":"status","resource_id":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}
JSON
```

`status` 也可传 `release` 版本目录名查询本组件的 `artifacts` 数组。三种查询条件互斥。`status` 不带编号时返回组件、根、修订号 `generation`、最后报告时间和完整 `references`。有资源编号时还返回 `origin` 原目录、`path` 当前或末次目录、`release`、`derived_from`、`released` 任务引用归还时间、`transferred` 移交登记时间和 `removed` 回收确认时间。时间为 UTC Unix 秒，空值表示没有确认。`revision` 取资源登记的源码摘要或版本，不等同于制品摘要。

下面是一条分步骤的示例。不要整段照抄执行。`generation` 取上一次查询或成功响应的值。`request_id` 在组件内唯一，使用 1 至 128 位字母、数字或 `.+_@-`，以字母或数字开头。版本目录名采用同一格式。`origin` 与目标根由系统确定，调用者不能指定任意路径。

```sh
# 项目已核验并完成同一目录的改名。
report <<'JSON'
{"action":"transfer","request_id":"ship-42","generation":0,"resource_id":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","job_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","tool_id":"job.abcd1234","revision":"1111111111111111111111111111111111111111111111111111111111111111","release":"v42"}
JSON

# 切换并验收成功后，原子替换整个组件的版本引用。保留早期没有资源号的版本名。
report <<'JSON'
{"action":"references","request_id":"active-42","generation":1,"current":"v42","previous":"v41","protected":["v39"]}
JSON

# 后续版本已切换，v42 确实不再承担运行、回退或保护用途。
report <<'JSON'
{"action":"references","request_id":"active-49","generation":2,"current":"v49","previous":"v48","protected":["v39"]}
JSON

# 仅在项目工具已执行自身删除并确认成功后调用。
report <<'JSON'
{"action":"removed","request_id":"removed-42","generation":3,"resource_id":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","job_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","tool_id":"job.abcd1234","revision":"1111111111111111111111111111111111111111111111111111111111111111","release":"v42"}
JSON
```

每次 `references` 都要传三个字段，无引用时显式使用 `null`、`null` 和 `[]`。当前和上一不能相同。保护列表可含当前或上一版，最多 256 个不同版本。移交后至少报告一次完整引用，才能确认移除。保留完整项目记录，不能因为登记接口失败再次切换或删除。命令不会更改项目状态或启动服务。

## 3.4.2 Core 与 Framework

节点维护者可为已有项目只读绑定其原生版本记录，使用与上面相同的 `grant` 命令，增加下列选项。每个组件各一份凭据。绑定前核查项目、实际运行目录及实例，不创建实例或改动挂载。

| 适配器 | 参数与目录 | 核验和关联 |
|---|---|---|
| `--observe core` | `--project PowerX --instance dev`，组件为 `backend` 或 `web-admin`，根为 `/data/runtime/powerx-home/dev/<组件>/releases` | 取得共享切换锁，核验 `versions.json`、`protected.json`、`current` 链接和原始回执。沿用制品资源编号。待切换记录存在时暂停 |
| `--observe framework` | `--project <plugin_id> --instance home`，根为 `~/.local/state/px-plugin/home/<plugin_id>/<组件>/code/versions` 或 `/data/runtime/powerx-plugin/home/<plugin_id>/<组件>/code/versions` | 共享锁下核验 `registration.json`、`current`、`keep-<摘要>` 和 `executions/<execution_id>.json`。仅在唯一匹配任务、执行号、目录身份、源码和制品摘要时，将派生制品关联回原任务。构建目录与交付制品使用不同资源编号 |

在 XDocker 每轮排队盘点时同步授权范围。项目可在切换锁释放后立即主动调用同一命令。已绑定原生文件的组件使用 `sync` 代替通用 `references`，避免手工覆盖真实引用。完整请求如下。

```sh
report <<'JSON'
{"action":"sync","generation":0,"request_id":"dev-switch-471"}
JSON
```

`evidence.linked` 仅包含本次新关联的制品编号。已关联、早期无回执或存在歧义的版本可能返回空数组。此时检查 `references` 和登记详情。核对失败沿用原记录，不能凭路径消失自行填充回收时间。客户端收到拒绝时保存待重试事件并保留现场。周期采集与主动调用可能同时发生，使用修订号处理冲突。

任务结束后即可提交，无需等待定时采样。首次有效的 `sync`、`transfer`、`removed` 和 `core-reconcile` 在同一事务中核对凭据所属项目的未归还引用。只在调度号、项目和控制组一致、任务已结束且控制组已无进程时按调度结束时间归还。只读查询、成功重放和修订冲突不会触发归还。上报失败时本次归还也一并回滚。其他项目的借用由原调度链和采集器核实。

若引用已同步但还查不到制品，先保留执行回执，按版本查 `status`。子进程未退出、旧工具缺少回执、同一秒内重建同一摘要或多条回执同时匹配时，先按名称保护。检查完现场后，只重试上报，例如在已登记的插件根目录执行 `px-plugin home sync backend`。不要重跑更新、回退或物理删除。

新版 Framework 执行回执中的 `xdocker_resource_id` 必须与原工作目录编号相同。编号冲突、`registration_pending` 非空或 `xdocker_completion_pending` 为真时拒绝关联，保留原记录待复核。旧回执没有编号时仍须唯一匹配任务、执行号、目录身份、源码和制品摘要。

- **Core** 在 `powerx-build` 和 `home_dev.py` 的更新、回退、保护清单变更完成且释放切换锁后调用 `sync`。`retire` 返回 `removed` 后提交同一资源号的 `removed`。早于本接口且已移交又被回收的开发版，可用 `core-reconcile`，字段为 `generation,request_id,resource_id,job_id,tool_id,revision,update,cleanup`。后两项只接收 `YYYYMMDD-HHMMSS-dev-<32位小写十六进制>` 归档名。严格核对两份已提交的 `switch.json`、恢复链、任务与版本摘要、两个目录确实消失、无保护或活跃引用。使用归档中的实际记录时间，事件另记补录时间。同一更新内即被回收的候选允许两项指向同一归档，要求 `action=update`、`result=unchanged` 或 `restored`、`cleanup=removed` 且候选与清理目标完全一致。仅有 `absent`、缺失记录或结果不符时拒绝。
- **Framework** 在 `buildjob.Create / RecordSource` 主动登记原工作目录和所用缓存。`px-plugin home` 在 `Trace.Finish`、工作目录收尾、调度归还和运行切换完成后调用 `sync`。`cleanup` 确认删除后再调用 `removed`。项目应保留待处理事件。独立 Publisher、未登记插件及其他布局不能凭工具名称自动纳入。

## 重试与异常

| 结果 | 处理 |
|---|---|
| 退出 0，`replayed=true` | 同一请求号、同一内容重试，返回首次成功结果。用 `status` 获取最新状态 |
| 退出 2 | 参数错误，检查命令和子命令 |
| 退出 125，修订冲突 | 读取 `status` 并核实项目实际状态，重建完整请求，使用新请求号。不得盲改修订号覆盖 |
| 退出 125，锁、引用或权限问题 | 不执行后续破坏性操作，保留记录。等待锁和任务退出，核对凭据、回执、组件和受保护版本 |
| 退出 125，目录已替换、校验冲突或记录异常 | 停止操作，由项目和节点维护者分别核实。禁止直写 SQLite、伪造任务或强行清空引用 |
| 连接中断或结果不确定 | 用原请求号和原内容重试，不能重复物理删除。已删除但尚未确认时保留外部回收凭证 |

资源、引用、修订号和成功事件在工作站私有 `resources.sqlite3` 的同一事务中提交。凭据不出现在事件及管理界面。登录管理员只能通过页面查看交付状态，不允许从 HTTP 指定项目路径、发放凭据或伪造回收确认。

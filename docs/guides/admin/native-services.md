# 独立项目接入与原生 XDocker

更新：2026-11-12。项目保留自己的开发、构建及启动方式；XDocker 接入现有地址、监控分组、网页入口与明确授权的常驻服务。保存登记不会运行项目命令，不生成项目 Dockerfile，也不接管其他项目的部署仓库。

## 原生开发入口

XDocker Admin 可以直接运行于 Python/Gunicorn。无需 Docker 构建，也可完全不连接 Docker。先在本地 XDocker checkout 安装依赖并准备独立开发状态：

```sh
python3 -m venv .venv
.venv/bin/pip install -r services/admin/requirements.txt
.venv/bin/python scripts/admin-native.py init --state data/native-admin
.venv/bin/python scripts/admin-native.py serve --state data/native-admin --port 19081 --reload --without-docker
```

打开 `http://127.0.0.1:19081/#service-hub`。令牌只在自己的终端通过 `scripts/admin-native.py token --state data/native-admin` 读取，勿提交或贴到日志。修改前端刷新浏览器，Python 由 Gunicorn reload；依赖改变再更新 venv。没有开启交互式调试器。

状态目录及令牌为 0700/0600，带 checkout 身份标记，不能指向已存在的 Docker Admin 数据库或其他 checkout。原生实例关闭旧的容器任务恢复、备份与观察后台调度，Docker 不可达仍可登录、登记、读指标和入口状态。旧的容器运行操作不从这个原生实例开放。

Ubuntu 长期运行可使用 `serve --collect`，此时每 15 秒的指标采集由 web worker 之外的监督进程运行，重载不会重复启动采集器；需要观察容器时省略 `--without-docker`。macOS 不伪造 Linux 指标，`--collect` 仅在 Linux 接受。原生进程的资源口径及容量仍遵循 [应用资源监控](application-resources.md)。

原生启动不改变仓库的远程开发规则：代码仍在本地修改与验证，获得指定分支推送授权后，服务器同步准确 SHA 再运行；不得把远程临时编辑当成最终修复。

## 登记顺序

「系统管理 → 运行概览」分别列出托管容器和所有登记的网站入口。两个列表各自翻页，每页 8 条，自动刷新保留当前页。未运行的容器排在前面，顶部统计覆盖全部容器。

独立项目显示域名、转发地址和检查结果，无法连接和 HTTP 异常排在前面。打开概览时自动检查一次已启用且目标有效的独立项目入口，也可以点击「检查所有站点」重新检查。常规页面刷新只读取结果。检查由 XDocker 主机请求登记的目标地址和健康路径，域名解析和公网访问仍需单独验证。部署网站显示部署服务名及已有的公网检查结果，未启用的入口只展示登记信息。

### 从项目概览定位问题

打开「系统管理 → 项目管理」的 `/#projects`。旧书签 `/#service-hub/projects` 和 `/#service-hub/overview` 也进入这里。Workspace 用于组织项目，一个主项目可以有多个网站入口和系统服务。项目列表统计全部主项目，未分组、目录待核对和共用目录组只统计已启用项目。共用目录按真实路径去重。停用项目仍可从项目列表查看。

1. 在概览点数字可以直接查看相应项目。「重新体检」最多同时检查 3 个已启用且有目标的入口，并重读主机登记目录、调度和最近盘点。进入页面只读取已有记录，不主动探测业务服务。入口结果保鲜 30 秒，过期仅提示更新，不按当前故障处理。重新盘点和实际备份仍从开发工作站发起。
2. 在「项目列表」按名称、标识、域名、路径、Workspace、类型和状态筛选。点击「详情」或名称查看项目。通过「更多」维护登记、标签和任务关联。不同用途的项目请用可区分的显示名。标识保持稳定，同一工作区中的项目保留独立身份。
3. 「待整改」按优先级列出问题，可筛选问题类型。进入「健康与整改」能查看该项目的全部问题。遇到共用目录先核实独立项目和网站入口的关系。运行目录可能有多个使用者，禁止按目录或相近名称直接归并。归并预览列出涉及的入口和服务。修正登记前记录旧值，必要时编辑改回。修改项目登记可能影响任务归属、构建限制和复核凭据，不能代替搬迁目录或修改脚本。
4. 需要项目负责人处理时，点「生成整改指令」，复制到所选项目会话。只读核对后手动登记进度，再用「重新体检」复核。进度按项目登记版本保留最近 12 条，存于本机受限的 `service-hub/project-followup.json` 并写入操作审计。仅接受预设阶段。登记不会自动发消息、关闭问题、迁移文件或授权清理。
5. 「项目规范」列出当前位置要求和检查口径。可调整 Workspace 识别依据。路径范围和限时例外沿用「目录体检与清理 → 规范与范围」，项目中心没有另一套排除清单。

项目详情支持 `/#projects/detail/<项目标识>/summary`，末段还可用 `source`、`services`、`resources`、`health`。调度按原始任务及已确认别名归集最近 24 小时提交的任务，写入只计有记录的任务。备份按主登记目录的真实位置和有效范围版本匹配双盘快照，盘 1、盘 2 分别按 75 分钟、25 小时核对。匹配快照不保证恢复验证已通过。目录问题仅统计当前盘点中与资源编号、路径一致的待核对项，展示已登记关联与可能归属，点「复核目录」可查明细。缺少报告时显示待核实。

进入「系统管理 → 独立服务」默认显示「系统服务」，可以查看已授权的操作，「操作记录」保留执行结果。所有域名统一在「网站与 HTTPS → 网站入口」管理，分为网站列表和网关配置。旧 `/#service-hub/gateway` 自动跳转至 `/#sites/gateway`。桌面左侧纵向导航，窄屏横向任务导航；只显示当前任务，编辑在弹窗，切换/刷新保留草稿。绑定失效、运行结果未确认及网关回退异常在所有分区外持续显示。

「项目关联」可查看同一登记项目的系统服务、源码目录、任务、读写与构建策略。网站入口沿用归并关系，源码目录可关联多个项目。任务标识精确匹配登记 ID 和入口 ID。形如 `com.powerx.plugin.*` 或 `com.powerx.plugins.*` 的目录名仅在归属唯一时自动关联。多个登记共用该目录时点击「核对关联」，核实任务来源后再指定项目。每个手动别名只能属于一个项目，删除对应行并保存即可解除。移除项目登记或将别名用作新项目 ID 前，先解除相应的手动关联。别名存于登记库元数据，调整立即影响查询汇总，原始记录、网关、服务和备份范围均保持不变。若管理员启用了组策略，改变归属会影响后续提交适用的限制。

### 项目组与关联建议

在 `/#projects/groups` 新建项目组并勾选成员。通过「批量归组」可以将多项移入已有组、新建组或移出当前组。「编辑成员和名称」保存当前选择，取消勾选会将该成员移出。仅空组可删除，删除时一并移除组策略。项目列表支持按组和标签筛选。每个项目至多一个主组，可以有多个标签。分组保留各自的服务和入口。点击「预览归并」并确认后会把多个网站入口归到一个项目，含义与分组不同。移除或合并来源登记前，先移出组并清空标签。

打开 `/#projects/suggestions` 核对建议和依据。仅比较登记目录的本地 Git origin、相同目录、名称以 Workspace 结尾的命名工作空间、项目或插件标识及服务监控分组。不会访问远端或展示 Git 凭据。可以调整建议成员和目标组，已有归属的项目不自动迁移。可忽略建议或恢复已忽略的建议。在 `/#projects/rules` 调整识别条件不会移动已分组项目。

组卡片可打开任务、读写、系统服务、构建策略和源码备份。「备份覆盖」按登记目录与保护清单的路径匹配，有至少一个登记目录具备当前范围的双盘快照才计入覆盖数。多个项目共享目录时，查看保护范围仍只列出该目录一次。恢复验证另行查看。归组不会触发备份、发布或清理。

主组、标签、识别偏好和可选的组策略保存在本机登记库的元数据中。保存时检查版本，冲突后重新读取，原始任务和采样记录保留。工作站用同一登记来查询统计。缓存和临时资源回收可复用此关系，当前不自动回收。

### 项目登记

「项目登记」列出保存过的项目。仅添加 DNS 或 hosts 别名不会生成项目记录。检查连接后，当前配置对应的检查结果和时间会保留显示；超过 30 秒显示上次结果。项目或主机策略变化使记录失效时，需要重新检查。

1. **项目自行启动**：由项目维护者使用自己的开发命令或正式部署流程，确认实际设备、监听地址与端口。目录中存在 Git checkout 不代表已经启动，也不能把文档内的采集副本当运行实例。
2. **主机管理员批准接入地址**：在私有 policy 中登记别名、固定 IP/协议/端口、健康路径和预期 HTTP 状态。HTTP API 只选择已有别名，不接受任意 URL、shell 或 unit。域名不用于后端探测解析；探测不使用系统代理、不跟随重定向、不返回业务响应正文。
3. **保存项目登记**：选择别名、访问域名、可选资源分组及系统服务，记录项目交付方式。启用“纳入下一次网关配置”仅影响待应用配置，不立即改变流量或进程。
4. **检查连接与资源**：检查接入地址，再在「应用资源」选择组件建立分组，用分组标识关联项目。健康结果 30 秒有效，绑定/策略变化后失效。进程存在、HTTP 可达、业务验收是不同结论。
5. **预览/应用网页入口**：核对域名解析、Nginx 监听地址/端口和完整配置，然后明确确认 `xdocker-gateway`。服务继续使用原启动方式。

可信策略示例及项目示例在 [native-services](../../examples/native-services/)。将它们复制到私有目录、替换为真实值，文件设为 0600。原生 init 创建 revision=1 的空策略，首次导入用 revision=2，后续必须加一：

```sh
.venv/bin/python scripts/service-hub.py policy-import --state data/native-admin --file /absolute/private/policy.json
.venv/bin/python scripts/service-hub.py project-register --state data/native-admin --file /absolute/private/project.json
.venv/bin/python scripts/service-hub.py gateway-preview --state data/native-admin
```

policy-import 仅为受信 CLI，不提供网页上传策略入口。JSON 文件用于导入，生效数据写入 SQLite。项目目录仅用于识别，不作为执行或文件读取入口。项目修改也使用 revision+1，同域名和同服务的重复归属被拒绝；与现有已启用 XDocker 网站域名冲突时阻断。监听为通配地址时也会检查转发回环。最多 100 个项目/地址/服务/证书引用。

## SQLite 持久化

`<state>/registry.sqlite3`（0600）保存可信接入地址、服务授权、证书引用、网关设置、项目登记、监控分组与组件绑定、操作回执及实际网关版本。它使用明确的关系表、唯一约束和事务；项目保存、操作意图及结果均先提交数据库。`admin.sqlite3` 继续承载原有 Admin 会话/审计，`host-metrics/history.sqlite3` 承载有界指标历史，避免互相迁移已有数据。Nginx 的实际配置与 pid 仍是运行文件。

旧版 `service-hub/policy.json`、`service-hub/projects.json`、`resources/apps.json` 及网关回执在首次启动时事务迁入。升级前停止使用同一 state 的旧 Admin；迁移保留原文件，并在 `registry-migration/` 保存 SHA-256 对应的私有备份与数据库内收据。损坏数据、重复域名/组件、未知 schema 或迁移后被旧程序改写的 JSON 都阻断启动；不会回退到空配置或双写 JSON。修复或恢复前应保留整份 state 并核对收据。

```sh
.venv/bin/python scripts/service-hub.py registry-status --state data/native-admin
.venv/bin/python scripts/service-hub.py registry-backup --state data/native-admin --file /absolute/private/backups/registry-20261112.sqlite3
```

备份使用 SQLite backup API，可获得一致的数据库副本；目标必须不存在。恢复需要停止 Admin，并连同原迁移收据/源文件核对，不能在线覆盖数据库或只复制正在写入的文件。

交付方式 `external/source/binary/image` 分别记录自行部署、源码构建、二进制或镜像。当前不提供通用“部署”按钮：构建、安装、数据库迁移及版本回退须由对应项目交付明确合同，不能把保存这个字段宣布为已部署。XDocker 的固定入口、健康检查及受控服务操作可在项目完成交付后使用。

## Nginx 原生网关

首版执行器面向 Linux 宿主机 Nginx，使用 `<state>/service-hub/gateway/` 独立 prefix、pid、日志和配置，不改 `/etc/nginx`，不接管已有 Nginx。原有容器网站/FRP 路径继续使用既有 hosting 功能；容器中的 127.0.0.1 不能当作宿主机地址。

网关默认禁用。需要启动它时，主机须已安装 Nginx，在私有 policy 中显式配置 enabled、固定可执行文件、监听 IP 与端口；原生 Admin 启动时再明确加 `--operations`。支持标准 HTTP 80 / HTTPS 443，或开发用高位端口（1024–65535），不开放其他低位端口。`--reload` 与 `--operations` 不可同时使用。主机权限不会被自动扩大，不会自动 sudo 或安装系统软件。

标准入口使用 `http://example.home.test`；80/443 会在页面链接及 HTTPS 跳转中省略。开发配置仍可使用 `http://example.home.test:8088` / HTTPS 8443。应用 plan 已核对后，项目/入口列表提供可点击链接；链接存在不代表 DNS/TLS 或业务验收已完成。域名转发到原地址，保留路径，显式传递 Host、来源协议和 WebSocket Upgrade/Connection，支持开发 HMR；不会关闭项目框架自身的 Host 检查。参考 [Nginx WebSocket 文档](https://nginx.org/en/docs/http/websocket.html)。目标为 HTTPS 时验证上游证书，Ubuntu 使用系统 CA bundle。

TLS 可选引用主机 policy 中的既有 certificate/key 路径和准确域名列表；网页只选择引用，不上传私钥。证书内容纳入计划指纹，`nginx -t` 检查文件及证书/密钥。默认只提供 HTTP，不会申请证书或修改 DNS。HTTPS 的真实握手、域名和到期状态仍需单独验收。

应用前固定当前项目/策略/证书指纹，先 [nginx -t](https://nginx.org/en/docs/switches.html)，成功后才切换配置。应用后通过专用状态路径核对实际加载的 plan marker；命令退出 0 不直接当作入口完成。Linux 上用 pid、进程启动时间、实际可执行文件及 prefix/config 身份验证归属，不向未核对进程发送 reload/quit。

使用 `--operations` 的原生 Admin 重启时，只恢复 SQLite 中上次已确认、且与当前登记及实际配置完全一致的 plan。存在未应用修改、配置漂移、旧 pid 对应进程仍存在或身份不明时停止恢复，Admin 保持可用供人工处理；不会自动发布待应用配置。

检查失败保留原配置；切换失败尝试恢复原文件并重载原 plan，首次启动失败仅退出已确认归属的新 master。失败与回退是否核对均持久记录。超时、身份不明或回退未确认时停止自动动作，不能靠重试或删除 pid 文件绕过。

## 一个项目管理多个网站入口

「项目登记」维护代码目录、交付方式和监控分组，「网站入口」按域名维护转发目标、HTTPS 和连接检查。在「网站入口」点「新增网站入口」即可为已登记项目添加入口。

同一部署过去按 Web、API 分别登记时，在要保留的项目行点「合并项目登记」。页面列出实际代码目录相同的登记，选定后预览域名、目标和已有绑定，确认后这些入口和服务统一显示在保留项目下。已有域名和网关配置沿用原登记。合并后的项目可在「网站入口」按归属筛选和管理。匹配系统服务时会核对项目的每个入口；命中监听地址时会显示对应域名。
代码目录不同的登记也可以由管理员手动归并。在要保留的项目点「手动归并」，选择同一部署下的另一条登记，核对每个网站入口对应的代码目录、地址和服务后确认。项目的各个实际目录都会用于后续服务匹配。


## 系统服务授权

进入「独立服务 → 系统服务」，默认按登记项目显示全部项目。选择「待授权」查看可接入的系统服务。「已发现 · 待授权」来自本机系统级和 XDocker 运行账户用户级 systemd 已加载的服务，页面展示工作目录或监听地址等匹配依据。只有名称线索或证据冲突的服务单独列入「归属待核对」。筛选「待授权」或「待绑定」只显示有明确归属依据的单元。

在开启管理操作的原生 XDocker 后台，可以直接在网页授予只读权限。

1. 在「待授权」找到项目和服务，点该服务的「授权」。在弹窗里核对项目、服务名和匹配依据，并确认是否允许 XDocker 查看状态和最近 100 行日志。
2. 点「确认授权」。后台重新检查主机匹配结果并保存权限，页面切到「待绑定」。取消弹窗即可退出预览。
3. 在该服务行点「核对绑定」，确认项目后点「确认绑定」。回到「已绑定」，点「查看状态」或「查看日志」读取对应内容。

多个服务一起接入时，点「批量授权」，勾选单个服务、整个项目或全部可授权服务，再点「确认授权」。列表只展示归属明确且符合只读授权条件的服务。保存时会重新核对每一项，整批通过才会写入。接着点「批量绑定」核对归属。

「归属待核对」中的用户级服务，如果实际工作目录匹配登记项目，可以点「选择项目并授权」。弹窗列出符合目录条件的项目，项目的登记端口也由该服务监听时会一同显示。手动选定并确认后，XDocker 重新核对项目和主机信息，在同一个事务保存只读授权及绑定。系统级服务及仅有名称或端口线索的待核对项由主机管理员处理。容器的状态和日志在容器服务页查看。

系统级服务需要与主机已批准的监听地址匹配。当前账户的用户级服务也可以按唯一匹配的项目工作目录授权。归属不清时先核对项目登记后刷新。网页只授予 `status` 和 `logs`，已有服务的进程继续运行。需要启停权限时，按下文流程固定服务定义并导入主机策略。

网页授权与私有策略共用 SQLite 服务清单。每次确认授权将策略 revision 加一，网关沿用已应用的配置。后续 CLI 导入会完整替换策略，请先在主机运行 `python3 scripts/service-hub.py status --state <实例状态目录>`，核对 `services` 和 `policy_revision`。撤销时从下一版私有策略中移除对应授权后导入，已有绑定会显示「绑定授权已失效」。

选择「待绑定」可核对已经授权的候选单元。一个项目可以同时有已绑定和待接入的单元，因此不同筛选的计数可能重叠。「未发现匹配」仅指本次 systemd 检查，不能用它判断 Docker、手动进程或远端项目是否运行。主机信息读取不完整时页面标为「发现未完成」，可点刷新重试。只读授权显示「仅查看」，允许的启停或重启动作由主机授权和当前运行开关决定。

在「独立服务 → 系统服务」点「批量绑定」。XDocker 只对主机已授权、尚未绑定的单元查看 systemd 工作目录和本机 TCP 监听地址。每行列出单元、权限、项目和匹配依据。

- XDocker 先解析项目登记目录和服务工作目录的符号链接，再比较实际目录。服务实际监听项目登记地址也可作为依据。归属唯一且线索一致的服务会在「可确认的匹配」中预选，可一次确认。多个项目共用实际目录时，按监听地址区分。找不到实际目录时，继续检查监听地址。
- 只有名称线索、线索冲突或主机未提供足够信息时，项目留空。点击「选择项目」直接从已登记项目中选择。当前归属和推荐项显示在列表前面，项目较多时可按名称、标识或域名筛选。也可以稍后处理。
- 检查按钮上的项数，再点「确认绑定」。保存后回到系统服务列表核对归属；同一项目可绑定多个单元。取消弹窗不会保存。项目通过 Docker、手动进程或远程地址运行时，可以只登记项目入口。

保存只写本实例登记库，沿用现有服务授权。主机授权或项目版本已变化、服务已归属其他项目时，整批拒绝，请关闭窗口、刷新并重新选择。重复保存相同绑定不会增加记录。查看不到某个单元时，先由主机管理员核对私有 policy。旧项目与原单服务接口继续使用项目的主服务，具体单元使用带服务别名的接口。新增绑定不改变网关配置或连接检查记录。

更新已有原生后台时，使用旧配置 `python:native_runtime` 启动的 Gunicorn 主进程已加载业务模块。首次切换到独立配置 `python:native_gunicorn` 需要安排管理服务维护窗口，同属该单元的 Nginx 网关可能短暂中断。后续仅更新 Web 业务模块时可平滑重载 Gunicorn 工作进程，并以批量绑定窗口能读取候选服务验收。

项目自行维护已有 systemd system/user service。主机 policy 登记准确 unit 和 scope，默认只授予 status/logs。例如：

```json
{"scope":"user","unit":"example.service","actions":["status","logs"],"definition_sha256":null}
```

先用 `scripts/service-hub.py service-status --state ... --alias example` 读取 `definition_sha256`。指纹覆盖主 unit 和 drop-in 文件内容；原文和 Environment 不回传。需要 start/stop/restart 时，由管理员在新的 policy revision 显式加入操作并固定这个指纹。NeedDaemonReload 不明确为 no、定义变化、项目/策略变化或最新运行观察不匹配时拒绝写操作。

网页再次输入完整服务单元名确认，执行固定参数数组，通过 systemctl 的非交互权限执行；没有任意命令、kill PID、自动 sudo、daemon-reload、enable 或创建 unit。管理服务自身不可通过这个入口启停。日志最多 100 行/64 KiB，常见凭据脱敏；不能把日志脱敏等同于内容完全无秘密。

操作意图先持久保存，再执行，最后回读实际 active/inactive 状态。同一请求 nonce 返回原回执而不重放；同键不同输入拒绝。超时/重启保存为未确认，不自动重放；系统状态通过仍需业务健康检查。最多保留 200 个操作，到限停止新运行操作，需审查归档策略，不能无限增长或静默淘汰未确认记录。

## XDocker 自身常驻

`scripts/admin-native-unit.py` 只渲染 unit，不安装、不启用。部署方案审核时指定准确 checkout、venv Python、私有 state、用户/组和端口。例如：

```sh
python3 scripts/admin-native-unit.py --checkout /data/workspace/XDocker --state /data/workspace/XDocker/data/native-admin --python /data/workspace/XDocker/.venv/bin/python --user michael --group michael --port 19081
```

取得明确部署授权后再安装到 systemd，先 verify，再启用这一个服务；初次默认没有 `--operations`。修改业务项目或它们的 unit，由对应项目维护者处理。只读盘点、原生启动代码及 fixture 通过都不代表已经在 home-pc-ubuntu 安装。

网关使用 80/443 时，在经过审核的 unit 渲染命令上加 `--operations --gateway-web-ports`，仅授予 `CAP_NET_BIND_SERVICE`，同时将 CapabilityBoundingSet 限制到这一项；仍保持指定普通用户和 NoNewPrivileges。Admin 仍监听 loopback 高位端口。安装/重启自己的 unit 后，核对能力与原网关，再导入新 policy revision、预览并应用标准端口，避免给整台主机降低低位端口保护或让 Admin 以 root 运行。缺少权限时返回 `XD_GATEWAY_BIND_PERMISSION_REQUIRED`，不把它误报为端口占用。

## home-pc-ubuntu 管理访问

正常管理入口为 `http://xdocker.home.test/#service-hub`。连接 VPN 后可直接打开，不需要 SSH 转发。当前 Mac 的 hosts 已补齐该名称，其他设备需要自己的解析或共享内网 DNS。

已部署实例位于 `/data/workspace/XDocker`，systemd 服务为 `xdocker-native.service`，后端保持 loopback 19081，由 HTTP 80 网关转发。unit 使用 `--operations --gateway-web-ports --admin-domain xdocker.home.test`；只信任明确指定的管理域名及原有 localhost，不允许通配符，继续执行 Host、Origin、会话和 CSRF 检查。网关的固定地址/项目登记保存到 SQLite，自身不授予服务启停权限。

登录仍使用该实例自己的管理令牌。首次需要时，在服务器私有终端运行 `scripts/admin-native.py token --state data/native-admin` 读取；令牌不放在域名、URL 或公开配置中。

需要排查时，也可使用备用 SSH 转发，再打开 `http://127.0.0.1:19081/#service-hub`：

```sh
ssh -N -L 19081:127.0.0.1:19081 home-pc-ubuntu-vpn
```

从自己的终端读取登录令牌的命令为：

```sh
ssh home-pc-ubuntu-vpn 'cd /data/workspace/XDocker && .venv/bin/python scripts/admin-native.py token --state data/native-admin'
```

网关使用 `http://scoreboard.home.test`、`http://docs.home.test`，后端仍分别使用 18080、8080。访问设备须将两个域名解析到 home-pc-ubuntu 的 VPN 地址；可使用受管 DNS 或自己设备的 hosts。本次修复补齐当前 Mac 的 hosts；其他设备仍需各自的解析配置或共享内网 DNS。HTTPS 需要另行配置既有证书，登记 443 不等于已开启 TLS。部署状态与实机证据见 [验收记录](../../tasks/native-services-acceptance-20261112.md)。


## PadelU home PC 管理入口

XDocker 登记的目标是 `http://100.100.0.3:15173`，域名 `padelu-admin.home.test`。登记不授予业务服务启停权限。应用连接检查向固定目标发送已登记的 Host；上次失败持久保存并标记检查时间，不把 TCP 可达等同于域名可用。

如果应用返回「host is not allowed」，由 **PadelU 项目维护者**在 `/data/runtime/padelu/dev/conf/development.env` 的 `VITE_ALLOWED_HOSTS` 保留现有域名并追加 `padelu-admin.home.test`，再按该项目流程重启自己的 `padelu-home-web.service`。对应读取位置为 `/data/workspace/PadelU/PadelU/docker/backoffice/frontend/vite.config.*` 中的 `server.allowedHosts`。不要使用允许所有 Host 或代理改写 Host 来绕过检查。

客户端还需将该域名解析到 `100.100.0.3`。完成后应分别检查目标携带 Host 返回 200、网关域名返回 200、登录及开发 WebSocket；应用放行与业务服务重启由 PadelU 项目负责。

## 开机及网关自动恢复（2026-11-15）

原生模式启用 `--operations` 后，XDocker 在独立后台循环中检查自己上次已应用的网关。管理 HTTP 后端和资源采集无需等待 VPN 地址就绪。systemd unit 请求 `network-online.target`；具体 VPN 地址仍由实际监听绑定结果判断，不依赖某种 VPN 软件或改成公开监听。

- 正常每 10 秒核对一次；失败后按 5、10、20、30 秒退避，随后每 30 秒继续检查。VPN 启动耗时数分钟也会继续恢复，停止 XDocker 时循环随服务结束。
- `EADDRNOTAVAIL` 显示为“监听地址尚未就绪”，`EADDRINUSE` 才表示“端口占用”；权限不足和其他绑定失败分别报告。
- 每次恢复仍检查上次应用指纹、活动配置及进程归属。未应用修改、活动文件被更改、未知 PID 或未获网关授权都会阻止自动操作，不能通过重试绕过。只恢复 XDocker 自己的 Nginx，不启动、重启或发布业务项目。
- `网站入口 → 网关配置` 显示自动恢复状态、下次检查时间；等待地址、重试、需要人工核对和状态过期在网站列表及独立服务各分区保持可见。状态单独写入私有 `service-hub/gateway/recovery.json`，不增加数据库 schema。超过 90 秒未更新时显示检查过期。

验收包括地址长时间未就绪后恢复、网关退出后重新启动、未应用修改/未知进程不被接管、错误分类、状态与日志脱敏、真实 Gunicorn 在网关等待期间仍可登录，以及桌面/窄屏状态展示。实机验证可在确认进程归属后仅停止 XDocker 网关，观察后台拉起并核对入口；不需要重启整台服务器或切断实际 VPN。

更新前备份 XDocker registry、活动网关配置及原生 systemd unit。同步固定提交后，重新渲染同一用户、路径、域名和端口授权的 unit，检查后安装、daemon-reload，再重启 XDocker。回退使用部署前固定提交和原 unit；保留业务项目及其数据库，不回滚或删除应用数据。

按需挂载盘的 `.automount` 处于 waiting、对应 `.mount` 处于 inactive 时，表示等待首次目录访问，属于系统已有的挂载策略。存储监控只展示已激活的本地块设备文件系统；不会为了填充容量数据而触发这些挂载，也不会改变 `/etc/fstab`。这类情况不能仅凭“未发现挂载”判断为磁盘故障。

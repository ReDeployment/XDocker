# XDocker 项目终端

从「项目管理 → 项目详情 → 源码与目录 → 打开 AI 执行器」进入。终端嵌在项目页中，使用当前 XDocker 管理会话。先选择运行位置，再选择 Shell 或 AI 工具。核对工作目录，点击「打开」或「恢复会话」。选择 Shell 时只显示命令行。关闭抽屉保留会话，退出工具才结束会话。同一工作站的同一项目一次只允许一个连接。服务或主机重启前先保存工作并退出工具。

Codex 由工作站用户统一配置。在该用户的普通终端确认 `command -v codex` 和 `codex login status`。首次使用或授权失效时由本人按 CLI 提示登录。XDocker 不发起设备登录、不代填账号，也不复制 Mac 或旧项目配置。工作站上的项目共用该用户的 `~/.codex`，包括账号、模型、全局规范和历史记录。项目的交互进程、当前对话和提示词草稿分开。仅限单个受信任的管理员和受信任的项目使用，不适用于多租户。

进入对话后点「整改提示词」编辑草稿。点「填入 Codex」会返回对话并聚焦终端，核对内容后自行按回车发送。「复制提示词」仅用于复制，不会填入终端。若 Mac 的 screen 没有转发粘贴模式信号，页面还会核对 Codex 光标所在行的输入提示符。无法识别时保留草稿，请先返回对话完成登录或确认。打开、关闭和恢复不会提交提示词。不要把凭据写入提示词。

终端只打开登记且已分组的源码主仓。PowerX 镜像部署必须另有体检核实的实例和源码对应关系。缺少有效源码映射的项目保留原整改指令。终端只接受固定执行器标识，不接收启动程序或自选目录。执行器仅在本项目授权范围内处理问题，涉及部署、跨项目或迁移时保留相应权限边界。整改完成后更新相关盘点，点「重新体检」。体检复用最近的 Git 和目录盘点，执行器回报不会自动关闭问题。

在 Codex 对话内用滚轮或触控板翻阅输出，也可以拖动右侧滚动条。点「回到底部」继续输入。键盘可用 Shift + PageUp、Shift + PageDown 和 Shift + End。连接后点页头的位置和工具名称展开设置。页面只在当前连接的内存中保留最近 3000 行滚动记录，关闭后再连接只能看到工作站重新发来的内容。Mac 上查看 screen 仍保留的更早内容时，先按 Ctrl + A，松开后按左方括号，再用方向键查看，Esc 返回。

## 运行位置

项目可固定在一个工作站，也可选「跟随默认」。选择位置只读取信息，点击打开才启动工具。「设为默认位置」会改变当前浏览器中跟随默认的项目，其他项目的固定选择不变。每个项目在各工作站分别记住工具。页面只持久保存位置和执行器标识，草稿留在当前页面内。离线、未登记、路径变化或连接被拒绝时停止，不自动改用其他机器。

控制台所在的工作站使用 `local`。没有配置文件时只显示该位置。其他位置必须由管理员登记，名称来自配置，主机代号不参与项目命名。Mac 位置指接入的那台 Mac，不能据访问页面的设备推断。Shell 在 Linux 使用项目范围内的 Bash，保留文件访问限制。在 Mac 使用本人登录式 zsh，拥有该用户的本机权限。管理员应只在可信管理网络内使用，避免经未加密网络传送终端内容。

### 登记一台 Mac

1. 在控制台服务用户的 `~/.local/share/xdocker-terminal/stations.json` 配置工作站标识与显示名称。示例中优先选择 Mac。配置文件归用户所有，权限 0600，不使用符号链接。服务读取配置后仅接受已登记的标识。通过同一方式可以增加其他 Mac 工作站。

```json
{"stations":{"local":"当前工作站","mac":"Mac 本机"},"default":"mac"}
```

2. 在 Mac 上用同一发布版本的 `clients/project-terminal`，由本人维护的 Python 环境提供 aiohttp。创建私有目录 `~/.config/xdocker-terminal`（0700），在其中创建 `station.json`（0600）。用当前登记的项目 ID 做键，`source` 必须等于控制台核实的源码路径，`path` 必须是 Mac 上实际存在的绝对路径。普通项目要求 Git 主仓。仅有 SSH 入口的目录声明 `entry` 为 `remote.sh`，要求入口可执行且不是符号链接。PowerX Core 必须采用此方式，不把源码复制到 Mac。项目更名后同步更新显式映射。

```json
{
  "station": "mac",
  "projects": {
    "example": {
      "source": "/data/workspace/Example",
      "path": "/Users/operator/Projects/Example",
      "entry": "remote.sh",
      "executors": ["codex", "shell"]
    }
  }
}
```

3. 在控制台主机为服务用户创建私有目录 `/run/user/<UID>/xdocker-stations`（0700）。在 Mac 的已登录图形会话中使用 `python3 -IB station_agent.py` 启动本机代理。借助已批准并核验主机密钥的 OpenSSH 私有连接，将该主机的 `/run/user/<UID>/xdocker-stations/mac.sock` 转发到 Mac 的 `~/.config/xdocker-terminal/station.sock`。使用 Unix 套接字和 SSH 别名，不开放 TCP 端口。每台机器按登记标识使用独立套接字。转发断开时恢复原连接，不能覆盖正在使用的套接字。
4. 每次打开或恢复对话都要由 Mac 用户在系统对话框确认项目、目录和工具。拒绝或超时不会开始会话。代理只接收白名单工具，使用系统 screen 保留对话。Mac 使用本机用户的工具和默认配置，登录资料不复制到控制台。SSH 入口项目的 Shell 初始位置在 Mac，进入远端按入口项目的说明执行。退出工具可结束对话，关闭抽屉仅断开显示。
5. 验收时在 Shell 核对主机和目录，关闭后重开以验证恢复。分别检查拒绝、断线、未登记项目、目录变化及原工作站可用性。撤销接入前保存工作并退出工具，停止对应转发与代理，从位置清单移除该站并调整默认值。保留项目文件和原账号配置。

## Linux 工作站接入

- Codex 独立安装。按顺序使用工作站用户的 `~/.local/bin/codex`、`/usr/local/bin/codex` 或 `/usr/bin/codex`，要求原生可执行文件由本人或 root 持有，组和其他用户不可写。用户入口也可指向本人持有的完整原生包 `~/.local/opt/codex-<数字版本>/bin/codex`，保留同包的 `codex-package.json`、`codex-resources`、`codex-path` 和辅助程序。缺少命令时显示未接入，不回退到 XDocker 私有安装。可选的 Claude Code、Gemini CLI 和 OpenCode 分别使用终端安装根下的 `executors/claude/bin/claude`、`executors/gemini/bin/gemini` 和 `executors/opencode/bin/opencode`。仅管理员部署、审核过的可执行文件可用，路径不能经过软链接。依赖放在各自工具目录或系统 /usr 中。发现入口只表示文件可执行，上线前还需逐项验收登录、交互和恢复。
- 其他执行器从项目目录以交互模式启动。在终端完成各自的登录，进入支持括号粘贴的对话输入框，再点对应的「填入」按钮。该操作不追加回车。提示词草稿在本页同一项目内保留。其他执行器配置按项目和工具分开，切换不会接管其他工具的会话。同一项目一次只运行一个执行器。
- 若工作站依赖本机 HTTPS 代理，可在 `~/.local/share/xdocker-terminal/network.env` 中仅配置 `XDOCKER_TERMINAL_HTTPS_PROXY=http://127.0.0.1:<端口>`，仅本人可读写。禁用带凭据的地址。修改后先确认无活动会话再重启用户终端服务。无需代理时省略此文件。Ubuntu 的 DNS 配置链接只额外开放对应的 systemd-resolved 配置文件读取权限。

## 运行与回退

- 依赖 Linux x86-64、Landlock ABI 3 或以上、Python 3.11 以上、tmux 和 Node 包管理工具。按工作站规范调度安装，在私有目录 ~/.local/share/xdocker-terminal 中用锁文件安装 Node 依赖和 venv 下的 requirements.txt。浏览器验收额外需要开发依赖和 Chromium。
- 将 xdocker-terminal.service 安装到用户级 systemd。复用本机原生管理端 127.0.0.1:19081，服务只创建用户私有 Unix 套接字。原生管理端在指定的管理域名和操作模式下接入 /api/terminal/socket。现有网关转发 WebSocket 升级，Gunicorn 的四个线程最多两个用于终端。仅供私有管理网络使用，禁止向公网开放。浏览器始终使用同一控制台地址。
- 终端需要有效管理会话、匹配来源与 CSRF 校验。连接期间持续复核登记和登录。启动器保留最小环境和 Landlock 限制。Codex 使用工作站用户的 HOME，只读访问原生命令文件或对应版本的独立程序包，并可读写该用户的 ~/.codex，保留工作区写入限制和命令审批。Linux 的其他执行器继续使用各自的独立 HOME。不要把文件访问限制当成网络隔离。仅用于受信任项目。用户主动发送提示词时会使用其登录的 Codex 账号和额度。
- 隔离验证使用 venv 的 Python 运行 check.py，配置 NODE_PATH、PYTHON 和 CHROME_BIN 后用 XDOCKER_TERMINAL_TEST=1 运行 node tests/workstation_browser_acceptance.cjs。使用模拟项目、模拟浏览器会话和真实本地 PTY，不调用模型。
- 升级前先确认旧版登录及对话均已退出。保留原项目配置和旧依赖用于回退，不自动清理。回退前先保存工作并退出活动会话。停用本次用户服务，按归档恢复管理端与终端的配套版本，核对校验值并重新加载管理端。保留个人配置和授权数据，禁止把账号资料写入 Git 或回执。业务服务、仓库和网关不随此功能切换。

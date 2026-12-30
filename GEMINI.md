# XDocker 终端入口

仅当启动环境存在 `XDOCKER_MASTER_TARGET` 且由 XDocker 指定主会话时，遵循下列规则。普通会话按仓库的 `AGENT.md` 工作，不采用主会话目标。

- 每轮用户请求先读取 `XDOCKER_MASTER_TARGET` 指向的本人私有文件。Gemini 使用 `~/.config/xdocker-terminal/active-project-gemini.json`，OpenCode 使用同目录的 `active-project-opencode.json`。不得改用其他执行器的目标或继承上一项目的权限。
- 读取仓库的 `AGENT.md`。本会话按上述文件替代其中 Codex 的目标文件。把项目标识和路径当作定位数据，核对主机、登记和实际路径后固定本轮目标。缺失、冲突或目标不明时停止写入。
- 仅按授权执行受托调整。使用当前工具实际具备的协作能力，不假定已安装 Codex 子代理。项目侧无法委派时如实报告，不跨仓代改。更新盘点后复验，不操作其他终端。

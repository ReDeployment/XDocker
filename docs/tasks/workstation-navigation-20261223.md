# 开发工作站的任务和目录入口

在同一工作站上，用户先判断自己要查任务、查磁盘遗留，还是恢复代码。任务按调度编号核对，目录按本轮盘点项核对，源码按快照核对。项目和 Workspace 沿用「系统管理 → 项目管理」的登记，不在三个模块重复维护。

| 主入口 | 首屏 | 其余常用分区 |
|---|---|---|
| [任务调度](../guides/admin/workstation.md) | 任务队列，含当前数量、排队原因和主机负载 | 资源用量、调度设置 |
| [目录体检与清理](../guides/admin/temporary-resources.md) | 目录体检，含处理建议、历史存量和本次新增问题 | 项目复核、回收站 |
| 源码备份 | 备份概览 | 沿用原有快照、恢复验证和保护范围 |

## 入口调整和兼容

| 旧入口 | 新位置或使用方式 |
|---|---|
| `#workstation/overview` | `#workstation/queue`，在队列上方展开「主机负载与并发」 |
| 读写历史、资源策略 | 资源用量、调度设置 → 全局限制，沿用 history 和 policy 地址 |
| `#build-config`、`#build-config/nodes`、`#build-config/projects` | 调度设置下的构建节点和项目策略，跳转到 `#workstation/nodes` 或 `#workstation/projects` |
| `#temporary/coverage` | 调度设置 → 接入核对，跳转到 `#workstation/coverage` |
| `#temporary/cleanup` | `#temporary/report`，体检结果和处置使用同一清单 |
| 临时工作目录、Git 工作树、构建与测试产物 | 在目录体检中按类型筛选。旧地址 jobs、trees、artifacts 保留原类型范围 |
| 规范问题、资源概览、资源登记、制品与版本 | 按规范查看或按 Workspace 查看。资源和版本可从目录详情或 Workspace 汇总核对 |
| 存量与新增、文件追踪、盘点记录 | 体检历史。按单个目录追踪时从详情进入 |
| 规范与范围、回收策略 | 设置 |
| 处理记录 | 回收站 → 处理记录 |

## 数据边界

- `#workstation/queue/<任务号>` 以 `id` 等值查询。`#temporary/report/<任务号>` 只列有该调度号的盘点行，保留队列的分页和原清单的查询。短任务按登记及回执另查，空清单无法证明已回收。
- 体检报告必须与盘点版本一致。按资源编号和路径同时匹配检查项。同一目录可有多条依据。仅检查位置的项目只展示依据，不分配资源编号、复核或隔离按钮。每组按已计量的顶层路径汇总，跨组可能重叠。
- [项目复核](../guides/admin/project-review.md)按复核单显示待转发、待回复、已回复待处理、已完成。`review-action` 的 `forwarded` 仅写本机事件，校验单号、版本、期限、归属和当前状态，重复确认不改版本。已复制的指令仍可用于回复。退回后清除转发标记。没有会话连接、自动消息、批量授权或删除策略变更。

## 验收

1. 桌面和窄屏从侧栏进入队列，切换状态，恢复筛选草稿，翻页打开任务再返回。验证旧书签和调度设置草稿。
2. 在目录体检按项目线索找历史副本，核对嵌套计量和保留原因。未经确认不自动选择责任项目。过期报告、只读实例和核验不足时验证限制与恢复入口。
3. 在隔离数据中建单、复制、标记转发、粘贴回复，检查回执、撤回和重试。线上只查看或预览，不创建真实复核单，不开启自动回收。
4. 回归测试见 `tests/workstation_browser_acceptance.cjs`、`tests/directory_report_browser.cjs`、`tests/project_review_browser.cjs` 和 `tests/temporary_browser_acceptance.cjs`。保留原有 Flask 接口、工作站调度和磁盘核验测试。

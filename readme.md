# XDocker

独立项目可以保留自己的开发与启动方式，通过 XDocker 统一登记入口、资源和常驻服务。XDocker 自身也支持原生 Python 运行，无需为日常修改构建镜像；参见[独立服务与原生入口](docs/guides/admin/native-services.md)。

XDocker 是多网站容器部署仓库：共享入口 Nginx 和 Certbot，各网站独立配置服务、域名和 GHCR 镜像。

开发项目可通过 [xdocker-build](docs/guides/admin/xdocker-build.md) 提交构建、测试和打包任务。节点统一管理[排队、资源限制与读写历史](docs/guides/admin/workstation.md)。

## 架构

```text
公网 80/443 → 共享 Nginx 容器
                ├── PowerXDoc 容器
                ├── PowerWechatDocs 容器（可按需启用）
                └── ArtisanCloudHome 容器（可按需启用）
                     ↕
            Certbot 签发与自动续期
```

| 站点 key | Compose 服务 | 域名 | 初始状态 |
| --- | --- | --- | --- |
| `powerxdoc` | `powerx-doc` | `powerx-doc.artisan-cloud.com` | 默认启用，已有验证过的镜像 |
| `powerwechat` | `powerwechat-docs` | `powerwechat.artisan-cloud.com` | 默认未启用，已有验证过的镜像 |
| `artisancloud-home` | `artisan-cloud-home` | `artisan-cloud.com` | 默认未启用，已有验证过的镜像 |

## 目录

```text
compose.yml                   # 只定义公共 Nginx、Certbot、续期服务
.env.example                  # ENABLED_SITES、邮箱、公网端口
sites/<site>/
  compose.yml                 # 站点自己的服务
  site.conf                   # 服务名、独立镜像变量名
  .env.example                # SITE_DOMAIN、SITE_IMAGE
scripts/hosting.sh            # 通用的站点操作与 Compose 包装入口
nginx/                        # 公共 HTTP/HTTPS 模板与续期 reload
certbot/                      # 独立 certificates.json 清单与续期
scripts/certificates.sh        # 证书检查、续期、签发、公网验证
scripts/runtime-images.sh      # Docker Hub / 自有 GHCR 副本切换
services/frps/                 # 共享 FRPS 服务镜像与 Compose
services/portainer/            # 可选 Docker 管理面板，仅回环端口
services/admin/                # XDocker 专属网页与受限管理 API
apps/powerx/                   # PowerX 前后端及数据库模板，只拉取镜像
instances/powerx-dev/           # 独立开发实例，运行配置与私有密钥
scripts/apps.sh                 # 应用初始化、启动、升级及凭据读取
scripts/admin.sh               # 管理令牌初始化与控制台启动
docs/guides/admin/             # 专属控制台操作、验证和部署说明
scripts/portainer.sh           # 面板启动、状态及首次设置令牌
docs/guides/portainer/         # SSH 隧道访问与容器管理
clients/frpc/                  # 本地客户端映射模板
scripts/frp.sh                 # 穿透初始化、启动和验证
docs/guides/server-setup/      # 新机用户、SSH、Git、Docker 与首次验证
docs/guides/certificates/      # 新机容器证书操作与可选旧机兼容
docs/guides/hosting/           # 多站点部署与扩展指南
docs/guides/powerxdoc/         # PowerXDoc 镜像推送与使用指南
docs/guides/powerwechat/       # PowerWechatDocs 镜像发布与第二站点部署
docs/guides/artisancloud-home/ # 当前 Vue 官网镜像发布与第三站点部署
```

## 开始使用

后续管理能力的优先级、范围和验收标准见 [XDocker 任务清单](docs/tasks/README.md)。管理连接稳定性、部署前检查、默认禁用的实例备份计划和只读镜像版本管理已完成本地实现，发布契约接入及运行验收仍待完成；任务实施、提交及部署遵守 [代理规则](AGENT.md)。

Docker Hub 超时时可按 [自有 GHCR 镜像副本指南](docs/guides/runtime-images/README.md) 同步运行镜像并切换现有 `.env`，无需改变网站源码或证书。

**GHCR 镜像可以保持 Private，不必公开。** 服务器使用 PAT classic + read:packages 认证，账号同时须有目标包 Read 权限；本仓库服务器命令使用 sudo，所以登录使用 `sudo docker login ghcr.io -u YOUR_GITHUB_USERNAME`。详细操作见 [私有镜像认证指南](docs/guides/ghcr-auth/README.md)。

按这个顺序阅读：

1. [服务器准备指南](docs/guides/server-setup/README.md)：Ubuntu 用户、SSH 公钥、root 密钥登录、VS Code、Git、Docker 安装与换源。
2. [证书管理指南](docs/guides/certificates/README.md)：先验证 Certbot 容器，再验证域名挑战路径与签发。
3. [多站点部署指南](docs/guides/hosting/README.md)：部署网站、HTTPS、更新与回滚。
4. [PowerXDoc 镜像推送指南](docs/guides/powerxdoc/README.md)：需要发布新镜像时使用。
5. [PowerWechat 静态站指南](docs/guides/powerwechat/README.md)：接入 PowerWechatDocs 时使用。
6. [ArtisanCloud 官网指南](docs/guides/artisancloud-home/README.md)：使用当前 develop 分支官网并迁移主域名。
7. [FRP 穿透指南](docs/guides/frp/README.md)：共享 FRPS、客户端私有配置和开发域名迁移。
8. [Portainer 管理面板指南](docs/guides/portainer/README.md)：可选启用容器状态、日志、资源和启停管理；首次通过 SSH 隧道访问。
9. [XDocker 专属控制台](docs/guides/admin/README.md)：统一查看网站、证书、FRP 和容器，并执行有审计记录的运行操作。

控制台新增 [部署前检查](docs/guides/admin/preflight.md)：只读汇总环境、镜像、网络、DNS 与宿主机诊断报告，逐项显示时间和处理建议。

[全实例备份计划](docs/guides/powerx/backup-plans.md)：默认禁用，按实例配置周期、维护开始范围和保留清理；启用前需确认运行影响。

[镜像版本与升级预览](docs/guides/powerx/image-versions.md)：分开展示当前实际镜像、开发/正式候选、digest 与发布证据；只读预览，不自动更新实例。
10. [PowerX Docker 部署指南](docs/guides/powerx/README.md)：独立镜像分发、开发实例与共享 HTTPS 入口。

已有服务器完成准备后，使用 ubuntu 账号初始化。下面的服务器 Docker 操作使用 sudo：

```bash
sh scripts/hosting.sh init
# 编辑 .env 和 sites/powerxdoc/.env
sudo sh scripts/hosting.sh compose config --quiet
sudo sh scripts/hosting.sh http powerxdoc
```

后续按站点申请证书并启用 HTTPS：

```bash
sudo sh scripts/hosting.sh issue-test powerxdoc
sudo sh scripts/hosting.sh issue powerxdoc
sudo sh scripts/hosting.sh https powerxdoc
```

服务器只需要 Docker、Compose 和 POSIX shell，不需要宿主机安装 Nginx、Certbot 或 Node。

证书清单独立于网站配置，当前登记 10 个证书条目/12 个域名，包含独立的 `hooks.artisan-cloud.com` Webhook 证书（登记不代表已签发）；新服务器执行 `sudo sh scripts/certificates.sh list` 和 `sudo sh scripts/certificates.sh preflight`；旧机的 `--host` 只是可选兼容入口。详细步骤见 [证书管理指南](docs/guides/certificates/README.md)。

完整步骤见 [多站点部署指南](docs/guides/hosting/README.md) 和 [PowerXDoc 镜像推送指南](docs/guides/powerxdoc/README.md)。

所有 Compose 操作通过 `sh scripts/hosting.sh compose ...` 执行，它按 `ENABLED_SITES` 合并服务并加载各站点镜像变量。直接运行根目录 `docker compose up` 只会操作公共服务。

`.env`、各站点的 `.env` 和 `data/` 不提交 Git。证书、私钥及 ACME 账户需要独立备份。XDocker 配置推送到 GitHub，每个网站镜像独立推送到 GHCR；本仓库无需打包为一个大镜像。本阶段不自动部署生产服务器。

- [代码同步：定时 GitHub 备份与设备副本](docs/guides/admin/code-sync.md)

# 小组博客

小组成员用 Markdown 在 GitHub 共同维护文章。本站使用 Astro 7 静态输出和 Tailwind CSS 4，提供文章列表、详情页与 RSS。

## 本地 Docker 验收

在仓库根目录运行以下命令。脚本使用 Docker Compose 构建本机镜像，等待 Caddy 能提供 RSS 后返回。修改文章后重新运行同一条命令即可更新预览。

```sh
./scripts/test-local.sh
```

打开 [湖畔首页](http://localhost:8080/)，进入《用 LiteLLM 统一管理模型调用》，检查端口转发示意图、代码块和文末返回链接。访问 `http://localhost:8080/rss.xml` 可检查订阅条目的文章地址。生产站点地址由构建时的 `SITE_URL` 注入。

按 `/` 搜索文章、项目和标签。可从 [标签索引](http://localhost:8080/tags/) 筛选文章，在 [项目详情](http://localhost:8080/projects/blog-server/) 展开架构图和发布流程。点击山间预览中的「体验模板」可进入独立歌单和热汤演示。桌面首页顶部将鼠标停在空搜索框内 60 秒可进入静景，移出恢复首页。点击搜索栏右侧的四角键或图钉可固定静景，操作底部播放器。手机也可从菜单进入。详见[静景模式](docs/MUSIC_PLAYER.md#湖畔静景模式)。

GitHub 动态在静态构建时读取公开贡献日历。无法获取完整数据时，页面会标注备用快照日期。浏览器无需访问 GitHub API。

查看日志用 `docker logs team-blog-local`，停止预览用 `docker stop team-blog-local`。

生产 Compose 项目名为 `team-blog`：本仓库仅管理 `blog` 服务（内网 `blog:80` 静态 HTTP 源站，不映射宿主端口），显式接入外部网络 `team-blog_default`。公网 `80`/`443` 入口与自动 HTTPS 由独立仓库 `Nemo5749/vps-infra` 的 `gateway` 服务管理（服务器路径 `~/vps-infra/current`），复用持久卷 `team-blog_caddy_data` / `team-blog_caddy_config`。`BLOG_IMAGE` 指定 GHCR 中的 `owner/repository@sha256:…`，`BLOG_DOMAIN` 为公网主机名。构建镜像时传入 `--build-arg SITE_URL=https://你的域名`，让 RSS 与网关对外域名一致。

新增文章时创建 `src/content/posts/<slug>/index.md`（slug 使用小写英文、数字和连字符），填写 `title`、`description`、`published`，配图放在同一目录。可选字段 `shortTitle` 用于卡片和搜索结果，正文与 RSS 仍使用 `title`。首页与 RSS 按发布日期倒序排列。

## 在另一台电脑上接手

安装 Git 和 uv，从小组博客自己的远程仓库克隆代码。在每份新克隆的仓库根目录执行一次：

```sh
uv sync --locked
uv run --locked pre-commit install
uv run --locked pre-commit run --all-files
```

提交时请确保终端或 Git 客户端能找到 uv。钩子会检查空白、文件结尾、JSON/YAML/TOML 语法、合并冲突标记及新增大文件（上限 1 MiB）。若钩子修复了文件，请查看差异后重新暂存。Python 工具仅用于开发机的提交检查。

开始工作前用 `git pull --ff-only` 更新分支。每个阶段验收通过后单独提交，使用 Conventional Commits，并推送到小组仓库后再切换电脑。首次推送前用 `git remote -v` 确认目标地址。

## 内容与运行环境

- GitHub 保存源码、正式文章与工程文档。Markdown 图片与站内链接使用相对路径，文章插图随文章纳入版本控制。
- 本地展示验证使用 Docker，约定访问地址为 `http://localhost:8080`。
- 生产构建由 GitHub Actions 执行。流水线将 Astro 静态文件打包为 linux/amd64 镜像，推送到 GHCR，再通过 SSH 触发 GCP 拉取和更新。
- GCP 实例为 1 GB 内存、30 GB 磁盘，配置 2 GB Swap。本仓库仅部署 `blog` 源站容器（`mem_limit: 128m`，显式接入外部网络 `team-blog_default`）；公网 `gateway` 入口与 Caddy 配置由独立仓库 `Nemo5749/vps-infra`（`~/vps-infra/current`）管理，复用持久卷 `team-blog_caddy_data` / `team-blog_caddy_config`。
- Google Drive 保存草稿、原始媒体与异地备份，使用 rclone 离线同步。Slack 接收部署结果和新文章通知。

## 云端构建与运维

推送到博客仓库的 `main` 会触发 `.github/workflows/deploy.yml`。先按 `.env.example` 的注释在 GitHub 设置 Variables 和 Secrets。SSH 主机密钥须通过可信渠道核对。构建和拉取 GHCR 镜像分别使用 Actions 自带的短期 token，仓库需要对该包有对应权限。

### 公网域名监控

`.github/workflows/domain-monitor.yml` 独立于部署：每 30 分钟错峰运行（支持手动触发），通过 `BLOG_MONITOR=1` 调用 `scripts/verify-domain.sh`，检查双路 DoH、证书剩余不少于 14 天、HTTP 重定向与首页/RSS。须配置变量 `BLOG_DOMAIN` 与密钥 `GCP_SSH_HOST`（期望公网 IPv4）。同一运行内先做一轮检查，失败则等待 65 秒后再做第二轮；仅当两轮都失败时向 `SLACK_WEBHOOK_URL` 发送至多一条脱敏告警（含 Actions 运行链接），成功不发。

在 Debian/Ubuntu amd64 实例上以 `sudo ./scripts/init-gcp.sh 部署用户名` 初始化 2 GiB Swap 和 Docker，重新登录使组权限生效。部署用户需要可通过 SSH 登录，并有 Docker 管理权限。流水线经 SSH 将 `docker-compose.yml` 与 `scripts/deploy-gcp.sh` 写入每次独立的 `~/team-blog/release-<run>-<attempt>/`（不再下发网关配置）。`deploy-gcp.sh` 使用 Linux `flock` 锁定 `$HOME/.vps-deploy.lock` 与外部网关发布互斥，仅对 `blog` 服务执行 `config` / `pull` / `up` 与本机 HTTPS 探活，成功后将 `current` 指到新 release；失败时仅回滚上一 release 的 `blog` 服务（即使上一 release 仍含 `gateway` 定义），不触碰外部网关或 `team-blog_caddy_*` 卷。**注意**：网关迁出至独立仓库 `Nemo5749/vps-infra`（`~/vps-infra/current`）后，**不可**使用旧版脚本整体回退，也**不可**重跑迁移前的旧 CI。Slack 播报构建和部署结果；发布成功时附上相对上次上线新增的文章链接，首次发布以空站点为基准。

运行同步的机器须安装 rclone；用执行同步的账号运行 `rclone config` 授权 Drive，再导出模板中的四个路径变量。下面两条命令预览变更，正式复制时移除 `--dry-run`。备份源目录由运维人员准备，目标端独有文件会保留。

```sh
./scripts/sync-gdrive.sh assets --dry-run
./scripts/sync-gdrive.sh backup --dry-run
```

## 工程与运维文档

- [系统架构与跨平台边界](docs/ARCHITECTURE.md)：数据流图、构建/运行分离与四大平台职责边界。
- [本地开发与多端协作](docs/LOCAL_DEV.md)：本地 Docker 验收、写作规范与多端 Git 切换流程。
- [域名绑定、部署与迁移](docs/DOMAIN_AND_DEPLOY.md)：DuckDNS 申请、GCP 防火墙、公网 HTTPS 验收与迁移 `.com` 清单。
- [凭据与同步配置清单](docs/SETUP_CHECKLIST.md)：GitHub Secrets/Variables、Slack Webhook 与 `rclone` 授权步骤。

公网域名与 HTTPS 验收：

```sh
./scripts/verify-domain.sh <你的域名> [GCP公网IP]
```

## 交付顺序

| 阶段 | 验收内容 |
| --- | --- |
| 1 · 博客骨架 | 静态首页与文章页、Markdown 本地图片、RSS、可配置站点地址 |
| 2 · 容器展示 | 多阶段镜像、Caddy、Compose、本地 8080 端口访问 |
| 3 · 云端部署 | GitHub Actions、GCP 初始化、Drive 备份、Slack 通知、环境变量模板 |
| 4 · 公网验收 | DuckDNS 绑定、防火墙、HTTPS 检查、域名迁移与协作文档 |

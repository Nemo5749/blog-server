# 系统架构与跨平台边界

本项目是一个面向多人协作的轻量静态博客系统，核心目标是在 **1 GB 内存 / 30 GB 磁盘的 GCP `linux/amd64` 虚拟实例** 上稳定提供 HTTPS 服务，同时保证多端开发体验清晰、零重型依赖。

## 1. 数据流与发布链路

```mermaid
flowchart LR
    subgraph Dev["本地 / 云端开发机"]
        Author["作者编写 Markdown + 相对路径配图"]
        LocalDocker["./scripts/test-local.sh\nDocker 本地预览 localhost:8080"]
        Author --> LocalDocker
    end

    subgraph Drive["Google Drive（非实时资产与备份）"]
        Assets["草稿 / 原始媒体素材"]
        Backups["异地备份归档"]
    end

    subgraph GitHub["GitHub（唯一工程事实源 + 编译引擎）"]
        Repo["源码 / 正式文章 / docs"]
        Actions["GitHub Actions (deploy.yml)\nnode:24-alpine 编译静态产物\n打包 linux/amd64 Caddy 镜像"]
        GHCR["ghcr.io 镜像仓库\n按 @sha256 摘要固定版本"]
        Repo -->|push / merge main| Actions
        Actions --> GHCR
    end

    subgraph GCP["GCP VM（纯运行态：1GB RAM + 2GB Swap）"]
        Deploy["scripts/deploy-gcp.sh\nSCP compose + deploy-gcp.sh\nflock ~/.vps-deploy.lock\n仅操作 blog（不碰网关/卷）"]
        Blog["blog 镜像（team-blog）\n内网 HTTP :80 静态源站\nexternal: team-blog_default\nmem_limit: 128m"]
        GW["外部 gateway（Nemo5749/vps-infra）\n~/vps-infra/current\n独占 80/443 + 自动 HTTPS"]
        Vol["Docker 持久卷\nteam-blog_caddy_data / config"]
        Deploy --> Blog
        GW -->|reverse_proxy| Blog
        GW --- Vol
    end

    subgraph Slack["Slack（实时通知总线）"]
        Webhook["Incoming Webhook\n部署结果 + 新上线文章链接"]
    end

    Author -->|git push main| Repo
    Assets -.->|rclone copy 离线拉取| Author
    GCP -.->|rclone copy 定时备份| Backups
    Actions -->|SSH + 短期 GHCR Token| Deploy
    GHCR -->|docker compose pull| Deploy
    Actions -->|always() 播报| Webhook
    Visitor["公网读者"] -->|HTTPS 443 / HTTP 80| GW
```

## 2. 构建与运行彻底分离

| 维度 | 构建环境（GitHub Actions） | 运行环境（GCP 虚拟实例） |
| --- | --- | --- |
| 工具链 | `node:24-alpine` + Astro 7 (`output: 'static'`) + Tailwind CSS 4 | 仅 Docker + Docker Compose（**严禁安装 Node.js 或执行 `npm run build`**） |
| 输出产物 | `dist/` 纯静态 HTML / CSS / 资源 / `/rss.xml`，打包进含根 `Caddyfile`（仅 HTTP）的 `blog` 镜像 | `blog` 在外部网络 `team-blog_default` 上提供 `/srv/`；外部 `Nemo5749/vps-infra` 的 `gateway` 终止 TLS 并反代 `blog:80` |
| 数据库与动态渲染 | 无数据库，无 SSR | 无数据库，无 SSR，前端不实时请求 Google Drive API |
| 内存与磁盘保护 | 使用 GitHub 云端构建机 | `2 GiB /swapfile` 兜底；本仓库 `blog` 容器 `mem_limit: 128m`（公网 `gateway` 独立运行于 `Nemo5749/vps-infra`） |
| 发布与回滚 | 生成不可变 `@sha256` 镜像摘要 | 每次部署写入独立 `~/team-blog/release-<run>-<attempt>/`；经 Linux `flock` 锁定 `$HOME/.vps-deploy.lock` 与网关发布互斥；仅对 `blog` 执行 `config`/`pull`/`up`，经外部网关做本机 HTTPS 探测通过后切换 `current`；失败回滚在上一 release 仅执行 `docker compose -p team-blog up -d --no-deps --wait blog`（不触碰网关或卷）。迁移后不可用旧脚本整体回退或重跑旧 CI |

## 3. 跨平台职责边界（SSOT 原则）

1. **GitHub（唯一工程事实源 + CI/CD 引擎）**
   - 托管 Astro 源码、`src/content/posts/` 正式文章、`scripts/` 与 `docs/`。
   - `.github/workflows/deploy.yml` 负责云端编译 `linux/amd64` 镜像、推送 GHCR、SSH 触发 GCP 发布并计算新上线文章列表。
2. **GCP 虚拟实例（纯运行态）**
   - 通过 `scripts/init-gcp.sh` 初始化 2 GiB Swap 与 Docker Engine；博客侧 Compose 项目 `team-blog` 仅包含 `blog`（内网 `:80` 源站），显式使用 `external: true` 网络 `team-blog_default`。
   - 公网入口 `gateway` 与 Caddy 路由/证书配置由独立仓库 `Nemo5749/vps-infra`（服务器路径 `~/vps-infra/current`）管理，复用既有持久卷 `team-blog_caddy_data` / `team-blog_caddy_config`；博客发布脚本与回滚均不得触碰外部网关或卷。
   - 博客部署脚本通过 Linux `flock` 锁定 `$HOME/.vps-deploy.lock` 与外部网关部署互斥；`config` / `pull` / `up` / 回滚均严格限定在 `blog` 服务（即使上一 release 仍包含 `gateway` 定义也不会重启旧版网关）。网关迁出后，**不可**使用旧脚本整体回退，也**不可**重跑迁移前的旧 CI。
   - 未来其他站点（如游戏站）在独立仓库部署后，由 `Nemo5749/vps-infra` 的 `gateway` 统一接入网络并配置反代，本仓库不再维护网关配置。
3. **Google Workspace / Drive（非实时资产与异地备份库）**
   - 保存非技术成员提交的草稿、原始图片/视频素材与备份归档。
   - 仅通过 `scripts/sync-gdrive.sh`（底层 `rclone copy`）按需或定时离线同步，前端页面不直接访问 Drive API。
4. **Slack（实时通知总线）**
   - 接收 GitHub Actions `notify` 任务的 Webhook 播报（无论成功或失败均推送）；部署成功时对比服务器 `current/revision` 与本次提交，附带本次新上线文章的完整 HTTPS 链接。

## 4. 域名迁移友好设计

- **内容相对路径**：所有 Markdown 文章内的配图（如 `./workspace.png`）与站内链接均采用相对路径，禁止硬编码域名。
- **构建时注入 `SITE_URL`**：`astro.config.mjs` 通过 `process.env.SITE_URL` 生成 `/rss.xml` 中的绝对链接；本地预览默认为 `http://localhost:8080`，生产由 GitHub Actions 传入 `https://${vars.BLOG_DOMAIN}`。
- **运行时域名与网关边界**：`BLOG_DOMAIN` 由博客流水线写入 release `.env` 供 `deploy-gcp.sh` 做本机 HTTPS 探活，同时用于 `domain-monitor.yml` 巡检；公网 `{$BLOG_DOMAIN}` 反代、TLS 证书与旧域名 301 重定向配置在独立仓库 `Nemo5749/vps-infra`（`~/vps-infra/current`）中维护。镜像内根 `Caddyfile` 仅 `:80` HTTP（本地预览与源站）。
- **HSTS（仅 HTTPS）**：由外部 `Nemo5749/vps-infra` 网关配置用 `@https protocol https` 限定 HTTPS 响应携带 `Strict-Transport-Security: max-age=86400`；不含 `includeSubDomains` 与 `preload`。本地 `localhost:8080` 不经 `gateway`，无 HSTS。
  - **观察期**：上线后先用 `max-age=86400`（一天），用 `./scripts/verify-domain.sh` 确认证书、跳转与 RSS 域名仍正常。
  - **延长**：观察无异常后，可将 `max-age` 提高到例如 `31536000`（一年），仍建议暂不启用 `includeSubDomains`/`preload`，除非所有子域均已具备长期、可靠的 HTTPS（仅有 DNS 指向并不够）。
  - **回退**：若需放宽已被浏览器缓存的动态策略，可临时改为 `Strict-Transport-Security: max-age=0` 并部署；仅对实际收到该条有效 HTTPS 响应的客户端生效（本次未启用 preload）。待旧缓存过期后再移除该头或恢复目标时长。

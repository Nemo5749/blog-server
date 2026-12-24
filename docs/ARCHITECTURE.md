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
        Deploy["scripts/deploy-gcp.sh\n临时凭证登录 + pull + up --wait\n失败回滚 + image prune"]
        Caddy["caddy:alpine 容器\n静态文件 + 自动 HTTPS\nmem_limit: 256m (实测 <20MiB)"]
        Vol["Docker 持久卷\ncaddy_data / caddy_config"]
        Deploy --> Caddy
        Caddy --- Vol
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
    Visitor["公网读者"] -->|HTTPS 443 / HTTP 80->308| Caddy
```

## 2. 构建与运行彻底分离

| 维度 | 构建环境（GitHub Actions） | 运行环境（GCP 虚拟实例） |
| --- | --- | --- |
| 工具链 | `node:24-alpine` + Astro 7 (`output: 'static'`) + Tailwind CSS 4 | 仅 Docker + Docker Compose（**严禁安装 Node.js 或执行 `npm run build`**） |
| 输出产物 | `dist/` 纯静态 HTML / CSS / 资源 / `/rss.xml`，打包进 `caddy:alpine` 镜像 | 容器只读提供 `/srv/` 静态文件与自动 TLS |
| 数据库与动态渲染 | 无数据库，无 SSR | 无数据库，无 SSR，前端不实时请求 Google Drive API |
| 内存与磁盘保护 | 使用 GitHub 云端构建机 | `2 GiB /swapfile` 兜底；容器限制 `mem_limit: 256m`（Caddy 实测约 13–15 MiB）；每次部署自动 `docker image prune -f` |
| 发布与回滚 | 生成不可变 `@sha256` 镜像摘要 | 每次部署写入独立 `~/team-blog/release-<run>-<attempt>/`，`up -d --wait` 失败自动回滚到 `current` 指向的上一版本 |

## 3. 跨平台职责边界（SSOT 原则）

1. **GitHub（唯一工程事实源 + CI/CD 引擎）**
   - 托管 Astro 源码、`src/content/posts/` 正式文章、`scripts/` 与 `docs/`。
   - `.github/workflows/deploy.yml` 负责云端编译 `linux/amd64` 镜像、推送 GHCR、SSH 触发 GCP 发布并计算新上线文章列表。
2. **GCP 虚拟实例（纯运行态）**
   - 通过 `scripts/init-gcp.sh` 初始化 2 GiB Swap 与 Docker Engine，仅运行 `caddy:alpine`。
   - HTTPS 证书与 ACME 账户保存在固定项目名（`COMPOSE_PROJECT_NAME=team-blog`）下的 `team-blog_caddy_data` 和 `team-blog_caddy_config` 卷中，跨版本升级不丢失。
3. **Google Workspace / Drive（非实时资产与异地备份库）**
   - 保存非技术成员提交的草稿、原始图片/视频素材与备份归档。
   - 仅通过 `scripts/sync-gdrive.sh`（底层 `rclone copy`）按需或定时离线同步，前端页面不直接访问 Drive API。
4. **Slack（实时通知总线）**
   - 接收 GitHub Actions `notify` 任务的 Webhook 播报（无论成功或失败均推送）；部署成功时对比服务器 `current/revision` 与本次提交，附带本次新上线文章的完整 HTTPS 链接。

## 4. 域名迁移友好设计

- **内容相对路径**：所有 Markdown 文章内的配图（如 `./workspace.png`）与站内链接均采用相对路径，禁止硬编码域名。
- **构建时注入 `SITE_URL`**：`astro.config.mjs` 通过 `process.env.SITE_URL` 生成 `/rss.xml` 中的绝对链接；本地预览默认为 `http://localhost:8080`，生产由 GitHub Actions 传入 `https://${vars.BLOG_DOMAIN}`。
- **运行时注入 `BLOG_DOMAIN`**：`Caddyfile` 读取 `{$BLOG_DOMAIN::80}`，本地默认监听 `:80` HTTP，生产按域名自动签发并续期 HTTPS 证书，且已在注释中预留旧域名 301 永久重定向模板。
- **HSTS（仅 HTTPS）**：`Caddyfile` 用 `@https protocol https` 限定，仅 HTTPS 响应（含 `handle_errors` 返回的 404 页）携带 `Strict-Transport-Security: max-age=86400`；不含 `includeSubDomains` 与 `preload`。本地预览未设置 `BLOG_DOMAIN`，只有 HTTP，不会下发该头；HTTP→HTTPS 308/301 重定向走明文连接，同样不带 HSTS。
  - **观察期**：上线后先用 `max-age=86400`（一天），用浏览器与 `./scripts/blog server verify` 确认同域跳转、证书与 RSS 域名仍正常。
  - **延长**：观察无异常后，可将 `max-age` 提高到例如 `31536000`（一年），仍建议暂不启用 `includeSubDomains`/`preload`，除非所有子域均已具备长期、可靠的 HTTPS（仅有 DNS 指向并不够）。
  - **回退**：若需放宽已被浏览器缓存的动态策略，可临时改为 `Strict-Transport-Security: max-age=0` 并部署；仅对实际收到该条有效 HTTPS 响应的客户端生效（本次未启用 preload）。待旧缓存过期后再移除该头或恢复目标时长。

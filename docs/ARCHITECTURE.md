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
        Deploy["scripts/deploy-gcp.sh\nSCP compose + Gateway.Caddyfile\nSHA 固定 GATEWAY_CONFIG\n失败回滚（不删卷）"]
        Blog["blog 镜像\n内网 HTTP :80 静态源站\nmem_limit: 128m"]
        GW["gateway caddy:alpine\n独占 80/443 + 自动 HTTPS\nmem_limit: 128m"]
        Vol["Docker 持久卷\ncaddy_data / caddy_config"]
        Deploy --> Blog
        Deploy --> GW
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
| 输出产物 | `dist/` 纯静态 HTML / CSS / 资源 / `/rss.xml`，打包进含根 `Caddyfile`（仅 HTTP）的 `blog` 镜像 | `blog` 在内网提供 `/srv/`；`gateway` 终止 TLS 并反代 `blog:80` |
| 数据库与动态渲染 | 无数据库，无 SSR | 无数据库，无 SSR，前端不实时请求 Google Drive API |
| 内存与磁盘保护 | 使用 GitHub 云端构建机 | `2 GiB /swapfile` 兜底；`blog` 与 `gateway` 各 `mem_limit: 128m`（合计 256m） |
| 发布与回滚 | 生成不可变 `@sha256` 镜像摘要 | 每次部署写入独立 `~/team-blog/release-<run>-<attempt>/`；先 `blog` 再 `gateway`，本机 HTTPS 探测通过后切换 `current`；失败回滚在上一 release 执行 `docker compose -p team-blog up -d --wait`；仅回退旧单容器 release 时先 `rm` `gateway` 释放宿主端口，网关代际间不强制删除 |

## 3. 跨平台职责边界（SSOT 原则）

1. **GitHub（唯一工程事实源 + CI/CD 引擎）**
   - 托管 Astro 源码、`src/content/posts/` 正式文章、`scripts/` 与 `docs/`。
   - `.github/workflows/deploy.yml` 负责云端编译 `linux/amd64` 镜像、推送 GHCR、SSH 触发 GCP 发布并计算新上线文章列表。
2. **GCP 虚拟实例（纯运行态）**
   - 通过 `scripts/init-gcp.sh` 初始化 2 GiB Swap 与 Docker Engine；Compose 项目 `team-blog` 含 `blog`（源站）与 `gateway`（公网入口）。
   - HTTPS 证书与 ACME 仅由 `gateway` 使用；卷名 `team-blog_caddy_data` / `team-blog_caddy_config` 在网关架构切换时沿用，跨版本与回滚均勿 `docker volume rm`。
   - 根目录 `Gateway.Caddyfile` 为统一公网入口配置；部署脚本按内容 SHA 复制到 `~/team-blog/gateway-config/<sha>/`，release `.env` 中 `GATEWAY_CONFIG` 指向该只读挂载路径。Compose 在配置或镜像变化时会按项目规则重建受影响的服务。
   - 默认 Docker 网络为 `team-blog_default`；未来独立游戏仓库自建网络并以 `external` 接入时，`gateway` 须**同时**留在 `team-blog_default`（反代 `blog`）并加入附加网络（反代游戏）；`Gateway.Caddyfile` 中预留注释模板，本仓库当前不包含游戏服务定义。
3. **Google Workspace / Drive（非实时资产与异地备份库）**
   - 保存非技术成员提交的草稿、原始图片/视频素材与备份归档。
   - 仅通过 `scripts/sync-gdrive.sh`（底层 `rclone copy`）按需或定时离线同步，前端页面不直接访问 Drive API。
4. **Slack（实时通知总线）**
   - 接收 GitHub Actions `notify` 任务的 Webhook 播报（无论成功或失败均推送）；部署成功时对比服务器 `current/revision` 与本次提交，附带本次新上线文章的完整 HTTPS 链接。

## 4. 域名迁移友好设计

- **内容相对路径**：所有 Markdown 文章内的配图（如 `./workspace.png`）与站内链接均采用相对路径，禁止硬编码域名。
- **构建时注入 `SITE_URL`**：`astro.config.mjs` 通过 `process.env.SITE_URL` 生成 `/rss.xml` 中的绝对链接；本地预览默认为 `http://localhost:8080`，生产由 GitHub Actions 传入 `https://${vars.BLOG_DOMAIN}`。
- **运行时注入 `BLOG_DOMAIN`**：由 `gateway` 消费；`Gateway.Caddyfile` 以 `{$BLOG_DOMAIN}` 反代 `blog:80` 并管理证书，注释块可启用旧域名 301。镜像内根 `Caddyfile` 仅 `:80` HTTP（本地预览与源站）。
- **HSTS（仅 HTTPS）**：`Gateway.Caddyfile` 用 `@https protocol https` 限定 HTTPS 响应携带 `Strict-Transport-Security: max-age=86400`；不含 `includeSubDomains` 与 `preload`。本地 `localhost:8080` 不经 `gateway`，无 HSTS。
  - **观察期**：上线后先用 `max-age=86400`（一天），用 `./scripts/verify-domain.sh` 确认证书、跳转与 RSS 域名仍正常。
  - **延长**：观察无异常后，可将 `max-age` 提高到例如 `31536000`（一年），仍建议暂不启用 `includeSubDomains`/`preload`，除非所有子域均已具备长期、可靠的 HTTPS（仅有 DNS 指向并不够）。
  - **回退**：若需放宽已被浏览器缓存的动态策略，可临时改为 `Strict-Transport-Security: max-age=0` 并部署；仅对实际收到该条有效 HTTPS 响应的客户端生效（本次未启用 preload）。待旧缓存过期后再移除该头或恢复目标时长。

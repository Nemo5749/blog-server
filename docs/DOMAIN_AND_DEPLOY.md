# 免费域名申请、公网部署与正式域名迁移手册

本手册记录从零申请 DuckDNS 免费域名、绑定 GCP 公网 IP、放行防火墙、初始化服务器到完成公网 HTTPS 验收的完整步骤，并在文末提供未来平滑迁移至正式 `.com` 域名的切换清单。

## 1. 申请 DuckDNS 免费域名并绑定 GCP 公网 IP

1. 浏览器打开 `https://www.duckdns.org/`，使用 GitHub 或 Google 账号登录（免费、无需绑卡）。
2. 在 **domains** 区域输入子域名前缀（**仅限小写字母、数字和连字符**，例如 `schnappi-one-mile`），点击 **add domain**。
3. 在刚生成的域名行中，将 **current ip** 改为你的 GCP 实例公网 IPv4 地址（例如 `34.4.219.233`），点击 **update ip**。
4. 确认解析已生效：
   ```sh
   dig +short schnappi-one-mile.duckdns.org A
   ```
   > 提示：若本机 DNS 被代理或 TUN 干扰（常见为 RFC 2544 的 `198.18.x.x` / `198.19.x.x`，或本地结果与公网不一致），请带上 GCP 公网 IP 运行 `./scripts/verify-domain.sh <你的域名> <GCP公网IP>`。脚本会用 Google 与 Cloudflare 的 DoH 交叉核对完整 A 记录集合，并在本地与公网不一致时告警；`198.20.x.x` 等非 RFC 2544 地址不会单凭网段判为假 IP。

## 2. 放行 GCP 防火墙（80 / 443 端口）

Caddy 通过 Let's Encrypt 的 HTTP-01（80 端口）与 TLS-ALPN-01（443 端口）自动签发和续期证书，两个端口必须对公网放行。

1. 登录 **GCP Console → Compute Engine → VM 实例**，点击你的实例名称。
2. 点击顶部 **修改（Edit）**。
3. 滚动到 **防火墙（Firewalls）**，勾选：
   - **允许 HTTP 流量（Allow HTTP traffic）**（绑定 `http-server` 网络标签）
   - **允许 HTTPS 流量（Allow HTTPS traffic）**（绑定 `https-server` 网络标签）
4. 拉到页面最底部点击 **保存（Save）**（无需重启实例，即时生效）。

可在服务器上核对标签是否生效（应返回 `["http-server","https-server"]`）：

```sh
curl -s -H "Metadata-Flavor: Google" http://metadata.google.internal/computeMetadata/v1/instance/tags
```

## 3. 初始化 GCP 1GB 实例

在 Debian / Ubuntu（`linux/amd64`）实例上，创建一个专供 GitHub Actions 使用的非 root 部署用户（如 `deploy`），并运行初始化脚本：

```sh
sudo id deploy >/dev/null 2>&1 || sudo useradd -m -s /bin/bash deploy
sudo ./scripts/init-gcp.sh deploy
```

脚本会自动完成且严格幂等：
- 创建并启用 `2 GiB` `/swapfile`（写入 `/etc/fstab` 持久化）
- 通过 Docker 官方源安装 Docker Engine 与 Docker Compose 插件（**不安装 Node.js**）
- 将 `deploy` 加入 `docker` 用户组并启用 `docker` 开机自启

确认初始化结果：

```sh
free -h
swapon --show
docker version --format '{{.Server.Version}}'
docker compose version
```

## 4. 触发生产部署与公网 HTTPS 验收

按 `docs/SETUP_CHECKLIST.md` 配齐 GitHub Repository Variables（`BLOG_DOMAIN`）与 Secrets 后，推送代码到 `main` 分支即可触发 `.github/workflows/deploy.yml` 自动上线。

### 一键公网验收脚本

在任意联网机器（本地 Mac / Linux 或云端开发机）运行：

```sh
./scripts/verify-domain.sh schnappi-one-mile.duckdns.org 34.4.219.233
```

日常验收（默认）与监控 worker 严格模式（`BLOG_MONITOR=1`）共用同一命令行：`./scripts/verify-domain.sh <域名> <GCP公网IP>`。默认模式在至少一个 DoH 可用时即可继续（仅一个可用时会 `[WARN]`，两个都失败则退出）；`BLOG_MONITOR=1` 时必须提供合法公网 IPv4，且 Google、Cloudflare DoH 均成功、两边 A 集合完全一致且**恰好**为该 IP，证书剩余有效期须 ≥ 14 天，否则非零退出。

脚本会依次校验 6 项指标，全部 `[PASS]` 且退出码为 `0` 表示公网验收通过：
1. DNS A 记录（DoH 共识或严格双 DoH）包含预期 GCP 公网 IP
2. TCP `80` 与 `443` 端口在已验证 IP 上可达（不连接意外地址）
3. `http://<域名>/` 自动返回 `301` / `308` 跳转至 `https://<域名>/`
4. `443` 端口 TLS 证书可读（严格模式额外检查 ≥ 14 天有效期）
5. `https://<域名>/` 返回 `HTTP 200`
6. `https://<域名>/rss.xml` 返回 `HTTP 200` 且条目链接与当前 HTTPS 域名一致

### 服务器运行态核查

登录 GCP 实例检查博客源站容器、外部网关与证书持久卷。博客项目 `team-blog` 仅运行 `team-blog-blog-1`（无宿主端口映射，显式接入外部网络 `team-blog_default`，镜像 `EXPOSE` 仅显示 `80/tcp` 元数据）；宿主 `0.0.0.0:80`/`443` 监听由独立仓库 `Nemo5749/vps-infra`（服务器目录 `~/vps-infra/current`）管理的 `gateway` 容器负责，并复用持久卷 `team-blog_caddy_data` / `team-blog_caddy_config`：

```sh
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
docker stats --no-stream team-blog-blog-1
docker network inspect team-blog_default --format '{{range .Containers}}{{.Name}} {{end}}'
docker volume ls --filter name=team-blog
```

公网网关的 Caddyfile、Compose 定义与日志请在独立网关目录 `~/vps-infra/current` 下核查。

### 常见排错

- **Caddy 日志出现 `Timeout during connect (likely firewall problem)`**：检查第 2 节 GCP 实例网络标签是否包含 `http-server` 与 `https-server`，并到独立网关目录 `~/vps-infra/current` 查看 `gateway` 容器日志与按 `Nemo5749/vps-infra` 流程重启/验证。
- **部署互斥与回滚边界**：`scripts/deploy-gcp.sh` 通过 Linux `flock` 锁定 `$HOME/.vps-deploy.lock`，与 `Nemo5749/vps-infra` 的网关发布互斥；`config` / `pull` / `up` 与失败回滚均严格只操作 `blog` 服务（`docker compose -p team-blog up -d --no-deps --wait blog`），即使上一 release 仍包含旧版 `gateway` 定义也不会重启旧版网关或操作 `team-blog_caddy_*` 卷。
- **迁移后禁止旧版回退与重跑旧 CI**：网关迁出到 `Nemo5749/vps-infra`（`~/vps-infra/current`）后，**不可**使用旧版 `deploy-gcp.sh` 整体回退，也**不可**在 GitHub Actions 中重跑迁移前的旧部署运行（旧脚本/旧 CI 会尝试启动或移除博客侧 `gateway` 容器，与独立网关争抢 `80`/`443` 端口）。跨版本与回滚均**勿** `docker volume rm` 删除 `team-blog_caddy_*` 卷。
- **SSH 连接被拒或 Host Key 不匹配**：确认 GitHub Secret `GCP_SSH_KNOWN_HOSTS` 与服务器 `/etc/ssh/ssh_host_ed25519_key.pub` 一致。

---

## 5. 未来迁移至正式 `.com` 域名的平滑切换清单

因为文章内所有图片和站内链接均采用相对路径，且 `SITE_URL` / `BLOG_DOMAIN` 全部参数化，迁移正式域名无需修改任何 Markdown 文章。按以下顺序操作；切换时长取决于 DNS 与证书签发，本文档不对停机时间作承诺。

1. **配置新域名 DNS**：在域名注册商（如 Cloudflare / Porkbun / Namecheap）为新域名（如 `blog.example.com`）添加 `A` 记录，指向同一台 GCP 实例公网 IP，等待生效（用 `dig +short blog.example.com A` 确认）。
   - **保留旧 DuckDNS 域名的 A 记录不要立即删除**，以便过渡期探活与后续 301 跳转。
2. **网关第一阶段（在 `Nemo5749/vps-infra` 保留旧主域、同时临时服务新域）**：在 `Nemo5749/vps-infra`（服务器目录 `~/vps-infra/current`）中，**先保持旧域名作为主域**（继续用于旧域 `/rss.xml` 验收，暂不对旧域配置 301），同时新增一条指向 `blog:80` 的临时站点块为新域名签发 TLS 证书并提供反代（保留与线上一致的 HSTS），并完成网关发布，例如：
   ```caddyfile
   {$BLOG_DOMAIN} {
       @https protocol https
       header @https Strict-Transport-Security "max-age=86400"

       reverse_proxy blog:80
   }

   blog.example.com {
       @https protocol https
       header @https Strict-Transport-Security "max-age=86400"

       reverse_proxy blog:80
   }
   ```
   > 原因：在博客镜像按新域名重新生成 `/rss.xml` 之前，若先将旧域改为 301 或先把网关主域验收切到新域，旧域会返回 301、新域 `/rss.xml` 仍含旧域链接，均会被 HTTPS + RSS 探活拦截。
3. **更新博客仓库 `BLOG_DOMAIN` 并发布新域博客**：
   - 将博客仓库 GitHub Repository Variable `BLOG_DOMAIN` 从旧域名改为新域名（例如 `blog.example.com`）：
     ```sh
     gh variable set BLOG_DOMAIN --repo Nemo5749/blog-server --body 'blog.example.com'
     ```
   - 在博客仓库通过 `workflow_dispatch` 或正常推送 `main` 触发 `.github/workflows/deploy.yml`：
     GitHub Actions 会用新 `SITE_URL=https://blog.example.com` 重新编译静态站点与 `/rss.xml` 并发布 `blog` 容器；由于网关已在上一步临时服务新域并完成证书签发，`deploy-gcp.sh` 对 `https://blog.example.com/` 与 `/rss.xml` 的本机 HTTPS 探活可直接通过。
4. **网关第二阶段（在 `Nemo5749/vps-infra` 切换新主域并给旧域配置 301）**：确认新域名博客发布完成后，在 `Nemo5749/vps-infra` 将网关主域变量 `BLOG_DOMAIN` 改为新域名（以新域完成网关侧 HTTPS + RSS 验收），并将旧域名站点块改为 `301` 永久重定向后重新发布网关，例如：
   ```caddyfile
   {$BLOG_DOMAIN} {
       @https protocol https
       header @https Strict-Transport-Security "max-age=86400"

       reverse_proxy blog:80
   }

   schnappi-one-mile.duckdns.org {
       redir https://{$BLOG_DOMAIN}{uri} 301
   }
   ```
5. **双域名验收**：
   ```sh
   ./scripts/verify-domain.sh blog.example.com 34.4.219.233
   curl -sSI https://schnappi-one-mile.duckdns.org/posts/first-post/ | head -n 5
   ```
   确认新域名所有检查 `[PASS]`，且旧域名文章地址返回 `HTTP/2 301` 并携带原路径跳转至 `https://blog.example.com/posts/first-post/`。
6. **后续清理（可选）**：观察数周、确认外部引用与 RSS 订阅者已切至新域名后，再在 `Nemo5749/vps-infra` 中移除旧域名重定向块，并清理 DuckDNS 记录。

### 未来其他站点（如游戏站）

其他站点放在**独立 Git 仓库**与独立 Compose 项目中运行，并由独立网关仓库 `Nemo5749/vps-infra`（`~/vps-infra/current`）统一接入外部网络并维护反代规则；博客仓库仅管理 `team-blog` 项目下的 `blog` 服务，不再承载网关配置。

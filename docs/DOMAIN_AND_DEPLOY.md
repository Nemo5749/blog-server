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

登录 GCP 实例检查双容器与证书持久卷。`docker ps` 的 **PORTS** 列里，宿主 `0.0.0.0:80`/`443` 映射应只出现在 `team-blog-gateway-1`；`blog` 无宿主端口映射，其镜像 `EXPOSE` 仅会显示为 `80/tcp` 等元数据，不代表对外发布：

```sh
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
docker stats --no-stream team-blog-blog-1 team-blog-gateway-1
docker volume ls --filter name=team-blog
docker logs --tail 50 team-blog-gateway-1
```

当前 release 的网关配置路径见 `~/team-blog/current/.env` 中的 `GATEWAY_CONFIG`（按 `Gateway.Caddyfile` SHA 固定在 `~/team-blog/gateway-config/` 下）。

### 常见排错

- **Caddy 日志出现 `Timeout during connect (likely firewall problem)`**（`docker logs team-blog-gateway-1`）：检查第 2 节 GCP 实例网络标签是否包含 `http-server` 与 `https-server`，保存后执行 `docker restart team-blog-gateway-1` 重试签发。
- **自旧单容器架构升级**：`deploy-gcp.sh` 会先 `up` 无宿主端口的新 `blog`，Compose 会替换仍占用 `80`/`443` 的旧 `blog` 并释放宿主端口，再启动 `gateway`，**无需手工提前停站**。证书卷名不变时可沿用 `team-blog_caddy_*` 卷；失败回滚勿 `docker volume rm`。若要从网关形态**回退**到旧单容器 release，须先停止并移除当前 `gateway` 以释放 `80`/`443`，再在该上一 release 目录执行 `docker compose -p team-blog up -d --wait`（固定项目名 `team-blog`，勿因目录名生成新项目）。网关 release 之间失败回滚由脚本直接在上一 release 目录执行同一条 `up` 命令，**不强制** `rm` 当前 `gateway`；手工恢复亦然。
- **SSH 连接被拒或 Host Key 不匹配**：确认 GitHub Secret `GCP_SSH_KNOWN_HOSTS` 与服务器 `/etc/ssh/ssh_host_ed25519_key.pub` 一致。

---

## 5. 未来迁移至正式 `.com` 域名的平滑切换清单

因为文章内所有图片和站内链接均采用相对路径，且 `SITE_URL` / `BLOG_DOMAIN` 全部参数化，迁移正式域名无需修改任何 Markdown 文章。按以下顺序操作；切换时长取决于 DNS 与证书签发，本文档不对停机时间作承诺。

1. **配置新域名 DNS**：在域名注册商（如 Cloudflare / Porkbun / Namecheap）为新域名（如 `blog.example.com`）添加 `A` 记录，指向同一台 GCP 实例公网 IP，等待生效（用 `dig +short blog.example.com A` 确认）。
   - **保留旧 DuckDNS 域名的 A 记录不要立即删除**，以便旧链接自动 301 跳转。
2. **启用 `Gateway.Caddyfile` 中的 301 永久重定向**：取消注释旧域名块，并保留与线上一致的 HSTS，例如：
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
3. **更新 GitHub Repository Variable**：将 `BLOG_DOMAIN` 从旧域名改为新域名（例如 `blog.example.com`）：
   ```sh
   gh variable set BLOG_DOMAIN --repo Nemo5749/blog-server --body 'blog.example.com'
   ```
4. **提交并推送 `Gateway.Caddyfile` 到 `main`**：
   ```sh
   git add Gateway.Caddyfile
   git commit -m "chore: migrate blog domain and redirect old duckdns host"
   git push origin main
   ```
   GitHub Actions 会用新 `SITE_URL=https://blog.example.com` 重新编译 RSS 和 `blog` 镜像；`gateway` 为新域名签发 HTTPS 并保留旧域名证书以完成 301 跳转。
5. **双域名验收**：
   ```sh
   ./scripts/verify-domain.sh blog.example.com 34.4.219.233
   curl -sSI https://schnappi-one-mile.duckdns.org/posts/first-post/ | head -n 5
   ```
   确认新域名所有检查 `[PASS]`，且旧域名文章地址返回 `HTTP/2 301` 并携带原路径跳转至 `https://blog.example.com/posts/first-post/`。
6. **后续清理（可选）**：观察数周、确认外部引用与 RSS 订阅者已切至新域名后，再移除 `Gateway.Caddyfile` 中的旧域名重定向块与 DuckDNS 记录。

### 未来游戏站（预留接入步骤）

游戏放在**独立 Git 仓库**与独立 Compose 项目中运行。接入时在博客 `docker-compose.yml` 为 `gateway` **同时**保留默认网络 `team-blog_default`（继续反代 `blog`）并加入 `external: true` 的游戏网络（示例 `game_default`）；在 `Gateway.Caddyfile` 取消注释 `game.example.com { reverse_proxy game:80 }` 类块。游戏域名、DNS 与容器由游戏仓库自行管理；本仓库文档与注释仅作接入模板，不代为开通生产资源。

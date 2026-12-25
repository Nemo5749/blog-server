# 凭据、通知与同步配置清单

本清单汇总生产流水线与离线同步所需的全部外部配置。所有密钥严禁写入代码仓库；环境变量名与说明同步维护在根目录 `.env.example` 中。

## 1. GitHub Repository Variables & Secrets

在 GitHub 仓库页面进入 **Settings → Secrets and variables → Actions**（或通过已登录的 `gh` CLI）配置以下项目：

### Repository Variables（非敏感配置）

| 名称 | 必填 | 示例值 | 说明 |
| --- | --- | --- | --- |
| `BLOG_DOMAIN` | 是 | `schnappi-one-mile.duckdns.org` | 博客公网域名，**纯小写主机名**，不带 `https://` 或尾部 `/` |
| `GCP_SSH_PORT` | 否 | `22` | GCP 实例 SSH 端口，未设置时默认 `22` |

### Repository Secrets（敏感凭据）

| 名称 | 必填 | 说明 |
| --- | --- | --- |
| `GCP_SSH_HOST` | 是 | GCP 实例当前公网 IPv4（与 DuckDNS A 记录、`verify-domain` 期望地址一致） |
| `GCP_SSH_USER` | 是 | 专用非 root 部署账号（推荐使用 `deploy`，已加入 `docker` 组） |
| `GCP_SSH_KEY` | 是 | 专供 GitHub Actions 使用的 SSH 私钥全文（勿复用个人电脑私钥） |
| `GCP_SSH_KNOWN_HOSTS` | 是 | 已核验的服务器公钥指纹行（格式 `<ip> ssh-ed25519 AAAA...`，非 22 端口写 `[<ip>]:<port>`） |
| `SLACK_WEBHOOK_URL` | 是 | Slack Incoming Webhook 地址（`https://hooks.slack.com/services/...`） |

> 说明：流水线推拉 GHCR 镜像复用 GitHub Actions 内置短期 `GITHUB_TOKEN`（`build` 仅声明 `packages: write`，`deploy` 仅声明 `packages: read`），无需额外创建长期 PAT。

### 专用部署密钥与 `known_hosts` 生成参考

在可信终端中生成独立部署密钥并将私钥直接写入 GitHub Secrets（用完即删本地临时私钥）：

```sh
umask 077
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

ssh-keygen -t ed25519 -f "$tmp/deploy_key" -C "github-actions-blog-server" -N ""

# 1. 将 "$tmp/deploy_key.pub" 追加到 GCP 服务器 /home/deploy/.ssh/authorized_keys（权限 700/600）
# 2. 通过已认证 SSH 读取服务器真实主机公钥写入 "$tmp/known_hosts"：
#    printf '%s %s\n' "<GCP_IP>" "$(ssh blog-server "awk '{print \$1\" \"\$2}' /etc/ssh/ssh_host_ed25519_key.pub")" > "$tmp/known_hosts"
# 3. 写入 GitHub Secrets：
gh secret set GCP_SSH_HOST --repo <owner>/<repo> --body '<GCP_IP>'
gh secret set GCP_SSH_USER --repo <owner>/<repo> --body 'deploy'
gh secret set GCP_SSH_KEY --repo <owner>/<repo> < "$tmp/deploy_key"
gh secret set GCP_SSH_KNOWN_HOSTS --repo <owner>/<repo> < "$tmp/known_hosts"
```

## 2. Slack Incoming Webhook 配置与轮换

1. 打开 `https://api.slack.com/apps` → **Create New App** → **From scratch** → 命名（如 `Blog Deploy Bot`）并选择团队工作区。
2. 在 App 设置页进入 **Incoming Webhooks**，打开 **Activate Incoming Webhooks** 开关。
3. 点击底部 **Add New Webhook to Workspace**，选择接收通知的频道（如 `#blog`）并点 **Allow**。
4. 复制生成的 `https://hooks.slack.com/services/...` 地址，写入 GitHub Secret：
   ```sh
   gh secret set SLACK_WEBHOOK_URL --repo <owner>/<repo> --body 'https://hooks.slack.com/services/...'
   ```
5. **密钥轮换**：若 Webhook 暴露，须在 Slack **先删除**旧 Incoming Webhook，新建后再 `gh secret set`（仅改 GitHub Secret 不会使旧 URL 失效）。

## 3. GCP 静态公网 IP、DuckDNS 与事故响应

DuckDNS 用运维 **GitHub 账号** OAuth 登录即可；**不要**把 DuckDNS token 写入仓库或 Actions Secret（本仓库不配名含 `DUCKDNS` 的 secret）。

### 3.1 预留 IP 只读核对

在博客 VM **同一 GCP 项目**、用具 `compute.readonly` 的凭据只读执行。本机若配置了多个 `gcloud` 账号，用 `--account` **仅作用于当次命令**（示例中的 `"$GCLOUD_ACCOUNT"` 先 `export` 为目标用户，勿把账号写进仓库）：

```sh
gcloud compute addresses list --filter='address="<公网 IPv4>"' \
  --format='table(name,region,address,status,addressType)' --account "$GCLOUD_ACCOUNT"

gcloud compute instances list --filter='networkInterfaces.accessConfigs.natIP="<公网 IPv4>"' \
  --format='table(name,zone,status)' --account "$GCLOUD_ACCOUNT"
```

`<公网 IPv4>` 与 `GCP_SSH_HOST` / 验收脚本登记值一致，勿写入仓库 Markdown。

- **API 报错**（如 `insufficient authentication scopes`、403）：视为**查询失败**，停止解读，先换凭据或权限；不算「无绑定」。
- **成功但两表均无行**：表示在该项目下未找到该 IP 的地址资源或 VM 绑定，需人工核对项目是否与实例一致。
- **地址表有行**：多为区域静态保留；记下 `region`。
- **仅实例表有行、地址表无行**：多为临时 IP；可在**原 VM 区域**对当前外网 IP 做「升级为静态」（数字不变）——**无需**改 DuckDNS、`GCP_SSH_HOST` 或 `KNOWN_HOSTS`。
- **公网 IPv4 数字发生变化**（换机、重绑、释放后新申请）：须按 §3.2 同步 DNS 与 `GCP_SSH_HOST`；`GCP_SSH_KNOWN_HOSTS` 仅更新 IP（或 `[ip]:port`）前缀。**仅当**服务器 SSH **主机公钥**变更时才重采 `ssh_host_ed25519_key.pub` 并改 `KNOWN_HOSTS`，与轮换 Actions 部署密钥无关。

公网验收：`./scripts/verify-domain.sh <BLOG_DOMAIN> <期望 IPv4>`。

### 3.2 仅当公网地址**改变**时的同步顺序

1. GCP：完成保留/绑定，确认 VM 外网已是目标 IPv4。
2. DuckDNS：**update ip** 为同一数字。
3. GitHub：`GCP_SSH_HOST` 改为新 IPv4；若仍用原主机密钥，只改 `GCP_SSH_KNOWN_HOSTS` 行首 IP（非 22 端口用 `[ip]:port` 格式）。主机重装导致公钥变更时，再按 §1 重采指纹更新 `KNOWN_HOSTS`。
4. 用 Actions **workflow_dispatch** 或下一次正常 `main` 部署验证 SSH；勿为触发展示而推空提交。
5. `verify-domain` 全部 `[PASS]`。

**回退**：仅当目标 IPv4 **仍在 GCP 上保留且仍绑定博客 VM** 时，才可把 DuckDNS / Secrets 改回该地址；**已释放或已指向别处的旧 IP 不得作为回退目标**。应用层回滚由 `deploy-gcp.sh` 在 `$HOME/.vps-deploy.lock`（Linux `flock`）互斥保护下，于上一 `release` 目录仅执行 `docker compose -p team-blog up -d --no-deps --wait blog` 并沿用该目录 `.env`（即使上一 release 仍含 `gateway` 定义也不会触碰网关）；公网网关由独立仓库 `Nemo5749/vps-infra`（`~/vps-infra/current`）管理，**勿删除** `team-blog_caddy_data` / `team-blog_caddy_config` 卷。网关迁出后，**不可**使用旧版脚本整体回退，也**不可**重跑迁移前的旧 CI。回滚不修复 DNS。

### 3.3 MFA 与凭据

- `gh api user --jq 'if .two_factor_authentication == true then true elif .two_factor_authentication == false then false else "unknown" end'` — `unknown` 时到 GitHub 网页确认 MFA，**不得**把 `null` 当 `false`。
- 更新 GitHub Secret **不会自动**使 Slack Webhook、旧部署私钥或 DuckDNS API token 在签发端失效；须在各签发端**显式撤销**后再写入新 Secret。轮换前须保留可用的独立管理渠道（如已授权的运维 SSH / 控制台），避免把自己锁在门外。

| 暴露项 | 须到签发端撤销 | 再更新 Secret |
| --- | --- | --- |
| `SLACK_WEBHOOK_URL` | Slack 删旧 Incoming Webhook | `gh secret set SLACK_WEBHOOK_URL` |
| `GCP_SSH_KEY` | 在服务器 `~deploy/.ssh/authorized_keys` 中**删除与泄漏公钥匹配的那一行**（勿删整份文件、勿清空他人条目）；与 `KNOWN_HOSTS` 无关 | 新密钥对 + `GCP_SSH_KEY` |
| 服务器 SSH **主机**密钥变更 | 重采 `ssh_host_ed25519_key.pub` | `GCP_SSH_KNOWN_HOSTS` |
| DuckDNS token 泄漏 | DuckDNS 控制台**重置 token**（登出≠令牌失效）；核对 A 记录 | （通常无 GitHub Secret） |

## 4. Google Drive 离线同步（`rclone` 授权清单）

Google Drive 仅用于离线草稿/素材同步与异地备份，严禁在网页前端实时调用。

### 安装与首次授权

```sh
# macOS
brew install rclone

# Debian / Ubuntu（若在服务器执行异地备份）
sudo apt-get update && sudo apt-get install -y rclone
```

以实际运行 `scripts/sync-gdrive.sh` 的系统用户身份执行交互式配置：

```sh
rclone config
```

按提示依次选择：
1. `n`（New remote）→ 名称输入 `gdrive`
2. Storage 选择 `Google Drive`（`drive`）
3. `client_id` / `client_secret` 留空回车（或填入团队自建 Google Cloud OAuth 凭据）
4. `scope` 选择 `1`（Full access）或按最小权限选 `3`（仅访问 rclone 创建的文件）
5. 按浏览器提示完成 OAuth 授权（无浏览器环境可用 `rclone authorize "drive"` 在本地电脑获取 token 后粘贴）
6. 验证连通：
   ```sh
   rclone lsd gdrive:
   ```

### 使用 `scripts/sync-gdrive.sh`

参考 `.env.example` 导出路径变量后，**务必先加 `--dry-run` 预演**：

```sh
# 从 Drive 拉取草稿与素材到本地暂存目录（不删除本地已有文件）
GDRIVE_ASSETS_REMOTE=gdrive:team-blog/assets \
LOCAL_ASSETS_DIR=./drive-staging \
./scripts/sync-gdrive.sh assets --dry-run

# 将已打包好的本地备份推送到 Drive
LOCAL_BACKUP_DIR=/var/backups/team-blog \
GDRIVE_BACKUP_REMOTE=gdrive:team-blog/backups \
./scripts/sync-gdrive.sh backup --dry-run
```

确认输出文件清单无误后，去掉 `--dry-run` 执行正式同步。脚本固定使用 `rclone copy --transfers 1 --checkers 2`，避免在 1 GB 内存实例上引发内存峰值，且不会误删目标端已有文件。

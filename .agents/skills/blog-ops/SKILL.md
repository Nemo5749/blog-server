---
name: blog-ops
description: Use when checking GitHub Actions CI runs/warnings/logs, running read-only npm lockfile security audits and diffs in the Dockerfile Node image, inspecting GCP runtime status or verifying public domain/HTTPS, or running Google Drive sync/backup dry-runs via rclone.
---

# blog-ops

本仓库 CI 流水线查询、依赖安全审计、GCP 运行态检查、公网域名验收与 Google Drive 离线同步的标准入口。默认仅在本地开发机执行，**禁止在 GCP 服务器安装本套 Python/CLI 开发依赖**。

## 触发场景

- 查询、带超时监控 GitHub Actions 构建/镜像推送/部署/Slack 通知步骤、弃用告警与脱敏日志。
- 在与 `Dockerfile` 匹配的 Node 构建镜像中对 `package-lock.json` 做只读依赖审计、保存历史报告与对比差异。
- 经用户显式授权只读读取 GCP 内存、Swap、磁盘与 Caddy 容器状态，或复用 `scripts/verify-domain.sh` 做公网域名与 HTTPS 验收。
- 复用 `scripts/sync-gdrive.sh` 对 Google Drive 执行素材拉取（`sync`）或异地备份（`backup`），默认 `--dry-run` 预演。

## 最小命令

```sh
# GitHub Actions CI（只读查询；Slack 步骤通过不等于已读）
./scripts/blog ci status
./scripts/blog ci warnings
./scripts/blog ci logs --failed-only
./scripts/blog ci watch --timeout 600

# 依赖审计（只读挂载锁文件，禁止自动升级或修改锁文件）
./scripts/blog audit
./scripts/blog audit report
./scripts/blog audit diff

# GCP 运行态（需显式授权）与公网域名验收
./scripts/blog server status --authorized --host <host> --user <user>
./scripts/blog server verify <domain> [expected-ip]

# Google Drive 同步与备份（默认 --dry-run；确认后再传 --execute）
./scripts/blog drive sync --dry-run
./scripts/blog drive backup --dry-run
```

## 权限与安全边界

- **查询与变更分离**：绝不借运维命令触发 `git push`、重新部署、Slack 播报、远程清理或未授权上传。
- **接口异常绝不粉饰**：无凭证、网络失败、API 报错或 JSON 损坏时必须失败返回，绝不解释为“无漏洞”“无告警”或“部署成功”。
- **保护敏感凭据**：`server status` 与 `ci logs` 禁止打印 SSH 配置、私钥、完整环境变量、Webhook 或 Token。
- **锁文件不可变**：`audit` 仅以 `:ro` 只读挂载 `package.json`/`package-lock.json` 到 `Dockerfile` 匹配的 Node 容器中运行，绝不自动升级。
- **Drive 保留目标独有文件**：维持 `rclone copy` 增量语义，默认 `--dry-run`，仅在用户明确授权并传 `--execute` 时才实际传输。

## 失败处理

- **退出码 2**：缺少 `gh` / `rclone` / `docker`、未登录授权、缺少 `--authorized` 或路径环境变量缺失。
- **退出码 1**：CI 运行失败/超时、接口或网络异常、域名验收项失败、或 `rclone` 执行失败。先读失败详情与日志产物，切勿盲目重试写操作。

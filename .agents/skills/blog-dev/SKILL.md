---
name: blog-dev
description: Use when checking team-blog repository status, running preflight checks (staged/worktree/fix), managing the local Docker preview at 127.0.0.1:8080, creating/listing/verifying layout snapshots in ../blog-archives/, or starting an isolated read-only historical archive preview.
---

# blog-dev

本仓库开发状态查询与本地 Docker 预览的标准入口。具体逻辑全部由 `tools.blog_cli` 实现，优先调用最小命令，避免手写临时 shell 探测脚本。

## 触发场景

- 接手项目或开始工作前，汇总分支、工作区改动、上游差异、Docker 预览状态与最新存档。
- 启动、重启、停止本地 `127.0.0.1:8080` 预览容器 `team-blog-local`。
- 检查预览页面、RSS、静态资源健康状态，或读取 `team-blog-local` 日志与内存采样。
- 整体页面改版前制作完整存档（源码白名单 + 静态站点 + 截图 + 清单 + SHA-256），列出或校验历史存档，或在独立回环端口（如 `127.0.0.1:18808`）只读预览历史版本。
- 提交前按暂存区与工作区分开执行只读规范检查（空白、换行、JSON/YAML/TOML、合并冲突、Ruff、敏感文件、1 MiB 限制、静态构建模式、Docker 上下文、文章相对路径），或在明确授权下执行 `--fix`。

## 最小命令

仓库内直接运行 `./scripts/blog`（无需宿主机 Node.js，也无需安装全局快捷命令），或使用模块形式 `uv run --locked python -m tools.blog_cli`：

```sh
# 只读状态总览（默认 --brief；程序解析加 --json；展开文件列表加 --verbose）
./scripts/blog status
./scripts/blog status --json

# 构建并启动本地预览（复用 scripts/test-local.sh，自动校验首页/文章/标签/关于/RSS/资源）
./scripts/blog preview

# 仅执行只读健康检查（不重建容器）
./scripts/blog preview check

# 只读采样内存（含采样时间、单位、50 MB 常驻目标与 256 MiB 上限说明）
./scripts/blog preview stats

# 只读查看容器日志
./scripts/blog preview logs --brief

# 仅重启或停止目标容器 team-blog-local
./scripts/blog preview restart
./scripts/blog preview stop

# 改版存档、列出、校验与独立只读历史预览
./scripts/blog snapshot pre-home-redesign
./scripts/blog snapshot list
./scripts/blog snapshot verify <archive-id>
./scripts/blog snapshot preview <archive-id>
./scripts/blog snapshot preview --stop

# 提交前检查（默认严格只读；--fix 仅改工作区且不自动暂存）
./scripts/blog check
./scripts/blog check --staged --json
./scripts/blog check --fix
```

## 权限与边界

- **只读与写入分离**：`status`、`check`（不含 `--fix`）、`preview check`、`preview stats`、`preview logs` 均为只读，无副作用；`check --fix` 只修改工作区文件并展示差异，绝不自动 `git add`；`preview`、`preview restart`、`preview stop` 仅操作目标容器 `team-blog-local`。
- **保护无关服务**：绝不停止或修改 8081 提案容器（如 `home-review-local`）及其他无关容器；端口 8080 被占用时只报告冲突并退出（退出码 2）。历史预览仅绑定回环高端口（默认 `127.0.0.1:18808`），禁止使用 8080/8081，且挂载 `:ro`。
- **不覆盖旧预览、不采信残缺存档**：制作存档时默认从当前容器导出 `site/` 并显式标注工作区源码与运行中容器是否一致；存档缺失组件或 `SHA256SUMS` 校验失败时，不得将其当作回滚依据。
- **不串联发布动作**：本技能不执行 `git commit`、`git push` 或生产部署；推送 `main` 会触发生产构建与 Slack 通知，须等用户明确指令。
- **单次内存采样限制**：`preview stats` 仅反映单次瞬时占用，不能作为长期满足 50 MB Caddy 常驻目标的充分证明。

## 失败处理

- **退出码 2（前置条件缺失/参数错误）**：
  - Docker 未启动：在 macOS 若安装了 Colima，按输出提示先执行 `colima start`；其他环境启动对应 Docker 守护进程（不强制安装 Colima）。
  - 8080 端口冲突或同名容器归属不符：先由人工核对占用进程/容器，勿强行覆盖。
- **退出码 1（构建或健康检查失败）**：
  - 查看输出中 `../blog-reports/<run-id>/build.log` 产物路径或运行 `./scripts/blog preview logs --brief` 定位根因。
  - 若构建超时，先执行 `./scripts/blog status` 核实容器状态，避免盲目重复构建。

## 人工验收

- 页面视觉观感、文案排版与交互体验在 `http://127.0.0.1:8080/` 由人工确认。
- 验证完成后如需释放资源，运行 `./scripts/blog preview stop`。

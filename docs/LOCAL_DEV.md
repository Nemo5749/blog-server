# 本地开发与多端 Git 协同指南

本文说明如何在本地用 Docker 完成单博客打包验证、撰写新文章，以及在多台电脑（本地电脑 / 云电脑）之间无缝切换开发。

## 1. 首次克隆与环境准备

在任意一台新电脑上，仅需安装 **Git**、**Docker（含 Compose 插件）** 和 **uv**（用于本地 `pre-commit` 检查；无需在宿主机安装 Node.js）。

```sh
git clone https://github.com/Nemo5749/blog-server.git
cd blog-server
uv sync --locked
uv run --locked pre-commit install
uv run --locked pre-commit run --all-files
```

> 说明：
> - Python / `uv` 仅用于开发机的提交前检查与本地博客 CLI（`tools/blog_cli`），无需在宿主机安装 Node.js。
> - 若在 macOS 的 `zsh` 中习惯直接粘贴带 `#` 注释的命令，可执行 `echo 'setopt interactivecomments' >> ~/.zshrc && source ~/.zshrc`。

## 2. 本地博客 CLI 与 Docker 预览

新克隆完成 `uv sync --locked` 后，可直接在仓库根目录调用模块入口或轻量包装脚本 `./scripts/blog`：

```sh
uv run --locked python -m tools.blog_cli --help
./scripts/blog status
./scripts/blog status --json
./scripts/blog preview
./scripts/blog preview stats
./scripts/blog preview logs --brief
./scripts/blog preview restart
./scripts/blog preview stop
```

- `./scripts/blog preview` 内部复用 `./scripts/test-local.sh`，使用多阶段 `Dockerfile`（`node:24-alpine` 编译静态站点 → `caddy:alpine` 提供服务）构建 `team-blog:local` 镜像并启动 `team-blog-local` 容器，启动后会自动校验首页、实际存在的文章、标签页、关于页、RSS 的 XML 与站点地址、关键图片及静态文件。
- 也可以继续直接运行现有脚本 `./scripts/test-local.sh`。
- 只操作目标容器 `team-blog-local`，不干扰 8081 等其他本地容器；若 8080 端口被占用会直接报错退出。
- 如需在终端直接输入 `blog`（可选），请先确认当前 PATH 中没有同名命令（`command -v blog`），再按需添加到用户目录；`./scripts/blog` 会自动按当前 Git 根目录定位工程，避免多份克隆串用：

```sh
# 仅在未占用 `blog` 命令名时可选配置
command -v blog || ln -s "$PWD/scripts/blog" ~/.local/bin/blog
```

修改文章或样式后，重新执行 `./scripts/blog preview`（或 `./scripts/test-local.sh`）即可重建并刷新 `http://127.0.0.1:8080/`。手动排错时也可直接使用原生命令：

```sh
curl -fsS -o /dev/null -w '首页 HTTP %{http_code}\n' http://localhost:8080/
curl -fsS -o /dev/null -w 'RSS HTTP %{http_code}\n' http://localhost:8080/rss.xml
docker stats --no-stream team-blog-local
docker logs team-blog-local
docker stop team-blog-local
```

### 自动截图与浏览器交互测试（可选 `ui` 依赖组）

如需运行自动截图和交互/响应式测试，先在开发机安装可选 `ui` 依赖组和 Playwright Chromium（基础 `status` / `preview` 命令不需要此依赖）：

```sh
uv sync --locked --group ui
uv run --locked --no-sync playwright install chromium
```

确保本机预览已运行（默认 `http://127.0.0.1:8080`，也可用 `--base-url` 指定其他预览地址）后运行：

```sh
./scripts/blog screenshot home --theme dark
./scripts/blog screenshot article --mobile
./scripts/blog screenshot --all
./scripts/blog ui test
./scripts/blog ui test responsive
./scripts/blog ui test music
./scripts/blog ui test soup
```

截图、JSON 报告和失败定位图默认输出到仓库外的 `../blog-reports/<run-id>/`，不覆盖已有结果，也不影响真实浏览器的主题和播放状态。

### 改版存档、历史预览与视觉对比

在大改版前可先执行存档，产物保存在仓库外的 `../blog-archives/<时间戳>-<名称>/`（含白名单源码 `source.zip`、静态站点 `site/`、确定性截图 `screenshots/`、`manifest.json` 与 `SHA256SUMS`）：

```sh
./scripts/blog snapshot pre-home-redesign
./scripts/blog snapshot list
./scripts/blog snapshot verify <archive-id>
./scripts/blog snapshot preview <archive-id>       # 只读预览于 127.0.0.1:18808，不影响 8080/8081
./scripts/blog snapshot preview --stop
./scripts/blog ui diff --baseline <archive-id>     # 视觉对比（需 ui 组中的 Pillow）
```

- 存档默认不覆盖运行中的 `8080` 预览，并在清单中明确标注当前源码与已运行容器是否一致。
- `ui diff` 仅对同页面、主题、视口与渲染条件的截图计算差异，输出差异比例与标注图，不自动更新基准图。

### 提交前检查与美术资源管理

```sh
./scripts/blog check                                            # 只读分别检查暂存区、工作区与项目规则
./scripts/blog check --staged --json                            # 仅检查暂存区（严格不写回文件）
./scripts/blog check --fix                                      # 显式修复工作区格式并返回差异（不自动暂存）
./scripts/blog assets scan                                      # 扫描图片尺寸/格式、音视频、重复项与原始素材风险
./scripts/blog assets unused                                    # 只读列出疑似未引用素材与依据（保留动态/约定项）
./scripts/blog assets optimize --input <源> --output <输出目录>  # 生成 WebP 交付副本，保留原图/透明通道/动画
```

### 文章与音乐资源管理

每篇新博客都要先写不编号的精简导言，概括主题、具体好处和典型适用场景。导言用三级标题，正文从第 1 章开始。参见[导言写法和 Markdown 示例](../.agents/skills/blog-content/SKILL.md#新博客导言)。

每篇文章的「延伸阅读」用 Frontmatter 的 `related` 单独绑定 0～3 篇已有文章。参见[延伸阅读示例和校验规则](../.agents/skills/blog-content/SKILL.md#文章延伸阅读)。

新建或修改博客时，多系统命令必须启用 `osAware: true` 并使用站点现有的系统切换按钮。参见[多系统命令的 Markdown 示例和验收步骤](../.agents/skills/blog-content/SKILL.md#多系统命令切换)。

```sh
./scripts/blog post new <slug> --title "标题" --description "摘要"  # 创建 src/content/posts/<slug>/index.md（加 --with-images 可建配图目录）
./scripts/blog post check                                          # 校验 Frontmatter、图片、相对路径、锚点与 RSS 收录
./scripts/blog post preview first-post                             # 复用 Docker 预览并校验返回文章地址
./scripts/blog music check                                         # 核查音频/封面/时长/体积/歌词时间轴与首曲显示
./scripts/blog music add --edition hills --title "曲名" --audio <文件>  # 默认仅预览拟改内容，确认授权后加 --apply --license-confirmed 写入
```

### CI、依赖审计、服务器与 Drive 运维（仅限本地开发机）

```sh
./scripts/blog ci status                             # 汇总最新 CI 构建、部署与 Slack 步骤（Slack 通过不等于已读）
./scripts/blog ci warnings                           # 汇总作业告警与弃用警告
./scripts/blog audit report                          # 在与 Dockerfile 匹配的 Node 镜像中只读审计锁文件并保存报告
./scripts/blog audit diff                            # 对比历史审计报告的新增与已解决项
./scripts/blog server verify <域名> [GCP公网IP]       # 复用 scripts/verify-domain.sh 验收 DNS/80/443/HTTPS/RSS
./scripts/blog drive sync --dry-run                  # 预演从 Drive 拉取素材（保留目标独有文件，确认后传 --execute）
./scripts/blog drive backup --dry-run                # 预演向 Drive 增量备份
```

### 动画分析与验收（可选 `animation` 依赖组与 FFmpeg）

如需对参考视频抽帧并用 OpenCV 提取轨迹，可按需安装已有 `animation` 依赖组（不影响基础 CLI）：

```sh
uv sync --locked --group ui --group animation
./scripts/blog motion extract --input <本地原片> --start 0 --duration 2 --fps 10 --preset soup-pot
./scripts/blog motion analyze --input assets/design/soup-pot/motion.json
./scripts/blog motion compare --reference assets/design/soup-pot/motion.json --candidate assets/design/soup-pot/playback.json
```

原始视频和逐帧结果保存在 Git 之外的 `../blog-reports/<run-id>/`，分析与对比均不自动修改线上动画。

## 3. 新增文章与相对路径规范

每篇文章放在独立的目录中：

```text
src/content/posts/<slug>/
├── index.md
└── diagram.png
```

- `<slug>` 使用小写英文、数字和连字符（例如 `ssh-tunnel-guide`），最终上线路径为 `/posts/<slug>/`。
- Frontmatter 必填字段（定义见 `src/content.config.ts`）：

```markdown
---
title: 文章标题
description: 一句话摘要，会显示在首页列表与 RSS 描述中。
published: 2026-12-12
---
```

- **相对路径红线**：
  - 配图放在同目录，正文用 `./diagram.png` 引用（不要使用 `https://...` 硬编码本站域名，也不要直接贴 Google Drive 链接）。
  - 站内链接使用相对路径（如返回首页用 `../../`）。
- 首页与 `/rss.xml` 会按 `published` 字段倒序自动排列。

## 4. 从 Google Drive 拉取草稿/素材（可选）

如果非技术成员将草稿或原图上传到了 Google Drive，按 `docs/SETUP_CHECKLIST.md` 完成 `rclone config` 后，用脚本先做 `--dry-run` 预演再同步：

```sh
set -a
GDRIVE_ASSETS_REMOTE=gdrive:team-blog/assets
LOCAL_ASSETS_DIR=./drive-staging
set +a

./scripts/sync-gdrive.sh assets --dry-run
./scripts/sync-gdrive.sh assets
```

`drive-staging/` 已被 `.gitignore` 忽略。筛选并压缩后的正式图片再手动拷入对应 `src/content/posts/<slug>/` 目录并提交（单文件须小于 `1 MiB`）。

## 5. 多端切换与提交纪律

1. **开工前先同步最新代码**：
   ```sh
   git pull --ff-only
   ```
2. **按独立模块验证后再提交**，提交信息遵循 Conventional Commits（`feat:`、`fix:`、`docs:`、`chore:`、`ci:`）：
   ```sh
   git status --short --branch
   git add <修改的文件>
   git commit -m "feat: add post on ..."
   git push origin main
   ```
3. **推送即触发生产发布**：推送或合并到 `main` 后，GitHub Actions 会自动编译 `linux/amd64` 镜像、部署到 GCP 并在 Slack 发送结果与新文章链接。
4. **离开当前电脑前确认工作区干净**：执行 `git status --short --branch`，确认没有遗留未推送的提交。

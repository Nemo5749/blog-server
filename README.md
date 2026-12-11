# 小组博客

小组成员用 Markdown 在 GitHub 共同维护文章。本站使用 Astro 7 静态输出和 Tailwind CSS 4，提供文章列表、详情页与 RSS。

## 阶段 1 本地验收

在仓库根目录运行以下命令。源码以只读方式挂载，npm 依赖和构建产物均保存在临时容器内。按 Ctrl+C 结束预览。

```sh
docker run --rm -it -p 127.0.0.1:8080:8080 \
  -v "$PWD:/source:ro" -w /app -e SITE_URL=http://localhost:8080 \
  node:24-alpine sh -ec '
    cp -R /source/src /source/package*.json /source/astro.config.mjs /source/tsconfig.json .
    npm ci && npm run build
    test -s dist/index.html && test -s dist/posts/first-post/index.html && test -s dist/rss.xml || exit 1
    exec ./node_modules/.bin/astro preview --host 0.0.0.0 --port 8080
  '
```

打开 `http://localhost:8080/`，进入《在 Windows 上运行 LiteLLM，让远端程序通过 SSH 调用》，检查端口转发示意图、代码块和文末返回链接。访问 `http://localhost:8080/rss.xml` 可检查订阅条目的文章地址。生产站点地址由构建时的 `SITE_URL` 注入。

新增文章时创建 `src/content/posts/<slug>/index.md`（slug 使用小写英文、数字和连字符），填写 `title`、`description`、`published`，配图放在同一目录。首页与 RSS 按发布日期倒序排列。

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
- GCP 实例为 1 GB 内存、30 GB 磁盘，计划配置 2 GB Swap。线上仅运行 Caddy，证书保存在 Docker 卷中。容器内存上限为 256 MB，常驻内存目标为 50 MB 以内，部署后实测。
- Google Drive 保存草稿、原始媒体与异地备份，使用 rclone 离线同步。Slack 接收部署结果和新文章通知。

## 交付顺序

| 阶段 | 验收内容 |
| --- | --- |
| 1 · 博客骨架 | 静态首页与文章页、Markdown 本地图片、RSS、可配置站点地址 |
| 2 · 容器展示 | 多阶段镜像、Caddy、Compose、本地 8080 端口访问 |
| 3 · 云端部署 | GitHub Actions、GCP 初始化、Drive 备份、Slack 通知、环境变量模板 |
| 4 · 公网验收 | DuckDNS 绑定、防火墙、HTTPS 检查、域名迁移与协作文档 |

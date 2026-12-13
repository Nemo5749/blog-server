---
name: blog-content
description: Use when scanning blog images/audio/video assets, detecting suspected unused delivery assets, or generating non-destructive WebP delivery copies via blog assets commands.
---

# blog-content

本仓库美术与媒体素材巡检、未引用排查及交付图优化的标准入口。具体逻辑全部由 `tools.blog_cli`（`assets`）实现。

## 触发场景

- 巡检 `public/`、`src/content/posts/`、`assets/` 中的图片尺寸与格式、音视频体积、重复文件，以及可能误入 Git 或 Docker 镜像的原始素材。
- 排查交付目录中疑似未引用的静态素材（保留动态引用和无法静态确认的文件）。
- 将原始图片批量或单张转换为独立输出目录的 WebP 交付副本（保留原图、透明通道和动画帧）。

## 最小命令

```sh
# 扫描素材尺寸、格式、音视频体积、重复项与原始素材泄漏风险（只读，不依赖 Pillow）
./scripts/blog assets scan
./scripts/blog assets scan --verbose

# 排查疑似未引用交付素材（只读，不会删除文件）
./scripts/blog assets unused

# 生成 WebP 交付副本（必须明确输入与独立输出目录；需已安装可选组 ui 中的 Pillow）
./scripts/blog assets optimize --input <原图或目录> --output <独立输出目录>
```

## 权限与边界

- **`scan` 与 `unused` 严格只读**：绝不自动删除疑似未引用文件；对于浏览器约定图标或存在动态路径拼接的目录明确予以保留。
- **`optimize` 非破坏性交付**：强制 `--output` 与输入目录隔离，保留原图、透明通道与必要动画帧，绝不覆盖原件、删除文件或自动改写代码/文章中的引用路径。
- **1 MiB 单文件红线**：进入 Git 的正式配图与音频须控制在 1 MiB 以内；无损母带和原始视频留在 `.gitignore` 与 `.dockerignore` 排除目录（如 `assets/music/originals/`、`assets/staging/`）。

## 失败处理

- **退出码 2**：输入/输出路径非法或相同，或运行 `assets optimize` 时未安装 `ui` 依赖组中的 Pillow（按提示执行 `uv sync --locked --group ui`）。
- **退出码 1**：`assets scan` 发现超 1 MiB 素材或可能进入 Git / Docker 镜像的原始素材；先转移或压缩优化后再复检。

## 人工验收

- 检查 `assets optimize` 生成的 WebP 画质、透明边缘和动图播放是否符合预期，再由人工决定替换目录与更新引用。

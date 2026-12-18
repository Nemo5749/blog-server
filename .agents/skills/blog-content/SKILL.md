---
name: blog-content
description: Use when creating/checking/previewing Markdown blog posts, validating or adding licensed tracks to the hills/lake music playlists, scanning blog images/audio/video assets, detecting suspected unused assets, or generating WebP delivery copies.
---

# blog-content

本仓库文章管理、音乐资源核查与美术素材巡检的标准入口。具体逻辑全部由 `tools.blog_cli`（`post`、`music`、`assets`）实现。

## 触发场景

- 新建 Markdown 文章模板（`src/content/posts/<slug>/index.md`）、检查 Frontmatter/相对路径/锚点/图片/RSS，或启动单篇文章预览。
- 核查山间/湖畔歌单音频、封面、实测时长、1 MiB 体积限制、歌词时间轴与首曲显示一致性，或协助添加有发布授权的新曲目。
- 巡检 `public/`、`src/content/posts/`、`assets/` 中的图片尺寸与格式、音视频体积、重复文件，以及可能误入 Git 或 Docker 镜像的原始素材。
- 排查交付目录中疑似未引用的静态素材（保留动态引用和无法静态确认的文件）。
- 将原始图片批量或单张转换为独立输出目录的 WebP 交付副本（保留原图、透明通道和动画帧）。

## 新博客导言

每篇新博客都要写精简导言，放在 Frontmatter 结束标记之后、正文第一个 `##` 标题之前。参考 [LiteLLM 文章](../../../src/content/posts/first-post/index.md) 的开头。

1. 用一两句话说明主题和读者能解决的问题。标题随主题调整，非工具类文章可写“读完能学到什么？”。
2. 分条列出具体好处或收获。每条加粗关键词，用一句话说清效果。条数按内容决定，同一个好处只说一次。
3. 单列典型适用场景，每项只写加粗的场景名。必要条件用短括号注明，省去冒号后的解释。
4. 操作步骤、配置参数和原理放在正文，避免在导言里重复速览或铺陈背景。

以下示例节选自工具类教程的写法。

```markdown
### 这套工具能做什么？

LiteLLM 在本机接收多个 Agent 的请求，再转发给对应的模型服务商。

- **集中管理密钥**，各个 Agent 无需分别保存上游 API Key。
- **自定义模型别名**，更换模型时只需修改一份配置。

### 典型适用场景

- **仅本机使用（无需 SSH）**
- **远端服务器借道本地（按需叠加 SSH）**

## 1. 安装依赖
```

导言小标题用 `###`，不加编号。第一个 `## 1.` 留给正文。需要安装依赖的上手教程以独立的安装章节开篇，其他文章按主题命名第一章。预览时确认导言在正文之前可见，章节导航从正文第 1 章开始，且没有导言条目。

## 文章延伸阅读

新写文章时阅读候选文章的摘要和相关段落，挑选能解释前置知识、补充原理或提供下一步实操的内容。把最值得接着读的一篇放在第一位。修改文章时复核原有绑定，保留作者指定的顺序。

在 Frontmatter 中按展示顺序填写 0～3 个文章目录名。例如 LiteLLM 教程先推荐 API 入门，再推荐 Harness 原理。

```yaml
related:
  - local-ai-agent-api-guide
  - how-harness-works
```

- 每篇文章独立配置，允许单向关联。不要按分类、标签或时间自动补齐，也不要随机推荐。
- 只填 `src/content/posts/<slug>/index.md` 中的 `<slug>`。公开文章只能引用随站点发布的文章。构建时检查数量、重复项、自身引用和目标是否存在。
- 没有合适的推荐时省略 `related` 或填写 `related: []`，页面会隐藏整个「延伸阅读」区域。
- 重命名或删除文章时，同步更新其他文章中的引用。运行 `./scripts/blog post check` 和 `./scripts/blog preview`，检查文末卡片的顺序与链接。

## 多系统命令切换

新建和修改文章时遵守 [AGENTS.md](../../../AGENTS.md) 的多系统命令规则。只要有一步按系统提供不同命令，就在文章顶部的 Frontmatter 中加入 `osAware: true`。每一步都按下面的格式组织，页面会自动生成与全篇联动的按钮。

````markdown
检查 Python 版本。

- **macOS**：
  ```sh
  python3 --version
  ```
- **Linux**：
  ```sh
  python3 --version
  ```
- **Windows**：
  ```powershell
  py --version
  ```
````

- 只列实际支持的系统。每个系统用一个连续的无序列表项，以加粗的系统名开头。保持代码围栏、命令和专属说明都缩进在对应列表项内。通用说明放在整组前后。
- 同一步骤覆盖 macOS 和 Linux 时，分别保留两个按钮，方便读者沿用全篇选择。若所有目标系统的命令和说明完全相同，只写一个通用代码块。
- 只有路径差异时，沿用上述列表格式，将代码块换成行内路径，页面会生成联动的路径卡片。每个系统包含多段操作时，也可以使用连续的四级标题，如 `#### macOS：配置自启`、`#### Linux：配置自启` 和 `#### Windows：配置自启`。
- 明确命令在哪台机器执行。页面按同一个系统选择联动，远端与本机系统可能不同，须在远端步骤前提示读者按远端系统切换。把“远端”写在组前说明中，系统标签仍以系统名开头。
- 运行 `./scripts/blog post check` 和 `./scripts/blog preview`。在浏览器逐个点击系统按钮，检查各组命令、说明和路径同步更新，其他系统内容隐藏，复制按钮只复制当前命令。参考 [LiteLLM 文章第 3.4 节](../../../src/content/posts/first-post/index.md#34-配置本机-agent)。

## 最小命令

```sh
# Markdown 文章新建、校验与预览
./scripts/blog post new <slug> --title "标题" --description "摘要" --tags 标签1,标签2
./scripts/blog post check
./scripts/blog post preview <slug>

# 音乐歌单核查与安全加歌（默认仅预览变更，加 --apply --license-confirmed 写入）
./scripts/blog music check
./scripts/blog music add --edition hills --title "曲名" --audio <音频路径>

# 扫描素材尺寸、格式、音视频体积、重复项与原始素材泄漏风险（只读，不依赖 Pillow）
./scripts/blog assets scan
./scripts/blog assets scan --verbose

# 排查疑似未引用交付素材（只读，不会删除文件）
./scripts/blog assets unused

# 生成 WebP 交付副本（必须明确输入与独立输出目录；需已安装可选组 ui 中的 Pillow）
./scripts/blog assets optimize --input <原图或目录> --output <独立输出目录>
```

## 权限与边界

- **`post new` 与 `music add` 防误写**：`post new` 严格校验 slug（小写英文/数字/连字符），拒绝路径穿越和覆盖已有文章；`music add` 默认只预览拟变更文件与片段，仅在用户确认发布授权并显式传入 `--apply --license-confirmed` 时写入，且拒绝覆盖已有正式曲目。
- **音乐组件缺失兼容**：若目标分支尚无音乐组件，`music check` 明确报告缺失（退出码 2），不影响 `post` 模块独立使用。
- **`scan` 与 `unused` 严格只读**：绝不自动删除疑似未引用文件；对于浏览器约定图标或存在动态路径拼接的目录明确予以保留。
- **`optimize` 非破坏性交付**：强制 `--output` 与输入目录隔离，保留原图、透明通道与必要动画帧，绝不覆盖原件、删除文件或自动改写代码/文章中的引用路径。
- **1 MiB 单文件红线**：进入 Git 的正式配图与音频须控制在 1 MiB 以内；无损母带和原始视频留在 `.gitignore` 与 `.dockerignore` 排除目录（如 `assets/music/originals/`、`assets/staging/`）。

## 失败处理

- **退出码 2**：输入/输出路径非法或相同，或运行 `assets optimize` 时未安装 `ui` 依赖组中的 Pillow（按提示执行 `uv sync --locked --group ui`）。
- **退出码 1**：`assets scan` 发现超 1 MiB 素材或可能进入 Git / Docker 镜像的原始素材；先转移或压缩优化后再复检。

## 人工验收

- 检查 `assets optimize` 生成的 WebP 画质、透明边缘和动图播放是否符合预期，再由人工决定替换目录与更新引用。

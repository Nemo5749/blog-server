---
name: blog-ui
description: Use when capturing deterministic blog screenshots across pages/themes/viewports, running automated browser interaction/responsive/music/soup tests, or comparing visual diffs against a baseline snapshot.
---

# blog-ui

负责博客自动化截图与浏览器交互测试，所有浏览器控制、视口矩阵与断言逻辑均由 `tools.blog_cli`（`screenshot`、`ui test`）提供，避免临时编写零散 Playwright/CDP 脚本。

## 触发场景

- 需要快速采集首页/文章页日夜及桌面/手机截图，或按 7 档视口矩阵采集全站截图。
- 需要自动化验证导航与返回、移动菜单、手机触控滑动与点击、主题持久化、横向溢出/遮挡/截断、文章 TOC/锚点/代码块/图片、键盘操作、减少动态效果偏好。
- 需要验证煮锅（盛汤、暂停/继续、品尝、状态恢复）或音乐播放器（播放、暂停、拖动、歌单抽屉、歌词高亮与跳转、切歌、首页→文章→首页跨页连续播放）。
- 需要对照历史基线存档计算视觉差异比例、生成对比标注图并汇总待人工确认项。

## 前置依赖（仅首次在开发机安装）

浏览器依赖放在独立可选组 `ui`，基础命令不会加载浏览器库：

```sh
uv sync --locked --group ui
uv run --locked --no-sync playwright install chromium
```

## 最小命令

默认连接已运行的本机主站预览 `http://127.0.0.1:8080`；测试其他端口（如 `8081`）时显式传入 `--base-url`：

```sh
# 截图（默认快速矩阵：首页+文章 × 桌面+手机 × 日+夜；产物写到 ../blog-reports/<run-id>/）
./scripts/blog screenshot home --theme dark
./scripts/blog screenshot article --mobile
./scripts/blog screenshot --all

# 自动化交互与响应式测试
./scripts/blog ui test
./scripts/blog ui test responsive
./scripts/blog ui test music
./scripts/blog ui test soup

# 视觉差异对比（仅对同页面/主题/视口/渲染条件计算，不自动更新基准图）
./scripts/blog ui diff --baseline <archive-id>
```

- 需要程序化结果加 `--json`；需要逐项明细加 `--verbose`。
- 截图模式会自动在隔离测试上下文固定随机一言、时间与动画帧；`ui test` 保留真实时间流与真实音频/动画。

## 权限与边界

- **隔离测试上下文**：所有浏览器测试使用独立无痕上下文，绝不修改用户真实浏览器的主题、本地存储或播放状态。
- **区分目标站点**：默认测 `8080` 主站，不自动合并或改动 `8081` 提案工程。
- **区分功能缺失类型**：测试报告明确区分 `expected_missing`（预期缺失/跳过）与 `required_missing`（任务要求缺失/失败）。
- **视觉观感交由人工审批**：自动化只负责结构、溢出、遮挡、截断、交互状态与像素差异标注；`ui diff` 绝不自动更新基准图，差异是否符合改版预期须由人工确认。

## 失败处理

- **退出码 2**：目标预览未启动（先运行 `./scripts/blog preview`）、未安装 `ui` 依赖组或缺少 Chromium 内核（按输出提示执行安装命令）、参数非法。
- **退出码 1**：断言或响应式检查失败。从输出的 `report.json` 及失败截图（`../blog-reports/<run-id>/fail-*.png`）定位页面、视口与具体元素后再修复。

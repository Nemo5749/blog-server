---
title: CLI Agent 看不了数学公式：用回答结束 hook 把公式交给 Orca
shortTitle: 让 CLI Agent 的公式能读
description: CLI Agent 跑长任务、交接都方便，但终端显示不了数学公式。本文记录一个在回答结束时运行的 hook：公式少就渲染成图片，公式多就把整段回答写成 Markdown，在 Orca 里打开阅读。
published: 2026-12-15
author: Nemo
tags:
  - Orca
  - Agent 工具
related:
  - agent-session-handoff-toolkit
  - how-harness-works
category: tool
solves: 解决 CLI 模式 AI Agent 在终端里无法渲染 LaTeX 数学公式的痛点——回答结束后自动提取公式渲染成 PNG 或完整 Markdown，并直接在 Orca 中打开阅读。
prerequisites:
  - Orca 桌面端
  - uv（自动管理 Python 3.11+ 与 matplotlib）
  - Claude Code / Codex / Cursor / Antigravity
notFor: 如果日常只用 Chat 聊天界面（本身已有 KaTeX 渲染）或几乎不涉及数学公式推导，无需安装此 hook。
osAware: false
deepDive: [2, 3, 4, 5]
agentPromptScope: macOS
---

## 1. 为什么想用 CLI Agent

我在 Orca 里同时用 Claude Code、Codex、Cursor 和 Antigravity。每个 agent 都能以两种方式打开：

- **Chat 模式**：Orca 用自己的聊天界面显示对话，Markdown、表格和数学公式都会被渲染。
- **CLI 模式**：agent 直接跑在 Orca 的终端里，看到的就是它自己的命令行界面。

平时写东西用 Chat 很舒服，但遇到长任务，CLI 模式有几处明显的好处：

| 对比项 | Chat 模式 | CLI 模式 |
| --- | --- | --- |
| 命令输出能不能找回 | `orca agent read` 只记录"调用了什么工具、成功没有"，命令输出本身基本拿不到 | 输出都经过终端，`orca terminal read` 能读回最近的内容，包括中断前打印的东西 |
| 额度用完后交接 | 新 agent 只能看到对话文字，不知道上一条命令跑到哪了 | 新 agent 可以先读终端输出，再决定是否重跑 |
| 和其他命令行工具配合 | 隔着一层聊天界面 | 就是普通终端，脚本、管道、日志都能直接用 |
| 数学公式 | Orca 内置 KaTeX，正常渲染 | 只显示原文，例如 `\frac{a}{b}` |

最后一行就是问题所在。我平时写论文，回答里经常一屏十几个公式，在终端里看到的全是反斜杠和花括号。

## 2. 为什么不能直接在终端里画公式

终端里只有字符，本身不认识 LaTeX。退一步想，Orca 的终端支持 sixel 和 iTerm 两种图片协议，我在设置里也确认过 `terminalInlineImages` 是开着的，所以先把公式渲染成图片、再输出到终端，理论上可行。

我照这个思路做过一版，实际测下来不行：

1. hook 运行时没有自己的终端，打不开 `/dev/tty`。这一点可以绕过去，沿着进程树往上找到 agent 所在的终端设备，把图片直接写进去。
2. 图片确实写进去了，Orca 记录的终端输出里能看到我加的 `-- formulas --` 标记，但屏幕上什么都没有。原因是 Claude Code、Codex、Cursor 这类 agent 的界面会不停地重绘整块屏幕，外面写进去的内容下一帧就被盖掉了。

agent 的界面归 agent 自己管，外部程序没法在里面插一块固定区域。所以"在 CLI agent 的终端里渲染公式"这条路基本走不通。

既然终端里放不下，就换个思路：**回答一结束，把公式拿出来，交给 Orca 能渲染的地方去显示。**

## 3. 整体工作流

我最后做的是一个叫 `formula-view` 的 hook，加上一个同名的 skill。它的流程是这样的：

```text
agent 回答完
  └─ agent 程序触发回答结束的 hook
       └─ uv run --script formula_view.py
            ├─ uv：准备好 matplotlib（已缓存就直接用）
            └─ formula_view.py
                 ├─ 从 hook 数据里取出这次回答的全文
                 ├─ 数代码以外的公式个数
                 ├─ 0 个：什么都不做
                 ├─ 1～2 个：渲染成一张 PNG
                 ├─ 3 个及以上：整段回答写成 Markdown
                 └─ 用 orca file open 在 Orca 里打开
```

生成的文件放在项目根目录下的 `terminal/` 里：

- 1～2 个公式：`terminal/formulas-<时间>.png`，多个公式会编号 [1]、[2]，在 Orca 的文件查看器里打开。
- 3 个及以上：`terminal/reply-<时间>.md`，在 Orca 的 Markdown 预览里打开，公式由 Orca 内置的 KaTeX 渲染。

这样做之后，agent 照常在终端里工作，你在旁边的标签页里看排版好的公式。

## 4. hook：什么时候触发，拿到什么

### 4.1 触发时机

四个 agent 都提供"回答结束"这一类 hook，只是名字和数据格式不一样：

| agent | 事件 | 回答文本在哪 | 配置文件 |
| --- | --- | --- | --- |
| Claude Code | `Stop` | `last_assistant_message` | `~/.claude/settings.json` |
| Codex | `Stop` | `last_assistant_message` | `~/.codex/hooks.json` |
| Cursor | `afterAgentResponse` | `text` | `~/.cursor/hooks.json` |
| Antigravity | `Stop` | 不直接给，只给 `transcriptPath` | `~/.gemini/config/hooks.json` |

Antigravity 比较特殊，hook 数据里没有回答原文，只有一份 JSONL 格式的对话记录路径。脚本会倒着读这份记录，找到用户最后一次提问之后、模型给出的最后一条回答。

hook 是在回答已经显示出来之后才运行的。没有公式的回答，整个 hook 大约 28 毫秒就结束，基本感觉不到。

在每个配置文件里，注册的都是同一行命令：

```sh
uv run --quiet --script ~/.agents/skills/formula-view/formula_view.py
```

### 4.2 脚本里的判断逻辑

**数公式时先去掉代码。** `$...$`、`$$...$$`、`\(...\)`、`\[...\]` 都算公式，但代码块和行内代码里的内容不算。这样 `echo $HOME`、`export A=$B` 不会被误判。`$5`、`$1,000` 这种价格也会被排除。

**阈值是 2。** 两个以内的公式，单独看图片就够了；超过两个，通常是一段推导，看整段回答更合适。阈值可以用 `FORMULA_VIEW_THRESHOLD` 改。

**项目根目录用 git 找。** 脚本运行 `git rev-parse --show-toplevel`，所以 agent 在子目录里工作时，文件也会写到根目录的 `terminal/` 下。不在 git 仓库里时，就用当前目录。

**不占用项目原有的 `terminal/`。** 如果项目里本来就有一个 `terminal/` 目录，里面有别的文件，或者有被 git 跟踪的文件，脚本会认为这个名字已经被项目占用，改用 `terminal-replies/`，再不行用 `formula-replies/`。脚本建好的目录里会放一个 `.formula-view` 标记文件，下次看到标记就知道是自己的。

**自动加进 `.gitignore`。** 这些文件只是给人看的对话参考，不该提交。脚本先用 `git check-ignore` 检查这个目录有没有被已有规则覆盖，没有才在根目录的 `.gitignore` 末尾追加一行 `/terminal/`。已经写了 `terminal`、`/terminal/` 或者 `*.md` 之类规则的项目，不会被改动。

**出错不影响 agent。** 任何一步失败都只写日志（`~/.cache/formula-view/hook.log`），hook 照样返回 `{}`，不会卡住或打断 agent。某个公式 matplotlib 解析不了，图片里就显示它的 LaTeX 原文，不会让整张图失败。

## 5. skill：在 hook 之前起作用

hook 只能处理 agent 已经写出来的东西，管不到它怎么写。这部分交给 skill。

两者的分工是这样的：

| 部分 | 谁在用 | 什么时候 | 作用 |
| --- | --- | --- | --- |
| `SKILL.md` | agent 背后的模型 | 写回答之前 | 让公式写成脚本能识别的格式 |
| hook 配置 | agent 程序本身 | 回答结束之后 | 运行脚本 |
| `formula_view.py` | 由 uv 运行 | hook 触发时 | 实际处理公式 |

`SKILL.md` 里写的主要是几条约定：

- 公式用 `$...$` 或 `$$...$$`，不要放进代码块，否则不会被统计。
- 图片用的是 matplotlib 的 mathtext，分式、根号、求和、积分、希腊字母、`\mathbb`、`\mathcal` 都支持，`aligned`、`cases` 这类环境会被压成一行。复杂推导写够 3 个公式，会走 Markdown 预览，那里什么都能显示。
- `.gitignore` 由 hook 自己处理，agent 不要去改，也不要提交 `terminal/` 里的文件。

skill 的描述只有一两句话，每次新开对话只会多占这么一点上下文。完整内容只有回答里出现公式时才会被读取。把 skill 删掉，hook 照样工作，只是 agent 偶尔会把公式写进代码块，这些公式就漏掉了。

## 6. 文件放在哪，怎么装

所有东西都放在一个 skill 文件夹里：

```text
~/.agents/skills/formula-view/
├── SKILL.md          写公式的约定
├── formula_view.py   全部逻辑，依赖写在文件开头
└── install.sh        给四个 agent 注册或删除 hook
```

Claude Code、Codex、Cursor 和 Antigravity 都会读取 `~/.agents/skills/`（有的直接读，有的通过 `~/.claude/skills` 这类软链接读），所以 skill 只需要放一份。

安装和卸载各一条命令：

```sh
~/.agents/skills/formula-view/install.sh              # 注册 hook
~/.agents/skills/formula-view/install.sh --uninstall  # 删除 hook
```

`install.sh` 改每个配置文件之前，会先备份成 `<文件名>.bak-formula-view`。它只追加或删除自己那一条 hook，不碰 Orca 原有的状态 hook。

## 7. 小提示：依赖和会下载的东西

**需要先装好的工具：**

- **uv**：用来运行脚本、管理 Python 依赖。macOS 上用 `brew install uv` 安装。
- **git**：用来找项目根目录、检查 `.gitignore`。不装也能用，只是不会自动加忽略规则。
- **Orca**：用 `orca file open` 打开生成的文件。不在 Orca 里时，文件照样会生成，只是不会自动打开。

**不需要你手动建 venv。** 脚本开头用 PEP 723 的写法声明了依赖：

```python
# /// script
# requires-python = ">=3.11"
# dependencies = ["matplotlib>=3.9"]
# ///
```

`uv run --script` 读到这段，会自动准备一个隔离环境，装好 matplotlib 和它依赖的 numpy、pillow 等包。需要注意的有几点：

- **第一次运行要下载。** 环境放在 `~/.cache/uv/environments-v2/` 下，大约 91 MB。我这边从缓存装用了 9 秒左右。网络慢的时候会久得多，我测试时 PyPI 下载速度只有每秒二十几 KB，安装卡了好几分钟。建议装好 hook 后马上手动跑一次 `install.sh`，它会顺便把依赖装好，避免第一次回答时等太久。
- **Python 版本由 uv 处理。** 机器上没有 3.11 以上的 Python 时，uv 会自己下载一个。
- **之后基本不占时间。** 环境建好以后，每次 hook 只需要 uv 检查一下缓存：没有公式时约 28 毫秒，生成 Markdown 约 0.15 秒，渲染图片约 0.4 秒（主要花在加载 matplotlib 上）。
- **可以随时清理。** `~/.cache/formula-view/` 只放日志，删掉没影响。uv 的环境被清掉后，下次运行会自动重建。

## 8. 已知限制

- **Codex 要先信任 hook。** Codex 只运行你信任过的 hook，新加的或改过命令的 hook 都要在下次启动时确认一次，否则会被跳过。
- **Cursor 的无头模式不触发 hook。** 用 `cursor-agent -p` 一次性运行时不会触发任何 hook，在 Orca 里交互使用没有这个问题。
- **只能在 Orca 工作区里自动打开。** `orca file open` 只能打开 Orca 工作区里的文件。项目不在 Orca 里时，文件照常生成，但需要你自己去打开。
- **图片里的公式能力有限。** mathtext 只支持一部分 TeX，复杂的排版还是看 Markdown 预览。
- **要切一个标签页。** 公式不会出现在 agent 的回答下面，而是在 Orca 另开的标签页里。这是在终端会被重绘的前提下，我能找到的最稳妥的折中。

如果你只是偶尔看一两个公式，直接用 Chat 模式最省事。这个 hook 适合的是"要用 CLI 模式跑长任务，回答里又经常有公式"的场景，比如我这种一边让 agent 跑实验脚本、一边让它推导公式的论文工作。

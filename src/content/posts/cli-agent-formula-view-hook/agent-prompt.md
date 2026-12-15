# 任务：在这台 Mac 上配置 formula-view（CLI agent 数学公式阅读）

## 背景

我在 Orca 里以 CLI 模式使用 Claude Code、Codex、Cursor 和 Antigravity。终端显示不了 LaTeX 公式。请在每个 agent 回答结束时运行一个 hook，把回答里的公式交给 Orca 去显示：

- 1～2 个公式：渲染成一张 PNG，用 Orca 打开。
- 3 个及以上：把整段回答写成 Markdown，用 Orca 的 Markdown 预览打开（它内置 KaTeX）。

另外配一个同名 skill，告诉 agent 公式该怎么写。

这台电脑可能什么依赖都没有。按下面的顺序做，每一步都要验证。系统是 macOS。

## 一、先检查环境，缺什么补什么

1. **Homebrew**：运行 `command -v brew`。如果没有，把官方安装命令告诉我，由我自己装，因为安装需要密码。
2. **git**：运行 `command -v git`。如果没有，告诉我运行 `xcode-select --install`。
3. **uv**：如果有 brew，就运行 `brew install uv`。如果没有 brew，先问我要不要用 uv 官方的安装脚本。不要用 pip 安装，也不要手动建 venv。
4. **Orca**：检查 `/Applications/Orca.app/Contents/Resources/bin/orca` 是否存在，以及环境变量 `ORCA_CLI_COMMAND` 有没有设置。Orca 是图形界面程序，如果没装就告诉我，由我自己装，你继续做后面的步骤。
5. **agent CLI**：分别检查 `claude`、`codex`、`cursor-agent`、`agy` 是否已安装。只给已安装的 agent 配置 hook，并把检查结果告诉我。

Python 和 matplotlib 都交给 uv 管理。脚本第一次运行时，uv 会下载大约 90 MB 的依赖，所以装好之后要主动预热一次。网络慢的时候，这一步可能要几分钟。

## 二、文件结构

所有文件都放在同一个文件夹里，不要分散到别处：

```
~/.agents/skills/formula-view/
├── SKILL.md          给 agent 看的写公式约定
├── formula_view.py   全部逻辑
└── install.sh        注册 hook（加 --uninstall 就是删除）
```

日志写到 `~/.cache/formula-view/hook.log`。

各 agent 读取 skill 的位置如下：

- Codex 和 Antigravity 直接读 `~/.agents/skills/`。
- Claude Code 读 `~/.claude/skills/`，Cursor 读 `~/.cursor/skills/`。如果这两个目录已经是指向 `~/.agents/skills` 的链接，就不用处理；否则在里面为 `formula-view` 单独建一个软链接。

## 三、formula_view.py 的行为规格

**运行方式**：文件开头用 PEP 723 声明依赖，由 `uv run --script` 运行：

```python
#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["matplotlib>=3.9"]
# ///
```

**从哪里取回答文本**：脚本从 stdin 读入 hook 传来的 JSON。

| agent | hook 事件 | 回答文本在哪 |
|---|---|---|
| Claude Code | `Stop` | `last_assistant_message` |
| Codex | `Stop` | `last_assistant_message` |
| Cursor | `afterAgentResponse` | `text` |
| Antigravity | `Stop`（`hookEventName` 为 `"Stop"`） | 不直接给，只给 `transcriptPath` |

Antigravity 的 `transcriptPath` 指向一个 JSONL 文件。从最后一行往前读：先遇到 `type == "USER_INPUT"` 就说明这轮没有回答，直接结束；先遇到 `source == "MODEL"` 且 `type == "PLANNER_RESPONSE"`、`content` 不为空的那一行，就取它的 `content`。

**工作目录**：依次取 `cwd`、`workspace_roots[0]`、`workspacePaths[0]`，都没有就用 `os.getcwd()`。

**数公式**：先删掉围栏代码块和行内代码，再匹配公式。去掉首尾空白后，内容只有数字、逗号、点和空白的不算（排除 `$5`、`$1,000` 这类金额）。正则如下：

```python
FENCE = re.compile(r"```.*?```|~~~.*?~~~", re.S)
INLINE_CODE = re.compile(r"`[^`\n]*`")
MATH = re.compile(
    r"\$\$(?P<d1>.+?)\$\$"
    r"|\\\[(?P<d2>.+?)\\\]"
    r"|\\\((?P<i1>.+?)\\\)"
    r"|(?<![\\$\w])\$(?!\s)(?P<i2>[^$\n]+?)(?<!\s)\$(?![\w$])",
    re.S,
)
```

没有公式时立刻结束。这条路径上不要 import matplotlib，也不要调用 git。

**阈值**：读环境变量 `FORMULA_VIEW_THRESHOLD`，默认 2。只在 `main()` 里解析；不是非负整数就退回 2，并写一条日志。公式数大于阈值走 Markdown，否则走 PNG。

**PNG（公式数不超过阈值）**：

- 直接用 `matplotlib.figure.Figure` 配合 Agg 后端，不要用 pyplot。
- 画布 `figsize=(8, 0.9*行数)`，每个公式占一行。第 i 行（从 0 开始）的纵坐标是 `y = 1 - (i+0.5)/行数`，`va="center"`，字号 18。有多个公式时，每行前面加 `[1]`、`[2]` 这样的编号。
- 保存参数：`dpi=200`、`bbox_inches="tight"`、`pad_inches=0.2`。
- 默认白底深色字，`FORMULA_VIEW_THEME=dark` 时改成深底浅色字。
- 画之前先用 `MathTextParser("path").parse()` 检查每个公式。检查失败的公式改用等宽字体、`parse_math=False` 显示原文，不能因为一个公式导致整张图失败。
- matplotlib 的 mathtext 不支持 LaTeX 环境，画之前先做简化：删掉 `\displaystyle`、`\textstyle`、`\limits`、`\nolimits`；用 `\\begin\{[A-Za-z*]+\}|\\end\{[A-Za-z*]+\}` 删掉环境标记，注意必须包含大写字母，`Bmatrix` 才能匹配上；删掉 `&`；把 `\\` 换成 `\quad `。
- 文件名为 `formulas-<YYYYmmdd-HHMMSS>.png`。

**Markdown（公式数大于阈值）**：

- 把 `\[...\]` 换成 `$$` 包住的独立块，把 `\(...\)` 换成 `$...$`。
- 文件第一行写 `<!-- agent reply, N formulas -->`，空一行后接回答正文。
- 文件名为 `reply-<时间>.md`。
- 同一秒内重名时，依次改为 `-2`、`-3`，不能覆盖已有文件。

**保存目录**：

1. 设置了 `FORMULA_VIEW_DIR` 时，直接用这个目录，不放标记文件，也不改 `.gitignore`。
2. 否则先确定项目根目录：能用 `git -C <cwd> rev-parse --show-toplevel` 取到就用它，取不到就用 cwd。然后依次试 `terminal/`、`terminal-replies/`、`formula-replies/`，用第一个"可用"的。
   - 可用的情况：目录不存在；或者目录里有 `.formula-view` 标记；或者目录里除 `.DS_Store` 以外的文件名都匹配 `(reply|formulas)-\d{8}-\d{6}(-\d+)?\.(md|png)`，并且 `git ls-files -- <目录名>` 没有输出。
   - 同名的是一个普通文件时，算作不可用。
   - 三个名字都不可用时，改写到 `~/.cache/formula-view/replies/`。
3. 选定目录后，在里面放一个空的 `.formula-view` 标记文件。

**.gitignore**：只在 git 仓库里、并且用的是第 2 条选出的目录时处理。

- 运行 `git check-ignore -q --no-index -- <相对路径>/reply-00000000-000000.md`。返回 0 说明已经被忽略，不做任何改动。
- 否则在根目录的 `.gitignore` 末尾追加两行：`# agent replies saved by formula-view, for reading only` 和 `/<相对路径>/`。如果文件原来不是以换行结尾，先补一个换行。`.gitignore` 不存在时就新建。

**打开文件**：用 `subprocess.Popen([orca, "file", "open", 路径, "--json"], stdout=DEVNULL, stderr=DEVNULL, start_new_session=True)` 在后台启动，不等它返回。orca 的路径优先取 `ORCA_CLI_COMMAND`，没有就用 Orca.app 里的路径，两个都没有就跳过这一步。

**异常处理**：

- 无论发生什么，都要向 stdout 输出 `{}` 并以 0 退出，因为 agent 会把 hook 的输出当 JSON 解析。
- 只在 `main()` 外层统一捕获异常。各个函数里只捕获它确实可能遇到的异常，例如 `OSError`、`subprocess.TimeoutExpired`、`json.JSONDecodeError`，不要到处写 `except Exception`。
- 每次处理完写一行日志，内容包括公式数量、输出路径，以及是否改了 `.gitignore`。
- `FORMULA_VIEW_OFF=1` 时什么都不做。

**禁止的做法**：

- 不要往终端输出任何内容，不要写 `/dev/tty`，也不要沿着进程树去找 agent 所在的 tty。Claude Code、Codex 和 Cursor 的界面会重绘整个屏幕，写进去的内容马上会被覆盖，我实测过这条路走不通。
- 不要缓存图片。
- 不要写用不到的兼容字段、参数或配置项。

## 四、install.sh

- 用 `command -v uv` 取得 uv 的绝对路径，hook 命令写成 `<uv 绝对路径> run --quiet --script <formula_view.py 绝对路径>`，`timeout` 设为 60。必须用绝对路径，因为 hook 运行时的 PATH 里可能没有 Homebrew 的目录。
- 各 agent 的 hook 条目格式如下：
  - Claude Code：`~/.claude/settings.json` → `hooks.Stop` 数组，追加 `{"hooks":[{"type":"command","command":...,"timeout":60}]}`。
  - Codex：`~/.codex/hooks.json`，结构和 Claude Code 相同。
  - Cursor：`~/.cursor/hooks.json` → `hooks.afterAgentResponse` 数组，追加 `{"command":...,"timeout":60}`。文件新建时，顶层加上 `"version": 1`。
  - Antigravity：`~/.gemini/config/hooks.json` 的顶层是若干具名分组。新建一个分组 `"formula-view": {"Stop":[{"type":"command","command":...,"timeout":60}]}`。不要改动其他分组，`orca-status` 归 Orca 所有。
- agent 的 CLI 已安装、但配置文件不存在时，新建一个最小的配置文件。CLI 没安装的就跳过，并告诉我。
- 用命令里是否包含 `formula_view.py` 来认出自己的条目，可以重复运行。安装时先删掉自己的旧条目再追加新的；加 `--uninstall` 时只删自己的条目，删空的数组或分组也一起删掉。其他条目一律不动，尤其是 Orca 的状态 hook。
- 第一次修改某个文件之前，备份成 `<文件>.bak-formula-view`。如果备份已经存在，就不要再覆盖它。写入时先写临时文件，再改名替换。
- 安装完成后，执行一次 `printf '{}' | uv run --quiet --script formula_view.py`，让 uv 提前下载依赖。最后提醒我：Codex 下次启动时会要求信任新的 hook。不要替我去改 Codex 配置里的 `trusted_hash`。

## 五、SKILL.md

- description 控制在 200 个字符左右，例如："How to write LaTeX math so the formula-view hook can show it. Use when a reply contains math ($...$, $$...$$, \(...\), \[...\]), or when the user asks where rendered formulas or saved replies went."
- 正文控制在 200 个英文单词以内，内容包括：
  - 公式用 `$...$` 或 `$$...$$` 包住，不要放进代码块，否则不会被统计；
  - PNG 用的是 mathtext，支持分式、根号、求和、积分、希腊字母、`\mathbb`、`\mathcal`，`aligned` 和 `cases` 会被压成一行；
  - 输出放在哪个目录；
  - `.gitignore` 由 hook 自动处理，agent 不要去改，也不要提交这个目录里的文件；
  - 如何安装、卸载，有哪些环境变量。

## 六、验收

测试只在 `/tmp` 下新建的 git 仓库里做，不要在我的真实项目里测。测完把测试目录删掉。

**直接把 JSON 喂给脚本测试**，每条都要核对生成的文件和日志：

1. 没有公式，以及公式只出现在代码块、行内代码或金额里的回答：不生成任何文件。
2. 2 个公式：生成 PNG。你要自己打开图片看一眼，确认两行公式上下分开、编号正确。
3. 1 个格式错误的公式（例如 `\frac{a}{`）加 1 个正常公式：PNG 照样生成，错误的那个显示原文。
4. 3 个公式，其中混有 `\(...\)`：生成 Markdown，并且写法已经转换。
5. 在仓库子目录里运行：输出写到仓库根目录的 `terminal/`，`.gitignore` 里多了 `/terminal/`。同一秒内跑两次，生成 `-2` 文件。
6. `terminal/` 里已经有代码文件：改用 `terminal-replies/`。`terminal/` 里有被 git 跟踪的文件时，同样要换目录。
7. `.gitignore` 里已经有 `terminal`：不改动。`.gitignore` 最后一行没有换行符：追加后原有内容完好。
8. 不在 git 仓库里：输出写到当前目录的 `terminal/`，不生成 `.gitignore`。
9. 设置了 `FORMULA_VIEW_DIR`：写到指定目录，不放标记，不改 `.gitignore`。
10. `FORMULA_VIEW_THRESHOLD=abc`：按默认值 2 处理，并写了日志。
11. 用一份模拟的 Antigravity 记录文件，确认能取到最后一条模型回答。

**端到端测试**：对每个已安装的 agent 新开一个会话，让它回答一句带 3 个公式的话，确认生成了 Markdown。

- Claude Code：`claude -p`
- Codex：`codex exec`。可以加 `--dangerously-bypass-hook-trust`，但只用于这次测试。
- Antigravity：`agy -p`
- Cursor：用 `cursor-agent -p` 时不会触发任何 hook，所以要在终端里交互运行一次。

同时问每个 agent：它的 skill 列表里有没有 formula-view。

**性能**：各测 5 次取中位数。没有公式时应在 50 ms 以内，Markdown 路径应在 100 ms 以内，PNG 路径应在 0.5 s 以内。

## 七、最后向我汇报

- 装了哪些依赖，哪些是需要我自己装的；
- 给哪几个 agent 注册了 hook，哪几个跳过了，原因是什么；
- 验收结果逐条列出，失败的附上日志；
- 我还需要做的事：在 Codex 里信任 hook；如果 Orca 没装，需要先装 Orca；
- 所有备份文件的路径。

不要提交任何 git 改动。

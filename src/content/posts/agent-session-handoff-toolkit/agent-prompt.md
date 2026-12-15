# 任务：在这台 Mac 上配置 Agent 会话交接工具

## 背景

我在 Orca 里同时用多个 AI Agent。某个 Agent 额度用完时，我想把它的会话交给另一个 Agent 接着做。请帮我装两个脚本，并告诉我怎么绑定快捷键：

- `orca-handoff-launch`：读取剪贴板里的 `orca_session_id:<id>`，在 Orca 里新开一个 Agent，带着交接说明接手。
- `agent-export`：把 Codex 或 Claude Code 的原生会话日志导出成一份 Markdown 交接文档。

两个脚本的完整内容在这篇文章里：https://schnappi-one-mile.duckdns.org/posts/agent-session-handoff-toolkit/ 。按文章里的代码原样写入，不要自己改写逻辑。

系统是 macOS。按下面的顺序做，每一步都要验证。

## 一、检查环境

1. **Orca**：检查 `/Applications/Orca.app/Contents/Resources/bin/orca` 是否存在，运行它的 `status --json`，确认 `result.app.running` 是 true。Orca 没装或没开就告诉我，由我处理。
2. **Python**：确认 `/usr/bin/python3` 可用。两个脚本都只用标准库，不要装任何包。
3. **可用的 Agent**：运行 `orca agent installed --json`，把能用的 `--agent` 值告诉我。默认接手的 Agent 是 `cursor`，如果没装，问我换成哪个。
4. **orchestration skill**：检查 `~/.agents/skills/orchestration` 和 `~/.agents/skills/orca-cli` 是否存在。不存在就运行 `orca skills install --skill orca-cli --skill orchestration`。

## 二、写入脚本

1. 建目录 `~/.local/bin`。
2. 写入 `~/.local/bin/orca-handoff-launch` 和 `~/.local/bin/agent-export`，加执行权限。
3. 如果默认 Agent 不是 `cursor`，只改 `orca-handoff-launch` 里 `AGENT=${ORCA_HANDOFF_AGENT:-cursor}` 这一行。
4. 运行 `zsh -n ~/.local/bin/orca-handoff-launch` 检查语法。

## 三、验证（不要真的启动 Agent）

1. **非会话 ID**：先保存我当前的剪贴板内容。把剪贴板设成 `hello`，运行 `ORCA_HANDOFF_DRY_RUN=1 ~/.local/bin/orca-handoff-launch`，确认没有输出 prompt、剪贴板仍是 `hello`。
2. **真实会话**：运行 `orca agent list --json`，取一个会话的 `orcaSessionId`，写成 `orca_session_id:<id>` 放进剪贴板，再用 dry-run 运行一次，把打印出的会话类型、工作区和 prompt 给我看。
3. 验证完把剪贴板恢复成原来的内容。
4. **导出脚本**：在 `~/.codex/sessions/` 或 `~/.claude/projects/` 下找一个最近的 `.jsonl`，运行 `~/.local/bin/agent-export --last 1 <文件> | tail -3`，把最后的统计行给我看。导出的正文不要贴给我，里面可能有敏感信息。

## 四、告诉我怎么绑快捷键

这一步需要我自己在图形界面里操作，你只需要把步骤告诉我：

1. 「快捷指令」→ 设置 → 高级 → 勾选"允许运行脚本"。
2. 新建快捷指令，加入"运行 Shell 脚本"，内容填 `orca-handoff-launch` 的完整路径，Shell 选 `zsh`。
3. 点 ⓘ → 添加键盘快捷键。建议用 `⌃⌥V`，冲突就换 `⌃⌥⌘V`。

## 注意

- 不要修改 Orca、Codex、Claude Code 的任何配置文件，也不要读写它们的数据库。
- 不要启动真实的交接，验证全部用 `ORCA_HANDOFF_DRY_RUN=1`。
- 做完后告诉我：装了哪些文件、每一步的验证结果、哪些地方需要我手动处理。

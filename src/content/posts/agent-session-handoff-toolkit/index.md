---
title: Agent 会话交接实操：一键交接、worker 换人重试与导出原生日志
shortTitle: Agent 会话交接实操
description: 《想做多对话轮询？你真的需要吗？》里四种交接方式的具体做法：用快捷键把 Orca 会话 ID 变成一个接手的新 Agent，在 orchestration 里给额度用完的 worker 换人重试，把 Codex 和 Claude Code 的原生日志导出成交接文档，以及换账号续接原对话。
published: 2026-12-15
author: Nemo
tags:
  - Agent 工具
  - Orca
featured: false
related:
  - agent-session-handoff
  - cli-agent-formula-view-hook
  - how-harness-works
category: tool
solves: Agent 做到一半额度用完了，想换一个 Agent 或换一个账号接着做，又不想把前面的进度从头讲一遍。
prerequisites:
  - macOS
  - Orca 桌面端（方案一、二）
  - Codex 或 Claude Code（方案三、四）
notFor: 如果只是偶尔交接一次，直接复制会话 ID 加一句"先读这个会话的历史再继续"就够了，不用装任何东西。
osAware: false
deepDive: [5, 6]
agentPromptScope: macOS
---

这篇是[《想做多对话轮询？你真的需要吗？》](../agent-session-handoff/)的实操部分。那篇讲了为什么交接就是同步上下文，以及四种交接方式适合什么场景；这篇只讲怎么做。想先弄清 harness 怎么记录会话、为什么不同方式能带过去的东西不一样，可以看[《Harness 是怎么工作的》](../how-harness-works/)。

文中的脚本都放在 `~/.local/bin/`，我在自己的 Mac 上测过。命令里的 `orca` 指 Orca 自带的命令行，路径是 `/Applications/Orca.app/Contents/Resources/bin/orca`。在 Orca 里打开的终端和 Agent 会话可以直接用 `orca`，在别的终端里要写完整路径。

## 1. 先选方案

| 情况 | 方案 | 带过去的内容 |
|---|---|---|
| 你直接对话的 Agent 额度用完，要换 Agent | 方案一：一键交接 | 最近 50 条对话，另外按会话类型补上命令输出 |
| Orca orchestration 里的 worker 额度用完 | 方案二：换人重试 | 任务说明，加上协调者读出的旧 worker 进度 |
| 要换 Agent，还要完整的命令输出 | 方案三：导出原生日志 | 全部聊天、工具调用和输出 |
| 同一个 Agent，换个账号就能继续 | 方案四：原 harness 续接 | 原对话原样续上 |

## 2. 方案一：一键交接 Orca 会话

### 原理

Orca 给每个会话分配了一个 ID，在会话标签上右键选 **Copy Orca Session ID**，能复制出 `orca_session_id:<一串 UUID>`。任何能跑命令的 Agent 都能用它读取这个会话的历史，原来的会话不需要还开着：

```sh
orca agent read orca_session_id:<id> --limit 50
```

`agent read` 返回的工具调用只有名字和状态，没有命令和输出。所以脚本会先判断旧会话是哪一种，再决定补什么：

| 旧会话 | 脚本额外让新 Agent 读什么 |
|---|---|
| 普通聊天 | 不补，只靠对话历史和 `git diff` |
| 终端里跑的 Agent | `orca terminal read`：终端里显示过的最近 50 行输出 |
| orchestration 里的 worker | `orca orchestration worker-read`：最近 50 条记录，包括命令、输出和退出码 |

判断方法：用 `orca agent show <id> --json` 查会话类型和所在工作区，再到 `orca orchestration worker-list --full` 的结果里找这个会话 ID。Orca 在每个 worker 记录的 `resource.endpointIncarnation` 里写着它的会话 ID，找到了就说明是 worker。

### 脚本

保存为 `~/.local/bin/orca-handoff-launch`，然后运行 `chmod +x ~/.local/bin/orca-handoff-launch`：

```sh
#!/bin/zsh
# One-key handoff: clipboard "orca_session_id:<id>" -> new Orca agent that takes over.
# Agent to launch: ORCA_HANDOFF_AGENT (default cursor). Falls back to copying the prompt.
# ORCA_HANDOFF_DRY_RUN=1 prints the workspace and prompt instead of launching.
export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
ORCA=/Applications/Orca.app/Contents/Resources/bin/orca
AGENT=${ORCA_HANDOFF_AGENT:-cursor}
READ_LIMIT=50

notify() { osascript -e "display notification \"$1\" with title \"Orca 交接\""; }

clip=$(pbpaste | tr -d '[:space:]')
if [[ ! "$clip" =~ '^orca_session_id:[0-9A-Za-z-]+$' ]]; then
  notify "剪贴板不是 orca_session_id，未改动"; exit 0
fi

# From `agent show`: line 1 kind (chat|terminal), line 2 worktree id, line 3 terminal handle.
info=("${(@f)$("$ORCA" agent show "$clip" --json 2>/dev/null | /usr/bin/python3 -I -c '
import json,sys
try:
    r=json.load(sys.stdin)["result"]
except Exception:
    r={}
places=r.get("places") or [{}]
p=places[0]
handle=next((p[k] for k in ("terminalHandle","handle","terminal") if isinstance(p.get(k),str)),"")
print(r.get("kind",""))
print(p.get("worktreeId",""))
print(handle)
')}")
kind=${info[1]}; wt=${info[2]}; handle=${info[3]}

# Orchestration worker? worker-list --full ties each Dispatch to its session ID.
# Line 1 dispatch id, line 2 worktree id. Newest match wins.
winfo=("${(@f)$("$ORCA" orchestration worker-list --environment local --limit 100 --json --full 2>/dev/null | /usr/bin/python3 -I -c '
import json,sys
sid=sys.argv[1].split(":",1)[1]
try:
    r=json.load(sys.stdin)["result"]; ws=r.get("workers",[]) if isinstance(r,dict) else r
except Exception:
    ws=[]
hit=[w for w in ws if sid in json.dumps(w.get("resource",{}))]
w=hit[-1] if hit else {}
print(w.get("dispatchId",""))
print((w.get("projection") or {}).get("workspace",{}).get("id","") if isinstance((w.get("projection") or {}).get("workspace"),dict) else "")
' "$clip")}")
dispatch=${winfo[1]}
[[ -z "$wt" && -n "${winfo[2]}" ]] && wt=${winfo[2]}
[[ -n "$wt" ]] && wt="id:$wt" || wt=active

prompt="接手 ${clip} 的工作。
先运行 orca agent read ${clip} --limit ${READ_LIMIT} 读取历史，再用 git status / git diff 看当前改动，然后继续最后一个未完成的请求。"

if [[ -n "$dispatch" ]]; then
  prompt+="
旧会话是 orchestration worker（Dispatch ${dispatch}）。agent read 里没有命令输出，读完历史后再运行 orca orchestration worker-read --dispatch ${dispatch} --limit ${READ_LIMIT} --json，看它最近的命令、输出和退出码。如果最后一条命令没有跑完，先确认它的结果，必要时重跑，再继续。"
elif [[ "$kind" == terminal ]]; then
  if [[ -n "$handle" ]]; then
    term_cmd="orca terminal read --terminal ${handle} --limit ${READ_LIMIT}"
  else
    term_cmd="orca terminal read --terminal <它的终端句柄> --limit ${READ_LIMIT}（句柄用 orca agent show ${clip} --json 和 orca terminal list --json 查）"
  fi
  prompt+="
旧会话是终端 agent，agent read 里没有命令输出。读完历史后再运行 ${term_cmd}，看它中断前最近的命令输出。如果最后一条命令没有跑完，先确认它的结果，必要时重跑，再继续。"
fi

if [[ -n "$ORCA_HANDOFF_DRY_RUN" ]]; then
  print -r -- "kind=${kind:-unknown} worktree=$wt agent=$AGENT"
  print -r -- "$prompt"
  exit 0
fi

if out=$("$ORCA" agent launch --agent "$AGENT" --worktree "$wt" --prompt "$prompt" --focus --json 2>&1) \
   && print -r -- "$out" | grep -q '"ok": *true'; then
  notify "已在 ${AGENT} 新会话里开始接手"
else
  print -r -- "$prompt" | pbcopy
  print -r -- "$out" > /tmp/orca-handoff-launch.log
  notify "启动 ${AGENT} 失败，prompt 已复制，日志在 /tmp/orca-handoff-launch.log"
fi
```

几个设计上的考虑：

- **剪贴板不是会话 ID 时什么都不做。** 手滑按错，不会把剪贴板里别的东西覆盖掉。
- **工作区跟着旧会话走。** 旧会话已经不在 Orca 的列表里时，用 Orca 当前打开的工作区。
- **启动失败就退回复制。** 比如 Orca 没开，脚本会把完整的交接 prompt 复制到剪贴板，你手动粘给任意一个 Agent 就行。
- **`LANG` 要显式设成 UTF-8。** 快捷指令运行脚本的环境和终端不一样，不设的话中文可能变成乱码。
- **prompt 里写明命令。** 我第一次只把 ID 丢给 Agent，它没想到用 `orca agent read`，跑去翻自己的会话文件，找了一段内容完全无关的旧对话。

先在终端里试一下，不会真的启动 Agent：

```sh
# 先在 Orca 里复制一个会话 ID
ORCA_HANDOFF_DRY_RUN=1 ~/.local/bin/orca-handoff-launch
```

它会打印会话类型、目标工作区和完整的交接 prompt。

### 绑定快捷键

1. 打开「快捷指令」，菜单栏 **快捷指令 → 设置 → 高级**，勾选 **允许运行脚本**。
2. 新建一个快捷指令，命名为"Orca 交接"。在右侧搜索 **运行 Shell 脚本**，拖进来。
3. 在脚本框里填完整路径：`/Users/<你的用户名>/.local/bin/orca-handoff-launch`。Shell 选 `zsh`，Input 和 Pass Input 不用管，不要勾选"以管理员身份运行"。
4. 点右上角的 ⓘ，选 **添加键盘快捷键**，按下组合键。

我用的是 `⌃⌥V`：小指按 `⌃`，无名指按 `⌥`，食指按 `V`，左手不用挪。选之前我查了本机已经占用的组合：

| 快捷键 | 谁在用 |
|---|---|
| `⌃Space`、`⌃⌥Space` | 系统切换输入法 |
| `⌥Space` | Grok Bot 快速对话 |
| `⇧⌘C` | Maccy 呼出剪贴板历史 |
| `⇧⌘V`、`⌥⌘V` | 很多 App 的"粘贴并匹配样式"，Finder 的"移动" |

如果某个 App 里 `⌃⌥V` 有冲突，换成 `⌃⌥⌘V`。

想换成别的 Agent 接手，在脚本框里写 `ORCA_HANDOFF_AGENT=codex /Users/<你的用户名>/.local/bin/orca-handoff-launch`。可选值用 `orca agent installed` 查。也可以复制一份快捷指令，给另一个 Agent 绑另一个键。

我本来想用剪贴板工具 Maccy 实现这个功能，查了才发现它只能记录和粘贴历史，不能在按快捷键时执行脚本。Maccy 照常用就行。

### 使用

1. 在 Orca 里右键额度用完的那个会话，选 **Copy Orca Session ID**。
2. 按 `⌃⌥V`。
3. Orca 新开一个 Agent 并切过去，右上角弹出通知"已在 cursor 新会话里开始接手"。新 Agent 会自己读历史、看改动，然后继续。

## 3. 方案二：orchestration 里给 worker 换人重试

### 先装 skill

Orca 的 orchestration 说明是以 skill 的形式提供的，没装的话，Agent 不知道这些命令怎么用：

```sh
orca skills install --skill orca-cli --skill orchestration
```

它会把两个 skill 写进 `~/.agents/skills/`，再链接到 Orca 检测到的各个 Agent 的 skill 目录里。

### worker 停下时协调者该做什么

worker 额度用完、没有调用 `worker_done` 就停了，协调者会收到一条带 `stopReason` 的通知。处理分三步：

1. **确认它真的停了**。Orca 的规则写明，单是没有回音或者超时，不能当作已经停止：

   ```sh
   orca orchestration worker-show --dispatch <旧 dispatch>
   ```

2. **读出旧 worker 的进度**。`worker-read` 能读到完整的命令、输出和退出码，聊天模式和终端模式的 worker 都能读。超长的单条输出会被截断，结果里会提示。读不完就用返回的 `nextCursor` 翻页：

   ```sh
   orca orchestration worker-read --dispatch <旧 dispatch> --limit 50 --json
   ```

3. **在同一个任务上换人重试**，再把读到的进度发给新 worker：

   ```sh
   orca orchestration worker-start --environment local --task <同一个 task> \
     --retry-of <旧 dispatch> --worktree current --agent cursor
   orca orchestration send --to dispatch:<新 dispatch> --subject "上一个 worker 的进度" --body-file /tmp/progress.md
   ```

`--retry-of` 只会把原来的任务说明带给新 worker，第 2 步读出的进度要靠第 3 步的 `send` 发过去。

### 写进给协调者的规则

协调者不会自己想到这么做，要在派活的 prompt 里写清楚：

```text
如果 worker 因为额度用完停止（通知里的 stopReason，或 worker-read 里出现额度、配额、模型不可用之类的报错），先用 worker-show 确认它已经停止，再用 worker-read 读出它最近的命令和输出。然后用 worker-start --task <同一个 task> --retry-of <它的 dispatch> --agent cursor 换 Cursor 重试，并用 send 把读到的进度发给新 worker。再失败就停下来告诉我。
```

"再失败就停下来"是为了配合 Orca 的熔断：同一条重试链失败 3 次，任务会被标为失败，之后只有你明确要求才能继续。

### 不要用方案一的脚本代替

协调者不应该去调 `orca-handoff-launch`：

- 它读的是剪贴板，协调者一运行，你正在复制的东西就没了。
- 它用 `agent launch` 开出来的是普通会话，不归这个任务管。新 Agent 做完不会调用 `worker_done`，协调者收不到结果。
- Orca 的规则要求在同一个任务上重试，不能另起任务绕开失败计数。

反过来，协调者自己额度用完时，它就收不到通知了，这时用方案一，由你来交接协调者的会话。

## 4. 方案三：导出原生日志

方案一、二读到的都是 Orca 整理过的版本。想要不打折扣的完整记录，就得直接读 Agent 自己的会话日志。

### 日志在哪

| Agent | 位置 | 怎么找到是哪段对话 |
|---|---|---|
| Codex | `~/.codex/sessions/<年>/<月>/<日>/rollout-<时间>-<threadId>.jsonl` | 查 `~/.codex/state_5.sqlite` 的 `threads` 表 |
| Claude Code | `~/.claude/projects/<项目路径>/<sessionId>.jsonl` | 按修改时间排序，最新的就是最近的会话 |

找 Codex 的会话，按更新时间列出最近 10 个：

```sh
sqlite3 -readonly ~/.codex/state_5.sqlite \
  "select id, title, cwd, rollout_path from threads order by updated_at desc limit 10"
```

如果手上只有 Orca 会话 ID，Orca 的数据库里记着它对应的 Codex threadId，在 `agent-session-domain.db` 的 `agent_session_records` 表里，字段是 `providerHandleChain[].handle.threadId`。这是 Orca 内部的数据库，升级后结构可能会变，能直接按项目和时间找到就不要依赖它。

### 导出脚本

保存为 `~/.local/bin/agent-export`，然后 `chmod +x`。它能自动识别 Codex 和 Claude Code 两种格式：

```python
#!/usr/bin/env python3
"""Export a Codex or Claude Code session log as a Markdown handoff file.

Usage:
  agent-export <rollout.jsonl | claude-session.jsonl> [--last N] [--max-output CHARS]

Codex logs live in ~/.codex/sessions/**/rollout-*-<threadId>.jsonl.
Claude Code logs live in ~/.claude/projects/<project>/<sessionId>.jsonl.
Unknown record types are counted and reported, never silently dropped.
"""
import argparse, json, re, sys
from collections import Counter

SECRET = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|(?i:(?:api[_-]?key|token|secret|password)\s*[=:]\s*)[^\s\"']{8,})"
)

# Codex stores environment, AGENTS.md and skill bodies as user messages.
INJECTED = re.compile(r"\s*(<environment_context>|<skill>|<user_instructions>|# AGENTS\.md instructions)")

def redact(text):
    return SECRET.sub("[REDACTED]", text)

def clip(text, limit):
    text = redact(str(text))
    return text if len(text) <= limit else text[:limit] + f"\n…（截断，原长 {len(text)} 字）"

def flatten(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(c.get("text", "") for c in content if isinstance(c, dict))
    return "" if content is None else json.dumps(content, ensure_ascii=False)

def codex(rec, out, skipped):
    if rec.get("type") == "session_meta":
        p = rec.get("payload") or {}
        out.append(("meta", f"Codex {p.get('cli_version', '?')}，cwd {p.get('cwd', '?')}"))
        return
    if rec.get("type") != "response_item":
        return
    p = rec.get("payload") or {}
    t = p.get("type")
    if t == "message" and p.get("role") in ("user", "assistant"):
        text = flatten(p.get("content"))
        if p["role"] == "user" and INJECTED.match(text):
            skipped["codex:injected-context"] += 1
            return
        out.append((p["role"], text))
    elif t in ("function_call", "custom_tool_call"):
        out.append(("call", f"{p.get('name')}\n{p.get('arguments') or p.get('input')}"))
    elif t in ("function_call_output", "custom_tool_call_output"):
        out.append(("result", flatten(p.get("output"))))
    elif t not in ("reasoning", "message", "additional_tools"):
        skipped[f"codex:{t}"] += 1

def claude(rec, out, skipped):
    t = rec.get("type")
    if t not in ("user", "assistant") or rec.get("isMeta"):
        return
    content = (rec.get("message") or {}).get("content")
    if isinstance(content, str):
        out.append((t, content))
        return
    for b in content or []:
        k = b.get("type")
        if k == "text":
            out.append((t, b.get("text", "")))
        elif k == "tool_use":
            out.append(("call", f"{b.get('name')}\n{json.dumps(b.get('input'), ensure_ascii=False)}"))
        elif k == "tool_result":
            out.append(("result", flatten(b.get("content"))))
        elif k not in ("thinking", "redacted_thinking", "image"):
            skipped[f"claude:{k}"] += 1

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--last", type=int, default=0, help="only keep the last N user turns")
    ap.add_argument("--max-output", type=int, default=4000, help="clip each tool output to N chars")
    a = ap.parse_args()

    out, skipped, fmt = [], Counter(), None
    with open(a.log, encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                skipped["bad-json"] += 1
                continue
            if fmt is None:
                fmt = "codex" if rec.get("type") in ("session_meta", "response_item", "event_msg") else (
                      "claude" if "sessionId" in rec or rec.get("type") in ("user", "assistant", "summary") else None)
            (codex if fmt == "codex" else claude)(rec, out, skipped)

    if fmt is None or not any(k in ("user", "assistant") for k, _ in out):
        sys.exit(f"没有认出 {a.log} 的格式，或者里面没有对话。格式可能变了，请检查。")

    if a.last:
        starts = [i for i, (k, _) in enumerate(out) if k == "user"]
        if len(starts) > a.last:
            out = out[starts[-a.last]:]

    titles = {"user": "## 用户", "assistant": "## Agent", "call": "### 工具调用", "result": "### 工具输出"}
    print(f"# 会话交接记录\n\n来源：`{a.log}`（{fmt} 格式）")
    for kind, text in out:
        if kind == "meta":
            print(f"\n> {text}")
        elif text.strip():
            body = clip(text, a.max_output) if kind == "result" else redact(text)
            fence = "```" if kind in ("call", "result") else ""
            print(f"\n{titles[kind]}\n\n{fence}\n{body}\n{fence}" if fence else f"\n{titles[kind]}\n\n{body}")
    counts = Counter(k for k, _ in out)
    print(f"\n---\n共 {counts['user']} 条用户消息、{counts['assistant']} 条回复、{counts['call']} 次工具调用、{counts['result']} 条工具输出。")
    if skipped:
        print("未识别、已跳过的记录：" + "，".join(f"{k} × {v}" for k, v in skipped.items()))

if __name__ == "__main__":
    main()
```

用法：

```sh
# 导出整段会话
agent-export ~/.codex/sessions/2026/12/13/rollout-...-<threadId>.jsonl > /tmp/handoff.md

# 只要最后 3 轮，每条工具输出最多 2000 字
agent-export --last 3 --max-output 2000 <日志文件> > /tmp/handoff.md
```

然后让新 Agent 先读 `/tmp/handoff.md` 再继续。

我用本机的两段会话测过：

| 会话 | 原始大小 | 导出结果 |
|---|---|---|
| Codex，排查 Figma MCP | 734 KB | 8 条用户消息、14 条回复、84 次工具调用、84 条输出 |
| Claude Code，同一个项目 | 2.8 MB | 22 条用户消息、33 条回复、53 次工具调用、53 条输出 |

### 脚本做了哪些取舍

- **跳过推理过程。** Codex 的推理是加密存的，Claude Code 的推理带签名，对新 Agent 没用。
- **过滤注入的上下文。** Codex 会把环境信息、`AGENTS.md` 和 skill 的全文也存成"用户消息"。这些新 Agent 自己会读到，导出时跳过。在我测的那段会话里，一共跳过了 4 条。
- **工具输出截断。** 单条输出默认最多 4000 字，避免一次 `cat` 大文件就把交接文档撑爆。
- **简单脱敏。** 常见的 API Key、GitHub token、JWT，以及 `password=...` 这类写法会被替换成 `[REDACTED]`。这只能挡住一部分，交出去之前还要自己看一遍。
- **认不出就报错。** 不认识的记录类型会计数，并列在导出文件末尾，比如 Codex 的 `configuration_update`。如果整份文件都认不出，脚本会直接退出并提示"格式可能变了"，不会给你一份看起来完整、其实是空的文档。

### 注意格式会变

Codex 的数据库叫 `state_5.sqlite`，文件名带着版本号；同一个日志文件里，工具调用就有 `function_call` 和 `custom_tool_call` 两种写法。所以导出结果的末尾要看一眼"未识别"那一行，数量突然变多，就说明格式变了，脚本需要更新。

另外，不要把导出的记录写进新 Agent 自己的数据库，伪装成它的原生历史。这没有任何官方支持，格式不对会把它的会话弄坏。交一份文件让它读就够了。

## 5. 方案四：换账号，让原 harness 接着跑

如果不需要换 Agent，只是这个账号的额度用完了，最省事的办法是换个账号，让原来的 harness 重新读自己的日志：

```sh
codex login                  # 登录另一个账号
codex resume <threadId>      # 续上指定的会话
codex resume --last          # 或者续最近一个
codex resume --all           # 列出所有项目的会话来选
```

会话日志存在本机的 `~/.codex/sessions/`，跟账号无关，所以换了账号也能找到原来的对话。threadId 就是 rollout 文件名末尾那串 UUID。

Claude Code 也有类似的 `claude --resume`。

这种方式最完整，限制也最明显：只能自己接自己。还有两点我没有实测：

- Codex 会把推理过程加密后存进日志。换账号以后，这部分还能不能用，我不确定。最坏的情况应该是丢掉之前的推理过程，聊天和工具记录不受影响。
- 如果用 Orca 管理的 Codex 账号（`orca account add --agent codex`），它的会话可能不放在 `~/.codex` 里，换账号后可能找不到原来的会话。

## 6. 已知限制

- **方案一只认最近 100 个 worker。** 更早的 worker 查不到 dispatch，会按普通聊天处理。
- **方案一的终端会话判断没有用真实数据测过。** 我测试时手上没有终端模式的 Agent，脚本会依次尝试几个可能的字段名去取终端句柄，取不到就在 prompt 里让新 Agent 自己查。
- **`agent read` 最多返回 100 条**，长会话的早期内容读不到。需要更早的内容，用方案三。
- **Orca 的命令和数据库会随版本变化。** 本文基于 Orca 1.4.309。
- **方案三只支持 Codex 和 Claude Code。** Antigravity 的会话存在它自己的数据库里，我没有验证过怎么读。

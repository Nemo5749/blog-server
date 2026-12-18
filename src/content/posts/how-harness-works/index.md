---
title: Harness 是怎么工作的：状态机、工具调用与会话日志
shortTitle: Harness 是怎么工作的
description: 以开源的 DeepSeek Harness（dsh）为例，讲清 Agent 的 harness 在做什么：idle 和 running 两个状态、turn 和 step 两层循环、工具调用要过的几道关卡，以及一切模型可见的内容如何进入会话日志、又如何从日志里推导回来。
published: 2026-12-15
author: Nemo
tags:
  - 科普
  - Agent
featured: false
related:
  - agent-session-handoff
  - agent-session-handoff-toolkit
category: concept
---

在[《想做多对话轮询？你真的需要吗？》](../agent-session-handoff/)里，我把 Agent 比作一个人：大语言模型是灵魂，上下文是记忆，harness 内部的状态机和 loop 是肌肉和神经反射。那篇只用一段话带过了 harness，这篇把它拆开讲。

模型本身只会做一件事：收到一段文字，回一段文字。它不能自己打开文件，也不记得上次聊了什么。把"回一段文字"变成"把一件事做完"，靠的是 harness。

DeepSeek 开源的 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)（命令叫 `dsh`，MIT 协议）把这套机制写得很清楚，很适合当例子。下面的内容来自它的[架构文档](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.md)，我做了简化。dsh 目前还是开发者预览版，官方提醒会有不兼容的改动，细节以仓库为准。

## 1. 一切都是插件

dsh 的设计口号是 "Everything is a Plugin"。模型适配器、工具注册表、会话日志，连驱动 Agent 的 loop 本身，都是插件，可以从配置里整个换掉。官方的说法是：没有一个需要打补丁的特权核心，想扩展 dsh，就在旁边再挂一个插件。

这对理解 harness 很有帮助：它并不神秘，就是一组按约定拼在一起、可以替换的流程。不同的 Agent 产品，比如 Codex、Claude Code、Antigravity，内部实现各不相同，但要解决的问题是同一组。下面几节讲的就是这组问题。

## 2. 状态机：外面两个状态，里面两层

从外面看，dsh 的 Agent 只有两个状态：

- `idle`：空闲，没有在干活。
- `running`：有输入把它叫醒了，正在干活。

状态每变一次，dsh 都会发出一个 `agent/status` 事件。外部工具就是靠这类信号知道 Agent 忙不忙的，比如 Orca 会等 Agent 空闲了再给它送信。

running 里面又分两层：

- **step（步）**：一次模型请求，加上这次回答里调用的所有工具。
- **turn（轮）**：从接到你的消息开始，到模型不再需要继续为止，中间经过的若干个 step。

比如你说"把这个 bug 修了"，模型可能先读文件，再改代码，再跑测试，最后告诉你修好了。这些都发生在同一轮里，分成好几个 step。

你在 Agent 干活时插一句话，它不会打断当前的 step，而是在下一个 step 开始时读到这句话。dsh 把输入分成两个队列：等下一轮的，和等下一个 step 的。

## 3. loop：一个 step 里发生了什么

dsh 文档里的 turn 流程比较长，压缩后是这样：

```text
turn/start
  ① 从收件箱取出消息
  ② 组装请求：系统提示 + 所有工具的说明书 + 从会话日志推导出的历史
  ③ step/start
     把请求发给模型，边生成边接收回答
     回答里有工具调用 → 逐个执行，结果写进会话日志
     step/end
  ④ 还有工具结果要给模型看，或者你中途插了话？
       是 → 回到 ①，开始下一个 step
       否 → 进入"快要结束"的检查
turn/end
```

第 ④ 步就是那个 loop。模型自己并不知道要循环，是 harness 发现"模型调了工具，结果还没给它看"，于是自动发起下一次请求。这就是"肌肉和神经反射"：不需要灵魂去想，条件满足了就自动做下一个动作。

一轮快要结束时，dsh 还留了一个检查点 `agent/turn-stopping`。插件可以在这里塞进一条新指令，这一轮就会继续下去。反过来，工具结果里如果带了"到此为止"的标记，这一轮会在当前 step 结束。不管哪种情况，都由数据决定，不由插件的执行顺序决定。

### 工具的说明书从哪来

第 ② 步里的"所有工具的说明书"，是 harness 在每次请求前组装的：每个注册的工具都提供名字、用途和参数格式，harness 把它们和系统提示拼在一起发给模型。模型能调用什么工具，完全取决于这次请求里带了哪些说明书。所以装一个 MCP 服务器，本质上就是往这份说明书里多加几页。

## 4. 工具调用：一条有关卡的流水线

把第 ③ 步里的"逐个执行"展开，一次工具调用在 dsh 里要经过下面几步（见[工具执行流水线](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/tool-execution-pipeline.md)）：

1. **先记账**：把"要调用什么工具、参数是什么"作为 `tool/call` 事件写进会话日志。界面上这时会出现一张"执行中"的卡片。
2. **执行前关卡**（`tools/pre-execute`）：hooks、权限规则、沙箱在这里检查，结果是放行、拒绝或者弹窗问你。问你时没人回答，按拒绝处理。
3. **护栏**：一些不能被前面关卡改掉的规则，只能说"不行"或者"不管"。
4. **执行**（`tools/execute`）：超时、重试、计时包在外面，里面才是工具本身，比如读文件、跑命令。写文件前还会再过一道文件系统的检查，比如没读过的文件不让改。
5. **执行后关卡**（`tools/post-execute`）：hooks 可以接受结果、拦下结果、改写结果，或者补充一段说明。
6. **定稿**：把唯一的最终结果作为 `tool/result` 事件写进会话日志，在下一个 step 交给模型。

中间任何一步出错，都会被整理成一个"出错"的结果，照样走完后面的步骤。所以模型总能收到一个结果，不会出现调用了工具却没有下文的情况。

从这条流水线可以看出几件事：

- **MCP 工具和自带工具走同一条流水线。** dsh 文档写明，每个 MCP 服务器提供的工具都会成为普通的 harness 工具，同样要过权限检查，结果同样会被记录。
- **hooks 挂在流水线上**，能在执行前拦下调用，也能在执行后改写结果。我在另一篇里做的公式渲染，就是一个挂在"回答结束"这个位置的 hook。
- **调用和结果是成对记录的。** 先记 `tool/call`，最后记 `tool/result`。中途崩溃的话，日志里会留下一个没有结果的调用，harness 恢复时据此补一个"失败"的结果。

## 5. 会话日志：记忆存在哪里

前面每一节都提到了"写进会话日志"。这是 dsh 最核心的一条原则，原文是 **Model-visible means logged**：模型看到的一切都必须记在日志里，每一次请求都必须能从日志完整重建。

### 数据怎么流

把前面几节连起来，一次请求的数据是这样流动的：

```text
你的消息 ──→ user/message ──┐
                            ├─→ 会话日志（只往后追加）
模型回答 ──→ assistant/message ┤
工具调用 ──→ tool/call ─────┤
工具结果 ──→ tool/result ───┘
                                  │
            下一次请求前：从日志推导出历史
                                  ↓
                 系统提示 + 工具说明书 + 历史 ──→ 模型
```

两个方向都要注意：

- **写入**：消息、回答、工具调用和结果，都以事件的形式追加到日志末尾，不修改已有的记录。
- **读出**：每次请求模型前，历史都是从日志重新推导出来的，不是从内存里拿上一次的结果。

### 为什么要这样设计

dsh 文档列了几件依赖这份日志的事：续接（resume）、分叉（fork）、导出聊天记录、遥测和持久化，都从日志派生。界面上实时滚动的那些字，走的是另一条只在本进程内的通道，不进日志，所以程序崩溃时还没生成完的那段回答会丢掉。

日志存在磁盘上。dsh 的格式是 JSONL，每行一个事件，文件名里带格式版本号，比如 `session.v1.jsonl`。格式升级时，旧文件不会被改写，而是在旁边生成一个新版本的文件。

### 上下文太长怎么办

日志一直追加，迟早会超过模型能接受的长度。dsh 的做法叫 compaction（压缩）：把一段较早的历史交给模型总结成一段摘要，之后推导历史时，用这段摘要代替原来那些记录。

压缩本身也记在日志里，用 `compaction/start` 和 `compaction/end` 包起来。如果压缩到一半程序崩溃，日志里会留下一个只有开始、没有结束的记录，下次启动时就能发现。被代替的原始记录还在日志里，只是不再参与推导。

## 6. 这对交接意味着什么

把上面几节合起来，就能理解为什么会话能交接，以及为什么不同的交接方式能带过去的东西不一样：

- **记忆就是日志。** 一个 Agent 知道什么，取决于它的日志里有什么。把日志或者从日志整理出的内容交给另一个 Agent，记忆就跟着过去了。
- **同一个 harness 续接最完整。** 它能直接从自己的日志推导历史，不需要转换。`codex resume`、`claude --resume` 都是这个原理。
- **换一种 Agent 就要转换。** 每种 harness 的日志格式不同，另一种 Agent 读不懂，只能把内容整理成它能读的文字。
- **外部工具读到的往往是投影，不是原始日志。** 像 Orca 这样的工具读会话时，拿到的是它整理过的版本，工具调用可能只剩名字和状态。想要完整的工具输出，就得去读原生日志。
- **skills、hooks、rules 不在日志里。** 它们是磁盘上的配置文件，换一个 Agent 接手时，它自己会读到，不需要交接。

具体怎么交接，我整理在[《Agent 会话交接实操》](../agent-session-handoff-toolkit/)里。

## 参考

- [deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)
- [DeepSeek Harness Architecture](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.md)：turn 流程、会话日志原则
- [Tool Execution Pipeline](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/tool-execution-pipeline.md)：工具调用流水线
- [Core subsystem](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/core.md)：Agent 状态、收件箱、`agent/turn-stopping`
- [Compaction subsystem](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/compaction.md)：上下文压缩
- [MCP subsystem](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/mcp.md)：MCP 工具如何成为普通工具

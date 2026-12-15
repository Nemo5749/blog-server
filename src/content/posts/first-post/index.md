---
title: 本机运行 LiteLLM（可选 SSH 反向隧道）：统一管理模型密钥、MCP 与跨机器代发
shortTitle: 用 LiteLLM 统一管理模型调用
description: 用 LiteLLM 在本机统一保管各家 API Key、自定义模型路由与 MCP 入口；如需让远端服务器上的 Agent 借道本地网络代发，再按需叠加 SSH 反向隧道。
published: 2026-12-11
author: Nemo
tags:
  - LiteLLM
  - SSH
featured: true
category: tool
solves: 把多个本地 AI Agent 的 API Key、模型别名与 MCP 统一收口到本机 4000 端口；若远端服务器无法直连上游，再按需叠加 SSH 反向隧道借道代发。
prerequisites:
  - Python 3.11+
  - 自备上游 API Key
  - macOS / Windows / Linux
  - 可选：OpenSSH（仅跨机器代发）
notFor: 如果只用单个官方订阅客户端、且不需要统一管密钥或远端借道，直接官方登录即可，不必多搭一层代理。
osAware: true
deepDive: [2]
---

## 1. 这套工具能做什么，适合什么场景？

如果你平时会在本地同时用多个 AI 编程工具（Agent），或者还会在远端服务器上跑开发任务，通常会遇到三个痛点：各家大模型的 API Key 散落在不同配置里、每个工具重复配置一套外部工具进程既占内存又难同步、以及远端主机不便存放明文密钥或无法直连上游模型接口。

把 **LiteLLM（一个跑在本机的轻量模型转发代理）** 用起来，再按需配合 **SSH 反向隧道**，可以解决下面四件事：

1. **统一保管所有 API Key，不再四处粘贴明文密钥**
   所有上游服务商的真实 API Key 只留在你自己本机的环境变量里；无论本机还是远端的 AI 工具，都只使用你自己设定的本地访问口令，不接触真实上游密钥。
2. **让任何 AI Agent 统一指向本机指定端口**
   不管是 Claude Code、Codex、Cline、Cursor 还是自写脚本，只要在各自的配置文件（如 `settings.json` 或 API Base URL 设置项）里把请求地址指向 LiteLLM 监听的本机端口（本机直接填 `http://127.0.0.1:4000/v1`；远端经 SSH 隧道映射后填 `http://127.0.0.1:14000/v1`），就能立刻接通。
3. **通过自定义模型名，一处决定所有 Agent 底层用哪家大模型**
   你可以在 LiteLLM 配置里定义自己的模型名称（例如 `my-claude`、`my-gpt`），所有 Agent 统一填这个自定义名字。以后想切换底层模型版本或换一家模型服务商，只需改 LiteLLM 这一份配置，不必逐个去改每个 Agent。
4. **统一管理 MCP 服务，不需要每个 Agent 单独起一套进程**
   MCP（Model Context Protocol，给 AI 接入数据库、文档或外部工具的标准接口）如果分别配在多个 Agent 里，每开一个工具就会各自拉起一份重复的 MCP 后台进程。把常用 MCP 集中挂到 LiteLLM 上后，各个 Agent 共用这一个入口即可，省内存也省维护。

### 典型适用场景

- **仅本机使用（无需 SSH）**：本地同时用多个 AI Agent，希望集中管好全部 API Key、随时切换底层模型并共用同一套 MCP 服务。
- **远端服务器借道本地（按需叠加 SSH）**：手头已有上游 API Key，但任务跑在远端服务器上，希望密钥不出本机、且让远端请求走你本地电脑或局域网的网络出口代发。

### 容易被忽略的前提：SSH 转发并不是必须的

先说一个容易被忽略的前提：**在这套方案里，SSH 转发其实并不是必须的。**

如果你的 AI Agent 和 LiteLLM 都在同一台本地电脑上运行，只装好 LiteLLM 就已经能用上全部核心功能，完全不需要折腾 SSH。**只有当你希望把远端服务器上的 Agent 请求，转到本地电脑（或本地局域网出口）来代发时，才需要把 SSH 转发加上。**

这一点其实很好理解：同一台电脑上跑着的两个服务之间通信，和远端服务器与你本机之间通信，本质上并没有什么不同——它们不会因为都在本地就“推心置腹”，照样得老老实实按同样的 HTTP 协议和端口通道发请求、拿响应。区别只在于，本地走的本机回环通道更快、天然隔离、不用额外铺路；一旦跨出这台机器到了远端服务器，就需要通过 SSH 临时拉一条加密的可信连接，把这条通道延伸过去。

因此，读下文时可以把整篇文章拆成两块来看：**LiteLLM 是核心底座，单靠它就能解决本地多 Agent 管理问题；SSH 反向隧道则是按需选配的“跨机器可信延长线”。**

---

## 2. 实现原理、两条路线的依赖关系与安装清单

### 2.1 整体链路与解耦关系

需要远端借道时，整条请求链路如下：

```text
远端程序 / AI Agent
  └─ 请求远端本机地址 http://127.0.0.1:14000/v1
       └─ 经过 SSH 反向隧道（加密转发）
            └─ 抵达本地电脑 http://127.0.0.1:4000/v1（LiteLLM 代理）
                 └─ LiteLLM 按自定义模型名读取本机 API Key，代发到上游大模型接口
```

![远端应用从 14000 经 SSH 隧道访问本地 4000 端口的 LiteLLM，再由代理请求上游](./workspace.png)

这里有两个基础概念先用大白话说清：
- **回环地址 `127.0.0.1`**：代表“当前这台机器自己”，只有本机内部的程序能访问，外网扫不到，天然安全。
- **SSH 反向隧道**：普通 SSH 是“本机连上远端操作”；反向隧道是在这条连接里顺便告诉远端——“凡是发往你（远端）`127.0.0.1:14000` 的流量，请通过这条加密通道原样送回我（本机）的 `127.0.0.1:4000`”。

**最关键的依赖关系：SSH 和 LiteLLM 是完全独立的两条技术路线。**
- **路线 A（LiteLLM 代理）** 只负责在本机 `127.0.0.1:4000` 接收请求、按配置选模型并代发上游。它不关心请求是本机直接发的，还是远端传过来的。
- **路线 B（SSH 反向隧道）** 只负责把远端 `14000` 端口的流量搬运到本机 `4000` 端口。它不关心 `4000` 端口后面跑的是不是 LiteLLM。

因此，**路线 A 和路线 B 可以同时安装和配置，各自独立测试通过后再合在一起联调**。如果你只在本地电脑使用，完成路线 A（第 2、3 章与第 5 章第 1 步）即可结束；需要远端借道再继续路线 B（第 4 章与第 5 章第 2 步）。

### 2.2 工具安装清单

| 所属路线 | 运行位置 | 需要安装的工具 | 作用 |
| --- | --- | --- | --- |
| 路线 A：LiteLLM | 本地电脑（保管 API Key） | Python 3.11 + `litellm[proxy]==1.110.2` | 提供 `127.0.0.1:4000` 代理、模型路由与统一 MCP 入口 |
| 路线 B：SSH 服务端（可选） | 远端服务器（运行程序） | OpenSSH Server（`sshd`） | 允许本机主动连入并开启端口转发 |
| 路线 B：SSH 客户端（可选） | 本地电脑 | OpenSSH Client（`ssh`） | 发起加密连接并建立 `-R` 反向隧道 |

### 2.3 分操作系统安装命令

#### 路线 A 安装（本地电脑安装 Python 与 LiteLLM）

为了不污染系统全局 Python，下面都会在用户目录下建立一个独立文件夹（虚拟环境 `.venv`），所有依赖都只装在里面：

- **Windows 10 / 11（普通 PowerShell）**：
  安装包与配置目录在系统盘路径：`C:\Users\<你的用户名>\litellm-proxy\`（资源管理器地址栏可直接粘贴 `%USERPROFILE%\litellm-proxy` 跳转）。
  ```powershell
  winget install --id Python.Python.3.11 --exact
  ```
  安装完 Python 后**新开一个 PowerShell 窗口**再执行：
  ```powershell
  $dir = "$HOME\litellm-proxy"
  New-Item -ItemType Directory -Force $dir | Out-Null
  Set-Location $dir
  py -3.11 -m venv .venv
  .\.venv\Scripts\python.exe -m pip install "litellm[proxy]==1.110.2"
  .\.venv\Scripts\python.exe -m pip show litellm
  ```

- **macOS（Terminal）**：
  目录在系统盘路径：`/Users/<你的用户名>/litellm-proxy/`（访达按 `Cmd + Shift + G` 可直接粘贴 `~/litellm-proxy` 跳转）。
  ```sh
  brew install python@3.11
  mkdir -p ~/litellm-proxy && cd ~/litellm-proxy
  python3.11 -m venv .venv
  ./.venv/bin/python -m pip install "litellm[proxy]==1.110.2"
  ./.venv/bin/python -m pip show litellm
  ```

- **Linux（Ubuntu / Debian 终端）**：
  目录在系统盘路径：`/home/<你的用户名>/litellm-proxy/`。
  ```sh
  sudo apt update && sudo apt install -y python3 python3-venv python3-pip
  mkdir -p ~/litellm-proxy && cd ~/litellm-proxy
  python3 -m venv .venv
  ./.venv/bin/python -m pip install "litellm[proxy]==1.110.2"
  ./.venv/bin/python -m pip show litellm
  ```

看到输出版本号为 `1.110.2` 即安装完成。[LiteLLM 安装文档](https://docs.litellm.ai/docs/proxy/quick_start)

#### 路线 B 安装（可选：远端开启 SSH 服务 + 本机确认 SSH 客户端）

**远端服务器**（如果已经能用 SSH 登录，直接跳过）：

| 远端系统 | 安装与启动命令 |
| --- | --- |
| Ubuntu / Debian | `sudo apt update && sudo apt install -y openssh-server && sudo systemctl enable --now ssh` |
| Fedora / RHEL 系 | `sudo dnf install -y openssh-server && sudo systemctl enable --now sshd` |
| macOS | 打开“系统设置 → 通用 → 共享 → 远程登录”，开启并指定允许登录的账号 |
| Windows 10/11 或 Server 2019+ | 在**管理员 PowerShell** 运行下方代码块（若提示需重启则先重启） |

```powershell
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Set-Service -Name sshd -StartupType Automatic
Start-Service sshd
Get-Service sshd
```

**本地电脑**（确认有 `ssh` 客户端）：
- **macOS**：系统自带，终端输入 `ssh -V` 即可确认。
- **Linux**：Ubuntu/Debian 用 `sudo apt install -y openssh-client`；Fedora/RHEL 用 `sudo dnf install -y openssh-clients`。
- **Windows**：在 PowerShell 运行 `ssh -V`；若提示找不到，在**管理员 PowerShell** 运行 `Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0`。

---

## 3. 路线 A 配置：编写 LiteLLM 配置文件并本机验收

### 3.1 配置文件路径（相对系统盘）

请将配置文件保存为 UTF-8 编码的 `config.yaml`，具体位置如下：
- **Windows**：`C:\Users\<你的用户名>\litellm-proxy\config.yaml`
  （PowerShell 可直接执行 `notepad.exe "$HOME\litellm-proxy\config.yaml"` 打开；若用“另存为”，文件类型务必选“所有文件”，防止自动变成 `config.yaml.txt`）
- **macOS**：`/Users/<你的用户名>/litellm-proxy/config.yaml`（可用 `nano ~/litellm-proxy/config.yaml` 编辑）
- **Linux**：`/home/<你的用户名>/litellm-proxy/config.yaml`（可用 `nano ~/litellm-proxy/config.yaml` 编辑）

### 3.2 `config.yaml` 模板

下面以接入两条常用 API 路由（Anthropic 协议 + OpenAI 协议）并预留统一 MCP 挂载位置为例。所有真实密钥都通过环境变量名引用，**不把任何明文 API Key 写进文件**：

```yaml
model_list:
  - model_name: my-claude
    litellm_params:
      model: anthropic/claude-sonnet-4-5
      api_base: os.environ/ANTHROPIC_API_BASE
      api_key: os.environ/ANTHROPIC_API_KEY
  - model_name: my-gpt
    litellm_params:
      model: openai/gpt-4o
      api_base: os.environ/OPENAI_API_BASE
      api_key: os.environ/OPENAI_API_KEY

general_settings:
  master_key: os.environ/LITELLM_MASTER_KEY

# 可选：需要统一管理 MCP 服务时，按 LiteLLM 文档在此段集中声明，
# 各个 AI Agent 统一连接本机 LiteLLM 的 MCP 入口即可，无需各自重复启动 MCP 进程。
# mcp_servers:
#   example_mcp:
#     url: "http://127.0.0.1:8001/mcp"
```

字段说明：
- `model_name`：你自定义的模型别名，填在各个 AI Agent 的设置里。
- `litellm_params.model`：上游服务实际识别的模型名称（协议前缀 + 模型 ID）。
- `api_base`：上游 API 的基础地址（例如中转网关地址，需保留原有 `/v1` 等路径；如果直连官方默认域名，这一行可以直接删掉）。末尾的 `/chat/completions` 或 `/messages` 会由 LiteLLM 自动补全。
- `master_key`：你自己设定的**本地代理口令**（建议用密码管理器生成 `sk-` 开头、至少 32 位随机字符），用来给 Agent 连接 LiteLLM 时鉴权，和上游真实 `api_key` 彻底分开。[LiteLLM YAML 配置文档](https://docs.litellm.ai/docs/proxy/configs)

### 3.3 先在本机单独验证 LiteLLM

先按第 5 章的 5.1 节建好 `.env` 与一键启动脚本，把本机 `127.0.0.1:4000` 跑起来，然后**另开一个本机终端**测试模型列表和一次真实对话：

**Windows（PowerShell）**：
```powershell
$base = 'http://127.0.0.1:4000/v1'
$secret = Read-Host '代理 master key' -AsSecureString
$headers = @{ Authorization = 'Bearer ' + [System.Net.NetworkCredential]::new('', $secret).Password }
(Invoke-RestMethod "$base/models" -Headers $headers).data.id
foreach ($model in 'my-gpt', 'my-claude') {
    $body = @{model=$model; messages=@(@{role='user'; content='Reply OK'})} | ConvertTo-Json -Depth 5
    $r = Invoke-RestMethod "$base/chat/completions" -Method Post -Headers $headers -ContentType 'application/json' -Body $body
    $r.choices[0].message.content
}
```

**macOS / Linux（Bash / Zsh）**：
```sh
read -rsp 'Proxy master key: ' key; echo
base=http://127.0.0.1:4000/v1
curl -fsS -H "Authorization: Bearer $key" "$base/models"
curl -fsS -H "Authorization: Bearer $key" -H 'Content-Type: application/json' \
  -d '{"model":"my-gpt","messages":[{"role":"user","content":"Reply OK"}]}' \
  "$base/chat/completions"
unset key
```

能列出自定义模型名并收到模型回复 `OK`，说明**路线 A 已独立跑通**。

---

## 4. 路线 B 配置（可选）：配置 SSH 免密登录与反向隧道

### 4.1 生成专用 SSH 密钥（在本机执行）

生成的私钥留在本机，公钥（`.pub`）放到远端服务器：
- **Windows（PowerShell）**：生成到 `C:\Users\<你的用户名>\.ssh\litellm_bridge` 和 `C:\Users\<你的用户名>\.ssh\litellm_bridge.pub`
  ```powershell
  New-Item -Force -ItemType Directory "$HOME\.ssh" | Out-Null
  ssh-keygen -t ed25519 -f "$HOME\.ssh\litellm_bridge"
  Get-Content "$HOME\.ssh\litellm_bridge.pub"
  ```
- **macOS / Linux**：生成到 `/Users/<你的用户名>/.ssh/litellm_bridge`（Linux 为 `/home/<你的用户名>/.ssh/litellm_bridge`）
  ```sh
  mkdir -p ~/.ssh && chmod 700 ~/.ssh
  ssh-keygen -t ed25519 -f ~/.ssh/litellm_bridge
  cat ~/.ssh/litellm_bridge.pub
  ```

### 4.2 将公钥写入远端服务器

把上面输出的整行 `.pub` 公钥追加到远端账号的授权文件中：
- **远端为 Linux**：`/home/<远端用户名>/.ssh/authorized_keys`（若为 `root` 则是 `/root/.ssh/authorized_keys`），确保 `.ssh` 目录权限 `700`、`authorized_keys` 文件权限 `600`。
- **远端为 macOS**：`/Users/<远端用户名>/.ssh/authorized_keys`（权限同上 `700` / `600`）。
- **远端为 Windows**：普通账号路径为 `C:\Users\<远端用户名>\.ssh\authorized_keys`；如果远端登录的是管理员组账号，Windows OpenSSH 默认读取 `C:\ProgramData\ssh\administrators_authorized_keys`（需按微软文档仅保留管理员与 SYSTEM 读写权限）。[Windows 公钥管理文档](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement)

同时确认远端防火墙/云安全组放行了本地到远端 **SSH 端口（默认 TCP 22）**；远端 SSH 服务配置文件（Linux 位于 `/etc/ssh/sshd_config`，Windows 位于 `C:\ProgramData\ssh\sshd_config`）默认允许端口转发且 `GatewayPorts no`（保证转发端口仅限回环访问）。

### 4.3 编写本机 SSH 配置文件

编辑本机的 SSH 配置文件（无扩展名）：
- **Windows**：`C:\Users\<你的用户名>\.ssh\config`（执行 `notepad.exe "$HOME\.ssh\config"`）
- **macOS**：`/Users/<你的用户名>/.ssh/config`（执行 `nano ~/.ssh/config`）
- **Linux**：`/home/<你的用户名>/.ssh/config`（执行 `nano ~/.ssh/config`）

在文件里添加（将 `192.0.2.10`、`your-user`、端口改为你自己的远端服务器信息）：

```ini
Host llm-bridge
    HostName 192.0.2.10
    User your-user
    Port 22
    IdentityFile ~/.ssh/litellm_bridge
    IdentitiesOnly yes
    ServerAliveInterval 30
    ServerAliveCountMax 3
    ExitOnForwardFailure yes
```

macOS / Linux 保存后执行 `chmod 600 ~/.ssh/config`。运行 `ssh llm-bridge` 测试免密登录，首次连接核对主机指纹后输入 `exit` 退出，说明**路线 B 基础连通已跑通**。

---

## 5. 日常一键启动、开机自启与注意事项

前面第 2–4 章都是一次性环境搭建。为了以后不用每次重复输入一长串环境变量和启动参数，下面先准备一个仅自己可读的 `.env` 密钥文件和一键启动脚本；如果希望彻底省心，还可以顺手配置开机自动在后台运行。

### 5.1 准备本地 `.env` 文件与一键启动脚本（只需做一次）

#### 第一步：把密钥存进 `.env`

在 `litellm-proxy` 目录下新建 `.env` 文件，具体系统盘路径如下：
- **Windows**：`C:\Users\<你的用户名>\litellm-proxy\.env`（PowerShell 可运行 `notepad.exe "$HOME\litellm-proxy\.env"`，另存为时文件类型选“所有文件”）
- **macOS**：`/Users/<你的用户名>/litellm-proxy/.env`（终端运行 `nano ~/litellm-proxy/.env`）
- **Linux**：`/home/<你的用户名>/litellm-proxy/.env`（终端运行 `nano ~/litellm-proxy/.env`）

填入你的真实地址与密钥（**切勿提交到 Git 仓库或上传到公开网盘**）：

```ini
ANTHROPIC_API_BASE=你的Anthropic上游基础地址
OPENAI_API_BASE=你的OpenAI上游基础地址
ANTHROPIC_API_KEY=你的Anthropic上游APIKey
OPENAI_API_KEY=你的OpenAI上游APIKey
LITELLM_MASTER_KEY=你自定义的sk-开头代理口令
```

macOS / Linux 保存后顺手收紧文件权限，只允许当前用户读取：

```sh
chmod 600 ~/litellm-proxy/.env
```

#### 第二步：创建一键启动脚本

- **macOS / Linux**：新建 `/Users/<你的用户名>/litellm-proxy/start-litellm.sh`（Linux 为 `/home/<你的用户名>/litellm-proxy/start-litellm.sh`）：
  ```sh
  #!/usr/bin/env bash
  set -euo pipefail
  dir="$(cd "$(dirname "$0")" && pwd)"
  set -a
  source "$dir/.env"
  set +a
  exec "$dir/.venv/bin/litellm" --config "$dir/config.yaml" --host 127.0.0.1 --port 4000
  ```
  赋予执行权限：
  ```sh
  chmod +x ~/litellm-proxy/start-litellm.sh
  ```

- **Windows（PowerShell）**：新建 `C:\Users\<你的用户名>\litellm-proxy\start-litellm.ps1`（执行 `notepad.exe "$HOME\litellm-proxy\start-litellm.ps1"`）：
  ```powershell
  $ErrorActionPreference = 'Stop'
  $dir = Split-Path -Parent $MyInvocation.MyCommand.Path
  Get-Content "$dir\.env" | ForEach-Object {
      if ($_ -match '^\s*([^#=\s]+)\s*=\s*(.*)\s*$') {
          Set-Item -Path "Env:$($matches[1])" -Value $matches[2].Trim('"').Trim("'")
      }
  }
  & "$dir\.venv\Scripts\litellm.exe" --config "$dir\config.yaml" --host 127.0.0.1 --port 4000
  ```

#### 以后日常手动启动只需一行命令

- **macOS / Linux**：
  ```sh
  ~/litellm-proxy/start-litellm.sh
  ```
- **Windows（PowerShell）**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File "$HOME\litellm-proxy\start-litellm.ps1"
  ```

### 5.2 配置开机后台自启（可选，推荐）

如果你每天都要用本地 LiteLLM，直接设为登录系统后自动在后台启动，平时完全不用再开终端窗口：

#### macOS：使用 `LaunchAgent`

新建文件 `/Users/<你的用户名>/Library/LaunchAgents/com.local.litellm.plist`（**请将下面 3 处 `<你的用户名>` 替换成 `whoami` 输出的真实用户名**）：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.local.litellm</string>
    <key>ProgramArguments</key>
    <array>
        <string>/Users/<你的用户名>/litellm-proxy/start-litellm.sh</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>/Users/<你的用户名>/litellm-proxy/litellm.log</string>
    <key>StandardErrorPath</key>
    <string>/Users/<你的用户名>/litellm-proxy/litellm.err.log</string>
</dict>
</plist>
```

加载并立即生效（后续开机自动运行）：
```sh
launchctl load -w ~/Library/LaunchAgents/com.local.litellm.plist
```

日常停用或改完配置后重启：
```sh
launchctl unload ~/Library/LaunchAgents/com.local.litellm.plist
launchctl load -w ~/Library/LaunchAgents/com.local.litellm.plist
```

#### Windows：使用计划任务（登录自动后台启动）

在普通 PowerShell 中运行一次即可注册“登录时自动静默启动 `start-litellm.ps1`”（无黑框弹窗）：

```powershell
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$HOME\litellm-proxy\start-litellm.ps1`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
Register-ScheduledTask -TaskName 'LiteLLMProxy' -Action $action -Trigger $trigger -Force
Start-ScheduledTask -TaskName 'LiteLLMProxy'
```

日常查看、重启或卸载该自启任务：
```powershell
Get-ScheduledTask -TaskName 'LiteLLMProxy'
Stop-ScheduledTask -TaskName 'LiteLLMProxy'; Start-ScheduledTask -TaskName 'LiteLLMProxy'
Unregister-ScheduledTask -TaskName 'LiteLLMProxy' -Confirm:$false
```

#### Linux：使用用户级 `systemd`（可选）

新建 `/home/<你的用户名>/.config/systemd/user/litellm.service`（把 `<你的用户名>` 换成真实用户名），再执行 `systemctl --user enable --now litellm` 即可：

```ini
[Unit]
Description=Local LiteLLM Proxy
After=network-online.target

[Service]
ExecStart=/home/<你的用户名>/litellm-proxy/start-litellm.sh
Restart=on-failure

[Install]
WantedBy=default.target
```

### 5.3 按需开启 SSH 反向隧道与远端验收

如果只在本地电脑使用 AI Agent，到这里就可以直接在 Agent 配置里填 `http://127.0.0.1:4000/v1` 开始使用；**需要让远端服务器借道本地时**，再新开一个终端执行一行隧道命令（Windows / macOS / Linux 完全一致）：

```sh
ssh -NT -R 127.0.0.1:14000:127.0.0.1:4000 llm-bridge
```

- `-R 127.0.0.1:14000:127.0.0.1:4000`：把远端 `14000` 端口映射到本机 `4000` 端口。
- `-N` 表示只转发不打开远端命令行，`-T` 不分配交互终端；**连上后窗口保持空白安静即代表正常**。
- 如果常用该隧道，也可以在 `~/.ssh/config` 的 `Host llm-bridge` 下加一行 `RemoteForward 127.0.0.1:14000 127.0.0.1:4000`，以后只需执行更短的 `ssh -NT llm-bridge`（注意不要在配置文件和命令行同时重复写同一条转发规则）。

另开终端 `ssh llm-bridge` 登录远端，在远端测试访问 `127.0.0.1:14000`：

```sh
read -rsp 'Proxy master key: ' key; echo
base=http://127.0.0.1:14000/v1
curl -fsS -H "Authorization: Bearer $key" "$base/models"
curl -fsS -H "Authorization: Bearer $key" -H 'Content-Type: application/json' \
  -d '{"model":"my-gpt","messages":[{"role":"user","content":"Reply OK"}]}' \
  "$base/chat/completions"
unset key
```

验收通过后，在任意 AI Agent 的配置（如 `settings.json`）中填入：
- **Base URL**：本机填 `http://127.0.0.1:4000/v1`；远端服务器填 `http://127.0.0.1:14000/v1`
- **API Key**：你的 `LITELLM_MASTER_KEY`
- **Model**：你在 `config.yaml` 中自定义的别名（如 `my-gpt` / `my-claude`）

> 若使用场景正好相反（LiteLLM 跑在远端、调用程序跑在本机），只需把 `-R` 改为 `-L`：`ssh -NT -L 127.0.0.1:14000:127.0.0.1:4000 llm-bridge`，本机程序访问 `http://127.0.0.1:14000/v1`。

### 5.4 日常运行注意事项

1. **保护好 `.env` 文件**：`.env` 里存着明文上游 API Key，只放在本机用户目录下，切勿提交进 Git 仓库或同步到公开云盘。
2. **改完 `config.yaml` 或 `.env` 必须重启服务**：前台脚本运行的按 `Ctrl+C` 后重跑一次脚本；配置了开机自启的按 5.2 节对应的重启命令重载即可。
3. **电脑休眠或切网会断 SSH 隧道**：休眠醒来后如果远端连不上 `14000`，只需在隧道终端按 `Ctrl+C` 再重跑 `ssh -NT ...` 即可，LiteLLM 本身不受影响、不用重启。
4. **坚持只绑定 `127.0.0.1`**：切勿把 `--host` 改成 `0.0.0.0`，避免局域网或公网其他机器访问你的本地代理端口。
5. **远端 Docker 容器内注意网络隔离**：容器里的 `127.0.0.1` 指的是容器自己而不是宿主机，以上地址适用于直接跑在远端宿主机的程序。

---

## 6. 故障排查：先分清“链路不通”还是“上游报错”

### 重要前提：收到 `400`、`429`、`500/502/503` 不代表你的路由转发失效！

当你调用 `http://127.0.0.1:14000/v1`（或本机 `4000`）收到下面这些 HTTP 状态码和 JSON 报错时，**恰恰证明你的 SSH 反向隧道与本机 LiteLLM 路由转发已经完全通了**——请求已经顺利穿过远端 → SSH → 本机 LiteLLM 并送达了上游大模型服务商，只是上游拒绝了这次请求：

- **`HTTP 429 Too Many Requests`**：上游接口触发了速率限制（请求频率/Token 速率超限）、并发超限，或当前账号余额/配额不足。属于上游限流或额度问题，**不是隧道断了，也不是 LiteLLM 转发失效**，无需重配 SSH 或 LiteLLM。
- **`HTTP 400 Bad Request`**：上游拒绝了请求内容（例如客户端传了该模型不支持的参数、上下文超长、工具调用格式不兼容，或 `litellm_params.model` 写成了上游不存在的模型 ID）。属于请求参数或上游模型名问题，**路由本身是通的**。
- **`HTTP 500 / 502 / 503 / 504`**：上游模型服务商或中转网关自身临时故障或超时，稍后重试或切换另一条模型路由即可。

遇到上述状态码时，直接看本机 LiteLLM 的运行日志（前台窗口输出，或 macOS 自启日志 `/Users/<你的用户名>/litellm-proxy/litellm.err.log`）打印的上游原始错误详情来调整参数、模型 ID 或等待限流恢复即可，**不要误以为隧道坏了去重折腾 SSH**。

### 真正属于本地配置或隧道问题的排查对照

| 现象 | 属于哪条路线 | 优先检查步骤 |
| --- | --- | --- |
| 本机 `127.0.0.1:4000` 连接被拒（`Connection refused`） | 路线 A（LiteLLM） | 看 LiteLLM 启动输出或日志首条报错；核对配置文件路径是否误存成 `config.yaml.txt`、YAML 缩进是否正确、`.env` 变量是否漏填。Windows 可用 `Test-NetConnection 127.0.0.1 -Port 4000` 检查监听。 |
| 请求 `/models` 就返回 `401 Unauthorized` | 路线 A（代理鉴权） | 客户端填的 API Key 和 `.env` 中的 `LITELLM_MASTER_KEY` 不一致；先确保 `/models` 返回 `200`，再测对话。 |
| 本机 `4000` 正常，但远端连 `127.0.0.1:14000` 被拒 | 路线 B（SSH 隧道） | 确认本机 `ssh -NT ...` 隧道窗口仍在运行；检查电脑是否刚休眠/断网，重跑一次隧道命令。 |
| `ssh llm-bridge` 超时或提示 `Permission denied (publickey)` | 路线 B（SSH 连通） | 先测远端 SSH 端口可达性（Windows 用 `Test-NetConnection 远端IP -Port 22`），再用 `ssh -v llm-bridge` 核对用户名、本机私钥路径与远端 `authorized_keys` 路径及权限。 |
| SSH 登录成功，但带 `-R` 时报错退出 | 路线 B（端口转发） | 检查远端 `14000` 端口是否已被占用，或检查远端 `sshd_config` 是否禁用了 TCP 转发；若端口冲突，把 `14000` 换成 `14001` 并同步修改客户端 Base URL。 |
| `/models` 返回 `200`，但对话返回 `401` / `403` | 上游密钥问题 | 本地代理鉴权已通过，但 `.env` 中填写的**上游 API Key** 有误、已过期或无对应模型权限，核对 `.env` 里的上游密钥与 `api_base` 并重启 LiteLLM。 |

[返回文章列表](../../)

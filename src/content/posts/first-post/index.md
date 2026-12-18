---
title: 本机运行 LiteLLM（可选 SSH 反向隧道）：统一管理模型密钥、MCP 与跨机器代发
shortTitle: 用 LiteLLM 统一管理模型调用
description: 在本机用 LiteLLM 管理模型密钥、别名和 MCP，按需通过 SSH 为远端服务器代发请求。
published: 2026-12-11
author: Nemo
tags:
  - LiteLLM
  - SSH
featured: true
related:
  - local-ai-agent-api-guide
  - how-harness-works
category: tool
solves: 多个 Agent 共用本机 LiteLLM，统一管理上游密钥、模型别名和 MCP。
prerequisites:
  - Python 3.11+
  - 自备上游 API Key
  - macOS / Windows / Linux
  - 可选：OpenSSH（仅跨机器代发）
notFor: 只用官方客户端登录订阅账号的用户。
osAware: true
deepDive: [7]
---

### 这套工具能做什么？

LiteLLM 是一个运行在本机的大模型 API 代理。配合 SSH 反向隧道，它还可以为远端服务器代发请求。

- **统一管理 API Key**，上游密钥只保存在本机，各个 Agent 共用代理口令。
- **统一模型调用入口**，Claude Code、Codex、Cursor 等工具都能接入本机代理。
- **自定义模型别名**，更换模型版本或服务商时，只需修改一份配置。
- **统一管理 MCP 服务**，多个 Agent 共用同一套工具服务，减少重复配置和进程开销。
- **跨机器请求代发**，远端任务可以使用本机的网络出口，无需在服务器上保存上游密钥。

### 典型适用场景

- **仅本机使用（无需 SSH）**
- **远端服务器借道本地（按需叠加 SSH）**

## 1. 安装依赖

### 1.1 在本机安装 Python 和 LiteLLM

按本机系统选择一组命令。LiteLLM 安装在用户目录下的 `litellm-proxy/.venv` 虚拟环境中。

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

### 1.2 安装 OpenSSH（仅跨机器代发）

只在本机使用时，直接进入第 2 章。需要远端代发时，在本机运行 `ssh 用户名@服务器地址`，能登录也可以跳过本节。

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

## 2. 配置模型和密钥

### 2.1 创建 `config.yaml`

请将配置文件保存为 UTF-8 编码的 `config.yaml`，具体位置如下：
- **Windows**：`C:\Users\<你的用户名>\litellm-proxy\config.yaml`
  （PowerShell 可直接执行 `notepad.exe "$HOME\litellm-proxy\config.yaml"` 打开；若用“另存为”，文件类型务必选“所有文件”，防止自动变成 `config.yaml.txt`）
- **macOS**：`/Users/<你的用户名>/litellm-proxy/config.yaml`（可用 `nano ~/litellm-proxy/config.yaml` 编辑）
- **Linux**：`/home/<你的用户名>/litellm-proxy/config.yaml`（可用 `nano ~/litellm-proxy/config.yaml` 编辑）

### 2.2 设置模型别名

下面的模板配置了两个模型。只用一家服务时，保留对应的模型条目和环境变量，后续测试也只用该别名。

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

```

字段说明：
- `model_name`：你自定义的模型别名，填在各个 AI Agent 的设置里。
- `litellm_params.model`：上游服务实际识别的模型名称（协议前缀 + 模型 ID）。
- `api_base`：上游 API 的基础地址（例如中转网关地址，需保留原有 `/v1` 等路径；如果直连官方默认域名，这一行可以直接删掉）。末尾的 `/chat/completions` 或 `/messages` 会由 LiteLLM 自动补全。
- `master_key`：你自己设定的**本地代理口令**（建议用密码管理器生成 `sk-` 开头、至少 32 位随机字符），用来给 Agent 连接 LiteLLM 时鉴权，和上游真实 `api_key` 彻底分开。[LiteLLM YAML 配置文档](https://docs.litellm.ai/docs/proxy/configs)

### 2.3 在本机保存密钥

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

### 2.4 接入 MCP 服务（可选）

如果已有运行中的 MCP 服务，在 `config.yaml` 顶层添加以下配置，把示例地址换成服务的实际地址。

```yaml
mcp_servers:
  example_mcp:
    url: "http://127.0.0.1:8001/mcp"
```

这里的 `8001` 是 MCP 服务的端口。Agent 端还需单独配置 LiteLLM 的 MCP 入口，模型的 Base URL 只用于模型请求。

---

## 3. 启动 LiteLLM 并接入本机 Agent

### 3.1 创建启动脚本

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

### 3.2 启动本机代理

- **macOS / Linux**：
  ```sh
  ~/litellm-proxy/start-litellm.sh
  ```
- **Windows（PowerShell）**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File "$HOME\litellm-proxy\start-litellm.ps1"
  ```

### 3.3 测试模型列表和对话

保持启动窗口运行，另开一个本机终端。输入 `.env` 中的 `LITELLM_MASTER_KEY`，先检查模型列表，再发起对话。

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
printf 'Proxy master key: '; read -rs key; echo
base=http://127.0.0.1:4000/v1
curl -fsS -H "Authorization: Bearer $key" "$base/models"
curl -fsS -H "Authorization: Bearer $key" -H 'Content-Type: application/json' \
  -d '{"model":"my-gpt","messages":[{"role":"user","content":"Reply OK"}]}' \
  "$base/chat/completions"
unset key
```

模型列表应包含你配置的别名。收到模型回复后，就可以接入本机 Agent。

### 3.4 配置本机 Agent

下面以两个客户端直连本机 LiteLLM 为例。选择你使用的客户端，启动时输入第 2.3 节的代理口令。模型名要与 `config.yaml` 中的 `model_name` 一致。

如果已经用 Magpie 等工具管理客户端，先检查现有地址和模型名。例如 `127.0.0.1:3425` 可能是另一层代理的入口，`litellm/` 前缀也可能由它解析。保留这层代理时，在代理里检查上游配置，跳过下方直连设置。

#### Codex CLI

打开用户配置文件。

- **macOS**：`~/.codex/config.toml`
- **Linux**：`~/.codex/config.toml`
- **Windows**：`%USERPROFILE%\.codex\config.toml`

在文件末尾添加以下两段。如果已有同名配置段，直接更新其中的字段。

```toml
[model_providers.litellm]
name = "LiteLLM"
base_url = "http://127.0.0.1:4000/v1"
env_key = "LITELLM_PROXY_KEY"
wire_api = "responses"

[profiles.local-gpt]
model_provider = "litellm"
model = "my-gpt"
```

在终端运行下面的命令，输入代理口令后按回车。以后直接运行 `codex` 仍使用默认配置。

- **macOS**：
  ```sh
  printf 'LiteLLM master key: '
  read -rs key
  echo
  LITELLM_PROXY_KEY="$key" codex --profile local-gpt
  unset key
  ```
- **Linux**：
  ```sh
  printf 'LiteLLM master key: '
  read -rs key
  echo
  LITELLM_PROXY_KEY="$key" codex --profile local-gpt
  unset key
  ```
- **Windows**：
  ```powershell
  $secret = Read-Host 'LiteLLM master key' -AsSecureString
  $env:LITELLM_PROXY_KEY = [System.Net.NetworkCredential]::new('', $secret).Password
  codex --profile local-gpt
  ```

输入 `只回复 OK`，在 LiteLLM 日志中检查 `POST /v1/responses`。如果第 3.3 节对话成功，这里却报错，先确认 `my-gpt` 对应的路由支持 Responses API 和流式输出。第 3.3 节测试的是 Chat Completions。[Codex 自定义模型提供方配置](https://developers.openai.com/codex/config-advanced/)

#### Claude Code

打开用户配置文件。只想在一个项目中使用时，改用项目目录下的 `.claude/settings.local.json`。

- **macOS**：`~/.claude/settings.json`
- **Linux**：`~/.claude/settings.json`
- **Windows**：`%USERPROFILE%\.claude\settings.json`

文件不存在时可以新建。已有配置时，将下面两项合并到现有的 `env` 对象中。

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:4000",
    "ANTHROPIC_MODEL": "my-claude"
  }
}
```

Claude Code 会自动拼接 `/v1/messages`，所以地址只写到端口号。保存后，在终端运行下面的命令，输入代理口令后按回车。

- **macOS**：
  ```sh
  printf 'LiteLLM master key: '
  read -rs key
  echo
  ANTHROPIC_AUTH_TOKEN="$key" claude
  unset key
  ```
- **Linux**：
  ```sh
  printf 'LiteLLM master key: '
  read -rs key
  echo
  ANTHROPIC_AUTH_TOKEN="$key" claude
  unset key
  ```
- **Windows**：
  ```powershell
  $secret = Read-Host 'LiteLLM master key' -AsSecureString
  $env:ANTHROPIC_AUTH_TOKEN = [System.Net.NetworkCredential]::new('', $secret).Password
  claude
  ```

输入 `只回复 OK`，确认 LiteLLM 日志中出现 `POST /v1/messages` 并收到回复。如果提示凭据冲突，检查当前终端和 Claude Code 设置里是否还保留了上游的 `ANTHROPIC_API_KEY`。[Claude Code 网关配置](https://code.claude.com/docs/en/llm-gateway)

---

## 4. 通过 SSH 为远端服务器代发请求（可选）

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

macOS / Linux 保存后执行 `chmod 600 ~/.ssh/config`。在本机运行 `ssh llm-bridge`，首次连接时核对主机指纹。登录成功后输入 `exit` 回到本机。

### 4.4 建立反向隧道并测试

保持本机 LiteLLM 运行，在本机另开终端执行以下命令。

```sh
ssh -NT -R 127.0.0.1:14000:127.0.0.1:4000 llm-bridge
```

- `-R 127.0.0.1:14000:127.0.0.1:4000`：把远端 `14000` 端口映射到本机 `4000` 端口。
- `-N` 表示只转发不打开远端命令行，`-T` 不分配交互终端；**连上后窗口保持空白安静即代表正常**。
- 如果常用该隧道，也可以在 `~/.ssh/config` 的 `Host llm-bridge` 下加一行 `RemoteForward 127.0.0.1:14000 127.0.0.1:4000`，以后只需执行更短的 `ssh -NT llm-bridge`（注意不要在配置文件和命令行同时重复写同一条转发规则）。

另开终端 `ssh llm-bridge` 登录远端，在远端测试访问 `127.0.0.1:14000`：

```sh
printf 'Proxy master key: '; read -rs key; echo
base=http://127.0.0.1:14000/v1
curl -fsS -H "Authorization: Bearer $key" "$base/models"
curl -fsS -H "Authorization: Bearer $key" -H 'Content-Type: application/json' \
  -d '{"model":"my-gpt","messages":[{"role":"user","content":"Reply OK"}]}' \
  "$base/chat/completions"
unset key
```

远端收到回复后，在远端按第 3.4 节配置并启动 Agent。Codex 的 `base_url` 改为 `http://127.0.0.1:14000/v1`，Claude Code 的 `ANTHROPIC_BASE_URL` 改为 `http://127.0.0.1:14000`。只在可信的远端环境中使用代理主密钥。

> 若使用场景正好相反（LiteLLM 跑在远端、调用程序跑在本机），只需把 `-R` 改为 `-L`：`ssh -NT -L 127.0.0.1:14000:127.0.0.1:4000 llm-bridge`，本机程序访问 `http://127.0.0.1:14000/v1`。

---

## 5. 自动启动与日常维护

### 5.1 登录后自动启动 LiteLLM（可选）

先在启动窗口按 `Ctrl+C` 停止手动启动的代理，避免两个进程占用同一端口。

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

### 5.2 日常维护

1. **保护好 `.env` 文件**：`.env` 里存着明文上游 API Key，只放在本机用户目录下，切勿提交进 Git 仓库或同步到公开云盘。
2. **改完 `config.yaml` 或 `.env` 必须重启服务**：前台脚本运行的按 `Ctrl+C` 后重跑一次脚本；配置了开机自启的按 5.1 节对应的重启命令重载即可。
3. **电脑休眠或切网会断 SSH 隧道**：休眠醒来后如果远端连不上 `14000`，只需在隧道终端按 `Ctrl+C` 再重跑 `ssh -NT ...` 即可，LiteLLM 本身不受影响、不用重启。
4. **坚持只绑定 `127.0.0.1`**：切勿把 `--host` 改成 `0.0.0.0`，避免局域网或公网其他机器访问你的本地代理端口。
5. **远端 Docker 容器内注意网络隔离**：容器里的 `127.0.0.1` 指的是容器自己而不是宿主机，以上地址适用于直接跑在远端宿主机的程序。（如果你不知道docker是什么忽略掉这条就好）

---

## 6. 故障排查

先在本机测试 `4000`，再在远端测试 `14000`。如果两边都能列出模型，但对话失败，查看本机 LiteLLM 日志和响应正文，确认错误来自代理还是上游。

| 现象 | 检查位置 | 优先检查步骤 |
| --- | --- | --- |
| 本机 `127.0.0.1:4000` 连接被拒（`Connection refused` | LiteLLM | 看 LiteLLM 启动输出或日志首条报错；核对配置文件路径是否误存成 `config.yaml.txt`、YAML 缩进是否正确、`.env` 变量是否漏填。Windows 可用 `Test-NetConnection 127.0.0.1 -Port 4000` 检查监听。 |
| 请求 `/models` 就返回 `401 Unauthorized` | 代理鉴权 | 客户端填的 API Key 和 `.env` 中的 `LITELLM_MASTER_KEY` 不一致；先确保 `/models` 返回 `200`，再测对话。 |
| 本机 `4000` 正常，但远端连 `127.0.0.1:14000` 被拒 | SSH 隧道 | 确认本机 `ssh -NT ...` 隧道窗口仍在运行；检查电脑是否刚休眠/断网，重跑一次隧道命令。 |
| `ssh llm-bridge` 超时或提示 `Permission denied (publickey)` | SSH 连通 | 先测远端 SSH 端口可达性（Windows 用 `Test-NetConnection 远端IP -Port 22`），再用 `ssh -v llm-bridge` 核对用户名、本机私钥路径与远端 `authorized_keys` 路径及权限。 |
| SSH 登录成功，但带 `-R` 时报错退出 | 端口转发 | 检查远端 `14000` 端口是否已被占用，或检查远端 `sshd_config` 是否禁用了 TCP 转发；若端口冲突，把 `14000` 换成 `14001` 并同步修改客户端 Base URL。 |
| `/models` 返回 `200`，但对话返回 `401` / `403` | 上游密钥问题 | 本地代理鉴权已通过，但 `.env` 中填写的**上游 API Key** 有误、已过期或无对应模型权限，核对 `.env` 里的上游密钥与 `api_base` 并重启 LiteLLM。 |

| 对话返回 `400` | 请求内容 | 核对模型 ID、上下文长度和工具调用参数。 |
| 对话返回 `429` | 限流与配额 | 检查代理和上游的速率限制、并发数及剩余额度。 |
| 对话返回 `5xx` | 服务状态 | 查看代理日志中的超时或连接错误，再检查上游服务状态。 |

---

## 7. LiteLLM 与 SSH 如何转发请求

### 本机请求

Agent 请求 `127.0.0.1:4000/v1`。LiteLLM 根据模型别名选择上游地址和 API Key。只要别名不变，更换上游模型时就只需修改本机配置并重启代理。

### 远端请求

`127.0.0.1` 指向运行程序的那台机器。远端 Agent 访问的是服务器自己的 `14000` 端口，SSH 再把请求转到本机的 `4000` 端口。

![远端应用从 14000 经 SSH 隧道访问本地 4000 端口的 LiteLLM，再由代理请求上游](./workspace.png)

[返回文章列表](../../)

---
title: 在本机运行 LiteLLM，通过 SSH 反向隧道代发远端模型请求
description: 已有上游 API Key，希望把密钥留在本地电脑并由本机网络出口代发时，用 LiteLLM 配合 SSH 反向隧道让远端服务器安全调用模型。
published: 2026-12-11
author: Nemo
tags:
  - LiteLLM
  - SSH
  - Windows
featured: true
---

在日常开发或跑实验时，经常会遇到这样一种需求：你手里已经有了上游模型服务的 **API Key**，不想把明文密钥存到远端服务器（或者远端服务器网络受限，需要走本地电脑的网络出口代发请求），但运行任务的程序本身跑在远端主机上。

一个轻量且安全的做法是：**在本机运行 LiteLLM 代理保存上游 API Key，再由本机主动向远端服务器建立一条 SSH 反向隧道**。远端程序只需请求本机回环地址 `http://127.0.0.1:14000/v1`，流量会通过加密的 SSH 隧道回到本地电脑的 `127.0.0.1:4000`，由 LiteLLM 统一选路并向上游代发。

![远端应用从 14000 经 SSH 隧道访问本地 4000 端口的 LiteLLM，再由代理请求上游](./workspace.png)

## 1. 先准备好上游路由参数

本文以 **LiteLLM 1.110.2**（本机监听 `127.0.0.1:4000`）为例，演示如何把 **Anthropic 协议**与 **OpenAI 协议**两条常用 API 路由统一暴露为一个 OpenAI 兼容入口。提前准备好你要接入的模型所对应的 **API 基础地址（`api_base`）** 和 **上游 `api_key`**，以及目标远端主机的 SSH 地址、用户名与端口。

| 客户端传入的 `model`（可自定义别名） | `litellm_params.model` 示例 | 上游协议 |
| --- | --- | --- |
| `claude-sonnet` | `anthropic/claude-sonnet-4-5` | Anthropic Messages 兼容接口 |
| `gpt-4o` | `openai/gpt-4o` | OpenAI 兼容接口 |

如果你使用的是第三方中转网关或自建兼容端点，只需将 `litellm_params.model` 改为该网关实际支持的模型 ID，并原样保留对应 `api_base` 的路径和版本前缀（如 `/v1`）；客户端统一调用左侧自定义别名即可。

## 2. 在 Windows 安装独立的 Python 环境

以下步骤以 Windows 11 的 PowerShell 为例（macOS / Linux 用户也可按相同思路用 `python3 -m venv` 安装）。先安装 Python 3.11，完成后新开一个普通权限的 PowerShell 窗口：

```powershell
winget install --id Python.Python.3.11 --exact
```

在用户目录建立独立虚拟环境，并直接通过路径调用里面的可执行文件，可以省去激活脚本和执行策略设置：

```powershell
$dir = "$HOME\litellm-proxy"
New-Item -ItemType Directory -Force $dir | Out-Null
Set-Location $dir
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install "litellm[proxy]==1.110.2"
.\.venv\Scripts\python.exe -m pip show litellm
notepad.exe config.yaml
```

确认输出的版本为 `1.110.2`。在记事本中把下节的 YAML 保存为 UTF-8 编码的 `config.yaml`；若使用“另存为”，请将文件类型选为“所有文件”，避免记事本自动追加 `.txt` 后缀。[LiteLLM CLI 安装说明](https://docs.litellm.ai/docs/proxy/quick_start)

## 3. 编写 `config.yaml`

将下面的配置完整粘贴进 `config.yaml`。所有地址和密钥都通过环境变量注入，不把任何真实 API Key 写死在配置文件里，也无需额外部署数据库：

```yaml
model_list:
  - model_name: claude-sonnet
    litellm_params:
      model: anthropic/claude-sonnet-4-5
      api_base: os.environ/ANTHROPIC_API_BASE
      api_key: os.environ/ANTHROPIC_API_KEY
  - model_name: gpt-4o
    litellm_params:
      model: openai/gpt-4o
      api_base: os.environ/OPENAI_API_BASE
      api_key: os.environ/OPENAI_API_KEY

general_settings:
  master_key: os.environ/LITELLM_MASTER_KEY
```

- `api_base` 填写上游服务的基础地址（如果使用官方默认域名，也可直接省略该字段；使用自定义网关时保留原有 `/v1` 等前缀）。末尾的 `/chat/completions` 或 `/messages` 会由 LiteLLM 适配器自动拼接。
- `master_key` 用于远端程序访问你本机 LiteLLM 代理时的鉴权；各路由里的 `api_key` 仅留在本地供 LiteLLM 请求上游使用。[LiteLLM YAML 配置文档](https://docs.litellm.ai/docs/proxy/configs)

## 4. 启动代理，先在本机完成验证

先用密码管理器生成一个以 `sk-` 开头、后接至少 32 位随机字符的代理密钥作为 `LITELLM_MASTER_KEY`。回到虚拟环境所在的 PowerShell 窗口，按提示输入各参数（密钥输入默认隐藏，且环境变量仅在当前进程及其子进程中生效）：

```powershell
function Read-Key($prompt) {
    $secret = Read-Host $prompt -AsSecureString
    [System.Net.NetworkCredential]::new('', $secret).Password
}
$env:ANTHROPIC_API_BASE = Read-Host 'Anthropic 路由的 api_base'
$env:OPENAI_API_BASE = Read-Host 'OpenAI 路由的 api_base'
$env:ANTHROPIC_API_KEY = Read-Key 'Anthropic 上游 API Key'
$env:OPENAI_API_KEY = Read-Key 'OpenAI 上游 API Key'
$env:LITELLM_MASTER_KEY = Read-Key '自定义代理 master key'
Set-Location "$HOME\litellm-proxy"
.\.venv\Scripts\litellm.exe --config .\config.yaml --host 127.0.0.1 --port 4000
```

保持该窗口运行，**另开一个 PowerShell 窗口**执行本地验收：先拉取模型列表确认配置已加载，再向两条路由各发一次最小对话请求，确认上游地址、API Key 和模型 ID 都能正常返回：

```powershell
$base = 'http://127.0.0.1:4000/v1'
$secret = Read-Host '代理 master key' -AsSecureString
$headers = @{ Authorization = 'Bearer ' + [System.Net.NetworkCredential]::new('', $secret).Password }
(Invoke-RestMethod "$base/models" -Headers $headers).data.id
foreach ($model in 'gpt-4o', 'claude-sonnet') {
    $body = @{model=$model; messages=@(@{role='user'; content='Reply OK'})} | ConvertTo-Json -Depth 5
    $r = Invoke-RestMethod "$base/chat/completions" -Method Post -Headers $headers -ContentType 'application/json' -Body $body
    $r.choices[0].message.content
}
```

## 5. 确认远端服务器已启用 SSH 服务

在反向隧道方案中，**远端服务器运行 `sshd`，本地电脑作为 SSH 客户端主动连接过去**，因此本地电脑不需要公网 IP，只要能正常出站连到远端 SSH 端口即可。如果远端已经可以正常 SSH 登录，可直接跳到下一节；首次配置可按远端系统执行：

| 远端服务器系统 | 安装、启动与检查 |
| --- | --- |
| Ubuntu / Debian（systemd） | 运行 `sudo apt update`、`sudo apt install openssh-server`、`sudo systemctl enable --now ssh`，用 `systemctl status ssh` 检查。 |
| Fedora / RHEL 系（systemd） | 运行 `sudo dnf install openssh-server`、`sudo systemctl enable --now sshd`，用 `systemctl status sshd` 检查。 |
| macOS | 打开“系统设置 → 通用 → 共享 → 远程登录”，开启并限定允许访问的账号。 |
| Windows 10/11 或 Windows Server 2019+ | 在**管理员 PowerShell** 中运行下方命令（若提示重启，先重启再启动服务）。 |

```powershell
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Set-Service -Name sshd -StartupType Automatic
Start-Service sshd
Get-Service sshd
Get-NetFirewallRule -Name OpenSSH-Server-In-TCP
```

确保主机防火墙或云安全组已放行本地网络到远端 **SSH 端口**（通常为 TCP 22）的入站流量；两个模型代理端口（`4000` 和 `14000`）均只绑定 `127.0.0.1` 回环地址，**不要对外网暴露**。另外确认远端 `sshd_config` 允许端口转发（默认允许，且保持 `GatewayPorts no` 仅限回环访问）。[Windows OpenSSH](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse) · [Ubuntu OpenSSH](https://ubuntu.com/server/docs/how-to/security/openssh-server/) · [macOS 远程登录](https://support.apple.com/guide/mac-help/allow-a-remote-computer-to-access-your-mac-mchlp1066/mac)

## 6. 在本机配置 SSH 密钥与连接别名

按你本地电脑的操作系统准备 OpenSSH 客户端与 `~/.ssh/config`：

| 本机系统 | 客户端检查与配置文件 |
| --- | --- |
| Windows PowerShell | 运行 `ssh -V`。若未安装，在管理员 PowerShell 运行 `Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0`。回到普通窗口运行 `New-Item -Force -ItemType Directory "$HOME\.ssh"`，再用 `notepad "$HOME\.ssh\config"` 编辑无扩展名的 `config`。 |
| macOS Terminal | 系统自带 `ssh`。运行 `mkdir -p ~/.ssh && chmod 700 ~/.ssh`，用 `nano ~/.ssh/config` 编辑。 |
| Linux 终端 | Debian/Ubuntu 用 `sudo apt install openssh-client`；Fedora/RHEL 用 `sudo dnf install openssh-clients`。运行 `mkdir -p ~/.ssh && chmod 700 ~/.ssh`，用 `nano ~/.ssh/config` 编辑。 |

在普通终端生成一对专用 SSH 密钥（Windows 用第一条，macOS/Linux 用第二条，建议设置私钥口令）：

```powershell
ssh-keygen -t ed25519 -f "$HOME/.ssh/litellm_bridge"
```

```sh
ssh-keygen -t ed25519 -f ~/.ssh/litellm_bridge
```

将生成的 `litellm_bridge.pub` **公钥**内容整行追加到远端账号的授权文件中（私钥始终留在本机）：
- **Linux / macOS 远端**：写入 `~/.ssh/authorized_keys`，确保 `~/.ssh` 权限为 `700`、`authorized_keys` 权限为 `600`。
- **Windows 远端**：普通账户写入 `%USERPROFILE%\.ssh\authorized_keys`；管理员组账户默认读取 `%ProgramData%\ssh\administrators_authorized_keys` 并需按文档设置 ACL。[Windows 公钥管理](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement)

随后在本地 `~/.ssh/config` 的通配段 `Host *` 之前添加连接别名（将 `192.0.2.10`、`your-user` 与端口替换为你的实际服务器信息）：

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

macOS / Linux 保存后执行 `chmod 600 ~/.ssh/config`。运行 `ssh llm-bridge` 验证免密登录并核对首次主机指纹，确认连通后输入 `exit` 退出。

## 7. 建立反向隧道，在远端测试调用

保持本机 LiteLLM 窗口运行，在本机另开一个终端启动反向端口转发（Windows / macOS / Linux 命令一致）：

```sh
ssh -NT -R 127.0.0.1:14000:127.0.0.1:4000 llm-bridge
```

`-R` 左侧的 `127.0.0.1:14000` 是远端服务器监听的回环端口，右侧的 `127.0.0.1:4000` 是本机 LiteLLM 的监听地址；`-N` 表示仅转发不执行远端命令，`-T` 关闭伪终端，正常连接后窗口会安静挂起。若经常使用，也可把 `RemoteForward 127.0.0.1:14000 127.0.0.1:4000` 写入该 `Host` 段中，之后直接 `ssh -NT llm-bridge` 即可（不要同时在配置文件和命令行重复指定同一条转发规则）。[OpenSSH 转发参数](https://man.openbsd.org/ssh)

再新开一个终端，用 `ssh llm-bridge` 登录到远端服务器。在远端 Linux / macOS 的 **Bash** 中运行验收命令：

```bash
read -rsp 'Proxy master key: ' key; echo
base=http://127.0.0.1:14000/v1
curl -fsS -H "Authorization: Bearer $key" "$base/models"
curl -fsS -H "Authorization: Bearer $key" -H 'Content-Type: application/json' \
  -d '{"model":"gpt-4o","messages":[{"role":"user","content":"Reply OK"}]}' \
  "$base/chat/completions"
unset key
```

若远端是 Windows，直接复用第 4 节的 PowerShell 验收脚本，仅把第一行改为 `$base = 'http://127.0.0.1:14000/v1'`。验收通过后，远端程序配置 **Base URL** 为 `http://127.0.0.1:14000/v1`、**API Key** 为你设定的 `master_key`、**model** 为第 1 节定义的别名即可工作（注意 Docker 容器内的 `127.0.0.1` 指向容器自身，上述配置适用于直接跑在远端宿主机的程序）。

**若部署方向相反**（LiteLLM 跑在远端服务器、调用程序跑在本机），只需改用本地转发 `-L`：`ssh -NT -L 127.0.0.1:14000:127.0.0.1:4000 llm-bridge`，本机应用访问 `http://127.0.0.1:14000/v1` 即可。

## 常见故障排查

| 现象 | 优先检查 |
| --- | --- |
| 本机 `4000` 端口连接失败 | 查看 LiteLLM 窗口的首条报错，核对虚拟环境路径、`config.yaml` 文件名和环境变量。Windows 可用 `Test-NetConnection 127.0.0.1 -Port 4000` 检查监听。 |
| `/models` 正常，聊天请求失败 | 确认失败的是哪条模型别名，逐项检查该路由的 `model`、`api_base` 与上游 `api_key`。返回 `401` 时先核对代理 `master_key`，通过后再排查上游鉴权。 |
| SSH 超时或公钥被拒 | 用 `Test-NetConnection 远端主机 -Port 22` 检查网络连通，再用 `ssh -v llm-bridge` 核对用户名、私钥路径及远端 `authorized_keys` 权限。 |
| SSH 登录成功但转发报错 | 检查远端 `14000` 端口是否已被占用，以及 `sshd_config` 是否允许端口转发；若改用 `14001`，同步修改隧道命令与远端 Base URL。 |
| 挂机一段时间后请求断开 | 检查本机是否进入休眠或网络切换。断线后重新运行隧道命令即可恢复；若 LiteLLM 窗口已关闭，重新注入环境变量并启动。 |

停止服务时，先在隧道终端按 `Ctrl+C`，再按需关闭 LiteLLM 窗口。修改 `config.yaml` 后重启 LiteLLM，依次复测本机 `4000` 和远端 `14000` 即可。

[返回文章列表](../../)

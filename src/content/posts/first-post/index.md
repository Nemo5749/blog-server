---
title: 在 Windows 上运行 LiteLLM，让远端程序通过 SSH 调用
description: 迁移两条非 Vertex AI 模型路由，在 Windows 本机验证代理，再把远端回环端口转发到它。
published: 2026-12-11
author: 小组维护者
tags:
  - LiteLLM
  - SSH
  - Windows
featured: true
---

这套配置让同事在 Windows 上保管上游网关凭据，远端程序只访问本机地址。假设程序直接运行在远端主机上，它请求的是 `http://127.0.0.1:14000/v1`。Windows 主动建立 SSH 连接，连接内的请求回到 Windows 的 `127.0.0.1:4000`，由 LiteLLM 选路并请求上游。

![远端应用从 14000 经 SSH 隧道访问 Windows 上 4000 端口的 LiteLLM，再由代理请求上游](./workspace.png)

## 1. 先交接两个模型和两套上游参数

现有服务使用 LiteLLM **1.110.2**，监听端口 **4000**。迁移五条路由中的两条，客户端继续使用原来的模型别名。请从服务维护者处分别领取两条路由的 **API 基础地址、上游 key**，另行领取 SSH 主机地址、用户名、端口和主机密钥指纹。两条路由可以指向自定义网关，迁移时原样保留每个 `api_base` 的路径和版本前缀。

| 客户端传入的 model | 对应的 litellm_params.model | 上游接口 |
| --- | --- | --- |
| claude-opus-5-5 | anthropic/claude-opus-5-5 | Anthropic Messages 兼容接口 |
| gpt-5.6-sol | openai/gpt-5.6-sol | OpenAI 兼容接口 |

这些名称对应现有网关的路由。若更换网关，先向新网关确认实际模型 ID，再改下文的 `litellm_params.model`；保留 `model_name` 可以让旧客户端继续工作。

## 2. 在 Windows 安装独立环境

在 Windows 11 的 PowerShell 中安装 Python。安装完成后新开一个普通权限的 PowerShell 窗口。

```powershell
winget install --id Python.Python.3.11 --exact
```

在用户目录建立独立环境，直接调用其中的可执行文件，可以省去激活脚本和执行策略设置。

```powershell
$dir = "$HOME\litellm-proxy"
New-Item -ItemType Directory -Force $dir | Out-Null
Set-Location $dir
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install "litellm[proxy]==1.110.2"
.\.venv\Scripts\python.exe -m pip show litellm
notepad.exe config.yaml
```

确认显示的版本为 `1.110.2`。在记事本中将下节内容保存为 UTF-8 的 `config.yaml`；若使用“另存为”，文件类型选“所有文件”，防止自动追加 `.txt`。[LiteLLM CLI 安装说明](https://docs.litellm.ai/docs/proxy/quick_start)

## 3. 把 config.yaml 改成两条路由

新文件可直接复制下面的完整内容。若从旧文件迁移，先另存副本，再将三个 `model: vertex_ai/...` 所在的列表项整段移除，连同各自的 `vertex_project` 和 `vertex_location` 一起删除。此配置使用两个网关的 API key，无需 Google 服务账号、ADC 或数据库。

```yaml
model_list:
  - model_name: claude-opus-5-5
    litellm_params:
      model: anthropic/claude-opus-5-5
      api_base: os.environ/ANTHROPIC_API_BASE
      api_key: os.environ/ANTHROPIC_API_KEY
  - model_name: gpt-5.6-sol
    litellm_params:
      model: openai/gpt-5.6-sol
      api_base: os.environ/OPENAI_API_BASE
      api_key: os.environ/OPENAI_API_KEY

general_settings:
  master_key: os.environ/LITELLM_MASTER_KEY
```

`api_base` 应填原配置中的基础地址，保留原有的 `/v1` 等路径。完整请求地址末尾的 `/chat/completions` 或 `/messages` 由适配器添加。`master_key` 用于客户端向 LiteLLM 鉴权，两条 `api_key` 用于 LiteLLM 向各自的上游鉴权。[LiteLLM YAML 配置文档](https://docs.litellm.ai/docs/proxy/configs)

## 4. 启动代理，先在 Windows 上跑通

用密码管理器生成并保存一个以 `sk-` 开头、后接至少 32 个随机字符的代理密钥，仅交给受信任的调用方。回到创建虚拟环境的 PowerShell，按提示输入地址和密钥。密钥输入隐藏，变量只保留在当前进程及其子进程中。

```powershell
function Read-Key($prompt) {
    $secret = Read-Host $prompt -AsSecureString
    [System.Net.NetworkCredential]::new('', $secret).Password
}
$env:ANTHROPIC_API_BASE = Read-Host 'Anthropic 路由的原始 api_base'
$env:OPENAI_API_BASE = Read-Host 'OpenAI 路由的原始 api_base'
$env:ANTHROPIC_API_KEY = Read-Key 'Anthropic 上游 key'
$env:OPENAI_API_KEY = Read-Key 'OpenAI 上游 key'
$env:LITELLM_MASTER_KEY = Read-Key '代理 master key'
Set-Location "$HOME\litellm-proxy"
.\.venv\Scripts\litellm.exe --config .\config.yaml --host 127.0.0.1 --port 4000
```

保持窗口运行。**另开 PowerShell**，用下面的验收命令先查列表，再向两条路由各发一次短请求。这两次请求会使用上游配额。列表验证配置已加载，收到两次实际回复才能确认两套上游地址、凭据和模型 ID 均可用。

```powershell
$base = 'http://127.0.0.1:4000/v1'
$secret = Read-Host '代理 master key' -AsSecureString
$headers = @{ Authorization = 'Bearer ' + [System.Net.NetworkCredential]::new('', $secret).Password }
(Invoke-RestMethod "$base/models" -Headers $headers).data.id
foreach ($model in 'gpt-5.6-sol', 'claude-opus-5-5') {
    $body = @{model=$model; messages=@(@{role='user'; content='Reply OK'})} | ConvertTo-Json -Depth 5
    $r = Invoke-RestMethod "$base/chat/completions" -Method Post -Headers $headers -ContentType 'application/json' -Body $body
    $r.choices[0].message.content
}
```

## 5. 在接受 SSH 登录的机器上启用服务

本例中是**远端主机运行 sshd，Windows 运行 ssh 客户端**。Windows 只需能够出站访问远端 SSH 端口。如果远端已有可用的 SSH 登录，直接进入下一节。首次安装时，在远端主机的管理控制台选择对应做法。

| 接受连接的系统 | 安装、启动和检查 |
| --- | --- |
| Ubuntu / Debian（systemd） | 运行 `sudo apt update`、`sudo apt install openssh-server`、`sudo systemctl enable --now ssh`，用 `systemctl status ssh` 检查。 |
| Fedora / RHEL 系（systemd） | 运行 `sudo dnf install openssh-server`、`sudo systemctl enable --now sshd`，用 `systemctl status sshd` 检查。 |
| macOS | 打开“系统设置 → 通用 → 共享 → 远程登录”，开启并将允许访问的用户限定为目标账号。面板会显示登录地址。 |
| Windows 10/11 或 Windows Server 2019+ | 在**管理员 PowerShell** 中运行下方命令。若安装提示需要重启，先重启再启动服务。 |

```powershell
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Set-Service -Name sshd -StartupType Automatic
Start-Service sshd
Get-Service sshd
Get-NetFirewallRule -Name OpenSSH-Server-In-TCP
```

检查主机防火墙与云安全组，放行来自同事出口 IP 或 VPN 网段到 **SSH 端口**（通常 TCP 22）的连接。两个 API 端口只需回环访问。让管理员确认该账号获准远程 TCP 转发，且远端监听保持在回环地址（OpenSSH 默认 `GatewayPorts no`）。若团队禁用了转发，请向管理员申请该账号和端口的授权。[Windows OpenSSH](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse) · [Ubuntu OpenSSH](https://ubuntu.com/server/docs/how-to/security/openssh-server/) · [macOS 远程登录](https://support.apple.com/guide/mac-help/allow-a-remote-computer-to-access-your-mac-mchlp1066/mac)

## 6. 在发起连接的电脑上新增 SSH 连接

下面按客户端系统选择一行。本文主流程在运行 LiteLLM 的 Windows 电脑上操作。macOS、Linux 的命令可供在这些系统上运行同样服务的同事使用。

| 发起端 | 客户端与配置文件 |
| --- | --- |
| Windows PowerShell | 运行 `ssh -V`。若缺失，在管理员 PowerShell 运行 `Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0`。回到普通窗口，运行 `New-Item -Force -ItemType Directory "$HOME\.ssh"`，用 `notepad "$HOME\.ssh\config"` 编辑无扩展名的 config。 |
| macOS Terminal | 系统自带 `ssh`。运行 `mkdir -p ~/.ssh && chmod 700 ~/.ssh`，用 `nano ~/.ssh/config` 编辑。 |
| Linux 终端 | Debian/Ubuntu 可用 `sudo apt install openssh-client`；Fedora/RHEL 可用 `sudo dnf install openssh-clients`。运行 `mkdir -p ~/.ssh && chmod 700 ~/.ssh`，用 `nano ~/.ssh/config` 编辑。 |

在普通用户终端生成专用密钥。Windows 使用第一行，macOS/Linux 使用第二行；设置私钥口令。若该文件已存在，复用获准密钥或换名，保留原文件。

```powershell
ssh-keygen -t ed25519 -f "$HOME/.ssh/litellm_bridge"
```

```sh
ssh-keygen -t ed25519 -f ~/.ssh/litellm_bridge
```

将 `litellm_bridge.pub` **公钥**交给远端管理员。Linux/macOS 远端将其作为一整行追加到目标用户的 `~/.ssh/authorized_keys`，目录权限 700，文件权限 600，均归该用户。Windows 远端使用普通用户的 `%USERPROFILE%\.ssh\authorized_keys`；管理员组账户在默认配置下使用 `%ProgramData%\ssh\administrators_authorized_keys`，需按微软文档设置 ACL。私钥留在发起端。[Windows 公钥管理](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement)

三种系统的客户端配置语法相同。在已有 `config` 的通配段 `Host *` 之前加入以下段落。将示例保留地址 `192.0.2.10`、用户名和端口改为管理员给你的值。

```sshconfig
Host team-bridge
    HostName 192.0.2.10
    User teamuser
    Port 22
    IdentityFile ~/.ssh/litellm_bridge
    IdentitiesOnly yes
    ServerAliveInterval 30
    ServerAliveCountMax 3
    ExitOnForwardFailure yes
```

macOS/Linux 保存后执行 `chmod 600 ~/.ssh/config`。在任一客户端运行 `ssh team-bridge` 测试登录，首次连接时与管理员通过独立渠道核对指纹。登录后运行 `exit` 回到发起端。

## 7. 开隧道，在远端发出请求

**在 Windows 电脑上另开终端**，保持 LiteLLM 窗口运行。三种客户端启动隧道的命令相同：

```sh
ssh -NT -R 127.0.0.1:14000:127.0.0.1:4000 team-bridge
```

`-R` 左边的 `127.0.0.1:14000` 属于远端主机，右边的 `127.0.0.1:4000` 属于发起 SSH 的电脑。`-N` 只做转发，`-T` 关闭伪终端，成功时窗口通常保持安静。需要长期复用时，可把 `RemoteForward 127.0.0.1:14000 127.0.0.1:4000` 写入专用 Host 别名下，此后用 `ssh -NT 别名` 启动，同一连接只指定一次转发规则。[OpenSSH 转发参数](https://man.openbsd.org/ssh)

另开终端，用 `ssh team-bridge` 登录到远端。在远端 Linux/macOS 的 **Bash** 中执行以下验收。它应返回模型列表和一条模型回复：

```bash
read -rsp 'Proxy master key: ' key; echo
base=http://127.0.0.1:14000/v1
curl -fsS -H "Authorization: Bearer $key" "$base/models"
curl -fsS -H "Authorization: Bearer $key" -H 'Content-Type: application/json' \
  -d '{"model":"gpt-5.6-sol","messages":[{"role":"user","content":"Reply OK"}]}' \
  "$base/chat/completions"
unset key
```

远端若是 Windows，在远端 PowerShell 复用第 4 节的验收命令，把第一行改为 `$base = 'http://127.0.0.1:14000/v1'`。验收通过后，远端应用的 **Base URL** 填这个地址，**API key** 填代理密钥，**model** 填第 1 节的别名。容器内的回环地址属于容器自己，以上配置适用于直接在宿主机运行的应用。

**若部署方向相反**，即 LiteLLM 在远端、应用在同事电脑，则在同事电脑执行 `ssh -NT -L 127.0.0.1:14000:127.0.0.1:4000 team-bridge`，应用改为访问同事电脑的 14000 端口。

## 故障定位与重启

| 现象 | 优先检查 |
| --- | --- |
| Windows 的 4000 连接失败 | 查看 LiteLLM 窗口的首个错误，确认虚拟环境、YAML 文件名和五个环境变量。用 `Test-NetConnection 127.0.0.1 -Port 4000` 检查监听。 |
| 能列模型，聊天失败 | 查看失败的是哪个别名。逐项核对该路由的 model、api_base 和上游 key。代理返回 401 时先用代理密钥重试列模型；只有聊天失败时再查上游认证。 |
| SSH 登录超时或公钥被拒 | 在 Windows 执行 `Test-NetConnection 远端主机 -Port 22`（换成实际地址和端口）。端口可达后用 `ssh -v team-bridge` 检查用户名、私钥选择和远端公钥位置。 |
| 登录成功，转发启动失败 | 确认远端 14000 是否被占用、账号是否允许远程转发。若改用 14001，同时更新隧道命令和远端应用地址。 |
| 一段时间后请求失败 | 检查电脑休眠、网络和两个前台窗口。保活用于发现断线；网络恢复后重新运行 SSH 命令。若 LiteLLM 窗口已关闭，需重新输入环境变量并启动。 |

停止时先在隧道窗口按 Ctrl+C，再按需停止 LiteLLM。修改 YAML 后，在原 PowerShell 窗口重启 LiteLLM，再依次复测 Windows 的 4000 和远端的 14000。

[返回文章列表](../../)

"""Read-only GCP server runtime status and public domain/HTTPS verification."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any

from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    now_iso,
    redact_text,
    run_cmd,
)

_REMOTE_READONLY_SCRIPT = r"""
set -u
echo "===MEMORY==="
free -m 2>/dev/null || true
echo "===DISK==="
df -h / 2>/dev/null || true
echo "===CONTAINERS==="
docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}' 2>/dev/null || true
echo "===STATS==="
CADDY_ID=$(docker ps --filter "ancestor=caddy:alpine" -q 2>/dev/null | head -n 1)
if [ -z "$CADDY_ID" ]; then
  CADDY_ID=$(docker ps --filter "name=blog" -q 2>/dev/null | head -n 1)
fi
if [ -n "$CADDY_ID" ]; then
  docker stats --no-stream --format '{{.Name}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.CPUPerc}}' "$CADDY_ID" 2>/dev/null || true
fi
""".strip()

_VERIFY_LINE_RE = re.compile(r"^\[(PASS|WARN|FAIL)\]\s+(.+)$")


def _parse_remote_sections(stdout: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for raw in stdout.splitlines():
        line = redact_text(raw.strip())
        if line.startswith("===") and line.endswith("==="):
            current = line.strip("=")
            sections[current] = []
        elif current is not None and line:
            sections[current].append(line)
    return sections


def server_status(
    *,
    host: str | None = None,
    user: str | None = None,
    port: int | None = None,
    authorized: bool = False,
    timeout: float = 20.0,
) -> CommandResult:
    """Read GCP VM memory, disk, swap, and Caddy container state over SSH (strictly read-only)."""
    if not authorized:
        return CommandResult(
            ok=False,
            summary="读取远程 GCP 运行态需用户显式授权（请附加 `--authorized`）。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "authorization", "status": "failed"}],
            errors=[
                {
                    "check": "authorization",
                    "message": "未提供 `--authorized`，已阻止发起远程 SSH 连接。",
                    "next_step": "仅在获得用户授权后，传入 `--authorized` 与目标主机参数执行只读查询。",
                }
            ],
        )

    if shutil.which("ssh") is None:
        return CommandResult(
            ok=False,
            summary="未找到 `ssh` 命令，无法查询远程服务器状态。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "ssh_cli", "message": "缺少 ssh 客户端。"}],
        )

    eff_host = (host or os.environ.get("GCP_SSH_HOST", "")).strip()
    eff_user = (user or os.environ.get("GCP_SSH_USER", "")).strip()
    eff_port = port if port is not None else int(os.environ.get("GCP_SSH_PORT", "22") or "22")

    if not eff_host or not eff_user:
        return CommandResult(
            ok=False,
            summary="缺少远程主机或用户名（请通过 `--host`/`--user` 或环境变量 `GCP_SSH_HOST`/`GCP_SSH_USER` 提供）。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "ssh_target", "message": "缺少 SSH 目标主机或用户。"}],
        )

    sampled_at = now_iso()
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "-p",
        str(eff_port),
        "--",
        f"{eff_user}@{eff_host}",
        _REMOTE_READONLY_SCRIPT,
    ]
    res = run_cmd(cmd, timeout=timeout)
    if not res.ok:
        detail = redact_text((res.stderr or res.error or "").strip())
        first_line = detail.splitlines()[-1] if detail else f"SSH 退出码 {res.returncode}"
        return CommandResult(
            ok=False,
            summary=f"远程服务器状态查询失败：{first_line}",
            exit_code=EXIT_FAIL,
            checks=[{"name": "ssh_query", "status": "failed"}],
            errors=[
                {
                    "check": "ssh_query",
                    "message": first_line,
                    "next_step": "确认 SSH 密钥与防火墙访问权限（不会打印 SSH 配置或凭据）。",
                }
            ],
        )

    sections = _parse_remote_sections(res.stdout)
    mem_lines = sections.get("MEMORY", [])
    disk_lines = sections.get("DISK", [])
    containers = sections.get("CONTAINERS", [])
    stats_lines = sections.get("STATS", [])

    ram_line = next((line for line in mem_lines if line.lower().startswith("mem:")), "")
    swap_line = next((line for line in mem_lines if line.lower().startswith("swap:")), "")
    root_disk = disk_lines[1] if len(disk_lines) >= 2 else (disk_lines[0] if disk_lines else "")

    caddy_stats = stats_lines[0] if stats_lines else "未检测到运行中的 Caddy 容器"
    sampling_note = (
        f"单次远程采样（{sampled_at}），区分 Caddy 常驻目标 50 MB 与容器上限 256 MiB；"
        "单次结果不能代表长期运行状态。"
    )
    summary = f"GCP 运行态采样完成（{sampled_at}）：容器 {len(containers)} 个；Caddy：{caddy_stats}"
    return CommandResult(
        ok=True,
        summary=summary,
        exit_code=EXIT_OK,
        checks=[
            {"name": "ssh_query", "status": "passed", "sampled_at": sampled_at},
            {
                "name": "caddy_container",
                "status": "passed" if stats_lines else "failed",
                "count": len(containers),
            },
        ],
        data={
            "sampled_at": sampled_at,
            "memory": {"ram": ram_line or "未知", "swap": swap_line or "未知"},
            "disk_root": root_disk or "未知",
            "containers": containers,
            "caddy_stats": caddy_stats,
            "sampling_note": sampling_note,
        },
    )


def server_verify(
    repo_root: Path,
    domain: str,
    *,
    expected_ip: str | None = None,
    timeout: float = 60.0,
) -> CommandResult:
    """Reuse scripts/verify-domain.sh to verify DNS A record, 80/443, HTTPS cert, and redirect."""
    script = repo_root / "scripts" / "verify-domain.sh"
    if not script.is_file():
        return CommandResult(
            ok=False,
            summary="缺少 scripts/verify-domain.sh 脚本。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "script", "message": f"未找到：{script}"}],
        )

    cmd = ["bash", str(script), domain.strip()]
    if expected_ip:
        cmd.append(expected_ip.strip())

    res = run_cmd(cmd, cwd=repo_root, timeout=timeout)
    combined = redact_text("\n".join(p for p in (res.stdout, res.stderr) if p))

    checks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    warnings: list[str] = []

    for line in combined.splitlines():
        m = _VERIFY_LINE_RE.match(line.strip())
        if not m:
            continue
        level, msg = m.group(1), m.group(2)
        if level == "PASS":
            checks.append({"name": "domain_check", "status": "passed", "detail": msg})
        elif level == "WARN":
            warnings.append(msg)
            checks.append({"name": "domain_check", "status": "skipped", "reason": msg})
        elif level == "FAIL":
            checks.append({"name": "domain_check", "status": "failed", "detail": msg})
            errors.append({"check": "domain_verify", "message": msg})

    if not res.ok and not errors:
        detail = (
            combined.strip().splitlines()[-1]
            if combined.strip()
            else (res.error or f"退出码 {res.returncode}")
        )
        errors.append({"check": "domain_verify", "message": detail})

    exit_code = EXIT_OK if res.ok else (EXIT_USAGE_OR_PREREQ if res.returncode == 2 else EXIT_FAIL)
    summary = (
        f"公网域名验收通过：https://{domain}/（通过 {sum(1 for c in checks if c['status'] == 'passed')} 项）"
        if res.ok
        else f"公网域名验收未通过：{domain}（发现 {len(errors)} 项失败）"
    )
    return CommandResult(
        ok=res.ok,
        summary=summary,
        exit_code=exit_code,
        checks=checks,
        errors=errors,
        data={"domain": domain, "expected_ip": expected_ip, "warnings": warnings},
    )


def format_server_text(result: CommandResult, *, action: str, verbose: bool = False) -> str:
    lines = [result.summary]
    data = result.data
    if action == "status" and result.ok and data:
        mem = data.get("memory", {})
        lines.append(f"  内存：{mem.get('ram', '未知')} | Swap：{mem.get('swap', '未知')}")
        lines.append(f"  根磁盘：{data.get('disk_root', '未知')}")
        lines.append(f"  Caddy：{data.get('caddy_stats', '未知')}")
        lines.append(f"  说明：{data.get('sampling_note', '')}")
        if verbose and data.get("containers"):
            lines.append("  运行容器：")
            for c in data["containers"]:
                lines.append(f"    - {c}")
    elif action == "verify" and verbose and result.checks:
        for chk in result.checks:
            lines.append(f"  - [{chk['status']}] {chk.get('detail') or chk.get('reason') or ''}")
    if result.errors:
        lines.append("  失败详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")
    return "\n".join(lines)

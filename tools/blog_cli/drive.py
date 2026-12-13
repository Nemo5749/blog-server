"""Google Drive offline sync and backup wrappers reusing scripts/sync-gdrive.sh."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    redact_text,
    run_cmd,
    tail_lines,
)


def run_drive_transfer(
    repo_root: Path,
    *,
    mode: str,
    dry_run: bool = True,
    execute: bool = False,
    remote: str | None = None,
    local_dir: str | None = None,
    timeout: float = 180.0,
) -> CommandResult:
    """Wrap scripts/sync-gdrive.sh (assets|backup); always defaults to --dry-run."""
    if mode not in {"assets", "backup"}:
        return CommandResult(
            ok=False,
            summary=f"无效 Drive 模式：`{mode}`（仅支持 assets 或 backup）。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": f"无效模式：{mode}"}],
        )

    if execute and not dry_run:
        effective_dry_run = False
    elif execute and dry_run:
        return CommandResult(
            ok=False,
            summary="参数冲突：不能同时指定 `--dry-run` 与 `--execute`。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": "--dry-run 与 --execute 互斥。"}],
        )
    else:
        effective_dry_run = True

    script = repo_root / "scripts" / "sync-gdrive.sh"
    if not script.is_file():
        return CommandResult(
            ok=False,
            summary="缺少 scripts/sync-gdrive.sh 脚本。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "script", "message": f"未找到：{script}"}],
        )

    if shutil.which("rclone") is None:
        return CommandResult(
            ok=False,
            summary="未安装 `rclone`，无法执行 Google Drive 同步或备份。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "rclone_cli", "status": "failed"}],
            errors=[
                {
                    "check": "rclone_cli",
                    "message": "系统未找到 rclone 命令。",
                    "next_step": "安装 rclone 并完成 `rclone config` 授权后，先使用 `--dry-run` 预演。",
                }
            ],
        )

    env = dict(os.environ)
    if mode == "assets":
        if remote:
            env["GDRIVE_ASSETS_REMOTE"] = remote
        if local_dir:
            env["LOCAL_ASSETS_DIR"] = local_dir
        eff_remote = env.get("GDRIVE_ASSETS_REMOTE", "").strip()
        eff_local = env.get("LOCAL_ASSETS_DIR", "").strip()
        req_vars = ("GDRIVE_ASSETS_REMOTE", "LOCAL_ASSETS_DIR")
    else:
        if remote:
            env["GDRIVE_BACKUP_REMOTE"] = remote
        if local_dir:
            env["LOCAL_BACKUP_DIR"] = local_dir
        eff_remote = env.get("GDRIVE_BACKUP_REMOTE", "").strip()
        eff_local = env.get("LOCAL_BACKUP_DIR", "").strip()
        req_vars = ("LOCAL_BACKUP_DIR", "GDRIVE_BACKUP_REMOTE")

    missing_vars = [v for v in req_vars if not env.get(v, "").strip()]
    if missing_vars:
        return CommandResult(
            ok=False,
            summary=f"缺少 Drive 同步路径配置：{', '.join(missing_vars)}。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "drive_env", "status": "failed", "missing": missing_vars}],
            errors=[
                {
                    "check": "drive_env",
                    "message": f"请配置环境变量 {', '.join(missing_vars)}（或通过 --remote / --local-dir 传入）。",
                    "next_step": "参考 `.env.example` 与 `docs/SETUP_CHECKLIST.md` 配置后先用 `--dry-run` 预演。",
                }
            ],
        )

    if mode == "backup" and not Path(eff_local).expanduser().is_dir():
        return CommandResult(
            ok=False,
            summary=f"备份源目录不存在：{eff_local}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "backup_source", "message": f"本地备份源目录不存在：{eff_local}"}],
        )

    cmd = ["bash", str(script), mode]
    if effective_dry_run:
        cmd.append("--dry-run")

    res = run_cmd(cmd, cwd=repo_root, env=env, timeout=timeout)
    combined = redact_text("\n".join(p for p in (res.stdout, res.stderr) if p))
    excerpt = tail_lines(combined, limit=25)

    op_label = "素材拉取（assets）" if mode == "assets" else "异地备份（backup）"
    run_kind = (
        "预演（--dry-run，未实际传输）"
        if effective_dry_run
        else "实际传输（rclone copy，保留目标独有文件）"
    )

    if not res.ok:
        reason = excerpt[-1] if excerpt else (res.error or f"退出码 {res.returncode}")
        return CommandResult(
            ok=False,
            summary=f"Drive {op_label} {run_kind} 失败：{reason}",
            exit_code=EXIT_FAIL,
            checks=[{"name": f"drive_{mode}", "status": "failed", "dry_run": effective_dry_run}],
            errors=[
                {
                    "check": f"drive_{mode}",
                    "message": reason,
                    "log_excerpt": excerpt[-10:],
                    "next_step": "检查 rclone 远程配置与网络权限；失败时不会删除目标端已有文件。",
                }
            ],
            data={
                "mode": mode,
                "dry_run": effective_dry_run,
                "remote": eff_remote,
                "local_dir": eff_local,
                "copy_semantics": "rclone copy (preserves destination-only files)",
            },
        )

    return CommandResult(
        ok=True,
        summary=f"Drive {op_label} {run_kind} 完成（增量复制，保留目标端独有文件）。",
        exit_code=EXIT_OK,
        checks=[{"name": f"drive_{mode}", "status": "passed", "dry_run": effective_dry_run}],
        data={
            "mode": mode,
            "dry_run": effective_dry_run,
            "remote": eff_remote,
            "local_dir": eff_local,
            "copy_semantics": "rclone copy (preserves destination-only files)",
            "output_lines": excerpt,
        },
    )


def format_drive_text(result: CommandResult, *, verbose: bool = False) -> str:
    lines = [result.summary]
    data = result.data
    if data:
        lines.append(
            f"  方向：{data.get('remote')} <-> {data.get('local_dir')}（{'dry-run' if data.get('dry_run') else 'execute'}）"
        )
        out = data.get("output_lines", [])
        if out and verbose:
            for line in out:
                lines.append(f"  {line}")
    if result.errors:
        lines.append("  失败详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")
    return "\n".join(lines)

"""Project status summary: Git, upstream, Docker preview, archives, and pending acceptance."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .common import (
    EXIT_FAIL,
    EXIT_OK,
    CommandResult,
    default_archives_dir,
    redact_text,
    run_cmd,
)
from .preview import CONTAINER_NAME, inspect_docker_environment


def _parse_porcelain_z(raw: str) -> dict[str, Any]:
    """Parse `git status --porcelain=v1 -z -b` output safely."""
    tokens = raw.split("\0")
    branch_header = ""
    staged: list[str] = []
    unstaged: list[str] = []
    untracked: list[str] = []

    idx = 0
    if tokens and tokens[0].startswith("## "):
        branch_header = tokens[0][3:]
        idx = 1

    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if not entry:
            continue
        if len(entry) < 3:
            continue
        x_code = entry[0]
        y_code = entry[1]
        path = entry[3:]

        # Renamed/copied entries in -z mode are followed by the source path token.
        if x_code in {"R", "C"} or y_code in {"R", "C"}:
            if idx < len(tokens):
                orig = tokens[idx]
                idx += 1
                path = f"{orig} -> {path}"

        if x_code == "?" and y_code == "?":
            untracked.append(path)
        else:
            if x_code not in {" ", "?"}:
                staged.append(path)
            if y_code not in {" ", "?"}:
                unstaged.append(path)

    return {
        "branch_header": branch_header,
        "staged": staged,
        "unstaged": unstaged,
        "untracked": untracked,
    }


def _collect_git_status(repo_root: Path) -> tuple[bool, dict[str, Any], str | None]:
    status_res = run_cmd(
        ["git", "status", "--porcelain=v1", "-z", "-b"], cwd=repo_root, timeout=10.0
    )
    if not status_res.ok:
        detail = redact_text((status_res.stderr or status_res.error or "").strip())
        return False, {}, detail or "git status 执行失败"

    parsed = _parse_porcelain_z(status_res.stdout)

    branch_res = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root, timeout=5.0)
    head_res = run_cmd(["git", "rev-parse", "--short", "HEAD"], cwd=repo_root, timeout=5.0)
    if branch_res.ok:
        branch_name = branch_res.stdout.strip()
        if branch_name == "HEAD":
            short_sha = head_res.stdout.strip() if head_res.ok else "unknown"
            branch_name = f"detached@{short_sha}"
    else:
        # Unborn branch (fresh repo before initial commit)
        header = parsed["branch_header"]
        branch_name = (
            header.split("...", 1)[0].replace("No commits yet on ", "").strip() or "unknown"
        )

    commits: list[dict[str, str]] = []
    log_res = run_cmd(
        ["git", "log", "-5", "--format=%h%x09%cs%x09%s"],
        cwd=repo_root,
        timeout=5.0,
    )
    if log_res.ok:
        for line in log_res.stdout.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t", 2)
            commits.append(
                {
                    "hash": parts[0] if len(parts) > 0 else "",
                    "date": parts[1] if len(parts) > 1 else "",
                    "subject": parts[2] if len(parts) > 2 else "",
                }
            )

    upstream_res = run_cmd(
        ["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
        cwd=repo_root,
        timeout=5.0,
    )
    if upstream_res.ok and upstream_res.stdout.strip():
        upstream_name = upstream_res.stdout.strip()
        div_res = run_cmd(
            ["git", "rev-list", "--left-right", "--count", "HEAD...@{u}"],
            cwd=repo_root,
            timeout=5.0,
        )
        ahead: int | None = None
        behind: int | None = None
        if div_res.ok:
            parts = div_res.stdout.strip().split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                ahead = int(parts[0])
                behind = int(parts[1])
        upstream_info: dict[str, Any] = {
            "configured": True,
            "name": upstream_name,
            "ahead": ahead,
            "behind": behind,
            "refreshed": False,
            "note": "基于本地远程跟踪分支计算，未执行 git fetch 实时刷新",
        }
    else:
        upstream_info = {
            "configured": False,
            "name": None,
            "ahead": None,
            "behind": None,
            "refreshed": False,
            "note": "当前分支未配置上游跟踪分支",
        }

    return (
        True,
        {
            "branch": branch_name,
            "head": head_res.stdout.strip() if head_res.ok else None,
            "staged_count": len(parsed["staged"]),
            "unstaged_count": len(parsed["unstaged"]),
            "untracked_count": len(parsed["untracked"]),
            "staged": parsed["staged"],
            "unstaged": parsed["unstaged"],
            "untracked": parsed["untracked"],
            "recent_commits": commits,
            "upstream": upstream_info,
        },
        None,
    )


def _collect_archive_status(repo_root: Path) -> dict[str, Any]:
    archives_dir = default_archives_dir(repo_root)
    if not archives_dir.is_dir():
        return {
            "archives_dir": str(archives_dir),
            "exists": False,
            "total_count": 0,
            "latest": None,
            "note": "未找到存档目录（暂无历史存档）",
        }

    dirs = [
        entry
        for entry in archives_dir.iterdir()
        if entry.is_dir() and not entry.name.startswith(".")
    ]
    if not dirs:
        return {
            "archives_dir": str(archives_dir),
            "exists": True,
            "total_count": 0,
            "latest": None,
            "note": "存档目录为空（暂无历史存档）",
        }

    def _sort_key(path: Path) -> tuple[float, str]:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        return (mtime, path.name)

    dirs.sort(key=_sort_key, reverse=True)
    latest_dir = dirs[0]
    try:
        modified_at = (
            datetime.fromtimestamp(latest_dir.stat().st_mtime)
            .astimezone()
            .isoformat(timespec="seconds")
        )
    except OSError:
        modified_at = "未知"

    manifest_path = latest_dir / "manifest.json"
    manifest_meta: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                manifest_meta = raw
        except (OSError, json.JSONDecodeError):
            manifest_meta = {}

    base_commit = manifest_meta.get("commit")
    if not base_commit:
        commit_file = latest_dir / "base-commit.txt"
        if commit_file.is_file():
            try:
                base_commit = commit_file.read_text(encoding="utf-8").strip() or "未知"
            except OSError:
                base_commit = "未知"
        else:
            base_commit = "未知"

    contents = {
        "has_manifest": manifest_path.is_file(),
        "has_sha256sums": (latest_dir / "SHA256SUMS").is_file(),
        "has_site": (latest_dir / "site").is_dir(),
        "has_source": (latest_dir / "source").is_dir() or (latest_dir / "source.zip").is_file(),
        "has_screenshots": (latest_dir / "screenshots").is_dir(),
    }

    return {
        "archives_dir": str(archives_dir),
        "exists": True,
        "total_count": len(dirs),
        "latest": {
            "id": latest_dir.name,
            "path": str(latest_dir),
            "modified_at": modified_at,
            "commit": base_commit,
            "contents": contents,
        },
        "note": None,
    }


def _collect_pending_acceptance(repo_root: Path) -> dict[str, Any]:
    """Read pending acceptance items only from an explicit structured record if present."""
    record_path = repo_root / ".agents" / "pending-acceptance.json"
    if not record_path.is_file():
        return {
            "status": "unknown",
            "source": None,
            "items": [],
            "note": "未发现明确的待验收记录，状态未知",
        }

    try:
        raw = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "unknown",
            "source": str(record_path),
            "items": [],
            "note": f"读取待验收记录失败（{exc}），状态未知",
        }

    if isinstance(raw, list):
        items = [str(item) for item in raw]
    elif isinstance(raw, dict) and isinstance(raw.get("items"), list):
        items = [str(item) for item in raw["items"]]
    else:
        return {
            "status": "unknown",
            "source": str(record_path),
            "items": [],
            "note": "待验收记录格式无法识别，状态未知",
        }

    return {
        "status": "recorded",
        "source": str(record_path),
        "items": items,
        "note": None,
    }


def collect_status(repo_root: Path) -> CommandResult:
    """Gather repository, Docker preview, archive, and pending acceptance status."""
    git_ok, git_data, git_err = _collect_git_status(repo_root)
    if not git_ok:
        return CommandResult(
            ok=False,
            summary=f"读取 Git 仓库状态失败：{git_err}",
            exit_code=EXIT_FAIL,
            checks=[{"name": "git", "status": "failed", "detail": git_err}],
            errors=[
                {
                    "check": "git",
                    "message": git_err or "无法读取 Git 状态",
                    "next_step": "请确认当前目录位于 Git 仓库内且已安装 git。",
                }
            ],
        )

    docker_env = inspect_docker_environment(repo_root)
    archive_data = _collect_archive_status(repo_root)
    pending_data = _collect_pending_acceptance(repo_root)

    target = docker_env.target_container
    docker_data: dict[str, Any] = {
        "installed": docker_env.docker_installed,
        "running": docker_env.docker_running,
        "version": docker_env.docker_version,
        "compose_available": docker_env.compose_available,
        "compose_version": docker_env.compose_version,
        "error": docker_env.docker_error,
        "colima_status": docker_env.colima_status,
        "colima_hint": docker_env.colima_hint,
        "preview_container": (
            {
                "name": target.name,
                "state": target.state,
                "status": target.status,
                "health": target.health,
                "image": target.image,
                "ports": target.ports,
                "owned_by_blog_preview": target.is_owned_by_blog_preview,
                "other_checkout_dir": docker_env.other_checkout_dir,
            }
            if target is not None
            else None
        ),
        "preview_url": docker_env.preview_url,
        "port_8080_conflict": (
            docker_env.port_conflict_container.name
            if docker_env.port_conflict_container is not None
            else ("host_process" if docker_env.port_conflict_host_process else None)
        ),
    }

    checks: list[dict[str, Any]] = [
        {
            "name": "git",
            "status": "passed",
            "branch": git_data["branch"],
            "staged": git_data["staged_count"],
            "unstaged": git_data["unstaged_count"],
            "untracked": git_data["untracked_count"],
        },
        {
            "name": "upstream",
            "status": "passed" if git_data["upstream"]["configured"] else "skipped",
            "reason": git_data["upstream"]["note"],
            "ahead": git_data["upstream"]["ahead"],
            "behind": git_data["upstream"]["behind"],
        },
        {
            "name": "docker",
            "status": "passed" if docker_env.docker_running else "skipped",
            "reason": None
            if docker_env.docker_running
            else (docker_env.colima_hint or docker_env.docker_error),
            "preview_state": target.state if target is not None else "not_found",
            "preview_url": docker_env.preview_url,
        },
        {
            "name": "archives",
            "status": "passed" if archive_data["latest"] is not None else "skipped",
            "reason": archive_data["note"],
            "latest": archive_data["latest"]["id"] if archive_data["latest"] else None,
        },
        {
            "name": "pending_acceptance",
            "status": "passed" if pending_data["status"] == "recorded" else "skipped",
            "reason": pending_data["note"],
            "count": len(pending_data["items"]),
        },
    ]

    upstream = git_data["upstream"]
    if upstream["configured"]:
        up_brief = f"领先 {upstream['ahead']} / 落后 {upstream['behind']}（本地跟踪，未刷新）"
    else:
        up_brief = "无上游"

    if not docker_env.docker_running:
        preview_brief = "Docker 未运行"
    elif docker_env.preview_url:
        preview_brief = f"运行中 {docker_env.preview_url}"
    elif target is not None:
        preview_brief = f"{CONTAINER_NAME} ({target.state})"
    else:
        preview_brief = "未启动"

    latest_arch_brief = archive_data["latest"]["id"] if archive_data["latest"] else "无"
    summary = (
        f"分支 {git_data['branch']}（{up_brief}）| "
        f"改动：暂存 {git_data['staged_count']} / 未暂存 {git_data['unstaged_count']} / 未跟踪 {git_data['untracked_count']} | "
        f"预览：{preview_brief} | 最新存档：{latest_arch_brief}"
    )

    return CommandResult(
        ok=True,
        summary=summary,
        exit_code=EXIT_OK,
        checks=checks,
        data={
            "repo_root": str(repo_root),
            "git": git_data,
            "docker": docker_data,
            "archives": archive_data,
            "pending_acceptance": pending_data,
        },
    )


def format_status_text(result: CommandResult, *, verbose: bool = False) -> str:
    """Format `blog status` output for --brief or --verbose display."""
    if not result.ok:
        lines = [result.summary]
        for err in result.errors:
            lines.append(f"  - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("next_step"):
                lines.append(f"    下一步：{err['next_step']}")
        return "\n".join(lines)

    data = result.data
    git = data["git"]
    up = git["upstream"]
    docker = data["docker"]
    archives = data["archives"]
    pending = data["pending_acceptance"]

    lines = [
        f"分支：{git['branch']}（HEAD {git['head'] or '无提交'}）",
        (
            f"上游：{up['name']}（领先 {up['ahead']}，落后 {up['behind']}；{up['note']}）"
            if up["configured"]
            else f"上游：{up['note']}"
        ),
        f"工作区：已暂存 {git['staged_count']}，未暂存 {git['unstaged_count']}，未跟踪 {git['untracked_count']}",
    ]

    if verbose:
        for label, key in (("已暂存", "staged"), ("未暂存", "unstaged"), ("未跟踪", "untracked")):
            items = git[key]
            if items:
                lines.append(f"  {label}（{len(items)}）：")
                for path in items:
                    lines.append(f"    - {path}")

    commits = git["recent_commits"]
    if commits:
        if verbose:
            lines.append("最近提交：")
            for c in commits:
                lines.append(f"  - {c['hash']} {c['date']} {c['subject']}")
        else:
            latest_c = commits[0]
            lines.append(
                f"最近提交：{latest_c['hash']} {latest_c['date']} {latest_c['subject']}（共列 {len(commits)} 条，--verbose 展开）"
            )
    else:
        lines.append("最近提交：暂无提交")

    if not docker["installed"]:
        lines.append(f"Docker：未安装（{docker['error']}）")
    elif not docker["running"]:
        hint = f"；{docker['colima_hint']}" if docker["colima_hint"] else ""
        lines.append(f"Docker：未运行（{docker['error']}{hint}）")
    else:
        compose_str = (
            f"Compose {docker['compose_version']}"
            if docker["compose_available"]
            else "缺少 Compose"
        )
        lines.append(f"Docker：运行中（v{docker['version'] or '?'}，{compose_str}）")
        pc = docker["preview_container"]
        if pc is not None:
            url_str = docker["preview_url"] or "未映射 8080"
            lines.append(
                f"本地预览：{pc['name']} [{pc['state']} / health={pc['health']}] -> {url_str}"
            )
            if pc.get("other_checkout_dir"):
                lines.append(f"  注意：当前运行容器来自另一目录 {pc['other_checkout_dir']}")
        else:
            lines.append(f"本地预览：{CONTAINER_NAME} 未创建")
        if docker["port_8080_conflict"]:
            lines.append(f"  端口冲突：8080 已被 `{docker['port_8080_conflict']}` 占用")

    latest_arch = archives["latest"]
    if latest_arch is not None:
        lines.append(
            f"最新存档：{latest_arch['id']}（共 {archives['total_count']} 个，更新时间 {latest_arch['modified_at']}，基线提交 {latest_arch['commit']}）"
        )
        if verbose:
            c = latest_arch["contents"]
            present = [k.removeprefix("has_") for k, v in c.items() if v]
            lines.append(
                f"  存档路径：{latest_arch['path']}（包含：{', '.join(present) or '无标准内容'}）"
            )
    else:
        lines.append(f"最新存档：{archives['note']}")

    if pending["status"] == "recorded":
        lines.append(f"待验收事项：共 {len(pending['items'])} 项（来源：{pending['source']}）")
        if verbose:
            for item in pending["items"]:
                lines.append(f"  - {item}")
    else:
        lines.append(f"待验收事项：未知（{pending['note']}）")

    return "\n".join(lines)

"""GitHub Actions CI inspection: status, watch (with timeout), warnings, and logs."""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    create_report_dir,
    redact_text,
    run_cmd,
    tail_lines,
)

_GITHUB_REMOTE_RE = re.compile(r"github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$")
_AUTH_ERROR_RE = re.compile(
    r"(not logged into|gh auth login|authentication|HTTP 401|HTTP 403|Bad credentials)", re.I
)
_WARN_LINE_RE = re.compile(
    r"(::warning::|\bdeprecated\b|Node\.js \d+ actions are deprecated)", re.I
)


def _detect_github_repo(repo_root: Path, explicit_repo: str | None = None) -> str | None:
    if explicit_repo:
        return explicit_repo.strip()
    res = run_cmd(["git", "remote", "get-url", "origin"], cwd=repo_root, timeout=5.0)
    if not res.ok:
        return None
    m = _GITHUB_REMOTE_RE.search(res.stdout.strip())
    return m.group(1) if m else None


def _detect_branch(repo_root: Path, explicit_branch: str | None = None) -> str | None:
    if explicit_branch:
        return explicit_branch.strip()
    res = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root, timeout=5.0)
    if res.ok:
        b = res.stdout.strip()
        if b and b != "HEAD":
            return b
    return None


def _gh_prereq_error() -> CommandResult | None:
    if shutil.which("gh") is None:
        return CommandResult(
            ok=False,
            summary="未找到 GitHub CLI（`gh`），无法查询 CI 状态。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "gh_cli", "status": "failed"}],
            errors=[
                {
                    "check": "gh_cli",
                    "message": "系统未安装 `gh` 命令。",
                    "next_step": "安装 GitHub CLI 并执行 `gh auth login` 后重试。",
                }
            ],
        )
    return None


def _classify_gh_failure(stderr: str, error: str | None, *, action: str) -> CommandResult:
    detail = redact_text((stderr or error or "").strip())
    first_line = detail.splitlines()[-1] if detail else "GitHub CLI 调用失败"
    is_auth = bool(_AUTH_ERROR_RE.search(detail))
    return CommandResult(
        ok=False,
        summary=f"GitHub CI {action}查询失败（{'凭证缺失或未授权' if is_auth else '接口或网络异常'}）：{first_line}",
        exit_code=EXIT_USAGE_OR_PREREQ if is_auth else EXIT_FAIL,
        checks=[{"name": f"ci_{action}", "status": "failed", "auth_error": is_auth}],
        errors=[
            {
                "check": "gh_auth" if is_auth else "gh_api",
                "message": first_line,
                "next_step": (
                    "请先执行 `gh auth login` 完成授权（接口异常不可视为无告警或部署成功）。"
                    if is_auth
                    else "检查网络或 GitHub API 可用性后重试（接口异常不可视为无告警或部署成功）。"
                ),
            }
        ],
    )


def _fetch_target_run(
    repo_root: Path,
    *,
    repo: str | None = None,
    branch: str | None = None,
    commit: str | None = None,
    run_id: int | None = None,
    workflow: str | None = None,
) -> tuple[dict[str, Any] | None, str | None, CommandResult | None]:
    prereq = _gh_prereq_error()
    if prereq is not None:
        return None, None, prereq

    gh_repo = _detect_github_repo(repo_root, repo)
    if not gh_repo:
        return (
            None,
            None,
            CommandResult(
                ok=False,
                summary="无法从 `origin` 推断 GitHub 仓库，请通过 `--repo owner/name` 指定。",
                exit_code=EXIT_USAGE_OR_PREREQ,
                errors=[{"check": "repo", "message": "未检测到 GitHub origin 远程地址。"}],
            ),
        )

    selected_id = run_id
    if selected_id is None:
        cmd = [
            "gh",
            "run",
            "list",
            "--repo",
            gh_repo,
            "--limit",
            "15",
            "--json",
            "databaseId,workflowName,headBranch,headSha,status,conclusion,createdAt,updatedAt,url,event",
        ]
        target_branch = _detect_branch(repo_root, branch)
        if target_branch and not commit:
            cmd.extend(["--branch", target_branch])
        if workflow:
            cmd.extend(["--workflow", workflow])

        list_res = run_cmd(cmd, cwd=repo_root, timeout=20.0)
        if not list_res.ok:
            return (
                None,
                gh_repo,
                _classify_gh_failure(list_res.stderr, list_res.error, action="列表"),
            )
        try:
            runs = json.loads(list_res.stdout or "[]")
        except json.JSONDecodeError as exc:
            return None, gh_repo, _classify_gh_failure(f"JSON 解析失败：{exc}", None, action="列表")

        if commit:
            prefix = commit.strip().lower()
            runs = [r for r in runs if str(r.get("headSha", "")).lower().startswith(prefix)]
        if not runs:
            return (
                None,
                gh_repo,
                CommandResult(
                    ok=False,
                    summary=f"未在 `{gh_repo}` 中找到匹配的 CI 运行记录。",
                    exit_code=EXIT_FAIL,
                    checks=[{"name": "ci_run_locate", "status": "failed", "repo": gh_repo}],
                    errors=[{"check": "ci_run_locate", "message": "没有匹配的 Actions 运行记录。"}],
                ),
            )
        selected_id = int(runs[0]["databaseId"])

    view_res = run_cmd(
        [
            "gh",
            "run",
            "view",
            str(selected_id),
            "--repo",
            gh_repo,
            "--json",
            "databaseId,workflowName,headBranch,headSha,status,conclusion,createdAt,updatedAt,url,jobs",
        ],
        cwd=repo_root,
        timeout=20.0,
    )
    if not view_res.ok:
        return None, gh_repo, _classify_gh_failure(view_res.stderr, view_res.error, action="详情")
    try:
        run_data = json.loads(view_res.stdout)
    except json.JSONDecodeError as exc:
        return None, gh_repo, _classify_gh_failure(f"JSON 解析失败：{exc}", None, action="详情")

    return run_data, gh_repo, None


def _summarize_jobs(run_data: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    jobs_summary: list[dict[str, Any]] = []
    has_slack_step = False
    for job in run_data.get("jobs") or []:
        steps = [
            {
                "name": s.get("name", ""),
                "status": s.get("status", ""),
                "conclusion": s.get("conclusion", ""),
            }
            for s in (job.get("steps") or [])
        ]
        if "notify" in str(job.get("name", "")).lower() or any(
            "slack" in s["name"].lower() for s in steps
        ):
            has_slack_step = True
        jobs_summary.append(
            {
                "id": job.get("databaseId"),
                "name": job.get("name", ""),
                "status": job.get("status", ""),
                "conclusion": job.get("conclusion", ""),
                "steps": steps,
            }
        )
    return jobs_summary, has_slack_step


def ci_status(
    repo_root: Path,
    *,
    repo: str | None = None,
    branch: str | None = None,
    commit: str | None = None,
    run_id: int | None = None,
    workflow: str | None = None,
) -> CommandResult:
    """Summarize the latest matching GitHub Actions run (build, push, deploy, Slack)."""
    run_data, gh_repo, err_res = _fetch_target_run(
        repo_root, repo=repo, branch=branch, commit=commit, run_id=run_id, workflow=workflow
    )
    if err_res is not None or run_data is None:
        return err_res or CommandResult(ok=False, summary="未知 CI 错误", exit_code=EXIT_FAIL)

    jobs, has_slack = _summarize_jobs(run_data)
    status = str(run_data.get("status", "unknown"))
    conclusion = str(run_data.get("conclusion") or "pending")
    run_ok = status == "completed" and conclusion == "success"
    in_progress = status in {"queued", "in_progress", "waiting"}
    slack_note = (
        "注意：Slack 通知步骤通过仅代表 Webhook 发送成功，不代表团队成员已读。"
        if has_slack
        else None
    )

    checks = [
        {
            "name": f"job:{j['name']}",
            "status": "passed"
            if j["conclusion"] == "success"
            else ("skipped" if j["conclusion"] == "skipped" else "failed"),
            "job_status": j["status"],
            "conclusion": j["conclusion"],
        }
        for j in jobs
    ]
    errors: list[dict[str, Any]] = []
    if not run_ok and not in_progress:
        failed_jobs = [j["name"] for j in jobs if j["conclusion"] not in {"success", "skipped", ""}]
        errors.append(
            {
                "check": "ci_run",
                "message": f"CI 运行 #{run_data.get('databaseId')} 未成功（status={status}, conclusion={conclusion}，异常作业：{', '.join(failed_jobs) or '未知'}）",
                "next_step": f"运行 `./scripts/blog ci logs --run-id {run_data.get('databaseId')} --failed-only` 查看失败日志。",
            }
        )

    sha_short = str(run_data.get("headSha", ""))[:7]
    summary = (
        f"CI 运行 #{run_data.get('databaseId')} [{run_data.get('workflowName', 'workflow')}] "
        f"分支 {run_data.get('headBranch')}@{sha_short}：status={status}，conclusion={conclusion}"
    )
    return CommandResult(
        ok=run_ok or in_progress,
        summary=summary,
        exit_code=EXIT_OK if (run_ok or in_progress) else EXIT_FAIL,
        checks=checks,
        errors=errors,
        data={
            "repo": gh_repo,
            "run_id": run_data.get("databaseId"),
            "workflow": run_data.get("workflowName"),
            "branch": run_data.get("headBranch"),
            "commit": run_data.get("headSha"),
            "status": status,
            "conclusion": conclusion,
            "url": run_data.get("url"),
            "created_at": run_data.get("createdAt"),
            "updated_at": run_data.get("updatedAt"),
            "jobs": jobs,
            "slack_note": slack_note,
        },
    )


def ci_watch(
    repo_root: Path,
    *,
    repo: str | None = None,
    branch: str | None = None,
    commit: str | None = None,
    run_id: int | None = None,
    timeout: float = 600.0,
    interval: float = 10.0,
) -> CommandResult:
    """Poll a CI run until completion with a strict timeout ceiling."""
    if timeout <= 0 or interval <= 0:
        return CommandResult(
            ok=False,
            summary="参数错误：`--timeout` 与 `--interval` 必须为正数。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": "无效的超时或轮询间隔。"}],
        )

    deadline = time.monotonic() + timeout
    polls = 0
    last_res: CommandResult | None = None
    while True:
        polls += 1
        res = ci_status(repo_root, repo=repo, branch=branch, commit=commit, run_id=run_id)
        last_res = res
        if not res.data:
            # Auth/API error -> stop immediately, never treat as success
            return res
        run_id = res.data.get("run_id") or run_id
        status = res.data.get("status")
        if status == "completed":
            res.data["polls"] = polls
            return res
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(interval, remaining))

    return CommandResult(
        ok=False,
        summary=f"监控 CI 运行超时（已等待 {timeout:g}s，轮询 {polls} 次），当前仍为 {last_res.data.get('status') if last_res and last_res.data else 'unknown'}。",
        exit_code=EXIT_FAIL,
        checks=[
            {
                "name": "ci_watch_timeout",
                "status": "failed",
                "timeout_seconds": timeout,
                "polls": polls,
            }
        ],
        errors=[
            {
                "check": "ci_watch_timeout",
                "message": f"超过 {timeout:g}s 仍未结束（超时不代表部署成功或失败）。",
                "next_step": "稍后运行 `./scripts/blog ci status` 再次查询运行状态。",
            }
        ],
        data=last_res.data if last_res else {},
    )


def ci_warnings(
    repo_root: Path,
    *,
    repo: str | None = None,
    branch: str | None = None,
    commit: str | None = None,
    run_id: int | None = None,
) -> CommandResult:
    """Collect job check-run annotations and deprecation warnings; never mask API failures."""
    run_data, gh_repo, err_res = _fetch_target_run(
        repo_root, repo=repo, branch=branch, commit=commit, run_id=run_id
    )
    if err_res is not None or run_data is None or gh_repo is None:
        return err_res or CommandResult(ok=False, summary="未知 CI 错误", exit_code=EXIT_FAIL)

    jobs = run_data.get("jobs") or []
    warnings_list: list[dict[str, Any]] = []
    api_errors: list[dict[str, Any]] = []

    for job in jobs:
        job_id = job.get("databaseId")
        job_name = str(job.get("name", ""))
        if not job_id:
            continue
        ann_res = run_cmd(
            ["gh", "api", f"repos/{gh_repo}/check-runs/{job_id}/annotations"],
            cwd=repo_root,
            timeout=15.0,
        )
        if not ann_res.ok:
            api_errors.append(
                {
                    "check": f"annotations:{job_name}",
                    "message": f"获取作业 `{job_name}` 告警失败：{redact_text((ann_res.stderr or ann_res.error or '').strip())}",
                }
            )
            continue
        try:
            items = json.loads(ann_res.stdout or "[]")
        except json.JSONDecodeError as exc:
            api_errors.append(
                {"check": f"annotations:{job_name}", "message": f"解析告警 JSON 失败：{exc}"}
            )
            continue

        for ann in items:
            level = str(ann.get("annotation_level", "")).lower()
            msg = str(ann.get("message", "")).strip()
            if level in {"warning", "failure"} or _WARN_LINE_RE.search(msg):
                warnings_list.append(
                    {
                        "job": job_name,
                        "level": level or "warning",
                        "title": str(ann.get("title") or ""),
                        "message": redact_text(msg),
                        "is_deprecation": bool(_WARN_LINE_RE.search(msg)),
                    }
                )

    if api_errors:
        return CommandResult(
            ok=False,
            summary=f"CI 告警查询不完整（{len(api_errors)} 个作业接口失败），不可视为无告警。",
            exit_code=EXIT_FAIL,
            checks=[{"name": "ci_warnings_api", "status": "failed", "api_errors": len(api_errors)}],
            errors=api_errors,
            data={"repo": gh_repo, "run_id": run_data.get("databaseId"), "warnings": warnings_list},
        )

    dep_count = sum(1 for w in warnings_list if w["is_deprecation"])
    summary = f"CI 运行 #{run_data.get('databaseId')} 告警汇总：共 {len(warnings_list)} 条（其中弃用/运行时告警 {dep_count} 条）"
    return CommandResult(
        ok=True,
        summary=summary,
        exit_code=EXIT_OK,
        checks=[
            {
                "name": "ci_warnings",
                "status": "passed",
                "warning_count": len(warnings_list),
                "deprecation_count": dep_count,
            }
        ],
        data={
            "repo": gh_repo,
            "run_id": run_data.get("databaseId"),
            "url": run_data.get("url"),
            "warning_count": len(warnings_list),
            "deprecation_count": dep_count,
            "warnings": warnings_list,
        },
    )


def ci_logs(
    repo_root: Path,
    *,
    repo: str | None = None,
    branch: str | None = None,
    commit: str | None = None,
    run_id: int | None = None,
    failed_only: bool = False,
    tail: int = 60,
) -> CommandResult:
    """Fetch redacted GitHub Actions logs and save full redacted output outside the repo."""
    run_data, gh_repo, err_res = _fetch_target_run(
        repo_root, repo=repo, branch=branch, commit=commit, run_id=run_id
    )
    if err_res is not None or run_data is None or gh_repo is None:
        return err_res or CommandResult(ok=False, summary="未知 CI 错误", exit_code=EXIT_FAIL)

    rid = run_data.get("databaseId")
    cmd = [
        "gh",
        "run",
        "view",
        str(rid),
        "--repo",
        gh_repo,
        "--log-failed" if failed_only else "--log",
    ]
    log_res = run_cmd(cmd, cwd=repo_root, timeout=30.0)
    if not log_res.ok:
        return _classify_gh_failure(log_res.stderr, log_res.error, action="日志")

    redacted = redact_text(log_res.stdout)
    report_dir = create_report_dir(repo_root, f"ci-logs-{rid}")
    log_file = report_dir / f"run-{rid}.log"
    log_file.write_text(redacted, encoding="utf-8")

    excerpt = tail_lines(redacted, limit=tail)
    return CommandResult(
        ok=True,
        summary=f"已获取 CI 运行 #{rid} 日志（已脱敏，完整日志保存至 {log_file}，摘要展示最后 {len(excerpt)} 行）",
        exit_code=EXIT_OK,
        checks=[{"name": "ci_logs", "status": "passed", "run_id": rid}],
        artifacts=[{"type": "log", "path": str(log_file)}],
        data={
            "repo": gh_repo,
            "run_id": rid,
            "log_file": str(log_file),
            "lines": excerpt,
        },
    )


def format_ci_text(result: CommandResult, *, action: str, verbose: bool = False) -> str:
    lines = [result.summary]
    data = result.data
    if action in {"status", "watch"} and data:
        if data.get("url"):
            lines.append(f"  链接：{data['url']}")
        for job in data.get("jobs", []):
            lines.append(
                f"  - 作业 `{job['name']}`：{job['status']} / {job['conclusion'] or 'pending'}"
            )
            if verbose:
                for step in job.get("steps", []):
                    lines.append(f"      · {step['name']} [{step['conclusion'] or step['status']}]")
        if data.get("slack_note"):
            lines.append(f"  说明：{data['slack_note']}")
    elif action == "warnings" and data:
        for w in data.get("warnings", []):
            tag = "[弃用]" if w["is_deprecation"] else f"[{w['level']}]"
            lines.append(f"  - {tag} {w['job']}：{w['message']}")
    elif action == "logs" and data:
        lines.append(f"  日志产物：{data.get('log_file', '')}")
        show = data.get("lines", []) if verbose else data.get("lines", [])[-15:]
        for line in show:
            lines.append(f"  {line}")
    if result.errors:
        lines.append("  失败详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")
    return "\n".join(lines)

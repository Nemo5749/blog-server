"""Shared CLI helpers: repo discovery, subprocess execution, redaction, and output."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE_OR_PREREQ = 2

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        "[REDACTED PRIVATE KEY]",
    ),
    (
        re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+"),
        "[REDACTED SLACK WEBHOOK]",
    ),
    (
        re.compile(r"\b(gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
        "[REDACTED GITHUB TOKEN]",
    ),
    (
        re.compile(r"(?i)\b(authorization\s*[:=]\s*(?:bearer|basic|token)\s+)([^\s'\"`]+)"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|PRIVATE_KEY|WEBHOOK)[A-Z0-9_]*\s*[=:]\s*)([^\s'\"`,;]+)"
        ),
        r"\1[REDACTED]",
    ),
)


# Files allowed past the 1 MiB repository limit, each with its own cap. Keep this list short and
# give the reason; everything else stays under 1 MiB.
SIZE_EXCEPTIONS: dict[str, int] = {
    # Full-length guqin track for the lake playlist (stereo Opus, 48 kbps, about 6 min).
    "public/music/lake/liu-shui.opus": 3 * 1024 * 1024,
}


def size_limit(rel_path: str, default: int) -> int:
    """Return the byte cap for a repo-relative path, honouring SIZE_EXCEPTIONS."""
    key = rel_path.replace("\\", "/").removeprefix("./")
    return SIZE_EXCEPTIONS.get(key, default)


@dataclass
class CommandRun:
    """Result of executing an external subprocess without shell expansion."""

    args: list[str]
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    missing_binary: bool = False
    error: str | None = None

    @property
    def ok(self) -> bool:
        return not self.timed_out and not self.missing_binary and self.returncode == 0


@dataclass
class CommandResult:
    """Standard structured result shared by all blog CLI commands."""

    ok: bool
    summary: str
    exit_code: int = EXIT_OK
    checks: list[dict[str, Any]] = field(default_factory=list)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "summary": self.summary,
            "checks": self.checks,
            "artifacts": self.artifacts,
            "errors": self.errors,
        }
        if self.data:
            payload["data"] = self.data
        return payload


def redact_text(text: str) -> str:
    """Mask tokens, webhooks, SSH private keys, and sensitive key=value pairs."""
    result = text
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def run_cmd(
    args: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 15.0,
    env: dict[str, str] | None = None,
) -> CommandRun:
    """Run an external command safely with a timeout and argument list."""
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return CommandRun(
            args=args,
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )
    except FileNotFoundError:
        return CommandRun(
            args=args,
            returncode=None,
            stdout="",
            stderr="",
            missing_binary=True,
            error=f"command not found: {args[0]}",
        )
    except subprocess.TimeoutExpired as exc:
        stdout = (
            exc.stdout.decode("utf-8", errors="replace")
            if isinstance(exc.stdout, bytes)
            else (exc.stdout or "")
        )
        stderr = (
            exc.stderr.decode("utf-8", errors="replace")
            if isinstance(exc.stderr, bytes)
            else (exc.stderr or "")
        )
        return CommandRun(
            args=args,
            returncode=None,
            stdout=stdout,
            stderr=stderr,
            timed_out=True,
            error=f"command timed out after {timeout:g}s: {' '.join(args)}",
        )
    except OSError as exc:
        return CommandRun(
            args=args,
            returncode=None,
            stdout="",
            stderr="",
            error=str(exc),
        )


def find_repo_root(start: Path | None = None) -> Path:
    """Locate the current Git repository root, falling back to package parent."""
    base = (start or Path.cwd()).resolve()
    proc = run_cmd(["git", "rev-parse", "--show-toplevel"], cwd=base, timeout=5.0)
    if proc.ok:
        candidate = Path(proc.stdout.strip())
        if candidate.is_dir():
            return candidate.resolve()

    # Fallback: tools/blog_cli/common.py -> repo root is 2 levels up from tools/
    fallback = Path(__file__).resolve().parents[2]
    if (fallback / "pyproject.toml").is_file():
        return fallback
    return base


def default_archives_dir(repo_root: Path) -> Path:
    return repo_root.parent / "blog-archives"


def default_reports_dir(repo_root: Path) -> Path:
    return repo_root.parent / "blog-reports"


def create_report_dir(repo_root: Path, prefix: str) -> Path:
    """Create a unique, non-overwriting report directory outside the repo."""
    reports_root = default_reports_dir(repo_root)
    reports_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    base_name = f"{stamp}-{prefix}"
    candidate = reports_root / base_name
    counter = 1
    while candidate.exists():
        candidate = reports_root / f"{base_name}-{counter}"
        counter += 1
    candidate.mkdir(parents=True, exist_ok=False)
    return candidate


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def add_output_flags(parser: argparse.ArgumentParser) -> None:
    """Attach --brief / --verbose / --json flags without clobbering parent values."""
    parser.add_argument(
        "--brief",
        action="store_const",
        const="brief",
        dest="output_mode",
        default=argparse.SUPPRESS,
        help="简洁摘要输出（默认）",
    )
    parser.add_argument(
        "--verbose",
        action="store_const",
        const="verbose",
        dest="output_mode",
        default=argparse.SUPPRESS,
        help="展开详细信息（已脱敏）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        default=argparse.SUPPRESS,
        help="仅向标准输出打印结构化 JSON",
    )


def resolve_output_options(args: argparse.Namespace) -> tuple[str, bool]:
    mode = getattr(args, "output_mode", "brief")
    as_json = bool(getattr(args, "as_json", False))
    return mode, as_json


def emit_json(result: CommandResult) -> None:
    """Write strictly valid JSON to stdout."""
    sys.stdout.write(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n")


def tail_lines(text: str, limit: int = 20) -> list[str]:
    lines = [redact_text(line) for line in text.splitlines() if line.strip()]
    if limit <= 0:
        return []
    return lines[-limit:]


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_in_env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}

"""Read-only preflight checks (staged & worktree) and explicit --fix auto-repair."""

from __future__ import annotations

import difflib
import json
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    redact_text,
    run_cmd,
    size_limit,
)

MAX_FILE_BYTES = 1024 * 1024  # 1 MiB (matches .pre-commit-config.yaml --maxkb=1024)

_CONFLICT_MARKER_RE = re.compile(rb"^(?:<{7}(?: |$)|={7}\r?$|>{7}(?: |$))", re.MULTILINE)
_SECRET_FILENAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\.env(?:\..+)?$", re.IGNORECASE),
    re.compile(r"\.(?:key|pem|p12|pfx|jks|secret)$", re.IGNORECASE),
    re.compile(r"^(?:id_rsa|id_ed25519|id_ecdsa)(?:\..+)?$", re.IGNORECASE),
)
_ALLOWED_ENV_EXAMPLES = frozenset({".env.example", ".env.sample", ".env.template"})

_SECRET_CONTENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("slack_webhook", re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]{10,}")),
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{25,}|github_pat_[A-Za-z0-9_]{25,})\b"),
    ),
)

_HEAVY_RAW_SUFFIXES = frozenset(
    {".psd", ".psb", ".kra", ".fig", ".mov", ".mp4", ".mkv", ".avi", ".wav", ".flac", ".zip"}
)

_MD_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
_MD_LINK_RE = re.compile(r"(!?)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")
_DRIVE_URL_RE = re.compile(r"https?://(?:drive|docs)\.google\.com/", re.IGNORECASE)
_HARDCODED_LOCAL_RE = re.compile(
    r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?(?:/|$)", re.IGNORECASE
)


def _is_binary_bytes(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def _is_secret_filename(rel_path: str) -> bool:
    name = Path(rel_path).name
    if name in _ALLOWED_ENV_EXAMPLES:
        return False
    return any(pat.search(name) for pat in _SECRET_FILENAME_PATTERNS)


def _is_heavy_raw_path(rel_path: str) -> bool:
    p = Path(rel_path)
    if p.suffix.lower() in _HEAVY_RAW_SUFFIXES:
        return True
    norm = rel_path.replace("\\", "/")
    if norm.startswith("assets/music/originals/"):
        return True
    if norm.startswith("assets/staging/") and not norm.endswith("/README.md"):
        return True
    return False


def _git_staged_entries(repo_root: Path) -> list[tuple[str, str]]:
    """Return list of (status_code, rel_path) for files staged in the Git index."""
    res = run_cmd(
        ["git", "diff", "--cached", "--name-status", "--no-renames", "-z"],
        cwd=repo_root,
        timeout=10.0,
    )
    if not res.ok:
        return []
    tokens = res.stdout.split("\0")
    entries: list[tuple[str, str]] = []
    idx = 0
    while idx + 1 < len(tokens):
        status = tokens[idx]
        path = tokens[idx + 1]
        idx += 2
        if status and path:
            entries.append((status, path))
    return entries


def _git_worktree_entries(repo_root: Path) -> tuple[list[tuple[str, str]], list[str]]:
    """Return (unstaged [(code, path)], untracked [path]) from git status --porcelain=v1 -z."""
    res = run_cmd(["git", "status", "--porcelain=v1", "-z"], cwd=repo_root, timeout=10.0)
    if not res.ok:
        return [], []
    tokens = res.stdout.split("\0")
    unstaged: list[tuple[str, str]] = []
    untracked: list[str] = []
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if len(entry) < 4:
            continue
        x_code, y_code = entry[0], entry[1]
        path = entry[3:]
        if x_code in {"R", "C"} or y_code in {"R", "C"}:
            if idx < len(tokens):
                idx += 1
        if x_code == "?" and y_code == "?":
            untracked.append(path)
        elif y_code not in {" ", "?"}:
            unstaged.append((y_code, path))
    return unstaged, untracked


def _read_staged_blob(repo_root: Path, rel_path: str) -> bytes | None:
    try:
        proc = subprocess.run(
            ["git", "show", f":{rel_path}"],
            cwd=str(repo_root),
            capture_output=True,
            timeout=10.0,
            check=False,
        )
        if proc.returncode != 0:
            return None
        return proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        return None


def _check_trailing_whitespace(rel_path: str, text: str) -> list[int]:
    is_md = Path(rel_path).suffix.lower() == ".md"
    bad_lines: list[int] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped_cr = line.rstrip("\r")
        if not stripped_cr:
            continue
        if stripped_cr[-1] in {" ", "\t"}:
            if (
                is_md
                and stripped_cr.endswith("  ")
                and not stripped_cr.endswith("   ")
                and "\t" not in stripped_cr[-2:]
            ):
                # Match pre-commit trailing-whitespace --markdown-linebreak-ext=md
                continue
            bad_lines.append(lineno)
    return bad_lines


def _check_eof_newline(data: bytes) -> str | None:
    if len(data) == 0:
        return None
    if not data.endswith(b"\n"):
        return "文件末尾缺少换行符"
    if data.endswith(b"\n\n") or data.endswith(b"\r\n\r\n"):
        return "文件末尾存在多余空行"
    return None


def _run_ruff_stdin(repo_root: Path, rel_path: str, data: bytes) -> tuple[str | None, bool]:
    """Run read-only ruff check + ruff format --check on in-memory bytes via stdin."""
    lint_err: str | None = None
    needs_fmt = False
    try:
        lint = subprocess.run(
            ["ruff", "check", "--stdin-filename", rel_path, "-"],
            cwd=str(repo_root),
            input=data,
            capture_output=True,
            timeout=15.0,
            check=False,
        )
        if lint.returncode != 0:
            out = (lint.stdout or lint.stderr).decode("utf-8", errors="replace").strip()
            lint_err = redact_text(out.splitlines()[0]) if out else "ruff check 未通过"
    except FileNotFoundError:
        return None, False
    except subprocess.TimeoutExpired:
        lint_err = "ruff check 超时"

    try:
        fmt = subprocess.run(
            ["ruff", "format", "--check", "--stdin-filename", rel_path, "-"],
            cwd=str(repo_root),
            input=data,
            capture_output=True,
            timeout=15.0,
            check=False,
        )
        if fmt.returncode != 0:
            needs_fmt = True
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return lint_err, needs_fmt


def _check_file_content(
    repo_root: Path,
    *,
    scope: str,
    rel_path: str,
    status_code: str,
    data: bytes,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    suffix = Path(rel_path).suffix.lower()

    # 1. Sensitive filename
    if _is_secret_filename(rel_path):
        issues.append(
            {
                "scope": scope,
                "check": "sensitive_file",
                "file": rel_path,
                "message": f"疑似敏感/密钥文件 `{rel_path}` 不应纳入版本控制",
            }
        )

    # 2. Heavy raw asset
    if _is_heavy_raw_path(rel_path):
        issues.append(
            {
                "scope": scope,
                "check": "heavy_raw_asset",
                "file": rel_path,
                "message": f"重型原始素材 `{rel_path}` 不应进入 Git 仓库",
            }
        )

    # 3. Added / modified 1 MiB file size limit
    if status_code in {"A", "M", "??"} and len(data) > size_limit(rel_path, MAX_FILE_BYTES):
        size_kib = len(data) / 1024.0
        issues.append(
            {
                "scope": scope,
                "check": "large_file_limit",
                "file": rel_path,
                "bytes": len(data),
                "message": f"文件 `{rel_path}` 体积 {size_kib:.1f} KiB 超过 1 MiB（1024 KiB）上限",
            }
        )

    if _is_binary_bytes(data):
        return issues

    # 4. Merge conflict markers
    if _CONFLICT_MARKER_RE.search(data):
        issues.append(
            {
                "scope": scope,
                "check": "merge_conflict",
                "file": rel_path,
                "message": f"文件 `{rel_path}` 包含未解决的合并冲突标记",
            }
        )

    text = data.decode("utf-8", errors="replace")

    # 5. Trailing whitespace
    bad_ws = _check_trailing_whitespace(rel_path, text)
    if bad_ws:
        sample = ", ".join(str(n) for n in bad_ws[:5])
        issues.append(
            {
                "scope": scope,
                "check": "trailing_whitespace",
                "file": rel_path,
                "lines": bad_ws[:10],
                "fixable": True,
                "message": f"`{rel_path}` 存在行尾空白（第 {sample} 行，共 {len(bad_ws)} 处）",
            }
        )

    # 6. EOF newline
    eof_issue = _check_eof_newline(data)
    if eof_issue:
        issues.append(
            {
                "scope": scope,
                "check": "end_of_file",
                "file": rel_path,
                "fixable": True,
                "message": f"`{rel_path}`：{eof_issue}",
            }
        )

    # 7. Structured syntax: JSON / YAML / TOML
    if rel_path.endswith(".json") or rel_path.endswith(".json.example"):
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            issues.append(
                {
                    "scope": scope,
                    "check": "check_json",
                    "file": rel_path,
                    "message": f"JSON 语法错误 `{rel_path}`：{exc.msg}（行 {exc.lineno}）",
                }
            )
    elif suffix in {".yml", ".yaml"}:
        try:
            import yaml  # type: ignore[import-untyped]

            yaml.safe_load(text)
        except ImportError:
            pass
        except Exception as exc:  # noqa: BLE001
            issues.append(
                {
                    "scope": scope,
                    "check": "check_yaml",
                    "file": rel_path,
                    "message": f"YAML 语法错误 `{rel_path}`：{exc}",
                }
            )
    elif suffix == ".toml":
        try:
            tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            issues.append(
                {
                    "scope": scope,
                    "check": "check_toml",
                    "file": rel_path,
                    "message": f"TOML 语法错误 `{rel_path}`：{exc}",
                }
            )

    # 8. Secret content scan (skip unit tests that intentionally verify redaction patterns)
    if not rel_path.startswith("tests/"):
        for kind, pattern in _SECRET_CONTENT_PATTERNS:
            if pattern.search(text):
                issues.append(
                    {
                        "scope": scope,
                        "check": "secret_content",
                        "file": rel_path,
                        "kind": kind,
                        "message": f"`{rel_path}` 疑似包含明文凭据（{kind}）",
                    }
                )

    # 9. Ruff lint + format check on Python files
    if suffix in {".py", ".pyi"}:
        lint_err, needs_fmt = _run_ruff_stdin(repo_root, rel_path, data)
        if lint_err:
            issues.append(
                {
                    "scope": scope,
                    "check": "ruff_lint",
                    "file": rel_path,
                    "fixable": True,
                    "message": f"Ruff lint 未通过 `{rel_path}`：{lint_err}",
                }
            )
        if needs_fmt:
            issues.append(
                {
                    "scope": scope,
                    "check": "ruff_format",
                    "file": rel_path,
                    "fixable": True,
                    "message": f"Ruff format 不符合规范 `{rel_path}`",
                }
            )

    return issues


def _check_project_invariants(repo_root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Check static build config, Docker context hygiene, and post relative paths."""
    checks: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []

    # 1. Astro static build mode + Dockerfile runtime separation
    astro_cfg = repo_root / "astro.config.mjs"
    dockerfile = repo_root / "Dockerfile"
    static_ok = True
    static_reasons: list[str] = []
    if astro_cfg.is_file():
        cfg_text = astro_cfg.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"""output\s*:\s*['"]static['"]""", cfg_text):
            static_ok = False
            static_reasons.append("astro.config.mjs 未声明 output: 'static'")
    if dockerfile.is_file():
        df_text = dockerfile.read_text(encoding="utf-8", errors="replace")
        from_lines = [
            line.strip()
            for line in df_text.splitlines()
            if line.strip().upper().startswith("FROM ")
        ]
        if not from_lines or "caddy" not in from_lines[-1].lower():
            static_ok = False
            static_reasons.append("Dockerfile 最终运行阶段不是 Caddy 镜像")
        if "/srv" not in df_text:
            static_ok = False
            static_reasons.append("Dockerfile 未将静态产物复制到 /srv")
    checks.append(
        {
            "name": "static_build_mode",
            "status": "passed" if static_ok else "failed",
            "reasons": static_reasons,
        }
    )
    for reason in static_reasons:
        issues.append(
            {
                "scope": "project",
                "check": "static_build_mode",
                "file": "astro.config.mjs",
                "message": reason,
            }
        )

    # 2. .dockerignore build context hygiene
    dockerignore = repo_root / ".dockerignore"
    di_ok = True
    di_reasons: list[str] = []
    if dockerignore.is_file():
        lines = [
            line.strip()
            for line in dockerignore.read_text(encoding="utf-8", errors="replace").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        has_whitelist_root = "**" in lines or "*" in lines
        if not has_whitelist_root:
            for forbidden in ("tools", "tests", "docs", ".env"):
                if not any(forbidden in line for line in lines):
                    di_ok = False
                    di_reasons.append(f".dockerignore 未排除 `{forbidden}`")
        else:
            for bad_allow in (
                "!tools",
                "!tests",
                "!docs",
                "!.agents",
                "!assets/staging",
                "!assets/music/originals",
            ):
                if any(line.startswith(bad_allow) for line in lines):
                    di_ok = False
                    di_reasons.append(f".dockerignore 不应放行 `{bad_allow}` 进入生产构建上下文")
        for secret_pat in ("**/.env", "**/*.key", "**/*.pem"):
            if secret_pat not in lines:
                di_ok = False
                di_reasons.append(f".dockerignore 缺少敏感文件排除规则 `{secret_pat}`")
    else:
        di_ok = False
        di_reasons.append("缺少 .dockerignore 文件")
    checks.append(
        {
            "name": "docker_context",
            "status": "passed" if di_ok else "failed",
            "reasons": di_reasons,
        }
    )
    for reason in di_reasons:
        issues.append(
            {
                "scope": "project",
                "check": "docker_context",
                "file": ".dockerignore",
                "message": reason,
            }
        )

    # 3. Post relative paths (skipping fenced code blocks and inline code)
    posts_dir = repo_root / "src" / "content" / "posts"
    post_issues: list[dict[str, Any]] = []
    scanned_posts = 0
    if posts_dir.is_dir():
        for post_md in sorted(posts_dir.glob("*/index.md")):
            scanned_posts += 1
            rel_md = post_md.relative_to(repo_root).as_posix()
            in_fence = False
            for lineno, line in enumerate(
                post_md.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
            ):
                if _MD_FENCE_RE.match(line):
                    in_fence = not in_fence
                    continue
                if in_fence:
                    continue
                clean_line = _INLINE_CODE_RE.sub("", line)
                for is_img, target in _MD_LINK_RE.findall(clean_line):
                    href = target.strip().strip("<>")
                    if _DRIVE_URL_RE.match(href):
                        post_issues.append(
                            {
                                "scope": "project",
                                "check": "post_relative_path",
                                "file": rel_md,
                                "line": lineno,
                                "message": f"`{rel_md}:{lineno}` 禁止直接引用 Google Drive 链接：{href}",
                            }
                        )
                    elif _HARDCODED_LOCAL_RE.match(href):
                        post_issues.append(
                            {
                                "scope": "project",
                                "check": "post_relative_path",
                                "file": rel_md,
                                "line": lineno,
                                "message": f"`{rel_md}:{lineno}` 硬编码了本地预览地址，请改用相对路径：{href}",
                            }
                        )
                    elif is_img == "!" and not href.startswith(
                        ("http://", "https://", "data:", "/")
                    ):
                        img_target = (
                            post_md.parent / href.split("#", 1)[0].split("?", 1)[0]
                        ).resolve()
                        if not img_target.is_file():
                            post_issues.append(
                                {
                                    "scope": "project",
                                    "check": "post_relative_path",
                                    "file": rel_md,
                                    "line": lineno,
                                    "message": f"`{rel_md}:{lineno}` 引用的相对图片不存在：{href}",
                                }
                            )
    checks.append(
        {
            "name": "post_relative_paths",
            "status": "passed" if not post_issues else "failed",
            "posts_scanned": scanned_posts,
            "issue_count": len(post_issues),
        }
    )
    issues.extend(post_issues)
    return checks, issues


def _fix_worktree_files(
    repo_root: Path, files: list[str]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Apply explicit safe auto-fixes on worktree files ONLY; never stages anything."""
    fixed_diffs: list[dict[str, Any]] = []
    modified_paths: list[str] = []

    py_files: list[str] = []
    before_snapshots: dict[str, str] = {}

    for rel in sorted(set(files)):
        fpath = repo_root / rel
        if not fpath.is_file() or fpath.is_symlink():
            continue
        raw = fpath.read_bytes()
        if _is_binary_bytes(raw):
            continue
        orig_text = raw.decode("utf-8", errors="replace")
        before_snapshots[rel] = orig_text

        is_md = fpath.suffix.lower() == ".md"
        new_lines: list[str] = []
        for line in orig_text.splitlines():
            clean = line.rstrip("\r")
            if (
                is_md
                and clean.endswith("  ")
                and not clean.endswith("   ")
                and "\t" not in clean[-2:]
            ):
                new_lines.append(clean)
            else:
                new_lines.append(clean.rstrip(" \t"))
        while new_lines and new_lines[-1] == "":
            new_lines.pop()
        fixed_text = ("\n".join(new_lines) + "\n") if new_lines else ""
        if fixed_text != orig_text:
            fpath.write_text(fixed_text, encoding="utf-8")

        if fpath.suffix.lower() in {".py", ".pyi"}:
            py_files.append(rel)

    if py_files:
        run_cmd(["ruff", "check", "--fix", *py_files], cwd=repo_root, timeout=30.0)
        run_cmd(["ruff", "format", *py_files], cwd=repo_root, timeout=30.0)

    for rel, orig_text in before_snapshots.items():
        fpath = repo_root / rel
        if not fpath.is_file():
            continue
        after_text = fpath.read_text(encoding="utf-8", errors="replace")
        if after_text != orig_text:
            modified_paths.append(rel)
            diff_lines = list(
                difflib.unified_diff(
                    orig_text.splitlines(),
                    after_text.splitlines(),
                    fromfile=f"a/{rel}",
                    tofile=f"b/{rel}",
                    lineterm="",
                )
            )
            fixed_diffs.append({"file": rel, "diff": diff_lines[:60]})

    return fixed_diffs, modified_paths


def run_preflight_check(
    repo_root: Path,
    *,
    staged_only: bool = False,
    fix: bool = False,
) -> CommandResult:
    """Run read-only preflight checks separated by staged vs worktree scopes (or --fix)."""
    if fix and staged_only:
        return CommandResult(
            ok=False,
            summary="参数冲突：`--fix` 仅修改工作区文件且不自动暂存，不能与 `--staged` 同时使用。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": "不能同时指定 --staged 与 --fix。"}],
        )

    git_check = run_cmd(["git", "rev-parse", "--is-inside-work-tree"], cwd=repo_root, timeout=5.0)
    if not git_check.ok:
        return CommandResult(
            ok=False,
            summary="当前目录不是 Git 仓库，无法执行提交前检查。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "git", "message": "未检测到 Git 仓库"}],
        )

    staged_entries = _git_staged_entries(repo_root)
    unstaged_entries, untracked_paths = _git_worktree_entries(repo_root)

    fixed_diffs: list[dict[str, Any]] = []
    fixed_files: list[str] = []
    if fix:
        candidate_fix_files = (
            [path for code, path in unstaged_entries if code != "D"]
            + list(untracked_paths)
            + [path for code, path in staged_entries if code != "D"]
        )
        fixed_diffs, fixed_files = _fix_worktree_files(repo_root, candidate_fix_files)
        # Re-read status after fixes (index stays untouched)
        staged_entries = _git_staged_entries(repo_root)
        unstaged_entries, untracked_paths = _git_worktree_entries(repo_root)

    staged_issues: list[dict[str, Any]] = []
    staged_checked = 0
    for code, rel_path in staged_entries:
        if code == "D":
            continue
        blob = _read_staged_blob(repo_root, rel_path)
        if blob is None:
            continue
        staged_checked += 1
        staged_issues.extend(
            _check_file_content(
                repo_root,
                scope="staged",
                rel_path=rel_path,
                status_code=code,
                data=blob,
            )
        )

    worktree_issues: list[dict[str, Any]] = []
    worktree_checked = 0
    if not staged_only:
        wt_targets: list[tuple[str, str]] = [
            (code, path) for code, path in unstaged_entries if code != "D"
        ] + [("??", path) for path in untracked_paths]
        for code, rel_path in wt_targets:
            fpath = repo_root / rel_path
            if fpath.is_dir():
                for child in sorted(fpath.rglob("*")):
                    if child.is_file() and not child.is_symlink():
                        child_rel = child.relative_to(repo_root).as_posix()
                        worktree_checked += 1
                        worktree_issues.extend(
                            _check_file_content(
                                repo_root,
                                scope="worktree",
                                rel_path=child_rel,
                                status_code="??",
                                data=child.read_bytes(),
                            )
                        )
                continue
            if not fpath.is_file() or fpath.is_symlink():
                continue
            worktree_checked += 1
            worktree_issues.extend(
                _check_file_content(
                    repo_root,
                    scope="worktree",
                    rel_path=rel_path,
                    status_code=code,
                    data=fpath.read_bytes(),
                )
            )

    proj_checks, project_issues = _check_project_invariants(repo_root)

    all_issues = staged_issues + worktree_issues + project_issues
    checks: list[dict[str, Any]] = [
        {
            "name": "staged_files",
            "status": "passed" if not staged_issues else "failed",
            "files_checked": staged_checked,
            "issue_count": len(staged_issues),
        },
        {
            "name": "worktree_files",
            "status": "skipped" if staged_only else ("passed" if not worktree_issues else "failed"),
            "files_checked": worktree_checked,
            "issue_count": len(worktree_issues),
            "reason": "已指定 --staged，仅检查暂存区与项目规则" if staged_only else None,
        },
        *proj_checks,
    ]

    errors = [
        {
            "check": item["check"],
            "scope": item["scope"],
            "file": item["file"],
            "message": item["message"],
            "next_step": (
                "可运行 `./scripts/blog check --fix` 修复工作区格式问题（不会自动暂存），再人工核对差异。"
                if item.get("fixable")
                else "请按提示处理后再重新执行 `./scripts/blog check`。"
            ),
        }
        for item in all_issues
    ]

    ok = len(all_issues) == 0
    scope_label = "仅暂存区" if staged_only else "暂存区 + 工作区"
    fix_note = (
        f"（已自动修复 {len(fixed_files)} 个工作区文件，未自动暂存）" if fix and fixed_files else ""
    )
    summary = (
        f"提交前检查通过（{scope_label}：暂存 {staged_checked} 文件、工作区 {worktree_checked} 文件）{fix_note}"
        if ok
        else f"提交前检查发现 {len(all_issues)} 项问题（暂存区 {len(staged_issues)}、工作区 {len(worktree_issues)}、项目规则 {len(project_issues)}）{fix_note}"
    )

    return CommandResult(
        ok=ok,
        summary=summary,
        exit_code=EXIT_OK if ok else EXIT_FAIL,
        checks=checks,
        errors=errors,
        data={
            "staged_only": staged_only,
            "fix_applied": fix,
            "auto_staged": False,
            "fixed_files": fixed_files,
            "fixed_diffs": fixed_diffs,
            "staged": {"files_checked": staged_checked, "issues": staged_issues},
            "worktree": {"files_checked": worktree_checked, "issues": worktree_issues},
            "project": {"issues": project_issues},
        },
    )


def format_check_text(result: CommandResult, *, verbose: bool = False) -> str:
    lines = [result.summary]
    data = result.data
    if data:
        if data.get("fixed_files"):
            lines.append("  已自动修复（未暂存，请查看差异后手动 git add）：")
            for f in data["fixed_files"]:
                lines.append(f"    - {f}")
            if verbose:
                for item in data.get("fixed_diffs", []):
                    for dline in item["diff"][:20]:
                        lines.append(f"      {dline}")

        for label, key in (
            ("暂存区问题", "staged"),
            ("工作区问题", "worktree"),
            ("项目规则问题", "project"),
        ):
            issues = data.get(key, {}).get("issues", [])
            if issues:
                lines.append(f"  {label}（{len(issues)}）：")
                for iss in issues:
                    lines.append(f"    - [{iss['check']}] {iss['message']}")

    if verbose and result.checks:
        lines.append("  检查摘要：")
        for chk in result.checks:
            lines.append(f"    - [{chk.get('status', 'unknown')}] {chk.get('name', 'check')}")
    return "\n".join(lines)

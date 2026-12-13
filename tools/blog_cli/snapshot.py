"""Layout redesign snapshots: build-input archiving, verification, and isolated preview."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import re
import shutil
import socket
import threading
import time
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    default_archives_dir,
    now_iso,
    redact_text,
    run_cmd,
)
from .preview import (
    CONTAINER_NAME,
    DEFAULT_PREVIEW_URL,
    _docker_prereq_failure,
    inspect_docker_environment,
)
from .status import _collect_git_status

DEFAULT_SNAPSHOT_PORT = 18808
RESERVED_PREVIEW_PORTS = frozenset({8080, 8081})
SNAPSHOT_ROLE_LABEL = "com.team-blog.role=snapshot-preview"

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SHA_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+)$")

_ROOT_BUILD_FILES: tuple[str, ...] = (
    "Dockerfile",
    ".dockerignore",
    "Caddyfile",
    "package.json",
    "package-lock.json",
    "astro.config.mjs",
    "tsconfig.json",
)

_SOUP_POT_ROOT_FILES: tuple[str, ...] = (
    "assets/design/soup-pot/motion.js",
    "assets/design/soup-pot/playback.json",
    "assets/design/soup-pot/source.svg",
    "assets/design/soup-pot/simmer.css",
)

_EXCLUDED_DIR_NAMES = frozenset(
    {
        "node_modules",
        ".venv",
        "dist",
        ".astro",
        ".git",
        "__pycache__",
        ".ruff_cache",
        "drive-staging",
    }
)

_HEAVY_RAW_SUFFIXES = frozenset(
    {
        ".mp4",
        ".mov",
        ".mkv",
        ".avi",
        ".wav",
        ".flac",
        ".psd",
        ".ai",
        ".zip",
        ".tar",
        ".gz",
        ".7z",
        ".rar",
    }
)

_SECRET_FILE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\.env(?:\..+)?$", re.IGNORECASE),
    re.compile(r"\.(?:key|pem|p12|pfx|jks|secret)$", re.IGNORECASE),
    re.compile(r"^(?:id_rsa|id_ed25519|id_ecdsa)(?:\..+)?$", re.IGNORECASE),
    re.compile(r"credentials", re.IGNORECASE),
)


def _is_secret_or_excluded_name(name: str) -> bool:
    if name == ".DS_Store":
        return True
    suffix = Path(name).suffix.lower()
    if suffix in _HEAVY_RAW_SUFFIXES:
        return True
    return any(pat.search(name) for pat in _SECRET_FILE_PATTERNS)


def _is_within_root(path: Path, root: Path) -> bool:
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def collect_build_input_files(
    repo_root: Path,
) -> tuple[list[Path], list[str], list[str]]:
    """Collect workspace files matching the Docker build-input whitelist.

    Includes uncommitted and untracked build inputs while excluding secrets,
    real env files, dependency directories, heavy raw assets, and symlinks
    escaping the repository root.
    """
    root = repo_root.resolve()
    included: list[Path] = []
    seen: set[str] = set()
    excluded_symlinks: list[str] = []
    excluded_files: list[str] = []

    def _consider_file(candidate: Path) -> None:
        rel_str = candidate.relative_to(root).as_posix()
        if rel_str in seen:
            return
        if _is_secret_or_excluded_name(candidate.name):
            excluded_files.append(rel_str)
            return
        if candidate.is_symlink():
            if not _is_within_root(candidate, root):
                excluded_symlinks.append(rel_str)
                return
            resolved = candidate.resolve(strict=True)
            if not resolved.is_file():
                excluded_symlinks.append(rel_str)
                return
        elif not candidate.is_file():
            return
        seen.add(rel_str)
        included.append(candidate)

    for rel in (*_ROOT_BUILD_FILES, *_SOUP_POT_ROOT_FILES):
        p = root / rel
        if p.exists() or p.is_symlink():
            _consider_file(p)

    # assets/design/soup-pot/scene/* (direct files, matching .dockerignore)
    scene_dir = root / "assets" / "design" / "soup-pot" / "scene"
    if scene_dir.is_dir() and not scene_dir.is_symlink():
        for entry in sorted(scene_dir.iterdir()):
            _consider_file(entry)

    # Recursive walk over whitelisted build trees (src/ and public/)
    for tree_name in ("src", "public"):
        tree_root = root / tree_name
        if not tree_root.exists() or tree_root.is_symlink():
            if tree_root.is_symlink() and not _is_within_root(tree_root, root):
                excluded_symlinks.append(tree_name)
            continue
        for dirpath, dirnames, filenames in os.walk(tree_root, followlinks=False):
            current_dir = Path(dirpath)
            # Prune excluded dirs and symlink dirs
            kept_dirs: list[str] = []
            for dname in sorted(dirnames):
                sub = current_dir / dname
                rel_sub = sub.relative_to(root).as_posix()
                if dname in _EXCLUDED_DIR_NAMES or rel_sub.startswith("assets/music/originals"):
                    continue
                if sub.is_symlink():
                    if not _is_within_root(sub, root):
                        excluded_symlinks.append(rel_sub)
                    continue
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                _consider_file(current_dir / fname)

    included.sort(key=lambda p: p.relative_to(root).as_posix())
    return included, sorted(set(excluded_symlinks)), sorted(set(excluded_files))


def _write_source_zip(repo_root: Path, files: list[Path], zip_path: Path) -> int:
    root = repo_root.resolve()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in files:
            arcname = file_path.relative_to(root).as_posix()
            zf.write(file_path, arcname=arcname)
    return len(files)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def generate_sha256sums(archive_dir: Path) -> tuple[Path, int]:
    """Generate SHA256SUMS for every regular file in archive_dir except SHA256SUMS itself."""
    root = archive_dir.resolve()
    entries: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            rel = fpath.relative_to(root).as_posix()
            if rel == "SHA256SUMS":
                continue
            if fpath.is_file() and not fpath.is_symlink():
                entries.append(f"{_sha256_file(fpath)}  {rel}")
    sums_path = root / "SHA256SUMS"
    sums_path.write_text("\n".join(entries) + ("\n" if entries else ""), encoding="utf-8")
    return sums_path, len(entries)


def _validate_snapshot_name(name: str) -> str:
    cleaned = name.strip()
    if not _NAME_RE.match(cleaned):
        raise ValueError(
            f"无效存档名称 `{name}`；仅允许小写字母、数字、连字符和下划线（须以字母或数字开头）。"
        )
    return cleaned


def _create_unique_archive_dir(repo_root: Path, name: str) -> Path:
    archives_root = default_archives_dir(repo_root)
    archives_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}-{name}"
    candidate = archives_root / base
    idx = 1
    while candidate.exists():
        candidate = archives_root / f"{base}-{idx}"
        idx += 1
    candidate.mkdir(parents=True, exist_ok=False)
    return candidate


def _inspect_running_container_metadata(repo_root: Path) -> dict[str, Any]:
    env = inspect_docker_environment(repo_root)
    target = env.target_container
    if not env.docker_running or target is None:
        return {
            "docker_running": env.docker_running,
            "present": False,
            "running": False,
            "name": CONTAINER_NAME,
            "image_ref": None,
            "image_id": None,
            "image_created_at": None,
            "preview_url": None,
        }

    insp = run_cmd(
        ["docker", "inspect", CONTAINER_NAME, "--format", "{{.Image}}\t{{.Config.Image}}"],
        timeout=5.0,
    )
    image_id: str | None = None
    image_ref: str | None = target.image
    if insp.ok and insp.stdout.strip():
        parts = insp.stdout.strip().split("\t", 1)
        image_id = parts[0].strip() or None
        if len(parts) > 1 and parts[1].strip():
            image_ref = parts[1].strip()

    image_created_at: str | None = None
    if image_id:
        img_insp = run_cmd(
            ["docker", "image", "inspect", image_id, "--format", "{{.Created}}"],
            timeout=5.0,
        )
        if img_insp.ok and img_insp.stdout.strip():
            image_created_at = img_insp.stdout.strip()

    return {
        "docker_running": True,
        "present": True,
        "running": target.is_running,
        "state": target.state,
        "name": target.name,
        "image_ref": image_ref,
        "image_id": image_id,
        "image_created_at": image_created_at,
        "preview_url": env.preview_url,
    }


def _parse_iso_ts(value: str | None) -> float | None:
    if not value:
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    # Trim nanoseconds to microseconds for Python fromisoformat
    raw = re.sub(r"(\.\d{6})\d+", r"\1", raw)
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _discover_site_pages(site_dir: Path) -> list[str]:
    if not site_dir.is_dir():
        return []
    pages: list[str] = []
    for path in sorted(site_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(site_dir).as_posix()
        if rel == "index.html":
            pages.append("/")
        elif rel.endswith("/index.html"):
            pages.append("/" + rel[: -len("index.html")])
        elif rel in {"404.html", "rss.xml"}:
            pages.append("/" + rel)
    return sorted(set(pages))


def _copy_site_from_container(container_name: str, dest_site_dir: Path) -> tuple[bool, str | None]:
    dest_site_dir.mkdir(parents=True, exist_ok=True)
    res = run_cmd(["docker", "cp", f"{container_name}:/srv/.", str(dest_site_dir)], timeout=60.0)
    if not res.ok:
        detail = redact_text((res.stderr or res.error or "").strip())
        return False, detail or f"docker cp 失败（退出码 {res.returncode}）"
    return True, None


def _build_isolated_site(
    repo_root: Path, dest_site_dir: Path
) -> tuple[bool, dict[str, Any], str | None]:
    """Build static site in a temporary Docker image without touching team-blog-local or 8080."""
    stamp = datetime.now().astimezone().strftime("%Y%m%d%H%M%S")
    tmp_tag = f"team-blog-snapshot-tmp:{stamp}"
    tmp_container = f"team-blog-snapshot-extract-{stamp}"

    build_res = run_cmd(["docker", "build", "-t", tmp_tag, "."], cwd=repo_root, timeout=300.0)
    if not build_res.ok:
        detail = redact_text(
            (build_res.stderr or build_res.stdout or build_res.error or "").strip()
        )
        return (
            False,
            {},
            f"临时镜像构建失败：{detail.splitlines()[-1] if detail else build_res.returncode}",
        )

    image_id: str | None = None
    id_res = run_cmd(["docker", "image", "inspect", tmp_tag, "--format", "{{.Id}}"], timeout=5.0)
    if id_res.ok:
        image_id = id_res.stdout.strip() or None

    try:
        create_res = run_cmd(["docker", "create", "--name", tmp_container, tmp_tag], timeout=20.0)
        if not create_res.ok:
            return False, {}, f"创建临时导出容器失败：{create_res.stderr.strip()}"
        ok, err = _copy_site_from_container(tmp_container, dest_site_dir)
        if not ok:
            return False, {}, err
        return True, {"image_ref": tmp_tag, "image_id": image_id}, None
    finally:
        run_cmd(["docker", "rm", "-f", tmp_container], timeout=15.0)
        run_cmd(["docker", "rmi", "-f", tmp_tag], timeout=15.0)


def _serve_local_dir_temporarily(site_dir: Path) -> tuple[http.server.ThreadingHTTPServer, str]:
    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(site_dir), **kwargs)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


def _resolve_archive_dir(repo_root: Path, target: str) -> Path:
    raw = target.strip()
    if not raw:
        raise ValueError("存档标识不能为空。")
    direct = Path(raw)
    if direct.is_absolute() or os.sep in raw or (os.altsep and os.altsep in raw):
        return direct.resolve()
    if raw in {".", ".."} or ".." in raw:
        raise ValueError(f"非法的存档标识：`{target}`")
    archives_root = default_archives_dir(repo_root).resolve()
    candidate = (archives_root / raw).resolve()
    try:
        candidate.relative_to(archives_root)
    except ValueError as exc:
        raise ValueError(f"非法的存档标识：`{target}`") from exc
    return candidate


def _extract_legacy_commit(archive_dir: Path, manifest: dict[str, Any]) -> str:
    git_info = manifest.get("git")
    if isinstance(git_info, dict) and git_info.get("commit"):
        return str(git_info["commit"])
    if manifest.get("commit"):
        return str(manifest["commit"])
    for fname in ("base-commit.txt", "HEAD"):
        fpath = archive_dir / fname
        if fpath.is_file():
            try:
                text = fpath.read_text(encoding="utf-8").strip()
                if text:
                    return text[:12]
            except OSError:
                pass
    return "未知"


def _archive_components(archive_dir: Path) -> dict[str, Any]:
    source_kind: str | None = None
    if (archive_dir / "source.zip").is_file():
        source_kind = "source.zip"
    elif (archive_dir / "source").is_dir():
        source_kind = "source/"
    elif (archive_dir / "inputs").is_dir():
        source_kind = "inputs/"

    shots_dir = archive_dir / "screenshots"
    shot_count = len(list(shots_dir.glob("*.png"))) if shots_dir.is_dir() else 0
    return {
        "source": source_kind,
        "has_source": source_kind is not None,
        "has_site": (archive_dir / "site").is_dir(),
        "has_screenshots": shots_dir.is_dir() and shot_count > 0,
        "screenshot_count": shot_count,
        "has_manifest": (archive_dir / "manifest.json").is_file(),
        "has_sha256sums": (archive_dir / "SHA256SUMS").is_file(),
    }


def create_snapshot(
    repo_root: Path,
    name: str,
    *,
    base_url: str = DEFAULT_PREVIEW_URL,
    site_source: str = "auto",
    site_dir: Path | None = None,
    skip_screenshots: bool = False,
) -> CommandResult:
    """Create a verified layout snapshot in ../blog-archives/<timestamp>-<name>/."""
    try:
        clean_name = _validate_snapshot_name(name)
    except ValueError as exc:
        return CommandResult(
            ok=False,
            summary=f"参数错误：{exc}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": str(exc)}],
        )

    if site_source not in {"auto", "container", "build", "dir"}:
        return CommandResult(
            ok=False,
            summary=f"无效的 --site-source：`{site_source}`（可选 auto / container / build / dir）",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": f"无效的 site_source: {site_source}"}],
        )

    # Pre-flight Docker check before creating an archive directory when Docker is required.
    if site_dir is None and site_source != "dir":
        env = inspect_docker_environment(repo_root)
        prereq_err = _docker_prereq_failure(env, require_compose=False)
        if prereq_err is not None:
            return prereq_err

    archive_dir = _create_unique_archive_dir(repo_root, clean_name)
    checks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    missing_components: list[str] = []

    # 1. Collect build-input whitelist & write source.zip
    git_ok, git_data, git_err = _collect_git_status(repo_root)
    if not git_ok:
        git_data = {
            "branch": "未知",
            "head": "未知",
            "staged_count": 0,
            "unstaged_count": 0,
            "untracked_count": 0,
            "staged": [],
            "unstaged": [],
            "untracked": [],
        }

    diff_stat_res = run_cmd(["git", "diff", "--stat"], cwd=repo_root, timeout=10.0)
    diff_stat_summary = (
        diff_stat_res.stdout.strip().splitlines()[-1]
        if (diff_stat_res.ok and diff_stat_res.stdout.strip())
        else ""
    )

    build_files, excluded_symlinks, excluded_files = collect_build_input_files(repo_root)
    root_resolved = repo_root.resolve()
    dirty_paths = set(git_data.get("staged", [])) | set(git_data.get("unstaged", []))
    untracked_prefixes = tuple(git_data.get("untracked", []))
    included_uncommitted: list[str] = []
    latest_input_mtime = 0.0
    for fpath in build_files:
        rel = fpath.relative_to(root_resolved).as_posix()
        try:
            latest_input_mtime = max(latest_input_mtime, fpath.stat().st_mtime)
        except OSError:
            pass
        if rel in dirty_paths or any(
            rel == u.rstrip("/") or rel.startswith(u.rstrip("/") + "/") for u in untracked_prefixes
        ):
            included_uncommitted.append(rel)

    source_zip_path = archive_dir / "source.zip"
    file_count = _write_source_zip(repo_root, build_files, source_zip_path)
    checks.append(
        {
            "name": "source_archive",
            "status": "passed" if file_count > 0 else "failed",
            "file_count": file_count,
            "included_uncommitted_count": len(included_uncommitted),
            "excluded_symlinks": excluded_symlinks,
            "excluded_files_count": len(excluded_files),
        }
    )
    if file_count == 0:
        missing_components.append("source.zip")
        errors.append({"check": "source_archive", "message": "未收集到任何构建输入源码文件。"})

    # 2. Distinguish workspace source vs running container & extract site/
    container_meta = _inspect_running_container_metadata(repo_root)
    site_dest = archive_dir / "site"
    resolved_build_source = ""
    effective_image_id = container_meta.get("image_id")
    effective_image_ref = container_meta.get("image_ref")
    source_matches_container: bool | str = "unknown"
    source_container_note = "无法比对工作区源码与容器构建时间。"

    if site_dir is not None or site_source == "dir":
        if site_dir is None or not site_dir.is_dir():
            missing_components.append("site/")
            errors.append(
                {
                    "check": "site_export",
                    "message": f"指定的静态站点目录不存在：{site_dir}",
                    "next_step": "传入存在的 `--site-dir` 目录，或使用默认容器导出。",
                }
            )
            resolved_build_source = "local_dir"
        else:
            shutil.copytree(site_dir, site_dest)
            resolved_build_source = "local_dir"
            source_matches_container = "unknown"
            source_container_note = (
                f"site/ 来自本地指定目录 {site_dir.resolve()}，未覆盖任何运行中容器。"
            )
            checks.append({"name": "site_export", "status": "passed", "source": "local_dir"})
    elif site_source == "build":
        ok_build, build_meta, build_err = _build_isolated_site(repo_root, site_dest)
        resolved_build_source = "isolated_build"
        if ok_build:
            effective_image_id = build_meta.get("image_id")
            effective_image_ref = build_meta.get("image_ref")
            source_matches_container = True
            source_container_note = (
                "site/ 由当前工作区源码在独立临时镜像中构建，未覆盖已有 8080 预览容器。"
            )
            checks.append({"name": "site_export", "status": "passed", "source": "isolated_build"})
        else:
            missing_components.append("site/")
            checks.append({"name": "site_export", "status": "failed", "source": "isolated_build"})
            errors.append(
                {
                    "check": "site_export",
                    "message": build_err or "独立构建静态站点失败。",
                    "next_step": "确认 Docker 正在运行并排查构建报错；残缺存档不可用于回滚。",
                }
            )
    else:
        # auto / container: export from existing running/stopped team-blog-local without overwriting it
        if not container_meta["present"]:
            missing_components.append("site/")
            resolved_build_source = "running_container"
            checks.append(
                {"name": "site_export", "status": "failed", "reason": "容器 team-blog-local 不存在"}
            )
            errors.append(
                {
                    "check": "site_export",
                    "message": f"未找到已运行的预览容器 `{CONTAINER_NAME}`，且未指定 `--site-source build`。",
                    "next_step": "请先运行 `./scripts/blog preview` 启动预览，或使用 `--site-source build` 从当前源码独立构建存档。",
                }
            )
        else:
            ok_cp, cp_err = _copy_site_from_container(CONTAINER_NAME, site_dest)
            resolved_build_source = "running_container"
            img_ts = _parse_iso_ts(container_meta.get("image_created_at"))
            if included_uncommitted:
                source_matches_container = False
                source_container_note = (
                    f"当前工作区有 {len(included_uncommitted)} 个未提交/未跟踪构建文件，"
                    "与已运行容器镜像可能不一致；按约定未覆盖旧预览，site/ 与截图取自已运行容器。"
                )
            elif img_ts is not None and latest_input_mtime > img_ts + 2.0:
                source_matches_container = False
                source_container_note = (
                    "工作区存在晚于已运行容器镜像构建时间的源码文件，来源可能不一致；"
                    "按约定未覆盖旧预览，site/ 与截图取自已运行容器。"
                )
            elif img_ts is not None:
                source_matches_container = True
                source_container_note = "当前工作区构建输入与已运行容器镜像构建时间一致。"

            if ok_cp:
                checks.append(
                    {
                        "name": "site_export",
                        "status": "passed",
                        "source": "running_container",
                        "source_matches_container": source_matches_container,
                    }
                )
            else:
                missing_components.append("site/")
                checks.append({"name": "site_export", "status": "failed"})
                errors.append(
                    {
                        "check": "site_export",
                        "message": cp_err or "从预览容器复制 /srv 静态产物失败。",
                    }
                )

    site_pages = _discover_site_pages(site_dest)

    # 3. Capture deterministic desktop/mobile day/night screenshots into archive_dir/screenshots/
    shots_dir = archive_dir / "screenshots"
    screenshots_meta: dict[str, Any] = {
        "captured": False,
        "deterministic": True,
        "full_page": True,
        "count": 0,
        "browser": "未知",
        "base_url": base_url,
        "files": [],
    }
    if skip_screenshots:
        missing_components.append("screenshots/")
        checks.append(
            {
                "name": "screenshots",
                "status": "skipped",
                "reason": "用户显式指定 --skip-screenshots",
            }
        )
    elif "site/" in missing_components:
        missing_components.append("screenshots/")
        checks.append(
            {"name": "screenshots", "status": "skipped", "reason": "site/ 导出失败，已跳过截图"}
        )
    else:
        from .screenshot import capture_screenshots

        temp_server: http.server.ThreadingHTTPServer | None = None
        shot_base_url = base_url
        try:
            if resolved_build_source in {"isolated_build", "local_dir"}:
                temp_server, shot_base_url = _serve_local_dir_temporarily(site_dest)
            shots_dir.mkdir(parents=True, exist_ok=True)
            shot_res = capture_screenshots(
                repo_root,
                base_url=shot_base_url,
                page=None,
                all_mode=False,
                theme="both",
                output_dir=shots_dir,
                full_page=True,
            )
            if shot_res.ok:
                shots_list = shot_res.data.get("shots", [])
                screenshots_meta = {
                    "captured": True,
                    "deterministic": True,
                    "full_page": True,
                    "count": len(shots_list),
                    "browser": shot_res.data.get("browser", {}),
                    "base_url": shot_base_url
                    if temp_server is None
                    else f"isolated:{archive_dir.name}/site",
                    "report": "screenshots/report.json",
                    "files": [
                        Path(s["file"]).relative_to(archive_dir).as_posix()
                        for s in shots_list
                        if s.get("file")
                    ],
                }
                checks.append(
                    {
                        "name": "screenshots",
                        "status": "passed",
                        "count": len(shots_list),
                    }
                )
            else:
                missing_components.append("screenshots/")
                checks.append(
                    {"name": "screenshots", "status": "failed", "detail": shot_res.summary}
                )
                errors.append(
                    {
                        "check": "screenshots",
                        "message": f"存档截图失败：{shot_res.summary}",
                        "next_step": (
                            shot_res.errors[0].get("next_step", "排查截图报错后重新存档。")
                            if shot_res.errors
                            else "排查截图报错后重新存档。"
                        ),
                    }
                )
        finally:
            if temp_server is not None:
                temp_server.shutdown()
                temp_server.server_close()

    # 4. Write manifest.json
    complete = len(missing_components) == 0 and len(errors) == 0
    manifest_payload: dict[str, Any] = {
        "schema_version": 1,
        "id": archive_dir.name,
        "name": clean_name,
        "created_at": now_iso(),
        "complete": complete,
        "missing_components": missing_components,
        "git": {
            "branch": git_data.get("branch", "未知"),
            "commit": git_data.get("head", "未知"),
            "dirty": bool(
                git_data.get("staged_count", 0)
                or git_data.get("unstaged_count", 0)
                or git_data.get("untracked_count", 0)
            ),
            "staged_count": git_data.get("staged_count", 0),
            "unstaged_count": git_data.get("unstaged_count", 0),
            "untracked_count": git_data.get("untracked_count", 0),
            "diff_stat": diff_stat_summary or ("clean" if not git_err else "未知"),
        },
        "source": {
            "archive": "source.zip",
            "file_count": file_count,
            "included_uncommitted_files": included_uncommitted,
            "excluded_symlinks": excluded_symlinks,
            "excluded_files_count": len(excluded_files),
        },
        "build_source": resolved_build_source,
        "container": {
            "name": container_meta.get("name"),
            "state": container_meta.get("state", "not_found"),
            "image_ref": effective_image_ref or "未知",
            "image_id": effective_image_id or "未知",
            "image_created_at": container_meta.get("image_created_at") or "未知",
            "preview_url": container_meta.get("preview_url") or base_url,
        },
        "source_matches_container": source_matches_container,
        "source_container_note": source_container_note,
        "pages": site_pages,
        "screenshots": screenshots_meta,
    }
    manifest_path = archive_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # 5. Generate SHA256SUMS and self-verify
    sums_path, hashed_count = generate_sha256sums(archive_dir)
    verify_res = verify_snapshot(repo_root, str(archive_dir))
    checks.append(
        {
            "name": "sha256_verify",
            "status": "passed" if verify_res.data.get("sha256_ok", False) else "failed",
            "hashed_files": hashed_count,
        }
    )
    if not verify_res.data.get("sha256_ok", False):
        errors.append(
            {
                "check": "sha256_verify",
                "message": "存档生成后的 SHA-256 自检未通过，不可作为回滚依据。",
            }
        )

    final_ok = complete and verify_res.ok
    if final_ok:
        summary = (
            f"存档已创建并校验通过：{archive_dir.name}（源码 {file_count} 文件、页面 {len(site_pages)} 个、"
            f"截图 {screenshots_meta['count']} 张、SHA-256 {hashed_count} 项）"
        )
    else:
        missing_str = "、".join(missing_components) if missing_components else "校验异常"
        summary = f"存档不完整（{archive_dir.name}，缺失/异常：{missing_str}），不能作为回滚依据。"
    return CommandResult(
        ok=final_ok,
        summary=summary,
        exit_code=EXIT_OK if final_ok else EXIT_FAIL,
        checks=checks,
        artifacts=[
            {"type": "archive_dir", "path": str(archive_dir)},
            {"type": "manifest", "path": str(manifest_path)},
            {"type": "sha256sums", "path": str(sums_path)},
        ],
        errors=errors,
        data={
            "id": archive_dir.name,
            "path": str(archive_dir),
            "complete": complete,
            "missing_components": missing_components,
            "source_matches_container": source_matches_container,
            "source_container_note": source_container_note,
            "manifest": manifest_payload,
        },
    )


def list_snapshots(repo_root: Path) -> CommandResult:
    """List all archives under ../blog-archives/, compatible with historical formats."""
    archives_root = default_archives_dir(repo_root)
    if not archives_root.is_dir():
        return CommandResult(
            ok=True,
            summary=f"未发现存档目录（{archives_root}），尚无历史存档。",
            exit_code=EXIT_OK,
            checks=[{"name": "archives_dir", "status": "skipped", "reason": "目录不存在"}],
            data={"archives_dir": str(archives_root), "count": 0, "snapshots": []},
        )

    dirs = [e for e in archives_root.iterdir() if e.is_dir() and not e.name.startswith(".")]
    dirs.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)

    snapshots: list[dict[str, Any]] = []
    for d in dirs:
        manifest: dict[str, Any] = {}
        manifest_path = d / "manifest.json"
        if manifest_path.is_file():
            try:
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    manifest = raw
            except (OSError, json.JSONDecodeError):
                manifest = {}

        comps = _archive_components(d)
        created_at = manifest.get("created_at")
        if not created_at:
            try:
                created_at = (
                    datetime.fromtimestamp(d.stat().st_mtime)
                    .astimezone()
                    .isoformat(timespec="seconds")
                )
            except OSError:
                created_at = "未知"
        branch = (
            manifest.get("git", {}).get("branch", "未知")
            if isinstance(manifest.get("git"), dict)
            else "未知"
        )
        commit = _extract_legacy_commit(d, manifest)
        complete_val = manifest.get("complete")
        if complete_val is None:
            complete_str: bool | str = "未知"
        else:
            complete_str = bool(complete_val)

        snapshots.append(
            {
                "id": d.name,
                "path": str(d),
                "created_at": created_at,
                "branch": branch,
                "commit": commit,
                "complete": complete_str,
                "source_matches_container": manifest.get("source_matches_container", "未知"),
                "components": comps,
            }
        )

    return CommandResult(
        ok=True,
        summary=f"共发现 {len(snapshots)} 个存档目录（{archives_root}）。",
        exit_code=EXIT_OK,
        checks=[{"name": "archives_dir", "status": "passed", "count": len(snapshots)}],
        data={
            "archives_dir": str(archives_root),
            "count": len(snapshots),
            "snapshots": snapshots,
        },
    )


def verify_snapshot(repo_root: Path, target: str) -> CommandResult:
    """Verify archive completeness, manifest metadata, and SHA256SUMS integrity."""
    try:
        archive_dir = _resolve_archive_dir(repo_root, target)
    except ValueError as exc:
        return CommandResult(
            ok=False,
            summary=f"参数错误：{exc}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": str(exc)}],
        )

    if not archive_dir.is_dir():
        return CommandResult(
            ok=False,
            summary=f"未找到存档目录：{archive_dir}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "archive_exists", "status": "failed", "path": str(archive_dir)}],
            errors=[
                {
                    "check": "archive_exists",
                    "message": f"存档 `{target}` 不存在。",
                    "next_step": "运行 `./scripts/blog snapshot list` 查看可用存档。",
                }
            ],
        )

    checks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    comps = _archive_components(archive_dir)

    missing_items: list[str] = []
    if not comps["has_source"]:
        missing_items.append("source.zip / source/")
    if not comps["has_site"]:
        missing_items.append("site/")
    if not comps["has_sha256sums"]:
        missing_items.append("SHA256SUMS")

    # Manifest check (optional for historical archives)
    manifest: dict[str, Any] = {}
    manifest_path = archive_dir / "manifest.json"
    is_modern_archive = False
    if manifest_path.is_file():
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("manifest.json 顶层必须为对象")
            manifest = raw
            is_modern_archive = "schema_version" in manifest
            if manifest.get("complete") is False:
                manifest_missing = manifest.get("missing_components") or []
                for m in manifest_missing:
                    if m not in missing_items:
                        missing_items.append(str(m))
                errors.append(
                    {
                        "check": "manifest",
                        "message": f"manifest.json 标记该存档不完整（缺失：{', '.join(map(str, manifest_missing)) or '未知'}），不可作为回滚依据。",
                    }
                )
            checks.append(
                {
                    "name": "manifest",
                    "status": "passed" if manifest.get("complete", True) else "failed",
                    "commit": _extract_legacy_commit(archive_dir, manifest),
                    "complete": manifest.get("complete", "未知"),
                }
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            checks.append({"name": "manifest", "status": "failed", "detail": str(exc)})
            errors.append({"check": "manifest", "message": f"manifest.json 损坏或无法解析：{exc}"})
    else:
        checks.append(
            {
                "name": "manifest",
                "status": "skipped",
                "reason": "历史存档缺少 manifest.json，元数据字段按未知展示",
            }
        )

    # SHA256SUMS verification
    sums_path = archive_dir / "SHA256SUMS"
    sha_ok = False
    verified_count = 0
    mismatches: list[str] = []
    missing_files: list[str] = []
    invalid_paths: list[str] = []
    extra_files: list[str] = []

    if not sums_path.is_file():
        checks.append({"name": "sha256sums", "status": "failed", "reason": "缺少 SHA256SUMS"})
        errors.append(
            {
                "check": "sha256sums",
                "message": "缺少 SHA256SUMS 文件，无法校验存档完整性，不能作为回滚依据。",
            }
        )
    else:
        recorded_relpaths: set[str] = set()
        root_resolved = archive_dir.resolve()
        lines = [
            line.strip()
            for line in sums_path.read_text(encoding="utf-8", errors="replace").splitlines()
            if line.strip()
        ]
        for line in lines:
            match = _SHA_LINE_RE.match(line)
            if not match:
                invalid_paths.append(line[:80])
                continue
            expected_hex = match.group(1).lower()
            rel_raw = match.group(2).strip().lstrip("./")
            candidate = (root_resolved / rel_raw).resolve()
            try:
                rel_clean = candidate.relative_to(root_resolved).as_posix()
            except ValueError:
                invalid_paths.append(rel_raw)
                continue

            recorded_relpaths.add(rel_clean)
            if not candidate.is_file():
                missing_files.append(rel_clean)
                continue
            actual_hex = _sha256_file(candidate)
            if actual_hex != expected_hex:
                mismatches.append(rel_clean)
            else:
                verified_count += 1

        # For T3 structured archives, detect unexpected extra files added after archiving.
        if is_modern_archive:
            for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
                dirnames.sort()
                for fname in sorted(filenames):
                    fpath = Path(dirpath) / fname
                    rel = fpath.relative_to(root_resolved).as_posix()
                    if rel == "SHA256SUMS":
                        continue
                    if rel not in recorded_relpaths:
                        extra_files.append(rel)

        sha_ok = (
            len(lines) > 0
            and len(mismatches) == 0
            and len(missing_files) == 0
            and len(invalid_paths) == 0
            and len(extra_files) == 0
        )
        checks.append(
            {
                "name": "sha256sums",
                "status": "passed" if sha_ok else "failed",
                "verified_files": verified_count,
                "mismatches": mismatches,
                "missing_files": missing_files,
                "extra_files": extra_files,
                "invalid_entries": invalid_paths,
            }
        )
        if not sha_ok:
            parts: list[str] = []
            if mismatches:
                parts.append(f"哈希不匹配 {len(mismatches)} 个（如 {mismatches[0]}）")
            if missing_files:
                parts.append(f"缺失文件 {len(missing_files)} 个（如 {missing_files[0]}）")
            if extra_files:
                parts.append(f"存在未记录的额外文件 {len(extra_files)} 个（如 {extra_files[0]}）")
            if invalid_paths:
                parts.append(f"非法路径条目 {len(invalid_paths)} 条")
            if len(lines) == 0:
                parts.append("SHA256SUMS 为空")
            errors.append(
                {
                    "check": "sha256sums",
                    "message": "SHA-256 校验失败：" + "；".join(parts) + "。切勿将其作为回滚依据。",
                }
            )

    if missing_items and not any(e["check"] == "components" for e in errors):
        checks.append(
            {
                "name": "components",
                "status": "failed"
                if not comps["has_site"] or not comps["has_source"]
                else "passed",
                "missing": missing_items,
                "components": comps,
            }
        )
        if not comps["has_site"] or not comps["has_source"]:
            errors.append(
                {
                    "check": "components",
                    "message": f"存档缺少关键组成：{', '.join(missing_items)}，不能作为回滚依据。",
                }
            )
    else:
        checks.append({"name": "components", "status": "passed", "components": comps})

    ok = sha_ok and len(errors) == 0
    summary = (
        f"存档校验通过：{archive_dir.name}（已核验 {verified_count} 个文件，源码格式 {comps['source'] or '未知'}）"
        if ok
        else f"存档校验失败：{archive_dir.name}（发现 {len(errors)} 项问题，不可作为回滚依据）"
    )
    return CommandResult(
        ok=ok,
        summary=summary,
        exit_code=EXIT_OK if ok else EXIT_FAIL,
        checks=checks,
        errors=errors,
        data={
            "id": archive_dir.name,
            "path": str(archive_dir),
            "commit": _extract_legacy_commit(archive_dir, manifest),
            "sha256_ok": sha_ok,
            "verified_files": verified_count,
            "mismatches": mismatches,
            "missing_files": missing_files,
            "extra_files": extra_files,
            "components": comps,
        },
    )


def _snapshot_container_name(port: int) -> str:
    return f"team-blog-snapshot-{port}"


def _is_port_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def _prepare_caddyfile_for_archive(repo_root: Path, archive_dir: Path) -> tuple[Path, Path | None]:
    """Return (caddyfile_path, optional_temp_dir_to_keep_or_None)."""
    for candidate in (
        archive_dir / "source" / "Caddyfile",
        archive_dir / "Caddyfile",
    ):
        if candidate.is_file():
            return candidate, None

    source_zip = archive_dir / "source.zip"
    if source_zip.is_file():
        try:
            with zipfile.ZipFile(source_zip, "r") as zf:
                if "Caddyfile" in zf.namelist():
                    # Store under ../blog-reports/ (shared with Docker/Colima VM) without modifying the archive.
                    cache_dir = repo_root.parent / "blog-reports" / ".snapshot-caddy"
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    extracted = cache_dir / f"{archive_dir.name}-Caddyfile"
                    extracted.write_bytes(zf.read("Caddyfile"))
                    return extracted, None
        except (OSError, zipfile.BadZipFile):
            pass

    return repo_root / "Caddyfile", None


def preview_snapshot(
    repo_root: Path,
    target: str | None = None,
    *,
    port: int = DEFAULT_SNAPSHOT_PORT,
    stop: bool = False,
) -> CommandResult:
    """Start or stop an isolated read-only Caddy container on loopback for a historical archive."""
    if port in RESERVED_PREVIEW_PORTS or port < 1024 or port > 65535:
        return CommandResult(
            ok=False,
            summary=f"不允许使用端口 {port}：历史预览禁止占用 8080/8081 且须使用 1024–65535 端口。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[
                {
                    "check": "port",
                    "message": f"非法历史预览端口：{port}（8080/8081 保留给主站与提案预览）",
                    "next_step": f"请使用默认端口 {DEFAULT_SNAPSHOT_PORT} 或其他未占用高端口。",
                }
            ],
        )

    env = inspect_docker_environment(repo_root)
    prereq_err = _docker_prereq_failure(env, require_compose=False)
    if prereq_err is not None:
        return prereq_err

    cname = _snapshot_container_name(port)

    # Check if container with cname exists and whether it belongs to snapshot-preview
    insp = run_cmd(
        ["docker", "inspect", cname, "--format", "{{.State.Status}}\t{{json .Config.Labels}}"],
        timeout=5.0,
    )
    existing_owned = False
    existing_present = False
    if insp.ok and insp.stdout.strip():
        existing_present = True
        parts = insp.stdout.strip().split("\t", 1)
        if len(parts) == 2:
            try:
                labels = json.loads(parts[1])
                if (
                    isinstance(labels, dict)
                    and labels.get("com.team-blog.role") == "snapshot-preview"
                ):
                    existing_owned = True
            except json.JSONDecodeError:
                pass

    if existing_present and not existing_owned:
        return CommandResult(
            ok=False,
            summary=f"容器 `{cname}` 不是由历史预览创建的，已中止操作。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "ownership", "message": f"同名容器 `{cname}` 归属不符。"}],
        )

    if stop:
        if not existing_present:
            return CommandResult(
                ok=True,
                summary=f"历史预览容器 `{cname}` 未运行，无需停止。",
                exit_code=EXIT_OK,
                checks=[
                    {"name": "snapshot_preview_stop", "status": "skipped", "reason": "容器不存在"}
                ],
                data={"container": cname, "port": port, "state": "not_found"},
            )
        stop_res = run_cmd(["docker", "rm", "-f", cname], timeout=20.0)
        if not stop_res.ok:
            return CommandResult(
                ok=False,
                summary=f"停止历史预览容器 `{cname}` 失败。",
                exit_code=EXIT_FAIL,
                errors=[{"check": "docker_rm", "message": redact_text(stop_res.stderr.strip())}],
            )
        return CommandResult(
            ok=True,
            summary=f"已停止历史预览容器 `{cname}`（8080/8081 不受影响）。",
            exit_code=EXIT_OK,
            checks=[{"name": "snapshot_preview_stop", "status": "passed", "container": cname}],
            data={"container": cname, "port": port, "state": "stopped"},
        )

    if not target:
        return CommandResult(
            ok=False,
            summary="请指定要预览的存档 ID（或传 `--stop` 停止历史预览）。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": "缺少存档 ID"}],
        )

    try:
        archive_dir = _resolve_archive_dir(repo_root, target)
    except ValueError as exc:
        return CommandResult(
            ok=False,
            summary=f"参数错误：{exc}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": str(exc)}],
        )

    site_dir = archive_dir / "site"
    if not site_dir.is_dir():
        return CommandResult(
            ok=False,
            summary=f"存档 `{archive_dir.name}` 缺少 `site/` 静态产物，无法启动历史预览。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "site_dir", "message": f"未找到静态站点目录：{site_dir}"}],
        )

    if existing_present and existing_owned:
        run_cmd(["docker", "rm", "-f", cname], timeout=20.0)
    elif _is_port_listening(port):
        return CommandResult(
            ok=False,
            summary=f"端口 127.0.0.1:{port} 已被其他进程或容器占用，未启动历史预览。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[
                {
                    "check": "port",
                    "message": f"127.0.0.1:{port} 已被占用。",
                    "next_step": "请改用 `--port <其他端口>`（避开 8080/8081）。",
                }
            ],
        )

    caddyfile_path, _ = _prepare_caddyfile_for_archive(repo_root, archive_dir)
    if not caddyfile_path.is_file():
        return CommandResult(
            ok=False,
            summary="缺少 Caddyfile，无法启动历史预览容器。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "caddyfile", "message": f"未找到 Caddyfile：{caddyfile_path}"}],
        )

    run_res = run_cmd(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            cname,
            "--label",
            SNAPSHOT_ROLE_LABEL,
            "--label",
            f"com.team-blog.snapshot-id={archive_dir.name}",
            "--memory",
            "128m",
            "-p",
            f"127.0.0.1:{port}:80",
            "-v",
            f"{site_dir.resolve()}:/srv:ro",
            "-v",
            f"{caddyfile_path.resolve()}:/etc/caddy/Caddyfile:ro",
            "caddy:alpine",
        ],
        timeout=30.0,
    )
    if not run_res.ok:
        return CommandResult(
            ok=False,
            summary=f"启动历史预览容器 `{cname}` 失败。",
            exit_code=EXIT_FAIL,
            errors=[
                {
                    "check": "docker_run",
                    "message": redact_text(run_res.stderr.strip() or run_res.error or ""),
                }
            ],
        )

    preview_url = f"http://127.0.0.1:{port}/"
    ready = False
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            with opener.open(preview_url, timeout=2.0) as resp:
                if (getattr(resp, "status", None) or resp.getcode()) == 200:
                    ready = True
                    break
        except Exception:  # noqa: BLE001
            time.sleep(0.3)

    if not ready:
        return CommandResult(
            ok=False,
            summary=f"历史预览容器 `{cname}` 已启动但 {preview_url} 未就绪。",
            exit_code=EXIT_FAIL,
            checks=[{"name": "snapshot_preview_http", "status": "failed", "url": preview_url}],
            errors=[
                {
                    "check": "snapshot_preview_http",
                    "message": f"等待 {preview_url} 返回 HTTP 200 超时。",
                    "next_step": f"检查 `docker logs {cname}`，停止命令：`./scripts/blog snapshot preview --stop --port {port}`。",
                }
            ],
            data={
                "container": cname,
                "snapshot_id": archive_dir.name,
                "url": preview_url,
                "port": port,
            },
        )

    return CommandResult(
        ok=True,
        summary=f"历史存档 `{archive_dir.name}` 只读预览已就绪：{preview_url}（容器 `{cname}`，停止：`./scripts/blog snapshot preview --stop --port {port}`）",
        exit_code=EXIT_OK,
        checks=[
            {
                "name": "snapshot_preview_container",
                "status": "passed",
                "container": cname,
                "readonly": True,
            },
            {"name": "snapshot_preview_http", "status": "passed", "url": preview_url},
        ],
        data={
            "container": cname,
            "snapshot_id": archive_dir.name,
            "archive_path": str(archive_dir),
            "url": preview_url,
            "port": port,
            "readonly": True,
            "stop_command": f"./scripts/blog snapshot preview --stop --port {port}",
        },
    )


def format_snapshot_text(result: CommandResult, *, action: str, verbose: bool = False) -> str:
    lines = [result.summary]
    if action == "list" and result.ok:
        items = result.data.get("snapshots", [])
        for item in items:
            comps = item["components"]
            tags = [
                k
                for k, ok in (
                    (comps["source"] or "source", comps["has_source"]),
                    ("site", comps["has_site"]),
                    (f"shots:{comps['screenshot_count']}", comps["has_screenshots"]),
                    ("manifest", comps["has_manifest"]),
                    ("sha256", comps["has_sha256sums"]),
                )
                if ok
            ]
            lines.append(
                f"  - {item['id']} | commit={item['commit']} | complete={item['complete']} | [{', '.join(tags)}]"
            )
            if verbose:
                lines.append(
                    f"      路径：{item['path']} | 时间：{item['created_at']} | 分支：{item['branch']}"
                )
    elif action == "create":
        if result.data:
            lines.append(f"  路径：{result.data.get('path', '')}")
            note = result.data.get("source_container_note")
            if note:
                lines.append(f"  来源说明：{note}")
    elif action == "preview" and result.ok and result.data.get("stop_command"):
        lines.append(f"  停止命令：{result.data['stop_command']}")

    if verbose and result.checks:
        lines.append("  检查明细：")
        for chk in result.checks:
            lines.append(f"    - [{chk.get('status', 'unknown')}] {chk.get('name', 'check')}")

    if result.errors:
        lines.append("  失败详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")
    return "\n".join(lines)

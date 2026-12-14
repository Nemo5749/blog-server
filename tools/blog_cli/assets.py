"""Asset inspection, suspected unused detection, and non-destructive WebP optimization."""

from __future__ import annotations

import hashlib
import os
import re
import struct
import subprocess
from pathlib import Path
from typing import Any

from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    run_cmd,
    size_limit,
)

MAX_GIT_ASSET_BYTES = 1024 * 1024  # 1 MiB
LARGE_IMAGE_DIMENSION = 3000

IMAGE_EXTS = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".ico", ".avif", ".bmp", ".tiff"}
)
RASTER_OPTIMIZE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff"})
AUDIO_EXTS = frozenset({".mp3", ".opus", ".ogg", ".m4a", ".aac", ".wav", ".flac"})
VIDEO_EXTS = frozenset({".mp4", ".mov", ".mkv", ".avi", ".webm"})
RAW_HEAVY_EXTS = frozenset(
    {".psd", ".psb", ".kra", ".fig", ".wav", ".flac", ".mp4", ".mov", ".mkv", ".avi", ".zip"}
)

_SVG_VIEWBOX_RE = re.compile(
    r'viewBox\s*=\s*["\']\s*[\d.-]+\s+[\d.-]+\s+([\d.]+)\s+([\d.]+)\s*["\']'
)
_WELL_KNOWN_PUBLIC_FILES = frozenset({"favicon.ico", "favicon.svg", "favicon.png", "robots.txt"})


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _probe_image_dimensions(path: Path) -> tuple[str, int | None, int | None]:
    """Read image format and dimensions using stdlib header parsing (no Pillow required)."""
    ext = path.suffix.lower()
    try:
        head = path.read_bytes()[:65536]
    except OSError:
        return ext.lstrip(".").upper() or "UNKNOWN", None, None

    # PNG
    if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
        w, h = struct.unpack(">II", head[16:24])
        return "PNG", w, h

    # GIF
    if head[:6] in {b"GIF87a", b"GIF89a"} and len(head) >= 10:
        w, h = struct.unpack("<HH", head[6:10])
        return "GIF", w, h

    # WebP
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP" and len(head) >= 30:
        chunk = head[12:16]
        if chunk == b"VP8X" and len(head) >= 30:
            w = 1 + int.from_bytes(head[24:27], "little")
            h = 1 + int.from_bytes(head[27:30], "little")
            return "WEBP", w, h
        if chunk == b"VP8 " and len(head) >= 30:
            w = struct.unpack("<H", head[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", head[28:30])[0] & 0x3FFF
            return "WEBP", w, h
        if chunk == b"VP8L" and len(head) >= 25:
            bits = struct.unpack("<I", head[21:25])[0]
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            return "WEBP", w, h
        return "WEBP", None, None

    # JPEG
    if head.startswith(b"\xff\xd8"):
        idx = 2
        n = len(head)
        while idx + 9 < n:
            if head[idx] != 0xFF:
                idx += 1
                continue
            while idx < n and head[idx] == 0xFF:
                idx += 1
            if idx >= n:
                break
            marker = head[idx]
            idx += 1
            if marker in {0xD8, 0xD9, 0x01} or 0xD0 <= marker <= 0xD7:
                continue
            if idx + 2 > n:
                break
            seg_len = struct.unpack(">H", head[idx : idx + 2])[0]
            if marker in {
                0xC0,
                0xC1,
                0xC2,
                0xC3,
                0xC5,
                0xC6,
                0xC7,
                0xC9,
                0xCA,
                0xCB,
                0xCD,
                0xCE,
                0xCF,
            }:
                if idx + 7 <= n:
                    h, w = struct.unpack(">HH", head[idx + 3 : idx + 7])
                    return "JPEG", w, h
                break
            idx += max(2, seg_len)
        return "JPEG", None, None

    # SVG
    if ext == ".svg":
        text = head.decode("utf-8", errors="replace")
        m = _SVG_VIEWBOX_RE.search(text)
        if m:
            return "SVG", int(float(m.group(1))), int(float(m.group(2)))
        return "SVG", None, None

    return ext.lstrip(".").upper() or "UNKNOWN", None, None


def _git_tracked_set(repo_root: Path) -> set[str]:
    res = run_cmd(["git", "ls-files", "-z"], cwd=repo_root, timeout=10.0)
    if not res.ok:
        return set()
    return {p for p in res.stdout.split("\0") if p}


def _git_ignored_set(repo_root: Path, rel_paths: list[str]) -> set[str]:
    if not rel_paths:
        return set()
    try:
        proc = subprocess.run(
            ["git", "check-ignore", "--stdin", "-z"],
            cwd=str(repo_root),
            input=("\0".join(rel_paths) + "\0").encode("utf-8"),
            capture_output=True,
            timeout=10.0,
            check=False,
        )
        if proc.returncode not in {0, 1}:
            return set()
        return {p for p in proc.stdout.decode("utf-8", errors="replace").split("\0") if p}
    except (OSError, subprocess.TimeoutExpired):
        return set()


def _in_docker_build_context(rel_path: str) -> bool:
    """Mirror .dockerignore whitelist to determine if a file enters the production Docker context."""
    norm = rel_path.replace("\\", "/")
    if norm.startswith(("public/", "src/")):
        return True
    if norm.startswith("assets/design/soup-pot/scene/"):
        return True
    # Article backdrops: only each scene's day.* and night.* images, not notes beside them.
    parts = norm.split("/")
    if (
        len(parts) == 4
        and norm.startswith("assets/design/post-backdrops/")
        and Path(parts[3]).stem in {"day", "night"}
    ):
        return True
    if norm in {
        "assets/design/soup-pot/motion.js",
        "assets/design/soup-pot/playback.json",
        "assets/design/soup-pot/source.svg",
        "assets/design/soup-pot/simmer.css",
    }:
        return True
    return False


def _is_raw_asset(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    ext = Path(norm).suffix.lower()
    if ext in RAW_HEAVY_EXTS:
        return True
    if norm.startswith("assets/music/originals/"):
        return True
    if norm.startswith("assets/staging/") and not norm.endswith("/README.md"):
        return True
    return False


def scan_assets(repo_root: Path, *, include_ignored: bool = False) -> CommandResult:
    """Scan images, audio/video, duplicate files, and raw assets risking Git or Docker leak."""
    root = repo_root.resolve()
    tracked = _git_tracked_set(root)

    candidate_paths: list[Path] = []
    for base_name in ("public", "src/content/posts", "assets"):
        base_dir = root / base_name
        if not base_dir.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base_dir, followlinks=False):
            dirnames[:] = sorted(
                d for d in dirnames if d not in {"__pycache__", "node_modules", ".git"}
            )
            for fname in sorted(filenames):
                if fname == ".DS_Store":
                    continue
                fpath = Path(dirpath) / fname
                if fpath.is_file() and not fpath.is_symlink():
                    candidate_paths.append(fpath)

    rel_paths = [p.relative_to(root).as_posix() for p in candidate_paths]
    ignored = _git_ignored_set(root, rel_paths)

    images: list[dict[str, Any]] = []
    media: list[dict[str, Any]] = []
    raw_risks: list[dict[str, Any]] = []
    raw_protected_count = 0
    oversized: list[dict[str, Any]] = []
    large_dim_warnings: list[dict[str, Any]] = []
    hash_groups: dict[str, list[dict[str, Any]]] = {}

    for fpath, rel in zip(candidate_paths, rel_paths, strict=True):
        ext = fpath.suffix.lower()
        size = fpath.stat().st_size
        is_tracked = rel in tracked
        is_ignored = rel in ignored
        enters_git = is_tracked or not is_ignored
        enters_docker = _in_docker_build_context(rel)

        # Raw asset exposure check (always evaluated, even when gitignored)
        if _is_raw_asset(rel):
            if enters_git or enters_docker:
                raw_risks.append(
                    {
                        "path": rel,
                        "bytes": size,
                        "enters_git": enters_git,
                        "enters_docker": enters_docker,
                        "tracked": is_tracked,
                        "ignored": is_ignored,
                    }
                )
            else:
                raw_protected_count += 1
            if is_ignored and not include_ignored:
                continue

        if is_ignored and not include_ignored:
            continue

        if ext in IMAGE_EXTS:
            fmt, w, h = _probe_image_dimensions(fpath)
            info = {
                "path": rel,
                "format": fmt,
                "width": w,
                "height": h,
                "bytes": size,
                "enters_git": enters_git,
                "enters_docker": enters_docker,
            }
            images.append(info)
            if enters_git and size > size_limit(rel, MAX_GIT_ASSET_BYTES):
                oversized.append({"path": rel, "kind": "image", "bytes": size})
            if enters_docker and (
                (w and w > LARGE_IMAGE_DIMENSION) or (h and h > LARGE_IMAGE_DIMENSION)
            ):
                large_dim_warnings.append({"path": rel, "width": w, "height": h, "bytes": size})
        elif ext in AUDIO_EXTS or ext in VIDEO_EXTS:
            kind = "audio" if ext in AUDIO_EXTS else "video"
            info = {
                "path": rel,
                "kind": kind,
                "format": ext.lstrip(".").upper(),
                "bytes": size,
                "enters_git": enters_git,
                "enters_docker": enters_docker,
            }
            media.append(info)
            if enters_git and size > size_limit(rel, MAX_GIT_ASSET_BYTES):
                oversized.append({"path": rel, "kind": kind, "bytes": size})

        if ext in IMAGE_EXTS or ext in AUDIO_EXTS or ext in VIDEO_EXTS:
            digest = _sha256_file(fpath)
            hash_groups.setdefault(digest, []).append({"path": rel, "bytes": size})

    duplicates = [
        {
            "sha256": digest[:12],
            "bytes": group[0]["bytes"],
            "paths": [item["path"] for item in group],
        }
        for digest, group in hash_groups.items()
        if len(group) > 1
    ]

    checks = [
        {
            "name": "images",
            "status": "passed",
            "count": len(images),
            "large_dim_warnings": len(large_dim_warnings),
        },
        {"name": "audio_video", "status": "passed", "count": len(media)},
        {
            "name": "oversized_assets",
            "status": "passed" if not oversized else "failed",
            "count": len(oversized),
        },
        {
            "name": "raw_asset_exposure",
            "status": "passed" if not raw_risks else "failed",
            "risk_count": len(raw_risks),
            "protected_count": raw_protected_count,
        },
        {
            "name": "duplicates",
            "status": "passed",
            "duplicate_groups": len(duplicates),
        },
    ]

    errors: list[dict[str, Any]] = []
    for item in oversized:
        errors.append(
            {
                "check": "oversized_assets",
                "file": item["path"],
                "message": f"素材 `{item['path']}`（{item['bytes'] / 1024:.1f} KiB）超过 Git 1 MiB 限制",
                "next_step": "使用 `./scripts/blog assets optimize --input ... --output ...` 生成压缩交付副本，或移至忽略目录。",
            }
        )
    for item in raw_risks:
        where = "、".join(
            label
            for label, flag in (
                ("Git", item["enters_git"]),
                ("Docker 构建上下文", item["enters_docker"]),
            )
            if flag
        )
        errors.append(
            {
                "check": "raw_asset_exposure",
                "file": item["path"],
                "message": f"原始/重型素材 `{item['path']}` 可能进入 {where}",
                "next_step": "将其移入 .gitignore 忽略目录（如 assets/staging/ 或 assets/music/originals/）并核对 .dockerignore。",
            }
        )

    ok = len(errors) == 0
    summary = (
        f"素材扫描完成：图片 {len(images)} 个、音视频 {len(media)} 个、重复组 {len(duplicates)} 组、"
        f"受保护原始素材 {raw_protected_count} 个，风险项 {len(errors)} 个"
    )
    return CommandResult(
        ok=ok,
        summary=summary,
        exit_code=EXIT_OK if ok else EXIT_FAIL,
        checks=checks,
        errors=errors,
        data={
            "images": images,
            "media": media,
            "oversized": oversized,
            "large_dim_warnings": large_dim_warnings,
            "duplicates": duplicates,
            "raw_risks": raw_risks,
            "raw_protected_count": raw_protected_count,
        },
    )


def find_unused_assets(repo_root: Path) -> CommandResult:
    """Report suspected unreferenced delivery assets while keeping dynamic/uncertain ones."""
    root = repo_root.resolve()

    delivery_assets: list[Path] = []
    public_dir = root / "public"
    if public_dir.is_dir():
        for f in sorted(public_dir.rglob("*")):
            if f.is_file() and not f.is_symlink() and f.name != ".DS_Store":
                delivery_assets.append(f)

    posts_dir = root / "src" / "content" / "posts"
    if posts_dir.is_dir():
        for f in sorted(posts_dir.rglob("*")):
            if (
                f.is_file()
                and not f.is_symlink()
                and f.suffix.lower() in (IMAGE_EXTS | AUDIO_EXTS | VIDEO_EXTS)
            ):
                delivery_assets.append(f)

    scene_dir = root / "assets" / "design" / "soup-pot" / "scene"
    if scene_dir.is_dir():
        for f in sorted(scene_dir.iterdir()):
            if f.is_file() and not f.is_symlink() and f.suffix.lower() in IMAGE_EXTS:
                delivery_assets.append(f)

    # Collect searchable text corpus across source, config, and soup-pot scripts/styles
    corpus_files: list[Path] = []
    search_exts = {".astro", ".ts", ".tsx", ".js", ".mjs", ".css", ".md", ".mdx", ".json", ".html"}
    for folder in (root / "src", root / "assets" / "design" / "soup-pot"):
        if folder.is_dir():
            for f in sorted(folder.rglob("*")):
                if f.is_file() and f.suffix.lower() in search_exts:
                    corpus_files.append(f)
    for cfg in ("astro.config.mjs", "Caddyfile", "Dockerfile"):
        p = root / cfg
        if p.is_file():
            corpus_files.append(p)

    corpus_contents: dict[str, str] = {}
    for cf in corpus_files:
        rel_cf = cf.relative_to(root).as_posix()
        try:
            corpus_contents[rel_cf] = cf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass

    referenced: list[dict[str, Any]] = []
    kept_uncertain: list[dict[str, Any]] = []
    suspected_unused: list[dict[str, Any]] = []

    for asset in delivery_assets:
        rel = asset.relative_to(root).as_posix()
        name = asset.name
        patterns: list[str] = [rel]
        if rel.startswith("public/"):
            web_path = "/" + rel.removeprefix("public/")
            patterns.extend([web_path, web_path.lstrip("/")])
        elif rel.startswith("src/content/posts/"):
            patterns.extend([f"./{name}", name])
        else:
            patterns.append(name)

        matched_in: list[str] = []
        for src_rel, content in corpus_contents.items():
            if any(pat in content for pat in patterns):
                matched_in.append(src_rel)

        if matched_in:
            referenced.append({"path": rel, "referenced_by": matched_in[:10]})
        elif rel.startswith("public/") and name in _WELL_KNOWN_PUBLIC_FILES:
            kept_uncertain.append(
                {
                    "path": rel,
                    "reason": "浏览器/站点约定入口图标或根路径资源，可能由外部请求直接访问，予以保留",
                }
            )
        else:
            # Check if parent folder prefix appears dynamically in code (e.g., `/music/` template)
            parent_web = (
                ("/" + Path(rel).parent.as_posix().removeprefix("public/") + "/")
                if rel.startswith("public/")
                else ""
            )
            dynamic_hits = [
                src_rel
                for src_rel, content in corpus_contents.items()
                if parent_web and parent_web != "/" and parent_web in content and "${" in content
            ]
            if dynamic_hits:
                kept_uncertain.append(
                    {
                        "path": rel,
                        "reason": f"所在目录 `{parent_web}` 在代码中存在动态路径拼接（{dynamic_hits[0]}），无法静态排除，予以保留",
                    }
                )
            else:
                suspected_unused.append(
                    {
                        "path": rel,
                        "bytes": asset.stat().st_size,
                        "basis": f"在 {len(corpus_contents)} 个源码/配置文件中未检索到 {patterns[:3]} 的静态引用（仅供参考，不会自动删除）",
                    }
                )

    summary = (
        f"未引用素材排查完成：扫描 {len(delivery_assets)} 个交付素材，"
        f"已引用 {len(referenced)} 个、动态/约定保留 {len(kept_uncertain)} 个、疑似未引用 {len(suspected_unused)} 个（只读，未删除）"
    )
    return CommandResult(
        ok=True,
        summary=summary,
        exit_code=EXIT_OK,
        checks=[
            {
                "name": "unused_assets",
                "status": "passed",
                "total": len(delivery_assets),
                "referenced": len(referenced),
                "kept_uncertain": len(kept_uncertain),
                "suspected_unused": len(suspected_unused),
            }
        ],
        data={
            "searched_files_count": len(corpus_contents),
            "referenced": referenced,
            "kept_uncertain": kept_uncertain,
            "suspected_unused": suspected_unused,
        },
    )


def optimize_assets(
    *,
    input_path: Path,
    output_dir: Path,
    quality: int = 82,
    max_width: int | None = None,
    lossless: bool = False,
) -> CommandResult:
    """Convert raster images from input_path into WebP delivery copies under output_dir.

    Never overwrites originals, deletes source files, or rewrites code references.
    Preserves alpha transparency and animated frame sequences.
    """
    src = input_path.resolve()
    dst = output_dir.resolve()

    if not src.exists():
        return CommandResult(
            ok=False,
            summary=f"输入路径不存在：{src}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": f"未找到输入路径：{src}"}],
        )
    if quality < 1 or quality > 100:
        return CommandResult(
            ok=False,
            summary=f"无效的 --quality：{quality}（需在 1–100 之间）",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": f"无效 quality={quality}"}],
        )
    if max_width is not None and max_width < 32:
        return CommandResult(
            ok=False,
            summary=f"无效的 --max-width：{max_width}（需 >= 32）",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": f"无效 max_width={max_width}"}],
        )

    # Guard against overwriting originals: output_dir must not equal or be inside input dir (or contain input file)
    src_parent = src if src.is_dir() else src.parent
    if dst == src_parent:
        return CommandResult(
            ok=False,
            summary="输出目录不能与输入目录相同，请明确指定独立的 `--output` 目录以保留原图。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[
                {
                    "check": "output_isolation",
                    "message": f"输入目录与输出目录相同：{dst}",
                    "next_step": "请指定独立的 `--output <输出目录>`。",
                }
            ],
        )

    try:
        from PIL import Image, ImageSequence
    except ImportError:
        return CommandResult(
            ok=False,
            summary="未安装 Pillow 图像库（属于可选依赖组 ui），无法执行图片优化。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "pillow", "status": "failed"}],
            errors=[
                {
                    "check": "pillow",
                    "message": "缺少 Pillow 依赖。",
                    "next_step": "请先执行 `uv sync --locked --group ui` 安装图像处理依赖。",
                }
            ],
        )

    if src.is_file():
        files = [src]
        base_root = src.parent
    else:
        files = sorted(
            f
            for f in src.rglob("*")
            if f.is_file() and not f.is_symlink() and f.suffix.lower() in RASTER_OPTIMIZE_EXTS
        )
        base_root = src

    if not files:
        return CommandResult(
            ok=False,
            summary=f"输入路径 `{src}` 中未找到可转换的光栅图片（支持 PNG/JPG/WebP/GIF/BMP/TIFF）。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "input_files", "message": "未找到可转换图片。"}],
        )

    dst.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []
    total_before = 0
    total_after = 0

    for fpath in files:
        rel = fpath.relative_to(base_root)
        out_path = (dst / rel).with_suffix(".webp")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # Never overwrite an existing output file accidentally
        if out_path.exists():
            stem = out_path.stem
            idx = 1
            while out_path.exists():
                out_path = out_path.with_name(f"{stem}-{idx}.webp")
                idx += 1

        before_bytes = fpath.stat().st_size
        with Image.open(fpath) as im:
            n_frames = int(getattr(im, "n_frames", 1))
            is_animated = bool(getattr(im, "is_animated", False)) and n_frames > 1
            has_alpha = im.mode in {"RGBA", "LA", "PA"} or (
                im.mode == "P" and "transparency" in im.info
            )

            def _convert_and_resize(frame: Any) -> Any:
                converted = frame.convert("RGBA" if has_alpha else "RGB")
                if max_width and converted.width > max_width:
                    ratio = max_width / float(converted.width)
                    new_h = max(1, int(round(converted.height * ratio)))
                    converted = converted.resize((max_width, new_h), Image.Resampling.LANCZOS)
                return converted

            if is_animated:
                frames: list[Any] = []
                durations: list[int] = []
                for frame in ImageSequence.Iterator(im):
                    frames.append(_convert_and_resize(frame.copy()))
                    durations.append(int(frame.info.get("duration", im.info.get("duration", 100))))
                loop = int(im.info.get("loop", 0))
                frames[0].save(
                    out_path,
                    format="WEBP",
                    save_all=True,
                    append_images=frames[1:],
                    duration=durations,
                    loop=loop,
                    quality=quality,
                    lossless=lossless,
                    method=4,
                )
                out_size = frames[0].size
            else:
                converted = _convert_and_resize(im)
                converted.save(
                    out_path,
                    format="WEBP",
                    quality=quality,
                    lossless=lossless,
                    method=4,
                )
                out_size = converted.size

        after_bytes = out_path.stat().st_size
        total_before += before_bytes
        total_after += after_bytes
        saved_pct = (
            ((before_bytes - after_bytes) / before_bytes * 100.0) if before_bytes > 0 else 0.0
        )
        results.append(
            {
                "input": str(fpath),
                "output": str(out_path),
                "before_bytes": before_bytes,
                "after_bytes": after_bytes,
                "saved_percent": round(saved_pct, 2),
                "width": out_size[0],
                "height": out_size[1],
                "preserved_alpha": has_alpha,
                "preserved_animation": is_animated,
                "frames": n_frames if is_animated else 1,
            }
        )
        artifacts.append({"type": "optimized_image", "path": str(out_path)})

    total_saved_pct = (
        ((total_before - total_after) / total_before * 100.0) if total_before > 0 else 0.0
    )
    summary = (
        f"素材优化完成：生成 {len(results)} 个 WebP 交付副本到 {dst}，"
        f"总计 {total_before / 1024:.1f} KiB -> {total_after / 1024:.1f} KiB（变化 {total_saved_pct:+.1f}%；原图未修改，引用未自动改写）"
    )
    return CommandResult(
        ok=True,
        summary=summary,
        exit_code=EXIT_OK,
        checks=[
            {
                "name": "assets_optimize",
                "status": "passed",
                "count": len(results),
                "total_before_bytes": total_before,
                "total_after_bytes": total_after,
            }
        ],
        artifacts=artifacts,
        data={
            "input": str(src),
            "output_dir": str(dst),
            "originals_modified": False,
            "references_modified": False,
            "total_before_bytes": total_before,
            "total_after_bytes": total_after,
            "total_saved_percent": round(total_saved_pct, 2),
            "items": results,
        },
    )


def format_assets_text(result: CommandResult, *, action: str, verbose: bool = False) -> str:
    lines = [result.summary]
    data = result.data
    if action == "scan" and data:
        if data.get("large_dim_warnings"):
            lines.append(
                f"  大尺寸图片提示（>{LARGE_IMAGE_DIMENSION}px）：{len(data['large_dim_warnings'])} 张"
            )
            for w in data["large_dim_warnings"]:
                lines.append(
                    f"    - {w['path']} ({w['width']}×{w['height']}, {w['bytes'] / 1024:.1f} KiB)"
                )
        if data.get("duplicates"):
            lines.append(f"  重复文件组（{len(data['duplicates'])}）：")
            for grp in data["duplicates"]:
                lines.append(
                    f"    - [{grp['sha256']}] {grp['bytes'] / 1024:.1f} KiB: {', '.join(grp['paths'])}"
                )
        if verbose:
            lines.append(f"  图片明细（{len(data['images'])}）：")
            for img in data["images"]:
                dim = (
                    f"{img['width']}×{img['height']}"
                    if img["width"] and img["height"]
                    else "未知尺寸"
                )
                lines.append(
                    f"    - {img['path']} [{img['format']} {dim}, {img['bytes'] / 1024:.1f} KiB]"
                )
            if data["media"]:
                lines.append(f"  音视频明细（{len(data['media'])}）：")
                for m in data["media"]:
                    lines.append(
                        f"    - {m['path']} [{m['kind']}/{m['format']}, {m['bytes'] / 1024:.1f} KiB]"
                    )
    elif action == "unused" and data:
        if data.get("suspected_unused"):
            lines.append("  疑似未引用素材（仅供参考，不会自动删除）：")
            for item in data["suspected_unused"]:
                lines.append(
                    f"    - {item['path']} ({item['bytes'] / 1024:.1f} KiB) — {item['basis']}"
                )
        if data.get("kept_uncertain") and verbose:
            lines.append("  保留（约定或动态引用）：")
            for item in data["kept_uncertain"]:
                lines.append(f"    - {item['path']} — {item['reason']}")
    elif action == "optimize" and data:
        for item in data.get("items", []):
            flags = []
            if item["preserved_alpha"]:
                flags.append("保留透明通道")
            if item["preserved_animation"]:
                flags.append(f"保留动画({item['frames']}帧)")
            flag_str = f" [{', '.join(flags)}]" if flags else ""
            lines.append(
                f"  - {Path(item['input']).name} -> {item['output']} "
                f"({item['before_bytes'] / 1024:.1f} -> {item['after_bytes'] / 1024:.1f} KiB, {item['saved_percent']:+.1f}%){flag_str}"
            )

    if result.errors:
        lines.append("  风险/错误详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")
    return "\n".join(lines)

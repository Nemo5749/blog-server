"""Visual screenshot comparison against a baseline snapshot or screenshot directory."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .browser import DEFAULT_UI_BASE_URL, BrowserPrereqError, ensure_base_url_reachable
from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    create_report_dir,
    now_iso,
)
from .snapshot import _resolve_archive_dir

_LEGACY_SHOT_RE = re.compile(r"^(home|article|about|tags|lake)-(\d+)-(light|dark)\.png$")
_MODERN_SHOT_RE = re.compile(r"^(.+)__([a-z0-9-]+)__(light|dark)(?:-\d+)?\.png$")


@dataclass(frozen=True)
class ShotDescriptor:
    key: str
    page: str
    path: str
    viewport_preset: str
    width: int
    height: int
    theme: str
    full_page: bool | str
    deterministic: bool | str
    file: Path


def _resolve_shots_dir(repo_root: Path, target: str) -> tuple[Path, str]:
    """Resolve either an archive ID (using its screenshots/ subdir) or a direct directory."""
    candidate = _resolve_archive_dir(repo_root, target)
    if (candidate / "screenshots").is_dir():
        return (candidate / "screenshots").resolve(), candidate.name
    if candidate.is_dir():
        return candidate.resolve(), candidate.name
    raise FileNotFoundError(f"未找到基准目录或存档截图目录：{candidate}")


def _load_shots_from_dir(shots_dir: Path) -> tuple[list[ShotDescriptor], dict[str, Any]]:
    """Load structured shot metadata from report.json, with legacy filename fallback."""
    report_path = shots_dir / "report.json"
    shots: list[ShotDescriptor] = []
    meta: dict[str, Any] = {"has_report": False, "deterministic": "unknown", "full_page": "unknown"}

    if report_path.is_file():
        try:
            raw = json.loads(report_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("shots"), list):
                meta = {
                    "has_report": True,
                    "deterministic": raw.get("deterministic", "unknown"),
                    "full_page": raw.get("full_page", "unknown"),
                    "browser": raw.get("browser", "unknown"),
                }
                for item in raw["shots"]:
                    vp = item.get("viewport", {})
                    raw_file = str(item.get("file", ""))
                    local_candidate = shots_dir / Path(raw_file).name if raw_file else Path()
                    if raw_file and local_candidate.is_file():
                        file_ref = local_candidate
                    else:
                        file_ref = Path(raw_file)
                    if not file_ref.is_file():
                        continue
                    page = str(item.get("page", "unknown"))
                    path = str(item.get("path", "/"))
                    vp_preset = str(vp.get("preset", f"{vp.get('width', 0)}x{vp.get('height', 0)}"))
                    width = int(vp.get("width", 0))
                    height = int(vp.get("height", 0))
                    theme = str(
                        item.get("actual_theme") or item.get("requested_theme") or "unknown"
                    )
                    full_page = item.get("full_page", meta["full_page"])
                    key = f"{page}|{width}x{height}|{theme}"
                    shots.append(
                        ShotDescriptor(
                            key=key,
                            page=page,
                            path=path,
                            viewport_preset=vp_preset,
                            width=width,
                            height=height,
                            theme=theme,
                            full_page=full_page,
                            deterministic=meta["deterministic"],
                            file=file_ref.resolve(),
                        )
                    )
                return shots, meta
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    # Fallback: legacy screenshot filenames (e.g., home-1440-dark.png)
    for png in sorted(shots_dir.glob("*.png")):
        m_leg = _LEGACY_SHOT_RE.match(png.name)
        if m_leg:
            page_alias, width_s, theme = m_leg.group(1), m_leg.group(2), m_leg.group(3)
            width = int(width_s)
            height = 960 if width == 1440 else (844 if width == 390 else 0)
            vp_preset = (
                "desktop" if width == 1440 else ("mobile" if width == 390 else f"{width}x{height}")
            )
            path_map = {"home": "/", "about": "/about/", "tags": "/tags/", "lake": "/lake/"}
            shots.append(
                ShotDescriptor(
                    key=f"{page_alias}|{width}x{height}|{theme}",
                    page=page_alias,
                    path=path_map.get(page_alias, ""),
                    viewport_preset=vp_preset,
                    width=width,
                    height=height,
                    theme=theme,
                    full_page="unknown",
                    deterministic="unknown",
                    file=png.resolve(),
                )
            )
            continue
        m_mod = _MODERN_SHOT_RE.match(png.name)
        if m_mod:
            page_name, vp_preset, theme = m_mod.group(1), m_mod.group(2), m_mod.group(3)
            shots.append(
                ShotDescriptor(
                    key=f"{page_name}|{vp_preset}|{theme}",
                    page=page_name,
                    path="",
                    viewport_preset=vp_preset,
                    width=0,
                    height=0,
                    theme=theme,
                    full_page="unknown",
                    deterministic="unknown",
                    file=png.resolve(),
                )
            )
    return shots, meta


def _check_pair_comparable(base: ShotDescriptor, cur: ShotDescriptor) -> tuple[bool, str | None]:
    if base.page != cur.page:
        return False, f"页面不一致（{base.page} vs {cur.page}）"
    if base.theme != cur.theme:
        return False, f"主题不一致（{base.theme} vs {cur.theme}）"
    if base.width and cur.width and (base.width != cur.width or base.height != cur.height):
        return False, f"视口不一致（{base.width}x{base.height} vs {cur.width}x{cur.height}）"
    if (
        base.full_page != "unknown"
        and cur.full_page != "unknown"
        and base.full_page != cur.full_page
    ):
        return False, f"截图模式不一致（full_page={base.full_page} vs {cur.full_page}）"
    if (
        base.deterministic != "unknown"
        and cur.deterministic != "unknown"
        and base.deterministic != cur.deterministic
    ):
        return (
            False,
            f"渲染确定性条件不一致（deterministic={base.deterministic} vs {cur.deterministic}）",
        )
    return True, None


def _compare_images_pillow(
    baseline_path: Path,
    current_path: Path,
    out_diff_path: Path,
    *,
    pixel_threshold: int = 8,
) -> dict[str, Any]:
    """Compare two PNGs using Pillow and write a side-by-side + highlighted overlay diff PNG."""
    try:
        from PIL import Image, ImageChops, ImageDraw
    except ImportError as exc:
        raise BrowserPrereqError(
            "pillow",
            "未安装 Pillow 图像库（属于可选依赖组 ui）。",
            "请先执行 `uv sync --locked --group ui` 安装视觉对比依赖。",
        ) from exc

    with Image.open(baseline_path) as img_a_raw, Image.open(current_path) as img_b_raw:
        img_a = img_a_raw.convert("RGB")
        img_b = img_b_raw.convert("RGB")

        w_a, h_a = img_a.size
        w_b, h_b = img_b.size
        width = max(w_a, w_b)
        height = max(h_a, h_b)
        dim_changed = (w_a, h_a) != (w_b, h_b)

        canvas_a = Image.new("RGB", (width, height), (245, 245, 245))
        canvas_a.paste(img_a, (0, 0))
        canvas_b = Image.new("RGB", (width, height), (245, 245, 245))
        canvas_b.paste(img_b, (0, 0))

        diff_rgb = ImageChops.difference(canvas_a, canvas_b)
        r_band, g_band, b_band = diff_rgb.split()
        max_diff = ImageChops.lighter(ImageChops.lighter(r_band, g_band), b_band)
        mask = max_diff.point(lambda v: 255 if v > pixel_threshold else 0, mode="L")

        hist = mask.histogram()
        changed_pixels = int(hist[255]) if len(hist) > 255 else 0
        total_pixels = width * height
        diff_ratio = (changed_pixels / total_pixels) if total_pixels > 0 else 0.0
        bbox = mask.getbbox()

        # Build annotated comparison: [Baseline | Current | Highlighted Overlay]
        overlay = canvas_b.point(lambda v: int(v * 0.45))
        highlight = Image.new("RGB", (width, height), (235, 38, 92))
        overlay.paste(highlight, (0, 0), mask)
        if bbox is not None:
            draw = ImageDraw.Draw(overlay)
            pad = 4
            rect = (
                max(0, bbox[0] - pad),
                max(0, bbox[1] - pad),
                min(width - 1, bbox[2] + pad),
                min(height - 1, bbox[3] + pad),
            )
            draw.rectangle(rect, outline=(255, 64, 64), width=3)

        gutter = 12
        composite = Image.new("RGB", (width * 3 + gutter * 2, height), (32, 32, 36))
        composite.paste(canvas_a, (0, 0))
        composite.paste(canvas_b, (width + gutter, 0))
        composite.paste(overlay, ((width + gutter) * 2, 0))
        out_diff_path.parent.mkdir(parents=True, exist_ok=True)
        composite.save(out_diff_path, format="PNG")

    return {
        "baseline_size": [w_a, h_a],
        "current_size": [w_b, h_b],
        "dimension_changed": dim_changed,
        "changed_pixels": changed_pixels,
        "total_pixels": total_pixels,
        "diff_ratio": round(diff_ratio, 6),
        "diff_percent": round(diff_ratio * 100.0, 4),
        "changed_bbox": list(bbox) if bbox is not None else None,
        "diff_image": str(out_diff_path),
    }


def _capture_matching_current_shots(
    repo_root: Path,
    baseline_shots: list[ShotDescriptor],
    base_url: str,
    dest_dir: Path,
) -> tuple[list[ShotDescriptor], list[dict[str, Any]]]:
    """Capture fresh deterministic screenshots matching baseline pages/viewports/themes."""
    from .screenshot import capture_screenshots

    errors: list[dict[str, Any]] = []
    captured_shots: list[ShotDescriptor] = []

    # Group by (path, theme, viewport) and capture via screenshot module
    seen_targets: set[tuple[str, str, str, bool]] = set()
    for b in baseline_shots:
        page_arg = b.path if b.path.startswith("/") else b.page
        vp_arg = f"{b.width}x{b.height}" if (b.width and b.height) else b.viewport_preset
        full_page = True if b.full_page in {True, "unknown"} else False
        sig = (page_arg, vp_arg, b.theme, full_page)
        if sig in seen_targets:
            continue
        seen_targets.add(sig)

        res = capture_screenshots(
            repo_root,
            base_url=base_url,
            page=page_arg,
            theme=b.theme,
            viewports=[vp_arg],
            output_dir=dest_dir,
            full_page=full_page,
        )
        if not res.ok:
            errors.extend(res.errors)
            continue
        for item in res.data.get("shots", []):
            vp = item["viewport"]
            file_p = Path(item["file"])
            # Preserve baseline's canonical page name when path matched
            captured_shots.append(
                ShotDescriptor(
                    key=f"{b.page}|{vp['width']}x{vp['height']}|{item['actual_theme']}",
                    page=b.page,
                    path=item["path"],
                    viewport_preset=vp["preset"],
                    width=int(vp["width"]),
                    height=int(vp["height"]),
                    theme=str(item["actual_theme"]),
                    full_page=bool(item["full_page"]),
                    deterministic=True,
                    file=file_p.resolve(),
                )
            )
    return captured_shots, errors


def run_ui_diff(
    repo_root: Path,
    *,
    baseline: str,
    current: str | None = None,
    base_url: str = DEFAULT_UI_BASE_URL,
    pixel_threshold: int = 8,
    max_diff_ratio: float | None = None,
    output_dir: Path | None = None,
) -> CommandResult:
    """Compare current screenshots against a baseline archive without modifying the baseline."""
    try:
        baseline_dir, baseline_label = _resolve_shots_dir(repo_root, baseline)
    except (ValueError, FileNotFoundError) as exc:
        return CommandResult(
            ok=False,
            summary=f"无法定位基准截图：{exc}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[
                {
                    "check": "baseline",
                    "message": str(exc),
                    "next_step": "运行 `./scripts/blog snapshot list` 查看包含截图的存档 ID。",
                }
            ],
        )

    baseline_shots, baseline_meta = _load_shots_from_dir(baseline_dir)
    if not baseline_shots:
        return CommandResult(
            ok=False,
            summary=f"基准目录 `{baseline_dir}` 中未找到可识别的截图文件。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "baseline", "message": f"未在 {baseline_dir} 中找到 PNG 截图。"}],
        )

    if output_dir is not None:
        out_dir = output_dir.resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
    else:
        out_dir = create_report_dir(repo_root, f"ui-diff-{baseline_label}")

    capture_errors: list[dict[str, Any]] = []
    if current is not None:
        try:
            current_dir, _ = _resolve_shots_dir(repo_root, current)
        except (ValueError, FileNotFoundError) as exc:
            return CommandResult(
                ok=False,
                summary=f"无法定位当前截图目录：{exc}",
                exit_code=EXIT_USAGE_OR_PREREQ,
                errors=[{"check": "current", "message": str(exc)}],
            )
        current_shots, _ = _load_shots_from_dir(current_dir)
    else:
        try:
            normalized_base = ensure_base_url_reachable(base_url)
        except BrowserPrereqError as exc:
            return CommandResult(
                ok=False,
                summary=exc.message,
                exit_code=EXIT_USAGE_OR_PREREQ,
                checks=[{"name": exc.check, "status": "failed"}],
                errors=[{"check": exc.check, "message": exc.message, "next_step": exc.next_step}],
            )
        current_dir = out_dir / "current"
        current_dir.mkdir(parents=True, exist_ok=True)
        try:
            current_shots, capture_errors = _capture_matching_current_shots(
                repo_root, baseline_shots, normalized_base, current_dir
            )
        except BrowserPrereqError as exc:
            return CommandResult(
                ok=False,
                summary=exc.message,
                exit_code=EXIT_USAGE_OR_PREREQ,
                checks=[{"name": exc.check, "status": "failed"}],
                errors=[{"check": exc.check, "message": exc.message, "next_step": exc.next_step}],
            )

    current_by_key: dict[str, ShotDescriptor] = {s.key: s for s in current_shots}
    comparisons: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    manual_review_items: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = list(capture_errors)

    try:
        for base_shot in baseline_shots:
            cur_shot = current_by_key.get(base_shot.key)
            if cur_shot is None:
                skipped.append(
                    {
                        "key": base_shot.key,
                        "reason": "当前截图集中缺少同页面/视口/主题的对应截图",
                    }
                )
                checks.append(
                    {
                        "name": f"diff:{base_shot.key}",
                        "status": "skipped",
                        "reason": "缺少对应当前截图",
                    }
                )
                continue

            comparable, reason = _check_pair_comparable(base_shot, cur_shot)
            if not comparable:
                skipped.append({"key": base_shot.key, "reason": reason})
                checks.append(
                    {
                        "name": f"diff:{base_shot.key}",
                        "status": "skipped",
                        "reason": reason,
                    }
                )
                continue

            safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", base_shot.key).strip("_")
            diff_img_path = out_dir / f"{safe_id}__diff.png"
            metrics = _compare_images_pillow(
                base_shot.file,
                cur_shot.file,
                diff_img_path,
                pixel_threshold=pixel_threshold,
            )
            exceeded = max_diff_ratio is not None and metrics["diff_ratio"] > max_diff_ratio
            entry = {
                "key": base_shot.key,
                "page": base_shot.page,
                "viewport": f"{base_shot.width}x{base_shot.height}",
                "theme": base_shot.theme,
                "baseline_file": str(base_shot.file),
                "current_file": str(cur_shot.file),
                **metrics,
                "needs_manual_review": metrics["changed_pixels"] > 0
                or metrics["dimension_changed"],
                "exceeded_max_diff_ratio": exceeded,
            }
            comparisons.append(entry)
            artifacts.append(
                {"type": "diff_image", "key": base_shot.key, "path": str(diff_img_path)}
            )
            checks.append(
                {
                    "name": f"diff:{base_shot.key}",
                    "status": "failed" if exceeded else "passed",
                    "diff_percent": metrics["diff_percent"],
                    "changed_bbox": metrics["changed_bbox"],
                    "diff_image": str(diff_img_path),
                }
            )
            if entry["needs_manual_review"]:
                manual_review_items.append(
                    {
                        "key": base_shot.key,
                        "page": base_shot.page,
                        "viewport": entry["viewport"],
                        "theme": base_shot.theme,
                        "diff_percent": metrics["diff_percent"],
                        "changed_bbox": metrics["changed_bbox"],
                        "diff_image": str(diff_img_path),
                        "note": "存在视觉差异，请人工查看对比标注图确认是否为预期改版（未自动更新基准图）。",
                    }
                )
            if exceeded:
                errors.append(
                    {
                        "check": f"diff:{base_shot.key}",
                        "message": f"{base_shot.key} 视觉差异 {metrics['diff_percent']:.2f}% 超过阈值 {max_diff_ratio * 100:.2f}%",
                        "diff_image": str(diff_img_path),
                    }
                )
    except BrowserPrereqError as exc:
        return CommandResult(
            ok=False,
            summary=exc.message,
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": exc.check, "status": "failed"}],
            errors=[{"check": exc.check, "message": exc.message, "next_step": exc.next_step}],
        )

    if len(comparisons) == 0:
        errors.append(
            {
                "check": "ui_diff",
                "message": "没有完成任何可比截图对的视觉差异计算（可能渲染条件不一致或缺少对应截图）。",
                "next_step": "确认基准存档包含同页面/视口/主题的截图，且目标预览正常运行。",
            }
        )

    report_path = out_dir / "report.json"
    report_payload = {
        "created_at": now_iso(),
        "baseline": str(baseline_dir),
        "baseline_meta": baseline_meta,
        "current": str(current_dir),
        "baseline_updated": False,
        "pixel_threshold": pixel_threshold,
        "max_diff_ratio": max_diff_ratio,
        "compared_count": len(comparisons),
        "skipped_count": len(skipped),
        "changed_count": len(manual_review_items),
        "comparisons": comparisons,
        "skipped": skipped,
        "manual_review_items": manual_review_items,
    }
    report_path.write_text(
        json.dumps(report_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    artifacts.insert(0, {"type": "report", "path": str(report_path)})

    ok = len(errors) == 0
    max_pct = max((c["diff_percent"] for c in comparisons), default=0.0)
    summary = (
        f"视觉对比完成：比较 {len(comparisons)} 组（跳过 {len(skipped)} 组），"
        f"{len(manual_review_items)} 组存在差异待人工确认（最大差异 {max_pct:.2f}%，未修改基准图）"
        if ok
        else f"视觉对比未通过：发现 {len(errors)} 项错误（比较 {len(comparisons)} 组，跳过 {len(skipped)} 组）"
    )
    return CommandResult(
        ok=ok,
        summary=summary,
        exit_code=EXIT_OK if ok else EXIT_FAIL,
        checks=checks,
        artifacts=artifacts,
        errors=errors,
        data={
            "baseline": str(baseline_dir),
            "output_dir": str(out_dir),
            "report_path": str(report_path),
            "baseline_updated": False,
            "compared_count": len(comparisons),
            "skipped_count": len(skipped),
            "changed_count": len(manual_review_items),
            "comparisons": comparisons,
            "manual_review_items": manual_review_items,
        },
    )


def format_ui_diff_text(result: CommandResult, *, verbose: bool = False) -> str:
    lines = [result.summary]
    if result.data:
        if result.data.get("report_path"):
            lines.append(f"  报告：{result.data['report_path']}")
        items = result.data.get("manual_review_items", [])
        if items:
            lines.append("  待人工确认项：")
            for it in items:
                bbox_str = f" 区域={it['changed_bbox']}" if it.get("changed_bbox") else ""
                lines.append(
                    f"    - {it['key']}：差异 {it['diff_percent']:.2f}%{bbox_str} -> {it['diff_image']}"
                )
        elif verbose:
            for c in result.data.get("comparisons", []):
                lines.append(
                    f"    - {c['key']}：差异 {c['diff_percent']:.2f}% -> {c['diff_image']}"
                )
    if result.errors:
        lines.append("  失败详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")
    return "\n".join(lines)

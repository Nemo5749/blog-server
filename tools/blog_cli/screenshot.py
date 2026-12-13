"""Automated deterministic screenshots across pages, themes, and viewports."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .browser import (
    ALL_VIEWPORT_ORDER,
    DEFAULT_UI_BASE_URL,
    VALID_THEMES,
    BrowserPrereqError,
    BrowserSession,
    ViewportPreset,
    ensure_base_url_reachable,
    parse_viewport,
    resolve_page_target,
    wait_for_page_ready,
)
from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    create_report_dir,
    now_iso,
)

DEFAULT_FAST_PAGES: tuple[str, ...] = ("home", "article")
DEFAULT_ALL_PAGES: tuple[str, ...] = ("home", "article", "about", "tags")
DEFAULT_FAST_VIEWPORTS: tuple[str, ...] = ("desktop", "mobile")


def build_screenshot_plan(
    repo_root: Path,
    *,
    page: str | None = None,
    all_mode: bool = False,
    theme: str = "both",
    viewports: list[str] | None = None,
    mobile: bool = False,
    desktop: bool = False,
    slug: str | None = None,
) -> tuple[list[tuple[str, str]], list[ViewportPreset], list[str]]:
    """Resolve target pages, viewports, and themes for screenshot capture."""
    if page:
        raw_pages = [page]
    elif all_mode:
        raw_pages = list(DEFAULT_ALL_PAGES)
    else:
        raw_pages = list(DEFAULT_FAST_PAGES)

    resolved_pages = [resolve_page_target(repo_root, p, slug=slug) for p in raw_pages]

    raw_viewports: list[str] = []
    if viewports:
        for item in viewports:
            for part in item.split(","):
                if part.strip():
                    raw_viewports.append(part.strip())
    if mobile:
        raw_viewports.append("mobile")
    if desktop:
        raw_viewports.append("desktop")

    if not raw_viewports:
        raw_viewports = list(ALL_VIEWPORT_ORDER if all_mode else DEFAULT_FAST_VIEWPORTS)

    # Deduplicate preserving order.
    dedup_viewports: list[ViewportPreset] = []
    seen_vp: set[str] = set()
    for spec in raw_viewports:
        vp = parse_viewport(spec)
        if vp.name not in seen_vp:
            seen_vp.add(vp.name)
            dedup_viewports.append(vp)

    theme_norm = theme.strip().lower()
    if theme_norm == "both":
        themes = list(VALID_THEMES)
    elif theme_norm in VALID_THEMES:
        themes = [theme_norm]
    else:
        raise ValueError(f"无效主题 `{theme}`；仅支持 light、dark 或 both。")

    return resolved_pages, dedup_viewports, themes


def _unique_file_path(directory: Path, stem: str, suffix: str = ".png") -> Path:
    candidate = directory / f"{stem}{suffix}"
    counter = 1
    while candidate.exists():
        candidate = directory / f"{stem}-{counter}{suffix}"
        counter += 1
    return candidate


def capture_screenshots(
    repo_root: Path,
    *,
    base_url: str = DEFAULT_UI_BASE_URL,
    page: str | None = None,
    all_mode: bool = False,
    theme: str = "both",
    viewports: list[str] | None = None,
    mobile: bool = False,
    desktop: bool = False,
    slug: str | None = None,
    output_dir: Path | None = None,
    full_page: bool = True,
) -> CommandResult:
    """Capture repeatable screenshots and write a JSON report outside the repo."""
    try:
        pages, vp_list, themes = build_screenshot_plan(
            repo_root,
            page=page,
            all_mode=all_mode,
            theme=theme,
            viewports=viewports,
            mobile=mobile,
            desktop=desktop,
            slug=slug,
        )
    except ValueError as exc:
        return CommandResult(
            ok=False,
            summary=f"参数错误：{exc}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": str(exc)}],
        )
    except BrowserPrereqError as exc:
        return CommandResult(
            ok=False,
            summary=exc.message,
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": exc.check, "status": "failed"}],
            errors=[{"check": exc.check, "message": exc.message, "next_step": exc.next_step}],
        )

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

    if output_dir is not None:
        out_dir = output_dir.resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
    else:
        out_dir = create_report_dir(repo_root, "screenshots")

    shots: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []
    browser_info: dict[str, str] = {}

    try:
        with BrowserSession(headless=True) as session:
            browser_info = {
                "name": session.browser_name,
                "version": session.browser_version,
            }
            for vp in vp_list:
                for req_theme in themes:
                    context = session.new_context(
                        vp,
                        theme=req_theme,
                        deterministic=True,
                        reduced_motion="reduce",
                    )
                    try:
                        pw_page = context.new_page()
                        for page_name, url_path in pages:
                            url = f"{normalized_base}{url_path}"
                            shot_id = f"{page_name}__{vp.name}__{req_theme}"
                            resp = pw_page.goto(url, wait_until="load", timeout=20000)
                            http_status = resp.status if resp is not None else None
                            readiness = wait_for_page_ready(pw_page, deterministic=True)
                            actual_theme = pw_page.evaluate(
                                "() => document.documentElement.dataset.theme || 'unknown'"
                            )
                            file_path = _unique_file_path(out_dir, shot_id, ".png")
                            pw_page.screenshot(path=str(file_path), full_page=full_page)

                            shot_ok = (
                                http_status is not None
                                and http_status < 400
                                and len(readiness["broken_images"]) == 0
                            )
                            shot_record = {
                                "id": shot_id,
                                "page": page_name,
                                "path": url_path,
                                "url": url,
                                "browser": f"{session.browser_name} {session.browser_version}",
                                "viewport": {
                                    "preset": vp.name,
                                    "label": vp.label,
                                    "width": vp.width,
                                    "height": vp.height,
                                    "is_mobile": vp.is_mobile,
                                },
                                "requested_theme": req_theme,
                                "actual_theme": actual_theme,
                                "http_status": http_status,
                                "fonts_ready": readiness["fonts_ready"],
                                "images_checked": readiness["images_checked"],
                                "broken_images": readiness["broken_images"],
                                "full_page": full_page,
                                "file": str(file_path),
                            }
                            shots.append(shot_record)
                            artifacts.append(
                                {"type": "screenshot", "id": shot_id, "path": str(file_path)}
                            )
                            checks.append(
                                {
                                    "name": f"screenshot:{shot_id}",
                                    "status": "passed" if shot_ok else "failed",
                                    "url": url,
                                    "viewport": f"{vp.width}x{vp.height}",
                                    "theme": actual_theme,
                                    "file": str(file_path),
                                }
                            )
                            if not shot_ok:
                                reason = (
                                    f"HTTP {http_status}"
                                    if http_status is None or http_status >= 400
                                    else f"存在 {len(readiness['broken_images'])} 张损坏图片：{', '.join(readiness['broken_images'][:3])}"
                                )
                                errors.append(
                                    {
                                        "check": f"screenshot:{shot_id}",
                                        "message": f"截图检查异常（{url}，{vp.width}×{vp.height}，{actual_theme}）：{reason}",
                                        "screenshot": str(file_path),
                                        "next_step": "查看对应截图并核对预览资源与页面路径。",
                                    }
                                )
                    finally:
                        context.close()
    except BrowserPrereqError as exc:
        return CommandResult(
            ok=False,
            summary=exc.message,
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": exc.check, "status": "failed"}],
            errors=[{"check": exc.check, "message": exc.message, "next_step": exc.next_step}],
        )

    report_path = _unique_file_path(out_dir, "report", ".json")
    report_payload = {
        "created_at": now_iso(),
        "base_url": normalized_base,
        "browser": browser_info,
        "deterministic": True,
        "full_page": full_page,
        "count": len(shots),
        "shots": shots,
    }
    report_path.write_text(
        json.dumps(report_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    artifacts.insert(0, {"type": "report", "path": str(report_path)})

    ok = len(errors) == 0
    summary = (
        f"已完成 {len(shots)} 张截图（{browser_info.get('name', 'chromium')} {browser_info.get('version', '')}，输出目录：{out_dir}）"
        if ok
        else f"已完成 {len(shots)} 张截图，但发现 {len(errors)} 项异常（输出目录：{out_dir}）"
    )
    return CommandResult(
        ok=ok,
        summary=summary,
        exit_code=EXIT_OK if ok else EXIT_FAIL,
        checks=checks,
        artifacts=artifacts,
        errors=errors,
        data={
            "base_url": normalized_base,
            "browser": browser_info,
            "output_dir": str(out_dir),
            "report_path": str(report_path),
            "count": len(shots),
            "shots": shots,
        },
    )


def format_screenshot_text(result: CommandResult, *, verbose: bool = False) -> str:
    lines = [result.summary]
    if result.ok or result.data:
        report_path = result.data.get("report_path")
        if report_path:
            lines.append(f"  清单报告：{report_path}")
        if verbose:
            for shot in result.data.get("shots", []):
                vp = shot["viewport"]
                lines.append(
                    f"  - [{shot['page']}] {vp['preset']}({vp['width']}×{vp['height']}) "
                    f"theme={shot['actual_theme']} -> {shot['file']}"
                )
    if result.errors:
        lines.append("  异常详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")
    return "\n".join(lines)

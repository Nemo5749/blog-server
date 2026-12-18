"""Automated browser interaction, responsive layout, music player, and soup pot tests."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .browser import (
    ALL_VIEWPORT_ORDER,
    DEFAULT_UI_BASE_URL,
    VIEWPORT_PRESETS,
    BrowserPrereqError,
    BrowserSession,
    ViewportPreset,
    discover_first_post_slug,
    ensure_base_url_reachable,
    parse_viewport,
    resolve_page_target,
    url_path_exists,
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

VALID_SUITES = ("all", "core", "responsive", "music", "soup")

_OVERFLOW_JS = """
(expectedWidth) => {
    const docEl = document.documentElement;
    const rawVw = window.innerWidth;
    const vw = expectedWidth ? Math.min(rawVw, expectedWidth) : rawVw;
    const vh = window.innerHeight;
    const docScrollWidth = Math.max(docEl.scrollWidth, rawVw);
    const hasDocOverflow = docScrollWidth > vw + 1;

    function describeEl(el) {
        const tag = el.tagName.toLowerCase();
        const id = el.id ? '#' + el.id : '';
        const cls = typeof el.className === 'string' && el.className.trim()
            ? '.' + el.className.trim().split(/\\s+/).slice(0, 3).join('.')
            : '';
        const text = (el.innerText || el.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 60);
        const r = el.getBoundingClientRect();
        return {
            selector: tag + id + cls,
            text,
            rect: {
                left: Math.round(r.left * 10) / 10,
                top: Math.round(r.top * 10) / 10,
                right: Math.round(r.right * 10) / 10,
                bottom: Math.round(r.bottom * 10) / 10,
                width: Math.round(r.width * 10) / 10,
                height: Math.round(r.height * 10) / 10,
            },
            scrollWidth: el.scrollWidth,
            clientWidth: el.clientWidth,
        };
    }

    const overflowElements = [];
    if (hasDocOverflow) {
        const all = [...document.querySelectorAll('body *')];
        for (const el of all) {
            const style = getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden' || style.position === 'fixed') continue;
            // Skip elements inside intentional horizontal scroll containers (e.g. code blocks, tables).
            if (el.closest('pre, .code-block, table')) continue;
            const r = el.getBoundingClientRect();
            if (r.width === 0 || r.height === 0) continue;
            if (r.right > vw + 1.5 || r.left < -1.5) {
                // Prefer leaf or direct offender rather than huge wrappers.
                const hasOffendingChild = [...el.children].some(ch => {
                    const cr = ch.getBoundingClientRect();
                    return cr.width > 0 && cr.height > 0 && (cr.right > vw + 1.5 || cr.left < -1.5);
                });
                if (!hasOffendingChild) {
                    overflowElements.push(describeEl(el));
                    if (overflowElements.length >= 5) break;
                }
            }
        }
        if (overflowElements.length === 0) {
            overflowElements.push(describeEl(document.body));
        }
    }

    // Known-area occlusion checks.
    const occlusions = [];
    const header = document.querySelector('.masthead');
    const h1 = document.querySelector('main h1:not(.sr-only)');
    if (header && h1) {
        const hr = header.getBoundingClientRect();
        const tr = h1.getBoundingClientRect();
        if (hr.height > 0 && tr.height > 0 && tr.top < hr.bottom - 2 && tr.bottom > hr.top + 2) {
            occlusions.push({
                area: 'masthead_vs_h1',
                header: describeEl(header),
                target: describeEl(h1),
            });
        }
    }

    // Check masthead controls do not overlap each other.
    if (header) {
        const items = [...header.querySelectorAll('.brand, .nav-search, #depth-toggle, #theme-toggle, #menu-toggle, #navigation a')]
            .filter(el => {
                const st = getComputedStyle(el);
                const r = el.getBoundingClientRect();
                return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 1 && r.height > 1;
            });
        for (let i = 0; i < items.length; i++) {
            const a = items[i].getBoundingClientRect();
            for (let j = i + 1; j < items.length; j++) {
                const b = items[j].getBoundingClientRect();
                const overlapX = Math.min(a.right, b.right) - Math.max(a.left, b.left);
                const overlapY = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
                if (overlapX > 3 && overlapY > 3) {
                    occlusions.push({
                        area: 'masthead_controls_overlap',
                        first: describeEl(items[i]),
                        second: describeEl(items[j]),
                    });
                }
            }
        }
    }

    // Check floating player does not cover the masthead.
    const floating = document.querySelector('.floating-player .deck');
    if (header && floating) {
        const hr = header.getBoundingClientRect();
        const fr = floating.getBoundingClientRect();
        if (fr.width > 0 && fr.height > 0 && fr.top < hr.bottom - 2 && fr.bottom > hr.top + 2) {
            occlusions.push({
                area: 'floating_player_vs_masthead',
                header: describeEl(header),
                floating: describeEl(floating),
            });
        }
    }

    // Check key UI components for unintended clipping / text truncation.
    const truncations = [];
    const trackedSelectors = '.profile, .find, .music-panel, .soup-pot, .metrics, .post-row, .keys';
    for (const el of document.querySelectorAll(trackedSelectors)) {
        const style = getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden') continue;
        const r = el.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) continue;
        const overflowX = style.overflowX;
        if (overflowX === 'auto' || overflowX === 'scroll') continue;
        if (el.scrollWidth > el.clientWidth + 3) {
            truncations.push(describeEl(el));
        }
    }

    return {
        viewport: { width: vw, height: vh },
        docScrollWidth,
        hasDocOverflow,
        overflowElements,
        occlusions,
        truncations,
    };
}
"""


def _safe_filename(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", text).strip("-") or "item"


def _save_failure_shot(page: Any, out_dir: Path, name: str) -> str:
    base = _safe_filename(name)
    candidate = out_dir / f"fail-{base}.png"
    idx = 1
    while candidate.exists():
        candidate = out_dir / f"fail-{base}-{idx}.png"
        idx += 1
    page.screenshot(path=str(candidate), full_page=False)
    return str(candidate)


def _run_responsive_suite(
    session: BrowserSession,
    repo_root: Path,
    base_url: str,
    out_dir: Path,
    *,
    explicit_pages: list[str] | None = None,
    explicit_viewports: list[str] | None = None,
    slug: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []

    if explicit_pages:
        pages = [resolve_page_target(repo_root, p, slug=slug) for p in explicit_pages]
    else:
        raw_pages = [
            "home",
            "article",
            "about",
            "tags",
            "/projects/",
            "/projects/blog-server/",
            "/projects/hills/",
        ]
        if url_path_exists(base_url, "/lake/"):
            raw_pages.insert(1, "lake")
        pages = []
        for p in raw_pages:
            try:
                pages.append(resolve_page_target(repo_root, p, slug=slug))
            except BrowserPrereqError:
                continue

    if explicit_viewports:
        viewports: list[ViewportPreset] = [parse_viewport(v) for v in explicit_viewports]
    else:
        viewports = [VIEWPORT_PRESETS[name] for name in ALL_VIEWPORT_ORDER]

    for vp in viewports:
        context = session.new_context(vp, deterministic=False)
        try:
            page = context.new_page()
            for page_name, url_path in pages:
                url = f"{base_url}{url_path}"
                resp = page.goto(url, wait_until="load", timeout=20000)
                status = resp.status if resp is not None else None
                wait_for_page_ready(page, deterministic=False)
                if status is None or status >= 400:
                    checks.append(
                        {
                            "name": f"responsive:{page_name}:{vp.name}",
                            "status": "failed",
                            "url": url,
                            "viewport": f"{vp.width}x{vp.height}",
                            "http_status": status,
                        }
                    )
                    errors.append(
                        {
                            "check": f"responsive:{page_name}:{vp.name}",
                            "page": page_name,
                            "url": url,
                            "viewport": f"{vp.width}x{vp.height}",
                            "message": f"页面访问失败（HTTP {status}）：{url}",
                        }
                    )
                    continue

                audit = page.evaluate(_OVERFLOW_JS, vp.width)
                has_overflow = bool(audit["hasDocOverflow"])
                occlusions = list(audit["occlusions"])
                truncations = list(audit["truncations"])
                ok = not has_overflow and not occlusions and not truncations

                shot_path: str | None = None
                if not ok:
                    shot_path = _save_failure_shot(
                        page, out_dir, f"responsive-{page_name}-{vp.name}"
                    )
                    artifacts.append(
                        {
                            "type": "failure_screenshot",
                            "check": f"responsive:{page_name}:{vp.name}",
                            "path": shot_path,
                        }
                    )

                check_entry: dict[str, Any] = {
                    "name": f"responsive:{page_name}:{vp.name}",
                    "status": "passed" if ok else "failed",
                    "page": page_name,
                    "url": url,
                    "viewport": f"{vp.width}x{vp.height}",
                    "doc_scroll_width": audit["docScrollWidth"],
                    "overflow_elements": audit["overflowElements"],
                    "occlusions": occlusions,
                    "truncations": truncations,
                }
                if shot_path:
                    check_entry["screenshot"] = shot_path
                checks.append(check_entry)

                if has_overflow:
                    offender = audit["overflowElements"][0]
                    errors.append(
                        {
                            "check": f"responsive:{page_name}:{vp.name}",
                            "kind": "horizontal_overflow",
                            "page": page_name,
                            "url": url,
                            "viewport": f"{vp.width}x{vp.height}",
                            "element": offender["selector"],
                            "element_rect": offender["rect"],
                            "doc_scroll_width": audit["docScrollWidth"],
                            "screenshot": shot_path,
                            "message": (
                                f"横向溢出：{page_name} @ {vp.width}×{vp.height} "
                                f"(scrollWidth={audit['docScrollWidth']} > {vp.width})，"
                                f"定位元素 `{offender['selector']}`"
                            ),
                            "next_step": f"查看失败截图 {shot_path} 并检查对应元素宽度/换行约束。",
                        }
                    )
                if occlusions:
                    first_occ = occlusions[0]
                    errors.append(
                        {
                            "check": f"responsive:{page_name}:{vp.name}",
                            "kind": "occlusion",
                            "page": page_name,
                            "url": url,
                            "viewport": f"{vp.width}x{vp.height}",
                            "area": first_occ["area"],
                            "screenshot": shot_path,
                            "message": f"已知区域遮挡：{page_name} @ {vp.width}×{vp.height} ({first_occ['area']})",
                            "next_step": f"查看失败截图 {shot_path} 并调整定位/间距。",
                        }
                    )
                if truncations:
                    first_tr = truncations[0]
                    errors.append(
                        {
                            "check": f"responsive:{page_name}:{vp.name}",
                            "kind": "truncation",
                            "page": page_name,
                            "url": url,
                            "viewport": f"{vp.width}x{vp.height}",
                            "element": first_tr["selector"],
                            "screenshot": shot_path,
                            "message": (
                                f"容器内截断溢出：{page_name} @ {vp.width}×{vp.height} "
                                f"元素 `{first_tr['selector']}` (scrollWidth={first_tr['scrollWidth']} > clientWidth={first_tr['clientWidth']})"
                            ),
                            "next_step": f"查看失败截图 {shot_path} 并检查容器溢出与文字换行。",
                        }
                    )
        finally:
            context.close()

    return checks, errors, artifacts


def _run_core_suite(
    session: BrowserSession,
    repo_root: Path,
    base_url: str,
    out_dir: Path,
    *,
    slug: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []

    post_slug = slug or discover_first_post_slug(repo_root)
    desktop = VIEWPORT_PRESETS["desktop"]
    mobile = VIEWPORT_PRESETS["mobile"]

    # 1. Desktop navigation, back links, theme persistence, article TOC/anchors/code/images, keyboard.
    ctx = session.new_context(desktop, deterministic=False)
    try:
        page = ctx.new_page()
        page.goto(f"{base_url}/", wait_until="load", timeout=20000)
        home_ready = wait_for_page_ready(page, deterministic=False)

        # Images on home
        img_ok = len(home_ready["broken_images"]) == 0
        checks.append(
            {
                "name": "core:home_images",
                "status": "passed" if img_ok else "failed",
                "checked": home_ready["images_checked"],
                "broken": home_ready["broken_images"],
            }
        )
        if not img_ok:
            errors.append(
                {
                    "check": "core:home_images",
                    "message": f"首页存在损坏图片：{home_ready['broken_images']}",
                }
            )

        # A history traversal must restore the expanded lists before restoring scroll.
        groups = page.locator(".journal-group:has(.journal-toggle)")
        if groups.count():
            name = "core:journal_navigation"
            try:
                for group in groups.all():
                    assert group.locator(".post-row:visible").count() == 2
                    group.locator(".journal-toggle").click()
                    group.locator(".journal-extra a").first.wait_for(state="visible", timeout=2500)
                    assert 3 <= group.locator(".post-row:visible").count() <= 6
                page.wait_for_timeout(350)
                link = groups.last.locator(".journal-extra h2 a").last
                target = link.get_attribute("href")
                link.evaluate("el => el.scrollIntoView({block: 'center', behavior: 'instant'})")
                page.evaluate("""() => document.addEventListener('astro:before-preparation', () => {
                    window.homeDepartureY = scrollY;
                }, {once: true})""")
                link.click()
                page.wait_for_url(f"**{target}", timeout=5000)
                page.locator("article.post").wait_for(timeout=5000)
                settled = "() => !document.documentElement.hasAttribute('data-transition')"
                page.wait_for_function(settled, timeout=5000)
                page.go_back()
                page.wait_for_url(f"{base_url}/", timeout=5000)
                link.wait_for(state="visible", timeout=3500)
                page.wait_for_function(settled, timeout=5000)
                delta = page.evaluate("Math.abs(window.homeDepartureY - scrollY)")
                assert delta < 12, f"返回首页时位置偏移 {delta}px"
                for group in groups.all():
                    assert group.locator(".post-row:visible").count() > 2
                    group.locator(".journal-toggle").click()
                    group.locator(".journal-extra").wait_for(state="hidden", timeout=2500)
                checks.append({"name": name, "status": "passed"})
            except Exception as exc:
                checks.append({"name": name, "status": "failed"})
                errors.append({"check": name, "message": f"首页栏目展开、返回或收起失败：{exc}"})
                page.goto(f"{base_url}/", wait_until="load", timeout=20000)
            page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")

        # Theme toggle & persistence across navigation + reload
        has_toggle = page.locator("#theme-toggle").count() > 0
        if not has_toggle:
            checks.append(
                {
                    "name": "core:theme_persistence",
                    "status": "failed",
                    "missing_kind": "required_missing",
                    "reason": "首页缺少 #theme-toggle 主题切换按钮",
                }
            )
            errors.append(
                {
                    "check": "core:theme_persistence",
                    "message": "任务要求缺失：未找到 #theme-toggle 按钮。",
                }
            )
        else:
            before_theme = page.evaluate("() => document.documentElement.dataset.theme")
            page.locator("#theme-toggle").click()
            after_theme = page.evaluate("() => document.documentElement.dataset.theme")
            saved_theme = page.evaluate("() => localStorage.getItem('blog-theme')")
            page.reload(wait_until="load")
            reloaded_theme = page.evaluate("() => document.documentElement.dataset.theme")
            theme_ok = (
                before_theme != after_theme
                and saved_theme == after_theme
                and reloaded_theme == after_theme
            )
            checks.append(
                {
                    "name": "core:theme_persistence",
                    "status": "passed" if theme_ok else "failed",
                    "before": before_theme,
                    "after": after_theme,
                    "reloaded": reloaded_theme,
                }
            )
            if not theme_ok:
                shot = _save_failure_shot(page, out_dir, "core-theme")
                artifacts.append(
                    {"type": "failure_screenshot", "check": "core:theme_persistence", "path": shot}
                )
                errors.append(
                    {
                        "check": "core:theme_persistence",
                        "message": f"主题持久化失败（before={before_theme}, after={after_theme}, saved={saved_theme}, reloaded={reloaded_theme}）",
                        "screenshot": shot,
                    }
                )

        # Navigation: home -> article -> back to home
        article_link = page.locator('a[href^="/posts/"]:not([href="/posts/"]):visible').first
        if article_link.count() == 0:
            checks.append(
                {
                    "name": "core:navigation_and_back",
                    "status": "skipped",
                    "missing_kind": "expected_missing",
                    "reason": "首页未找到文章链接",
                }
            )
        else:
            article_link.click()
            page.wait_for_function(
                "() => location.pathname.startsWith('/posts/') && location.pathname !== '/posts/'",
                timeout=10000,
            )
            page.wait_for_timeout(200)
            article_url = page.url
            article_ready = wait_for_page_ready(page, deterministic=False)

            # Check article images
            art_img_ok = len(article_ready["broken_images"]) == 0
            checks.append(
                {
                    "name": "core:article_images",
                    "status": "passed" if art_img_ok else "failed",
                    "url": article_url,
                    "checked": article_ready["images_checked"],
                    "broken": article_ready["broken_images"],
                }
            )
            if not art_img_ok:
                errors.append(
                    {
                        "check": "core:article_images",
                        "message": f"文章页存在损坏图片：{article_ready['broken_images']}",
                    }
                )

            # Check TOC & anchors
            toc_details = page.locator(".toc details")
            if toc_details.count() == 0:
                checks.append(
                    {
                        "name": "core:article_toc_and_anchors",
                        "status": "skipped",
                        "missing_kind": "expected_missing",
                        "reason": "当前文章没有生成目录（无二级/三级标题）",
                    }
                )
            else:
                toc_open_desktop = toc_details.evaluate("el => el.open")
                anchor_audit = page.evaluate(
                    """() => {
                        const links = [...document.querySelectorAll('.toc a[href^="#"]')];
                        const missing = [];
                        for (const a of links) {
                            const id = decodeURIComponent(a.hash.slice(1));
                            if (!document.getElementById(id)) missing.push(id);
                        }
                        return { total: links.length, missing };
                    }"""
                )
                # Test collapsible TOC section toggle if present
                toggle_ok = True
                toc_toggles = page.locator("[data-toc-toggle]")
                if toc_toggles.count() > 0:
                    first_toggle = toc_toggles.first
                    exp_before = first_toggle.get_attribute("aria-expanded")
                    first_toggle.click()
                    exp_after = first_toggle.get_attribute("aria-expanded")
                    toggle_ok = exp_before != exp_after

                # Click a TOC anchor link and verify scroll / hash
                toc_link = page.locator('.toc a[href^="#"]').nth(
                    min(1, max(0, anchor_audit["total"] - 1))
                )
                toc_link.click()
                page.wait_for_timeout(200)
                active_mark = page.locator('.toc [aria-current="location"]').count() > 0
                toc_ok = (
                    bool(toc_open_desktop)
                    and anchor_audit["total"] > 0
                    and len(anchor_audit["missing"]) == 0
                    and toggle_ok
                )
                checks.append(
                    {
                        "name": "core:article_toc_and_anchors",
                        "status": "passed" if toc_ok else "failed",
                        "toc_open_desktop": toc_open_desktop,
                        "anchors_total": anchor_audit["total"],
                        "missing_anchors": anchor_audit["missing"],
                        "toggle_ok": toggle_ok,
                        "active_mark_visible": active_mark,
                    }
                )
                if not toc_ok:
                    errors.append(
                        {
                            "check": "core:article_toc_and_anchors",
                            "message": f"TOC/锚点检查失败（open={toc_open_desktop}, missing={anchor_audit['missing']}, toggle_ok={toggle_ok}）",
                        }
                    )

            # Check code blocks & copy button
            code_audit = page.evaluate(
                """() => {
                    const pres = [...document.querySelectorAll('.article-body pre')];
                    const wrapped = pres.filter(p => p.closest('.code-block') && p.closest('.code-block').querySelector('.copy-code-btn'));
                    return {
                        total: pres.length,
                        wrapped: wrapped.length,
                        docOverflow: document.documentElement.scrollWidth > window.innerWidth + 1,
                    };
                }"""
            )
            if code_audit["total"] == 0:
                checks.append(
                    {
                        "name": "core:article_code_blocks",
                        "status": "skipped",
                        "missing_kind": "expected_missing",
                        "reason": "当前文章未包含代码块",
                    }
                )
            else:
                code_ok = (
                    code_audit["wrapped"] == code_audit["total"] and not code_audit["docOverflow"]
                )
                checks.append(
                    {
                        "name": "core:article_code_blocks",
                        "status": "passed" if code_ok else "failed",
                        **code_audit,
                    }
                )
                if not code_ok:
                    errors.append(
                        {
                            "check": "core:article_code_blocks",
                            "message": f"代码块增强或溢出检查失败：{code_audit}",
                        }
                    )

            # Test back-to-top button when scrolled
            page.evaluate("() => window.scrollTo({ top: 500, behavior: 'instant' })")
            page.wait_for_timeout(150)
            btt = page.locator("#back-to-top")
            btt_visible = btt.count() > 0 and not btt.is_hidden()

            # Navigate back via .back-link
            back_link = page.locator(".back-link")
            back_ok = False
            if back_link.count() > 0:
                back_link.click()
                page.wait_for_function("() => location.pathname === '/'", timeout=10000)
                back_ok = page.evaluate("() => location.pathname === '/'")
            checks.append(
                {
                    "name": "core:navigation_and_back",
                    "status": "passed" if back_ok else "failed",
                    "article_url": article_url,
                    "back_to_top_visible": btt_visible,
                }
            )
            if not back_ok:
                errors.append(
                    {
                        "check": "core:navigation_and_back",
                        "message": "从文章详情点击 `.back-link` 未能返回首页。",
                    }
                )

        # Lake is now the primary homepage.
        page.goto(f"{base_url}/", wait_until="load", timeout=20000)
        wait_for_page_ready(page, deterministic=False)
        search_input = page.locator(".hero-search input")
        if search_input.count() > 0:
            page.keyboard.press("/")
            focused = page.evaluate(
                "() => document.activeElement === document.querySelector('.hero-search input')"
            )
            search_input.fill("SSH")
            matches_count = page.locator(".hero-search .search-results a:not([hidden])").count()
            page.keyboard.press("Escape")
            # The dropdown fades out, so wait for it rather than checking the same frame.
            try:
                page.locator(".hero-search .search-results").wait_for(state="hidden", timeout=2000)
                hidden_after_esc = True
            except Exception:  # noqa: BLE001
                hidden_after_esc = False
            lake_ok = focused and matches_count > 0 and hidden_after_esc
            checks.append(
                {
                    "name": "core:lake_search_keyboard",
                    "status": "passed" if lake_ok else "failed",
                    "slash_focused": focused,
                    "matches_for_ssh": matches_count,
                    "escape_dismissed": hidden_after_esc,
                }
            )
            if not lake_ok:
                errors.append(
                    {
                        "check": "core:lake_search_keyboard",
                        "message": f"湖畔页搜索键盘交互失败（focused={focused}, matches={matches_count}, esc={hidden_after_esc}）",
                    }
                )
        else:
            errors.append({"check": "core:lake_search_keyboard", "message": "湖畔首页缺少搜索框"})

        # Search matching: every word must match in any order, spaces are optional, and h2 titles count.
        if search_input.count() > 0:
            litellm, agent = "/posts/first-post/", "/posts/local-ai-agent-api-guide/"
            expected = {
                "ssh 隧道": [litellm],
                "Agent 本地": [agent],
                "ccswitch": [agent],
                "lite llm": [litellm, "/tags/litellm/"],
                "ＬｉｔｅＬＬＭ": [litellm, "/tags/litellm/"],
                "故障排查": [litellm],
                "为远端服务器代发请求": [litellm],
                "官方订阅": [agent],
                "Docker": ["/projects/blog-server/"],
                "代理": [],
            }
            mismatches = {}
            search_input.focus()
            for query, hrefs in expected.items():
                search_input.fill(query)
                got = page.eval_on_selector_all(
                    ".hero-search .search-results a:not([hidden])",
                    "as => as.map(a => a.getAttribute('href').split('#')[0])",
                )
                if got != hrefs:
                    mismatches[query] = got
            # A match in an h2 names that section and links to its anchor.
            search_input.fill("为远端服务器代发请求")
            section = page.evaluate(
                """() => { const a = document.querySelector('.hero-search .search-results a:not([hidden])');
                    return { href: a?.getAttribute('href'), note: a?.querySelector('small')?.textContent } }"""
            )
            if not (
                (section["href"] or "").startswith(litellm + "#")
                and (section["note"] or "").startswith("命中小节 · ")
            ):
                mismatches["为远端服务器代发请求 (section)"] = section
            # The first result is highlighted; arrows move it while focus stays in the field; Enter opens it.
            search_input.fill("SSH")
            first = page.evaluate(
                "() => document.querySelector('.hero-search .search-results [aria-selected=true]')?.getAttribute('href')"
            )
            page.keyboard.press("ArrowDown")
            state = page.evaluate(
                """() => { const i = document.querySelector('.hero-search input');
                    const s = document.querySelector('.hero-search .search-results [aria-selected=true]');
                    return { focused: document.activeElement === i, href: s?.getAttribute('href'),
                             active: i.getAttribute('aria-activedescendant') === s?.id,
                             expanded: i.getAttribute('aria-expanded'),
                             status: document.querySelector('.hero-search [role=status]').textContent,
                             count: document.querySelector('.hero-search .search-count').textContent } }"""
            )
            page.keyboard.press("Enter")
            page.wait_for_function(
                f"() => location.pathname === {json.dumps((state['href'] or '').split('#')[0])}",
                timeout=10000,
            )
            keyboard_ok = (
                first is not None
                and state["href"] not in (None, first)
                and state["focused"]
                and state["active"]
                and state["expanded"] == "true"
                and state["status"] == "找到 2 条"
                and state["count"] == "2 条结果"
            )
            match_ok = not mismatches and keyboard_ok
            checks.append(
                {
                    "name": "core:search_matching",
                    "status": "passed" if match_ok else "failed",
                    "mismatches": mismatches,
                    "keyboard": state,
                }
            )
            if not match_ok:
                errors.append(
                    {
                        "check": "core:search_matching",
                        "message": f"搜索匹配或键盘选择不符合预期（mismatches={mismatches}, keyboard={state}）",
                    }
                )
            page.goto(f"{base_url}/", wait_until="load", timeout=20000)
            wait_for_page_ready(page, deterministic=False)
            page.keyboard.press("/")
            search_input.fill("SSH")
            page.keyboard.press("Escape")

        # Continue from the dismissed search to verify that quiet mode keeps the query.
        switch = page.locator("#quiet-switch")
        dock = page.locator("#quiet-dock")
        quiet_ok = False
        if switch.count() and search_input.count():
            switch.click()
            pinned = dock.is_visible() and page.locator(".masthead").evaluate("el => el.inert")
            if pinned:
                dock.locator(".quiet-sound").click()
                opened = page.locator("#ambient").is_visible()
                page.keyboard.press("Escape")
                page.wait_for_selector("#ambient", state="hidden", timeout=3000)
                kept = dock.is_visible()
                page.keyboard.press("Escape")
                quiet_ok = (
                    opened and kept and dock.is_hidden() and search_input.input_value() == "SSH"
                )
        checks.append({"name": "core:quiet_mode", "status": "passed" if quiet_ok else "failed"})
        if not quiet_ok:
            errors.append(
                {
                    "check": "core:quiet_mode",
                    "message": "检查固定静景、环境音面板退出顺序与搜索词保留。",
                }
            )

        # The masthead carries search instead of a site title. On the home page only one search is
        # usable at a time: the hero box at the top, the masthead box once the hero scrolls away.
        visible_boxes = """() => [...document.querySelectorAll('.find[data-search]')]
            .filter(f => { const r = f.getBoundingClientRect();
                return f.offsetParent && getComputedStyle(f).visibility !== 'hidden' && !f.inert
                    && r.bottom > 0 && r.top < innerHeight; })
            .map(f => f.dataset.search)"""
        page.goto(f"{base_url}/", wait_until="load", timeout=20000)
        wait_for_page_ready(page, deterministic=False)
        no_title = page.locator(".masthead .brand").count() == 0
        home_top = page.evaluate(visible_boxes)
        page.evaluate("() => window.scrollTo({ top: 900, behavior: 'instant' })")
        page.wait_for_function(
            "() => document.querySelector('.masthead').hasAttribute('data-search-ready')",
            timeout=5000,
        )
        page.wait_for_timeout(450)
        home_scrolled = page.evaluate(visible_boxes)
        page.keyboard.press("/")
        slash_target = page.evaluate(
            "() => document.activeElement?.closest('.find')?.dataset.search ?? null"
        )
        page.keyboard.press("Escape")
        page.goto(article_url or f"{base_url}/posts/first-post/", wait_until="load")
        wait_for_page_ready(page, deterministic=False)
        article_boxes = page.evaluate(visible_boxes)
        masthead_ok = (
            no_title
            and home_top == ["hero-search"]
            and home_scrolled == ["nav-search"]
            and slash_target == "nav-search"
            and article_boxes == ["nav-search"]
        )
        masthead_state = {
            "no_title": no_title,
            "home_top": home_top,
            "home_scrolled": home_scrolled,
            "slash_target": slash_target,
            "article": article_boxes,
        }
        checks.append(
            {
                "name": "core:search_masthead",
                "status": "passed" if masthead_ok else "failed",
                **masthead_state,
            }
        )
        if not masthead_ok:
            errors.append(
                {
                    "check": "core:search_masthead",
                    "message": f"顶栏搜索不符合预期：{masthead_state}",
                }
            )

        page.goto(f"{base_url}/", wait_until="load", timeout=20000)
        page.keyboard.press("Tab")
        active_tag = page.evaluate(
            "() => document.activeElement ? document.activeElement.tagName.toLowerCase() : 'none'"
        )
        tab_ok = active_tag in {"a", "button", "input", "summary"}
        checks.append(
            {
                "name": "core:keyboard_tab",
                "status": "passed" if tab_ok else "failed",
                "first_focus_tag": active_tag,
            }
        )
        if not tab_ok:
            errors.append(
                {
                    "check": "core:keyboard_tab",
                    "message": f"键盘 Tab 未聚焦到可交互元素（当前：{active_tag}）",
                }
            )
    finally:
        ctx.close()

    # 2. Mobile touch simulation: swipe scroll, tap, mobile menu + Escape, narrow TOC collapsed.
    m_ctx = session.new_context(mobile, deterministic=False)
    try:
        m_page = m_ctx.new_page()
        m_page.goto(f"{base_url}/", wait_until="load", timeout=20000)
        wait_for_page_ready(m_page, deterministic=False)

        # Mobile menu toggle + Escape close + focus return
        menu_btn = m_page.locator("#menu-toggle")
        if menu_btn.count() == 0:
            checks.append(
                {
                    "name": "core:mobile_menu",
                    "status": "failed",
                    "missing_kind": "required_missing",
                    "reason": "移动端缺少 #menu-toggle 导航按钮",
                }
            )
            errors.append(
                {"check": "core:mobile_menu", "message": "移动端缺少 #menu-toggle 按钮。"}
            )
        else:
            menu_btn.tap()
            m_page.wait_for_timeout(150)
            expanded = menu_btn.get_attribute("aria-expanded") == "true"
            nav_height = m_page.evaluate(
                "() => document.querySelector('#navigation')?.getBoundingClientRect().height || 0"
            )
            m_page.keyboard.press("Escape")
            m_page.wait_for_timeout(100)
            collapsed = menu_btn.get_attribute("aria-expanded") == "false"
            focused_back = m_page.evaluate("() => document.activeElement?.id === 'menu-toggle'")
            menu_ok = expanded and nav_height > 0 and collapsed and focused_back
            checks.append(
                {
                    "name": "core:mobile_menu",
                    "status": "passed" if menu_ok else "failed",
                    "expanded": expanded,
                    "nav_height": round(nav_height, 1),
                    "collapsed_on_escape": collapsed,
                    "focus_returned": focused_back,
                }
            )
            if not menu_ok:
                shot = _save_failure_shot(m_page, out_dir, "core-mobile-menu")
                artifacts.append(
                    {"type": "failure_screenshot", "check": "core:mobile_menu", "path": shot}
                )
                errors.append(
                    {
                        "check": "core:mobile_menu",
                        "message": f"移动菜单触控/Escape 交互失败（expanded={expanded}, nav_h={nav_height}, esc={collapsed}, focus={focused_back}）",
                        "screenshot": shot,
                    }
                )

        # Touch swipe scroll via CDP Input.dispatchTouchEvent
        cdp = m_ctx.new_cdp_session(m_page)
        m_page.evaluate("() => window.scrollTo({ top: 0, behavior: 'instant' })")
        m_page.wait_for_timeout(120)
        cdp.send(
            "Input.dispatchTouchEvent",
            {"type": "touchStart", "touchPoints": [{"x": 190, "y": 620}]},
        )
        for y in range(600, 240, -18):
            cdp.send(
                "Input.dispatchTouchEvent",
                {"type": "touchMove", "touchPoints": [{"x": 190, "y": y}]},
            )
            m_page.wait_for_timeout(16)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        m_page.wait_for_timeout(350)
        scroll_y = m_page.evaluate("() => window.scrollY")
        masthead_top = m_page.evaluate(
            "() => Math.round(document.querySelector('.masthead')?.getBoundingClientRect().top ?? -999)"
        )
        # Tap the visible article list, excluding hidden search suggestions.
        m_page.evaluate("() => window.scrollTo({ top: 0, behavior: 'instant' })")
        m_page.wait_for_timeout(120)
        tap_target = m_page.locator(".lake-posts h2 a").first
        before_path = m_page.evaluate("() => location.pathname")
        tap_ok = False
        if tap_target.count() > 0:
            tap_target.tap()
            m_page.wait_for_timeout(400)
            after_path = m_page.evaluate("() => location.pathname")
            tap_ok = after_path != before_path

        touch_ok = scroll_y > 120 and masthead_top == 0 and tap_ok
        checks.append(
            {
                "name": "core:mobile_touch_scroll_and_tap",
                "status": "passed" if touch_ok else "failed",
                "scroll_y_after_swipe": round(scroll_y, 1),
                "masthead_top": masthead_top,
                "tap_navigated": tap_ok,
            }
        )
        if not touch_ok:
            shot = _save_failure_shot(m_page, out_dir, "core-mobile-touch")
            artifacts.append(
                {
                    "type": "failure_screenshot",
                    "check": "core:mobile_touch_scroll_and_tap",
                    "path": shot,
                }
            )
            errors.append(
                {
                    "check": "core:mobile_touch_scroll_and_tap",
                    "message": f"手机触控滑动或点击未达预期（scrollY={scroll_y}, masthead_top={masthead_top}, tap={tap_ok}）",
                    "screenshot": shot,
                }
            )

        # Narrow viewport TOC default collapsed
        if post_slug:
            m_page.goto(f"{base_url}/posts/{post_slug}/", wait_until="load", timeout=20000)
            toc = m_page.locator(".toc details")
            if toc.count() > 0:
                is_open = toc.evaluate("el => el.open")
                checks.append(
                    {
                        "name": "core:mobile_toc_collapsed",
                        "status": "passed" if not is_open else "failed",
                        "toc_open_mobile": is_open,
                    }
                )
                if is_open:
                    errors.append(
                        {
                            "check": "core:mobile_toc_collapsed",
                            "message": "窄屏（390px）下文章目录未默认折叠。",
                        }
                    )
    finally:
        m_ctx.close()

    # 3. Reduced motion preference
    rm_ctx = session.new_context(desktop, deterministic=False, reduced_motion="reduce")
    try:
        rm_page = rm_ctx.new_page()
        rm_page.goto(f"{base_url}/projects/hills/", wait_until="load", timeout=20000)
        wait_for_page_ready(rm_page, deterministic=False)
        rm_matches = rm_page.evaluate(
            "() => matchMedia('(prefers-reduced-motion: reduce)').matches"
        )
        pot_btn = rm_page.locator(".soup-pot button").first
        if pot_btn.count() > 0:
            pot_btn.click()
            rm_page.wait_for_timeout(150)
            pot_state = rm_page.locator(".soup-pot").first.get_attribute("data-state")
            rm_ok = rm_matches and pot_state == "ready"
            checks.append(
                {
                    "name": "core:reduced_motion",
                    "status": "passed" if rm_ok else "failed",
                    "media_matches": rm_matches,
                    "soup_state_on_click": pot_state,
                }
            )
            if not rm_ok:
                errors.append(
                    {
                        "check": "core:reduced_motion",
                        "message": f"减少动态效果偏好下煮锅未直接进入 ready（state={pot_state}）",
                    }
                )
        else:
            checks.append(
                {
                    "name": "core:reduced_motion",
                    "status": "skipped",
                    "missing_kind": "expected_missing",
                    "reason": "当前页面未包含 .soup-pot 组件",
                }
            )
    finally:
        rm_ctx.close()

    # 4. Homepage depth-of-field mode: toggle, persistence, top-25%-only scroll curve,
    #    bottom/middle clarity, reverse-scroll clearance, clarity recovery,
    #    mobile half-strength, reduced-motion default off, storage fault tolerance, ClientRouter round-trip.
    depth_details: dict[str, Any] = {}
    depth_ok = False
    depth_error: str | None = None
    d_ctx = session.new_context(desktop, deterministic=False)
    try:
        d_page = d_ctx.new_page()
        d_page.goto(f"{base_url}/", wait_until="load", timeout=20000)
        wait_for_page_ready(d_page, deterministic=False)

        toggle = d_page.locator("#depth-toggle")
        assert toggle.count() == 1 and toggle.is_visible(), "首页缺少可见的 #depth-toggle 光圈按钮"
        assert d_page.evaluate("() => document.documentElement.dataset.depth") == "on"
        assert toggle.get_attribute("aria-pressed") == "true"
        assert (toggle.get_attribute("aria-label") or "").strip() != ""
        title_on = toggle.get_attribute("title") or ""
        assert "已开启" in title_on or "关闭" in title_on, f"开启态标题不清晰：{title_on}"

        # Position button next to #theme-toggle
        btn_gap = d_page.evaluate("""() => {
            const d = document.getElementById('depth-toggle')?.getBoundingClientRect();
            const t = document.getElementById('theme-toggle')?.getBoundingClientRect();
            return d && t ? { dx: Math.round(t.left - d.right), dy: Math.round(Math.abs(t.top - d.top)) } : null;
        }""")
        assert btn_gap is not None and -2 <= btn_gap["dx"] <= 24 and btn_gap["dy"] <= 4, (
            f"按钮位置异常：{btn_gap}"
        )

        # Helper to parse filter blur px, opacity, inline depth vars, and center position
        read_card_js = """(sel) => {
            const el = document.querySelector(sel);
            if (!el) return null;
            const cs = getComputedStyle(el);
            const r = el.getBoundingClientRect();
            const m = cs.filter.match(/blur\\(([\\d.]+)px\\)/);
            return {
                filter: cs.filter,
                blur: m ? parseFloat(m[1]) : 0,
                opacity: parseFloat(cs.opacity),
                depthFilterVar: el.style.getPropertyValue('--depth-filter').trim(),
                depthOpacityVar: el.style.getPropertyValue('--depth-opacity').trim(),
                backdrop: cs.backdropFilter || cs.webkitBackdropFilter || '',
                centerY: Math.round(r.top + r.height / 2),
                vh: window.innerHeight,
            };
        }"""

        # Scroll first article card to viewport center -> completely sharp (blur=0, opacity=1)
        d_page.evaluate("""() => {
            const card = document.querySelector('.lake-posts > li.post-row');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - window.innerHeight / 2;
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(120)
        center_state = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert (
            center_state["blur"] == 0
            and center_state["opacity"] == 1
            and center_state["depthFilterVar"] == ""
            and center_state["depthOpacityVar"] == ""
        ), f"视口中央卡片未保持完全清晰：{center_state}"
        assert "blur(" in center_state["backdrop"], f"玻璃效果缺失：{center_state}"

        # Card center just below the 25% threshold -> still completely sharp
        d_page.evaluate("""() => {
            const card = document.querySelector('.lake-posts > li.post-row');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - (window.innerHeight * 0.25 + 8);
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(140)
        below_threshold_state = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert (
            below_threshold_state["blur"] == 0
            and below_threshold_state["opacity"] == 1
            and below_threshold_state["depthFilterVar"] == ""
            and below_threshold_state["depthOpacityVar"] == ""
        ), f"25% 阈值下方卡片不应模糊或淡出：{below_threshold_state}"

        # Scroll first article card midway into top 25% (12.5%) -> smooth intermediate blur/fade
        d_page.evaluate("""() => {
            const card = document.querySelector('.lake-posts > li.post-row');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - window.innerHeight * 0.125;
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(160)
        top_mid_state = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert 0.45 <= top_mid_state["blur"] <= 0.75, (
            f"顶部 12.5% 处模糊度偏离原曲线：{top_mid_state}"
        )
        assert 0.84 <= top_mid_state["opacity"] <= 0.91, (
            f"顶部 12.5% 处透明度偏离原曲线：{top_mid_state}"
        )

        # Scroll first article card so its center is near top edge -> stronger blur up to 1.2px and opacity >= 0.75
        d_page.evaluate("""() => {
            const card = document.querySelector('.lake-posts > li.post-row');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - 40;
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(160)
        edge_state = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert 0.5 <= edge_state["blur"] <= 1.21, f"视口顶部文章卡片模糊度异常：{edge_state}"
        assert edge_state["blur"] > top_mid_state["blur"], (
            f"顶部越靠上模糊度应递增：{top_mid_state} -> {edge_state}"
        )
        assert 0.74 <= edge_state["opacity"] < 0.92, f"视口顶部文章卡片不透明度异常：{edge_state}"
        assert "blur(" in edge_state["backdrop"], f"模糊态玻璃效果缺失：{edge_state}"

        # Reverse scroll: scroll page back up so the blurred card returns to lower 75% -> blur/fade cleared
        d_page.evaluate("""() => {
            const card = document.querySelector('.lake-posts > li.post-row');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - window.innerHeight * 0.45;
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(160)
        reverse_clear_state = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert (
            reverse_clear_state["blur"] == 0
            and reverse_clear_state["opacity"] == 1
            and reverse_clear_state["depthFilterVar"] == ""
            and reverse_clear_state["depthOpacityVar"] == ""
        ), f"反向滚回中下部后未清除顶部景深：{reverse_clear_state}"

        # Bottom edge & entering from below: project card stays completely sharp with zero depth fade
        d_page.evaluate("""() => {
            const card = document.querySelector('.recent-project .project-card');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - (window.innerHeight + 12);
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(320)
        proj_entering = d_page.evaluate(read_card_js, ".recent-project .project-card")
        assert (
            proj_entering["blur"] == 0
            and proj_entering["depthFilterVar"] == ""
            and proj_entering["depthOpacityVar"] == ""
        ), f"从底边刚进入的卡片不应有景深模糊或降透明度：{proj_entering}"

        d_page.evaluate("""() => {
            const card = document.querySelector('.recent-project .project-card');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - (window.innerHeight - 60);
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(320)
        proj_bottom = d_page.evaluate(read_card_js, ".recent-project .project-card")
        assert (
            proj_bottom["blur"] == 0
            and proj_bottom["opacity"] == 1
            and proj_bottom["depthFilterVar"] == ""
            and proj_bottom["depthOpacityVar"] == ""
        ), f"视口底边项目卡片未保持完全清晰：{proj_bottom}"

        # Non-interference: masthead, search, player, os-widget, song-tail stay completely sharp
        untouched = d_page.evaluate("""() => {
            const sels = ['.masthead', '.hero-search', '.lake-player', '.os-widget', '.song-tail'];
            return sels.map(sel => {
                const el = document.querySelector(sel);
                if (!el) return { sel, missing: true };
                const cs = getComputedStyle(el);
                return { sel, filter: cs.filter, opacity: parseFloat(cs.opacity) };
            });
        }""")
        for item in untouched:
            assert not item.get("missing"), f"未找到元素 {item['sel']}"
            assert item["filter"] == "none" and item["opacity"] == 1, (
                f"非目标组件受景深影响：{item}"
            )

        # Clarity recovery (hover, focus, text selection, pointerdown) on a card in the top 25%
        d_page.evaluate("""() => {
            const card = document.querySelector('.lake-posts > li.post-row');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - 95;
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(200)
        top_card_blur = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert 0.4 <= top_card_blur["blur"] <= 1.21 and 0.74 <= top_card_blur["opacity"] < 0.94, (
            f"顶部景深区文章卡片模糊异常：{top_card_blur}"
        )

        hover_pt = d_page.evaluate("""() => {
            const r = document.querySelector('.lake-posts > li.post-row').getBoundingClientRect();
            const h = document.querySelector('.masthead')?.getBoundingClientRect();
            const minY = Math.max(r.top + 8, (h ? h.bottom : 64) + 8);
            const y = Math.min(r.bottom - 8, Math.max(minY, (minY + r.bottom) / 2));
            return { x: r.left + 80, y };
        }""")
        wait_clear_js = """(sel) => {
            const el = document.querySelector(sel);
            if (!el) return false;
            const cs = getComputedStyle(el);
            return cs.filter === 'none' && parseFloat(cs.opacity) === 1;
        }"""

        def wait_for_clarity(sel: str) -> None:
            try:
                d_page.wait_for_function(wait_clear_js, arg=sel, timeout=1000)
            except Exception:  # noqa: BLE001
                pass

        d_page.mouse.move(hover_pt["x"], hover_pt["y"])
        wait_for_clarity(".lake-posts > li.post-row")
        card_hover = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert card_hover["blur"] == 0 and card_hover["opacity"] == 1, (
            f"悬停未恢复清晰：{card_hover}"
        )

        # Move pointer away, then test keyboard focus recovery
        d_page.mouse.move(10, 10)
        d_page.wait_for_timeout(160)
        card_unhover = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert card_unhover["blur"] > 0.3, f"移开鼠标未恢复景深：{card_unhover}"

        d_page.evaluate(
            "() => document.querySelector('.lake-posts > li.post-row h2 a')?.focus({ preventScroll: true })"
        )
        wait_for_clarity(".lake-posts > li.post-row")
        card_focus = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert card_focus["blur"] == 0 and card_focus["opacity"] == 1, (
            f"键盘聚焦未恢复清晰：{card_focus}"
        )

        d_page.evaluate("() => document.activeElement?.blur()")
        d_page.wait_for_timeout(160)

        # Text selection recovery
        d_page.evaluate("""() => {
            const h = document.querySelector('.lake-posts > li.post-row h2');
            const range = document.createRange();
            range.selectNodeContents(h);
            const sel = window.getSelection();
            sel.removeAllRanges();
            sel.addRange(range);
        }""")
        wait_for_clarity(".lake-posts > li.post-row")
        card_sel = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert card_sel["blur"] == 0 and card_sel["opacity"] == 1, f"选中文字未恢复清晰：{card_sel}"
        d_page.evaluate("() => window.getSelection()?.removeAllRanges()")
        d_page.wait_for_timeout(160)

        # Active interaction (pointerdown) recovery
        d_page.evaluate("""() => {
            const card = document.querySelector('.lake-posts > li.post-row');
            card.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, pointerType: 'touch' }));
        }""")
        wait_for_clarity(".lake-posts > li.post-row")
        card_engaged = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert card_engaged["blur"] == 0 and card_engaged["opacity"] == 1, (
            f"主动交互未恢复清晰：{card_engaged}"
        )
        d_page.evaluate(
            "() => document.body.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, pointerType: 'touch' }))"
        )
        d_page.wait_for_timeout(160)

        # Secondary cards (intro / activity / tag-panel) at half strength in top 25%, sharp at bottom
        d_page.evaluate("""() => {
            const card = document.querySelector('.intro');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - 10;
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(160)
        intro_edge = d_page.evaluate(read_card_js, ".intro")
        assert 0.2 <= intro_edge["blur"] <= 0.61 and 0.87 <= intro_edge["opacity"] < 0.97, (
            f"个人介绍顶部减弱一半异常：{intro_edge}"
        )

        d_page.evaluate("""() => {
            const card = document.querySelector('.widgets .tag-panel');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - (window.innerHeight - 20);
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(240)
        tag_bottom = d_page.evaluate(read_card_js, ".widgets .tag-panel")
        assert (
            tag_bottom["blur"] == 0
            and tag_bottom["opacity"] == 1
            and tag_bottom["depthFilterVar"] == ""
            and tag_bottom["depthOpacityVar"] == ""
        ), f"侧栏标签位于底边时不应模糊或淡出：{tag_bottom}"

        # Toggle OFF & persistence across reload (ensure intro is blurred in top 25% before toggling off)
        d_page.evaluate("""() => {
            const card = document.querySelector('.intro');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - 10;
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(140)
        toggle.click()
        d_page.wait_for_timeout(260)
        assert d_page.evaluate("() => document.documentElement.dataset.depth") == "off"
        assert toggle.get_attribute("aria-pressed") == "false"
        assert d_page.evaluate("() => localStorage.getItem('blog-depth')") == "off"
        title_off = toggle.get_attribute("title") or ""
        assert "已关闭" in title_off or "开启" in title_off, f"关闭态标题不清晰：{title_off}"
        intro_off = d_page.evaluate(read_card_js, ".intro")
        assert intro_off["blur"] == 0 and intro_off["opacity"] == 1, (
            f"关闭景深后仍有模糊：{intro_off}"
        )

        d_page.reload(wait_until="load")
        wait_for_page_ready(d_page, deterministic=False)
        assert d_page.evaluate("() => document.documentElement.dataset.depth") == "off"
        assert d_page.locator("#depth-toggle").get_attribute("aria-pressed") == "false"

        # Toggle back ON and verify /lake/ + ClientRouter round-trip (/ -> article -> /)
        d_page.locator("#depth-toggle").click()
        d_page.wait_for_timeout(120)
        assert d_page.evaluate("() => localStorage.getItem('blog-depth')") == "on"

        d_page.goto(f"{base_url}/lake/", wait_until="load", timeout=20000)
        wait_for_page_ready(d_page, deterministic=False)
        assert (
            d_page.locator("#depth-toggle").count() == 1
            and d_page.locator("#depth-toggle").is_visible()
        )

        # ClientRouter navigation to article and back
        d_page.locator(".lake-posts h2 a").first.click()
        d_page.wait_for_function(
            "() => location.pathname.startsWith('/posts/') && location.pathname !== '/posts/'",
            timeout=10000,
        )
        d_page.locator("article.post").wait_for(state="visible", timeout=5000)
        d_page.wait_for_function(
            "() => !document.documentElement.hasAttribute('data-transition')", timeout=5000
        )
        assert d_page.locator("#depth-toggle").count() == 0, "文章页不应出现景深按钮"

        d_page.go_back()
        d_page.wait_for_url(f"{base_url}/lake/", timeout=5000)
        d_page.locator("body.lake-home #depth-toggle").wait_for(state="visible", timeout=5000)
        d_page.wait_for_function(
            "() => !document.documentElement.hasAttribute('data-transition')", timeout=5000
        )
        assert d_page.locator("#depth-toggle").count() == 1
        assert d_page.locator("#depth-toggle").get_attribute("aria-pressed") == "true"
        d_page.evaluate("""() => {
            const card = document.querySelector('.lake-posts > li.post-row');
            const r = card.getBoundingClientRect();
            const targetY = window.scrollY + r.top + r.height / 2 - 40;
            window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
        }""")
        d_page.wait_for_timeout(160)
        back_edge = d_page.evaluate(read_card_js, ".lake-posts > li.post-row")
        assert 0.4 <= back_edge["blur"] <= 1.21, f"往返返回首页后景深未重新生效：{back_edge}"

        # Non-home pages must not render #depth-toggle
        for non_home in ("/tags/", "/projects/"):
            d_page.goto(f"{base_url}{non_home}", wait_until="load", timeout=20000)
            wait_for_page_ready(d_page, deterministic=False)
            assert d_page.locator("#depth-toggle").count() == 0, f"{non_home} 不应出现景深按钮"

        # Mobile half-strength at top edge, sharp at bottom edge & toggle
        dm_ctx = session.new_context(mobile, deterministic=False)
        try:
            dm_page = dm_ctx.new_page()
            dm_page.goto(f"{base_url}/", wait_until="load", timeout=20000)
            wait_for_page_ready(dm_page, deterministic=False)
            assert dm_page.locator("#depth-toggle").is_visible(), "移动端缺少可见的景深按钮"
            dm_page.evaluate("""() => {
                const card = document.querySelector('.lake-posts > li.post-row');
                const r = card.getBoundingClientRect();
                const targetY = window.scrollY + r.top + r.height / 2 - 20;
                window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
            }""")
            dm_page.wait_for_timeout(160)
            mob_edge = dm_page.evaluate(read_card_js, ".lake-posts > li.post-row")
            assert 0.2 <= mob_edge["blur"] <= 0.61 and 0.87 <= mob_edge["opacity"] < 0.97, (
                f"移动端顶部景深未减弱一半：{mob_edge}"
            )
            dm_page.evaluate("""() => {
                const card = document.querySelector('.lake-posts > li.post-row');
                const r = card.getBoundingClientRect();
                const targetY = window.scrollY + r.top + r.height / 2 - (window.innerHeight - 40);
                window.scrollTo({ top: Math.max(0, targetY), behavior: 'instant' });
            }""")
            dm_page.wait_for_timeout(160)
            mob_bottom = dm_page.evaluate(read_card_js, ".lake-posts > li.post-row")
            assert (
                mob_bottom["blur"] == 0
                and mob_bottom["opacity"] == 1
                and mob_bottom["depthFilterVar"] == ""
                and mob_bottom["depthOpacityVar"] == ""
            ), f"移动端底边卡片未保持完全清晰：{mob_bottom}"
            dm_page.locator("#depth-toggle").tap()
            dm_page.wait_for_timeout(150)
            assert dm_page.locator("#depth-toggle").get_attribute("aria-pressed") == "false"
        finally:
            dm_ctx.close()

        # Reduced motion defaults OFF, manual toggle still works
        drm_ctx = session.new_context(desktop, deterministic=False, reduced_motion="reduce")
        try:
            drm_page = drm_ctx.new_page()
            drm_page.goto(f"{base_url}/", wait_until="load", timeout=20000)
            wait_for_page_ready(drm_page, deterministic=False)
            assert drm_page.evaluate("() => document.documentElement.dataset.depth") == "off", (
                "减少动态效果下未默认关闭"
            )
            assert drm_page.locator("#depth-toggle").get_attribute("aria-pressed") == "false"
            drm_page.locator("#depth-toggle").click()
            drm_page.wait_for_timeout(100)
            assert drm_page.evaluate("() => document.documentElement.dataset.depth") == "on"
            assert drm_page.locator("#depth-toggle").get_attribute("aria-pressed") == "true"
        finally:
            drm_ctx.close()

        # Storage unavailable fault tolerance
        ds_ctx = session.new_context(desktop, deterministic=False)
        try:
            ds_ctx.add_init_script("""() => {
                Object.defineProperty(window, 'localStorage', {
                    get() { throw new DOMException('Blocked', 'SecurityError'); },
                    configurable: true,
                });
            }""")
            ds_page = ds_ctx.new_page()
            page_errors: list[str] = []
            ds_page.on("pageerror", lambda err: page_errors.append(str(err)))
            ds_page.goto(f"{base_url}/", wait_until="load", timeout=20000)
            wait_for_page_ready(ds_page, deterministic=False)
            assert ds_page.evaluate("() => document.documentElement.dataset.depth") == "on"
            ds_page.locator("#depth-toggle").click()
            ds_page.wait_for_timeout(100)
            assert ds_page.evaluate("() => document.documentElement.dataset.depth") == "off"
            assert not page_errors, f"存储不可用时抛出页面异常：{page_errors}"
        finally:
            ds_ctx.close()

        depth_details = {
            "center": center_state,
            "below_threshold": below_threshold_state,
            "top_mid": top_mid_state,
            "top_edge": edge_state,
            "reverse_clear": reverse_clear_state,
            "project_entering": proj_entering,
            "project_bottom": proj_bottom,
            "intro_top": intro_edge,
            "tag_bottom": tag_bottom,
            "mobile_top": mob_edge,
            "mobile_bottom": mob_bottom,
        }
        depth_ok = True
    except Exception as exc:  # noqa: BLE001
        tb = exc.__traceback__
        while tb and tb.tb_next:
            tb = tb.tb_next
        lineno = tb.tb_lineno if tb else "?"
        depth_error = f"{type(exc).__name__}@L{lineno}: {exc}"
    finally:
        d_ctx.close()

    checks.append(
        {
            "name": "core:depth_mode",
            "status": "passed" if depth_ok else "failed",
            **depth_details,
        }
    )
    if not depth_ok:
        errors.append(
            {
                "check": "core:depth_mode",
                "message": f"首页景深模式验证失败：{depth_error}",
            }
        )

    return checks, errors, artifacts


def _run_soup_suite(
    session: BrowserSession,
    base_url: str,
    out_dir: Path,
    *,
    required: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []

    ctx = session.new_context(VIEWPORT_PRESETS["desktop"], deterministic=False)
    try:
        page = ctx.new_page()
        page.goto(f"{base_url}/projects/hills/", wait_until="load", timeout=20000)
        wait_for_page_ready(page, deterministic=False)

        pot = page.locator(".soup-pot").first
        btn = pot.locator("button")
        if pot.count() == 0 or btn.count() == 0:
            if required:
                checks.append(
                    {
                        "name": "soup:presence",
                        "status": "failed",
                        "missing_kind": "required_missing",
                        "reason": "页面未包含煮锅组件 .soup-pot",
                    }
                )
                errors.append(
                    {
                        "check": "soup:presence",
                        "message": "任务要求缺失：目标页面未包含煮锅组件 `.soup-pot`。",
                    }
                )
            else:
                checks.append(
                    {
                        "name": "soup:presence",
                        "status": "skipped",
                        "missing_kind": "expected_missing",
                        "reason": "当前页面未包含煮锅组件",
                    }
                )
            return checks, errors, artifacts

        # 1. Start serving
        initial_label = (btn.text_content() or "").strip()
        btn.click()
        page.wait_for_timeout(200)
        serving_state = pot.get_attribute("data-state")
        serving_label = (btn.text_content() or "").strip()
        serve_ok = serving_state == "serving" and serving_label == "暂停"
        checks.append(
            {
                "name": "soup:serve",
                "status": "passed" if serve_ok else "failed",
                "initial_label": initial_label,
                "state": serving_state,
                "label": serving_label,
            }
        )
        if not serve_ok:
            shot = _save_failure_shot(page, out_dir, "soup-serve")
            artifacts.append({"type": "failure_screenshot", "check": "soup:serve", "path": shot})
            errors.append(
                {
                    "check": "soup:serve",
                    "message": f"煮锅盛汤状态异常（state={serving_state}, label={serving_label}）",
                    "screenshot": shot,
                }
            )
            return checks, errors, artifacts

        # 2. Pause & resume
        btn.click()
        page.wait_for_timeout(150)
        paused_state = pot.get_attribute("data-state")
        paused_label = (btn.text_content() or "").strip()
        btn.click()
        page.wait_for_timeout(150)
        resumed_state = pot.get_attribute("data-state")
        pause_ok = (
            paused_state == "paused" and paused_label == "继续盛汤" and resumed_state == "serving"
        )
        checks.append(
            {
                "name": "soup:pause_and_resume",
                "status": "passed" if pause_ok else "failed",
                "paused_state": paused_state,
                "resumed_state": resumed_state,
            }
        )
        if not pause_ok:
            errors.append(
                {
                    "check": "soup:pause_and_resume",
                    "message": f"煮锅暂停/继续失败（paused={paused_state}, resumed={resumed_state}）",
                }
            )

        # 3. Wait for real animation flow to reach ready (~7.7s from frame 152 -> 383 at 30fps)
        reached_ready = False
        try:
            page.wait_for_function(
                "() => document.querySelector('.soup-pot')?.dataset.state === 'ready'",
                timeout=15000,
            )
            reached_ready = True
        except Exception:  # noqa: BLE001
            reached_ready = False

        ready_label = (btn.text_content() or "").strip()
        if not reached_ready:
            shot = _save_failure_shot(page, out_dir, "soup-ready")
            artifacts.append(
                {"type": "failure_screenshot", "check": "soup:taste_and_recover", "path": shot}
            )
            checks.append(
                {
                    "name": "soup:taste_and_recover",
                    "status": "failed",
                    "state": pot.get_attribute("data-state"),
                    "reason": "等待盛汤完成进入 ready 状态超时",
                }
            )
            errors.append(
                {
                    "check": "soup:taste_and_recover",
                    "message": f"煮锅在 15s 内未进入 ready 状态（当前：{pot.get_attribute('data-state')}）",
                    "screenshot": shot,
                }
            )
            return checks, errors, artifacts

        # 4. Taste (ready -> done) and recover (done -> serving)
        btn.click()
        page.wait_for_timeout(150)
        done_state = pot.get_attribute("data-state")
        done_label = (btn.text_content() or "").strip()
        done_note = (pot.locator('[role="status"]').text_content() or "").strip()

        btn.click()
        page.wait_for_timeout(200)
        recovered_state = pot.get_attribute("data-state")

        taste_ok = (
            ready_label == "尝一口"
            and done_state == "done"
            and done_label == "再来一碗"
            and recovered_state == "serving"
        )
        checks.append(
            {
                "name": "soup:taste_and_recover",
                "status": "passed" if taste_ok else "failed",
                "ready_label": ready_label,
                "done_state": done_state,
                "done_label": done_label,
                "done_note": done_note,
                "recovered_state": recovered_state,
            }
        )
        if not taste_ok:
            shot = _save_failure_shot(page, out_dir, "soup-taste")
            artifacts.append(
                {"type": "failure_screenshot", "check": "soup:taste_and_recover", "path": shot}
            )
            errors.append(
                {
                    "check": "soup:taste_and_recover",
                    "message": f"煮锅品尝或状态恢复失败（ready={ready_label}, done={done_state}/{done_label}, recover={recovered_state}）",
                    "screenshot": shot,
                }
            )
    finally:
        ctx.close()

    return checks, errors, artifacts


def _run_music_suite(
    session: BrowserSession,
    base_url: str,
    out_dir: Path,
    *,
    required: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []

    ctx = session.new_context(
        VIEWPORT_PRESETS["desktop"],
        deterministic=False,
        inject_audio_spy=True,
    )
    try:
        page = ctx.new_page()
        page.goto(f"{base_url}/", wait_until="load", timeout=20000)
        wait_for_page_ready(page, deterministic=False)

        radio = page.locator(".radio")
        if radio.count() == 0:
            if required:
                checks.append(
                    {
                        "name": "music:presence",
                        "status": "failed",
                        "missing_kind": "required_missing",
                        "reason": "页面未包含音乐播放器 .radio",
                    }
                )
                errors.append(
                    {
                        "check": "music:presence",
                        "message": "任务要求缺失：目标页面未包含音乐播放器 `.radio`。",
                    }
                )
            else:
                checks.append(
                    {
                        "name": "music:presence",
                        "status": "skipped",
                        "missing_kind": "expected_missing",
                        "reason": "当前页面未包含音乐播放器",
                    }
                )
            return checks, errors, artifacts

        def audio_state() -> dict[str, Any]:
            return page.evaluate(
                """() => {
                    const list = window.__blogTestAudios || [];
                    const a = list[0];
                    return {
                        count: list.length,
                        paused: a ? a.paused : true,
                        currentTime: a ? a.currentTime : 0,
                        duration: a && Number.isFinite(a.duration) ? a.duration : null,
                        src: a ? a.src : '',
                        playingClass: document.querySelector('.radio')?.classList.contains('playing') || false,
                        title: document.querySelector('.deck .song-title')?.textContent?.trim() || '',
                        songIndex: document.querySelector('.radio')?.dataset.song || '',
                    };
                }"""
            )

        # 1. Play & progress advancing
        page.locator('.deck [data-action="play"]').click()
        try:
            page.wait_for_function(
                "() => window.__blogTestAudios?.[0] && !window.__blogTestAudios[0].paused && window.__blogTestAudios[0].currentTime > 0.1",
                timeout=12000,
            )
        except Exception:  # noqa: BLE001
            pass
        s1 = audio_state()
        page.wait_for_timeout(600)
        s2 = audio_state()
        play_ok = (
            s1["count"] == 1
            and not s1["paused"]
            and s1["playingClass"]
            and s2["currentTime"] > s1["currentTime"]
        )
        checks.append(
            {
                "name": "music:play_and_advance",
                "status": "passed" if play_ok else "failed",
                "t1": round(s1["currentTime"], 3),
                "t2": round(s2["currentTime"], 3),
                "title": s2["title"],
            }
        )
        if not play_ok:
            shot = _save_failure_shot(page, out_dir, "music-play")
            artifacts.append(
                {"type": "failure_screenshot", "check": "music:play_and_advance", "path": shot}
            )
            errors.append(
                {
                    "check": "music:play_and_advance",
                    "message": f"播放器播放或进度未推进（s1={s1}, s2={s2}）",
                    "screenshot": shot,
                }
            )
            return checks, errors, artifacts

        # 2. Pause
        page.locator('.deck [data-action="play"]').click()
        page.wait_for_timeout(200)
        s_paused = audio_state()
        pause_ok = s_paused["paused"] and not s_paused["playingClass"]
        checks.append(
            {
                "name": "music:pause",
                "status": "passed" if pause_ok else "failed",
                "paused": s_paused["paused"],
            }
        )
        if not pause_ok:
            errors.append({"check": "music:pause", "message": "点击暂停后音频未停止。"})

        # 3. Seek via slider
        page.locator('.deck [data-action="play"]').click()
        page.wait_for_timeout(250)
        page.evaluate(
            """() => {
                const slider = document.querySelector('.deck input[type="range"]');
                slider.value = '10';
                slider.dispatchEvent(new Event('input', { bubbles: true }));
            }"""
        )
        page.wait_for_timeout(250)
        s_seek = audio_state()
        seek_ok = s_seek["currentTime"] >= 9.0
        checks.append(
            {
                "name": "music:seek",
                "status": "passed" if seek_ok else "failed",
                "time_after_seek": round(s_seek["currentTime"], 2),
            }
        )
        if not seek_ok:
            errors.append(
                {
                    "check": "music:seek",
                    "message": f"拖动进度条到 10s 后实际进度异常（currentTime={s_seek['currentTime']}）",
                }
            )

        # 4. Playlist drawer, lyric highlight & jump
        page.locator('.deck [data-action="list"]').click()
        page.wait_for_timeout(200)
        drawer_open = page.evaluate(
            "() => document.querySelector('#songs')?.matches(':popover-open') || false"
        )
        playlist_count = page.locator("#songs .playlist button").count()
        lyrics_count = page.locator("#songs .lyrics button").count()
        active_lyric_before = page.evaluate(
            "() => document.querySelector('#songs .lyrics [aria-current=\"true\"]')?.textContent?.trim() || ''"
        )
        active_idx_before = page.evaluate(
            "() => [...document.querySelectorAll('#songs .lyrics button')].findIndex(b => b.getAttribute('aria-current') === 'true')"
        )
        t_before_jump = audio_state()["currentTime"]
        jump_idx = min(lyrics_count - 1, max(1, lyrics_count // 2))
        if jump_idx == active_idx_before and lyrics_count > 1:
            jump_idx = 0 if jump_idx > 0 else 1
        if lyrics_count == 1:
            # A single title line (instrumental tracks) still seeks back to its start when clicked.
            jump_idx = 0
        if lyrics_count >= 1:
            page.locator("#songs .lyrics button").nth(jump_idx).click()
            page.wait_for_timeout(350)
        s_jump = audio_state()
        active_lyric_after = page.evaluate(
            "() => document.querySelector('#songs .lyrics [aria-current=\"true\"]')?.textContent?.trim() || ''"
        )
        expected_lyric = (
            (page.locator("#songs .lyrics button").nth(jump_idx).text_content() or "").strip()
            if lyrics_count > 0
            else ""
        )

        page.locator('#songs [data-action="close"]').click()
        page.wait_for_timeout(150)
        drawer_closed = page.evaluate(
            "() => !(document.querySelector('#songs')?.matches(':popover-open') || false)"
        )

        time_changed = abs(s_jump["currentTime"] - t_before_jump) > 0.5
        drawer_ok = (
            drawer_open
            and drawer_closed
            and playlist_count >= 1
            and lyrics_count >= 1
            and bool(active_lyric_before)
            and active_lyric_after == expected_lyric
            and time_changed
        )
        checks.append(
            {
                "name": "music:drawer_and_lyrics",
                "status": "passed" if drawer_ok else "failed",
                "drawer_open": drawer_open,
                "drawer_closed": drawer_closed,
                "playlist_count": playlist_count,
                "lyrics_count": lyrics_count,
                "active_before": active_lyric_before,
                "active_after": active_lyric_after,
                "time_before_jump": round(t_before_jump, 2),
                "time_after_lyric_jump": round(s_jump["currentTime"], 2),
            }
        )
        if not drawer_ok:
            shot = _save_failure_shot(page, out_dir, "music-drawer")
            artifacts.append(
                {"type": "failure_screenshot", "check": "music:drawer_and_lyrics", "path": shot}
            )
            errors.append(
                {
                    "check": "music:drawer_and_lyrics",
                    "message": (
                        f"歌单抽屉或歌词高亮/跳转异常（open={drawer_open}, close={drawer_closed}, "
                        f"lyric={active_lyric_after}/{expected_lyric}, t={t_before_jump:.2f}->{s_jump['currentTime']:.2f}）"
                    ),
                    "screenshot": shot,
                }
            )

        # 5. Track switching. With several lake tracks, next/previous must change and restore the
        # title. With one track the controls are hidden and the track loops when it ends.
        page.locator('.deck [data-action="list"]').click()
        title_before = audio_state()["title"]
        next_button = page.locator('#songs [data-action="next"]')
        if next_button.is_visible():
            next_button.click()
            page.wait_for_timeout(500)
            s_next = audio_state()
            page.locator('#songs [data-action="previous"]').click()
            page.wait_for_timeout(500)
            s_prev = audio_state()
            switch_ok = (
                s_next["title"] != title_before
                and s_prev["title"] == title_before
                and not s_prev["paused"]
            )
            switch_detail = {"next": s_next["title"], "back": s_prev["title"]}
        else:
            page.evaluate(
                "() => { const a = window.__blogTestAudios[0];"
                " a.currentTime = Math.max(0, a.duration - 0.4); }"
            )
            page.wait_for_function(
                "() => { const a = window.__blogTestAudios[0];"
                " return a.currentTime < 3 && !a.paused; }",
                timeout=8000,
            )
            s_loop = audio_state()
            switch_ok = s_loop["title"] == title_before and not s_loop["paused"]
            switch_detail = {"looped": s_loop["title"], "paused": s_loop["paused"]}
        page.locator('#songs [data-action="close"]').click()
        checks.append(
            {
                "name": "music:track_switch",
                "status": "passed" if switch_ok else "failed",
                "initial": title_before,
                **switch_detail,
            }
        )
        if not switch_ok:
            errors.append(
                {
                    "check": "music:track_switch",
                    "message": f"湖畔歌单切歌或单曲循环失败：{switch_detail}",
                }
            )

        # 6. Cross-page persistent playback: home -> article -> home
        page.evaluate("() => { window.__blogTestAudioEvents.length = 0; }")
        s_home_before = audio_state()
        article_link = page.locator('a[href^="/posts/"]:not([href="/posts/"]):visible').first
        if article_link.count() == 0:
            checks.append(
                {
                    "name": "music:cross_page_persistence",
                    "status": "skipped",
                    "missing_kind": "expected_missing",
                    "reason": "首页未找到可跳转的文章链接",
                }
            )
        else:
            article_link.click()
            page.wait_for_function(
                "() => location.pathname.startsWith('/posts/') && location.pathname !== '/posts/'",
                timeout=10000,
            )
            page.wait_for_timeout(700)
            s_article = audio_state()
            floating_deck_visible = page.locator(".floating-player .deck").is_visible()

            back_link = page.locator(".back-link")
            if back_link.count() > 0:
                back_link.click()
            else:
                page.locator('#navigation a[href="/"]').click()
            page.wait_for_function("() => location.pathname === '/'", timeout=10000)
            page.wait_for_timeout(700)
            s_home_after = audio_state()

            persist_ok = (
                s_article["count"] == 1
                and s_home_after["count"] == 1
                and not s_article["paused"]
                and not s_home_after["paused"]
                and s_article["currentTime"] > s_home_before["currentTime"]
                and s_home_after["currentTime"] > s_article["currentTime"]
            )
            checks.append(
                {
                    "name": "music:cross_page_persistence",
                    "status": "passed" if persist_ok else "failed",
                    "audio_instances": s_home_after["count"],
                    "t_home_before": round(s_home_before["currentTime"], 3),
                    "t_article": round(s_article["currentTime"], 3),
                    "t_home_after": round(s_home_after["currentTime"], 3),
                    "floating_deck_visible": floating_deck_visible,
                }
            )
            if not persist_ok:
                shot = _save_failure_shot(page, out_dir, "music-persist")
                artifacts.append(
                    {
                        "type": "failure_screenshot",
                        "check": "music:cross_page_persistence",
                        "path": shot,
                    }
                )
                errors.append(
                    {
                        "check": "music:cross_page_persistence",
                        "message": (
                            f"跨页连续播放失败（instances={s_home_after['count']}, "
                            f"t0={s_home_before['currentTime']:.2f}, t1={s_article['currentTime']:.2f}, t2={s_home_after['currentTime']:.2f}）"
                        ),
                        "screenshot": shot,
                    }
                )
    finally:
        ctx.close()

    return checks, errors, artifacts


def run_ui_tests(
    repo_root: Path,
    *,
    suite: str = "all",
    base_url: str = DEFAULT_UI_BASE_URL,
    pages: list[str] | None = None,
    viewports: list[str] | None = None,
    slug: str | None = None,
    output_dir: Path | None = None,
) -> CommandResult:
    """Run automated browser interaction and responsive verification suites."""
    suite_norm = suite.strip().lower()
    if suite_norm not in VALID_SUITES:
        return CommandResult(
            ok=False,
            summary=f"无效测试套件 `{suite}`；可选：{', '.join(VALID_SUITES)}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": f"未知套件：{suite}"}],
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
        out_dir = create_report_dir(repo_root, f"ui-test-{suite_norm}")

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
            if suite_norm in {"all", "core"}:
                c, e, a = _run_core_suite(session, repo_root, normalized_base, out_dir, slug=slug)
                checks.extend(c)
                errors.extend(e)
                artifacts.extend(a)
            if suite_norm in {"all", "responsive"}:
                c, e, a = _run_responsive_suite(
                    session,
                    repo_root,
                    normalized_base,
                    out_dir,
                    explicit_pages=pages,
                    explicit_viewports=viewports,
                    slug=slug,
                )
                checks.extend(c)
                errors.extend(e)
                artifacts.extend(a)
            if suite_norm in {"all", "music"}:
                c, e, a = _run_music_suite(
                    session,
                    normalized_base,
                    out_dir,
                    required=(suite_norm == "music" or suite_norm == "all"),
                )
                checks.extend(c)
                errors.extend(e)
                artifacts.extend(a)
            if suite_norm in {"all", "soup"}:
                c, e, a = _run_soup_suite(
                    session,
                    normalized_base,
                    out_dir,
                    required=(suite_norm == "soup" or suite_norm == "all"),
                )
                checks.extend(c)
                errors.extend(e)
                artifacts.extend(a)
    except (BrowserPrereqError, ValueError) as exc:
        if isinstance(exc, BrowserPrereqError):
            return CommandResult(
                ok=False,
                summary=exc.message,
                exit_code=EXIT_USAGE_OR_PREREQ,
                checks=[{"name": exc.check, "status": "failed"}],
                errors=[{"check": exc.check, "message": exc.message, "next_step": exc.next_step}],
            )
        return CommandResult(
            ok=False,
            summary=f"参数错误：{exc}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": str(exc)}],
        )

    passed = sum(1 for c in checks if c.get("status") == "passed")
    failed = sum(1 for c in checks if c.get("status") == "failed")
    skipped = sum(1 for c in checks if c.get("status") == "skipped")

    report_path = out_dir / "report.json"
    report_payload = {
        "created_at": now_iso(),
        "suite": suite_norm,
        "base_url": normalized_base,
        "browser": browser_info,
        "counts": {"passed": passed, "failed": failed, "skipped": skipped, "total": len(checks)},
        "checks": checks,
        "errors": errors,
        "artifacts": artifacts,
    }
    report_path.write_text(
        json.dumps(report_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    artifacts.insert(0, {"type": "report", "path": str(report_path)})

    ok = len(errors) == 0 and failed == 0
    summary = (
        f"UI 测试[{suite_norm}]通过：{passed} 项通过，{skipped} 项跳过（目标 {normalized_base}）"
        if ok
        else f"UI 测试[{suite_norm}]失败：{failed} 项失败，{passed} 项通过，{skipped} 项跳过（目标 {normalized_base}）"
    )
    return CommandResult(
        ok=ok,
        summary=summary,
        exit_code=EXIT_OK if ok else EXIT_FAIL,
        checks=checks,
        artifacts=artifacts,
        errors=errors,
        data={
            "suite": suite_norm,
            "base_url": normalized_base,
            "browser": browser_info,
            "counts": {
                "passed": passed,
                "failed": failed,
                "skipped": skipped,
                "total": len(checks),
            },
            "report_path": str(report_path),
        },
    )


def format_ui_test_text(result: CommandResult, *, verbose: bool = False) -> str:
    lines = [result.summary]
    report_path = result.data.get("report_path") if result.data else None
    if report_path:
        lines.append(f"  报告：{report_path}")
    if verbose and result.checks:
        lines.append("  检查明细：")
        for chk in result.checks:
            status = chk.get("status", "unknown")
            name = chk.get("name", "check")
            reason = chk.get("reason") or chk.get("viewport") or ""
            suffix = f" ({reason})" if reason else ""
            lines.append(f"    - [{status}] {name}{suffix}")
    if result.errors:
        lines.append("  失败详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("screenshot"):
                lines.append(f"      截图：{err['screenshot']}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")
    return "\n".join(lines)

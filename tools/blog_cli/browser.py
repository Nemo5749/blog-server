"""Shared lazy-loaded Playwright browser helpers, viewports, and deterministic context."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_UI_BASE_URL = "http://127.0.0.1:8080"
VALID_THEMES = ("light", "dark")

_CUSTOM_VIEWPORT_RE = re.compile(r"^(\d{3,4})x(\d{3,4})$", re.IGNORECASE)


class BrowserPrereqError(RuntimeError):
    """Raised when Playwright, Chromium, or the target preview URL is unavailable."""

    def __init__(self, check: str, message: str, next_step: str) -> None:
        super().__init__(message)
        self.check = check
        self.message = message
        self.next_step = next_step


@dataclass(frozen=True)
class ViewportPreset:
    name: str
    label: str
    width: int
    height: int
    is_mobile: bool = False
    has_touch: bool = False
    device_scale_factor: float = 1.0


VIEWPORT_PRESETS: dict[str, ViewportPreset] = {
    "small-mobile": ViewportPreset("small-mobile", "小屏手机", 320, 640, True, True, 2.0),
    "mobile": ViewportPreset("mobile", "标准手机", 390, 844, True, True, 2.0),
    "tablet": ViewportPreset("tablet", "平板", 820, 1180, True, True, 2.0),
    "laptop": ViewportPreset("laptop", "笔记本", 1366, 768, False, False, 1.0),
    "desktop": ViewportPreset("desktop", "桌面", 1440, 960, False, False, 1.0),
    "fhd": ViewportPreset("fhd", "全高清", 1920, 1080, False, False, 1.0),
    "wide": ViewportPreset("wide", "大屏", 2560, 1440, False, False, 1.0),
}

VIEWPORT_ALIASES: dict[str, str] = {
    "phone": "mobile",
    "small-phone": "small-mobile",
}

ALL_VIEWPORT_ORDER: tuple[str, ...] = (
    "small-mobile",
    "mobile",
    "tablet",
    "laptop",
    "desktop",
    "fhd",
    "wide",
)

DETERMINISTIC_INIT_SCRIPT = """
(() => {
    Math.random = () => 0;
    const FIXED_MS = Date.parse('2026-12-13T12:00:00.000Z');
    const OrigDate = Date;
    class FixedDate extends OrigDate {
        constructor(...args) {
            if (args.length === 0) super(FIXED_MS);
            else super(...args);
        }
        static now() {
            return FIXED_MS;
        }
    }
    Object.defineProperty(window, 'Date', { value: FixedDate, configurable: true, writable: true });
})();
"""

DETERMINISTIC_CSS = """
*, *::before, *::after {
    animation-delay: 0s !important;
    animation-duration: 0s !important;
    animation-iteration-count: 1 !important;
    transition-delay: 0s !important;
    transition-duration: 0s !important;
    scroll-behavior: auto !important;
    caret-color: transparent !important;
}
"""

AUDIO_SPY_INIT_SCRIPT = """
(() => {
    window.__blogTestAudios = [];
    window.__blogTestAudioEvents = [];
    const OrigAudio = window.Audio;
    window.Audio = function(...args) {
        const audio = new OrigAudio(...args);
        window.__blogTestAudios.push(audio);
        for (const ev of ['play', 'playing', 'pause', 'waiting', 'error', 'ended']) {
            audio.addEventListener(ev, () => window.__blogTestAudioEvents.push(ev));
        }
        return audio;
    };
    window.Audio.prototype = OrigAudio.prototype;
})();
"""


def parse_viewport(spec: str) -> ViewportPreset:
    key = spec.strip().lower()
    key = VIEWPORT_ALIASES.get(key, key)
    if key in VIEWPORT_PRESETS:
        return VIEWPORT_PRESETS[key]
    match = _CUSTOM_VIEWPORT_RE.match(key)
    if match:
        width = int(match.group(1))
        height = int(match.group(2))
        if width < 240 or height < 240:
            raise ValueError(f"视口尺寸过小：{spec}")
        is_mobile = width <= 820
        return ViewportPreset(
            name=f"{width}x{height}",
            label=f"自定义 {width}×{height}",
            width=width,
            height=height,
            is_mobile=is_mobile,
            has_touch=is_mobile,
            device_scale_factor=2.0 if is_mobile else 1.0,
        )
    valid = ", ".join(ALL_VIEWPORT_ORDER)
    raise ValueError(f"无效视口 `{spec}`；支持预设：{valid} 或 WxH（如 1280x800）")


def discover_first_post_slug(repo_root: Path) -> str | None:
    posts_dir = repo_root / "src" / "content" / "posts"
    if not posts_dir.is_dir():
        return None
    slugs = sorted(
        entry.name
        for entry in posts_dir.iterdir()
        if entry.is_dir() and (entry / "index.md").is_file()
    )
    if "first-post" in slugs:
        return "first-post"
    return slugs[0] if slugs else None


def resolve_page_target(
    repo_root: Path,
    target: str,
    *,
    slug: str | None = None,
) -> tuple[str, str]:
    """Resolve a page alias or path to (safe_name, url_path)."""
    raw = target.strip()
    lower = raw.lower()
    if lower == "home":
        return "home", "/"
    if lower == "lake":
        return "lake", "/lake/"
    if lower == "posts":
        return "posts", "/posts/"
    if lower == "tags":
        return "tags", "/tags/"
    if lower == "about":
        return "about", "/about/"
    if lower == "article":
        chosen = slug or discover_first_post_slug(repo_root)
        if not chosen:
            raise BrowserPrereqError(
                "article_target",
                "未在 src/content/posts/ 中找到可用文章，且未提供 --slug。",
                "请先确认文章存在，或通过 `--slug <slug>` 指定文章。",
            )
        return f"article-{chosen}", f"/posts/{urllib.parse.quote(chosen)}/"
    if raw.startswith("/"):
        safe = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw.strip("/")).strip("-") or "root"
        return safe, raw
    raise ValueError(
        f"不支持的页面目标 `{target}`；可使用 home、lake、article、posts、tags、about 或以 `/` 开头的路径。"
    )


def ensure_base_url_reachable(base_url: str, *, timeout: float = 6.0) -> str:
    """Verify the local preview server responds before launching Chromium."""
    normalized = base_url.rstrip("/")
    parsed = urllib.parse.urlparse(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise BrowserPrereqError(
            "base_url",
            f"无效的 --base-url：`{base_url}`",
            "请提供合法的 HTTP/HTTPS 地址，例如 `http://127.0.0.1:8080`。",
        )

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(f"{normalized}/", headers={"User-Agent": "team-blog-cli/0.1"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            if status >= 500:
                raise BrowserPrereqError(
                    "preview_reachable",
                    f"目标预览服务返回 HTTP {status}：{normalized}/",
                    "请检查目标预览服务日志，或运行 `./scripts/blog preview` 重启主站预览。",
                )
    except urllib.error.HTTPError as exc:
        if exc.code >= 500:
            raise BrowserPrereqError(
                "preview_reachable",
                f"目标预览服务返回 HTTP {exc.code}：{normalized}/",
                "请检查目标预览服务状态后重试。",
            ) from exc
    except BrowserPrereqError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise BrowserPrereqError(
            "preview_reachable",
            f"无法连接到预览地址 {normalized}/：{exc}",
            "请先执行 `./scripts/blog preview` 启动本机预览，或通过 `--base-url` 指定已运行的预览地址。",
        ) from exc
    return normalized


def url_path_exists(base_url: str, path: str, *, timeout: float = 4.0) -> bool:
    encoded_path = urllib.parse.quote(urllib.parse.unquote(path), safe="/:@!$&'()*+,;=-._~")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}{encoded_path}",
        headers={"User-Agent": "team-blog-cli/0.1"},
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            return status == 200
    except Exception:  # noqa: BLE001
        return False


class BrowserSession(AbstractContextManager["BrowserSession"]):
    """Lazy-loaded headless Chromium session isolated from any real user profile."""

    def __init__(self, *, headless: bool = True) -> None:
        self._headless = headless
        self._pw_cm: Any = None
        self._playwright: Any = None
        self.browser: Any = None
        self.browser_name: str = "chromium"
        self.browser_version: str = "unknown"

    def __enter__(self) -> BrowserSession:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise BrowserPrereqError(
                "playwright",
                "未安装 Python Playwright 依赖组（ui）。",
                "请先执行 `uv sync --locked --group ui && uv run --locked --no-sync playwright install chromium`。",
            ) from exc

        self._pw_cm = sync_playwright()
        self._playwright = self._pw_cm.__enter__()
        try:
            self.browser = self._playwright.chromium.launch(
                headless=self._headless,
                args=[
                    "--autoplay-policy=no-user-gesture-required",
                    "--disable-background-timer-throttling",
                ],
            )
            self.browser_name = self.browser.browser_type.name
            self.browser_version = self.browser.version
        except Exception as exc:  # noqa: BLE001
            self._pw_cm.__exit__(None, None, None)
            self._pw_cm = None
            self._playwright = None
            raise BrowserPrereqError(
                "chromium",
                f"启动 Playwright Chromium 失败：{exc}",
                "请先执行 `uv run --locked --no-sync playwright install chromium` 安装浏览器内核后重试。",
            ) from exc
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self.browser is not None:
            try:
                self.browser.close()
            finally:
                self.browser = None
        if self._pw_cm is not None:
            try:
                self._pw_cm.__exit__(exc_type, exc, tb)
            finally:
                self._pw_cm = None
                self._playwright = None

    def new_context(
        self,
        viewport: ViewportPreset,
        *,
        theme: str | None = None,
        deterministic: bool = False,
        reduced_motion: str = "no-preference",
        inject_audio_spy: bool = False,
    ) -> Any:
        assert self.browser is not None
        context = self.browser.new_context(
            viewport={"width": viewport.width, "height": viewport.height},
            is_mobile=viewport.is_mobile,
            has_touch=viewport.has_touch,
            device_scale_factor=viewport.device_scale_factor,
            color_scheme=theme if theme in VALID_THEMES else "no-preference",
            reduced_motion=reduced_motion,
            locale="zh-CN",
            timezone_id="UTC" if deterministic else None,
        )
        if deterministic:
            context.add_init_script(DETERMINISTIC_INIT_SCRIPT)
        if theme in VALID_THEMES:
            context.add_init_script(
                f"try {{ localStorage.setItem('blog-theme', {theme!r}); }} catch {{}}"
            )
        if inject_audio_spy:
            context.add_init_script(AUDIO_SPY_INIT_SCRIPT)
        return context


def wait_for_page_ready(
    page: Any,
    *,
    deterministic: bool = False,
    timeout_ms: int = 10000,
) -> dict[str, Any]:
    """Wait for web fonts and visible images to finish loading; freeze CSS if deterministic."""
    if deterministic:
        try:
            page.add_style_tag(content=DETERMINISTIC_CSS)
        except Exception:  # noqa: BLE001
            pass

    fonts_ready = True
    try:
        page.evaluate(
            """async () => {
                if (document.fonts && document.fonts.ready) {
                    await Promise.race([
                        document.fonts.ready,
                        new Promise(resolve => setTimeout(resolve, 4000))
                    ]);
                }
            }"""
        )
    except Exception:  # noqa: BLE001
        fonts_ready = False

    image_info = page.evaluate(
        """async (timeoutMs) => {
            const imgs = [...document.querySelectorAll('img')].filter(img => {
                const style = getComputedStyle(img);
                if (style.display === 'none' || style.visibility === 'hidden') return false;
                const rect = img.getBoundingClientRect();
                return rect.width > 0 || rect.height > 0;
            });
            for (const img of imgs) {
                if (img.loading === 'lazy' && !img.complete) {
                    img.loading = 'eager';
                }
            }
            await Promise.all(imgs.map(img => {
                if (img.complete && img.naturalWidth > 0) return Promise.resolve();
                return new Promise(resolve => {
                    const timer = setTimeout(resolve, Math.min(timeoutMs, 5000));
                    const done = () => { clearTimeout(timer); resolve(); };
                    img.addEventListener('load', done, { once: true });
                    img.addEventListener('error', done, { once: true });
                });
            }));
            const broken = imgs
                .filter(img => !img.complete || img.naturalWidth === 0)
                .map(img => img.getAttribute('src') || '(no src)');
            return { checked: imgs.length, broken };
        }""",
        timeout_ms,
    )

    if deterministic:
        # Settle layout & deterministic frame after CSS freeze.
        page.evaluate(
            "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
        )

    return {
        "fonts_ready": fonts_ready,
        "images_checked": int(image_info.get("checked", 0)),
        "broken_images": list(image_info.get("broken", [])),
    }

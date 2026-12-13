"""Docker local preview management and health verification for team-blog."""

from __future__ import annotations

import json
import re
import shutil
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    create_report_dir,
    is_macos,
    now_iso,
    redact_text,
    run_cmd,
    tail_lines,
)

CONTAINER_NAME = "team-blog-local"
COMPOSE_PROJECT = "team-blog-preview"
EXPECTED_IMAGE = "team-blog:local"
PREVIEW_HOST = "127.0.0.1"
PREVIEW_PORT = 8080
DEFAULT_PREVIEW_URL = f"http://{PREVIEW_HOST}:{PREVIEW_PORT}"
DEFAULT_EXPECTED_SITE_URL = "http://localhost:8080"
RESIDENT_TARGET_MB = 50
CONTAINER_LIMIT_MIB = 256

_PORT_8080_RE = re.compile(r"(?:^|[,\s])(?:[\d.]+|\[[^\]]+\]|\*)?:8080->")
_MEM_PART_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]+)\s*$")


@dataclass
class ContainerInfo:
    name: str
    state: str
    status: str
    ports: str
    image: str
    health: str = "unknown"
    labels: dict[str, str] = field(default_factory=dict)

    @property
    def is_running(self) -> bool:
        return self.state.lower() == "running"

    @property
    def compose_project(self) -> str:
        return self.labels.get("com.docker.compose.project", "")

    @property
    def compose_working_dir(self) -> str:
        return self.labels.get("com.docker.compose.project.working_dir", "")

    @property
    def is_owned_by_blog_preview(self) -> bool:
        return self.compose_project == COMPOSE_PROJECT or self.image == EXPECTED_IMAGE


@dataclass
class DockerEnvironment:
    docker_installed: bool = False
    docker_running: bool = False
    docker_version: str | None = None
    docker_error: str | None = None
    compose_available: bool = False
    compose_version: str | None = None
    colima_checked: bool = False
    colima_installed: bool = False
    colima_status: str | None = None
    colima_hint: str | None = None
    target_container: ContainerInfo | None = None
    duplicate_project_containers: list[str] = field(default_factory=list)
    port_conflict_container: ContainerInfo | None = None
    port_conflict_host_process: bool = False
    ownership_mismatch: bool = False
    other_checkout_dir: str | None = None

    @property
    def preview_url(self) -> str | None:
        if self.target_container and self.target_container.is_running:
            if _PORT_8080_RE.search(self.target_container.ports):
                return f"{DEFAULT_PREVIEW_URL}/"
        return None


class _PageLinkExtractor(HTMLParser):
    """Extract local page links, images, stylesheets, and scripts from HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.anchors: list[str] = []
        self.images: list[str] = []
        self.stylesheets: list[str] = []
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if tag == "a" and attr_map.get("href"):
            self.anchors.append(attr_map["href"])
        elif tag == "img" and attr_map.get("src"):
            self.images.append(attr_map["src"])
        elif tag == "link":
            rel = attr_map.get("rel", "").lower().split()
            href = attr_map.get("href", "")
            if href and "stylesheet" in rel:
                self.stylesheets.append(href)
        elif tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])


def _is_tcp_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _inspect_colima_if_macos() -> tuple[bool, bool, str | None, str | None]:
    if not is_macos():
        return False, False, None, None
    if shutil.which("colima") is None:
        return (
            True,
            False,
            None,
            "macOS 上 Docker 守护进程未运行，请启动已安装的 Docker 运行环境（如 Docker Desktop 或 Colima）。",
        )
    res = run_cmd(["colima", "status"], timeout=5.0)
    combined = (res.stdout + "\n" + res.stderr).strip()
    summary = tail_lines(combined, limit=2)
    status_text = " | ".join(summary) if summary else ("running" if res.ok else "stopped")
    hint = None if res.ok else "检测到 Colima 未运行，可尝试执行 `colima start` 后重试。"
    return True, True, status_text, hint


def inspect_docker_environment(repo_root: Path) -> DockerEnvironment:
    """Inspect Docker, Compose, Colima (macOS), container ownership, and port 8080."""
    env = DockerEnvironment()

    if shutil.which("docker") is None:
        env.docker_error = "未找到 docker 命令，请先安装 Docker（含 Compose 插件）。"
        return env
    env.docker_installed = True

    info_res = run_cmd(
        ["docker", "info", "--format", "{{.ServerVersion}}"],
        timeout=8.0,
    )
    if not info_res.ok:
        detail = (info_res.stderr or info_res.stdout or info_res.error or "").strip()
        env.docker_error = (
            redact_text(detail.splitlines()[-1]) if detail else "Docker 守护进程不可达"
        )
        (
            env.colima_checked,
            env.colima_installed,
            env.colima_status,
            env.colima_hint,
        ) = _inspect_colima_if_macos()
        return env

    env.docker_running = True
    env.docker_version = info_res.stdout.strip() or None

    compose_res = run_cmd(["docker", "compose", "version", "--short"], timeout=5.0)
    if compose_res.ok:
        env.compose_available = True
        env.compose_version = compose_res.stdout.strip() or None

    ps_res = run_cmd(
        [
            "docker",
            "ps",
            "-a",
            "--format",
            "{{.Names}}\t{{.State}}\t{{.Status}}\t{{.Ports}}\t{{.Image}}",
        ],
        timeout=8.0,
    )
    containers: list[ContainerInfo] = []
    if ps_res.ok:
        for line in ps_res.stdout.splitlines():
            if not line.strip():
                continue
            parts = line.split("\t")
            while len(parts) < 5:
                parts.append("")
            containers.append(
                ContainerInfo(
                    name=parts[0].strip(),
                    state=parts[1].strip(),
                    status=parts[2].strip(),
                    ports=parts[3].strip(),
                    image=parts[4].strip(),
                )
            )

    for item in containers:
        if item.name == CONTAINER_NAME:
            env.target_container = item
        elif item.is_running and _PORT_8080_RE.search(item.ports):
            env.port_conflict_container = item

    # Check if any other containers belong to the same compose project.
    proj_res = run_cmd(
        [
            "docker",
            "ps",
            "-a",
            "--filter",
            f"label=com.docker.compose.project={COMPOSE_PROJECT}",
            "--format",
            "{{.Names}}",
        ],
        timeout=5.0,
    )
    if proj_res.ok:
        names = [n.strip() for n in proj_res.stdout.splitlines() if n.strip()]
        env.duplicate_project_containers = [n for n in names if n != CONTAINER_NAME]

    if env.target_container is not None:
        insp_res = run_cmd(
            [
                "docker",
                "inspect",
                CONTAINER_NAME,
                "--format",
                "{{json .Config.Labels}}\n{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}",
            ],
            timeout=5.0,
        )
        if insp_res.ok:
            lines = insp_res.stdout.splitlines()
            if lines:
                try:
                    labels = json.loads(lines[0])
                    if isinstance(labels, dict):
                        env.target_container.labels = {str(k): str(v) for k, v in labels.items()}
                except json.JSONDecodeError:
                    pass
            if len(lines) >= 2:
                env.target_container.health = lines[1].strip() or "none"

        if not env.target_container.is_owned_by_blog_preview:
            env.ownership_mismatch = True
        elif env.target_container.compose_working_dir:
            try:
                owner_path = Path(env.target_container.compose_working_dir).resolve()
                if owner_path != repo_root.resolve():
                    env.other_checkout_dir = str(owner_path)
            except OSError:
                pass

    target_owns_port = bool(
        env.target_container
        and env.target_container.is_running
        and _PORT_8080_RE.search(env.target_container.ports)
    )
    if not target_owns_port and env.port_conflict_container is None:
        if _is_tcp_port_open(PREVIEW_HOST, PREVIEW_PORT):
            env.port_conflict_host_process = True

    return env


def _discover_post_slugs(repo_root: Path) -> list[str]:
    posts_dir = repo_root / "src" / "content" / "posts"
    if not posts_dir.is_dir():
        return []
    slugs: list[str] = []
    for entry in sorted(posts_dir.iterdir()):
        if entry.is_dir() and (entry / "index.md").is_file():
            slugs.append(entry.name)
    return slugs


def _discover_key_public_files(repo_root: Path) -> list[str]:
    public_dir = repo_root / "public"
    if not public_dir.is_dir():
        return []
    paths: list[str] = []
    for entry in sorted(public_dir.iterdir()):
        if entry.is_file() and not entry.name.startswith("."):
            paths.append("/" + urllib.parse.quote(entry.name))
    return paths


def _fetch_url(url: str, timeout: float = 10.0) -> tuple[int | None, str, bytes, str | None]:
    """Fetch a local preview URL bypassing system HTTP proxies."""
    parsed = urllib.parse.urlsplit(url)
    encoded_path = urllib.parse.quote(
        urllib.parse.unquote(parsed.path),
        safe="/:@!$&'()*+,;=-._~",
    )
    safe_url = urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, encoded_path, parsed.query, "")
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(safe_url, headers={"User-Agent": "team-blog-cli/0.1"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            content_type = resp.headers.get("Content-Type", "")
            body = resp.read()
            return status, content_type, body, None
    except urllib.error.HTTPError as exc:
        return (
            exc.code,
            exc.headers.get("Content-Type", "") if exc.headers else "",
            b"",
            f"HTTP {exc.code}",
        )
    except Exception as exc:  # noqa: BLE001
        return None, "", b"", str(exc)


def _normalize_local_asset_url(raw_ref: str, page_url: str, base_origin: str) -> str | None:
    ref = raw_ref.strip()
    if not ref or ref.startswith(("data:", "mailto:", "javascript:", "#")):
        return None
    resolved = urllib.parse.urljoin(page_url, ref)
    parsed = urllib.parse.urlparse(resolved)
    base_parsed = urllib.parse.urlparse(base_origin)
    if parsed.scheme not in {"http", "https"}:
        return None
    if parsed.netloc != base_parsed.netloc:
        return None
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))


def check_preview_health(
    repo_root: Path,
    *,
    base_url: str = DEFAULT_PREVIEW_URL,
    expected_site_url: str = DEFAULT_EXPECTED_SITE_URL,
) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Verify home, posts, tags, about, RSS XML/site URL, images, and static assets."""
    base = base_url.rstrip("/")
    expected_site = expected_site_url.rstrip("/")
    checks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    post_slugs = _discover_post_slugs(repo_root)
    pages_to_check: list[tuple[str, str]] = [
        ("home", "/"),
        ("posts_index", "/posts/"),
        ("tags_index", "/tags/"),
        ("about", "/about/"),
    ]
    for slug in post_slugs:
        pages_to_check.append((f"post:{slug}", f"/posts/{urllib.parse.quote(slug)}/"))

    if not post_slugs:
        checks.append(
            {
                "name": "posts",
                "status": "skipped",
                "reason": "src/content/posts/ 下未发现文章目录",
            }
        )

    asset_urls: dict[str, str] = {}
    tag_page_paths: set[str] = set()
    checked_pages = 0

    for check_name, path in pages_to_check:
        url = f"{base}{path}"
        status, ctype, body, err = _fetch_url(url)
        is_html = "text/html" in ctype.lower()
        ok = err is None and status == 200 and is_html and len(body) > 0
        checks.append(
            {
                "name": f"page:{check_name}",
                "status": "passed" if ok else "failed",
                "url": url,
                "http_status": status,
                "content_type": ctype,
                "bytes": len(body),
            }
        )
        if not ok:
            errors.append(
                {
                    "check": f"page:{check_name}",
                    "message": f"页面检查失败：{url}（status={status}, content_type={ctype or 'none'}, err={err or 'empty/non-html'}）",
                    "next_step": "运行 `blog preview logs --brief` 查看容器日志，或重新构建预览。",
                }
            )
            continue

        checked_pages += 1
        parser = _PageLinkExtractor()
        try:
            parser.feed(body.decode("utf-8", errors="replace"))
        except Exception:  # noqa: BLE001
            pass

        if check_name == "tags_index":
            for href in parser.anchors:
                resolved = _normalize_local_asset_url(href, url, base)
                if resolved:
                    parsed = urllib.parse.urlparse(resolved)
                    if parsed.path.startswith("/tags/") and parsed.path != "/tags/":
                        tag_page_paths.add(parsed.path)

        for css in parser.stylesheets:
            u = _normalize_local_asset_url(css, url, base)
            if u:
                asset_urls.setdefault(u, "stylesheet")
        for js in parser.scripts:
            u = _normalize_local_asset_url(js, url, base)
            if u:
                asset_urls.setdefault(u, "script")
        for img in parser.images:
            u = _normalize_local_asset_url(img, url, base)
            if u:
                asset_urls.setdefault(u, "image")

    # Verify discovered tag detail pages.
    if tag_page_paths:
        for tag_path in sorted(tag_page_paths):
            url = f"{base}{tag_path}"
            status, ctype, body, err = _fetch_url(url)
            ok = err is None and status == 200 and "text/html" in ctype.lower() and len(body) > 0
            checks.append(
                {
                    "name": f"page:tag:{tag_path}",
                    "status": "passed" if ok else "failed",
                    "url": url,
                    "http_status": status,
                    "bytes": len(body),
                }
            )
            if ok:
                checked_pages += 1
            else:
                errors.append(
                    {
                        "check": f"page:tag:{tag_path}",
                        "message": f"标签页检查失败：{url}（status={status}, err={err or 'invalid html'}）",
                        "next_step": "检查 src/pages/tags/[tag].astro 与标签数据构建输出。",
                    }
                )
    else:
        checks.append(
            {
                "name": "page:tag_details",
                "status": "skipped",
                "reason": "/tags/ 中未发现标签详情链接",
            }
        )

    # Verify RSS XML structure, site URL, and post entries.
    rss_url = f"{base}/rss.xml"
    rss_status, rss_ctype, rss_body, rss_err = _fetch_url(rss_url)
    rss_channel_link: str | None = None
    rss_item_links: list[str] = []
    rss_ok = False
    rss_reason: str | None = None

    if rss_err is not None or rss_status != 200 or not rss_body:
        rss_reason = f"获取 RSS 失败（status={rss_status}, err={rss_err or 'empty'}）"
    else:
        try:
            root = ET.fromstring(rss_body)
            channel = root.find("channel")
            if channel is None:
                rss_reason = "RSS XML 缺少 <channel> 节点"
            else:
                link_el = channel.find("link")
                rss_channel_link = (link_el.text or "").strip() if link_el is not None else ""
                for item in channel.findall("item"):
                    item_link_el = item.find("link")
                    if item_link_el is not None and item_link_el.text:
                        rss_item_links.append(item_link_el.text.strip())

                expected_prefix = expected_site + "/"
                site_matches = rss_channel_link.rstrip("/") == expected_site
                missing_posts = [
                    slug
                    for slug in post_slugs
                    if f"{expected_prefix}posts/{urllib.parse.quote(slug)}/" not in rss_item_links
                ]
                bad_item_origins = [
                    link for link in rss_item_links if not link.startswith(expected_prefix)
                ]
                if not site_matches:
                    rss_reason = (
                        f"RSS <channel><link> 与预期站点地址不一致："
                        f"实际 `{rss_channel_link}`，预期 `{expected_prefix}`"
                    )
                elif bad_item_origins:
                    rss_reason = f"RSS 条目包含非预期站点前缀：{bad_item_origins[0]}"
                elif missing_posts:
                    rss_reason = f"RSS 缺少实际文章条目：{', '.join(missing_posts)}"
                else:
                    rss_ok = True
        except ET.ParseError as exc:
            rss_reason = f"RSS XML 解析失败：{exc}"

    checks.append(
        {
            "name": "rss",
            "status": "passed" if rss_ok else "failed",
            "url": rss_url,
            "http_status": rss_status,
            "content_type": rss_ctype,
            "channel_link": rss_channel_link,
            "item_count": len(rss_item_links),
        }
    )
    if not rss_ok:
        errors.append(
            {
                "check": "rss",
                "message": rss_reason or "RSS 检查失败",
                "next_step": "核对 astro.config.mjs 的 SITE_URL 与 src/pages/rss.xml.ts 输出。",
            }
        )

    # Include key static files from public/ (e.g. avatar.jpg, favicon.*).
    for pub_path in _discover_key_public_files(repo_root):
        pub_url = f"{base}{pub_path}"
        kind = (
            "image"
            if pub_path.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif", ".ico"))
            else "static"
        )
        asset_urls.setdefault(pub_url, kind)

    checked_assets = 0
    failed_assets = 0
    for asset_url, kind in sorted(asset_urls.items()):
        status, ctype, body, err = _fetch_url(asset_url)
        ctype_lower = ctype.lower()
        is_html_fallback = "text/html" in ctype_lower
        ok = err is None and status == 200 and len(body) > 0 and not is_html_fallback
        if ok:
            checked_assets += 1
        else:
            failed_assets += 1
            errors.append(
                {
                    "check": f"asset:{kind}",
                    "message": f"静态资源检查失败：{asset_url}（status={status}, content_type={ctype or 'none'}, err={err or 'empty/html-fallback'}）",
                    "next_step": "确认资源已被构建进镜像 /srv 目录且相对路径正确。",
                }
            )

    asset_ok = failed_assets == 0 and checked_assets > 0
    if checked_assets == 0 and failed_assets == 0:
        errors.append(
            {
                "check": "assets",
                "message": "未发现任何可校验的静态资源或关键图片。",
                "next_step": "确认首页与文章页包含样式表、图片或 public/ 静态资源。",
            }
        )
    checks.append(
        {
            "name": "assets",
            "status": "passed" if asset_ok else "failed",
            "checked": checked_assets,
            "failed": failed_assets,
            "urls": sorted(asset_urls.keys()),
        }
    )

    overall_ok = len(errors) == 0
    stats_data = {
        "base_url": f"{base}/",
        "expected_site_url": expected_site,
        "pages_checked": checked_pages,
        "posts_checked": post_slugs,
        "tags_checked": sorted(tag_page_paths),
        "rss_items": len(rss_item_links),
        "assets_checked": checked_assets,
        "assets_failed": failed_assets,
    }
    return overall_ok, checks, errors, stats_data


def _docker_prereq_failure(
    env: DockerEnvironment, *, require_compose: bool = False
) -> CommandResult | None:
    if not env.docker_installed:
        return CommandResult(
            ok=False,
            summary="Docker 未安装，无法管理本地预览容器。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "docker_cli", "status": "failed"}],
            errors=[
                {
                    "check": "docker_cli",
                    "message": env.docker_error or "未找到 docker 命令",
                    "next_step": "安装 Docker（含 Compose 插件）后重试。",
                }
            ],
        )

    if not env.docker_running:
        next_step = env.colima_hint or "请先启动 Docker 守护进程后重试。"
        checks: list[dict[str, Any]] = [
            {"name": "docker_cli", "status": "passed"},
            {"name": "docker_daemon", "status": "failed", "detail": env.docker_error},
        ]
        if env.colima_checked:
            checks.append(
                {
                    "name": "colima",
                    "status": "passed"
                    if env.colima_installed and env.colima_hint is None
                    else "failed",
                    "installed": env.colima_installed,
                    "detail": env.colima_status,
                }
            )
        return CommandResult(
            ok=False,
            summary="Docker 守护进程未运行，无法操作预览容器。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=checks,
            errors=[
                {
                    "check": "docker_daemon",
                    "message": env.docker_error or "Docker daemon 不可达",
                    "next_step": next_step,
                }
            ],
        )

    if require_compose and not env.compose_available:
        return CommandResult(
            ok=False,
            summary="未检测到 `docker compose` 插件，无法构建预览。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[
                {"name": "docker_daemon", "status": "passed", "version": env.docker_version},
                {"name": "docker_compose", "status": "failed"},
            ],
            errors=[
                {
                    "check": "docker_compose",
                    "message": "`docker compose version` 执行失败",
                    "next_step": "安装 Docker Compose v2 插件后重试。",
                }
            ],
        )

    return None


def _ownership_and_port_failure(
    env: DockerEnvironment, *, check_port: bool = True
) -> CommandResult | None:
    if env.ownership_mismatch and env.target_container is not None:
        return CommandResult(
            ok=False,
            summary=f"容器 `{CONTAINER_NAME}` 不属于本项目的预览配置，已中止操作以防误伤。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[
                {
                    "name": "container_ownership",
                    "status": "failed",
                    "container": CONTAINER_NAME,
                    "image": env.target_container.image,
                    "compose_project": env.target_container.compose_project or "unknown",
                }
            ],
            errors=[
                {
                    "check": "container_ownership",
                    "message": (
                        f"已存在同名容器 `{CONTAINER_NAME}`（image={env.target_container.image}），"
                        f"但其 Compose 项目并非 `{COMPOSE_PROJECT}`。"
                    ),
                    "next_step": f"请人工核对 `docker inspect {CONTAINER_NAME}` 后再决定是否移除。",
                }
            ],
        )

    if check_port and env.port_conflict_container is not None:
        c = env.port_conflict_container
        return CommandResult(
            ok=False,
            summary=f"端口 127.0.0.1:{PREVIEW_PORT} 已被其他容器 `{c.name}` 占用。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[
                {
                    "name": "port_8080",
                    "status": "failed",
                    "conflict_container": c.name,
                    "ports": c.ports,
                }
            ],
            errors=[
                {
                    "check": "port_8080",
                    "message": f"容器 `{c.name}`（{c.image}）已占用 8080 端口（{c.ports}）；未自动停止无关容器。",
                    "next_step": f"请先释放 8080 端口（例如人工确认后停止 `{c.name}`），不会影响 8081 提案容器。",
                }
            ],
        )

    if check_port and env.port_conflict_host_process:
        return CommandResult(
            ok=False,
            summary=f"端口 127.0.0.1:{PREVIEW_PORT} 已被宿主机其他进程占用。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "port_8080", "status": "failed", "conflict": "host_process"}],
            errors=[
                {
                    "check": "port_8080",
                    "message": f"检测到本机进程正在监听 127.0.0.1:{PREVIEW_PORT}，且不属于 `{CONTAINER_NAME}`。",
                    "next_step": "请先检查 `lsof -i :8080`（或相应端口查看工具）并释放 8080 端口。",
                }
            ],
        )

    return None


def preview_start(
    repo_root: Path,
    *,
    base_url: str = DEFAULT_PREVIEW_URL,
    expected_site_url: str = DEFAULT_EXPECTED_SITE_URL,
    timeout: float = 300.0,
) -> CommandResult:
    """Build and start the local Docker preview via scripts/test-local.sh and run health checks."""
    env = inspect_docker_environment(repo_root)
    prereq_err = _docker_prereq_failure(env, require_compose=True)
    if prereq_err is not None:
        return prereq_err

    conflict_err = _ownership_and_port_failure(env, check_port=True)
    if conflict_err is not None:
        return conflict_err

    script_path = repo_root / "scripts" / "test-local.sh"
    if not script_path.is_file():
        return CommandResult(
            ok=False,
            summary="缺少 scripts/test-local.sh，无法启动本地预览。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "preview_script", "status": "failed", "path": str(script_path)}],
            errors=[
                {
                    "check": "preview_script",
                    "message": f"未找到脚本：{script_path}",
                    "next_step": "请确认在博客仓库根目录运行命令。",
                }
            ],
        )

    pre_checks: list[dict[str, Any]] = [
        {"name": "docker_daemon", "status": "passed", "version": env.docker_version},
        {"name": "docker_compose", "status": "passed", "version": env.compose_version},
        {"name": "port_8080", "status": "passed"},
    ]
    if env.other_checkout_dir:
        pre_checks.append(
            {
                "name": "container_ownership",
                "status": "passed",
                "note": f"原容器来自另一份克隆目录 {env.other_checkout_dir}，本次重建将切换到当前仓库。",
            }
        )

    run = run_cmd(["sh", str(script_path)], cwd=repo_root, timeout=timeout)
    if not run.ok:
        artifacts: list[dict[str, Any]] = []
        combined = "\n".join(part for part in (run.stdout, run.stderr) if part)
        if combined.strip():
            report_dir = create_report_dir(repo_root, "preview-build-failed")
            log_path = report_dir / "build.log"
            log_path.write_text(redact_text(combined) + "\n", encoding="utf-8")
            artifacts.append({"type": "log", "path": str(log_path)})

        excerpt = tail_lines(combined, limit=15)
        reason = run.error or f"scripts/test-local.sh 退出码 {run.returncode}"
        return CommandResult(
            ok=False,
            summary=f"本地预览构建或启动失败：{reason}",
            exit_code=EXIT_FAIL,
            checks=pre_checks
            + [{"name": "build_and_start", "status": "failed", "returncode": run.returncode}],
            artifacts=artifacts,
            errors=[
                {
                    "check": "build_and_start",
                    "message": reason,
                    "log_excerpt": excerpt,
                    "next_step": (
                        "先查看日志与容器状态（`blog preview logs --brief`），确认未产生冲突后再重试。"
                        if not run.timed_out
                        else "构建/启动超时，请先运行 `blog status` 检查容器状态，避免盲目重复构建。"
                    ),
                }
            ],
        )

    post_env = inspect_docker_environment(repo_root)
    dup_ok = len(post_env.duplicate_project_containers) == 0
    post_checks = pre_checks + [
        {"name": "build_and_start", "status": "passed", "container": CONTAINER_NAME},
        {
            "name": "no_duplicate_containers",
            "status": "passed" if dup_ok else "failed",
            "duplicates": post_env.duplicate_project_containers,
        },
    ]

    health_ok, health_checks, health_errors, health_data = check_preview_health(
        repo_root,
        base_url=base_url,
        expected_site_url=expected_site_url,
    )
    all_checks = post_checks + health_checks
    all_errors = list(health_errors)
    if not dup_ok:
        all_errors.append(
            {
                "check": "no_duplicate_containers",
                "message": f"检测到重复预览容器：{', '.join(post_env.duplicate_project_containers)}",
                "next_step": "请检查 `docker ps -a` 并清理多余的 team-blog-preview 容器。",
            }
        )

    ok = dup_ok and health_ok
    summary = (
        f"预览已就绪：{health_data['base_url']}（已校验 {health_data['pages_checked']} 个页面、"
        f"RSS {health_data['rss_items']} 篇与 {health_data['assets_checked']} 个静态资源）"
        if ok
        else f"容器已启动但健康检查发现 {len(all_errors)} 项失败。"
    )
    return CommandResult(
        ok=ok,
        summary=summary,
        exit_code=EXIT_OK if ok else EXIT_FAIL,
        checks=all_checks,
        errors=all_errors,
        data={
            "container": CONTAINER_NAME,
            "preview_url": health_data["base_url"],
            "health": health_data,
        },
    )


def preview_check(
    repo_root: Path,
    *,
    base_url: str = DEFAULT_PREVIEW_URL,
    expected_site_url: str = DEFAULT_EXPECTED_SITE_URL,
) -> CommandResult:
    """Run read-only page, RSS, and static asset health checks against a running preview."""
    health_ok, checks, errors, data = check_preview_health(
        repo_root,
        base_url=base_url,
        expected_site_url=expected_site_url,
    )
    summary = (
        f"预览健康检查通过：{data['base_url']}（{data['pages_checked']} 个页面、RSS {data['rss_items']} 篇、{data['assets_checked']} 个资源）"
        if health_ok
        else f"预览健康检查失败：发现 {len(errors)} 项问题（目标 {data['base_url']}）。"
    )
    return CommandResult(
        ok=health_ok,
        summary=summary,
        exit_code=EXIT_OK if health_ok else EXIT_FAIL,
        checks=checks,
        errors=errors,
        data=data,
    )


def preview_stop(repo_root: Path) -> CommandResult:
    """Stop only the target team-blog-local container without touching other containers."""
    env = inspect_docker_environment(repo_root)
    prereq_err = _docker_prereq_failure(env, require_compose=False)
    if prereq_err is not None:
        return prereq_err

    conflict_err = _ownership_and_port_failure(env, check_port=False)
    if conflict_err is not None:
        return conflict_err

    if env.target_container is None:
        return CommandResult(
            ok=True,
            summary=f"容器 `{CONTAINER_NAME}` 不存在，无需停止。",
            exit_code=EXIT_OK,
            checks=[{"name": "container", "status": "skipped", "reason": "容器不存在"}],
            data={"container": CONTAINER_NAME, "state": "not_found"},
        )

    if not env.target_container.is_running:
        return CommandResult(
            ok=True,
            summary=f"容器 `{CONTAINER_NAME}` 已处于停止状态（{env.target_container.state}）。",
            exit_code=EXIT_OK,
            checks=[{"name": "container", "status": "passed", "state": env.target_container.state}],
            data={"container": CONTAINER_NAME, "state": env.target_container.state},
        )

    stop_res = run_cmd(["docker", "stop", CONTAINER_NAME], timeout=30.0)
    if not stop_res.ok:
        detail = redact_text((stop_res.stderr or stop_res.error or "").strip())
        return CommandResult(
            ok=False,
            summary=f"停止容器 `{CONTAINER_NAME}` 失败。",
            exit_code=EXIT_FAIL,
            checks=[{"name": "docker_stop", "status": "failed", "returncode": stop_res.returncode}],
            errors=[
                {
                    "check": "docker_stop",
                    "message": detail or f"docker stop 退出码 {stop_res.returncode}",
                    "next_step": f"先执行 `docker ps -a --filter name=^{CONTAINER_NAME}$` 检查容器状态。",
                }
            ],
        )

    return CommandResult(
        ok=True,
        summary=f"已停止预览容器 `{CONTAINER_NAME}`（其他容器不受影响）。",
        exit_code=EXIT_OK,
        checks=[{"name": "docker_stop", "status": "passed", "container": CONTAINER_NAME}],
        data={"container": CONTAINER_NAME, "state": "exited"},
    )


def preview_restart(
    repo_root: Path,
    *,
    rebuild: bool = False,
    base_url: str = DEFAULT_PREVIEW_URL,
    expected_site_url: str = DEFAULT_EXPECTED_SITE_URL,
) -> CommandResult:
    """Restart team-blog-local (or rebuild if requested / absent) and run health checks."""
    env = inspect_docker_environment(repo_root)
    prereq_err = _docker_prereq_failure(
        env, require_compose=rebuild or env.target_container is None
    )
    if prereq_err is not None:
        return prereq_err

    conflict_err = _ownership_and_port_failure(env, check_port=True)
    if conflict_err is not None:
        return conflict_err

    if rebuild or env.target_container is None:
        return preview_start(
            repo_root,
            base_url=base_url,
            expected_site_url=expected_site_url,
        )

    restart_res = run_cmd(["docker", "restart", CONTAINER_NAME], timeout=30.0)
    if not restart_res.ok:
        detail = redact_text((restart_res.stderr or restart_res.error or "").strip())
        return CommandResult(
            ok=False,
            summary=f"重启容器 `{CONTAINER_NAME}` 失败。",
            exit_code=EXIT_FAIL,
            checks=[
                {"name": "docker_restart", "status": "failed", "returncode": restart_res.returncode}
            ],
            errors=[
                {
                    "check": "docker_restart",
                    "message": detail or f"docker restart 退出码 {restart_res.returncode}",
                    "next_step": "请先查看 `blog status` 与 `blog preview logs --brief`。",
                }
            ],
        )

    # Briefly wait for Caddy to accept connections after restart.
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        status, _, _, err = _fetch_url(f"{base_url.rstrip('/')}/rss.xml", timeout=2.0)
        if err is None and status == 200:
            break
        time.sleep(0.5)

    health_ok, health_checks, health_errors, health_data = check_preview_health(
        repo_root,
        base_url=base_url,
        expected_site_url=expected_site_url,
    )
    summary = (
        f"已重启预览容器 `{CONTAINER_NAME}`，健康检查通过：{health_data['base_url']}"
        if health_ok
        else f"已重启 `{CONTAINER_NAME}`，但健康检查发现 {len(health_errors)} 项失败。"
    )
    return CommandResult(
        ok=health_ok,
        summary=summary,
        exit_code=EXIT_OK if health_ok else EXIT_FAIL,
        checks=[{"name": "docker_restart", "status": "passed", "container": CONTAINER_NAME}]
        + health_checks,
        errors=health_errors,
        data={
            "container": CONTAINER_NAME,
            "preview_url": health_data["base_url"],
            "health": health_data,
        },
    )


def preview_logs(
    repo_root: Path,
    *,
    tail: int = 50,
    since: str | None = None,
) -> CommandResult:
    """Read logs from team-blog-local (read-only, redacted)."""
    if tail <= 0:
        return CommandResult(
            ok=False,
            summary="参数错误：`--tail` 必须为正整数。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": f"无效的 --tail 值：{tail}"}],
        )

    env = inspect_docker_environment(repo_root)
    prereq_err = _docker_prereq_failure(env, require_compose=False)
    if prereq_err is not None:
        return prereq_err

    if env.target_container is None:
        return CommandResult(
            ok=False,
            summary=f"未找到预览容器 `{CONTAINER_NAME}`，无法读取日志。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "container", "status": "failed", "state": "not_found"}],
            errors=[
                {
                    "check": "container",
                    "message": f"容器 `{CONTAINER_NAME}` 不存在。",
                    "next_step": "请先运行 `blog preview` 启动本地预览容器。",
                }
            ],
        )

    cmd = ["docker", "logs", "--tail", str(tail)]
    if since:
        cmd.extend(["--since", since])
    cmd.append(CONTAINER_NAME)

    res = run_cmd(cmd, timeout=15.0)
    if not res.ok:
        detail = redact_text((res.stderr or res.error or "").strip())
        return CommandResult(
            ok=False,
            summary=f"读取 `{CONTAINER_NAME}` 日志失败。",
            exit_code=EXIT_FAIL,
            errors=[
                {
                    "check": "docker_logs",
                    "message": detail or f"docker logs 退出码 {res.returncode}",
                    "next_step": "运行 `blog status` 检查 Docker 状态。",
                }
            ],
        )

    combined = "\n".join(part for part in (res.stdout, res.stderr) if part)
    lines = [redact_text(line) for line in combined.splitlines()]
    error_lines = [
        line for line in lines if re.search(r'\b(error|fatal|panic)\b|"level":"error"', line, re.I)
    ]
    summary = f"容器 `{CONTAINER_NAME}` 最近 {len(lines)} 行日志（疑似错误 {len(error_lines)} 行，状态：{env.target_container.state}）。"
    return CommandResult(
        ok=True,
        summary=summary,
        exit_code=EXIT_OK,
        checks=[
            {
                "name": "docker_logs",
                "status": "passed",
                "container": CONTAINER_NAME,
                "line_count": len(lines),
                "error_line_count": len(error_lines),
            }
        ],
        data={
            "container": CONTAINER_NAME,
            "state": env.target_container.state,
            "tail": tail,
            "since": since,
            "line_count": len(lines),
            "error_line_count": len(error_lines),
            "lines": lines,
        },
    )


def _parse_mem_usage(mem_usage: str) -> dict[str, Any]:
    parts = [p.strip() for p in mem_usage.split("/", 1)]
    used_raw = parts[0] if parts else mem_usage.strip()
    limit_raw = parts[1] if len(parts) > 1 else ""

    def _split_num_unit(raw: str) -> tuple[float | None, str | None]:
        match = _MEM_PART_RE.match(raw)
        if not match:
            return None, None
        return float(match.group(1)), match.group(2)

    used_val, used_unit = _split_num_unit(used_raw)
    limit_val, limit_unit = _split_num_unit(limit_raw)
    return {
        "usage_raw": used_raw,
        "usage_value": used_val,
        "usage_unit": used_unit,
        "limit_raw": limit_raw,
        "limit_value": limit_val,
        "limit_unit": limit_unit,
    }


def preview_stats(repo_root: Path) -> CommandResult:
    """Collect a single-point memory and resource sample from team-blog-local."""
    env = inspect_docker_environment(repo_root)
    prereq_err = _docker_prereq_failure(env, require_compose=False)
    if prereq_err is not None:
        return prereq_err

    if env.target_container is None or not env.target_container.is_running:
        state = env.target_container.state if env.target_container else "not_found"
        return CommandResult(
            ok=False,
            summary=f"预览容器 `{CONTAINER_NAME}` 未运行（状态：{state}），无法采集资源统计。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "container_running", "status": "failed", "state": state}],
            errors=[
                {
                    "check": "container_running",
                    "message": f"容器 `{CONTAINER_NAME}` 当前状态为 `{state}`。",
                    "next_step": "请先执行 `blog preview` 启动预览容器。",
                }
            ],
        )

    sampled_at = now_iso()
    res = run_cmd(
        ["docker", "stats", "--no-stream", "--format", "{{json .}}", CONTAINER_NAME],
        timeout=15.0,
    )
    if not res.ok:
        detail = redact_text((res.stderr or res.error or "").strip())
        return CommandResult(
            ok=False,
            summary=f"读取 `{CONTAINER_NAME}` 资源统计失败。",
            exit_code=EXIT_FAIL,
            errors=[
                {
                    "check": "docker_stats",
                    "message": detail or f"docker stats 退出码 {res.returncode}",
                    "next_step": "运行 `blog status` 检查容器状态。",
                }
            ],
        )

    raw_line = next((line.strip() for line in res.stdout.splitlines() if line.strip()), "")
    try:
        stats_json = json.loads(raw_line)
    except json.JSONDecodeError as exc:
        return CommandResult(
            ok=False,
            summary="解析 `docker stats` 输出失败。",
            exit_code=EXIT_FAIL,
            errors=[{"check": "docker_stats", "message": f"JSON 解析错误：{exc}"}],
        )

    mem_usage_str = str(stats_json.get("MemUsage", ""))
    mem_info = _parse_mem_usage(mem_usage_str)
    mem_perc = str(stats_json.get("MemPerc", ""))
    cpu_perc = str(stats_json.get("CPUPerc", ""))
    net_io = str(stats_json.get("NetIO", ""))
    block_io = str(stats_json.get("BlockIO", ""))
    pids = str(stats_json.get("PIDs", ""))

    sampling_note = (
        f"单次瞬时采样（{sampled_at}），仅反映当前占用，不能证明长期运行持续满足 "
        f"Caddy {RESIDENT_TARGET_MB} MB 常驻目标（容器硬限制 {CONTAINER_LIMIT_MIB} MiB）。"
    )
    summary = (
        f"{CONTAINER_NAME} 内存 {mem_info['usage_raw']} / {mem_info['limit_raw']}（{mem_perc}），"
        f"CPU {cpu_perc}，采样时间 {sampled_at}；Caddy 常驻目标 {RESIDENT_TARGET_MB} MB / 容器上限 {CONTAINER_LIMIT_MIB} MiB"
    )
    return CommandResult(
        ok=True,
        summary=summary,
        exit_code=EXIT_OK,
        checks=[
            {
                "name": "memory_sample",
                "status": "passed",
                "sampled_at": sampled_at,
                "usage": mem_info["usage_raw"],
                "limit": mem_info["limit_raw"],
                "percent": mem_perc,
                "resident_target_mb": RESIDENT_TARGET_MB,
                "container_limit_mib": CONTAINER_LIMIT_MIB,
            }
        ],
        data={
            "container": CONTAINER_NAME,
            "sampled_at": sampled_at,
            "memory": {
                **mem_info,
                "percent": mem_perc,
                "resident_target": f"{RESIDENT_TARGET_MB} MB",
                "container_limit": f"{CONTAINER_LIMIT_MIB} MiB",
            },
            "cpu_percent": cpu_perc,
            "net_io": net_io,
            "block_io": block_io,
            "pids": pids,
            "sampling_note": sampling_note,
        },
    )


def format_preview_text(result: CommandResult, *, action: str, verbose: bool = False) -> str:
    """Format preview command result for human-readable --brief or --verbose output."""
    lines = [result.summary]

    if action == "stats" and result.ok:
        data = result.data
        mem = data.get("memory", {})
        lines.append(f"  采样时间：{data.get('sampled_at', '未知')}")
        lines.append(
            f"  内存占用：{mem.get('usage_raw', '未知')}（容器限制 {mem.get('limit_raw', '未知')}，占比 {mem.get('percent', '未知')}）"
        )
        lines.append(
            f"  参考基线：Caddy 常驻目标 {mem.get('resident_target', '50 MB')}；容器硬上限 {mem.get('container_limit', '256 MiB')}"
        )
        lines.append(f"  说明：{data.get('sampling_note', '')}")
        if verbose:
            lines.append(
                f"  其他指标：CPU {data.get('cpu_percent', '')} | NetIO {data.get('net_io', '')} | BlockIO {data.get('block_io', '')} | PIDs {data.get('pids', '')}"
            )
    elif action == "logs" and result.ok:
        log_lines: list[str] = result.data.get("lines", [])
        if log_lines:
            display = log_lines if verbose else log_lines[-10:]
            if not verbose and len(log_lines) > len(display):
                lines.append(
                    f"  （省略较早的 {len(log_lines) - len(display)} 行；使用 --verbose 查看全部 {len(log_lines)} 行）"
                )
            for item in display:
                lines.append(f"  {item}")
        else:
            lines.append("  （暂无日志输出）")
    elif verbose and result.checks:
        lines.append("  检查明细：")
        for chk in result.checks:
            status = chk.get("status", "unknown")
            name = chk.get("name", "check")
            extra = chk.get("url") or chk.get("reason") or chk.get("note") or ""
            if not extra and name == "assets":
                extra = f"checked={chk.get('checked', 0)}, failed={chk.get('failed', 0)}"
            suffix = f" ({extra})" if extra else ""
            lines.append(f"    - [{status}] {name}{suffix}")

    if result.artifacts:
        for art in result.artifacts:
            lines.append(f"  产物：{art.get('path', '')}")

    if result.errors:
        lines.append("  失败详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            excerpt = err.get("log_excerpt")
            if excerpt:
                for ex_line in excerpt[-8:]:
                    lines.append(f"        {ex_line}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")

    return "\n".join(lines)

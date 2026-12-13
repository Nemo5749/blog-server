"""Markdown post creation, validation, and preview commands."""

from __future__ import annotations

import datetime
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
)
from .preview import (
    DEFAULT_EXPECTED_SITE_URL,
    DEFAULT_PREVIEW_URL,
    _fetch_url,
    preview_start,
)

MAX_IMAGE_BYTES = 1024 * 1024  # 1 MiB

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
_HEADING_RE = re.compile(r"^\s*(#{1,6})\s+(.+?)\s*#*\s*$")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")
_MD_LINK_RE = re.compile(r"(!?)\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_HTML_ID_RE = re.compile(r'\bid\s*=\s*["\']([^"\']+)["\']')
_DRIVE_URL_RE = re.compile(r"^https?://(?:drive|docs)\.google\.com/", re.IGNORECASE)
_LOCALHOST_URL_RE = re.compile(
    r"^https?://(?:localhost|127\.0\.0\.1)(?::\d+)?(?:/|$)", re.IGNORECASE
)


def validate_slug(slug: str) -> str:
    cleaned = slug.strip()
    if (
        not cleaned
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or not _SLUG_RE.match(cleaned)
    ):
        raise ValueError(
            f"无效 slug `{slug}`；仅允许小写英文字母、数字和连字符（例如 `ssh-tunnel-guide`），禁止路径穿越。"
        )
    return cleaned


def _tag_slug(tag: str) -> str:
    s = re.sub(r"\s+", "-", tag.strip().lower())
    s = re.sub(r"[/\\?#%]+", "-", s)
    return s


def _github_slugify(heading: str, counts: dict[str, int]) -> str:
    """Approximate Astro/rehype github-slugger anchor IDs (preserving CJK and ASCII)."""
    # Strip inline markdown formatting like **bold**, `code`, [text](url)
    plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", heading)
    plain = re.sub(r"[`*_~]", "", plain).strip().lower()
    # Keep word chars (Unicode letters/digits/CJK), spaces, and hyphens; drop punctuation
    chars: list[str] = []
    for ch in plain:
        if ch.isalnum() or ch in {" ", "-", "_"}:
            chars.append(ch)
    base = re.sub(r"\s+", "-", "".join(chars).strip())
    if base in counts:
        counts[base] += 1
        return f"{base}-{counts[base]}"
    counts[base] = 0
    return base


def _parse_frontmatter(raw_text: str) -> tuple[dict[str, Any] | None, str, str | None]:
    match = _FRONTMATTER_RE.match(raw_text)
    if not match:
        return None, raw_text, "缺少合法的 YAML Frontmatter（需以 `---` 包裹在文件开头）"
    fm_raw = match.group(1)
    body = raw_text[match.end() :]
    try:
        import yaml  # type: ignore[import-untyped]

        parsed = yaml.safe_load(fm_raw)
    except ImportError:
        # Lightweight stdlib fallback for simple key: value YAML
        parsed = {}
        current_list_key: str | None = None
        for line in fm_raw.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("- ") and current_list_key:
                parsed.setdefault(current_list_key, []).append(stripped[2:].strip().strip("'\""))
                continue
            current_list_key = None
            if ":" in stripped:
                k, v = stripped.split(":", 1)
                k = k.strip()
                v = v.strip()
                if not v:
                    parsed[k] = []
                    current_list_key = k
                elif v.startswith("[") and v.endswith("]"):
                    inner = v[1:-1].strip()
                    parsed[k] = (
                        [x.strip().strip("'\"") for x in inner.split(",") if x.strip()]
                        if inner
                        else []
                    )
                elif v.lower() in {"true", "false"}:
                    parsed[k] = v.lower() == "true"
                else:
                    parsed[k] = v.strip("'\"")
    except Exception as exc:  # noqa: BLE001
        return None, body, f"Frontmatter YAML 解析失败：{exc}"

    if not isinstance(parsed, dict):
        return None, body, "Frontmatter 顶层必须为键值对映射"
    return parsed, body, None


def _coerce_date(value: Any) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        raw = value.strip()
        try:
            return datetime.date.fromisoformat(raw[:10]) if len(raw) >= 10 else None
        except ValueError:
            return None
    return None


def _yaml_scalar(value: str) -> str:
    if any(ch in value for ch in (":", "#", '"', "'", "\n", "[", "]", "{", "}")):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def create_post(
    repo_root: Path,
    slug: str,
    *,
    title: str | None = None,
    description: str | None = None,
    published: str | None = None,
    updated: str | None = None,
    author: str | None = None,
    tags: list[str] | None = None,
    featured: bool = False,
    with_images_dir: bool = False,
) -> CommandResult:
    """Create src/content/posts/<slug>/index.md (and optional images dir) without overwriting."""
    try:
        clean_slug = validate_slug(slug)
    except ValueError as exc:
        return CommandResult(
            ok=False,
            summary=f"参数错误：{exc}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "slug", "message": str(exc)}],
        )

    pub_str = published or datetime.date.today().isoformat()
    pub_date = _coerce_date(pub_str)
    if pub_date is None:
        return CommandResult(
            ok=False,
            summary=f"无效发布日期 `{pub_str}`；请使用 YYYY-MM-DD 格式。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "published", "message": f"无效日期：{pub_str}"}],
        )

    upd_date: datetime.date | None = None
    if updated:
        upd_date = _coerce_date(updated)
        if upd_date is None or upd_date < pub_date:
            return CommandResult(
                ok=False,
                summary=f"无效更新日期 `{updated}`（需为 YYYY-MM-DD 且不早于 published）。",
                exit_code=EXIT_USAGE_OR_PREREQ,
                errors=[{"check": "updated", "message": f"无效 updated：{updated}"}],
            )

    posts_root = (repo_root / "src" / "content" / "posts").resolve()
    post_dir = (posts_root / clean_slug).resolve()
    try:
        post_dir.relative_to(posts_root)
    except ValueError:
        return CommandResult(
            ok=False,
            summary=f"非法路径：{slug}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "slug", "message": "拒绝路径穿越。"}],
        )

    index_md = post_dir / "index.md"
    if post_dir.exists() or index_md.exists():
        return CommandResult(
            ok=False,
            summary=f"文章目录已存在，拒绝覆盖：`src/content/posts/{clean_slug}/`",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "post_exists", "status": "failed", "slug": clean_slug}],
            errors=[
                {
                    "check": "post_exists",
                    "message": f"目标 `{post_dir}` 已存在，不会覆盖已有文章。",
                    "next_step": "请更换新的 slug 或直接编辑已有文章。",
                }
            ],
        )

    clean_tags: list[str] = []
    if tags:
        for raw in tags:
            for part in raw.split(","):
                t = part.strip()
                if t and t not in clean_tags:
                    clean_tags.append(t)

    post_title = title or clean_slug.replace("-", " ").title()
    post_desc = description or "在这里填写一句话摘要，会显示在首页列表与 RSS 中。"

    fm_lines = [
        "---",
        f"title: {_yaml_scalar(post_title)}",
        f"description: {_yaml_scalar(post_desc)}",
        f"published: {pub_date.isoformat()}",
    ]
    if upd_date is not None:
        fm_lines.append(f"updated: {upd_date.isoformat()}")
    if author:
        fm_lines.append(f"author: {_yaml_scalar(author)}")
    if clean_tags:
        fm_lines.append("tags:")
        for t in clean_tags:
            fm_lines.append(f"  - {_yaml_scalar(t)}")
    else:
        fm_lines.append("tags: []")
    if featured:
        fm_lines.append("featured: true")
    fm_lines.append("---")

    body = (
        "\n".join(fm_lines)
        + "\n\n## 引言\n\n在这里开始正文。配图放到当前目录并用 `./image.png` 相对路径引用。\n"
    )

    post_dir.mkdir(parents=True, exist_ok=False)
    index_md.write_text(body, encoding="utf-8")

    artifacts = [{"type": "post_markdown", "path": str(index_md)}]
    created_images_dir: str | None = None
    if with_images_dir:
        img_dir = post_dir / "images"
        img_dir.mkdir(parents=True, exist_ok=True)
        created_images_dir = str(img_dir)
        artifacts.append({"type": "images_dir", "path": created_images_dir})

    rel_md = index_md.relative_to(repo_root.resolve()).as_posix()
    return CommandResult(
        ok=True,
        summary=f"已创建文章模板：`{rel_md}`（预期访问路径：`/posts/{clean_slug}/`）",
        exit_code=EXIT_OK,
        checks=[{"name": "post_create", "status": "passed", "slug": clean_slug}],
        artifacts=artifacts,
        data={
            "slug": clean_slug,
            "path": str(index_md),
            "rel_path": rel_md,
            "images_dir": created_images_dir,
            "url_path": f"/posts/{clean_slug}/",
        },
    )


def _known_static_routes(repo_root: Path, slugs: set[str], tag_slugs: set[str]) -> set[str]:
    routes = {"/", "/posts/", "/tags/", "/about/", "/rss.xml"}
    if (repo_root / "src" / "pages" / "lake.astro").is_file() or (
        repo_root / "src" / "pages" / "lake" / "index.astro"
    ).is_file():
        routes.add("/lake/")
    for s in slugs:
        routes.add(f"/posts/{s}/")
    for ts in tag_slugs:
        routes.add(f"/tags/{ts}/")
    return routes


def check_posts(
    repo_root: Path,
    *,
    base_url: str = DEFAULT_PREVIEW_URL,
    expected_site_url: str = DEFAULT_EXPECTED_SITE_URL,
    own_domains: list[str] | None = None,
    offline: bool = False,
    require_live: bool = False,
) -> CommandResult:
    """Validate all Markdown posts (frontmatter, dates, tags, links, anchors, images, live URL/RSS)."""
    root = repo_root.resolve()
    posts_dir = root / "src" / "content" / "posts"
    if not posts_dir.is_dir():
        return CommandResult(
            ok=False,
            summary="未找到文章目录 `src/content/posts/`。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "posts_dir", "message": f"目录不存在：{posts_dir}"}],
        )

    own_host_set = {
        "localhost",
        "127.0.0.1",
        *(urllib.parse.urlparse(expected_site_url).hostname or "" for _ in (0,)),
        *(d.strip().lower() for d in (own_domains or []) if d.strip()),
    }
    own_host_set.discard("")

    # Pass 1: discover all post directories, validate slugs & frontmatter, collect tags
    post_records: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    valid_slugs: set[str] = set()
    all_tag_slugs: set[str] = set()

    for entry in sorted(posts_dir.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_file():
            issues.append(
                {
                    "check": "post_structure",
                    "file": entry.relative_to(root).as_posix(),
                    "message": f"文章必须放在 `<slug>/index.md` 目录中，发现散落文件 `{entry.name}`",
                }
            )
            continue
        if not entry.is_dir():
            continue

        slug = entry.name
        try:
            validate_slug(slug)
        except ValueError as exc:
            issues.append(
                {
                    "check": "slug",
                    "file": entry.relative_to(root).as_posix(),
                    "message": str(exc),
                }
            )

        md_path = entry / "index.md"
        if not md_path.is_file():
            issues.append(
                {
                    "check": "post_structure",
                    "file": entry.relative_to(root).as_posix(),
                    "message": f"文章目录 `src/content/posts/{slug}/` 缺少 `index.md`",
                }
            )
            continue

        valid_slugs.add(slug)
        rel_md = md_path.relative_to(root).as_posix()
        raw_text = md_path.read_text(encoding="utf-8", errors="replace")
        fm, body, fm_err = _parse_frontmatter(raw_text)
        if fm_err or fm is None:
            issues.append(
                {"check": "frontmatter", "file": rel_md, "message": fm_err or "Frontmatter 无效"}
            )
            fm = {}

        # Required fields: title, description, published
        for req_key in ("title", "description"):
            val = fm.get(req_key)
            if not isinstance(val, str) or not val.strip():
                issues.append(
                    {
                        "check": "frontmatter",
                        "file": rel_md,
                        "message": f"Frontmatter 缺少必填字段 `{req_key}` 或为空",
                    }
                )

        pub_date = _coerce_date(fm.get("published"))
        if pub_date is None:
            issues.append(
                {
                    "check": "frontmatter_date",
                    "file": rel_md,
                    "message": f"Frontmatter `published` 缺失或日期格式非法（实际：{fm.get('published')!r}）",
                }
            )

        if "updated" in fm and fm["updated"] is not None:
            upd_date = _coerce_date(fm["updated"])
            if upd_date is None:
                issues.append(
                    {
                        "check": "frontmatter_date",
                        "file": rel_md,
                        "message": f"Frontmatter `updated` 日期格式非法（实际：{fm.get('updated')!r}）",
                    }
                )
            elif pub_date is not None and upd_date < pub_date:
                issues.append(
                    {
                        "check": "frontmatter_date",
                        "file": rel_md,
                        "message": f"`updated`（{upd_date}）早于 `published`（{pub_date}）",
                    }
                )

        if "author" in fm and fm["author"] is not None:
            if not isinstance(fm["author"], str) or not fm["author"].strip():
                issues.append(
                    {"check": "frontmatter", "file": rel_md, "message": "`author` 必须为非空字符串"}
                )

        if "featured" in fm and not isinstance(fm["featured"], bool):
            issues.append(
                {"check": "frontmatter", "file": rel_md, "message": "`featured` 必须为布尔值"}
            )

        tags_raw = fm.get("tags", [])
        if tags_raw is None:
            tags_raw = []
        if not isinstance(tags_raw, list):
            issues.append(
                {"check": "frontmatter_tags", "file": rel_md, "message": "`tags` 必须为字符串列表"}
            )
            tags_raw = []
        else:
            seen_tags: set[str] = set()
            for t in tags_raw:
                if not isinstance(t, str) or not t.strip():
                    issues.append(
                        {
                            "check": "frontmatter_tags",
                            "file": rel_md,
                            "message": "`tags` 中包含空标签",
                        }
                    )
                    continue
                ts = _tag_slug(t)
                if ts in seen_tags:
                    issues.append(
                        {
                            "check": "frontmatter_tags",
                            "file": rel_md,
                            "message": f"`tags` 存在重复标签 `{t}`",
                        }
                    )
                seen_tags.add(ts)
                all_tag_slugs.add(ts)

        post_records.append(
            {
                "slug": slug,
                "path": md_path,
                "rel_path": rel_md,
                "title": fm.get("title", ""),
                "published": pub_date.isoformat() if pub_date else None,
                "tags": tags_raw,
                "body": body,
            }
        )

    known_routes = _known_static_routes(root, valid_slugs, all_tag_slugs)

    # Pass 2: parse Markdown body (skipping code fences & inline code) for headings, links, images, anchors
    total_external_links = 0
    total_images = 0
    for rec in post_records:
        md_path: Path = rec["path"]
        rel_md: str = rec["rel_path"]
        body_lines = rec["body"].splitlines()

        anchors: set[str] = set()
        slug_counts: dict[str, int] = {}
        links_found: list[tuple[int, bool, str]] = []

        in_fence = False
        for lineno, line in enumerate(body_lines, start=1):
            if _FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue

            h_match = _HEADING_RE.match(line)
            if h_match:
                anchors.add(_github_slugify(h_match.group(2), slug_counts))

            for html_id in _HTML_ID_RE.findall(line):
                anchors.add(html_id)

            clean_line = _INLINE_CODE_RE.sub("", line)
            for bang, _label, target in _MD_LINK_RE.findall(clean_line):
                links_found.append((lineno, bang == "!", target.strip().strip("<>")))

        for lineno, is_img, href in links_found:
            if not href or href.startswith(("mailto:", "tel:", "data:")):
                continue

            # External vs hardcoded own-site domain
            if href.startswith(("http://", "https://")):
                if _DRIVE_URL_RE.match(href):
                    issues.append(
                        {
                            "check": "post_link",
                            "file": rel_md,
                            "line": lineno,
                            "message": f"`{rel_md}:{lineno}` 禁止直接引用 Google Drive 链接：{href}",
                        }
                    )
                    continue
                parsed_u = urllib.parse.urlparse(href)
                host = (parsed_u.hostname or "").lower()
                if _LOCALHOST_URL_RE.match(href) or host in own_host_set:
                    issues.append(
                        {
                            "check": "post_hardcoded_domain",
                            "file": rel_md,
                            "line": lineno,
                            "message": f"`{rel_md}:{lineno}` 硬编码了本站/本地地址 `{href}`，请改用相对路径",
                        }
                    )
                else:
                    total_external_links += 1
                continue

            # Same-page anchor
            if href.startswith("#"):
                anchor_id = urllib.parse.unquote(href[1:])
                if anchor_id not in anchors:
                    issues.append(
                        {
                            "check": "post_anchor",
                            "file": rel_md,
                            "line": lineno,
                            "message": f"`{rel_md}:{lineno}` 站内锚点 `#{anchor_id}` 未匹配本篇任何标题",
                        }
                    )
                continue

            # Split query/fragment
            path_part = href.split("#", 1)[0].split("?", 1)[0]
            if is_img:
                total_images += 1
                if path_part.startswith("/"):
                    target_file = (root / "public" / path_part.lstrip("/")).resolve()
                else:
                    target_file = (md_path.parent / path_part).resolve()
                try:
                    target_file.relative_to(root)
                except ValueError:
                    issues.append(
                        {
                            "check": "post_image",
                            "file": rel_md,
                            "line": lineno,
                            "message": f"`{rel_md}:{lineno}` 图片路径越出仓库目录：{href}",
                        }
                    )
                    continue
                if not target_file.is_file():
                    issues.append(
                        {
                            "check": "post_image",
                            "file": rel_md,
                            "line": lineno,
                            "message": f"`{rel_md}:{lineno}` 引用的图片文件不存在：{href}",
                        }
                    )
                elif target_file.stat().st_size > MAX_IMAGE_BYTES:
                    issues.append(
                        {
                            "check": "post_image_size",
                            "file": rel_md,
                            "line": lineno,
                            "message": f"`{rel_md}:{lineno}` 图片超过 1 MiB 限制：{href}",
                        }
                    )
                continue

            # Internal page link (relative or root-relative)
            resolved_url = urllib.parse.urljoin(f"/posts/{rec['slug']}/", path_part)
            norm_route = (
                resolved_url
                if resolved_url.endswith("/") or "." in Path(resolved_url).name
                else resolved_url + "/"
            )
            decoded_route = urllib.parse.unquote(norm_route)
            if norm_route not in known_routes and decoded_route not in known_routes:
                # Also check if it points to a static file in public/ or local post directory
                static_pub = root / "public" / decoded_route.lstrip("/")
                local_file = (md_path.parent / path_part).resolve()
                if not static_pub.is_file() and not local_file.is_file():
                    issues.append(
                        {
                            "check": "post_link",
                            "file": rel_md,
                            "line": lineno,
                            "message": f"`{rel_md}:{lineno}` 站内链接目标不存在：{href}（解析为 {decoded_route}）",
                        }
                    )

    checks: list[dict[str, Any]] = [
        {
            "name": "posts_static_validation",
            "status": "passed" if not issues else "failed",
            "posts_checked": len(post_records),
            "images_checked": total_images,
            "external_links_seen": total_external_links,
            "issue_count": len(issues),
        }
    ]

    # Pass 3: live generated URLs and RSS coverage (when preview is reachable)
    live_checked = False
    if not offline:
        base = base_url.rstrip("/")
        rss_status, _, rss_body, rss_err = _fetch_url(f"{base}/rss.xml", timeout=4.0)
        if rss_err is not None or rss_status is None:
            if require_live:
                issues.append(
                    {
                        "check": "live_preview",
                        "file": base,
                        "message": f"无法连接本地预览 {base}（{rss_err}），无法校验生成的 URL 与 RSS",
                    }
                )
                checks.append({"name": "posts_live_url_and_rss", "status": "failed", "url": base})
            else:
                checks.append(
                    {
                        "name": "posts_live_url_and_rss",
                        "status": "skipped",
                        "reason": f"本地预览 {base} 未运行，已跳过在线 URL 与 RSS 校验",
                    }
                )
        else:
            live_checked = True
            live_issues_before = len(issues)
            rss_links: set[str] = set()
            if rss_status != 200:
                issues.append(
                    {
                        "check": "live_rss",
                        "file": "/rss.xml",
                        "message": f"RSS 返回 HTTP {rss_status}",
                    }
                )
            else:
                try:
                    rss_root = ET.fromstring(rss_body)
                    for item in rss_root.findall("./channel/item"):
                        link_el = item.find("link")
                        if link_el is not None and link_el.text:
                            rss_links.add(link_el.text.strip())
                except ET.ParseError as exc:
                    issues.append(
                        {
                            "check": "live_rss",
                            "file": "/rss.xml",
                            "message": f"RSS XML 解析失败：{exc}",
                        }
                    )

            expected_prefix = expected_site_url.rstrip("/")
            for rec in post_records:
                slug = rec["slug"]
                page_url = f"{base}/posts/{urllib.parse.quote(slug)}/"
                st, ctype, body_bytes, err = _fetch_url(page_url, timeout=6.0)
                if (
                    err is not None
                    or st != 200
                    or "text/html" not in ctype.lower()
                    or not body_bytes
                ):
                    issues.append(
                        {
                            "check": "live_post_url",
                            "file": rec["rel_path"],
                            "message": f"生成文章页校验失败：{page_url}（status={st}, err={err}）",
                        }
                    )
                expected_rss_link = f"{expected_prefix}/posts/{urllib.parse.quote(slug)}/"
                if rss_links and expected_rss_link not in rss_links:
                    issues.append(
                        {
                            "check": "live_rss",
                            "file": rec["rel_path"],
                            "message": f"RSS 中未收录文章 `{slug}`（预期链接 {expected_rss_link}）",
                        }
                    )

            checks.append(
                {
                    "name": "posts_live_url_and_rss",
                    "status": "passed" if len(issues) == live_issues_before else "failed",
                    "base_url": base,
                    "rss_items": len(rss_links),
                }
            )
    else:
        checks.append(
            {"name": "posts_live_url_and_rss", "status": "skipped", "reason": "已指定 --offline"}
        )

    ok = len(issues) == 0
    errors = [
        {
            "check": iss["check"],
            "file": iss["file"],
            "line": iss.get("line"),
            "message": iss["message"],
        }
        for iss in issues
    ]
    live_note = "（含在线 URL 与 RSS 校验）" if live_checked else "（仅静态校验）"
    summary = (
        f"文章检查通过：共 {len(post_records)} 篇，图片 {total_images} 张、外链 {total_external_links} 处 {live_note}"
        if ok
        else f"文章检查发现 {len(issues)} 项问题（共扫描 {len(post_records)} 篇）"
    )
    return CommandResult(
        ok=ok,
        summary=summary,
        exit_code=EXIT_OK if ok else EXIT_FAIL,
        checks=checks,
        errors=errors,
        data={
            "posts_checked": len(post_records),
            "slugs": [r["slug"] for r in post_records],
            "images_checked": total_images,
            "external_links_seen": total_external_links,
            "live_checked": live_checked,
            "issues": issues,
        },
    )


def preview_post(
    repo_root: Path,
    slug: str,
    *,
    base_url: str = DEFAULT_PREVIEW_URL,
    expected_site_url: str = DEFAULT_EXPECTED_SITE_URL,
    rebuild: bool = True,
) -> CommandResult:
    """Preview a specific post via Docker preview and verify its generated URL & RSS entry."""
    try:
        clean_slug = validate_slug(slug)
    except ValueError as exc:
        return CommandResult(
            ok=False,
            summary=f"参数错误：{exc}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "slug", "message": str(exc)}],
        )

    post_md = repo_root / "src" / "content" / "posts" / clean_slug / "index.md"
    if not post_md.is_file():
        return CommandResult(
            ok=False,
            summary=f"未找到文章：`src/content/posts/{clean_slug}/index.md`",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "post_exists", "message": f"文章 `{clean_slug}` 不存在。"}],
        )

    if rebuild:
        start_res = preview_start(repo_root, base_url=base_url, expected_site_url=expected_site_url)
        if not start_res.ok:
            return start_res

    post_url = f"{base_url.rstrip('/')}/posts/{urllib.parse.quote(clean_slug)}/"
    status, ctype, body, err = _fetch_url(post_url, timeout=10.0)
    ok = err is None and status == 200 and "text/html" in ctype.lower() and len(body) > 0
    if not ok:
        return CommandResult(
            ok=False,
            summary=f"文章预览地址不可访问：{post_url}（status={status}, err={err}）",
            exit_code=EXIT_FAIL,
            checks=[{"name": "post_preview_url", "status": "failed", "url": post_url}],
            errors=[
                {
                    "check": "post_preview_url",
                    "message": f"访问 {post_url} 失败（status={status}, err={err}）",
                    "next_step": "请先运行 `./scripts/blog post check` 排查 Frontmatter 与链接问题。",
                }
            ],
        )

    return CommandResult(
        ok=True,
        summary=f"文章预览已就绪：{post_url}",
        exit_code=EXIT_OK,
        checks=[
            {"name": "post_preview_url", "status": "passed", "url": post_url, "http_status": status}
        ],
        data={"slug": clean_slug, "url": post_url, "rebuilt": rebuild},
    )


def format_post_text(result: CommandResult, *, action: str, verbose: bool = False) -> str:
    lines = [result.summary]
    if action == "new" and result.ok and result.data:
        lines.append(f"  文件：{result.data['path']}")
        if result.data.get("images_dir"):
            lines.append(f"  配图目录：{result.data['images_dir']}")
        lines.append(
            f"  下一步：编辑文章后运行 `./scripts/blog post check` 与 `./scripts/blog post preview {result.data['slug']}`"
        )
    elif action == "preview" and result.ok and result.data:
        lines.append(f"  访问地址：{result.data['url']}")
    if verbose and result.checks:
        lines.append("  检查明细：")
        for chk in result.checks:
            extra = chk.get("reason") or chk.get("url") or ""
            suffix = f" ({extra})" if extra else ""
            lines.append(
                f"    - [{chk.get('status', 'unknown')}] {chk.get('name', 'check')}{suffix}"
            )
    if result.errors:
        lines.append("  问题详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")
    return "\n".join(lines)

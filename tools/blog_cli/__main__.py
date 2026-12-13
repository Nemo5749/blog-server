"""Entry point for `python -m tools.blog_cli` and `scripts/blog`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from . import __version__
from .common import (
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    add_output_flags,
    emit_json,
    find_repo_root,
    resolve_output_options,
)
from .preview import (
    DEFAULT_EXPECTED_SITE_URL,
    DEFAULT_PREVIEW_URL,
    format_preview_text,
    preview_check,
    preview_logs,
    preview_restart,
    preview_start,
    preview_stats,
    preview_stop,
)
from .status import collect_status, format_status_text


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="blog",
        description="小组博客本地开发与运维 CLI（T1–T2：状态、Docker 预览、截图与交互测试）",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    add_output_flags(parser)

    subparsers = parser.add_subparsers(dest="command", metavar="<command>")

    # status
    status_parser = subparsers.add_parser(
        "status",
        help="汇总分支、工作区改动、上游差异、Docker 预览、最新存档与待验收状态",
    )
    add_output_flags(status_parser)

    # preview
    preview_parser = subparsers.add_parser(
        "preview",
        help="管理本地 Docker 预览容器（默认构建启动并执行页面/RSS/资源健康检查）",
    )
    add_output_flags(preview_parser)
    preview_parser.add_argument(
        "--base-url",
        default=DEFAULT_PREVIEW_URL,
        help=f"健康检查目标地址（默认 {DEFAULT_PREVIEW_URL}）",
    )
    preview_parser.add_argument(
        "--site-url",
        default=DEFAULT_EXPECTED_SITE_URL,
        help=f"预期 RSS 站点地址（默认 {DEFAULT_EXPECTED_SITE_URL}）",
    )

    preview_sub = preview_parser.add_subparsers(dest="preview_action", metavar="<action>")

    p_start = preview_sub.add_parser("start", help="复用 scripts/test-local.sh 构建启动并验收预览")
    add_output_flags(p_start)
    p_start.add_argument("--base-url", default=argparse.SUPPRESS, help="健康检查目标地址")
    p_start.add_argument("--site-url", default=argparse.SUPPRESS, help="预期 RSS 站点地址")
    p_start.add_argument(
        "--timeout", type=float, default=300.0, help="构建启动超时秒数（默认 300）"
    )

    p_stop = preview_sub.add_parser("stop", help="仅停止目标预览容器 team-blog-local")
    add_output_flags(p_stop)

    p_restart = preview_sub.add_parser(
        "restart", help="重启预览容器并执行健康检查（--rebuild 可重建）"
    )
    add_output_flags(p_restart)
    p_restart.add_argument("--rebuild", action="store_true", help="重新构建镜像并重建容器")
    p_restart.add_argument("--base-url", default=argparse.SUPPRESS, help="健康检查目标地址")
    p_restart.add_argument("--site-url", default=argparse.SUPPRESS, help="预期 RSS 站点地址")

    p_logs = preview_sub.add_parser("logs", help="只读查看 team-blog-local 容器日志")
    add_output_flags(p_logs)
    p_logs.add_argument("--tail", type=int, default=50, help="读取最近日志行数（默认 50）")
    p_logs.add_argument(
        "--since", default=None, help="仅查看指定时间以来的日志（透传给 docker logs --since）"
    )

    p_stats = preview_sub.add_parser("stats", help="单次采样 team-blog-local 内存与资源占用")
    add_output_flags(p_stats)

    p_check = preview_sub.add_parser("check", help="只读执行预览页面、RSS 与静态资源健康检查")
    add_output_flags(p_check)
    p_check.add_argument("--base-url", default=argparse.SUPPRESS, help="健康检查目标地址")
    p_check.add_argument("--site-url", default=argparse.SUPPRESS, help="预期 RSS 站点地址")

    # screenshot (lazy-loaded Playwright)
    shot_parser = subparsers.add_parser(
        "screenshot",
        help="自动采集可重复页面截图（默认首页与文章页的桌面/手机、日/夜）",
    )
    add_output_flags(shot_parser)
    shot_parser.add_argument(
        "page",
        nargs="?",
        default=None,
        help="单页目标：home、lake、article、posts、tags、about 或 /path/（省略时按矩阵采集）",
    )
    shot_parser.add_argument(
        "--all",
        action="store_true",
        dest="all_mode",
        help="扩展到关于页、标签页及 7 档完整视口矩阵",
    )
    shot_parser.add_argument(
        "--theme",
        default="both",
        choices=["light", "dark", "both"],
        help="主题选择（默认 both）",
    )
    shot_parser.add_argument(
        "--viewport",
        action="append",
        dest="viewports",
        default=None,
        help="视口预设（small-mobile/mobile/tablet/laptop/desktop/fhd/wide）或 WxH，可重复指定",
    )
    shot_parser.add_argument(
        "--mobile", action="store_true", help="快捷指定标准手机视口（390×844）"
    )
    shot_parser.add_argument("--desktop", action="store_true", help="快捷指定桌面视口（1440×960）")
    shot_parser.add_argument("--slug", default=None, help="当目标为 article 时指定文章 slug")
    shot_parser.add_argument(
        "--base-url",
        default=DEFAULT_PREVIEW_URL,
        help=f"目标预览地址（默认 {DEFAULT_PREVIEW_URL}）",
    )
    shot_parser.add_argument(
        "-o",
        "--output-dir",
        default=None,
        help="自定义输出目录（默认写入 ../blog-reports/<run-id>/，不覆盖已有文件）",
    )
    shot_parser.add_argument(
        "--viewport-only",
        action="store_true",
        help="仅截取首屏视口而非整页长图",
    )

    # ui (lazy-loaded Playwright)
    ui_parser = subparsers.add_parser(
        "ui",
        help="浏览器交互、响应式与组件自动化测试",
    )
    add_output_flags(ui_parser)
    ui_sub = ui_parser.add_subparsers(dest="ui_action", metavar="<action>")
    ui_test_parser = ui_sub.add_parser(
        "test",
        help="运行浏览器交互与响应式测试（all / core / responsive / music / soup）",
    )
    add_output_flags(ui_test_parser)
    ui_test_parser.add_argument(
        "suite",
        nargs="?",
        default="all",
        choices=["all", "core", "responsive", "music", "soup"],
        help="测试套件（默认 all）",
    )
    ui_test_parser.add_argument(
        "--base-url",
        default=DEFAULT_PREVIEW_URL,
        help=f"目标预览地址（默认 {DEFAULT_PREVIEW_URL}）",
    )
    ui_test_parser.add_argument(
        "--page",
        action="append",
        dest="pages",
        default=None,
        help="限定 responsive 套件检查的页面（可重复指定，支持 /path/）",
    )
    ui_test_parser.add_argument(
        "--viewport",
        action="append",
        dest="viewports",
        default=None,
        help="限定 responsive 套件检查的视口（可重复指定）",
    )
    ui_test_parser.add_argument("--slug", default=None, help="指定测试文章 slug")
    ui_test_parser.add_argument(
        "-o",
        "--output-dir",
        default=None,
        help="自定义测试报告与失败截图目录（默认 ../blog-reports/<run-id>/）",
    )

    return parser


def _render_and_exit(
    result: CommandResult,
    *,
    as_json: bool,
    render_text: Callable[[], str],
) -> int:
    if as_json:
        emit_json(result)
    else:
        stream = sys.stdout if result.ok else sys.stderr
        stream.write(render_text().rstrip() + "\n")
    return result.exit_code


def main(argv: Sequence[str] | None = None, *, repo_root: Path | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else EXIT_USAGE_OR_PREREQ
        return code

    if not args.command:
        parser.print_help()
        return EXIT_OK

    mode, as_json = resolve_output_options(args)
    verbose = mode == "verbose"
    root = (repo_root or find_repo_root()).resolve()

    if args.command == "status":
        result = collect_status(root)
        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_status_text(result, verbose=verbose),
        )

    if args.command == "preview":
        action = args.preview_action or "start"
        base_url = getattr(args, "base_url", DEFAULT_PREVIEW_URL)
        site_url = getattr(args, "site_url", DEFAULT_EXPECTED_SITE_URL)

        if action == "start":
            timeout = getattr(args, "timeout", 300.0)
            result = preview_start(
                root,
                base_url=base_url,
                expected_site_url=site_url,
                timeout=timeout,
            )
        elif action == "stop":
            result = preview_stop(root)
        elif action == "restart":
            result = preview_restart(
                root,
                rebuild=bool(getattr(args, "rebuild", False)),
                base_url=base_url,
                expected_site_url=site_url,
            )
        elif action == "logs":
            result = preview_logs(
                root,
                tail=int(getattr(args, "tail", 50)),
                since=getattr(args, "since", None),
            )
        elif action == "stats":
            result = preview_stats(root)
        elif action == "check":
            result = preview_check(
                root,
                base_url=base_url,
                expected_site_url=site_url,
            )
        else:
            parser.error(f"未知的 preview 子命令：{action}")
            return EXIT_USAGE_OR_PREREQ

        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_preview_text(result, action=action, verbose=verbose),
        )

    if args.command == "screenshot":
        from .screenshot import capture_screenshots, format_screenshot_text

        result = capture_screenshots(
            root,
            base_url=args.base_url,
            page=args.page,
            all_mode=bool(args.all_mode),
            theme=args.theme,
            viewports=args.viewports,
            mobile=bool(args.mobile),
            desktop=bool(args.desktop),
            slug=args.slug,
            output_dir=Path(args.output_dir) if args.output_dir else None,
            full_page=not bool(args.viewport_only),
        )
        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_screenshot_text(result, verbose=verbose),
        )

    if args.command == "ui":
        if args.ui_action == "test":
            from .ui_test import format_ui_test_text, run_ui_tests

            result = run_ui_tests(
                root,
                suite=args.suite,
                base_url=args.base_url,
                pages=args.pages,
                viewports=args.viewports,
                slug=args.slug,
                output_dir=Path(args.output_dir) if args.output_dir else None,
            )
            return _render_and_exit(
                result,
                as_json=as_json,
                render_text=lambda: format_ui_test_text(result, verbose=verbose),
            )
        parser.parse_args(["ui", "--help"])
        return EXIT_OK

    parser.print_help()
    return EXIT_USAGE_OR_PREREQ


if __name__ == "__main__":
    raise SystemExit(main())

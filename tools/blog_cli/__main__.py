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
        description="小组博客本地开发与运维 CLI（T1：项目状态与 Docker 预览）",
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

    parser.print_help()
    return EXIT_USAGE_OR_PREREQ


if __name__ == "__main__":
    raise SystemExit(main())

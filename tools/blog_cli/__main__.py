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
        description="小组博客本地开发与运维 CLI（状态、预览、截图/交互、存档/对比、检查/素材、文章/音乐、运维与动画分析）",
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

    ui_diff_parser = ui_sub.add_parser(
        "diff",
        help="按同页面/主题/视口/渲染条件计算与基准存档的视觉差异（不自动更新基准图）",
    )
    add_output_flags(ui_diff_parser)
    ui_diff_parser.add_argument(
        "--baseline",
        required=True,
        help="基准存档 ID（位于 ../blog-archives/）或截图目录路径",
    )
    ui_diff_parser.add_argument(
        "--current",
        default=None,
        help="可选：指定当前截图目录（省略时自动按基准条件对 --base-url 截图）",
    )
    ui_diff_parser.add_argument(
        "--base-url",
        default=DEFAULT_PREVIEW_URL,
        help=f"自动截图对比时的预览地址（默认 {DEFAULT_PREVIEW_URL}）",
    )
    ui_diff_parser.add_argument(
        "--pixel-threshold",
        type=int,
        default=8,
        help="单通道像素差异阈值 0–255（默认 8）",
    )
    ui_diff_parser.add_argument(
        "--max-diff-ratio",
        type=float,
        default=None,
        help="可选：超过该差异比例（0.0–1.0）时返回非零退出码",
    )
    ui_diff_parser.add_argument(
        "-o",
        "--output-dir",
        default=None,
        help="自定义差异报告与标注图目录（默认 ../blog-reports/<run-id>/）",
    )

    # snapshot
    snap_parser = subparsers.add_parser(
        "snapshot",
        help="改版前存档（blog snapshot <name>）、列出、校验与独立只读历史预览",
    )
    add_output_flags(snap_parser)
    snap_sub = snap_parser.add_subparsers(dest="snapshot_action", metavar="<action>")

    s_create = snap_sub.add_parser(
        "create",
        help="创建改版存档（可省略 create，直接运行 blog snapshot <name>）",
    )
    add_output_flags(s_create)
    s_create.add_argument("name", help="存档名称（小写字母、数字、连字符或下划线）")
    s_create.add_argument(
        "--base-url",
        default=DEFAULT_PREVIEW_URL,
        help=f"存档截图目标预览地址（默认 {DEFAULT_PREVIEW_URL}）",
    )
    s_create.add_argument(
        "--site-source",
        default="auto",
        choices=["auto", "container", "build", "dir"],
        help="静态站点来源：auto/container（从运行中容器复制，不覆盖旧预览）、build（临时镜像独立构建）、dir（本地目录）",
    )
    s_create.add_argument(
        "--site-dir", default=None, help="当 --site-source dir 时指定静态站点目录"
    )
    s_create.add_argument(
        "--skip-screenshots",
        action="store_true",
        help="跳过截图（将明确标注存档不完整，不可作为回滚依据）",
    )

    s_list = snap_sub.add_parser("list", help="列出 ../blog-archives/ 中的全部历史存档")
    add_output_flags(s_list)

    s_verify = snap_sub.add_parser("verify", help="校验存档组成、manifest 与 SHA256SUMS 完整性")
    add_output_flags(s_verify)
    s_verify.add_argument("id", help="存档 ID 或存档目录路径")

    s_preview = snap_sub.add_parser(
        "preview",
        help="通过独立只读 Caddy 容器在回环端口（默认 127.0.0.1:18808）预览历史存档",
    )
    add_output_flags(s_preview)
    s_preview.add_argument("id", nargs="?", default=None, help="要预览的存档 ID（--stop 时可省略）")
    s_preview.add_argument(
        "--port",
        type=int,
        default=18808,
        help="回环预览端口（默认 18808，禁止使用 8080/8081）",
    )
    s_preview.add_argument("--stop", action="store_true", help="停止对应端口的历史预览容器")

    # check
    check_parser = subparsers.add_parser(
        "check",
        help="只读提交前检查（分别报告暂存区与工作区问题，--fix 显式修复工作区且不自动暂存）",
    )
    add_output_flags(check_parser)
    check_parser.add_argument("--staged", action="store_true", help="仅检查暂存区与项目规则")
    check_parser.add_argument(
        "--fix", action="store_true", help="显式自动修复工作区格式问题（返回差异，不自动暂存）"
    )

    # assets
    assets_parser = subparsers.add_parser(
        "assets",
        help="美术与媒体素材扫描、未引用排查与无损原图 WebP 优化",
    )
    add_output_flags(assets_parser)
    assets_sub = assets_parser.add_subparsers(dest="assets_action", metavar="<action>")

    a_scan = assets_sub.add_parser(
        "scan", help="检查图片尺寸格式、音视频大小、重复文件与原始素材泄漏风险"
    )
    add_output_flags(a_scan)
    a_scan.add_argument(
        "--include-ignored", action="store_true", help="同时统计已由 .gitignore 忽略的素材"
    )

    a_unused = assets_sub.add_parser(
        "unused", help="只读排查疑似未引用交付素材（保留动态引用与无法确认项）"
    )
    add_output_flags(a_unused)

    a_opt = assets_sub.add_parser(
        "optimize", help="将指定输入目录/图片转换为独立输出目录的 WebP 交付副本"
    )
    add_output_flags(a_opt)
    a_opt.add_argument(
        "-i",
        "--input",
        required=True,
        dest="input_path",
        help="输入图片文件或目录（保留原图不修改）",
    )
    a_opt.add_argument(
        "-o",
        "--output",
        required=True,
        dest="output_dir",
        help="独立输出目录（不可与输入目录相同）",
    )
    a_opt.add_argument("--quality", type=int, default=82, help="WebP 质量 1–100（默认 82）")
    a_opt.add_argument(
        "--max-width", type=int, default=None, help="可选：按比例限制最大宽度（像素）"
    )
    a_opt.add_argument("--lossless", action="store_true", help="使用无损 WebP 编码")

    # post
    post_parser = subparsers.add_parser(
        "post",
        help="Markdown 文章新建、Frontmatter/链接/锚点/RSS 校验与单篇预览",
    )
    add_output_flags(post_parser)
    post_sub = post_parser.add_subparsers(dest="post_action", metavar="<action>")

    post_new = post_sub.add_parser("new", help="创建新文章目录 src/content/posts/<slug>/index.md")
    add_output_flags(post_new)
    post_new.add_argument("slug", help="文章 slug（仅小写英文、数字与连字符）")
    post_new.add_argument("--title", default=None, help="文章标题")
    post_new.add_argument("--description", default=None, help="一句话摘要")
    post_new.add_argument("--published", default=None, help="发布日期 YYYY-MM-DD（默认今天）")
    post_new.add_argument("--updated", default=None, help="更新日期 YYYY-MM-DD（可选）")
    post_new.add_argument("--author", default=None, help="作者名（可选）")
    post_new.add_argument(
        "--tags", action="append", default=None, help="标签（可逗号分隔或重复传入）"
    )
    post_new.add_argument("--featured", action="store_true", help="标记为精选文章")
    post_new.add_argument("--with-images", action="store_true", help="同时创建配图子目录 images/")

    post_check = post_sub.add_parser(
        "check", help="检查文章 Frontmatter、图片、相对路径、锚点与 RSS 收录"
    )
    add_output_flags(post_check)
    post_check.add_argument(
        "--base-url", default=DEFAULT_PREVIEW_URL, help="在线 URL/RSS 校验预览地址"
    )
    post_check.add_argument("--site-url", default=DEFAULT_EXPECTED_SITE_URL, help="预期站点地址")
    post_check.add_argument(
        "--own-domain", action="append", default=None, help="额外视为本站硬编码域名的主机名"
    )
    post_check.add_argument(
        "--offline", action="store_true", help="仅做静态校验，跳过在线 URL/RSS 校验"
    )
    post_check.add_argument(
        "--require-live", action="store_true", help="强制要求本地预览可达并校验 URL/RSS"
    )

    post_prev = post_sub.add_parser("preview", help="复用 Docker 预览并返回指定文章地址")
    add_output_flags(post_prev)
    post_prev.add_argument("slug", help="文章 slug")
    post_prev.add_argument("--base-url", default=DEFAULT_PREVIEW_URL, help="本地预览地址")
    post_prev.add_argument(
        "--site-url", default=DEFAULT_EXPECTED_SITE_URL, help="预期 RSS 站点地址"
    )
    post_prev.add_argument("--no-build", action="store_true", help="复用已运行容器，不重新构建")

    # music
    music_parser = subparsers.add_parser(
        "music",
        help="核查山间/湖畔歌单音频、封面、时长与歌词时间轴，或安全添加有授权曲目",
    )
    add_output_flags(music_parser)
    music_sub = music_parser.add_subparsers(dest="music_action", metavar="<action>")

    m_check = music_sub.add_parser(
        "check", help="核查音频、封面、时长、体积、歌词时间轴与首曲显示一致性"
    )
    add_output_flags(m_check)

    m_add = music_sub.add_parser(
        "add", help="协助添加有发布授权的曲目（默认仅预览，--apply --license-confirmed 写入）"
    )
    add_output_flags(m_add)
    m_add.add_argument(
        "--edition", required=True, choices=["hills", "lake"], help="目标歌单：hills 或 lake"
    )
    m_add.add_argument("--title", required=True, help="曲目显示标题")
    m_add.add_argument("--audio", required=True, help="本地网页音频文件路径（须 <= 1 MiB）")
    m_add.add_argument("--cover", default=None, help="可选封面图片文件路径（须 <= 1 MiB）")
    m_add.add_argument("--artist", default=None, help="可选艺术家名称")
    m_add.add_argument("--original-title", default=None, help="可选原曲名")
    m_add.add_argument(
        "--duration", type=float, default=None, help="曲目时长（秒；省略时自动用 ffprobe 探测）"
    )
    m_add.add_argument("--lyrics", default=None, help="可选同步歌词 JSON 文件路径")
    m_add.add_argument(
        "--license-confirmed", action="store_true", help="明确确认音频/封面/歌词具备公开发布授权"
    )
    m_add.add_argument(
        "--apply", action="store_true", help="实际复制文件并写入 src/data/music/index.ts"
    )

    # ci
    ci_parser = subparsers.add_parser("ci", help="查询 GitHub Actions 构建、部署、告警与日志")
    add_output_flags(ci_parser)
    ci_sub = ci_parser.add_subparsers(dest="ci_action", metavar="<action>")

    for cname, chelp in (
        ("status", "汇总指定或最新 CI 运行的构建、推送、部署与 Slack 步骤状态"),
        ("watch", "带超时限制轮询监控 CI 运行直至结束"),
        ("warnings", "汇总 CI 作业告警与弃用警告"),
        ("logs", "读取并脱敏保存 CI 运行日志"),
    ):
        cp = ci_sub.add_parser(cname, help=chelp)
        add_output_flags(cp)
        cp.add_argument("--repo", default=None, help="GitHub 仓库 owner/name（默认从 origin 推断）")
        cp.add_argument("--branch", default=None, help="分支名（默认当前分支）")
        cp.add_argument("--commit", default=None, help="按提交 SHA 前缀筛选")
        cp.add_argument("--run-id", type=int, default=None, help="直接指定 Actions run ID")
        if cname == "status":
            cp.add_argument("--workflow", default=None, help="按 workflow 文件名或名称筛选")
        elif cname == "watch":
            cp.add_argument(
                "--timeout", type=float, default=600.0, help="最大监控超时秒数（默认 600）"
            )
            cp.add_argument("--interval", type=float, default=10.0, help="轮询间隔秒数（默认 10）")
        elif cname == "logs":
            cp.add_argument("--failed-only", action="store_true", help="仅获取失败步骤日志")
            cp.add_argument("--tail", type=int, default=60, help="摘要展示末尾行数（默认 60）")

    # audit
    audit_parser = subparsers.add_parser(
        "audit",
        help="在匹配 Dockerfile 的只读 Node 构建环境中审计锁文件（不自动升级或修改锁文件）",
    )
    add_output_flags(audit_parser)
    audit_sub = audit_parser.add_subparsers(dest="audit_action", metavar="<action>")

    aud_rep = audit_sub.add_parser("report", help="执行只读审计并保存带时间与锁文件摘要的报告")
    add_output_flags(aud_rep)
    aud_rep.add_argument("-o", "--output", default=None, help="可选：自定义报告输出文件路径")

    aud_diff = audit_sub.add_parser(
        "diff", help="对比两份已保存的审计报告（新增/已解决/严重度变化）"
    )
    add_output_flags(aud_diff)
    aud_diff.add_argument(
        "--from", dest="from_report", default=None, help="基线报告路径（默认倒数第二份）"
    )
    aud_diff.add_argument(
        "--to", dest="to_report", default=None, help="目标报告路径（默认最新一份）"
    )

    # server
    srv_parser = subparsers.add_parser("server", help="只读查看 GCP 运行态及公网域名/HTTPS 验收")
    add_output_flags(srv_parser)
    srv_sub = srv_parser.add_subparsers(dest="server_action", metavar="<action>")

    srv_st = srv_sub.add_parser(
        "status", help="经显式授权读取 GCP 内存、磁盘、Swap 与 Caddy 容器状态"
    )
    add_output_flags(srv_st)
    srv_st.add_argument("--host", default=None, help="GCP 主机（或读 GCP_SSH_HOST）")
    srv_st.add_argument("--user", default=None, help="SSH 用户名（或读 GCP_SSH_USER）")
    srv_st.add_argument(
        "--port", type=int, default=None, help="SSH 端口（默认 22 或 GCP_SSH_PORT）"
    )
    srv_st.add_argument(
        "--authorized", action="store_true", help="确认已获用户授权执行远程只读查询"
    )

    srv_ver = srv_sub.add_parser(
        "verify", help="复用 scripts/verify-domain.sh 检查 DNS/80/443/HTTPS 与 RSS"
    )
    add_output_flags(srv_ver)
    srv_ver.add_argument("domain", help="公网小写域名（不含协议与路径）")
    srv_ver.add_argument("expected_ip", nargs="?", default=None, help="可选：预期 GCP 公网 IPv4")

    # drive
    drv_parser = subparsers.add_parser(
        "drive",
        help="复用 scripts/sync-gdrive.sh 执行素材拉取与备份（默认 --dry-run，保留目标独有文件）",
    )
    add_output_flags(drv_parser)
    drv_sub = drv_parser.add_subparsers(dest="drive_action", metavar="<action>")
    for dname, dhelp in (
        ("sync", "映射 sync-gdrive.sh assets，从 Google Drive 增量拉取草稿/素材（默认 --dry-run）"),
        (
            "backup",
            "映射 sync-gdrive.sh backup，向 Google Drive 增量上传异地备份（默认 --dry-run）",
        ),
    ):
        dp = drv_sub.add_parser(dname, help=dhelp)
        add_output_flags(dp)
        dp.add_argument(
            "--dry-run", action="store_true", default=False, help="仅预演变更（默认行为）"
        )
        dp.add_argument(
            "--execute", action="store_true", default=False, help="显式授权执行实际传输"
        )
        dp.add_argument("--remote", default=None, help="可选：覆盖 Drive 远程路径")
        dp.add_argument("--local-dir", default=None, help="可选：覆盖本地目录路径")

    # motion (T7: lazy-loaded FFmpeg / OpenCV)
    mot_parser = subparsers.add_parser(
        "motion",
        help="动画抽帧、轨迹分析与关键帧/抖动对比（复用 FFmpeg、OpenCV 与 soup-pot 轨迹资料）",
    )
    add_output_flags(mot_parser)
    mot_sub = mot_parser.add_subparsers(dest="motion_action", metavar="<action>")

    m_ext = mot_sub.add_parser(
        "extract", help="按时间范围抽帧并记录帧率、时间戳、分辨率与源文件摘要"
    )
    add_output_flags(m_ext)
    m_ext.add_argument(
        "-i",
        "--input",
        required=True,
        dest="input_video",
        help="原始视频文件路径（保存在 Git 之外）",
    )
    m_ext.add_argument("--start", type=float, default=0.0, help="起始时间（秒，默认 0）")
    m_ext.add_argument("--end", type=float, default=None, help="结束时间（秒，与 --duration 互斥）")
    m_ext.add_argument("--duration", type=float, default=None, help="抽取时长（秒，与 --end 互斥）")
    m_ext.add_argument("--fps", type=float, default=None, help="输出帧率（默认沿用原片帧率）")
    m_ext.add_argument("--crop", default=None, help="可选裁剪区域 x,y,w,h")
    m_ext.add_argument(
        "--preset",
        choices=["soup-pot"],
        default=None,
        help="可选预设（soup-pot 复用 timeline.json 裁剪框）",
    )
    m_ext.add_argument(
        "-o", "--output-dir", default=None, help="输出目录（默认 ../blog-reports/<run-id>/）"
    )

    m_ana = mot_sub.add_parser(
        "analyze", help="提取或读取轨迹并标注跳点、重复帧、突变与低置信度区间"
    )
    add_output_flags(m_ana)
    m_ana.add_argument(
        "-i",
        "--input",
        default=None,
        dest="input_path",
        help="抽帧目录或轨迹 JSON（默认 assets/design/soup-pot/motion.json）",
    )
    m_ana.add_argument(
        "--jump-threshold", type=float, default=25.0, help="跳点步长阈值（px，默认 25）"
    )
    m_ana.add_argument(
        "--accel-threshold", type=float, default=20.0, help="加速度突变阈值（px/frame²，默认 20）"
    )
    m_ana.add_argument(
        "--angle-threshold", type=float, default=15.0, help="角度突变阈值（度，默认 15）"
    )
    m_ana.add_argument(
        "--min-confidence", type=float, default=0.75, help="低置信度告警阈值（默认 0.75）"
    )
    m_ana.add_argument(
        "-o", "--output-dir", default=None, help="报告输出目录（默认 ../blog-reports/<run-id>/）"
    )

    m_cmp = mot_sub.add_parser(
        "compare", help="统一时间轴与比例，输出关键帧对照、轨迹差异与疑似抖动位置"
    )
    add_output_flags(m_cmp)
    m_cmp.add_argument(
        "--reference", default=None, help="参考轨迹 JSON（默认 assets/design/soup-pot/motion.json）"
    )
    m_cmp.add_argument(
        "--candidate",
        default=None,
        help="候选轨迹 JSON（默认 assets/design/soup-pot/playback.json）",
    )
    m_cmp.add_argument("--samples", type=int, default=100, help="统一时间轴采样点数（默认 100）")
    m_cmp.add_argument(
        "--jitter-threshold", type=float, default=8.0, help="疑似抖动阈值（px，默认 8）"
    )
    m_cmp.add_argument(
        "-o", "--output-dir", default=None, help="对比报告目录（默认 ../blog-reports/<run-id>/）"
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


def _normalize_argv(argv: Sequence[str] | None) -> list[str]:
    raw = list(sys.argv[1:] if argv is None else argv)
    # Allow shorthand `blog snapshot <name>` in addition to `blog snapshot create <name>`.
    for idx, token in enumerate(raw):
        if token.startswith("-"):
            continue
        if token == "snapshot":
            sub_idx = idx + 1
            while sub_idx < len(raw) and raw[sub_idx] in {"--brief", "--verbose", "--json"}:
                sub_idx += 1
            if sub_idx < len(raw):
                nxt = raw[sub_idx]
                if not nxt.startswith("-") and nxt not in {"create", "list", "verify", "preview"}:
                    raw.insert(sub_idx, "create")
        break
    return raw


def main(argv: Sequence[str] | None = None, *, repo_root: Path | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(_normalize_argv(argv))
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
        if args.ui_action == "diff":
            from .ui_diff import format_ui_diff_text, run_ui_diff

            result = run_ui_diff(
                root,
                baseline=args.baseline,
                current=args.current,
                base_url=args.base_url,
                pixel_threshold=int(args.pixel_threshold),
                max_diff_ratio=args.max_diff_ratio,
                output_dir=Path(args.output_dir) if args.output_dir else None,
            )
            return _render_and_exit(
                result,
                as_json=as_json,
                render_text=lambda: format_ui_diff_text(result, verbose=verbose),
            )
        parser.parse_args(["ui", "--help"])
        return EXIT_OK

    if args.command == "snapshot":
        from .snapshot import (
            create_snapshot,
            format_snapshot_text,
            list_snapshots,
            preview_snapshot,
            verify_snapshot,
        )

        action = args.snapshot_action
        if action == "create":
            result = create_snapshot(
                root,
                args.name,
                base_url=args.base_url,
                site_source=args.site_source,
                site_dir=Path(args.site_dir) if args.site_dir else None,
                skip_screenshots=bool(args.skip_screenshots),
            )
        elif action == "list":
            result = list_snapshots(root)
        elif action == "verify":
            result = verify_snapshot(root, args.id)
        elif action == "preview":
            result = preview_snapshot(
                root,
                args.id,
                port=int(args.port),
                stop=bool(args.stop),
            )
        else:
            parser.parse_args(["snapshot", "--help"])
            return EXIT_OK

        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_snapshot_text(result, action=action, verbose=verbose),
        )

    if args.command == "check":
        from .check import format_check_text, run_preflight_check

        result = run_preflight_check(
            root,
            staged_only=bool(args.staged),
            fix=bool(args.fix),
        )
        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_check_text(result, verbose=verbose),
        )

    if args.command == "assets":
        from .assets import (
            find_unused_assets,
            format_assets_text,
            optimize_assets,
            scan_assets,
        )

        action = args.assets_action
        if action == "scan":
            result = scan_assets(root, include_ignored=bool(args.include_ignored))
        elif action == "unused":
            result = find_unused_assets(root)
        elif action == "optimize":
            result = optimize_assets(
                input_path=Path(args.input_path),
                output_dir=Path(args.output_dir),
                quality=int(args.quality),
                max_width=args.max_width,
                lossless=bool(args.lossless),
            )
        else:
            parser.parse_args(["assets", "--help"])
            return EXIT_OK

        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_assets_text(result, action=action, verbose=verbose),
        )

    if args.command == "post":
        from .post import check_posts, create_post, format_post_text, preview_post

        action = args.post_action
        if action == "new":
            result = create_post(
                root,
                args.slug,
                title=args.title,
                description=args.description,
                published=args.published,
                updated=args.updated,
                author=args.author,
                tags=args.tags,
                featured=bool(args.featured),
                with_images_dir=bool(args.with_images),
            )
        elif action == "check":
            result = check_posts(
                root,
                base_url=args.base_url,
                expected_site_url=args.site_url,
                own_domains=args.own_domain,
                offline=bool(args.offline),
                require_live=bool(args.require_live),
            )
        elif action == "preview":
            result = preview_post(
                root,
                args.slug,
                base_url=args.base_url,
                expected_site_url=args.site_url,
                rebuild=not bool(args.no_build),
            )
        else:
            parser.parse_args(["post", "--help"])
            return EXIT_OK

        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_post_text(result, action=action, verbose=verbose),
        )

    if args.command == "music":
        from .music import add_music_track, check_music, format_music_text

        action = args.music_action
        if action == "check":
            result = check_music(root)
        elif action == "add":
            result = add_music_track(
                root,
                edition=args.edition,
                title=args.title,
                audio_source=Path(args.audio),
                cover_source=Path(args.cover) if args.cover else None,
                artist=args.artist,
                original_title=args.original_title,
                duration=args.duration,
                lyrics_file=Path(args.lyrics) if args.lyrics else None,
                license_confirmed=bool(args.license_confirmed),
                apply=bool(args.apply),
            )
        else:
            parser.parse_args(["music", "--help"])
            return EXIT_OK

        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_music_text(result, action=action, verbose=verbose),
        )

    if args.command == "ci":
        from .ci import ci_logs, ci_status, ci_warnings, ci_watch, format_ci_text

        action = args.ci_action or "status"
        if action == "status":
            result = ci_status(
                root,
                repo=getattr(args, "repo", None),
                branch=getattr(args, "branch", None),
                commit=getattr(args, "commit", None),
                run_id=getattr(args, "run_id", None),
                workflow=getattr(args, "workflow", None),
            )
        elif action == "watch":
            result = ci_watch(
                root,
                repo=args.repo,
                branch=args.branch,
                commit=args.commit,
                run_id=args.run_id,
                timeout=float(args.timeout),
                interval=float(args.interval),
            )
        elif action == "warnings":
            result = ci_warnings(
                root,
                repo=args.repo,
                branch=args.branch,
                commit=args.commit,
                run_id=args.run_id,
            )
        elif action == "logs":
            result = ci_logs(
                root,
                repo=args.repo,
                branch=args.branch,
                commit=args.commit,
                run_id=args.run_id,
                failed_only=bool(args.failed_only),
                tail=int(args.tail),
            )
        else:
            parser.parse_args(["ci", "--help"])
            return EXIT_OK

        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_ci_text(result, action=action, verbose=verbose),
        )

    if args.command == "audit":
        from .audit import diff_audit_reports, format_audit_text, run_audit

        action = args.audit_action or "run"
        if action == "run":
            result = run_audit(root, save_report=False)
        elif action == "report":
            result = run_audit(
                root,
                save_report=True,
                output_path=Path(args.output) if args.output else None,
            )
        elif action == "diff":
            result = diff_audit_reports(
                root,
                from_report=Path(args.from_report) if args.from_report else None,
                to_report=Path(args.to_report) if args.to_report else None,
            )
        else:
            parser.parse_args(["audit", "--help"])
            return EXIT_OK

        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_audit_text(result, action=action, verbose=verbose),
        )

    if args.command == "server":
        from .server import format_server_text, server_status, server_verify

        action = args.server_action
        if action == "status":
            result = server_status(
                host=args.host,
                user=args.user,
                port=args.port,
                authorized=bool(args.authorized),
            )
        elif action == "verify":
            result = server_verify(root, args.domain, expected_ip=args.expected_ip)
        else:
            parser.parse_args(["server", "--help"])
            return EXIT_OK

        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_server_text(result, action=action, verbose=verbose),
        )

    if args.command == "drive":
        from .drive import format_drive_text, run_drive_transfer

        action = args.drive_action
        if action in {"sync", "backup"}:
            mode = "assets" if action == "sync" else "backup"
            result = run_drive_transfer(
                root,
                mode=mode,
                dry_run=bool(args.dry_run),
                execute=bool(args.execute),
                remote=args.remote,
                local_dir=args.local_dir,
            )
            return _render_and_exit(
                result,
                as_json=as_json,
                render_text=lambda: format_drive_text(result, verbose=verbose),
            )
        parser.parse_args(["drive", "--help"])
        return EXIT_OK

    if args.command == "motion":
        from .motion import (
            analyze_motion,
            compare_motion,
            extract_motion_frames,
            format_motion_text,
        )

        action = args.motion_action
        if action == "extract":
            result = extract_motion_frames(
                root,
                input_video=Path(args.input_video),
                start=float(args.start),
                end=args.end,
                duration=args.duration,
                fps=args.fps,
                crop=args.crop,
                preset=args.preset,
                output_dir=Path(args.output_dir) if args.output_dir else None,
            )
        elif action == "analyze":
            result = analyze_motion(
                root,
                input_path=Path(args.input_path) if args.input_path else None,
                jump_threshold=float(args.jump_threshold),
                accel_threshold=float(args.accel_threshold),
                angle_threshold=float(args.angle_threshold),
                min_confidence=float(args.min_confidence),
                output_dir=Path(args.output_dir) if args.output_dir else None,
            )
        elif action == "compare":
            result = compare_motion(
                root,
                reference=Path(args.reference) if args.reference else None,
                candidate=Path(args.candidate) if args.candidate else None,
                samples=int(args.samples),
                jitter_threshold=float(args.jitter_threshold),
                output_dir=Path(args.output_dir) if args.output_dir else None,
            )
        else:
            parser.parse_args(["motion", "--help"])
            return EXIT_OK

        return _render_and_exit(
            result,
            as_json=as_json,
            render_text=lambda: format_motion_text(result, action=action, verbose=verbose),
        )

    parser.print_help()
    return EXIT_USAGE_OR_PREREQ


if __name__ == "__main__":
    raise SystemExit(main())

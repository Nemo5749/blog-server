"""Unit tests for T2 screenshot and UI test CLI planning, lazy loading, and error codes."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.blog_cli.browser import (
    ALL_VIEWPORT_ORDER,
    BrowserPrereqError,
    parse_viewport,
    resolve_page_target,
)
from tools.blog_cli.common import EXIT_USAGE_OR_PREREQ
from tools.blog_cli.screenshot import build_screenshot_plan, capture_screenshots
from tools.blog_cli.ui_test import run_ui_tests

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestUiCliUnit(unittest.TestCase):
    def test_viewport_presets_and_custom_dimensions(self) -> None:
        self.assertEqual(len(ALL_VIEWPORT_ORDER), 7)
        self.assertEqual(
            (parse_viewport("small-mobile").width, parse_viewport("small-mobile").height),
            (320, 640),
        )
        self.assertEqual(
            (parse_viewport("mobile").width, parse_viewport("mobile").height), (390, 844)
        )
        self.assertEqual(
            (parse_viewport("tablet").width, parse_viewport("tablet").height), (820, 1180)
        )
        self.assertEqual(
            (parse_viewport("laptop").width, parse_viewport("laptop").height), (1366, 768)
        )
        self.assertEqual(
            (parse_viewport("desktop").width, parse_viewport("desktop").height), (1440, 960)
        )
        self.assertEqual((parse_viewport("fhd").width, parse_viewport("fhd").height), (1920, 1080))
        self.assertEqual(
            (parse_viewport("wide").width, parse_viewport("wide").height), (2560, 1440)
        )

        custom = parse_viewport("1280x800")
        self.assertEqual((custom.width, custom.height), (1280, 800))
        self.assertFalse(custom.is_mobile)
        with self.assertRaises(ValueError):
            parse_viewport("not-a-viewport")

    def test_screenshot_matrix_plans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "src" / "content" / "posts" / "demo-post").mkdir(parents=True)
            (repo / "src" / "content" / "posts" / "demo-post" / "index.md").write_text(
                "---\n---\n", encoding="utf-8"
            )

            pages, vps, themes = build_screenshot_plan(repo)
            self.assertEqual([p[1] for p in pages], ["/", "/posts/demo-post/"])
            self.assertEqual([v.name for v in vps], ["desktop", "mobile"])
            self.assertEqual(themes, ["light", "dark"])

            all_pages, all_vps, all_themes = build_screenshot_plan(repo, all_mode=True)
            self.assertEqual(
                [p[1] for p in all_pages], ["/", "/posts/demo-post/", "/about/", "/tags/"]
            )
            self.assertEqual([v.name for v in all_vps], list(ALL_VIEWPORT_ORDER))
            self.assertEqual(all_themes, ["light", "dark"])

            s_pages, s_vps, s_themes = build_screenshot_plan(repo, page="home", theme="dark")
            self.assertEqual([p[1] for p in s_pages], ["/"])
            self.assertEqual(s_themes, ["dark"])
            self.assertEqual(len(s_vps), 2)

            m_pages, m_vps, m_themes = build_screenshot_plan(repo, page="article", mobile=True)
            self.assertEqual([p[1] for p in m_pages], ["/posts/demo-post/"])
            self.assertEqual([v.name for v in m_vps], ["mobile"])
            self.assertEqual(m_themes, ["light", "dark"])

            self.assertEqual(resolve_page_target(repo, "/custom/path/")[1], "/custom/path/")

    def test_base_commands_do_not_import_playwright(self) -> None:
        code = (
            "import sys; "
            "from tools.blog_cli.__main__ import main; "
            "assert main(['--help']) == 0; "
            "assert 'playwright' not in sys.modules"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_missing_playwright_or_unreachable_preview_exits_two(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "src" / "content" / "posts" / "demo").mkdir(parents=True)
            (repo / "src" / "content" / "posts" / "demo" / "index.md").write_text(
                "", encoding="utf-8"
            )

            unreachable = capture_screenshots(repo, base_url="http://127.0.0.1:1", page="home")
            self.assertFalse(unreachable.ok)
            self.assertEqual(unreachable.exit_code, EXIT_USAGE_OR_PREREQ)

            ui_unreachable = run_ui_tests(repo, suite="responsive", base_url="http://127.0.0.1:1")
            self.assertFalse(ui_unreachable.ok)
            self.assertEqual(ui_unreachable.exit_code, EXIT_USAGE_OR_PREREQ)

            with (
                mock.patch(
                    "tools.blog_cli.screenshot.ensure_base_url_reachable",
                    return_value="http://127.0.0.1:8080",
                ),
                mock.patch(
                    "tools.blog_cli.screenshot.BrowserSession.__enter__",
                    side_effect=BrowserPrereqError(
                        "playwright", "未安装 playwright", "uv sync --locked --group ui"
                    ),
                ),
            ):
                missing_pw = capture_screenshots(repo, page="home", theme="dark", mobile=True)
            self.assertFalse(missing_pw.ok)
            self.assertEqual(missing_pw.exit_code, EXIT_USAGE_OR_PREREQ)
            self.assertIn("uv sync --locked --group ui", missing_pw.errors[0]["next_step"])


if __name__ == "__main__":
    unittest.main()

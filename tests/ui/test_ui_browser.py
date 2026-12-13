"""Playwright browser integration tests for overflow detection, feature classification, and screenshots."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tools.blog_cli.common import EXIT_FAIL, EXIT_OK
from tools.blog_cli.screenshot import capture_screenshots
from tools.blog_cli.ui_test import run_ui_tests

try:
    import playwright  # noqa: F401

    HAS_PLAYWRIGHT = True
except ImportError:
    HAS_PLAYWRIGHT = False


def _start_test_server(
    routes: dict[str, tuple[int, str, bytes]],
) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            entry = routes.get(self.path)
            if entry is None:
                self.send_response(404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<h1>404</h1>")
                return
            status, ctype, body = entry
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


@unittest.skipUnless(HAS_PLAYWRIGHT, "optional ui dependency group (playwright) not installed")
class TestUiBrowserIntegration(unittest.TestCase):
    def test_overflow_sample_pinpoints_viewport_page_element_and_screenshot(self) -> None:
        overflow_html = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<style>body{margin:0}#wide-breaker{width:920px;height:48px;background:#c33;color:#fff}</style>"
            "</head><body><main><h1>Overflow Sample</h1>"
            "<div id='wide-breaker' class='broken-banner'>intentionally wide box</div>"
            "</main></body></html>"
        ).encode("utf-8")
        server, base_url = _start_test_server(
            {
                "/": (
                    200,
                    "text/html; charset=utf-8",
                    b"<!doctype html><html><body>OK</body></html>",
                ),
                "/overflow.html": (200, "text/html; charset=utf-8", overflow_html),
            }
        )
        try:
            with tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp) / "repo"
                repo.mkdir()
                out_dir = Path(tmp) / "out"
                res = run_ui_tests(
                    repo,
                    suite="responsive",
                    base_url=base_url,
                    pages=["/overflow.html"],
                    viewports=["mobile"],
                    output_dir=out_dir,
                )

                self.assertFalse(res.ok)
                self.assertEqual(res.exit_code, EXIT_FAIL)
                overflow_errs = [e for e in res.errors if e.get("kind") == "horizontal_overflow"]
                self.assertEqual(len(overflow_errs), 1, msg=res.errors)
                err = overflow_errs[0]
                self.assertEqual(err["viewport"], "390x844")
                self.assertTrue(err["url"].endswith("/overflow.html"))
                self.assertIn("wide-breaker", err["element"])
                shot_path = Path(err["screenshot"])
                self.assertTrue(shot_path.is_file())
                self.assertGreater(shot_path.stat().st_size, 0)
        finally:
            server.shutdown()
            server.server_close()

    def test_missing_required_features_classified_explicitly(self) -> None:
        bare_html = b"<!doctype html><html><body><main><h1>Plain Page</h1></main></body></html>"
        server, base_url = _start_test_server({"/": (200, "text/html; charset=utf-8", bare_html)})
        try:
            with tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp) / "repo"
                repo.mkdir()
                music_res = run_ui_tests(
                    repo, suite="music", base_url=base_url, output_dir=Path(tmp) / "m"
                )
                soup_res = run_ui_tests(
                    repo, suite="soup", base_url=base_url, output_dir=Path(tmp) / "s"
                )

                self.assertFalse(music_res.ok)
                self.assertEqual(music_res.checks[0]["missing_kind"], "required_missing")
                self.assertFalse(soup_res.ok)
                self.assertEqual(soup_res.checks[0]["missing_kind"], "required_missing")
        finally:
            server.shutdown()
            server.server_close()

    def test_deterministic_screenshots_produce_report_without_overwriting(self) -> None:
        page_html = (
            "<!doctype html><html data-theme='light'><head><meta charset='utf-8'>"
            "<script>"
            "document.documentElement.dataset.theme = localStorage.getItem('blog-theme') || 'light';"
            "</script></head><body>"
            "<p id='rand'></p><p id='now'></p>"
            "<script>"
            "document.getElementById('rand').textContent = String(Math.random());"
            "document.getElementById('now').textContent = new Date().toISOString();"
            "</script></body></html>"
        ).encode("utf-8")
        server, base_url = _start_test_server({"/": (200, "text/html; charset=utf-8", page_html)})
        try:
            with tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp) / "repo"
                repo.mkdir()
                out_dir = Path(tmp) / "shots"

                r1 = capture_screenshots(
                    repo,
                    base_url=base_url,
                    page="home",
                    theme="dark",
                    mobile=True,
                    output_dir=out_dir,
                )
                r2 = capture_screenshots(
                    repo,
                    base_url=base_url,
                    page="home",
                    theme="dark",
                    mobile=True,
                    output_dir=out_dir,
                )
                self.assertTrue(r1.ok, msg=r1.errors)
                self.assertTrue(r2.ok, msg=r2.errors)
                self.assertEqual(r1.exit_code, EXIT_OK)
                f1 = Path(r1.data["shots"][0]["file"])
                f2 = Path(r2.data["shots"][0]["file"])
                self.assertTrue(f1.is_file())
                self.assertTrue(f2.is_file())
                self.assertNotEqual(f1, f2)
                self.assertEqual(r1.data["shots"][0]["actual_theme"], "dark")

                report = json.loads(Path(r1.data["report_path"]).read_text(encoding="utf-8"))
                self.assertTrue(report["deterministic"])
                self.assertEqual(report["shots"][0]["viewport"]["width"], 390)
                self.assertEqual(report["shots"][0]["actual_theme"], "dark")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()

"""Unit and integration tests for `blog preview` and health checks."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from tools.blog_cli.common import EXIT_FAIL, EXIT_OK, EXIT_USAGE_OR_PREREQ, CommandRun
from tools.blog_cli.preview import (
    COMPOSE_PROJECT,
    CONTAINER_NAME,
    EXPECTED_IMAGE,
    ContainerInfo,
    DockerEnvironment,
    check_preview_health,
    format_preview_text,
    inspect_docker_environment,
    preview_logs,
    preview_restart,
    preview_start,
    preview_stats,
    preview_stop,
)


def _start_mock_site(routes: dict[str, tuple[int, str, bytes]]) -> tuple[ThreadingHTTPServer, str]:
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


def _make_sample_repo(root: Path) -> Path:
    repo = root / "blog"
    (repo / "src" / "content" / "posts" / "hello-world").mkdir(parents=True)
    (repo / "src" / "content" / "posts" / "hello-world" / "index.md").write_text(
        "---\ntitle: Hello\ndescription: Desc\npublished: 2026-12-12\n---\nBody\n",
        encoding="utf-8",
    )
    (repo / "public").mkdir(parents=True)
    (repo / "public" / "avatar.jpg").write_bytes(b"\xff\xd8\xff\xe0jpg")
    (repo / "public" / "favicon.svg").write_text("<svg></svg>", encoding="utf-8")
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "test-local.sh").write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    return repo


def _valid_routes() -> dict[str, tuple[int, str, bytes]]:
    rss = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0"><channel>'
        "<title>Test</title>"
        "<link>http://localhost:8080/</link>"
        "<item><title>Hello</title>"
        "<link>http://localhost:8080/posts/hello-world/</link>"
        "</item></channel></rss>"
    ).encode("utf-8")
    home_html = (
        '<!doctype html><html><head><link rel="stylesheet" href="/_astro/site.css">'
        '<script type="module" src="/_astro/app.js"></script></head>'
        '<body><img src="/avatar.jpg" alt="avatar"><a href="/posts/hello-world/">Hello</a></body></html>'
    ).encode("utf-8")
    post_html = (
        '<!doctype html><html><body><h1>Hello</h1><img src="/_astro/diagram.webp" alt="d"></body></html>'
    ).encode("utf-8")
    tags_html = (
        '<!doctype html><html><body><a href="/tags/notes/">#notes</a>'
        '<a href="/tags/小白入门/">#小白入门</a></body></html>'
    ).encode("utf-8")
    return {
        "/": (200, "text/html; charset=utf-8", home_html),
        "/posts/": (200, "text/html; charset=utf-8", b"<html><body>Posts</body></html>"),
        "/posts/hello-world/": (200, "text/html; charset=utf-8", post_html),
        "/tags/": (200, "text/html; charset=utf-8", tags_html),
        "/tags/notes/": (200, "text/html; charset=utf-8", b"<html><body>#notes</body></html>"),
        "/tags/%E5%B0%8F%E7%99%BD%E5%85%A5%E9%97%A8/": (
            200,
            "text/html; charset=utf-8",
            "<html><body>#小白入门</body></html>".encode("utf-8"),
        ),
        "/about/": (200, "text/html; charset=utf-8", b"<html><body>About</body></html>"),
        "/rss.xml": (200, "application/xml; charset=utf-8", rss),
        "/_astro/site.css": (200, "text/css", b"body{color:#000}"),
        "/_astro/app.js": (200, "application/javascript", b"console.log(1);"),
        "/_astro/diagram.webp": (200, "image/webp", b"RIFFWEBP"),
        "/avatar.jpg": (200, "image/jpeg", b"\xff\xd8\xff\xe0"),
        "/favicon.svg": (200, "image/svg+xml", b"<svg></svg>"),
    }


class TestPreviewHealthChecks(unittest.TestCase):
    def test_health_check_passes_for_complete_site(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_sample_repo(Path(tmp))
            server, base_url = _start_mock_site(_valid_routes())
            try:
                ok, checks, errors, data = check_preview_health(
                    repo,
                    base_url=base_url,
                    expected_site_url="http://localhost:8080",
                )
            finally:
                server.shutdown()
                server.server_close()

            self.assertTrue(ok, msg=errors)
            self.assertEqual(errors, [])
            self.assertEqual(data["pages_checked"], 7)
            self.assertEqual(data["rss_items"], 1)
            self.assertEqual(data["assets_checked"], 5)
            check_names = {c["name"] for c in checks}
            self.assertIn("page:post:hello-world", check_names)
            self.assertIn("page:tag:/tags/notes/", check_names)
            self.assertIn("rss", check_names)
            self.assertIn("assets", check_names)

    def test_health_check_fails_when_rss_site_url_or_asset_is_broken(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_sample_repo(Path(tmp))
            routes = _valid_routes()
            # Keep RSS HTTP 200 but break site URL and return HTML 404 for an image.
            routes["/rss.xml"] = (
                200,
                "application/xml",
                b"<rss><channel><link>https://wrong.example.com/</link></channel></rss>",
            )
            routes["/_astro/diagram.webp"] = (200, "text/html", b"<html>not an image</html>")

            server, base_url = _start_mock_site(routes)
            try:
                ok, _checks, errors, _data = check_preview_health(
                    repo,
                    base_url=base_url,
                    expected_site_url="http://localhost:8080",
                )
            finally:
                server.shutdown()
                server.server_close()

            self.assertFalse(ok)
            failed_checks = {err["check"] for err in errors}
            self.assertIn("rss", failed_checks)
            self.assertIn("asset:image", failed_checks)


class TestPreviewLifecycleAndSafety(unittest.TestCase):
    def _owned_running_env(self) -> DockerEnvironment:
        return DockerEnvironment(
            docker_installed=True,
            docker_running=True,
            docker_version="29.0.0",
            compose_available=True,
            compose_version="5.0.0",
            target_container=ContainerInfo(
                name=CONTAINER_NAME,
                state="running",
                status="Up 1 minute (healthy)",
                ports="127.0.0.1:8080->80/tcp",
                image=EXPECTED_IMAGE,
                health="healthy",
                labels={"com.docker.compose.project": COMPOSE_PROJECT},
            ),
        )

    def test_non_macos_docker_down_does_not_require_colima(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_sample_repo(Path(tmp))
            with (
                mock.patch("tools.blog_cli.preview.shutil.which", return_value="/usr/bin/docker"),
                mock.patch("tools.blog_cli.preview.is_macos", return_value=False),
                mock.patch(
                    "tools.blog_cli.preview.run_cmd",
                    return_value=CommandRun(["docker", "info"], 1, "", "daemon down"),
                ),
            ):
                env = inspect_docker_environment(repo)
                self.assertFalse(env.colima_checked)
                self.assertIsNone(env.colima_hint)
                res = preview_start(repo)

            self.assertFalse(res.ok)
            self.assertEqual(res.exit_code, EXIT_USAGE_OR_PREREQ)
            self.assertNotIn("Colima", res.errors[0]["next_step"])

    def test_port_8080_conflict_blocks_start_without_side_effects_and_8081_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_sample_repo(Path(tmp))
            conflict_env = DockerEnvironment(
                docker_installed=True,
                docker_running=True,
                docker_version="29.0.0",
                compose_available=True,
                compose_version="5.0.0",
                port_conflict_container=ContainerInfo(
                    name="other-web",
                    state="running",
                    status="Up 5 minutes",
                    ports="127.0.0.1:8080->80/tcp",
                    image="nginx:alpine",
                ),
            )
            with (
                mock.patch(
                    "tools.blog_cli.preview.inspect_docker_environment", return_value=conflict_env
                ),
                mock.patch("tools.blog_cli.preview.run_cmd") as mock_run,
            ):
                res = preview_start(repo)

            self.assertFalse(res.ok)
            self.assertEqual(res.exit_code, EXIT_USAGE_OR_PREREQ)
            self.assertIn("other-web", res.summary)
            mock_run.assert_not_called()

            # Verify 8081 container (e.g. home-review-local) is NOT treated as a port 8080 conflict.
            def fake_run(args: list[str], **_kwargs: object) -> CommandRun:
                if args[:2] == ["docker", "info"]:
                    return CommandRun(args, 0, "29.0.0\n", "")
                if args[:2] == ["docker", "compose"]:
                    return CommandRun(args, 0, "5.0.0\n", "")
                if args[:2] == ["docker", "ps"] and "--filter" not in args:
                    return CommandRun(
                        args,
                        0,
                        "home-review-local\trunning\tUp 10m\t127.0.0.1:8081->80/tcp\thome-review:local\n",
                        "",
                    )
                return CommandRun(args, 0, "", "")

            with (
                mock.patch("tools.blog_cli.preview.shutil.which", return_value="/usr/bin/docker"),
                mock.patch("tools.blog_cli.preview.run_cmd", side_effect=fake_run),
                mock.patch("tools.blog_cli.preview._is_tcp_port_open", return_value=False),
            ):
                env = inspect_docker_environment(repo)
            self.assertIsNone(env.port_conflict_container)
            self.assertFalse(env.port_conflict_host_process)

    def test_foreign_target_container_refuses_stop_and_start(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_sample_repo(Path(tmp))
            foreign_env = DockerEnvironment(
                docker_installed=True,
                docker_running=True,
                compose_available=True,
                target_container=ContainerInfo(
                    name=CONTAINER_NAME,
                    state="running",
                    status="Up 1m",
                    ports="127.0.0.1:8080->80/tcp",
                    image="nginx:latest",
                    labels={"com.docker.compose.project": "unrelated"},
                ),
                ownership_mismatch=True,
            )
            with (
                mock.patch(
                    "tools.blog_cli.preview.inspect_docker_environment", return_value=foreign_env
                ),
                mock.patch("tools.blog_cli.preview.run_cmd") as mock_run,
            ):
                stop_res = preview_stop(repo)
                start_res = preview_start(repo)

            self.assertEqual(stop_res.exit_code, EXIT_USAGE_OR_PREREQ)
            self.assertEqual(start_res.exit_code, EXIT_USAGE_OR_PREREQ)
            mock_run.assert_not_called()

    def test_start_reuses_test_local_script_and_writes_log_artifact_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_sample_repo(Path(tmp))
            env = self._owned_running_env()
            fail_run = CommandRun(
                ["sh", str(repo / "scripts" / "test-local.sh")],
                returncode=1,
                stdout="building...\n",
                stderr="ERROR: GITHUB_TOKEN=ghp_secret12345678901234567890 build failed\n",
            )
            with (
                mock.patch("tools.blog_cli.preview.inspect_docker_environment", return_value=env),
                mock.patch("tools.blog_cli.preview.run_cmd", return_value=fail_run) as mock_run,
            ):
                res = preview_start(repo)

            self.assertFalse(res.ok)
            self.assertEqual(res.exit_code, EXIT_FAIL)
            mock_run.assert_called_once()
            self.assertTrue(mock_run.call_args.args[0][1].endswith("scripts/test-local.sh"))
            self.assertEqual(len(res.artifacts), 1)
            log_path = Path(res.artifacts[0]["path"])
            self.assertTrue(log_path.is_file())
            log_text = log_path.read_text(encoding="utf-8")
            self.assertNotIn("ghp_secret12345678901234567890", log_text)
            self.assertIn("[REDACTED", log_text)

    def test_stop_targets_only_team_blog_local_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_sample_repo(Path(tmp))
            env = self._owned_running_env()
            with (
                mock.patch("tools.blog_cli.preview.inspect_docker_environment", return_value=env),
                mock.patch(
                    "tools.blog_cli.preview.run_cmd",
                    return_value=CommandRun(
                        ["docker", "stop", CONTAINER_NAME], 0, CONTAINER_NAME, ""
                    ),
                ) as mock_run,
            ):
                res = preview_stop(repo)

            self.assertTrue(res.ok)
            self.assertEqual(res.exit_code, EXIT_OK)
            mock_run.assert_called_once_with(["docker", "stop", CONTAINER_NAME], timeout=30.0)

            absent_env = DockerEnvironment(
                docker_installed=True, docker_running=True, target_container=None
            )
            with (
                mock.patch(
                    "tools.blog_cli.preview.inspect_docker_environment", return_value=absent_env
                ),
                mock.patch("tools.blog_cli.preview.run_cmd") as mock_run_absent,
            ):
                absent_res = preview_stop(repo)
            self.assertTrue(absent_res.ok)
            mock_run_absent.assert_not_called()

    def test_restart_logs_and_stats_formats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_sample_repo(Path(tmp))
            env = self._owned_running_env()
            server, base_url = _start_mock_site(_valid_routes())
            try:
                with (
                    mock.patch(
                        "tools.blog_cli.preview.inspect_docker_environment", return_value=env
                    ),
                    mock.patch(
                        "tools.blog_cli.preview.run_cmd",
                        return_value=CommandRun(
                            ["docker", "restart", CONTAINER_NAME], 0, CONTAINER_NAME, ""
                        ),
                    ),
                ):
                    restart_res = preview_restart(repo, base_url=base_url)
            finally:
                server.shutdown()
                server.server_close()

            self.assertTrue(restart_res.ok, msg=restart_res.errors)

            # Logs redacts secrets
            with (
                mock.patch("tools.blog_cli.preview.inspect_docker_environment", return_value=env),
                mock.patch(
                    "tools.blog_cli.preview.run_cmd",
                    return_value=CommandRun(
                        ["docker", "logs", "--tail", "50", CONTAINER_NAME],
                        0,
                        "info ok\nAuthorization: Bearer topsecret123\n",
                        "",
                    ),
                ),
            ):
                logs_res = preview_logs(repo, tail=50)
            self.assertTrue(logs_res.ok)
            self.assertNotIn("topsecret123", "\n".join(logs_res.data["lines"]))

            # Stats reports sample time, unit, 50 MB target, 256 MiB limit, and caveat
            stats_payload = json.dumps(
                {
                    "MemUsage": "12.5MiB / 256MiB",
                    "MemPerc": "4.88%",
                    "CPUPerc": "0.01%",
                    "NetIO": "1kB / 2kB",
                    "BlockIO": "0B / 0B",
                    "PIDs": "8",
                }
            )
            with (
                mock.patch("tools.blog_cli.preview.inspect_docker_environment", return_value=env),
                mock.patch(
                    "tools.blog_cli.preview.run_cmd",
                    return_value=CommandRun(["docker", "stats"], 0, stats_payload + "\n", ""),
                ),
            ):
                stats_res = preview_stats(repo)
            self.assertTrue(stats_res.ok)
            self.assertEqual(stats_res.data["memory"]["usage_unit"], "MiB")
            self.assertEqual(stats_res.data["memory"]["resident_target"], "50 MB")
            self.assertEqual(stats_res.data["memory"]["container_limit"], "256 MiB")
            self.assertIn("单次", stats_res.data["sampling_note"])
            stats_text = format_preview_text(stats_res, action="stats", verbose=True)
            self.assertIn("50 MB", stats_text)
            self.assertIn("256 MiB", stats_text)


if __name__ == "__main__":
    unittest.main()

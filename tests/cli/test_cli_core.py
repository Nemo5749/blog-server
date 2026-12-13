"""Tests for CLI entry point, output conventions, redaction, and wrapper script."""

from __future__ import annotations

import io
import json
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from tools.blog_cli.__main__ import main
from tools.blog_cli.common import EXIT_OK, CommandResult, redact_text

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestCliCore(unittest.TestCase):
    def test_help_and_version_exit_zero(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--help"])
        self.assertEqual(code, EXIT_OK)
        self.assertIn("status", buf.getvalue())
        self.assertIn("preview", buf.getvalue())

        ver_buf = io.StringIO()
        with redirect_stdout(ver_buf):
            ver_code = main(["--version"])
        self.assertEqual(ver_code, EXIT_OK)
        self.assertIn("blog ", ver_buf.getvalue())

    def test_json_flag_works_before_and_after_subcommand(self) -> None:
        fake_result = CommandResult(
            ok=True,
            summary="fake status",
            exit_code=EXIT_OK,
            checks=[{"name": "git", "status": "passed"}],
            artifacts=[],
            errors=[],
            data={"sample": True},
        )
        for argv in (["--json", "status"], ["status", "--json"]):
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with (
                mock.patch("tools.blog_cli.__main__.collect_status", return_value=fake_result),
                redirect_stdout(stdout_buf),
                redirect_stderr(stderr_buf),
            ):
                code = main(argv, repo_root=REPO_ROOT)

            self.assertEqual(code, EXIT_OK)
            self.assertEqual(stderr_buf.getvalue(), "")
            payload = json.loads(stdout_buf.getvalue())
            for key in ("ok", "summary", "checks", "artifacts", "errors"):
                self.assertIn(key, payload)
            self.assertTrue(payload["ok"])

    def test_redact_text_masks_secrets(self) -> None:
        raw = (
            "GITHUB_TOKEN=ghp_abcdefghijklmnopqrstuvwxyz123456\n"
            "SLACK_WEBHOOK_URL=https://hooks.slack.com/services/T000/B000/XXXXYYYY\n"
            "Authorization: Bearer super-secret-jwt\n"
            "-----BEGIN OPENSSH PRIVATE KEY-----\nabc123\n-----END OPENSSH PRIVATE KEY-----\n"
        )
        redacted = redact_text(raw)
        self.assertNotIn("ghp_abcdefghijklmnopqrstuvwxyz123456", redacted)
        self.assertNotIn("hooks.slack.com/services/T000", redacted)
        self.assertNotIn("super-secret-jwt", redacted)
        self.assertNotIn("abc123", redacted)
        self.assertIn("[REDACTED", redacted)

    def test_wrapper_script_runs_help(self) -> None:
        script = REPO_ROOT / "scripts" / "blog"
        self.assertTrue(script.is_file())
        proc = subprocess.run(
            [str(script), "--help"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("preview", proc.stdout)


if __name__ == "__main__":
    unittest.main()

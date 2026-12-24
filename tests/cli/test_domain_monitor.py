"""Static checks and stubbed runs for .github/workflows/domain-monitor.yml."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "domain-monitor.yml"
CHECKOUT_PIN = "3d3c42e5aac5ba805825da76410c181273ba90b1"


def _workflow_text() -> str:
    return WORKFLOW_PATH.read_text(encoding="utf-8")


def _step_script(step_name: str) -> str:
    lines = _workflow_text().splitlines()
    idx = 0
    while idx < len(lines):
        if f"name: {step_name}" in lines[idx]:
            run_at = idx + 1
            while run_at < len(lines) and not lines[run_at].strip().startswith("run: |"):
                run_at += 1
            if run_at >= len(lines):
                raise AssertionError(f"step {step_name!r} has no run block")
            run_at += 1
            body: list[str] = []
            while run_at < len(lines) and lines[run_at].startswith("          "):
                body.append(lines[run_at][10:])
                run_at += 1
            if not body:
                raise AssertionError(f"step {step_name!r} run block is empty")
            return "\n".join(body) + "\n"
        idx += 1
    raise AssertionError(f"step {step_name!r} not found")


def _write_stub_verify(tmp: Path, scenario: str) -> None:
    scripts = tmp / "scripts"
    scripts.mkdir(parents=True)
    body = f"""#!/usr/bin/env bash
set -euo pipefail
state_file="${{VERIFY_STATE_FILE:?}}"
attempt=$(cat "$state_file" 2>/dev/null || echo 0)
attempt=$((attempt + 1))
echo "$attempt" > "$state_file"
scenario="${{VERIFY_SCENARIO:-{scenario}}}"
case "$scenario" in
  success) exit 0 ;;
  fail) exit 1 ;;
  recover) [[ "$attempt" -ge 2 ]] && exit 0 || exit 1 ;;
  *) echo "unknown scenario: $scenario" >&2; exit 2 ;;
esac
"""
    path = scripts / "verify-domain.sh"
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def _write_sleep_stub(tmp: Path) -> Path:
    sleep_log = tmp / "sleep.log"
    sleep_stub = tmp / "sleep"
    sleep_stub.write_text(
        f"""#!/usr/bin/env bash
printf 'sleep\\n' >> "{sleep_log}"
exit 0
""",
        encoding="utf-8",
    )
    sleep_stub.chmod(0o755)
    return sleep_log


def _attempt_count(state_file: Path) -> int:
    if not state_file.is_file():
        return 0
    raw = state_file.read_text(encoding="utf-8").strip()
    return int(raw) if raw.isdigit() else 0


def _run_verify_script(
    tmp: Path, script: str, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    sleep_log = _write_sleep_stub(tmp)
    state = tmp / "attempts"
    full_env = {
        "PATH": f"{tmp}:{os.environ.get('PATH', '')}",
        "BLOG_DOMAIN": "blog.example.test",
        "EXPECTED_IP": "203.0.113.10",
        "DOMAIN_MONITOR_RETRY_SLEEP_SEC": "0",
        "VERIFY_STATE_FILE": str(state),
        **env,
    }
    proc = subprocess.run(
        ["bash", "-c", script],
        cwd=tmp,
        env=full_env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    proc.attempts = _attempt_count(state)  # type: ignore[attr-defined]
    proc.sleeps = sleep_log.read_text(encoding="utf-8").count("sleep") if sleep_log.is_file() else 0  # type: ignore[attr-defined]
    return proc


class TestDomainMonitorWorkflow(unittest.TestCase):
    def test_workflow_static_contract(self) -> None:
        text = _workflow_text()
        self.assertIn("contents: read", text)
        self.assertIn("17,47", text)
        self.assertIn("github.ref == 'refs/heads/main'", text)
        self.assertIn(f"actions/checkout@{CHECKOUT_PIN}", text)
        self.assertIn("persist-credentials: false", text)
        self.assertIn("BLOG_DOMAIN: ${{ vars.BLOG_DOMAIN }}", text)
        self.assertIn("EXPECTED_IP: ${{ secrets.GCP_SSH_HOST }}", text)

        verify_script = _step_script("Verify public domain")
        self.assertIn("BLOG_MONITOR=1", verify_script)
        self.assertIn("./scripts/verify-domain.sh", verify_script)
        self.assertIn("DOMAIN_MONITOR_RETRY_SLEEP_SEC:-65", verify_script)
        self.assertIn('[[ -n "$BLOG_DOMAIN" ]]', verify_script)
        self.assertIn('[[ -n "$EXPECTED_IP" ]]', verify_script)
        self.assertRegex(verify_script, r"run_verify\(\) \{[\s\S]*\[\[ -n \"\$BLOG_DOMAIN\" \]\]")

        notify_script = _step_script("Notify Slack on domain failure")
        self.assertIn("failure() && steps.verify.outcome == 'failure'", text)
        self.assertIn("SLACK_WEBHOOK_URL", text)
        self.assertIn(">/dev/null", notify_script)

    def test_verify_success_without_retry(self) -> None:
        script = _step_script("Verify public domain")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            _write_stub_verify(tmp, "success")
            proc = _run_verify_script(tmp, script, {"VERIFY_SCENARIO": "success"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.attempts, 1)  # type: ignore[attr-defined]
        self.assertEqual(proc.sleeps, 0)  # type: ignore[attr-defined]

    def test_verify_recovers_on_second_attempt(self) -> None:
        script = _step_script("Verify public domain")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            _write_stub_verify(tmp, "recover")
            proc = _run_verify_script(tmp, script, {"VERIFY_SCENARIO": "recover"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.attempts, 2)  # type: ignore[attr-defined]
        self.assertEqual(proc.sleeps, 1)  # type: ignore[attr-defined]

    def test_verify_fails_after_two_attempts(self) -> None:
        script = _step_script("Verify public domain")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            _write_stub_verify(tmp, "fail")
            proc = _run_verify_script(tmp, script, {"VERIFY_SCENARIO": "fail"})
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertEqual(proc.attempts, 2)  # type: ignore[attr-defined]
        self.assertEqual(proc.sleeps, 1)  # type: ignore[attr-defined]

    def test_missing_blog_domain_retries_twice_before_alert(self) -> None:
        script = _step_script("Verify public domain")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            _write_stub_verify(tmp, "success")
            proc = _run_verify_script(tmp, script, {"BLOG_DOMAIN": ""})
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.attempts, 0)  # type: ignore[attr-defined]
        self.assertEqual(proc.sleeps, 1)  # type: ignore[attr-defined]
        self.assertIn("BLOG_DOMAIN", proc.stderr)

    def test_missing_expected_ip_retries_twice(self) -> None:
        script = _step_script("Verify public domain")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            _write_stub_verify(tmp, "success")
            proc = _run_verify_script(tmp, script, {"EXPECTED_IP": ""})
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.attempts, 0)  # type: ignore[attr-defined]
        self.assertEqual(proc.sleeps, 1)  # type: ignore[attr-defined]
        self.assertIn("GCP_SSH_HOST", proc.stderr)

    def test_notify_posts_desensitized_payload_once(self) -> None:
        notify_script = _step_script("Notify Slack on domain failure")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            curl_log = tmp / "curl.log"
            curl_stub = tmp / "curl"
            curl_stub.write_text(
                f"""#!/usr/bin/env bash
set -euo pipefail
args=("$@")
for i in "${{!args[@]}}"; do
  if [[ "${{args[i]}}" == --data-binary && -n "${{args[i+1]:-}}" ]]; then
    printf '%s\\n' "${{args[i+1]}}" >> "{curl_log}"
    break
  fi
done
exit 0
""",
                encoding="utf-8",
            )
            curl_stub.chmod(0o755)
            env = {
                "WEBHOOK": "https://hooks.example.test/secret-path",
                "GITHUB_SERVER_URL": "https://github.example",
                "GITHUB_REPOSITORY": "owner/blog",
                "GITHUB_RUN_ID": "4242",
                "PATH": f"{tmp}:{os.environ.get('PATH', '')}",
            }
            proc = subprocess.run(
                ["bash", "-c", notify_script],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn("secret-path", proc.stdout + proc.stderr)
            logged = curl_log.read_text(encoding="utf-8")
            self.assertEqual(logged.count("{"), 1)
            self.assertIn("4242", logged)
            self.assertIn("公网域名监控", logged)
            self.assertNotRegex(logged, r"hooks\.example\.test")

    def test_notify_missing_webhook_exits_nonzero(self) -> None:
        notify_script = _step_script("Notify Slack on domain failure")
        with tempfile.TemporaryDirectory() as tmpdir:
            proc = subprocess.run(
                ["bash", "-c", notify_script],
                cwd=tmpdir,
                env={
                    "WEBHOOK": "",
                    "GITHUB_SERVER_URL": "https://github.example",
                    "GITHUB_REPOSITORY": "owner/blog",
                    "GITHUB_RUN_ID": "1",
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                },
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("SLACK_WEBHOOK_URL", proc.stderr)

    def test_notify_curl_failure_surfaces(self) -> None:
        notify_script = _step_script("Notify Slack on domain failure")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            fail_curl = tmp / "curl"
            fail_curl.write_text("#!/usr/bin/env bash\nexit 22\n", encoding="utf-8")
            fail_curl.chmod(0o755)
            proc = subprocess.run(
                ["bash", "-c", notify_script],
                cwd=tmp,
                env={
                    "WEBHOOK": "https://hooks.example.test/x",
                    "GITHUB_SERVER_URL": "https://github.example",
                    "GITHUB_REPOSITORY": "owner/blog",
                    "GITHUB_RUN_ID": "9",
                    "PATH": f"{tmp}:{os.environ.get('PATH', '')}",
                },
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()

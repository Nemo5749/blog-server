"""Offline stub and contract tests for blog-only scripts/deploy-gcp.sh rollout and rollback."""

from __future__ import annotations

import fcntl
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy-gcp.sh"
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
DEPLOY_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "deploy.yml"
MONITOR_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "domain-monitor.yml"

BLOG_ONLY_COMPOSE = textwrap.dedent(
    """\
    services:
      blog:
        image: "ghcr.io/${BLOG_IMAGE:?Set BLOG_IMAGE}"
        platform: linux/amd64
        restart: unless-stopped
        networks:
          - default

    networks:
      default:
        name: team-blog_default
        external: true
    """
)

PREVIOUS_WITH_GATEWAY_COMPOSE = textwrap.dedent(
    """\
    services:
      blog:
        image: "ghcr.io/${BLOG_IMAGE:?Set BLOG_IMAGE}"
        platform: linux/amd64
        restart: unless-stopped
      gateway:
        image: caddy:alpine
        restart: unless-stopped
        ports:
          - "80:80"
          - "443:443"
        volumes:
          - caddy_data:/data
          - caddy_config:/config
          - ${GATEWAY_CONFIG:-./Gateway.Caddyfile}:/etc/caddy/Caddyfile:ro
        environment:
          BLOG_DOMAIN: "${BLOG_DOMAIN:?Set BLOG_DOMAIN}"
    volumes:
      caddy_data:
      caddy_config:
    """
)


def write_mock_bin(tmp: Path) -> Path:
    bindir = tmp / "bin"
    bindir.mkdir()
    journal = tmp / "deploy-journal.log"
    env_log = tmp / "compose-env.log"
    python_exe = sys.executable

    flock = bindir / "flock"
    flock.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env bash
            set -euo pipefail
            journal="{journal}"
            printf '%s\\n' "flock $*" >> "$journal"
            exec "{python_exe}" - "$@" <<'PY'
            import fcntl, sys, time

            args = sys.argv[1:]
            timeout = None
            fd_arg = None
            i = 0
            while i < len(args):
                a = args[i]
                if a in ("-w", "--timeout"):
                    timeout = float(args[i + 1])
                    i += 2
                elif a.startswith("-"):
                    i += 1
                else:
                    fd_arg = int(a)
                    i += 1

            if fd_arg is None:
                sys.stderr.write("mock flock: missing fd\\n")
                sys.exit(2)

            deadline = time.monotonic() + (timeout if timeout is not None else 5.0)
            while True:
                try:
                    fcntl.flock(fd_arg, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    sys.exit(0)
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        sys.exit(1)
                    time.sleep(0.05)
            PY
            """
        ),
        encoding="utf-8",
    )
    flock.chmod(flock.stat().st_mode | stat.S_IEXEC)

    docker = bindir / "docker"
    docker.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env bash
            set -euo pipefail
            journal="{journal}"
            envlog="{env_log}"
            printf '%s\\n' "docker $*" >> "$journal"
            if [[ "${{1:-}}" == login ]]; then
              exit 0
            fi
            if [[ "${{1:-}}" == compose ]]; then
              shift
              while [[ "${{1:-}}" == -* ]]; do
                case "${{1:-}}" in
                  -p) shift 2 ;;
                  *) shift ;;
                esac
              done
              sub="${{1:-}}"
              blog_image=""
              if [[ -f .env ]]; then
                blog_image=$(grep '^BLOG_IMAGE=' .env | tail -n 1 | cut -d= -f2- || true)
              fi
              printf 'sub=%s args=%s blog_image=%s pwd=%s\\n' "$sub" "$*" "$blog_image" "$(pwd)" >> "$envlog"
              case "$sub" in
                config|pull)
                  exit 0
                  ;;
                up)
                  if [[ -n "${{MOCK_UP_FAIL_RELEASE:-}}" && "$(basename "$(pwd)")" == "${{MOCK_UP_FAIL_RELEASE}}" ]]; then
                    echo "blog up failed (mock)" >&2
                    exit 1
                  fi
                  exit 0
                  ;;
                *)
                  exit 0
                  ;;
              esac
            fi
            exit 0
            """
        ),
        encoding="utf-8",
    )
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)

    curl = bindir / "curl"
    curl.write_text(
        textwrap.dedent(
            r"""#!/usr/bin/env bash
            set -euo pipefail
            if [[ "${MOCK_HTTPS_VERIFY_FAIL:-0}" == 1 ]]; then
              exit 22
            fi
            saw_noproxy=0
            url=""
            write_out=""
            silent_head=0
            args=("$@")
            i=0
            while (( i < ${#args[@]} )); do
              a="${args[i]}"
              case "$a" in
                --noproxy) saw_noproxy=1 ;;
                -sSI) silent_head=1 ;;
                -sS|-fsS) ;;
                -o) i=$((i+1));;
                -w) write_out="${args[i+1]}"; i=$((i+1));;
                --resolve) i=$((i+1));;
                http://*|https://*) url="$a";;
              esac
              i=$((i+1))
            done
            [[ "$saw_noproxy" == 1 ]] || { echo "curl missing --noproxy" >&2; exit 97; }
            case "$url" in
              https://*/rss.xml)
                echo '<rss><channel><link>https://blog.example.test/</link></channel></rss>'
                ;;
              https://*)
                if [[ -n "$write_out" && "$write_out" == *http_code* ]]; then
                  printf '200'
                elif (( silent_head )); then
                  printf 'HTTP/2 200\r\nStrict-Transport-Security: max-age=86400\r\n\r\n'
                else
                  echo ok
                fi
                ;;
            esac
            exit 0
            """
        ),
        encoding="utf-8",
    )
    curl.chmod(curl.stat().st_mode | stat.S_IEXEC)

    real_ln = shutil.which("ln") or "/bin/ln"
    ln_stub = bindir / "ln"
    ln_stub.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env bash
            set -euo pipefail
            journal="{journal}"
            printf '%s\\n' "ln $*" >> "$journal"
            if [[ "${{MOCK_LN_FAIL:-0}}" == 1 ]]; then
              echo "ln failed (mock)" >&2
              exit 1
            fi
            exec "{real_ln}" "$@"
            """
        ),
        encoding="utf-8",
    )
    ln_stub.chmod(ln_stub.stat().st_mode | stat.S_IEXEC)

    real_mv = shutil.which("mv") or "/bin/mv"
    mv_stub = bindir / "mv"
    mv_stub.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env bash
            set -euo pipefail
            journal="{journal}"
            printf '%s\\n' "mv $*" >> "$journal"
            if [[ "${{MOCK_MV_FAIL:-0}}" == 1 ]]; then
              echo "mv failed (mock)" >&2
              exit 1
            fi
            if [[ "${{1:-}}" == -Tf ]]; then
              shift
              target=${{!#}}
              rm -f "$target"
              "{real_mv}" -f "$@"
              exit $?
            fi
            exec "{real_mv}" "$@"
            """
        ),
        encoding="utf-8",
    )
    mv_stub.chmod(mv_stub.stat().st_mode | stat.S_IEXEC)

    return bindir


class DeployLayout:
    def __init__(self, tmp: Path) -> None:
        self.home = tmp
        self.root = tmp / "team-blog"
        self.root.mkdir()
        self.journal = tmp / "deploy-journal.log"
        self.env_log = tmp / "compose-env.log"
        self.lock_file = tmp / ".vps-deploy.lock"

    def write_release(
        self,
        name: str,
        *,
        compose: str = BLOG_ONLY_COMPOSE,
        blog_image: str = "owner/blog@sha256:" + "a" * 64,
        blog_domain: str | None = "blog.example.test",
        gateway_caddy: str | None = None,
        gateway_config: str | None = None,
    ) -> Path:
        rel = self.root / name
        rel.mkdir()
        (rel / "docker-compose.yml").write_text(compose, encoding="utf-8")
        env_lines: list[str] = []
        if blog_domain is not None:
            env_lines.append(f"BLOG_DOMAIN={blog_domain}")
        env_lines.append(f"BLOG_IMAGE={blog_image}")
        if gateway_config:
            env_lines.append(f"GATEWAY_CONFIG={gateway_config}")
        (rel / ".env").write_text("\n".join(env_lines) + "\n", encoding="utf-8")
        if gateway_caddy is not None:
            (rel / "Gateway.Caddyfile").write_text(gateway_caddy, encoding="utf-8")
        shutil.copy2(DEPLOY_SCRIPT, rel / "deploy-gcp.sh")
        return rel

    def set_current(self, name: str) -> None:
        target = self.root / name
        current = self.root / "current"
        if current.is_symlink() or current.exists():
            current.unlink()
        current.symlink_to(target, target_is_directory=True)

    def run_deploy(
        self,
        release_name: str,
        mock_bin: Path,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("MOCK_")}
        env["PATH"] = f"{mock_bin}{os.pathsep}{env.get('PATH', '')}"
        env["HOME"] = str(self.home)
        env["DEPLOY_VERIFY_RESOLVE_IP"] = "127.0.0.1"
        env["DEPLOY_VERIFY_RETRIES"] = "2"
        env["DEPLOY_VERIFY_RETRY_SLEEP"] = "0"
        if extra_env:
            env.update(extra_env)
        release = self.root / release_name
        return subprocess.run(
            ["bash", str(release / "deploy-gcp.sh"), "ci-actor"],
            cwd=str(release),
            capture_output=True,
            text=True,
            env=env,
            input="token\n",
            check=False,
        )


class BlogOnlyDeployTests(unittest.TestCase):
    def test_repo_contracts_and_bash_syntax(self) -> None:
        self.assertFalse(
            (REPO_ROOT / "Gateway.Caddyfile").exists(),
            "Gateway.Caddyfile must be removed from the blog repository",
        )

        raw = DEPLOY_SCRIPT.read_bytes()
        self.assertTrue(raw.endswith(b"\n"), "deploy-gcp.sh must end with a newline")
        proc = subprocess.run(
            ["bash", "-n", str(DEPLOY_SCRIPT)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

        script_text = DEPLOY_SCRIPT.read_text(encoding="utf-8")
        self.assertIn(".vps-deploy.lock", script_text)
        self.assertIn("flock", script_text)
        self.assertNotIn("Gateway.Caddyfile", script_text)
        self.assertNotIn("GATEWAY_CONFIG", script_text)
        self.assertNotIn("gateway", script_text.lower())

        workflow = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn("Gateway.Caddyfile", workflow)
        self.assertIn("docker-compose.yml scripts/deploy-gcp.sh", workflow)
        self.assertIn("BLOG_DOMAIN", workflow)
        self.assertIn("SLACK_WEBHOOK_URL", workflow)

        monitor = MONITOR_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("scripts/verify-domain.sh", monitor)

        compose = COMPOSE_FILE.read_text(encoding="utf-8")
        self.assertIn("  blog:", compose)
        self.assertNotIn("gateway:", compose)
        self.assertNotIn("ports:", compose)
        self.assertNotIn("volumes:", compose)
        self.assertNotIn("caddy_data", compose)
        self.assertNotIn("caddy_config", compose)
        self.assertIn("name: team-blog_default", compose)
        self.assertIn("external: true", compose)

        for doc_rel in (
            "README.md",
            "docs/ARCHITECTURE.md",
            "docs/DOMAIN_AND_DEPLOY.md",
            "docs/SETUP_CHECKLIST.md",
        ):
            text = (REPO_ROOT / doc_rel).read_text(encoding="utf-8")
            self.assertIn("Nemo5749/vps-infra", text, doc_rel)
            self.assertIn("~/vps-infra/current", text, doc_rel)
            self.assertIn(".vps-deploy.lock", text, doc_rel)

    def test_docker_compose_config_only_exposes_blog_service(self) -> None:
        if shutil.which("docker") is None:
            self.skipTest("docker CLI not available")
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "BLOG_IMAGE=owner/blog@sha256:" + "a" * 64 + "\n",
                encoding="utf-8",
            )
            quiet = subprocess.run(
                [
                    "docker",
                    "compose",
                    "-p",
                    "team-blog",
                    "--env-file",
                    str(env_file),
                    "-f",
                    str(COMPOSE_FILE),
                    "config",
                    "--quiet",
                    "blog",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(quiet.returncode, 0, quiet.stderr)

            services = subprocess.run(
                [
                    "docker",
                    "compose",
                    "-p",
                    "team-blog",
                    "--env-file",
                    str(env_file),
                    "-f",
                    str(COMPOSE_FILE),
                    "config",
                    "--services",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(services.returncode, 0, services.stderr)
            self.assertEqual(services.stdout.strip().splitlines(), ["blog"])

    def test_blog_only_deploy_success_uses_lock_and_blog_service(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            layout.write_release("release-new", blog_image="owner/blog@sha256:" + "b" * 64)
            proc = layout.run_deploy("release-new", bindir)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(layout.lock_file.is_file())

            journal_lines = layout.journal.read_text(encoding="utf-8").splitlines()
            self.assertTrue(journal_lines[0].startswith("flock "), journal_lines)
            self.assertIn("docker compose -p team-blog config --quiet blog", journal_lines)
            self.assertIn("docker compose -p team-blog pull blog", journal_lines)
            self.assertIn("docker compose -p team-blog up -d --no-deps --wait blog", journal_lines)
            compose_lines = [line for line in journal_lines if line.startswith("docker compose ")]
            for line in compose_lines:
                self.assertTrue(line.endswith(" blog"), f"compose command must target blog: {line}")
                self.assertNotIn("gateway", line)
                self.assertNotIn("--remove-orphans", line)

            env_text = (layout.root / "release-new" / ".env").read_text(encoding="utf-8")
            self.assertNotIn("GATEWAY_CONFIG", env_text)
            self.assertFalse((layout.root / "gateway-config").exists())
            self.assertTrue((layout.root / "current").is_symlink())
            self.assertEqual((layout.root / "current").resolve().name, "release-new")

    def test_rollback_when_previous_release_still_has_gateway_only_touches_blog(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            old_image = "owner/blog@sha256:" + "c" * 64
            layout.write_release(
                "release-with-gateway",
                compose=PREVIOUS_WITH_GATEWAY_COMPOSE,
                blog_image=old_image,
                gateway_caddy="{$BLOG_DOMAIN} { reverse_proxy blog:80 }\n",
                gateway_config=str(layout.root / "gateway-config" / "old" / "Gateway.Caddyfile"),
            )
            layout.write_release("release-new", blog_image="owner/blog@sha256:" + "d" * 64)
            layout.set_current("release-with-gateway")

            proc = layout.run_deploy("release-new", bindir, {"MOCK_HTTPS_VERIFY_FAIL": "1"})
            self.assertNotEqual(proc.returncode, 0)

            journal_lines = layout.journal.read_text(encoding="utf-8").splitlines()
            compose_lines = [line for line in journal_lines if line.startswith("docker compose ")]
            for line in compose_lines:
                self.assertTrue(line.endswith(" blog"), f"compose command must target blog: {line}")
                self.assertNotIn("gateway", line)
                self.assertNotIn("stop", line)
                self.assertNotIn("rm ", line)
                self.assertNotIn("--remove-orphans", line)

            env_log = layout.env_log.read_text(encoding="utf-8").splitlines()
            rollback_lines = [
                line for line in env_log if "sub=up " in line and "/release-with-gateway" in line
            ]
            self.assertTrue(rollback_lines, env_log)
            self.assertIn("--no-deps --wait blog", rollback_lines[-1])
            self.assertIn(f"blog_image={old_image}", rollback_lines[-1])
            self.assertEqual((layout.root / "current").resolve().name, "release-with-gateway")

    def test_blog_up_failure_rolls_back_previous_blog_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            prev_image = "owner/blog@sha256:" + "e" * 64
            layout.write_release("release-a", blog_image=prev_image)
            layout.write_release("release-b", blog_image="owner/blog@sha256:" + "f" * 64)
            layout.set_current("release-a")

            proc = layout.run_deploy("release-b", bindir, {"MOCK_UP_FAIL_RELEASE": "release-b"})
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("Rolling back blog service: blog service failed to start", proc.stderr)

            env_log = layout.env_log.read_text(encoding="utf-8").splitlines()
            rollback_lines = [
                line for line in env_log if "sub=up " in line and "/release-a" in line
            ]
            self.assertTrue(rollback_lines, env_log)
            self.assertIn(f"blog_image={prev_image}", rollback_lines[-1])
            self.assertEqual((layout.root / "current").resolve().name, "release-a")

    def test_deploy_lock_mutual_exclusion_prevents_concurrent_deploy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            layout.write_release("release-prev")
            layout.write_release("release-next")
            layout.set_current("release-prev")

            with layout.lock_file.open("a+") as lock_fp:
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                blocked = layout.run_deploy("release-next", bindir, {"DEPLOY_LOCK_TIMEOUT": "1"})
                self.assertNotEqual(blocked.returncode, 0)
                self.assertIn("Failed to acquire deploy lock", blocked.stderr)
                journal_before = layout.journal.read_text(encoding="utf-8")
                self.assertNotIn("docker ", journal_before)
                self.assertEqual((layout.root / "current").resolve().name, "release-prev")
                fcntl.flock(lock_fp.fileno(), fcntl.LOCK_UN)

            unblocked = layout.run_deploy("release-next", bindir, {"DEPLOY_LOCK_TIMEOUT": "2"})
            self.assertEqual(unblocked.returncode, 0, unblocked.stderr)
            self.assertEqual((layout.root / "current").resolve().name, "release-next")

    def test_missing_blog_domain_fails_before_compose(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            layout.write_release("release-nodomain", blog_domain=None)
            proc = layout.run_deploy("release-nodomain", bindir)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("BLOG_DOMAIN missing from .env", proc.stderr)
            journal = layout.journal.read_text(encoding="utf-8")
            self.assertNotIn("docker compose", journal)

    def test_switch_current_ln_failure_ignores_stale_link_and_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            prev_image = "owner/blog@sha256:" + "1" * 64
            layout.write_release("release-prev", blog_image=prev_image)
            layout.write_release("release-next", blog_image="owner/blog@sha256:" + "2" * 64)
            layout.set_current("release-prev")

            # Plant a stale current.next symlink pointing at release-next.
            stale_next = layout.root / "current.next"
            stale_next.symlink_to(layout.root / "release-next", target_is_directory=True)

            proc = layout.run_deploy("release-next", bindir, {"MOCK_LN_FAIL": "1"})
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("failed to switch current release symlink", proc.stderr)

            journal_lines = layout.journal.read_text(encoding="utf-8").splitlines()
            self.assertFalse(
                any(line.startswith("mv ") for line in journal_lines),
                f"mv must not run after ln failure: {journal_lines}",
            )
            self.assertEqual((layout.root / "current").resolve().name, "release-prev")

            env_log = layout.env_log.read_text(encoding="utf-8").splitlines()
            rollback_lines = [
                line for line in env_log if "sub=up " in line and "/release-prev" in line
            ]
            self.assertTrue(rollback_lines, env_log)
            self.assertIn("--no-deps --wait blog", rollback_lines[-1])
            self.assertIn(f"blog_image={prev_image}", rollback_lines[-1])

    def test_switch_current_mv_failure_rolls_back_and_cleans_next_link(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            prev_image = "owner/blog@sha256:" + "3" * 64
            layout.write_release("release-prev", blog_image=prev_image)
            layout.write_release("release-next", blog_image="owner/blog@sha256:" + "4" * 64)
            layout.set_current("release-prev")

            proc = layout.run_deploy("release-next", bindir, {"MOCK_MV_FAIL": "1"})
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("failed to switch current release symlink", proc.stderr)
            self.assertEqual((layout.root / "current").resolve().name, "release-prev")
            self.assertFalse((layout.root / "current.next").exists())
            self.assertFalse((layout.root / "current.next").is_symlink())

            env_log = layout.env_log.read_text(encoding="utf-8").splitlines()
            rollback_lines = [
                line for line in env_log if "sub=up " in line and "/release-prev" in line
            ]
            self.assertTrue(rollback_lines, env_log)
            self.assertIn("--no-deps --wait blog", rollback_lines[-1])
            self.assertIn(f"blog_image={prev_image}", rollback_lines[-1])


if __name__ == "__main__":
    unittest.main()

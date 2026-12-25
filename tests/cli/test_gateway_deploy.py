"""Offline stub tests for scripts/deploy-gcp.sh gateway rollout and rollback."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy-gcp.sh"

GATEWAY_COMPOSE = textwrap.dedent(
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

LEGACY_COMPOSE = textwrap.dedent(
    """\
    services:
      blog:
        image: "ghcr.io/${BLOG_IMAGE:?Set BLOG_IMAGE}"
        platform: linux/amd64
        restart: unless-stopped
        environment:
          BLOG_DOMAIN: "${BLOG_DOMAIN:?Set BLOG_DOMAIN}"
        ports:
          - "80:80"
          - "443:443"
        volumes:
          - caddy_data:/data
          - caddy_config:/config
    volumes:
      caddy_data:
      caddy_config:
    """
)

SAMPLE_GATEWAY_CADDY = textwrap.dedent(
    """\
    {$BLOG_DOMAIN} {
      reverse_proxy blog:80
      header Strict-Transport-Security "max-age=86400"
    }
    """
)

ALT_GATEWAY_CADDY = textwrap.dedent(
    """\
    {$BLOG_DOMAIN} {
      reverse_proxy blog:80
      header Strict-Transport-Security "max-age=172800"
    }
    """
)


def write_mock_bin(tmp: Path) -> Path:
    bindir = tmp / "bin"
    bindir.mkdir()
    journal = tmp / "docker-journal.log"
    env_log = tmp / "compose-env.log"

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
              gw_file=""
              if [[ -f .env ]]; then
                gw_file=$(grep '^GATEWAY_CONFIG=' .env | tail -n 1 | cut -d= -f2- || true)
              fi
              printf 'sub=%s env_gw=%s file_gw=%s pwd=%s\\n' "$sub" "${{GATEWAY_CONFIG:-}}" "$gw_file" "$(pwd)" >> "$envlog"
              case "$sub" in
                config) exit 0 ;;
                pull) exit 0 ;;
                run)
                  if [[ "${{MOCK_CADDY_VALIDATE_FAIL:-0}}" == 1 ]]; then
                    echo "validate failed (mock)" >&2
                    exit 1
                  fi
                  exit 0
                  ;;
                stop|rm)
                  exit 0
                  ;;
                up)
                  if [[ "${{MOCK_UP_FAIL:-}}" == blog* ]]; then
                    echo "blog up failed (mock)" >&2
                    exit 1
                  fi
                  if [[ "${{MOCK_UP_FAIL:-}}" == gateway* ]]; then
                    echo "gateway up failed (mock)" >&2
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

    mv_stub = bindir / "mv"
    mv_stub.write_text(
        textwrap.dedent(
            r"""#!/usr/bin/env bash
            set -euo pipefail
            if [[ "${1:-}" == -Tf ]]; then
              shift
              target=${!#}
              rm -f "$target"
              /bin/mv -f "$@"
              exit $?
            fi
            exec /bin/mv "$@"
            """
        ),
        encoding="utf-8",
    )
    mv_stub.chmod(mv_stub.stat().st_mode | stat.S_IEXEC)

    return bindir


class DeployLayout:
    def __init__(self, tmp: Path) -> None:
        self.root = tmp / "team-blog"
        self.root.mkdir()
        self.journal = tmp / "docker-journal.log"
        self.env_log = tmp / "compose-env.log"

    def write_release(
        self,
        name: str,
        *,
        compose: str,
        gateway_caddy: str | None = None,
        blog_image: str = "owner/blog@sha256:" + "a" * 64,
        blog_domain: str = "blog.example.test",
        gateway_config: str | None = None,
    ) -> Path:
        rel = self.root / name
        rel.mkdir()
        (rel / "docker-compose.yml").write_text(compose, encoding="utf-8")
        if "  gateway:" in compose:
            self.assert_two_space_gateway(compose)
        env_lines = [f"BLOG_DOMAIN={blog_domain}", f"BLOG_IMAGE={blog_image}"]
        if gateway_config:
            env_lines.append(f"GATEWAY_CONFIG={gateway_config}")
        (rel / ".env").write_text("\n".join(env_lines) + "\n", encoding="utf-8")
        if gateway_caddy is not None:
            (rel / "Gateway.Caddyfile").write_text(gateway_caddy, encoding="utf-8")
        shutil.copy2(DEPLOY_SCRIPT, rel / "deploy-gcp.sh")
        return rel

    @staticmethod
    def assert_two_space_gateway(compose: str) -> None:
        assert "  gateway:" in compose, "expected real YAML with two-space gateway key"
        assert "\n    gateway:" not in compose, "gateway must not be over-indented in fixture"

    def set_current(self, name: str) -> None:
        target = self.root / name
        current = self.root / "current"
        if current.is_symlink() or current.exists():
            current.unlink()
        current.symlink_to(target, target_is_directory=True)

    def gateway_store_path(self, caddy_body: str) -> Path:
        sha = hashlib.sha256(caddy_body.encode()).hexdigest()
        return self.root / "gateway-config" / sha / "Gateway.Caddyfile"

    def run_deploy(
        self,
        release_name: str,
        mock_bin: Path,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("MOCK_")}
        env["PATH"] = f"{mock_bin}{os.pathsep}{env.get('PATH', '')}"
        env["HOME"] = str(mock_bin.parent)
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


class GatewayDeployScriptTests(unittest.TestCase):
    def test_bash_syntax_deploy_gcp_trailing_newline_and_workflow(self) -> None:
        raw = DEPLOY_SCRIPT.read_bytes()
        self.assertTrue(raw.endswith(b"\n"), "deploy-gcp.sh must end with a newline")
        proc = subprocess.run(
            ["bash", "-n", str(DEPLOY_SCRIPT)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        workflow = (REPO_ROOT / ".github/workflows/deploy.yml").read_text(encoding="utf-8")
        self.assertIn("Gateway.Caddyfile", workflow)

    def test_precheck_validate_failure_leaves_current(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            layout.write_release(
                "release-1", compose=GATEWAY_COMPOSE, gateway_caddy=SAMPLE_GATEWAY_CADDY
            )
            layout.set_current("release-1")
            proc = layout.run_deploy("release-1", bindir, {"MOCK_CADDY_VALIDATE_FAIL": "1"})
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("preflight validation failed", proc.stderr)

    def test_legacy_rollback_removes_gateway_before_previous_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            layout.write_release("release-legacy", compose=LEGACY_COMPOSE)
            layout.write_release(
                "release-new", compose=GATEWAY_COMPOSE, gateway_caddy=SAMPLE_GATEWAY_CADDY
            )
            layout.set_current("release-legacy")
            proc = layout.run_deploy("release-new", bindir, {"MOCK_HTTPS_VERIFY_FAIL": "1"})
            journal = layout.journal.read_text(encoding="utf-8")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("compose rm -sf gateway", journal)
            self.assertIn("compose up -d --wait blog", journal)
            self.assertIn("compose up -d --wait gateway", journal)
            self.assertEqual((layout.root / "current").resolve().name, "release-legacy")

    def test_first_migration_success_and_config_path_by_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            layout.write_release("release-legacy", compose=LEGACY_COMPOSE)
            layout.write_release(
                "release-new", compose=GATEWAY_COMPOSE, gateway_caddy=SAMPLE_GATEWAY_CADDY
            )
            layout.set_current("release-legacy")
            proc = layout.run_deploy("release-new", bindir)
            env_text = (layout.root / "release-new" / ".env").read_text(encoding="utf-8")
            store = layout.gateway_store_path(SAMPLE_GATEWAY_CADDY)
            journal = layout.journal.read_text(encoding="utf-8")
            store_resolved = store.resolve()
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(store_resolved.is_file())
            self.assertIn(f"GATEWAY_CONFIG={store_resolved}", env_text)
            self.assertIn("compose up -d --wait blog", journal)
            self.assertIn("compose up -d --wait gateway", journal)
            self.assertTrue((layout.root / "current").is_symlink())
            self.assertEqual((layout.root / "current").resolve().name, "release-new")

    def test_second_publish_changes_gateway_config_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            store_a = layout.gateway_store_path(SAMPLE_GATEWAY_CADDY)
            store_b = layout.gateway_store_path(ALT_GATEWAY_CADDY)
            layout.write_release(
                "release-a",
                compose=GATEWAY_COMPOSE,
                gateway_caddy=SAMPLE_GATEWAY_CADDY,
                blog_image="owner/blog@sha256:" + "b" * 64,
                gateway_config=str(store_a.resolve()),
            )
            layout.write_release(
                "release-b",
                compose=GATEWAY_COMPOSE,
                gateway_caddy=ALT_GATEWAY_CADDY,
                blog_image="owner/blog@sha256:" + "c" * 64,
            )
            layout.set_current("release-a")
            proc = layout.run_deploy("release-b", bindir)
            env_b = (layout.root / "release-b" / ".env").read_text(encoding="utf-8")
            journal = layout.journal.read_text(encoding="utf-8")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn(f"GATEWAY_CONFIG={store_b.resolve()}", env_b)
            self.assertNotIn(str(store_a.resolve()), env_b)
            self.assertNotIn("--no-recreate", journal)

    def test_gateway_to_gateway_rollback_uses_previous_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = DeployLayout(Path(tmp))
            bindir = write_mock_bin(Path(tmp))
            store = layout.gateway_store_path(SAMPLE_GATEWAY_CADDY)
            prev_cfg = str(store.resolve())
            layout.write_release(
                "release-gateway",
                compose=GATEWAY_COMPOSE,
                gateway_caddy=SAMPLE_GATEWAY_CADDY,
                gateway_config=prev_cfg,
                blog_image="owner/blog@sha256:" + "d" * 64,
            )
            layout.write_release(
                "release-bad",
                compose=GATEWAY_COMPOSE,
                gateway_caddy=ALT_GATEWAY_CADDY,
                blog_image="owner/blog@sha256:" + "e" * 64,
            )
            layout.set_current("release-gateway")
            proc = layout.run_deploy("release-bad", bindir, {"MOCK_HTTPS_VERIFY_FAIL": "1"})
            env_log = layout.env_log.read_text(encoding="utf-8")
            journal = layout.journal.read_text(encoding="utf-8")
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("compose rm -sf gateway", journal)
            self.assertNotIn("compose stop gateway", journal)
            rollback_up = [
                line
                for line in env_log.splitlines()
                if "sub=up" in line and "/release-gateway" in line
            ]
            self.assertTrue(
                rollback_up, "rollback must docker compose up from previous release directory"
            )
            last_rollback = rollback_up[-1]
            self.assertIn(f"file_gw={prev_cfg}", last_rollback)
            self.assertRegex(last_rollback, r"sub=up env_gw= file_gw=")
            self.assertEqual((layout.root / "current").resolve().name, "release-gateway")


if __name__ == "__main__":
    unittest.main()

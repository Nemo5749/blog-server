"""Offline tests for scripts/verify-domain.sh (DNS/DoH logic and BLOG_MONITOR strict mode)."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "verify-domain.sh"
REAL_PYTHON = sys.executable


def run_verify(
    env: dict[str, str],
    domain: str = "example.test",
    expected_ip: str | None = "1.2.3.4",
    mock_bin: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    merged = {
        k: v for k, v in os.environ.items() if not k.startswith("MOCK_") and k != "BLOG_MONITOR"
    }
    merged.update(env)
    merged["VERIFY_DOMAIN_REAL_PYTHON3"] = REAL_PYTHON
    if mock_bin is not None:
        merged["PATH"] = f"{mock_bin}{os.pathsep}{merged.get('PATH', '')}"
    cmd = ["bash", str(SCRIPT), domain]
    if expected_ip is not None:
        cmd.append(expected_ip)
    return subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        env=merged,
        check=False,
    )


def write_mock_bin(tmp: Path) -> Path:
    bindir = tmp / "bin"
    bindir.mkdir()

    curl = bindir / "curl"
    curl.write_text(
        textwrap.dedent(
            r"""#!/usr/bin/env bash
            set -euo pipefail
            url=""
            resolve_mode=0
            write_out=""
            silent_head=0
            output="/dev/stdout"
            args=("$@")
            i=0
            while (( i < ${#args[@]} )); do
              a="${args[i]}"
              case "$a" in
                -sSI|-sS|-fsS|-fsSI) ;;
                -o) output="${args[i+1]}"; i=$((i+1));;
                -w) write_out="${args[i+1]}"; i=$((i+1));;
                --resolve) resolve_mode=1 ;;
                http://*|https://*) url="$a";;
              esac
              i=$((i+1))
            done
            case "$url" in
              *dns.google*|*cloudflare-dns.com*)
                if [[ "${MOCK_DOH_GOOGLE_STATUS:-0}" == "fail" && "$url" == *dns.google* ]]; then
                  exit 22
                fi
                if [[ "${MOCK_DOH_CF_STATUS:-0}" == "fail" && "$url" == *cloudflare-dns.com* ]]; then
                  exit 22
                fi
                if [[ "$url" == *dns.google* && -n "${MOCK_DOH_GOOGLE_JSON:-}" ]]; then
                  echo "${MOCK_DOH_GOOGLE_JSON}"
                elif [[ "$url" == *cloudflare-dns.com* && -n "${MOCK_DOH_CF_JSON:-}" ]]; then
                  echo "${MOCK_DOH_CF_JSON}"
                else
                  echo '{"Status":0,"Answer":[{"type":1,"data":"1.2.3.4","TTL":60}]}'
                fi
                exit 0
                ;;
              http://*)
                printf 'HTTP/1.1 301 Moved Permanently\r\nLocation: https://example.test/\r\n\r\n'
                exit 0
                ;;
              https://*/rss.xml)
                echo '<rss><channel><link>https://example.test/</link></channel></rss>'
                exit 0
                ;;
              https://*)
                if [[ -n "$write_out" ]]; then
                  if [[ "$write_out" == *http_code* ]]; then
                    if [[ "$output" != "/dev/stdout" ]]; then
                      : > "$output" 2>/dev/null || true
                    fi
                    printf '200'
                  else
                    printf '%s' "$write_out" > "$output"
                  fi
                else
                  echo ok
                fi
                exit 0
                ;;
            esac
            exit 0
            """
        ),
        encoding="utf-8",
    )
    curl.chmod(curl.stat().st_mode | stat.S_IEXEC)

    dig = bindir / "dig"
    dig.write_text(
        textwrap.dedent(
            """#!/usr/bin/env bash
            echo "${MOCK_LOCAL_A:-1.2.3.4}"
            """
        ),
        encoding="utf-8",
    )
    dig.chmod(dig.stat().st_mode | stat.S_IEXEC)

    openssl = bindir / "openssl"
    openssl.write_text(
        textwrap.dedent(
            """#!/usr/bin/env bash
            if [[ "$*" == *s_client* ]]; then
              cat <<'PEM'
            -----BEGIN CERTIFICATE-----
            MII=
            -----END CERTIFICATE-----
            PEM
              exit 0
            fi
            if [[ "$*" == *x509* ]]; then
              echo "issuer=CN=Test"
              echo "notAfter=${MOCK_CERT_NOTAFTER:-Jan  1 00:00:00 2030 GMT}"
              exit 0
            fi
            exit 0
            """
        ),
        encoding="utf-8",
    )
    openssl.chmod(openssl.stat().st_mode | stat.S_IEXEC)

    python_stub = bindir / "python3"
    python_stub.write_text(
        textwrap.dedent(
            """#!/usr/bin/env bash
            joined="$*"
            if [[ "$joined" == *create_connection* ]]; then
              if [[ "${MOCK_TLS_FAIL:-0}" == "1" ]]; then
                exit 1
              fi
              if [[ "$joined" == *ssl* || "$joined" == *getpeercert* ]]; then
                days="${MOCK_CERT_DAYS_LEFT:-30}"
                issuer="${MOCK_CERT_ISSUER:-Test CA}"
                not_after="${MOCK_CERT_NOTAFTER:-Jan  1 00:00:00 2030 GMT}"
                exec "${VERIFY_DOMAIN_REAL_PYTHON3}" -c "
import sys
days=int(sys.argv[1]); issuer=sys.argv[2]; not_after=sys.argv[3]
print(days)
import sys as _s
_s.stderr.write('issuer=' + issuer + '\\n')
_s.stderr.write('notAfter=' + not_after + '\\n')
" "$days" "$issuer" "$not_after"
              fi
              exit 0
            fi
            exec "${VERIFY_DOMAIN_REAL_PYTHON3}" "$@"
            """
        ),
        encoding="utf-8",
    )
    python_stub.chmod(python_stub.stat().st_mode | stat.S_IEXEC)

    return bindir


class VerifyDomainScriptTests(unittest.TestCase):
    def test_monitor_requires_expected_ip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            proc = run_verify(
                {"BLOG_MONITOR": "1"},
                expected_ip=None,
                mock_bin=mock,
            )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("requires expected-ipv4", proc.stderr)

    def test_monitor_rejects_private_expected_ip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            proc = run_verify(
                {"BLOG_MONITOR": "1"},
                expected_ip="10.0.0.1",
                mock_bin=mock,
            )
        self.assertEqual(proc.returncode, 2)

    def test_monitor_fails_when_doh_sets_differ(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            env = {
                "BLOG_MONITOR": "1",
                "MOCK_DOH_GOOGLE_JSON": '{"Status":0,"Answer":[{"type":1,"data":"1.2.3.4","TTL":60}]}',
                "MOCK_DOH_CF_JSON": '{"Status":0,"Answer":[{"type":1,"data":"1.2.3.5","TTL":60}]}',
            }
            proc = run_verify(env, mock_bin=mock)
        out = proc.stderr + proc.stdout
        self.assertEqual(proc.returncode, 1)
        self.assertIn("DoH A sets differ", out)
        self.assertNotIn("TCP port", out)
        self.assertIn("stopped after DNS failure", out)

    def test_monitor_fails_on_extra_a_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            multi = '{"Status":0,"Answer":[{"type":1,"data":"1.2.3.4","TTL":60},{"type":1,"data":"1.2.3.5","TTL":60}]}'
            env = {
                "BLOG_MONITOR": "1",
                "MOCK_DOH_GOOGLE_JSON": multi,
                "MOCK_DOH_CF_JSON": multi,
            }
            proc = run_verify(env, mock_bin=mock)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("exactly", proc.stderr + proc.stdout)

    def test_monitor_fails_when_doh_query_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            env = {
                "BLOG_MONITOR": "1",
                "MOCK_DOH_GOOGLE_STATUS": "fail",
                "MOCK_DOH_CF_STATUS": "fail",
            }
            proc = run_verify(env, mock_bin=mock)
        out = proc.stderr + proc.stdout
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Google DoH", out)
        self.assertNotIn("TCP port", out)

    def test_expected_ip_mismatch_skips_tcp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            env = {
                "MOCK_DOH_GOOGLE_JSON": '{"Status":0,"Answer":[{"type":1,"data":"1.2.3.5","TTL":60}]}',
                "MOCK_DOH_CF_JSON": '{"Status":0,"Answer":[{"type":1,"data":"1.2.3.5","TTL":60}]}',
            }
            proc = run_verify(
                {"BLOG_MONITOR": "0", **env},
                expected_ip="1.2.3.4",
                mock_bin=mock,
            )
        out = proc.stderr + proc.stdout
        self.assertEqual(proc.returncode, 1)
        self.assertIn("does not include expected", out)
        self.assertNotIn("TCP port", out)

    def test_doh_private_ip_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            private = '{"Status":0,"Answer":[{"type":1,"data":"10.0.0.1","TTL":60}]}'
            env = {
                "MOCK_DOH_GOOGLE_JSON": private,
                "MOCK_DOH_CF_JSON": private,
            }
            proc = run_verify({"BLOG_MONITOR": "0", **env}, mock_bin=mock)
        out = proc.stderr + proc.stdout
        self.assertEqual(proc.returncode, 1)
        self.assertIn("non-global", out)
        self.assertNotIn("TCP port", out)

    def test_monitor_fails_cert_under_14_days(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            env = {
                "BLOG_MONITOR": "1",
                "MOCK_CERT_DAYS_LEFT": "10",
                "MOCK_CERT_NOTAFTER": "Jan  1 00:00:00 2030 GMT",
            }
            proc = run_verify(env, mock_bin=mock)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("14 days", proc.stderr + proc.stdout)

    def test_normal_mode_warns_single_doh(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            env = {
                "MOCK_DOH_GOOGLE_STATUS": "fail",
                "MOCK_DOH_CF_JSON": '{"Status":0,"Answer":[{"type":1,"data":"1.2.3.4","TTL":60}]}',
            }
            proc = run_verify({"BLOG_MONITOR": "0", **env}, mock_bin=mock)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("[WARN]", proc.stdout)
        self.assertIn("Cloudflare DoH", proc.stdout)

    def test_normal_mode_fails_both_doh_down(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            env = {
                "MOCK_DOH_GOOGLE_STATUS": "fail",
                "MOCK_DOH_CF_STATUS": "fail",
            }
            proc = run_verify({"BLOG_MONITOR": "0", **env}, mock_bin=mock)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("at least one DoH", proc.stderr + proc.stdout)

    def test_rfc2544_local_warn_not_treated_as_only_fake(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            env = {
                "MOCK_LOCAL_A": "198.20.1.237",
                "MOCK_DOH_GOOGLE_JSON": '{"Status":0,"Answer":[{"type":1,"data":"1.2.3.4","TTL":60}]}',
                "MOCK_DOH_CF_JSON": '{"Status":0,"Answer":[{"type":1,"data":"1.2.3.4","TTL":60}]}',
            }
            proc = run_verify({"BLOG_MONITOR": "0", **env}, mock_bin=mock)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("differs from public DoH", proc.stdout)

    def test_rfc2544_local_gets_warn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock = write_mock_bin(Path(tmp))
            env = {
                "MOCK_LOCAL_A": "198.18.0.1",
                "MOCK_DOH_GOOGLE_JSON": '{"Status":0,"Answer":[{"type":1,"data":"1.2.3.4","TTL":60}]}',
                "MOCK_DOH_CF_JSON": '{"Status":0,"Answer":[{"type":1,"data":"1.2.3.4","TTL":60}]}',
            }
            proc = run_verify({"BLOG_MONITOR": "0", **env}, mock_bin=mock)
        self.assertIn("RFC 2544", proc.stdout)


if __name__ == "__main__":
    unittest.main()

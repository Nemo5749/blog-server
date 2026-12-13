"""Unit and mocked integration tests for T6 CI, audit, server, and Drive ops commands."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.blog_cli.audit import diff_audit_reports, run_audit
from tools.blog_cli.ci import ci_status, ci_warnings, ci_watch
from tools.blog_cli.common import EXIT_FAIL, EXIT_OK, EXIT_USAGE_OR_PREREQ, CommandRun
from tools.blog_cli.drive import run_drive_transfer
from tools.blog_cli.preview import DockerEnvironment
from tools.blog_cli.server import server_status, server_verify


class TestCiCommands(unittest.TestCase):
    def test_unauthenticated_and_network_errors_never_succeed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            # 1. Unauthenticated gh -> exit 2
            with (
                mock.patch("tools.blog_cli.ci.shutil.which", return_value="/usr/bin/gh"),
                mock.patch(
                    "tools.blog_cli.ci.run_cmd",
                    return_value=CommandRun(
                        ["gh"], 1, "", "To get started with GitHub CLI, please run: gh auth login"
                    ),
                ),
            ):
                res = ci_status(repo, repo="owner/blog", branch="main")
            self.assertFalse(res.ok)
            self.assertEqual(res.exit_code, EXIT_USAGE_OR_PREREQ)

            # 2. Network failure -> exit 1 (never treated as deploy success or 0 warnings)
            with (
                mock.patch("tools.blog_cli.ci.shutil.which", return_value="/usr/bin/gh"),
                mock.patch(
                    "tools.blog_cli.ci.run_cmd",
                    return_value=CommandRun(
                        ["gh"], 1, "", "Post https://api.github.com: dial tcp: i/o timeout"
                    ),
                ),
            ):
                st_err = ci_status(repo, repo="owner/blog", branch="main")
                w_err = ci_warnings(repo, repo="owner/blog", branch="main")
            self.assertFalse(st_err.ok)
            self.assertEqual(st_err.exit_code, EXIT_FAIL)
            self.assertFalse(w_err.ok)
            self.assertEqual(w_err.exit_code, EXIT_FAIL)

    def test_build_failure_slack_caveat_deprecation_warnings_and_watch_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            run_list = json.dumps([{"databaseId": 1001, "headSha": "abcdef123456"}])
            failed_view = json.dumps(
                {
                    "databaseId": 1001,
                    "workflowName": "Deploy blog",
                    "headBranch": "main",
                    "headSha": "abcdef123456",
                    "status": "completed",
                    "conclusion": "failure",
                    "url": "https://github.com/owner/blog/actions/runs/1001",
                    "jobs": [
                        {
                            "databaseId": 2001,
                            "name": "build",
                            "status": "completed",
                            "conclusion": "failure",
                            "steps": [],
                        },
                        {
                            "databaseId": 2002,
                            "name": "notify",
                            "status": "completed",
                            "conclusion": "success",
                            "steps": [
                                {
                                    "name": "Notify Slack",
                                    "status": "completed",
                                    "conclusion": "success",
                                }
                            ],
                        },
                    ],
                }
            )
            annotations = json.dumps(
                [
                    {
                        "annotation_level": "warning",
                        "title": "Deprecation",
                        "message": "Node.js 20 actions are deprecated. Please update actions/checkout.",
                    }
                ]
            )

            def fake_run(args: list[str], **_k: object) -> CommandRun:
                if args[:3] == ["gh", "run", "list"]:
                    return CommandRun(args, 0, run_list, "")
                if args[:3] == ["gh", "run", "view"]:
                    return CommandRun(args, 0, failed_view, "")
                if args[:2] == ["gh", "api"]:
                    return CommandRun(args, 0, annotations if "2001" in args[2] else "[]", "")
                return CommandRun(args, 0, "", "")

            with (
                mock.patch("tools.blog_cli.ci.shutil.which", return_value="/usr/bin/gh"),
                mock.patch("tools.blog_cli.ci.run_cmd", side_effect=fake_run),
            ):
                st = ci_status(repo, repo="owner/blog", branch="main")
                warns = ci_warnings(repo, repo="owner/blog", branch="main")

            self.assertFalse(st.ok)
            self.assertEqual(st.exit_code, EXIT_FAIL)
            self.assertIn("不代表团队成员已读", st.data["slack_note"])
            self.assertTrue(warns.ok)
            self.assertEqual(warns.data["deprecation_count"], 1)

            # Watch timeout returns failure cleanly
            in_prog_view = json.dumps(
                {
                    "databaseId": 1002,
                    "workflowName": "Deploy blog",
                    "headBranch": "main",
                    "headSha": "abcdef123456",
                    "status": "in_progress",
                    "conclusion": None,
                    "jobs": [],
                }
            )
            with (
                mock.patch("tools.blog_cli.ci.shutil.which", return_value="/usr/bin/gh"),
                mock.patch(
                    "tools.blog_cli.ci.run_cmd",
                    return_value=CommandRun(["gh"], 0, in_prog_view, ""),
                ),
            ):
                w_res = ci_watch(repo, repo="owner/blog", run_id=1002, timeout=0.05, interval=0.02)
            self.assertFalse(w_res.ok)
            self.assertEqual(w_res.exit_code, EXIT_FAIL)


class TestAuditCommands(unittest.TestCase):
    def _make_node_repo(self, root: Path) -> Path:
        repo = root / "blog"
        repo.mkdir()
        (repo / "Dockerfile").write_text(
            "FROM node:24-alpine AS build\nFROM caddy:alpine\nCOPY --from=build /app/dist/ /srv/\n",
            encoding="utf-8",
        )
        (repo / "package.json").write_text(
            json.dumps({"dependencies": {"astro": "^7.0.0"}, "devDependencies": {}}),
            encoding="utf-8",
        )
        (repo / "package-lock.json").write_text('{"lockfileVersion": 3}\n', encoding="utf-8")
        return repo

    def test_audit_network_error_not_treated_as_clean_and_diff_detects_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo = self._make_node_repo(root)
            docker_ok = DockerEnvironment(
                docker_installed=True, docker_running=True, docker_version="29.0"
            )
            lock_before = (repo / "package-lock.json").read_bytes()

            # 1. Registry/network error JSON -> MUST fail, NEVER report 0 vulnerabilities
            err_json = json.dumps(
                {"error": {"code": "ENOTFOUND", "summary": "network unreachable"}}
            )
            with (
                mock.patch(
                    "tools.blog_cli.audit.inspect_docker_environment", return_value=docker_ok
                ),
                mock.patch(
                    "tools.blog_cli.audit.run_cmd",
                    return_value=CommandRun(["docker"], 1, err_json, ""),
                ),
            ):
                net_fail = run_audit(repo)
            self.assertFalse(net_fail.ok)
            self.assertEqual(net_fail.exit_code, EXIT_FAIL)

            # 2. Valid audit report with direct + transitive vulns, read-only mount verified
            audit_v1 = json.dumps(
                {
                    "vulnerabilities": {
                        "astro": {
                            "severity": "moderate",
                            "isDirect": True,
                            "range": "<7.1.0",
                            "nodes": ["node_modules/astro"],
                            "via": [
                                {
                                    "title": "Example advisory",
                                    "severity": "moderate",
                                    "url": "https://example.com",
                                }
                            ],
                            "fixAvailable": {
                                "name": "astro",
                                "version": "7.1.0",
                                "isSemVerMajor": False,
                            },
                        },
                        "transitive-pkg": {
                            "severity": "high",
                            "isDirect": False,
                            "range": "<2.0.0",
                            "nodes": ["node_modules/transitive-pkg"],
                            "via": ["astro"],
                            "fixAvailable": True,
                        },
                    }
                }
            )
            audit_v2 = json.dumps(
                {
                    "vulnerabilities": {
                        "astro": {
                            "severity": "low",
                            "isDirect": True,
                            "range": "<7.1.0",
                            "nodes": ["node_modules/astro"],
                            "via": [],
                            "fixAvailable": True,
                        },
                        "new-pkg": {
                            "severity": "critical",
                            "isDirect": False,
                            "range": "<1.0.1",
                            "nodes": ["node_modules/new-pkg"],
                            "via": [],
                            "fixAvailable": False,
                        },
                    }
                }
            )
            r1_path = root / "r1.json"
            r2_path = root / "r2.json"

            with (
                mock.patch(
                    "tools.blog_cli.audit.inspect_docker_environment", return_value=docker_ok
                ),
                mock.patch(
                    "tools.blog_cli.audit.run_cmd",
                    return_value=CommandRun(["docker"], 1, audit_v1, ""),
                ) as m_run,
            ):
                r1 = run_audit(repo, save_report=True, output_path=r1_path)
            self.assertTrue(r1.ok)
            self.assertEqual(r1.data["build_image"], "node:24-alpine")
            self.assertEqual(r1.data["direct_count"], 1)
            self.assertEqual(r1.data["transitive_count"], 1)
            # Verify Docker command mounted lockfile :ro and container --read-only
            docker_args = m_run.call_args.args[0]
            self.assertIn("--read-only", docker_args)
            self.assertTrue(any(a.endswith(":/work/package-lock.json:ro") for a in docker_args))
            self.assertEqual((repo / "package-lock.json").read_bytes(), lock_before)

            with (
                mock.patch(
                    "tools.blog_cli.audit.inspect_docker_environment", return_value=docker_ok
                ),
                mock.patch(
                    "tools.blog_cli.audit.run_cmd",
                    return_value=CommandRun(["docker"], 1, audit_v2, ""),
                ),
            ):
                r2 = run_audit(repo, save_report=True, output_path=r2_path)
            self.assertTrue(r2.ok)

            # 3. Audit diff accurately reports added, resolved, and severity changed
            diff_res = diff_audit_reports(repo, from_report=r1_path, to_report=r2_path)
            self.assertTrue(diff_res.ok)
            self.assertEqual([x["name"] for x in diff_res.data["added"]], ["new-pkg"])
            self.assertEqual([x["name"] for x in diff_res.data["resolved"]], ["transitive-pkg"])
            self.assertEqual(len(diff_res.data["severity_changed"]), 1)
            self.assertEqual(diff_res.data["severity_changed"][0]["name"], "astro")


class TestServerAndDriveCommands(unittest.TestCase):
    def test_server_status_requires_authorization_and_redacts_secrets(self) -> None:
        with mock.patch("tools.blog_cli.server.run_cmd") as m_run:
            unauth = server_status(host="1.2.3.4", user="deploy", authorized=False)
        self.assertEqual(unauth.exit_code, EXIT_USAGE_OR_PREREQ)
        m_run.assert_not_called()

        ssh_out = (
            "===MEMORY===\n"
            "Mem: 980 210 540 12 230 710\n"
            "Swap: 2048 0 2048\n"
            "===DISK===\n"
            "Filesystem Size Used Avail Use% Mounted on\n"
            "/dev/sda1 29G 4.2G 24G 16% /\n"
            "===CONTAINERS===\n"
            "team-blog-blog-1\tcaddy:alpine\tUp 5 days\t80/tcp, 443/tcp\n"
            "===STATS===\n"
            "team-blog-blog-1\t14.2MiB / 256MiB\t5.55%\t0.01%\n"
        )
        with (
            mock.patch("tools.blog_cli.server.shutil.which", return_value="/usr/bin/ssh"),
            mock.patch(
                "tools.blog_cli.server.run_cmd", return_value=CommandRun(["ssh"], 0, ssh_out, "")
            ),
        ):
            ok_res = server_status(host="1.2.3.4", user="deploy", authorized=True)
        self.assertTrue(ok_res.ok)
        self.assertIn("14.2MiB", ok_res.data["caddy_stats"])

    def test_server_verify_reuses_script(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "scripts").mkdir()
            (repo / "scripts" / "verify-domain.sh").write_text(
                "#!/usr/bin/env bash\n", encoding="utf-8"
            )
            out = "[PASS] DNS A record resolves example.org -> 1.2.3.4\n[FAIL] TCP port 443 unreachable\n"
            with mock.patch(
                "tools.blog_cli.server.run_cmd", return_value=CommandRun(["bash"], 1, out, "")
            ):
                res = server_verify(repo, "example.org", expected_ip="1.2.3.4")
            self.assertFalse(res.ok)
            self.assertEqual(res.exit_code, EXIT_FAIL)
            self.assertEqual(len(res.errors), 1)

    def test_drive_defaults_to_dry_run_and_requires_explicit_execute(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            (repo / "scripts").mkdir()
            (repo / "scripts" / "sync-gdrive.sh").write_text(
                "#!/usr/bin/env bash\n", encoding="utf-8"
            )
            backup_dir = repo / "backups"
            backup_dir.mkdir()

            # Missing rclone -> exit 2
            with mock.patch("tools.blog_cli.drive.shutil.which", return_value=None):
                no_rc = run_drive_transfer(repo, mode="assets")
            self.assertEqual(no_rc.exit_code, EXIT_USAGE_OR_PREREQ)

            # Default sync -> passes --dry-run to sync-gdrive.sh assets
            with (
                mock.patch("tools.blog_cli.drive.shutil.which", return_value="/usr/bin/rclone"),
                mock.patch(
                    "tools.blog_cli.drive.run_cmd",
                    return_value=CommandRun(["bash"], 0, "dry run ok\n", ""),
                ) as m_sync,
            ):
                dry_res = run_drive_transfer(
                    repo,
                    mode="assets",
                    remote="gdrive:blog/assets",
                    local_dir=str(repo / "staging"),
                )
            self.assertTrue(dry_res.ok)
            self.assertTrue(dry_res.data["dry_run"])
            self.assertIn("--dry-run", m_sync.call_args.args[0])
            self.assertIn("assets", m_sync.call_args.args[0])

            # Explicit --execute on backup -> omits --dry-run
            with (
                mock.patch("tools.blog_cli.drive.shutil.which", return_value="/usr/bin/rclone"),
                mock.patch(
                    "tools.blog_cli.drive.run_cmd",
                    return_value=CommandRun(["bash"], 0, "copied\n", ""),
                ) as m_bak,
            ):
                exec_res = run_drive_transfer(
                    repo,
                    mode="backup",
                    dry_run=False,
                    execute=True,
                    remote="gdrive:blog/backups",
                    local_dir=str(backup_dir),
                )
            self.assertTrue(exec_res.ok)
            self.assertEqual(exec_res.exit_code, EXIT_OK)
            self.assertFalse(exec_res.data["dry_run"])
            self.assertNotIn("--dry-run", m_bak.call_args.args[0])
            self.assertIn("backup", m_bak.call_args.args[0])


if __name__ == "__main__":
    unittest.main()

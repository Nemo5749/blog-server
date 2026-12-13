"""Unit and integration tests for `blog status`."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.blog_cli.common import EXIT_OK
from tools.blog_cli.preview import DockerEnvironment
from tools.blog_cli.status import collect_status, format_status_text


def _git(cwd: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


class TestStatusCommand(unittest.TestCase):
    def _init_temp_repo(self, parent: Path) -> Path:
        repo = parent / "blog-repo"
        repo.mkdir()
        _git(repo, "init", "-b", "main")
        _git(repo, "config", "user.name", "Test User")
        _git(repo, "config", "user.email", "test@example.com")
        (repo / "README.md").write_text("# Test Blog\n", encoding="utf-8")
        _git(repo, "add", "README.md")
        _git(repo, "commit", "-m", "chore: initial commit")
        return repo

    def test_status_without_docker_upstream_or_archives_still_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._init_temp_repo(Path(tmp))
            stopped_docker = DockerEnvironment(
                docker_installed=True,
                docker_running=False,
                docker_error="Cannot connect to the Docker daemon",
                colima_checked=True,
                colima_installed=True,
                colima_status="stopped",
                colima_hint="检测到 Colima 未运行，可尝试执行 `colima start` 后重试。",
            )
            with mock.patch(
                "tools.blog_cli.status.inspect_docker_environment", return_value=stopped_docker
            ):
                result = collect_status(repo)

            self.assertTrue(result.ok)
            self.assertEqual(result.exit_code, EXIT_OK)
            self.assertEqual(result.data["git"]["branch"], "main")
            self.assertFalse(result.data["git"]["upstream"]["configured"])
            self.assertIsNone(result.data["archives"]["latest"])
            self.assertEqual(result.data["pending_acceptance"]["status"], "unknown")
            self.assertFalse(result.data["docker"]["running"])

            text = format_status_text(result, verbose=False)
            self.assertIn("未配置上游", text)
            self.assertIn("Colima", text)
            self.assertIn("待验收事项：未知", text)

    def test_status_counts_staged_unstaged_untracked_and_upstream_divergence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            remote = root / "remote.git"
            remote.mkdir()
            _git(remote, "init", "--bare")

            repo = self._init_temp_repo(root)
            _git(repo, "remote", "add", "origin", str(remote))
            _git(repo, "push", "-u", "origin", "main")

            # Make one local commit ahead of upstream.
            (repo / "notes.txt").write_text("hello\n", encoding="utf-8")
            _git(repo, "add", "notes.txt")
            _git(repo, "commit", "-m", "feat: add notes")

            # Create staged, unstaged, and untracked changes.
            (repo / "staged.txt").write_text("staged\n", encoding="utf-8")
            _git(repo, "add", "staged.txt")
            (repo / "README.md").write_text("# Updated\n", encoding="utf-8")
            (repo / "草稿 笔记.md").write_text("draft\n", encoding="utf-8")

            # Create an archive directory alongside the repo.
            arch_dir = root / "blog-archives" / "20261213-100000-pre-redesign"
            arch_dir.mkdir(parents=True)
            (arch_dir / "base-commit.txt").write_text("abc1234\n", encoding="utf-8")
            (arch_dir / "SHA256SUMS").write_text("", encoding="utf-8")
            (arch_dir / "source.zip").write_bytes(b"PK")

            # Create an explicit pending acceptance record.
            pending_file = repo / ".agents" / "pending-acceptance.json"
            pending_file.parent.mkdir(parents=True)
            pending_file.write_text(json.dumps({"items": ["首页日夜验收"]}), encoding="utf-8")

            with mock.patch(
                "tools.blog_cli.status.inspect_docker_environment",
                return_value=DockerEnvironment(docker_installed=False, docker_error="no docker"),
            ):
                result = collect_status(repo)

            self.assertTrue(result.ok)
            git_data = result.data["git"]
            self.assertEqual(git_data["staged_count"], 1)
            self.assertEqual(git_data["unstaged_count"], 1)
            self.assertEqual(git_data["untracked_count"], 2)  # 草稿 笔记.md + .agents/
            self.assertIn("草稿 笔记.md", git_data["untracked"])
            self.assertTrue(git_data["upstream"]["configured"])
            self.assertEqual(git_data["upstream"]["ahead"], 1)
            self.assertEqual(git_data["upstream"]["behind"], 0)
            self.assertFalse(git_data["upstream"]["refreshed"])
            self.assertIn("未执行 git fetch", git_data["upstream"]["note"])

            self.assertEqual(
                result.data["archives"]["latest"]["id"], "20261213-100000-pre-redesign"
            )
            self.assertEqual(result.data["archives"]["latest"]["commit"], "abc1234")
            self.assertEqual(result.data["pending_acceptance"]["status"], "recorded")
            self.assertEqual(result.data["pending_acceptance"]["items"], ["首页日夜验收"])

            verbose_text = format_status_text(result, verbose=True)
            self.assertIn("草稿 笔记.md", verbose_text)
            self.assertIn("首页日夜验收", verbose_text)


if __name__ == "__main__":
    unittest.main()

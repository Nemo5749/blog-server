"""Unit and integration tests for T3 snapshot archiving, verification, preview, and visual diff."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tools.blog_cli.__main__ import _normalize_argv
from tools.blog_cli.common import EXIT_FAIL, EXIT_OK, EXIT_USAGE_OR_PREREQ, CommandRun
from tools.blog_cli.preview import DockerEnvironment
from tools.blog_cli.snapshot import (
    collect_build_input_files,
    create_snapshot,
    generate_sha256sums,
    list_snapshots,
    preview_snapshot,
    verify_snapshot,
)
from tools.blog_cli.ui_diff import run_ui_diff

try:
    from PIL import Image, ImageDraw

    HAS_PIL = True
except ImportError:
    HAS_PIL = False

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(cwd: Path, *args: str) -> None:
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")


class TestSnapshotAndDiff(unittest.TestCase):
    def _make_git_workspace(self, root: Path) -> Path:
        repo = root / "blog"
        (repo / "src" / "pages").mkdir(parents=True)
        (repo / "src" / "content" / "posts" / "first-post").mkdir(parents=True)
        (repo / "public").mkdir(parents=True)
        (repo / "assets" / "design" / "soup-pot" / "scene").mkdir(parents=True)

        (repo / "Dockerfile").write_text("FROM caddy:alpine\n", encoding="utf-8")
        (repo / ".dockerignore").write_text("**\n!src/**\n", encoding="utf-8")
        (repo / "Caddyfile").write_text(
            ":80 {\n  root * /srv\n  file_server\n}\n", encoding="utf-8"
        )
        (repo / "package.json").write_text('{"name":"blog"}\n', encoding="utf-8")
        (repo / "package-lock.json").write_text("{}\n", encoding="utf-8")
        (repo / "astro.config.mjs").write_text("export default {};\n", encoding="utf-8")
        (repo / "tsconfig.json").write_text("{}\n", encoding="utf-8")
        (repo / "src" / "pages" / "index.astro").write_text("<h1>Original</h1>\n", encoding="utf-8")
        (repo / "src" / "content" / "posts" / "first-post" / "index.md").write_text(
            "---\ntitle: Hi\ndescription: D\npublished: 2026-12-12\n---\nBody\n",
            encoding="utf-8",
        )
        (repo / "public" / "avatar.jpg").write_bytes(b"jpg-bytes")
        (repo / "assets" / "design" / "soup-pot" / "scene" / "day.webp").write_bytes(b"webp")
        (repo / "assets" / "design" / "soup-pot" / "motion.js").write_text(
            "// js\n", encoding="utf-8"
        )

        _git(repo, "init", "-b", "main")
        _git(repo, "config", "user.name", "Test")
        _git(repo, "config", "user.email", "test@example.com")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "chore: init")
        return repo

    def test_snapshot_shorthand_normalization(self) -> None:
        self.assertEqual(
            _normalize_argv(["snapshot", "pre-home-redesign", "--json"]),
            ["snapshot", "create", "pre-home-redesign", "--json"],
        )
        self.assertEqual(_normalize_argv(["snapshot", "list"]), ["snapshot", "list"])
        self.assertEqual(
            _normalize_argv(["--json", "snapshot", "verify", "abc"]),
            ["--json", "snapshot", "verify", "abc"],
        )

    def test_build_whitelist_restores_uncommitted_files_and_excludes_secrets_and_escaping_symlinks(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo = self._make_git_workspace(root)

            # Uncommitted edit + untracked build assets
            (repo / "src" / "pages" / "index.astro").write_text(
                "<h1>Uncommitted Redesign</h1>\n", encoding="utf-8"
            )
            (repo / "public" / "untracked-hero.webp").write_bytes(b"NEW-HERO-DATA")
            (repo / "src" / "content" / "posts" / "draft-post").mkdir(parents=True)
            (repo / "src" / "content" / "posts" / "draft-post" / "index.md").write_text(
                "untracked post\n", encoding="utf-8"
            )

            # Forbidden files that MUST NOT enter source.zip
            (repo / ".env").write_text("SECRET=123\n", encoding="utf-8")
            (repo / "src" / ".env.local").write_text("API_KEY=abc\n", encoding="utf-8")
            (repo / "src" / "deploy.pem").write_text("PRIVATE KEY\n", encoding="utf-8")
            (repo / "public" / "raw-video.mp4").write_bytes(b"mp4data")
            (repo / "src" / "node_modules").mkdir()
            (repo / "src" / "node_modules" / "pkg.js").write_text("ignored\n", encoding="utf-8")

            outside_secret = root / "outside-secret.txt"
            outside_secret.write_text("DO-NOT-LEAK\n", encoding="utf-8")
            (repo / "public" / "escape-link.txt").symlink_to(outside_secret)

            files, excluded_links, excluded_files = collect_build_input_files(repo)
            rels = {p.relative_to(repo).as_posix() for p in files}

            self.assertIn("src/pages/index.astro", rels)
            self.assertIn("public/untracked-hero.webp", rels)
            self.assertIn("src/content/posts/draft-post/index.md", rels)
            self.assertIn("assets/design/soup-pot/scene/day.webp", rels)

            self.assertNotIn(".env", rels)
            self.assertNotIn("src/.env.local", rels)
            self.assertNotIn("src/deploy.pem", rels)
            self.assertNotIn("public/raw-video.mp4", rels)
            self.assertNotIn("src/node_modules/pkg.js", rels)
            self.assertNotIn("public/escape-link.txt", rels)
            self.assertIn("public/escape-link.txt", excluded_links)
            self.assertIn("src/deploy.pem", excluded_files)

            # Create a snapshot from a local site dir (skip screenshots to stay pure unit-level)
            site_src = root / "built-site"
            site_src.mkdir()
            (site_src / "index.html").write_text("<h1>Uncommitted Redesign</h1>", encoding="utf-8")

            res = create_snapshot(
                repo,
                "pre-redesign",
                site_source="dir",
                site_dir=site_src,
                skip_screenshots=True,
            )
            # Because skip_screenshots=True marks archive incomplete, verify source.zip restores uncommitted page
            self.assertFalse(res.ok)
            self.assertIn("screenshots/", res.data["missing_components"])
            archive_dir = Path(res.data["path"])
            with zipfile.ZipFile(archive_dir / "source.zip", "r") as zf:
                restored_index = zf.read("src/pages/index.astro").decode("utf-8")
                restored_hero = zf.read("public/untracked-hero.webp")
                names = set(zf.namelist())
            self.assertIn("Uncommitted Redesign", restored_index)
            self.assertEqual(restored_hero, b"NEW-HERO-DATA")
            self.assertNotIn("public/escape-link.txt", names)

    def test_verify_detects_tampering_and_supports_legacy_archives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo = self._make_git_workspace(root)
            archives = root / "blog-archives"

            # 1. Complete T3 archive -> passes, then tampered copy -> fails
            snap_dir = archives / "20261213-110000-valid"
            (snap_dir / "site").mkdir(parents=True)
            (snap_dir / "screenshots").mkdir(parents=True)
            (snap_dir / "site" / "index.html").write_text("<html>ok</html>", encoding="utf-8")
            (snap_dir / "screenshots" / "home__desktop__dark.png").write_bytes(b"\x89PNG")
            with zipfile.ZipFile(snap_dir / "source.zip", "w") as zf:
                zf.writestr("Dockerfile", "FROM caddy:alpine\n")
            (snap_dir / "manifest.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "id": snap_dir.name,
                        "complete": True,
                        "missing_components": [],
                        "git": {"branch": "main", "commit": "abc1234"},
                    }
                ),
                encoding="utf-8",
            )
            generate_sha256sums(snap_dir)

            ok_res = verify_snapshot(repo, snap_dir.name)
            self.assertTrue(ok_res.ok, msg=ok_res.errors)
            self.assertEqual(ok_res.exit_code, EXIT_OK)

            # Tamper a copy of the archive
            tampered_dir = root / "tampered-copy"
            shutil.copytree(snap_dir, tampered_dir)
            (tampered_dir / "site" / "index.html").write_text(
                "<html>TAMPERED</html>", encoding="utf-8"
            )
            bad_res = verify_snapshot(repo, str(tampered_dir))
            self.assertFalse(bad_res.ok)
            self.assertEqual(bad_res.exit_code, EXIT_FAIL)
            self.assertIn("site/index.html", bad_res.data["mismatches"])

            # 2. Legacy archive with source/ directory, base-commit.txt, no manifest.json
            legacy_dir = archives / "20261212-223154-legacy"
            (legacy_dir / "source").mkdir(parents=True)
            (legacy_dir / "site").mkdir(parents=True)
            (legacy_dir / "source" / "Caddyfile").write_text(":80\n", encoding="utf-8")
            (legacy_dir / "site" / "index.html").write_text("<html>old</html>", encoding="utf-8")
            (legacy_dir / "base-commit.txt").write_text("def460f\n", encoding="utf-8")
            generate_sha256sums(legacy_dir)

            leg_verify = verify_snapshot(repo, legacy_dir.name)
            self.assertTrue(leg_verify.ok, msg=leg_verify.errors)
            self.assertEqual(leg_verify.data["commit"], "def460f")
            self.assertEqual(leg_verify.data["components"]["source"], "source/")

            listed = list_snapshots(repo)
            self.assertTrue(listed.ok)
            self.assertEqual(listed.data["count"], 2)
            legacy_entry = next(s for s in listed.data["snapshots"] if s["id"] == legacy_dir.name)
            self.assertEqual(legacy_entry["branch"], "未知")
            self.assertEqual(legacy_entry["complete"], "未知")

    def test_snapshot_preview_rejects_reserved_ports_and_uses_readonly_loopback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo = self._make_git_workspace(root)
            for forbidden in (8080, 8081):
                res = preview_snapshot(repo, "any-id", port=forbidden)
                self.assertFalse(res.ok)
                self.assertEqual(res.exit_code, EXIT_USAGE_OR_PREREQ)

            snap_dir = root / "blog-archives" / "20261213-110000-demo"
            (snap_dir / "site").mkdir(parents=True)
            (snap_dir / "site" / "index.html").write_text("ok", encoding="utf-8")

            running_env = DockerEnvironment(
                docker_installed=True, docker_running=True, docker_version="29.0"
            )
            docker_calls: list[list[str]] = []

            def fake_run(args: list[str], **_kwargs: object) -> CommandRun:
                docker_calls.append(args)
                if args[:2] == ["docker", "inspect"]:
                    return CommandRun(args, 1, "", "No such object")
                if args[:2] == ["docker", "run"]:
                    return CommandRun(args, 0, "container-id\n", "")
                return CommandRun(args, 0, "", "")

            class FakeResp:
                status = 200

                def __enter__(self) -> FakeResp:
                    return self

                def __exit__(self, *_a: object) -> None:
                    return None

            class FakeOpener:
                def open(self, *_a: object, **_k: object) -> FakeResp:
                    return FakeResp()

            with (
                mock.patch(
                    "tools.blog_cli.snapshot.inspect_docker_environment", return_value=running_env
                ),
                mock.patch("tools.blog_cli.snapshot.run_cmd", side_effect=fake_run),
                mock.patch("tools.blog_cli.snapshot._is_port_listening", return_value=False),
                mock.patch(
                    "tools.blog_cli.snapshot.urllib.request.build_opener", return_value=FakeOpener()
                ),
            ):
                prev_res = preview_snapshot(repo, snap_dir.name, port=18808)

            self.assertTrue(prev_res.ok, msg=prev_res.errors)
            run_cmd_args = next(c for c in docker_calls if c[:2] == ["docker", "run"])
            self.assertIn("127.0.0.1:18808:80", run_cmd_args)
            self.assertTrue(any(arg.endswith(":/srv:ro") for arg in run_cmd_args))
            self.assertTrue(any(arg.endswith(":/etc/caddy/Caddyfile:ro") for arg in run_cmd_args))

    @unittest.skipUnless(HAS_PIL, "optional ui dependency group (pillow) not installed")
    def test_ui_diff_stable_on_identical_and_pinpoints_changed_region_without_mutating_baseline(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "blog"
            repo.mkdir()
            base_dir = root / "blog-archives" / "20261213-110000-base" / "screenshots"
            cur_dir = root / "current-shots"
            out_same = root / "diff-same"
            out_changed = root / "diff-changed"
            base_dir.mkdir(parents=True)
            cur_dir.mkdir(parents=True)

            base_img = Image.new("RGB", (200, 160), (250, 245, 235))
            base_png = base_dir / "home__desktop__light.png"
            base_img.save(base_png)
            base_bytes_before = base_png.read_bytes()

            def _write_report(d: Path, img_path: Path, *, full_page: bool = True) -> None:
                (d / "report.json").write_text(
                    json.dumps(
                        {
                            "deterministic": True,
                            "full_page": full_page,
                            "shots": [
                                {
                                    "page": "home",
                                    "path": "/",
                                    "viewport": {"preset": "desktop", "width": 200, "height": 160},
                                    "requested_theme": "light",
                                    "actual_theme": "light",
                                    "full_page": full_page,
                                    "file": str(img_path),
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )

            _write_report(base_dir, base_png)

            # 1. Identical comparison -> 0% diff
            cur_png = cur_dir / "home__desktop__light.png"
            base_img.save(cur_png)
            _write_report(cur_dir, cur_png)

            same_res = run_ui_diff(
                repo,
                baseline="20261213-110000-base",
                current=str(cur_dir),
                output_dir=out_same,
            )
            self.assertTrue(same_res.ok, msg=same_res.errors)
            self.assertEqual(same_res.data["compared_count"], 1)
            self.assertEqual(same_res.data["changed_count"], 0)
            self.assertEqual(same_res.data["comparisons"][0]["diff_ratio"], 0.0)
            self.assertFalse(same_res.data["baseline_updated"])

            # 2. Introduce a visual change at exact box (40, 30) -> (120, 90)
            changed_img = base_img.copy()
            draw = ImageDraw.Draw(changed_img)
            draw.rectangle((40, 30, 119, 89), fill=(220, 40, 40))
            changed_img.save(cur_png)

            diff_res = run_ui_diff(
                repo,
                baseline="20261213-110000-base",
                current=str(cur_dir),
                output_dir=out_changed,
            )
            self.assertTrue(diff_res.ok, msg=diff_res.errors)
            self.assertEqual(diff_res.data["changed_count"], 1)
            comp = diff_res.data["comparisons"][0]
            self.assertGreater(comp["diff_ratio"], 0.1)
            self.assertEqual(comp["changed_bbox"], [40, 30, 120, 90])
            self.assertTrue(Path(comp["diff_image"]).is_file())
            self.assertEqual(len(diff_res.data["manual_review_items"]), 1)
            # Baseline PNG was NEVER mutated
            self.assertEqual(base_png.read_bytes(), base_bytes_before)

            # 3. Mismatched rendering condition (full_page=False) -> skipped, not falsely compared
            _write_report(cur_dir, cur_png, full_page=False)
            incomp_res = run_ui_diff(
                repo,
                baseline="20261213-110000-base",
                current=str(cur_dir),
                output_dir=root / "diff-incomp",
            )
            self.assertFalse(incomp_res.ok)
            self.assertEqual(incomp_res.data["compared_count"], 0)
            self.assertEqual(incomp_res.data["skipped_count"], 1)

    def test_base_cli_does_not_import_pillow(self) -> None:
        code = (
            "import sys; "
            "from tools.blog_cli.__main__ import main; "
            "assert main(['snapshot', '--help']) == 0; "
            "assert 'PIL' not in sys.modules and 'playwright' not in sys.modules"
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


if __name__ == "__main__":
    unittest.main()

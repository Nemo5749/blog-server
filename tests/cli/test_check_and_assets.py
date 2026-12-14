"""Unit and temp-repo integration tests for T4 `blog check` and `blog assets`."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.blog_cli.assets import find_unused_assets, optimize_assets, scan_assets
from tools.blog_cli.check import run_preflight_check
from tools.blog_cli.common import EXIT_FAIL, EXIT_OK, EXIT_USAGE_OR_PREREQ

try:
    from PIL import Image

    HAS_PIL = True
except ImportError:
    HAS_PIL = False

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout


def _make_min_blog_repo(root: Path) -> Path:
    repo = root / "blog"
    (repo / "src" / "content" / "posts" / "hello").mkdir(parents=True)
    (repo / "public").mkdir(parents=True)
    (repo / "astro.config.mjs").write_text(
        "export default { output: 'static' };\n", encoding="utf-8"
    )
    (repo / "Dockerfile").write_text(
        "FROM node:24-alpine AS build\nFROM caddy:alpine\nCOPY --from=build /app/dist/ /srv/\n",
        encoding="utf-8",
    )
    (repo / ".dockerignore").write_text(
        "**\n!src/**\n!public/**\n**/.env\n**/*.key\n**/*.pem\n",
        encoding="utf-8",
    )
    (repo / ".gitignore").write_text("/assets/music/originals/\n", encoding="utf-8")
    (repo / "src" / "content" / "posts" / "hello" / "index.md").write_text(
        "---\ntitle: Hi\ndescription: D\npublished: 2026-12-12\n---\n\nHello.\n",
        encoding="utf-8",
    )
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: init")
    return repo


class TestSizeExceptions(unittest.TestCase):
    def test_only_listed_files_get_a_larger_cap(self) -> None:
        from tools.blog_cli.common import SIZE_EXCEPTIONS, size_limit

        one_mib = 1024 * 1024
        listed = "public/music/lake/liu-shui.opus"
        self.assertIn(listed, SIZE_EXCEPTIONS)
        self.assertEqual(size_limit(listed, one_mib), SIZE_EXCEPTIONS[listed])
        self.assertEqual(size_limit("./" + listed, one_mib), SIZE_EXCEPTIONS[listed])
        self.assertEqual(size_limit("public/music/lake/other.opus", one_mib), one_mib)
        self.assertEqual(size_limit("public/huge.bin", one_mib), one_mib)

    def test_listed_file_is_still_capped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_min_blog_repo(Path(tmp).resolve())
            target = repo / "public" / "music" / "lake" / "liu-shui.opus"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"\x00" * (2 * 1024 * 1024))
            _git(repo, "add", "public/music/lake/liu-shui.opus")
            res = run_preflight_check(repo)
            flagged = {
                i.get("file")
                for i in res.data["staged"]["issues"]
                if i["check"] == "large_file_limit"
            }
            self.assertNotIn("public/music/lake/liu-shui.opus", flagged)
            target.write_bytes(b"\x00" * (3 * 1024 * 1024 + 1))
            _git(repo, "add", "public/music/lake/liu-shui.opus")
            res = run_preflight_check(repo)
            flagged = {
                i.get("file")
                for i in res.data["staged"]["issues"]
                if i["check"] == "large_file_limit"
            }
            self.assertIn("public/music/lake/liu-shui.opus", flagged)


class TestPreflightCheck(unittest.TestCase):
    def test_detects_oversized_sensitive_conflict_syntax_and_post_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_min_blog_repo(Path(tmp).resolve())

            # Oversized (> 1 MiB) staged file
            (repo / "public" / "huge.bin").write_bytes(b"\x00" * (1024 * 1024 + 128))
            _git(repo, "add", "public/huge.bin")

            # Sensitive file (untracked)
            (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")

            # Merge conflict + invalid JSON
            (repo / "broken.json").write_text("{bad json\n", encoding="utf-8")
            (repo / "conflict.txt").write_text(
                "<<<<<<< HEAD\na\n=======\nb\n>>>>>>> main\n", encoding="utf-8"
            )

            # Bad post relative path + Google Drive link (but code block example is ignored!)
            (repo / "src" / "content" / "posts" / "hello" / "index.md").write_text(
                "---\ntitle: Hi\n---\n\n"
                "```md\n![example](./ignored-in-code-fence.png)\n```\n\n"
                "![missing](./missing.png)\n"
                "[drive](https://drive.google.com/file/d/123)\n",
                encoding="utf-8",
            )

            res = run_preflight_check(repo)
            self.assertFalse(res.ok)
            self.assertEqual(res.exit_code, EXIT_FAIL)

            staged_checks = {i["check"] for i in res.data["staged"]["issues"]}
            wt_checks = {i["check"] for i in res.data["worktree"]["issues"]}
            proj_checks = {i["check"] for i in res.data["project"]["issues"]}

            self.assertIn("large_file_limit", staged_checks)
            self.assertIn("sensitive_file", wt_checks)
            self.assertIn("check_json", wt_checks)
            self.assertIn("merge_conflict", wt_checks)
            self.assertIn("post_relative_path", proj_checks)
            # Code-fence image example must NOT be flagged
            proj_msgs = "\n".join(i["message"] for i in res.data["project"]["issues"])
            self.assertNotIn("ignored-in-code-fence.png", proj_msgs)

    def test_partially_staged_file_readonly_immutability_and_explicit_fix_never_stages(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_min_blog_repo(Path(tmp).resolve())
            py_file = repo / "demo.py"

            # Version A staged: trailing whitespace & missing EOF newline
            staged_bytes = b"x = 1   "
            py_file.write_bytes(staged_bytes)
            _git(repo, "add", "demo.py")

            # Version B in worktree: unused import + trailing whitespace + no newline
            worktree_bytes = b"import os\nx=2   "
            py_file.write_bytes(worktree_bytes)

            index_before = _git(repo, "ls-files", "-s")
            file_before = py_file.read_bytes()

            # 1. Read-only full check separates staged vs worktree and mutates NOTHING
            full_res = run_preflight_check(repo)
            self.assertFalse(full_res.ok)
            self.assertEqual(py_file.read_bytes(), file_before)
            self.assertEqual(_git(repo, "ls-files", "-s"), index_before)

            staged_kinds = {i["check"] for i in full_res.data["staged"]["issues"]}
            wt_kinds = {i["check"] for i in full_res.data["worktree"]["issues"]}
            self.assertIn("trailing_whitespace", staged_kinds)
            self.assertIn("end_of_file", staged_kinds)
            self.assertIn("ruff_lint", wt_kinds)

            # 2. Read-only --staged ignores worktree and mutates NOTHING
            staged_res = run_preflight_check(repo, staged_only=True)
            self.assertFalse(staged_res.ok)
            self.assertEqual(staged_res.data["worktree"]["files_checked"], 0)
            self.assertEqual(py_file.read_bytes(), file_before)
            self.assertEqual(_git(repo, "ls-files", "-s"), index_before)

            # 3. --staged + --fix rejected
            conflict_res = run_preflight_check(repo, staged_only=True, fix=True)
            self.assertEqual(conflict_res.exit_code, EXIT_USAGE_OR_PREREQ)

            # 4. Explicit --fix repairs worktree file, returns diff, and NEVER alters Git index!
            fix_res = run_preflight_check(repo, fix=True)
            self.assertIn("demo.py", fix_res.data["fixed_files"])
            self.assertFalse(fix_res.data["auto_staged"])
            self.assertEqual(fix_res.data["worktree"]["issues"], [])
            # Index MUST still hold original staged blob (still has staged issues until user stages manually)
            self.assertEqual(_git(repo, "ls-files", "-s"), index_before)
            self.assertNotEqual(py_file.read_bytes(), file_before)


class TestAssetsCommands(unittest.TestCase):
    def test_scan_and_unused_detect_duplicates_raw_leaks_and_keep_well_known(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _make_min_blog_repo(Path(tmp).resolve())
            # Minimal valid 1x1 PNG bytes
            png_1x1 = (
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00"
                b"\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
            )
            (repo / "public" / "used.png").write_bytes(png_1x1)
            (repo / "public" / "dup-unused.png").write_bytes(png_1x1)
            (repo / "public" / "favicon.svg").write_text(
                '<svg viewBox="0 0 16 16"></svg>', encoding="utf-8"
            )
            (repo / "src" / "pages").mkdir(parents=True)
            (repo / "src" / "pages" / "index.astro").write_text(
                '<img src="/used.png" />\n', encoding="utf-8"
            )

            # Protected ignored raw master vs exposed raw master in public/
            (repo / "assets" / "music" / "originals").mkdir(parents=True)
            (repo / "assets" / "music" / "originals" / "master.flac").write_bytes(b"fLaC1234")
            (repo / "public" / "leak.flac").write_bytes(b"fLaC5678")

            scan_res = scan_assets(repo)
            self.assertFalse(scan_res.ok)
            self.assertEqual(scan_res.data["raw_protected_count"], 1)
            self.assertEqual([r["path"] for r in scan_res.data["raw_risks"]], ["public/leak.flac"])
            self.assertEqual(len(scan_res.data["duplicates"]), 1)
            self.assertEqual(
                sorted(scan_res.data["duplicates"][0]["paths"]),
                ["public/dup-unused.png", "public/used.png"],
            )

            unused_res = find_unused_assets(repo)
            self.assertTrue(unused_res.ok)
            ref_paths = {x["path"] for x in unused_res.data["referenced"]}
            kept_paths = {x["path"] for x in unused_res.data["kept_uncertain"]}
            unused_paths = {x["path"] for x in unused_res.data["suspected_unused"]}
            self.assertIn("public/used.png", ref_paths)
            self.assertIn("public/favicon.svg", kept_paths)
            self.assertIn("public/dup-unused.png", unused_paths)
            # Read-only: suspected unused file MUST still exist
            self.assertTrue((repo / "public" / "dup-unused.png").is_file())

    @unittest.skipUnless(HAS_PIL, "optional ui dependency group (pillow) not installed")
    def test_optimize_preserves_originals_alpha_and_animation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src_dir = root / "in-assets"
            out_dir = root / "out-webp"
            src_dir.mkdir()

            # 1. Transparent RGBA PNG
            alpha_png = src_dir / "badge.png"
            im_rgba = Image.new("RGBA", (120, 80), (40, 120, 80, 128))
            im_rgba.save(alpha_png)
            alpha_orig_bytes = alpha_png.read_bytes()

            # 2. Animated 3-frame GIF
            anim_gif = src_dir / "simmer.gif"
            frames = [
                Image.new("RGB", (64, 64), (200, 80, 40)),
                Image.new("RGB", (64, 64), (40, 160, 80)),
                Image.new("RGB", (64, 64), (40, 80, 200)),
            ]
            frames[0].save(anim_gif, save_all=True, append_images=frames[1:], duration=100, loop=0)
            anim_orig_bytes = anim_gif.read_bytes()

            # Reject same input/output dir
            same_err = optimize_assets(input_path=src_dir, output_dir=src_dir)
            self.assertEqual(same_err.exit_code, EXIT_USAGE_OR_PREREQ)

            opt_res = optimize_assets(input_path=src_dir, output_dir=out_dir, quality=80)
            self.assertTrue(opt_res.ok, msg=opt_res.errors)
            self.assertEqual(opt_res.exit_code, EXIT_OK)
            self.assertFalse(opt_res.data["originals_modified"])
            self.assertFalse(opt_res.data["references_modified"])

            # Originals untouched
            self.assertEqual(alpha_png.read_bytes(), alpha_orig_bytes)
            self.assertEqual(anim_gif.read_bytes(), anim_orig_bytes)

            # Outputs preserve alpha and animation
            out_alpha = out_dir / "badge.webp"
            out_anim = out_dir / "simmer.webp"
            self.assertTrue(out_alpha.is_file())
            self.assertTrue(out_anim.is_file())
            with Image.open(out_alpha) as w_alpha:
                self.assertIn("A", w_alpha.mode)
            with Image.open(out_anim) as w_anim:
                self.assertTrue(getattr(w_anim, "is_animated", False))
                self.assertEqual(getattr(w_anim, "n_frames", 1), 3)

    def test_check_and_assets_scan_do_not_import_pillow_or_playwright(self) -> None:
        code = (
            "import sys; "
            "from tools.blog_cli.__main__ import main; "
            "assert main(['assets', 'scan']) == 0; "
            "assert main(['check', '--staged']) == 0; "
            "assert 'PIL' not in sys.modules and 'playwright' not in sys.modules"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)


if __name__ == "__main__":
    unittest.main()

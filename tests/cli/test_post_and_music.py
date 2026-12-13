"""Unit and temp-dir integration tests for T5 `blog post` and `blog music` commands."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from tools.blog_cli.common import EXIT_FAIL, EXIT_OK, EXIT_USAGE_OR_PREREQ
from tools.blog_cli.music import add_music_track, check_music
from tools.blog_cli.post import check_posts, create_post, preview_post


def _start_server(routes: dict[str, tuple[int, str, bytes]]) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            entry = routes.get(self.path)
            if entry is None:
                self.send_response(404)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"404")
                return
            st, ctype, body = entry
            self.send_response(st)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    h, p = server.server_address
    return server, f"http://{h}:{p}"


class TestPostCommands(unittest.TestCase):
    def test_create_post_rejects_duplicate_and_invalid_slugs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            (repo / "src" / "content" / "posts").mkdir(parents=True)

            # Invalid slugs & path traversal rejected
            for bad in ("../escape", "UpperCase", "has space", "a/b", "-leading"):
                res = create_post(repo, bad)
                self.assertEqual(res.exit_code, EXIT_USAGE_OR_PREREQ)

            # Valid creation with images dir
            ok_res = create_post(
                repo,
                "ssh-guide",
                title="SSH 指南",
                description="一篇简短摘要",
                published="2026-12-13",
                author="Nemo",
                tags=["SSH", "工具"],
                featured=True,
                with_images_dir=True,
            )
            self.assertTrue(ok_res.ok, msg=ok_res.errors)
            md_path = repo / "src" / "content" / "posts" / "ssh-guide" / "index.md"
            self.assertTrue(md_path.is_file())
            self.assertTrue((repo / "src" / "content" / "posts" / "ssh-guide" / "images").is_dir())
            original_content = md_path.read_text(encoding="utf-8")
            self.assertIn("title: SSH 指南", original_content)
            self.assertIn("featured: true", original_content)

            # Duplicate slug rejected without overwriting
            dup_res = create_post(repo, "ssh-guide", title="Overwrite Attempt")
            self.assertFalse(dup_res.ok)
            self.assertEqual(dup_res.exit_code, EXIT_USAGE_OR_PREREQ)
            self.assertEqual(md_path.read_text(encoding="utf-8"), original_content)

    def test_post_check_validates_images_links_anchors_code_fences_and_live_rss(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            post_dir = repo / "src" / "content" / "posts" / "demo-post"
            post_dir.mkdir(parents=True)
            (post_dir / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\n1234")
            (post_dir / "index.md").write_text(
                "---\n"
                "title: Demo Post\n"
                "description: Valid summary\n"
                "published: 2026-12-12\n"
                "updated: 2026-12-13\n"
                "tags:\n"
                "  - Demo\n"
                "---\n\n"
                "## 第一节\n\n"
                "看图 ![示意图](./diagram.png)，[回到第一节](#第一节)，[返回首页](../../)，"
                "[外链](https://example.com/doc)。\n\n"
                "行内示例 `![fake](./not-real.png)` 和 `http://localhost:8080/fake` 应被忽略。\n\n"
                "```markdown\n"
                "![code-fence](./does-not-exist.png)\n"
                "[bad](http://localhost:8080/posts/foo/)\n"
                "[drive](https://drive.google.com/file/d/abc)\n"
                "```\n",
                encoding="utf-8",
            )

            # 1. Offline static validation passes and ignores code-fence / inline examples
            res = check_posts(repo, offline=True)
            self.assertTrue(res.ok, msg=res.errors)
            self.assertEqual(res.data["images_checked"], 1)
            self.assertEqual(res.data["external_links_seen"], 1)

            # 2. Live URL + RSS check against local mock server
            rss_ok = (
                '<?xml version="1.0"?><rss><channel>'
                "<item><link>http://localhost:8080/posts/demo-post/</link></item>"
                "</channel></rss>"
            ).encode("utf-8")
            server, base_url = _start_server(
                {
                    "/rss.xml": (200, "application/xml", rss_ok),
                    "/posts/demo-post/": (200, "text/html; charset=utf-8", b"<html>ok</html>"),
                }
            )
            try:
                live_res = check_posts(
                    repo, base_url=base_url, expected_site_url="http://localhost:8080"
                )
                self.assertTrue(live_res.ok, msg=live_res.errors)
                self.assertTrue(live_res.data["live_checked"])

                prev_res = preview_post(repo, "demo-post", base_url=base_url, rebuild=False)
                self.assertTrue(prev_res.ok, msg=prev_res.errors)
                self.assertTrue(prev_res.data["url"].endswith("/posts/demo-post/"))
            finally:
                server.shutdown()
                server.server_close()

            # 3. Introduce broken image, broken internal link, broken anchor, hardcoded own domain, bad updated date
            (post_dir / "index.md").write_text(
                "---\n"
                "title: Broken\n"
                "description: Desc\n"
                "published: 2026-12-13\n"
                "updated: 2026-12-10\n"
                "---\n\n"
                "## 标题\n\n"
                "![missing](./nope.png)\n"
                "[bad-anchor](#不存在)\n"
                "[bad-internal](/posts/missing-post/)\n"
                "[hardcoded](https://myblog.example.org/posts/demo-post/)\n",
                encoding="utf-8",
            )
            bad_res = check_posts(repo, own_domains=["myblog.example.org"], offline=True)
            self.assertFalse(bad_res.ok)
            self.assertEqual(bad_res.exit_code, EXIT_FAIL)
            kinds = {i["check"] for i in bad_res.data["issues"]}
            self.assertIn("frontmatter_date", kinds)
            self.assertIn("post_image", kinds)
            self.assertIn("post_anchor", kinds)
            self.assertIn("post_link", kinds)
            self.assertIn("post_hardcoded_domain", kinds)


class TestMusicCommands(unittest.TestCase):
    def _make_music_repo(self, root: Path) -> Path:
        repo = root / "blog"
        (repo / "src" / "data" / "music").mkdir(parents=True)
        (repo / "src" / "components").mkdir(parents=True)
        (repo / "public" / "music" / "hills").mkdir(parents=True)
        (repo / "public" / "music" / "lake").mkdir(parents=True)

        (repo / "public" / "music" / "hills" / "song1.opus").write_bytes(b"OggS-audio-1")
        (repo / "public" / "music" / "hills" / "song1.jpg").write_bytes(b"\xff\xd8\xff\xe0jpg")
        (repo / "public" / "music" / "lake" / "song2.mp3").write_bytes(b"ID3-audio-2")

        (repo / "src" / "data" / "music" / "song1.json").write_text(
            json.dumps([[0.0, "第一行"], [5.0, "第二行"], [12.0, "第三行"]], ensure_ascii=False),
            encoding="utf-8",
        )
        (repo / "src" / "data" / "music" / "index.ts").write_text(
            "import song1Lyrics from './song1.json';\n"
            "const hills = [\n"
            "    {\n"
            "        title: '山间曲',\n"
            "        url: '/music/hills/song1.opus',\n"
            "        cover: '/music/hills/song1.jpg',\n"
            "        duration: 20,\n"
            "        lines: song1Lyrics,\n"
            "    },\n"
            "];\n"
            "const lake = [\n"
            "    {\n"
            "        title: '湖畔曲',\n"
            "        url: '/music/lake/song2.mp3',\n"
            "        duration: 30,\n"
            "        lines: [[0, '湖面微风'], [10, '水波轻轻']],\n"
            "    },\n"
            "];\n"
            "export const playlists = { hills: { tracks: hills }, lake: { tracks: lake } };\n",
            encoding="utf-8",
        )
        (repo / "src" / "components" / "MusicPlayer.astro").write_text(
            "---\nconst { tracks } = playlists[edition];\nconst first = tracks[0];\n---\n"
            '<strong class="song-title">{first.title}</strong>'
            '<input type="range" max={first.duration} />\n',
            encoding="utf-8",
        )
        return repo

    def test_missing_music_component_reports_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            (repo / "src" / "content" / "posts").mkdir(parents=True)
            res = check_music(repo)
            self.assertFalse(res.ok)
            self.assertEqual(res.exit_code, EXIT_USAGE_OR_PREREQ)
            self.assertFalse(res.data["component_present"])

    def test_music_check_detects_timeline_errors_and_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_music_repo(Path(tmp).resolve())

            # Mock ffprobe unavailable so dummy bytes don't fail ffprobe decoding
            with mock.patch("tools.blog_cli.music.shutil.which", return_value=None):
                ok_res = check_music(repo)
            self.assertTrue(ok_res.ok, msg=ok_res.errors)

            # Break timeline: doesn't start at 0, non-increasing, and exceeds duration 20s
            (repo / "src" / "data" / "music" / "song1.json").write_text(
                json.dumps([[2.0, "错开头"], [1.5, "倒退"], [25.0, "超时"]], ensure_ascii=False),
                encoding="utf-8",
            )
            with mock.patch("tools.blog_cli.music.shutil.which", return_value=None):
                bad_res = check_music(repo)
            self.assertFalse(bad_res.ok)
            kinds = {i["check"] for i in bad_res.data["issues"]}
            self.assertIn("music_lyrics_start", kinds)
            self.assertIn("music_lyrics_order", kinds)
            self.assertIn("music_lyrics_overflow", kinds)

    def test_music_add_preview_and_apply_in_temp_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo = self._make_music_repo(root)

            new_audio = root / "morning.opus"
            new_audio.write_bytes(b"OggS-morning")
            new_lyrics = root / "morning.json"
            new_lyrics.write_text(
                json.dumps([[0, "清晨"], [8.5, "阳光"]], ensure_ascii=False), encoding="utf-8"
            )

            ts_before = (repo / "src" / "data" / "music" / "index.ts").read_text(encoding="utf-8")

            # 1. Default dry-run previews changes without writing anything
            with mock.patch("tools.blog_cli.music.shutil.which", return_value=None):
                preview_res = add_music_track(
                    repo,
                    edition="hills",
                    title="清晨小调",
                    audio_source=new_audio,
                    duration=25.0,
                    lyrics_file=new_lyrics,
                    apply=False,
                )
            self.assertTrue(preview_res.ok)
            self.assertFalse(preview_res.data["applied"])
            self.assertFalse((repo / "public" / "music" / "hills" / "morning.opus").exists())
            self.assertEqual(
                (repo / "src" / "data" / "music" / "index.ts").read_text(encoding="utf-8"),
                ts_before,
            )

            # 2. --apply without --license-confirmed is rejected
            with mock.patch("tools.blog_cli.music.shutil.which", return_value=None):
                unlicensed = add_music_track(
                    repo,
                    edition="hills",
                    title="清晨小调",
                    audio_source=new_audio,
                    duration=25.0,
                    lyrics_file=new_lyrics,
                    apply=True,
                    license_confirmed=False,
                )
            self.assertEqual(unlicensed.exit_code, EXIT_USAGE_OR_PREREQ)

            # 3. --apply + --license-confirmed writes cleanly and passes music check
            with mock.patch("tools.blog_cli.music.shutil.which", return_value=None):
                applied = add_music_track(
                    repo,
                    edition="hills",
                    title="清晨小调",
                    audio_source=new_audio,
                    duration=25.0,
                    lyrics_file=new_lyrics,
                    apply=True,
                    license_confirmed=True,
                )
            self.assertTrue(applied.ok, msg=applied.errors)
            self.assertEqual(applied.exit_code, EXIT_OK)
            self.assertTrue((repo / "public" / "music" / "hills" / "morning.opus").is_file())
            self.assertIn(
                "清晨小调",
                (repo / "src" / "data" / "music" / "index.ts").read_text(encoding="utf-8"),
            )

            # 4. Duplicate filename rejected without overwriting existing track
            with mock.patch("tools.blog_cli.music.shutil.which", return_value=None):
                dup = add_music_track(
                    repo,
                    edition="hills",
                    title="覆盖尝试",
                    audio_source=new_audio,
                    duration=25.0,
                    apply=True,
                    license_confirmed=True,
                )
            self.assertEqual(dup.exit_code, EXIT_USAGE_OR_PREREQ)


if __name__ == "__main__":
    unittest.main()

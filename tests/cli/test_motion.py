"""Unit and integration tests for T7 animation extraction, analysis, and comparison."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.blog_cli.common import EXIT_OK, EXIT_USAGE_OR_PREREQ
from tools.blog_cli.motion import analyze_motion, compare_motion, extract_motion_frames

try:
    import cv2 as cv  # type: ignore[import-not-found]
    import numpy as np  # type: ignore[import-not-found]

    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestMotionCommands(unittest.TestCase):
    def test_missing_video_or_ffmpeg_returns_exit_two_clearly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            missing_video = root / "nonexistent.mp4"
            res = extract_motion_frames(root, input_video=missing_video)
            self.assertFalse(res.ok)
            self.assertEqual(res.exit_code, EXIT_USAGE_OR_PREREQ)
            self.assertIn("不存在", res.errors[0]["message"])

            real_dummy = root / "clip.mp4"
            real_dummy.write_bytes(b"dummy")
            with mock.patch("tools.blog_cli.motion.shutil.which", return_value=None):
                no_ff = extract_motion_frames(root, input_video=real_dummy)
            self.assertFalse(no_ff.ok)
            self.assertEqual(no_ff.exit_code, EXIT_USAGE_OR_PREREQ)
            self.assertIn("ffmpeg", no_ff.errors[0]["message"].lower())

    @unittest.skipUnless(
        HAS_CV2, "optional animation dependency group (opencv/numpy) not installed"
    )
    def test_synthetic_sequence_locates_jump_duplicate_low_conf_and_is_reproducible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            frames_dir = root / "seq" / "frames"
            frames_dir.mkdir(parents=True)

            # Build 12 deterministic frames with a wood-colored marker (BGR: 60, 90, 130 -> R=130, G=90, B=60)
            positions: list[tuple[int, int] | None] = [
                (40, 100),
                (44, 100),
                (48, 100),
                (52, 100),
                (56, 100),
                (56, 100),  # Frame 5: exact duplicate of frame 4
                (60, 100),
                (155, 100),  # Frame 7: known +95px jump!
                (159, 100),
                (163, 100),
                None,  # Frame 10: blank frame -> low confidence!
                (167, 100),
            ]
            for idx, pos in enumerate(positions):
                img = np.full((200, 240, 3), 240, dtype=np.uint8)
                if pos is not None:
                    cx, cy = pos
                    cv.rectangle(img, (cx - 12, cy - 22), (cx + 12, cy + 22), (60, 90, 130), -1)
                cv.imwrite(str(frames_dir / f"frame_{idx:04d}.png"), img)

            r1 = analyze_motion(root, input_path=root / "seq", output_dir=root / "out1")
            r2 = analyze_motion(root, input_path=root / "seq", output_dir=root / "out2")
            self.assertTrue(r1.ok, msg=r1.errors)
            self.assertTrue(r2.ok, msg=r2.errors)
            self.assertEqual(r1.exit_code, EXIT_OK)

            # Identical timeline & anomalies across repeated runs
            self.assertEqual(r1.data["points"], r2.data["points"])
            self.assertEqual(r1.data["anomalies"], r2.data["anomalies"])

            jump_frames = [j["frame"] for j in r1.data["anomalies"]["jumps"]]
            dup_frames = [d["frame"] for d in r1.data["anomalies"]["duplicate_frames"]]
            low_conf = r1.data["anomalies"]["low_confidence_intervals"]

            self.assertIn(7, jump_frames)
            self.assertIn(5, dup_frames)
            self.assertTrue(any(iv["start_frame"] <= 10 <= iv["end_frame"] for iv in low_conf))

    def test_compare_aligns_timeline_detects_jitter_and_preserves_soup_pot_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ref_file = root / "ref.json"
            cand_file = root / "cand.json"

            # Smooth reference trajectory (21 frames, 2.0s)
            ref_pts = [
                {
                    "frame": i,
                    "pts": i * 0.1,
                    "x": 100.0 + i * 5.0,
                    "y": 80.0,
                    "angle": 0.0,
                    "confidence": 1.0,
                }
                for i in range(21)
            ]
            # Candidate at 2x resolution & half speed (41 frames, 4.0s) with an injected jitter spike at midpoint
            cand_pts = []
            for i in range(41):
                x = 200.0 + i * 5.0
                y = 160.0 + (60.0 if i == 20 else 0.0)
                cand_pts.append(
                    {"frame": i, "pts": i * 0.1, "x": x, "y": y, "angle": 0.0, "confidence": 1.0}
                )

            ref_file.write_text(
                json.dumps({"resolution": [200, 200], "points": ref_pts}), encoding="utf-8"
            )
            cand_file.write_text(
                json.dumps({"resolution": [400, 400], "points": cand_pts}), encoding="utf-8"
            )

            # Identical self-compare -> 0 error, 0 jitter
            same = compare_motion(
                root, reference=ref_file, candidate=ref_file, output_dir=root / "cmp-same"
            )
            self.assertTrue(same.ok)
            self.assertEqual(same.data["metrics"]["max_error_px"], 0.0)
            self.assertEqual(same.data["suspected_jitter"], [])
            self.assertFalse(same.data["online_animation_modified"])

            # Scaled compare with injected midpoint jitter -> resolution aligned & jitter detected near t=0.5
            diff = compare_motion(
                root,
                reference=ref_file,
                candidate=cand_file,
                samples=41,
                jitter_threshold=10.0,
                output_dir=root / "cmp-diff",
            )
            self.assertTrue(diff.ok)
            self.assertEqual(diff.data["scale_mode"], "resolution")
            self.assertEqual(diff.data["scale_xy"], [0.5, 0.5])
            self.assertTrue(any(0.45 <= j["t_norm"] <= 0.55 for j in diff.data["suspected_jitter"]))

    def test_base_commands_do_not_import_cv2_or_numpy(self) -> None:
        code = (
            "import sys; "
            "from tools.blog_cli.__main__ import main; "
            "assert main(['motion', '--help']) == 0; "
            "assert 'cv2' not in sys.modules and 'numpy' not in sys.modules"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)


if __name__ == "__main__":
    unittest.main()

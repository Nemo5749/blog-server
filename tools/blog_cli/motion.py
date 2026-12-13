"""Reproducible animation frame extraction, trajectory analysis, and comparison."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
from pathlib import Path
from typing import Any

from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    create_report_dir,
    now_iso,
    redact_text,
    run_cmd,
)

DEFAULT_MOTION_REF = "assets/design/soup-pot/motion.json"
DEFAULT_PLAYBACK_REF = "assets/design/soup-pot/playback.json"
DEFAULT_TIMELINE_REF = "assets/design/soup-pot/timeline.json"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _probe_video_meta(video_path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if shutil.which("ffprobe") is None:
        return None, "未找到 ffprobe 命令"
    res = run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate,avg_frame_rate,duration:format=duration",
            "-of",
            "json",
            str(video_path),
        ],
        timeout=15.0,
    )
    if not res.ok:
        return None, redact_text((res.stderr or res.error or "ffprobe failed").strip())
    try:
        raw = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        return None, f"ffprobe JSON 解析失败：{exc}"

    streams = raw.get("streams") or []
    stream = streams[0] if streams else {}
    fmt = raw.get("format") or {}

    def _parse_fps(expr: str | None) -> float | None:
        if not expr or expr == "0/0":
            return None
        if "/" in expr:
            a, b = expr.split("/", 1)
            try:
                num, den = float(a), float(b)
                return round(num / den, 4) if den else None
            except ValueError:
                return None
        try:
            return float(expr)
        except ValueError:
            return None

    fps = _parse_fps(stream.get("avg_frame_rate")) or _parse_fps(stream.get("r_frame_rate"))
    dur_raw = stream.get("duration") or fmt.get("duration")
    duration = float(dur_raw) if dur_raw is not None else None
    width = int(stream["width"]) if stream.get("width") is not None else None
    height = int(stream["height"]) if stream.get("height") is not None else None
    return {"width": width, "height": height, "fps": fps, "duration": duration}, None


def _parse_crop(
    crop_spec: str | None, repo_root: Path, preset: str | None
) -> tuple[list[int] | None, str | None]:
    if crop_spec:
        parts = [p.strip() for p in crop_spec.split(",")]
        if len(parts) != 4 or not all(p.isdigit() for p in parts):
            return None, f"无效的 --crop `{crop_spec}`；需为 x,y,w,h 四个非负整数"
        vals = [int(p) for p in parts]
        if vals[2] <= 0 or vals[3] <= 0:
            return None, "裁剪宽度与高度必须大于 0"
        return vals, None
    if preset == "soup-pot":
        tl = repo_root / DEFAULT_TIMELINE_REF
        if tl.is_file():
            try:
                raw = json.loads(tl.read_text(encoding="utf-8"))
                crop_xywh = raw.get("cropXYWH")
                if isinstance(crop_xywh, list) and len(crop_xywh) == 4:
                    return [int(v) for v in crop_xywh], None
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        return [1000, 10, 270, 420], None
    return None, None


def extract_motion_frames(
    repo_root: Path,
    *,
    input_video: Path,
    start: float = 0.0,
    end: float | None = None,
    duration: float | None = None,
    fps: float | None = None,
    crop: str | None = None,
    preset: str | None = None,
    output_dir: Path | None = None,
) -> CommandResult:
    """Extract deterministic PNG frames from a video range to a directory outside Git."""
    video = input_video.resolve()
    if not video.is_file():
        return CommandResult(
            ok=False,
            summary=f"未找到原始视频文件：{video}（原始视频保存在 Git 之外，请确认路径正确）。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "source_video", "status": "failed", "path": str(video)}],
            errors=[
                {
                    "check": "source_video",
                    "message": f"视频文件不存在：{video}",
                    "next_step": "提供存在的本地视频路径（如 assets/staging/soup-pot-ref/clip-00m13s-to-00m27s.mp4），其他 CLI 命令不受影响。",
                }
            ],
        )

    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        return CommandResult(
            ok=False,
            summary="缺少 FFmpeg / ffprobe 工具，无法执行视频抽帧（其他 CLI 命令可独立运行）。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[{"name": "ffmpeg", "status": "failed"}],
            errors=[
                {
                    "check": "ffmpeg",
                    "message": "系统未找到 ffmpeg 或 ffprobe。",
                    "next_step": "安装 FFmpeg 后重试（macOS: `brew install ffmpeg`）。",
                }
            ],
        )

    if start < 0:
        return CommandResult(
            ok=False,
            summary=f"无效起始时间 `--start {start}`（不能为负数）。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": "start < 0"}],
        )
    if end is not None and duration is not None:
        return CommandResult(
            ok=False,
            summary="参数冲突：`--end` 与 `--duration` 不能同时指定。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": "--end 与 --duration 互斥"}],
        )
    if end is not None and end <= start:
        return CommandResult(
            ok=False,
            summary=f"`--end`（{end}s）必须大于 `--start`（{start}s）。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": "end <= start"}],
        )
    if duration is not None and duration <= 0:
        return CommandResult(
            ok=False,
            summary=f"`--duration`（{duration}s）必须大于 0。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": "duration <= 0"}],
        )

    crop_xywh, crop_err = _parse_crop(crop, repo_root, preset)
    if crop_err:
        return CommandResult(
            ok=False,
            summary=crop_err,
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": crop_err}],
        )

    meta, probe_err = _probe_video_meta(video)
    if probe_err or meta is None:
        return CommandResult(
            ok=False,
            summary=f"读取视频元数据失败：{probe_err}",
            exit_code=EXIT_FAIL,
            errors=[{"check": "ffprobe", "message": probe_err or "ffprobe failed"}],
        )

    target_fps = float(fps) if fps is not None else float(meta["fps"] or 30.0)
    if target_fps <= 0:
        return CommandResult(
            ok=False,
            summary=f"无效帧率 `{target_fps}`。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": "fps <= 0"}],
        )

    out_dir = (
        output_dir.resolve()
        if output_dir is not None
        else create_report_dir(repo_root, "motion-extract")
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    frames_dir = out_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    vf_parts: list[str] = []
    if crop_xywh is not None:
        x, y, w, h = crop_xywh
        vf_parts.append(f"crop={w}:{h}:{x}:{y}")
    vf_parts.append(f"fps={target_fps:g}")
    vf_expr = ",".join(vf_parts)

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start:g}",
        "-i",
        str(video),
    ]
    if duration is not None:
        cmd.extend(["-t", f"{duration:g}"])
    elif end is not None:
        cmd.extend(["-t", f"{end - start:g}"])
    cmd.extend(["-vf", vf_expr, "-start_number", "0", str(frames_dir / "frame_%04d.png")])

    res = run_cmd(cmd, timeout=120.0)
    if not res.ok:
        detail = redact_text((res.stderr or res.error or "").strip())
        return CommandResult(
            ok=False,
            summary=f"FFmpeg 抽帧失败：{detail or res.returncode}",
            exit_code=EXIT_FAIL,
            checks=[{"name": "ffmpeg_extract", "status": "failed"}],
            errors=[{"check": "ffmpeg_extract", "message": detail or f"exit {res.returncode}"}],
        )

    frame_files = sorted(frames_dir.glob("frame_*.png"))
    if not frame_files:
        return CommandResult(
            ok=False,
            summary="指定时间范围未抽取到任何视频帧。",
            exit_code=EXIT_FAIL,
            errors=[
                {
                    "check": "ffmpeg_extract",
                    "message": "输出帧数为 0，请检查 --start/--end/--duration。",
                }
            ],
        )

    out_w = crop_xywh[2] if crop_xywh else meta["width"]
    out_h = crop_xywh[3] if crop_xywh else meta["height"]
    source_sha256 = _sha256_file(video)

    frames_manifest = [
        {
            "frame": idx,
            "pts": round(start + idx / target_fps, 6),
            "file": f"frames/{fpath.name}",
            "sha256": _sha256_file(fpath),
        }
        for idx, fpath in enumerate(frame_files)
    ]

    manifest = {
        "schema_version": 1,
        "created_at": now_iso(),
        "source": str(video),
        "source_name": video.name,
        "source_sha256": source_sha256,
        "source_resolution": [meta["width"], meta["height"]],
        "output_resolution": [out_w, out_h],
        "crop_xywh": crop_xywh,
        "start_sec": start,
        "end_sec": end
        if end is not None
        else (start + duration if duration is not None else meta["duration"]),
        "fps": target_fps,
        "frame_count": len(frames_manifest),
        "frames": frames_manifest,
    }
    manifest_path = out_dir / "extract.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    return CommandResult(
        ok=True,
        summary=(
            f"抽帧完成：共 {len(frames_manifest)} 帧（{target_fps:g} fps，分辨率 {out_w}×{out_h}，"
            f"源文件 SHA-256 {source_sha256[:12]}，输出目录：{out_dir}）"
        ),
        exit_code=EXIT_OK,
        checks=[
            {
                "name": "motion_extract",
                "status": "passed",
                "frame_count": len(frames_manifest),
                "fps": target_fps,
                "resolution": [out_w, out_h],
            }
        ],
        artifacts=[
            {"type": "extract_manifest", "path": str(manifest_path)},
            {"type": "frames_dir", "path": str(frames_dir)},
        ],
        data={
            **manifest,
            "output_dir": str(out_dir),
            "manifest_path": str(manifest_path),
        },
    )


def _load_trajectory_points(source_path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Normalize motion.json, playback.json, analysis.json, or trajectory.json into uniform points."""
    raw = json.loads(source_path.read_text(encoding="utf-8"))
    meta: dict[str, Any] = {"source": str(source_path)}

    # Format 1: our own analysis.json / trajectory.json
    if isinstance(raw, dict) and isinstance(raw.get("points"), list):
        meta.update({k: v for k, v in raw.items() if k != "points"})
        return list(raw["points"]), meta

    # Format 2: assets/design/soup-pot/playback.json ({"keys": [[frame, x, y, tilt, ...], ...], "times": [...], "fps": 30})
    if (
        isinstance(raw, dict)
        and isinstance(raw.get("keys"), list)
        and isinstance(raw.get("times"), list)
    ):
        times = [float(t) for t in raw["times"]]
        fps = float(raw.get("fps", 30.0))
        keys = raw["keys"]
        # Linearly interpolate playback keyframes onto dense frame timeline
        points: list[dict[str, Any]] = []
        k_idx = 0
        for f_idx, pts in enumerate(times):
            while k_idx + 1 < len(keys) and keys[k_idx + 1][0] <= f_idx:
                k_idx += 1
            k0 = keys[k_idx]
            if k_idx + 1 < len(keys) and keys[k_idx + 1][0] > k0[0]:
                k1 = keys[k_idx + 1]
                alpha = (f_idx - k0[0]) / float(k1[0] - k0[0])
                x = float(k0[1]) + (float(k1[1]) - float(k0[1])) * alpha
                y = float(k0[2]) + (float(k1[2]) - float(k0[2])) * alpha
                angle = float(k0[3]) + (float(k1[3]) - float(k0[3])) * alpha
            else:
                x, y, angle = float(k0[1]), float(k0[2]), float(k0[3])
            points.append(
                {
                    "frame": f_idx,
                    "pts": round(pts, 6),
                    "x": round(x, 3),
                    "y": round(y, 3),
                    "angle": round(angle, 3),
                    "confidence": 1.0,
                    "pixel_diff": None,
                }
            )
        meta.update(
            {
                "format": "playback_json",
                "fps": fps,
                "duration": float(raw.get("duration", times[-1] if times else 0.0)),
            }
        )
        return points, meta

    # Format 3: assets/design/soup-pot/motion.json (list of per-frame dicts with "tip", "tilt", "tipMatch", "pts")
    if isinstance(raw, list) and raw and isinstance(raw[0], dict) and "tip" in raw[0]:
        points = []
        for idx, row in enumerate(raw):
            tip = row.get("tip") or [0.0, 0.0]
            conf = row.get("tipMatch")
            if conf is None:
                conf = 1.0 if row.get("tipSource") else 0.5
            points.append(
                {
                    "frame": int(row.get("frame", idx)),
                    "pts": round(float(row.get("pts", idx / 30.0)), 6),
                    "x": round(float(tip[0]), 3),
                    "y": round(float(tip[1]), 3),
                    "angle": round(float(row.get("tilt", 0.0)), 3),
                    "confidence": round(float(conf), 4),
                    "pixel_diff": None,
                }
            )
        meta.update(
            {"format": "motion_json", "fps": 30.0, "duration": points[-1]["pts"] if points else 0.0}
        )
        return points, meta

    raise ValueError(f"无法识别的轨迹 JSON 格式：{source_path}")


def _extract_trajectory_from_frames(
    input_dir: Path,
    *,
    fps_fallback: float = 30.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Extract target (ladle/wood or prominent bright/colored marker) trajectory via OpenCV."""
    try:
        import cv2 as cv  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "missing_animation_deps:未安装 OpenCV/NumPy（可选依赖组 animation）。请执行 `uv sync --locked --group animation --group ui`。"
        ) from exc

    extract_meta: dict[str, Any] = {}
    frames_entries: list[tuple[int, float, Path]] = []

    manifest_file = input_dir / "extract.json"
    if manifest_file.is_file():
        extract_meta = json.loads(manifest_file.read_text(encoding="utf-8"))
        for item in extract_meta.get("frames", []):
            fp = (input_dir / item["file"]).resolve()
            if fp.is_file():
                frames_entries.append((int(item["frame"]), float(item["pts"]), fp))
    else:
        search_dir = input_dir / "frames" if (input_dir / "frames").is_dir() else input_dir
        pngs = sorted(search_dir.glob("*.png"))
        for idx, fp in enumerate(pngs):
            frames_entries.append((idx, round(idx / fps_fallback, 6), fp))

    if not frames_entries:
        raise ValueError(f"目录 `{input_dir}` 中未找到可分析的 PNG 帧文件。")

    points: list[dict[str, Any]] = []
    prev_gray: Any = None
    resolution: list[int] | None = None

    for frame_idx, pts, fpath in frames_entries:
        img = cv.imread(str(fpath), cv.IMREAD_COLOR)
        if img is None:
            raise ValueError(f"无法读取图像帧：{fpath}")
        h, w = img.shape[:2]
        if resolution is None:
            resolution = [w, h]

        gray = cv.cvtColor(img, cv.COLOR_BGR2GRAY)
        pixel_diff: float | None = None
        if prev_gray is not None and prev_gray.shape == gray.shape:
            pixel_diff = float(
                np.mean(np.abs(gray.astype(np.float32) - prev_gray.astype(np.float32)))
            )
        prev_gray = gray

        # 1. Try soup-pot ladle wood color mask (matches assets/design/soup-pot/analyze.py)
        b, g, r = cv.split(img.astype(np.int16))
        wood_mask = (
            (r >= 82)
            & (r <= 164)
            & (r - g >= 17)
            & (g - b >= 6)
            & (b <= 98)
            & (r - b >= 36)
            & (g > 54)
        ).astype(np.uint8)
        wood_pixels = int(np.count_nonzero(wood_mask))

        mask = wood_mask
        confidence = min(1.0, wood_pixels / 400.0)
        if wood_pixels < 40:
            # 2. Fallback for generic/synthetic test targets: largest foreground contour vs border background
            border_color = np.median(
                np.concatenate([img[0, :], img[-1, :], img[:, 0], img[:, -1]], axis=0),
                axis=0,
            )
            dist = np.linalg.norm(img.astype(np.float32) - border_color.astype(np.float32), axis=2)
            fg_mask = (dist > 35.0).astype(np.uint8)
            fg_pixels = int(np.count_nonzero(fg_mask))
            mask = fg_mask
            confidence = min(1.0, fg_pixels / 120.0) if fg_pixels > 0 else 0.0

        ys, xs = np.nonzero(mask)
        if len(xs) >= 5:
            cx = float(np.mean(xs))
            cy = float(np.mean(ys))
            # Estimate principal orientation via PCA
            pts_mat = np.column_stack((xs - cx, ys - cy)).astype(np.float64)
            cov = np.cov(pts_mat, rowvar=False)
            eigvals, eigvecs = np.linalg.eigh(cov)
            major = eigvecs[:, int(np.argmax(eigvals))]
            angle_deg = float(math.degrees(math.atan2(major[0], major[1])))
        else:
            cx = points[-1]["x"] if points else w / 2.0
            cy = points[-1]["y"] if points else h / 2.0
            angle_deg = points[-1]["angle"] if points else 0.0
            confidence = 0.0

        points.append(
            {
                "frame": frame_idx,
                "pts": round(pts, 6),
                "x": round(cx, 3),
                "y": round(cy, 3),
                "angle": round(angle_deg, 3),
                "confidence": round(confidence, 4),
                "pixel_diff": round(pixel_diff, 4) if pixel_diff is not None else None,
            }
        )

    meta = {
        "format": "opencv_frames",
        "source": str(input_dir),
        "fps": float(extract_meta.get("fps", fps_fallback)),
        "resolution": resolution,
        "source_sha256": extract_meta.get("source_sha256"),
        "duration": points[-1]["pts"] - points[0]["pts"] if len(points) >= 2 else 0.0,
    }
    return points, meta


def _detect_trajectory_anomalies(
    points: list[dict[str, Any]],
    *,
    jump_threshold: float = 25.0,
    accel_threshold: float = 20.0,
    angle_threshold: float = 15.0,
    min_confidence: float = 0.75,
    dup_pixel_threshold: float = 0.5,
) -> dict[str, Any]:
    jumps: list[dict[str, Any]] = []
    duplicate_frames: list[dict[str, Any]] = []
    abrupt_changes: list[dict[str, Any]] = []
    low_conf_intervals: list[dict[str, Any]] = []

    steps: list[tuple[int, float, float, float, float]] = []  # (idx, dx, dy, dist, d_angle)
    for i in range(1, len(points)):
        p0, p1 = points[i - 1], points[i]
        dx = float(p1["x"]) - float(p0["x"])
        dy = float(p1["y"]) - float(p0["y"])
        dist = math.hypot(dx, dy)
        d_ang = abs(float(p1.get("angle", 0.0)) - float(p0.get("angle", 0.0)))
        if d_ang > 180.0:
            d_ang = 360.0 - d_ang
        steps.append((i, dx, dy, dist, d_ang))

        # Duplicate frame detection (pixel-based when available)
        pdiff = p1.get("pixel_diff")
        if pdiff is not None and float(pdiff) <= dup_pixel_threshold:
            duplicate_frames.append(
                {
                    "frame": p1["frame"],
                    "pts": p1["pts"],
                    "pixel_diff": pdiff,
                }
            )

    for idx_in_steps, (i, dx, dy, dist, d_ang) in enumerate(steps):
        p0, p1 = points[i - 1], points[i]
        # Local neighborhood median step
        nbrs = [
            steps[j][3]
            for j in range(max(0, idx_in_steps - 3), min(len(steps), idx_in_steps + 4))
            if j != idx_in_steps
        ]
        nbrs_sorted = sorted(nbrs)
        local_med = nbrs_sorted[len(nbrs_sorted) // 2] if nbrs_sorted else 0.0
        if dist >= jump_threshold and (
            local_med == 0.0 or dist >= max(jump_threshold, local_med * 3.0)
        ):
            jumps.append(
                {
                    "frame": p1["frame"],
                    "pts": p1["pts"],
                    "step_px": round(dist, 3),
                    "local_median_px": round(local_med, 3),
                    "from": [p0["x"], p0["y"]],
                    "to": [p1["x"], p1["y"]],
                }
            )

        if idx_in_steps > 0:
            prev_dx, prev_dy = steps[idx_in_steps - 1][1], steps[idx_in_steps - 1][2]
            accel = math.hypot(dx - prev_dx, dy - prev_dy)
            if accel >= accel_threshold or d_ang >= angle_threshold:
                abrupt_changes.append(
                    {
                        "frame": p1["frame"],
                        "pts": p1["pts"],
                        "accel_px": round(accel, 3),
                        "angle_delta_deg": round(d_ang, 3),
                    }
                )

    # Low-confidence contiguous intervals
    cur_start: int | None = None
    min_c = 1.0
    for idx, pt in enumerate(points):
        conf = float(pt.get("confidence", 1.0))
        if conf < min_confidence:
            if cur_start is None:
                cur_start = idx
                min_c = conf
            else:
                min_c = min(min_c, conf)
        elif cur_start is not None:
            low_conf_intervals.append(
                {
                    "start_frame": points[cur_start]["frame"],
                    "end_frame": points[idx - 1]["frame"],
                    "start_pts": points[cur_start]["pts"],
                    "end_pts": points[idx - 1]["pts"],
                    "min_confidence": round(min_c, 4),
                }
            )
            cur_start = None
    if cur_start is not None:
        low_conf_intervals.append(
            {
                "start_frame": points[cur_start]["frame"],
                "end_frame": points[-1]["frame"],
                "start_pts": points[cur_start]["pts"],
                "end_pts": points[-1]["pts"],
                "min_confidence": round(min_c, 4),
            }
        )

    return {
        "jumps": jumps,
        "duplicate_frames": duplicate_frames,
        "abrupt_changes": abrupt_changes,
        "low_confidence_intervals": low_conf_intervals,
    }


def analyze_motion(
    repo_root: Path,
    *,
    input_path: Path | None = None,
    jump_threshold: float = 25.0,
    accel_threshold: float = 20.0,
    angle_threshold: float = 15.0,
    min_confidence: float = 0.75,
    output_dir: Path | None = None,
) -> CommandResult:
    """Extract/load target trajectory and annotate jumps, duplicates, abrupt changes, and low-confidence spans."""
    target = (
        input_path.resolve()
        if input_path is not None
        else (repo_root / DEFAULT_MOTION_REF).resolve()
    )
    if not target.exists():
        return CommandResult(
            ok=False,
            summary=f"未找到分析输入：{target}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[
                {
                    "check": "input",
                    "message": f"输入路径不存在：{target}",
                    "next_step": "提供抽帧目录或轨迹 JSON（默认复用 assets/design/soup-pot/motion.json）。",
                }
            ],
        )

    try:
        if target.is_dir():
            points, meta = _extract_trajectory_from_frames(target)
        else:
            points, meta = _load_trajectory_points(target)
    except RuntimeError as exc:
        msg = str(exc)
        if msg.startswith("missing_animation_deps:"):
            return CommandResult(
                ok=False,
                summary=msg.split(":", 1)[1],
                exit_code=EXIT_USAGE_OR_PREREQ,
                checks=[{"name": "opencv", "status": "failed"}],
                errors=[
                    {
                        "check": "opencv",
                        "message": msg.split(":", 1)[1],
                        "next_step": "运行 `uv sync --locked --group animation --group ui` 安装 OpenCV/NumPy（不影响其他 CLI 命令）。",
                    }
                ],
            )
        return CommandResult(
            ok=False,
            summary=f"轨迹分析失败：{msg}",
            exit_code=EXIT_FAIL,
            errors=[{"check": "analyze", "message": msg}],
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return CommandResult(
            ok=False,
            summary=f"读取轨迹输入失败：{exc}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "input", "message": str(exc)}],
        )

    anomalies = _detect_trajectory_anomalies(
        points,
        jump_threshold=jump_threshold,
        accel_threshold=accel_threshold,
        angle_threshold=angle_threshold,
        min_confidence=min_confidence,
    )

    out_dir = (
        output_dir.resolve()
        if output_dir is not None
        else create_report_dir(repo_root, "motion-analyze")
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "analysis.json"
    payload = {
        "schema_version": 1,
        "created_at": now_iso(),
        **meta,
        "frame_count": len(points),
        "thresholds": {
            "jump_threshold": jump_threshold,
            "accel_threshold": accel_threshold,
            "angle_threshold": angle_threshold,
            "min_confidence": min_confidence,
        },
        "summary_counts": {k: len(v) for k, v in anomalies.items()},
        "anomalies": anomalies,
        "points": points,
    }
    report_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    counts = payload["summary_counts"]
    summary = (
        f"轨迹分析完成（{len(points)} 帧，来源：{target.name}）："
        f"跳点 {counts['jumps']}、重复帧 {counts['duplicate_frames']}、"
        f"突变 {counts['abrupt_changes']}、低置信度区间 {counts['low_confidence_intervals']}"
    )
    return CommandResult(
        ok=True,
        summary=summary,
        exit_code=EXIT_OK,
        checks=[{"name": "motion_analyze", "status": "passed", "frames": len(points), **counts}],
        artifacts=[{"type": "motion_analysis", "path": str(report_path)}],
        data={
            "report_path": str(report_path),
            "output_dir": str(out_dir),
            "frame_count": len(points),
            "summary_counts": counts,
            "anomalies": anomalies,
            "points": points,
        },
    )


def _interpolate_at(points: list[dict[str, Any]], t_norm: float) -> dict[str, Any]:
    if not points:
        return {"frame": 0, "pts": 0.0, "x": 0.0, "y": 0.0, "angle": 0.0}
    if len(points) == 1:
        return dict(points[0])
    t0 = float(points[0]["pts"])
    t1 = float(points[-1]["pts"])
    span = t1 - t0
    target_t = t0 + max(0.0, min(1.0, t_norm)) * span

    lo = 0
    hi = len(points) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if float(points[mid]["pts"]) <= target_t:
            lo = mid
        else:
            hi = mid
    p0, p1 = points[lo], points[hi]
    dt = float(p1["pts"]) - float(p0["pts"])
    alpha = ((target_t - float(p0["pts"])) / dt) if dt > 0 else 0.0
    return {
        "frame": p0["frame"] if alpha < 0.5 else p1["frame"],
        "pts": round(target_t, 6),
        "x": float(p0["x"]) + (float(p1["x"]) - float(p0["x"])) * alpha,
        "y": float(p0["y"]) + (float(p1["y"]) - float(p0["y"])) * alpha,
        "angle": float(p0.get("angle", 0.0))
        + (float(p1.get("angle", 0.0)) - float(p0.get("angle", 0.0))) * alpha,
    }


def _trajectory_span(points: list[dict[str, Any]]) -> float:
    if not points:
        return 1.0
    xs = [float(p["x"]) for p in points]
    ys = [float(p["y"]) for p in points]
    diag = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
    return diag if diag > 1e-6 else 1.0


def compare_motion(
    repo_root: Path,
    *,
    reference: Path | None = None,
    candidate: Path | None = None,
    samples: int = 100,
    jitter_threshold: float = 8.0,
    output_dir: Path | None = None,
) -> CommandResult:
    """Align timelines & scale between reference and candidate trajectories for manual visual review."""
    ref_path = (
        reference.resolve() if reference is not None else (repo_root / DEFAULT_MOTION_REF).resolve()
    )
    cand_path = (
        candidate.resolve()
        if candidate is not None
        else (repo_root / DEFAULT_PLAYBACK_REF).resolve()
    )

    for label, p in (("reference", ref_path), ("candidate", cand_path)):
        if not p.is_file():
            return CommandResult(
                ok=False,
                summary=f"未找到 {label} 轨迹文件：{p}",
                exit_code=EXIT_USAGE_OR_PREREQ,
                errors=[{"check": label, "message": f"文件不存在：{p}"}],
            )

    try:
        ref_pts, ref_meta = _load_trajectory_points(ref_path)
        cand_pts, cand_meta = _load_trajectory_points(cand_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return CommandResult(
            ok=False,
            summary=f"读取对比轨迹失败：{exc}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "compare_input", "message": str(exc)}],
        )

    if len(ref_pts) < 2 or len(cand_pts) < 2:
        return CommandResult(
            ok=False,
            summary="参与对比的轨迹帧数不足（至少各需 2 帧）。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "compare_input", "message": "轨迹点过少"}],
        )

    # Spatial scale alignment using resolution if both recorded, else trajectory span ratio
    ref_res = ref_meta.get("resolution")
    cand_res = cand_meta.get("resolution")
    if (
        isinstance(ref_res, list)
        and isinstance(cand_res, list)
        and len(ref_res) == 2
        and len(cand_res) == 2
        and ref_res[0]
        and cand_res[0]
    ):
        scale_x = float(ref_res[0]) / float(cand_res[0])
        scale_y = float(ref_res[1]) / float(cand_res[1])
        scale_mode = "resolution"
    else:
        ratio = _trajectory_span(ref_pts) / _trajectory_span(cand_pts)
        # Keep 1.0 when trajectories are already in the same coordinate space (within 15%)
        if 0.85 <= ratio <= 1.15:
            scale_x = scale_y = 1.0
            scale_mode = "native_1to1"
        else:
            scale_x = scale_y = ratio
            scale_mode = "span_normalized"

    n_samples = max(10, samples)
    errors_px: list[float] = []
    angle_errors: list[float] = []
    sample_rows: list[dict[str, Any]] = []

    for s in range(n_samples):
        t_norm = s / float(n_samples - 1)
        rp = _interpolate_at(ref_pts, t_norm)
        cp = _interpolate_at(cand_pts, t_norm)
        cx = cp["x"] * scale_x
        cy = cp["y"] * scale_y
        pos_err = math.hypot(cx - rp["x"], cy - rp["y"])
        ang_err = abs(cp["angle"] - rp["angle"])
        if ang_err > 180.0:
            ang_err = 360.0 - ang_err
        errors_px.append(pos_err)
        angle_errors.append(ang_err)
        sample_rows.append(
            {
                "t_norm": round(t_norm, 4),
                "ref_frame": rp["frame"],
                "cand_frame": cp["frame"],
                "ref_pos": [round(rp["x"], 2), round(rp["y"], 2)],
                "cand_pos_aligned": [round(cx, 2), round(cy, 2)],
                "pos_error_px": round(pos_err, 3),
                "angle_error_deg": round(ang_err, 3),
            }
        )

    # Suspected jitter: local oscillation in error or candidate second-derivative spike vs reference
    suspected_jitter: list[dict[str, Any]] = []
    for s in range(1, n_samples - 1):
        d_prev = errors_px[s] - errors_px[s - 1]
        d_next = errors_px[s + 1] - errors_px[s]
        osc = abs(d_next - d_prev)
        if osc >= jitter_threshold:
            suspected_jitter.append(
                {
                    "t_norm": sample_rows[s]["t_norm"],
                    "ref_frame": sample_rows[s]["ref_frame"],
                    "cand_frame": sample_rows[s]["cand_frame"],
                    "oscillation_px": round(osc, 3),
                    "pos_error_px": sample_rows[s]["pos_error_px"],
                }
            )

    key_ratios = (0.0, 0.25, 0.5, 0.75, 1.0)
    keyframes = [sample_rows[round(r * (n_samples - 1))] for r in key_ratios]

    sorted_errs = sorted(errors_px)
    mean_err = sum(errors_px) / len(errors_px)
    max_err = max(errors_px)
    p95_err = sorted_errs[min(len(sorted_errs) - 1, int(len(sorted_errs) * 0.95))]
    max_idx = errors_px.index(max_err)

    out_dir = (
        output_dir.resolve()
        if output_dir is not None
        else create_report_dir(repo_root, "motion-compare")
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "compare.json"
    report_payload = {
        "schema_version": 1,
        "created_at": now_iso(),
        "reference": str(ref_path),
        "candidate": str(cand_path),
        "scale_mode": scale_mode,
        "scale_xy": [round(scale_x, 4), round(scale_y, 4)],
        "samples": n_samples,
        "metrics": {
            "mean_error_px": round(mean_err, 3),
            "p95_error_px": round(p95_err, 3),
            "max_error_px": round(max_err, 3),
            "max_error_t_norm": sample_rows[max_idx]["t_norm"],
            "max_error_ref_frame": sample_rows[max_idx]["ref_frame"],
            "max_error_cand_frame": sample_rows[max_idx]["cand_frame"],
            "mean_angle_error_deg": round(sum(angle_errors) / len(angle_errors), 3),
        },
        "keyframes": keyframes,
        "suspected_jitter": suspected_jitter,
        "manual_review_required": True,
        "online_animation_modified": False,
        "note": "仅生成轨迹对照与疑似抖动报告，不自动修改线上动画；最终效果请人工视觉验收。",
    }
    report_path.write_text(
        json.dumps(report_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    summary = (
        f"轨迹对比完成（{ref_path.name} vs {cand_path.name}，比例模式 {scale_mode}）："
        f"均值误差 {mean_err:.2f}px、P95 {p95_err:.2f}px、最大 {max_err:.2f}px，"
        f"疑似抖动 {len(suspected_jitter)} 处（未修改线上动画）"
    )
    return CommandResult(
        ok=True,
        summary=summary,
        exit_code=EXIT_OK,
        checks=[
            {
                "name": "motion_compare",
                "status": "passed",
                "mean_error_px": round(mean_err, 3),
                "max_error_px": round(max_err, 3),
                "suspected_jitter_count": len(suspected_jitter),
            }
        ],
        artifacts=[{"type": "motion_compare_report", "path": str(report_path)}],
        data={
            **report_payload,
            "report_path": str(report_path),
            "output_dir": str(out_dir),
        },
    )


def format_motion_text(result: CommandResult, *, action: str, verbose: bool = False) -> str:
    lines = [result.summary]
    data = result.data
    if action == "extract" and result.ok and data:
        lines.append(f"  抽帧清单：{data.get('manifest_path')}")
    elif action == "analyze" and result.ok and data:
        lines.append(f"  分析报告：{data.get('report_path')}")
        anom = data.get("anomalies", {})
        if anom.get("jumps"):
            sample = ", ".join(f"frame {j['frame']}({j['step_px']}px)" for j in anom["jumps"][:8])
            lines.append(f"  跳点定位：{sample}")
        if anom.get("low_confidence_intervals"):
            sample = ", ".join(
                f"{iv['start_frame']}-{iv['end_frame']}(min={iv['min_confidence']})"
                for iv in anom["low_confidence_intervals"][:6]
            )
            lines.append(f"  低置信度区间：{sample}")
        if verbose and anom.get("duplicate_frames"):
            lines.append(f"  重复帧数：{len(anom['duplicate_frames'])}")
    elif action == "compare" and result.ok and data:
        lines.append(f"  对比报告：{data.get('report_path')}")
        if verbose:
            lines.append("  关键帧对照：")
            for kf in data.get("keyframes", []):
                lines.append(
                    f"    - t={kf['t_norm']:.2f} (ref#{kf['ref_frame']} vs cand#{kf['cand_frame']}): "
                    f"Δpos={kf['pos_error_px']}px, Δangle={kf['angle_error_deg']}°"
                )
        if data.get("suspected_jitter"):
            sample = ", ".join(
                f"t={j['t_norm']}(cand#{j['cand_frame']})" for j in data["suspected_jitter"][:8]
            )
            lines.append(f"  疑似抖动位置：{sample}")
        lines.append(f"  提示：{data.get('note', '')}")
    if result.errors:
        lines.append("  失败详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")
    return "\n".join(lines)

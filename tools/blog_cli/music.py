"""Music playlist validation and licensed track addition (no host Node.js required)."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from .common import (
    EXIT_FAIL,
    EXIT_OK,
    EXIT_USAGE_OR_PREREQ,
    CommandResult,
    run_cmd,
    size_limit,
)

MAX_MEDIA_BYTES = 1024 * 1024  # 1 MiB
DURATION_TOLERANCE_SECONDS = 2.0
VALID_EDITIONS = ("hills", "lake")

_IMPORT_JSON_RE = re.compile(r"""import\s+(\w+)\s+from\s+['"](\./[^'"]+\.json)['"]\s*;?""")
_EDITION_DECL_RE = re.compile(r"const\s+(hills|lake)\s*(?::\s*Track\[\])?\s*=\s*\[")
_FIELD_STR_RE = re.compile(
    r"""\b(title|artist|originalTitle|cover|url)\s*:\s*(['"])((?:\\.|(?!\2).)*)\2"""
)
_FIELD_NUM_RE = re.compile(r"\bduration\s*:\s*([0-9]+(?:\.[0-9]+)?)")
_LINES_REF_RE = re.compile(r"\blines\s*:\s*(\w+)")
_LINE_TUPLE_RE = re.compile(
    r"""\[\s*([0-9]+(?:\.[0-9]+)?)\s*,\s*(['"])((?:\\.|(?!\2).)*)\2(?:\s*,\s*(['"])((?:\\.|(?!\4).)*)\4)?\s*\]"""
)


def _unescape_js_str(raw: str) -> str:
    return raw.replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")


def _extract_balanced(
    text: str, start_idx: int, open_ch: str, close_ch: str
) -> tuple[str, int] | None:
    """Extract balanced [...] or {...} slice starting at open_ch, respecting JS string quotes."""
    if start_idx >= len(text) or text[start_idx] != open_ch:
        return None
    depth = 0
    in_quote: str | None = None
    escaped = False
    for idx in range(start_idx, len(text)):
        ch = text[idx]
        if in_quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in {"'", '"', "`"}:
            in_quote = ch
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start_idx : idx + 1], idx + 1
    return None


def _split_top_level_objects(array_body: str) -> list[str]:
    objs: list[str] = []
    idx = 0
    n = len(array_body)
    in_quote: str | None = None
    escaped = False
    while idx < n:
        ch = array_body[idx]
        if in_quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            idx += 1
            continue
        if ch in {"'", '"', "`"}:
            in_quote = ch
            idx += 1
            continue
        if ch == "{":
            extracted = _extract_balanced(array_body, idx, "{", "}")
            if extracted is None:
                break
            obj_text, next_idx = extracted
            objs.append(obj_text)
            idx = next_idx
            continue
        idx += 1
    return objs


def _parse_tracks_from_ts(data_file: Path) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    """Parse hills & lake track definitions from src/data/music/index.ts without Node.js."""
    text = data_file.read_text(encoding="utf-8", errors="replace")
    parse_errors: list[str] = []

    # Resolve imported JSON lyrics files
    imported_lyrics: dict[str, tuple[Path, list[Any] | None]] = {}
    for var_name, rel_json in _IMPORT_JSON_RE.findall(text):
        json_path = (data_file.parent / rel_json).resolve()
        if not json_path.is_file():
            imported_lyrics[var_name] = (json_path, None)
            parse_errors.append(f"引用的歌词文件不存在：{rel_json}")
            continue
        try:
            loaded = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                imported_lyrics[var_name] = (json_path, loaded)
            else:
                imported_lyrics[var_name] = (json_path, None)
                parse_errors.append(f"歌词 JSON 顶层必须为数组：{rel_json}")
        except (OSError, json.JSONDecodeError) as exc:
            imported_lyrics[var_name] = (json_path, None)
            parse_errors.append(f"解析歌词 JSON 失败 `{rel_json}`：{exc}")

    editions: dict[str, list[dict[str, Any]]] = {}
    for match in _EDITION_DECL_RE.finditer(text):
        edition = match.group(1)
        bracket_start = match.end() - 1
        extracted = _extract_balanced(text, bracket_start, "[", "]")
        if extracted is None:
            parse_errors.append(f"无法解析歌单数组 `{edition}`")
            continue
        arr_text, _ = extracted
        inner = arr_text[1:-1]
        tracks: list[dict[str, Any]] = []
        for obj_text in _split_top_level_objects(inner):
            track: dict[str, Any] = {"edition": edition}
            for key, _q, val in _FIELD_STR_RE.findall(obj_text):
                track[key] = _unescape_js_str(val)
            dur_m = _FIELD_NUM_RE.search(obj_text)
            if dur_m:
                track["duration"] = float(dur_m.group(1))

            # Parse lines: inline array or imported JSON identifier
            lines_idx = obj_text.find("lines:")
            if lines_idx != -1:
                after_lines = obj_text[lines_idx + len("lines:") :].lstrip()
                if after_lines.startswith("["):
                    lines_ext = _extract_balanced(after_lines, 0, "[", "]")
                    if lines_ext is not None:
                        lines_list: list[list[Any]] = []
                        for t_s, _q1, orig, _q2, trans in _LINE_TUPLE_RE.findall(lines_ext[0]):
                            row: list[Any] = [float(t_s), _unescape_js_str(orig)]
                            if trans:
                                row.append(_unescape_js_str(trans))
                            lines_list.append(row)
                        track["lines"] = lines_list
                else:
                    ref_m = _LINES_REF_RE.search(obj_text[lines_idx:])
                    if ref_m and ref_m.group(1) in imported_lyrics:
                        jpath, jdata = imported_lyrics[ref_m.group(1)]
                        track["lyrics_file"] = str(jpath)
                        if jdata is not None:
                            track["lines"] = jdata
            tracks.append(track)
        editions[edition] = tracks

    return editions, parse_errors


def _probe_audio_duration(audio_path: Path) -> tuple[float | None, str | None]:
    """Probe actual audio duration via ffprobe if available."""
    if shutil.which("ffprobe") is None:
        return None, "ffprobe_missing"
    res = run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(audio_path),
        ],
        timeout=10.0,
    )
    if not res.ok:
        return None, (res.stderr or res.error or "ffprobe failed").strip()
    raw = res.stdout.strip()
    try:
        return float(raw), None
    except ValueError:
        return None, f"无法解析时长：{raw!r}"


def _validate_lyrics_timeline(
    lines: Any,
    *,
    effective_duration: float | None,
    label: str,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if not isinstance(lines, list) or len(lines) == 0:
        issues.append(
            {
                "check": "music_lyrics",
                "track": label,
                "message": f"曲目 `{label}` 缺少同步歌词/短诗行",
            }
        )
        return issues

    prev_t: float | None = None
    for idx, row in enumerate(lines):
        if not isinstance(row, list) or len(row) < 2:
            issues.append(
                {
                    "check": "music_lyrics",
                    "track": label,
                    "message": f"曲目 `{label}` 第 {idx + 1} 行歌词格式无效（应为 [秒数, 文本, 可选译文]）",
                }
            )
            continue
        t_val, text_val = row[0], row[1]
        if not isinstance(t_val, (int, float)) or isinstance(t_val, bool):
            issues.append(
                {
                    "check": "music_lyrics",
                    "track": label,
                    "message": f"曲目 `{label}` 第 {idx + 1} 行时间戳非数字：{t_val!r}",
                }
            )
            continue
        t_float = float(t_val)
        if not isinstance(text_val, str) or not text_val.strip():
            issues.append(
                {
                    "check": "music_lyrics",
                    "track": label,
                    "message": f"曲目 `{label}` 第 {idx + 1} 行歌词文本为空",
                }
            )
        if idx == 0 and t_float != 0.0:
            issues.append(
                {
                    "check": "music_lyrics_start",
                    "track": label,
                    "message": f"曲目 `{label}` 歌词首行时间必须从 0 开始（实际：{t_float}s）",
                }
            )
        if prev_t is not None and t_float <= prev_t:
            issues.append(
                {
                    "check": "music_lyrics_order",
                    "track": label,
                    "message": f"曲目 `{label}` 第 {idx + 1} 行时间戳未严格递增（{prev_t}s -> {t_float}s）",
                }
            )
        if effective_duration is not None and t_float > effective_duration + 0.5:
            issues.append(
                {
                    "check": "music_lyrics_overflow",
                    "track": label,
                    "message": f"曲目 `{label}` 第 {idx + 1} 行时间戳 {t_float}s 超过音频时长 {effective_duration:.2f}s",
                }
            )
        prev_t = t_float
    return issues


def _check_initial_player_display(
    repo_root: Path,
    editions: dict[str, list[dict[str, Any]]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Verify MusicPlayer.astro first-track display is consistent with playlist data."""
    player_path = repo_root / "src" / "components" / "MusicPlayer.astro"
    issues: list[dict[str, Any]] = []
    if not player_path.is_file():
        issues.append(
            {
                "check": "music_player_display",
                "track": "MusicPlayer.astro",
                "message": "缺少 src/components/MusicPlayer.astro 组件",
            }
        )
        return {"name": "first_track_display", "status": "failed"}, issues

    text = player_path.read_text(encoding="utf-8", errors="replace")
    # Dynamic binding check (current architecture)
    if "playlists[edition]" in text and "{first.title}" in text and "max={first.duration}" in text:
        return {
            "name": "first_track_display",
            "status": "passed",
            "mode": "dynamic_from_playlists",
        }, issues

    # Fallback check for hardcoded initial title/duration in older branches
    hills_first = (editions.get("hills") or [None])[0]
    if hills_first is not None:
        title_m = re.search(r'<strong[^>]*class="song-title"[^>]*>([^<]+)</strong>', text)
        if title_m:
            rendered_title = title_m.group(1).strip()
            if rendered_title != hills_first.get("title"):
                issues.append(
                    {
                        "check": "music_player_display",
                        "track": str(hills_first.get("title")),
                        "message": f"MusicPlayer.astro 首曲初始标题 `{rendered_title}` 与歌单首曲 `{hills_first.get('title')}` 不一致",
                    }
                )
        max_m = re.search(r'<input[^>]*type="range"[^>]*max="([0-9.]+)"', text)
        if max_m and hills_first.get("duration") is not None:
            rendered_max = float(max_m.group(1))
            if abs(rendered_max - float(hills_first["duration"])) > 0.5:
                issues.append(
                    {
                        "check": "music_player_display",
                        "track": str(hills_first.get("title")),
                        "message": f"MusicPlayer.astro 初始进度上限 {rendered_max}s 与歌单首曲时长 {hills_first['duration']}s 不一致",
                    }
                )

    return {
        "name": "first_track_display",
        "status": "passed" if not issues else "failed",
        "mode": "static_match",
    }, issues


def check_music(repo_root: Path) -> CommandResult:
    """Validate audio files, covers, durations, sizes, lyrics timelines, and initial player display."""
    root = repo_root.resolve()
    data_file = root / "src" / "data" / "music" / "index.ts"
    player_file = root / "src" / "components" / "MusicPlayer.astro"

    if not data_file.is_file() or not player_file.is_file():
        return CommandResult(
            ok=False,
            summary="当前分支未检测到完整的音乐播放器组件或歌单数据，已跳过音乐校验（文章模块可独立使用）。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            checks=[
                {
                    "name": "music_component_present",
                    "status": "failed",
                    "missing_kind": "component_missing",
                    "data_file_exists": data_file.is_file(),
                    "player_file_exists": player_file.is_file(),
                }
            ],
            errors=[
                {
                    "check": "music_component_present",
                    "message": "缺少 src/data/music/index.ts 或 src/components/MusicPlayer.astro。",
                }
            ],
            data={"component_present": False},
        )

    editions, parse_errors = _parse_tracks_from_ts(data_file)
    issues: list[dict[str, Any]] = [
        {"check": "music_parse", "track": "src/data/music/index.ts", "message": err}
        for err in parse_errors
    ]
    checks: list[dict[str, Any]] = []
    track_reports: list[dict[str, Any]] = []
    ffprobe_available = shutil.which("ffprobe") is not None

    for edition in VALID_EDITIONS:
        tracks = editions.get(edition, [])
        if not tracks:
            issues.append(
                {
                    "check": "music_playlist",
                    "track": edition,
                    "message": f"歌单 `{edition}` 为空，每版至少需保留 1 首曲目",
                }
            )
            continue

        for track in tracks:
            title = str(track.get("title") or "(未命名)")
            label = f"{edition}/{title}"
            url = str(track.get("url") or "")
            cover = str(track.get("cover") or "")
            declared_dur = track.get("duration")

            audio_bytes: int | None = None
            actual_dur: float | None = None
            cover_bytes: int | None = None

            if not url.startswith("/music/"):
                issues.append(
                    {
                        "check": "music_audio_url",
                        "track": label,
                        "message": f"曲目 `{label}` 音频地址 `{url}` 必须以 `/music/` 开头（禁止硬编码域名）",
                    }
                )
            else:
                audio_path = (root / "public" / url.lstrip("/")).resolve()
                if not audio_path.is_file():
                    issues.append(
                        {
                            "check": "music_audio_file",
                            "track": label,
                            "message": f"曲目 `{label}` 音频文件不存在：`public{url}`",
                        }
                    )
                else:
                    audio_bytes = audio_path.stat().st_size
                    if audio_bytes == 0:
                        issues.append(
                            {
                                "check": "music_audio_file",
                                "track": label,
                                "message": f"曲目 `{label}` 音频文件为空：`public{url}`",
                            }
                        )
                    elif audio_bytes > size_limit(f"public{url}", MAX_MEDIA_BYTES):
                        issues.append(
                            {
                                "check": "music_size",
                                "track": label,
                                "message": f"曲目 `{label}` 音频体积 {audio_bytes / 1024:.1f} KiB 超过 1 MiB 上限",
                            }
                        )
                    if ffprobe_available:
                        probed, probe_err = _probe_audio_duration(audio_path)
                        if probed is None:
                            issues.append(
                                {
                                    "check": "music_duration",
                                    "track": label,
                                    "message": f"无法通过 ffprobe 读取 `{label}` 实际时长：{probe_err}",
                                }
                            )
                        else:
                            actual_dur = probed
                            if (
                                declared_dur is not None
                                and abs(actual_dur - float(declared_dur))
                                > DURATION_TOLERANCE_SECONDS
                            ):
                                issues.append(
                                    {
                                        "check": "music_duration",
                                        "track": label,
                                        "message": (
                                            f"曲目 `{label}` 声明时长 {declared_dur}s 与实测时长 {actual_dur:.2f}s 偏差超过 {DURATION_TOLERANCE_SECONDS}s"
                                        ),
                                    }
                                )

            if cover:
                if not cover.startswith("/"):
                    issues.append(
                        {
                            "check": "music_cover",
                            "track": label,
                            "message": f"曲目 `{label}` 封面路径 `{cover}` 应以 `/` 开头",
                        }
                    )
                else:
                    cover_path = (root / "public" / cover.lstrip("/")).resolve()
                    if not cover_path.is_file():
                        issues.append(
                            {
                                "check": "music_cover",
                                "track": label,
                                "message": f"曲目 `{label}` 封面文件不存在：`public{cover}`",
                            }
                        )
                    else:
                        cover_bytes = cover_path.stat().st_size
                        if cover_bytes > MAX_MEDIA_BYTES:
                            issues.append(
                                {
                                    "check": "music_cover_size",
                                    "track": label,
                                    "message": f"曲目 `{label}` 封面体积 {cover_bytes / 1024:.1f} KiB 超过 1 MiB 上限",
                                }
                            )

            effective_dur = (
                actual_dur
                if actual_dur is not None
                else (float(declared_dur) if declared_dur is not None else None)
            )
            issues.extend(
                _validate_lyrics_timeline(
                    track.get("lines"),
                    effective_duration=effective_dur,
                    label=label,
                )
            )

            track_reports.append(
                {
                    "edition": edition,
                    "title": title,
                    "url": url,
                    "cover": cover or None,
                    "declared_duration": declared_dur,
                    "actual_duration": round(actual_dur, 2) if actual_dur is not None else None,
                    "audio_bytes": audio_bytes,
                    "cover_bytes": cover_bytes,
                    "lyrics_count": len(track.get("lines", []))
                    if isinstance(track.get("lines"), list)
                    else 0,
                }
            )

    display_chk, display_issues = _check_initial_player_display(root, editions)
    issues.extend(display_issues)

    checks.append(
        {
            "name": "music_tracks",
            "status": "passed" if not issues else "failed",
            "tracks_checked": len(track_reports),
            "issue_count": len(issues),
        }
    )
    checks.append(
        {
            "name": "ffprobe_duration",
            "status": "passed" if ffprobe_available else "skipped",
            "reason": None if ffprobe_available else "未安装 ffprobe，跳过音频实际时长核对",
        }
    )
    checks.append(display_chk)

    ok = len(issues) == 0
    errors = [{"check": i["check"], "track": i["track"], "message": i["message"]} for i in issues]
    summary = (
        f"音乐检查通过：共 {len(track_reports)} 首曲目（山间 {len(editions.get('hills', []))} 首、湖畔 {len(editions.get('lake', []))} 首），音频/封面/时长/歌词时间轴与首曲显示一致"
        if ok
        else f"音乐检查发现 {len(issues)} 项问题（共扫描 {len(track_reports)} 首曲目）"
    )
    return CommandResult(
        ok=ok,
        summary=summary,
        exit_code=EXIT_OK if ok else EXIT_FAIL,
        checks=checks,
        errors=errors,
        data={
            "component_present": True,
            "ffprobe_available": ffprobe_available,
            "tracks": track_reports,
            "issues": issues,
        },
    )


def _format_ts_track_entry(
    *,
    title: str,
    url: str,
    duration: float,
    lines_expr: str,
    artist: str | None = None,
    original_title: str | None = None,
    cover: str | None = None,
) -> str:
    def _q(val: str) -> str:
        return "'" + val.replace("\\", "\\\\").replace("'", "\\'") + "'"

    fields = [f"        title: {_q(title)},"]
    if original_title:
        fields.append(f"        originalTitle: {_q(original_title)},")
    if artist:
        fields.append(f"        artist: {_q(artist)},")
    fields.append(f"        url: {_q(url)},")
    if cover:
        fields.append(f"        cover: {_q(cover)},")
    dur_str = str(int(duration)) if float(duration).is_integer() else f"{duration:.2f}"
    fields.append(f"        duration: {dur_str},")
    fields.append(f"        lines: {lines_expr},")
    return "    {\n" + "\n".join(fields) + "\n    },"


def add_music_track(
    repo_root: Path,
    *,
    edition: str,
    title: str,
    audio_source: Path,
    cover_source: Path | None = None,
    artist: str | None = None,
    original_title: str | None = None,
    duration: float | None = None,
    lyrics_file: Path | None = None,
    license_confirmed: bool = False,
    apply: bool = False,
) -> CommandResult:
    """Preview (default) or apply adding a licensed track to hills or lake playlist."""
    root = repo_root.resolve()
    data_file = root / "src" / "data" / "music" / "index.ts"
    if not data_file.is_file():
        return CommandResult(
            ok=False,
            summary="当前分支缺少 `src/data/music/index.ts`，无法添加曲目。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "music_component_present", "message": "缺少歌单配置文件。"}],
        )

    ed = edition.strip().lower()
    if ed not in VALID_EDITIONS:
        return CommandResult(
            ok=False,
            summary=f"无效歌单版本 `{edition}`；仅支持 hills 或 lake。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "args", "message": f"无效 edition: {edition}"}],
        )

    audio_src = audio_source.resolve()
    if not audio_src.is_file():
        return CommandResult(
            ok=False,
            summary=f"音频文件不存在：{audio_src}",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "audio", "message": f"未找到音频文件：{audio_src}"}],
        )
    if audio_src.stat().st_size > MAX_MEDIA_BYTES:
        return CommandResult(
            ok=False,
            summary=f"音频文件体积 {audio_src.stat().st_size / 1024:.1f} KiB 超过仓库 1 MiB 限制，请先压缩再添加。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "music_size", "message": "音频超过 1 MiB 上限。"}],
        )

    cover_src: Path | None = None
    if cover_source is not None:
        cover_src = cover_source.resolve()
        if not cover_src.is_file():
            return CommandResult(
                ok=False,
                summary=f"封面文件不存在：{cover_src}",
                exit_code=EXIT_USAGE_OR_PREREQ,
                errors=[{"check": "cover", "message": f"未找到封面文件：{cover_src}"}],
            )
        if cover_src.stat().st_size > MAX_MEDIA_BYTES:
            return CommandResult(
                ok=False,
                summary=f"封面文件超过 1 MiB 限制：{cover_src.name}",
                exit_code=EXIT_USAGE_OR_PREREQ,
                errors=[{"check": "music_cover_size", "message": "封面超过 1 MiB 上限。"}],
            )

    probed_dur, _ = _probe_audio_duration(audio_src)
    final_duration = (
        duration
        if duration is not None
        else (round(probed_dur, 2) if probed_dur is not None else None)
    )
    if final_duration is None or final_duration <= 0:
        return CommandResult(
            ok=False,
            summary="无法自动探测音频时长，请通过 `--duration <秒>` 显式指定正数时长。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "duration", "message": "缺少有效时长。"}],
        )

    # Validate lyrics if supplied
    lyrics_rows: list[list[Any]] = [[0, title]]
    if lyrics_file is not None:
        lpath = lyrics_file.resolve()
        if not lpath.is_file():
            return CommandResult(
                ok=False,
                summary=f"歌词 JSON 文件不存在：{lpath}",
                exit_code=EXIT_USAGE_OR_PREREQ,
                errors=[{"check": "lyrics", "message": f"未找到歌词文件：{lpath}"}],
            )
        try:
            loaded = json.loads(lpath.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return CommandResult(
                ok=False,
                summary=f"歌词 JSON 解析失败：{exc}",
                exit_code=EXIT_USAGE_OR_PREREQ,
                errors=[{"check": "lyrics", "message": str(exc)}],
            )
        timeline_issues = _validate_lyrics_timeline(
            loaded, effective_duration=final_duration, label=title
        )
        if timeline_issues:
            return CommandResult(
                ok=False,
                summary=f"歌词时间轴校验未通过（共 {len(timeline_issues)} 项错误），已中止添加。",
                exit_code=EXIT_FAIL,
                errors=timeline_issues,
            )
        lyrics_rows = loaded

    dest_audio = root / "public" / "music" / ed / audio_src.name
    dest_cover = (
        (root / "public" / "music" / ed / cover_src.name) if cover_src is not None else None
    )
    url_path = f"/music/{ed}/{audio_src.name}"
    cover_url = f"/music/{ed}/{cover_src.name}" if cover_src is not None else None

    if dest_audio.exists() and dest_audio.resolve() != audio_src:
        return CommandResult(
            ok=False,
            summary=f"目标音频已存在，拒绝覆盖：`{dest_audio.relative_to(root).as_posix()}`",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "conflict", "message": "不会覆盖已有正式音频文件。"}],
        )
    if dest_cover is not None and dest_cover.exists() and dest_cover.resolve() != cover_src:
        return CommandResult(
            ok=False,
            summary=f"目标封面已存在，拒绝覆盖：`{dest_cover.relative_to(root).as_posix()}`",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[{"check": "conflict", "message": "不会覆盖已有正式封面文件。"}],
        )

    lines_expr = json.dumps(lyrics_rows, ensure_ascii=False)
    entry_snippet = _format_ts_track_entry(
        title=title,
        url=url_path,
        duration=final_duration,
        lines_expr=lines_expr,
        artist=artist,
        original_title=original_title,
        cover=cover_url,
    )

    planned_files = [f"public/music/{ed}/{audio_src.name} (copy)"]
    if cover_src is not None:
        planned_files.append(f"public/music/{ed}/{cover_src.name} (copy)")
    planned_files.append("src/data/music/index.ts (append track)")

    if not apply:
        return CommandResult(
            ok=True,
            summary=f"预览模式（未写入）：拟向 `{ed}` 歌单新增《{title}》（{final_duration}s），确认授权后加 `--apply --license-confirmed` 执行写入。",
            exit_code=EXIT_OK,
            checks=[{"name": "music_add_preview", "status": "passed", "applied": False}],
            data={
                "applied": False,
                "edition": ed,
                "title": title,
                "url": url_path,
                "cover": cover_url,
                "duration": final_duration,
                "planned_files": planned_files,
                "snippet": entry_snippet,
            },
        )

    if not license_confirmed:
        return CommandResult(
            ok=False,
            summary="写入前必须通过 `--license-confirmed` 明确确认该音频、封面与歌词具备公开发布授权。",
            exit_code=EXIT_USAGE_OR_PREREQ,
            errors=[
                {
                    "check": "license",
                    "message": "缺少发布授权确认参数 `--license-confirmed`。",
                    "next_step": "确认曲目与歌词拥有发布授权后重新运行并附加 `--license-confirmed`。",
                }
            ],
        )

    # Locate target edition array closing bracket in src/data/music/index.ts
    ts_text = data_file.read_text(encoding="utf-8")
    ed_match = re.search(rf"const\s+{ed}\s*(?::\s*Track\[\])?\s*=\s*\[", ts_text)
    if not ed_match:
        return CommandResult(
            ok=False,
            summary=f"未在 src/data/music/index.ts 中找到 `{ed}` 歌单数组声明。",
            exit_code=EXIT_FAIL,
            errors=[{"check": "music_parse", "message": f"找不到 const {ed} = [...]"}],
        )
    extracted = _extract_balanced(ts_text, ed_match.end() - 1, "[", "]")
    if extracted is None:
        return CommandResult(
            ok=False,
            summary=f"无法定位 `{ed}` 歌单数组结束位置。",
            exit_code=EXIT_FAIL,
            errors=[{"check": "music_parse", "message": "数组括号未闭合"}],
        )
    _, end_idx = extracted
    close_bracket_pos = end_idx - 1
    before = ts_text[:close_bracket_pos].rstrip()
    if before and not before.endswith(("[", ",")):
        before += ","
    new_ts_text = before + "\n" + entry_snippet + "\n" + ts_text[close_bracket_pos:]

    dest_audio.parent.mkdir(parents=True, exist_ok=True)
    if dest_audio.resolve() != audio_src:
        shutil.copy2(audio_src, dest_audio)
    if cover_src is not None and dest_cover is not None and dest_cover.resolve() != cover_src:
        shutil.copy2(cover_src, dest_cover)
    data_file.write_text(new_ts_text, encoding="utf-8")

    verify_res = check_music(root)
    return CommandResult(
        ok=verify_res.ok,
        summary=(
            f"已向 `{ed}` 歌单写入《{title}》并通过音乐校验。"
            if verify_res.ok
            else f"已写入《{title}》，但复检发现问题：{verify_res.summary}"
        ),
        exit_code=EXIT_OK if verify_res.ok else EXIT_FAIL,
        checks=[{"name": "music_add_apply", "status": "passed", "edition": ed}] + verify_res.checks,
        errors=verify_res.errors,
        data={
            "applied": True,
            "edition": ed,
            "title": title,
            "url": url_path,
            "cover": cover_url,
            "duration": final_duration,
            "modified_files": planned_files,
        },
    )


def format_music_text(result: CommandResult, *, action: str, verbose: bool = False) -> str:
    lines = [result.summary]
    data = result.data
    if action == "check" and data and verbose:
        for tr in data.get("tracks", []):
            dur = f"声明 {tr['declared_duration']}s"
            if tr["actual_duration"] is not None:
                dur += f" / 实测 {tr['actual_duration']}s"
            size_kib = (
                f"{tr['audio_bytes'] / 1024:.1f} KiB" if tr["audio_bytes"] is not None else "缺失"
            )
            lines.append(
                f"  - [{tr['edition']}] {tr['title']} ({tr['url']}, {size_kib}, {dur}, 歌词 {tr['lyrics_count']} 行)"
            )
    elif action == "add" and data and not data.get("applied"):
        lines.append("  拟变更文件：")
        for f in data.get("planned_files", []):
            lines.append(f"    - {f}")
        lines.append("  拟追加配置片段：")
        for sline in data.get("snippet", "").splitlines():
            lines.append(f"    {sline}")
    if result.errors:
        lines.append("  问题详情：")
        for err in result.errors:
            lines.append(f"    - [{err.get('check', 'error')}] {err.get('message', '')}")
            if err.get("next_step"):
                lines.append(f"      下一步：{err['next_step']}")
    return "\n".join(lines)

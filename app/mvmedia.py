"""ffmpeg/ffprobe helpers for the MV workbench.

All commands are argv lists (never a shell string) and go through
``util.run_capture`` so no console window flashes on Windows.  Failures are
mapped to :class:`app.mv.MvError` codes that the API can render as a normal
error envelope.
"""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from typing import Iterable

from .mv import MvError
from .util import run_capture

FFMPEG_TIMEOUT_S = 300.0
FFPROBE_TIMEOUT_S = 30.0


def _require_executable(executable: str | Path, code: str) -> str:
    text = str(executable or "").strip()
    if not text:
        raise MvError("未找到 ffmpeg，请先在设置中安装或指定路径", code)
    candidate = Path(text)
    if candidate.is_file():
        return str(candidate)
    found = shutil.which(text)
    if found:
        return found
    raise MvError("未找到 ffmpeg，请先在设置中安装或指定路径", code)


def _run(executable: str | Path, argv: list[str], *, timeout: float) -> str:
    path = _require_executable(executable, "MV_FFMPEG_MISSING")
    code, output = run_capture([path, *argv], timeout=timeout)
    if code == 0:
        return output
    if code == 127:
        raise MvError("未找到 ffmpeg，请先在设置中安装或指定路径", "MV_FFMPEG_MISSING")
    if code == 124:
        raise MvError("ffmpeg 处理超时", "MV_FFMPEG_TIMEOUT", (output or "")[-800:])
    raise MvError("ffmpeg 处理失败", "MV_FFMPEG_FAILED", (output or "")[-800:])


def probe_duration(ffprobe: str | Path, path: str | Path) -> float | None:
    """Best-effort media duration in seconds; ``None`` means unknown."""
    target = Path(path)
    if not target.is_file():
        return None
    executable = _require_executable(ffprobe, "MV_FFPROBE_MISSING")
    code, output = run_capture(
        [
            executable,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(target),
        ],
        timeout=FFPROBE_TIMEOUT_S,
    )
    if code != 0:
        return None
    try:
        data = json.loads(output)
        duration = (data.get("format") or {}).get("duration")
        number = float(duration)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    return round(number, 3)


def slice_audio(
    ffmpeg: str | Path,
    source: str | Path,
    start_ms: int,
    end_ms: int,
    output: str | Path,
    *,
    sample_rate: int = 48_000,
) -> Path:
    """Cut ``[start_ms, end_ms)`` to a 48 kHz stereo PCM WAV.

    ``-ss`` intentionally follows ``-i``: decoding from the start makes the cut
    sample-accurate (important because shot boundaries are lyric timestamps, not
    frame boundaries).  A four-minute song decodes in well under a second.
    """
    start = max(0, int(start_ms))
    end = max(start + 1, int(end_ms))
    duration = (end - start) / 1000.0
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    _run(
        ffmpeg,
        [
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-ss",
            f"{start / 1000.0:.3f}",
            "-t",
            f"{duration:.3f}",
            "-vn",
            "-ac",
            "2",
            "-ar",
            str(int(sample_rate)),
            "-c:a",
            "pcm_s16le",
            str(target),
        ],
        timeout=max(60.0, FFMPEG_TIMEOUT_S),
    )
    if not target.is_file() or target.stat().st_size <= 44:
        raise MvError("音频切片失败：输出为空", "MV_FFMPEG_FAILED", str(target))
    return target


def trim_shot(
    ffmpeg: str | Path,
    raw_video: str | Path,
    audio_segment: str | Path,
    output: str | Path,
    *,
    keep_frames: int,
) -> Path:
    """Keep exactly the first ``keep_frames`` frames and mux the shot audio.

    ``apad`` + ``-t`` extends the (slightly shorter) audio segment with up to one
    frame of silence so the container keeps the requested frame count.  The
    final MV replaces this audio with the user's full song anyway.
    """
    frames = int(keep_frames)
    if frames <= 0:
        raise MvError("分镜保留帧数不合法", "MV_SHOT_FRAMES_INVALID")
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    duration = frames / 24.0
    _run(
        ffmpeg,
        [
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(raw_video),
            "-i",
            str(audio_segment),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-frames:v",
            str(frames),
            "-af",
            "apad",
            "-t",
            f"{duration:.6f}",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-r",
            "24",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            str(target),
        ],
        timeout=max(120.0, FFMPEG_TIMEOUT_S),
    )
    if not target.is_file():
        raise MvError("分镜截取失败：输出不存在", "MV_FFMPEG_FAILED", str(target))
    return target


def write_concat_list(paths: Iterable[str | Path], list_path: str | Path) -> Path:
    """Write an ffconcat list, escaping single quotes and using POSIX slashes."""
    target = Path(list_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = ["ffconcat version 1.0"]
    for item in paths:
        text = Path(item).resolve().as_posix()
        escaped = text.replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def concat_shots(
    ffmpeg: str | Path,
    shot_paths: list[str | Path],
    output: str | Path,
) -> Path:
    """Concatenate shots, re-encoding video to guarantee identical parameters."""
    if not shot_paths:
        raise MvError("没有可拼接的分镜", "MV_MERGE_NO_SHOTS")
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    list_path = target.parent / "concat.txt"
    write_concat_list(shot_paths, list_path)
    _run(
        ffmpeg,
        [
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_path),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-r",
            "24",
            "-an",
            "-movflags",
            "+faststart",
            str(target),
        ],
        timeout=max(180.0, FFMPEG_TIMEOUT_S + 30.0 * len(shot_paths)),
    )
    if not target.is_file():
        raise MvError("分镜拼接失败：输出不存在", "MV_FFMPEG_FAILED", str(target))
    return target


def mux_full_audio(
    ffmpeg: str | Path,
    video: str | Path,
    song: str | Path,
    output: str | Path,
) -> Path:
    """Replace the concatenated video's audio with the full song (shorter wins)."""
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    _run(
        ffmpeg,
        [
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-i",
            str(song),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-shortest",
            "-movflags",
            "+faststart",
            str(target),
        ],
        timeout=max(180.0, FFMPEG_TIMEOUT_S),
    )
    if not target.is_file():
        raise MvError("成片音轨替换失败：输出不存在", "MV_FFMPEG_FAILED", str(target))
    return target

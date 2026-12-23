"""Asset probing plus a whitelist guard for local media streaming.

The guard exists because the workbench previews reference assets the user picked
from arbitrary folders. Streaming *any* absolute path would let a malicious page
(or a crafted spec) read local files, so previews only serve media under an
approved root, a path the native picker just returned, or a path already
referenced by a saved draft.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Iterable

from .util import run_capture

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
AUDIO_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus"}
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS | AUDIO_EXTS

CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
}

MAX_REMEMBERED = 512


def media_kind(path: Path | str) -> str:
    suffix = Path(str(path)).suffix.lower()
    if suffix in IMAGE_EXTS:
        return "image"
    if suffix in VIDEO_EXTS:
        return "video"
    if suffix in AUDIO_EXTS:
        return "audio"
    return ""


def content_type(path: Path | str) -> str:
    return CONTENT_TYPES.get(Path(str(path)).suffix.lower(), "application/octet-stream")


def read_image_size(path: Path) -> tuple[int, int] | None:
    """Read pixel size from PNG/JPEG/GIF/BMP/WebP headers (no Pillow needed)."""
    try:
        with Path(path).open("rb") as fh:
            head = fh.read(32)
            if len(head) < 4:
                return None
            if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
                return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
            if head[:6] in {b"GIF87a", b"GIF89a"}:
                return int.from_bytes(head[6:8], "little"), int.from_bytes(head[8:10], "little")
            if head[:2] == b"BM" and len(head) >= 26:
                width = abs(int.from_bytes(head[18:22], "little", signed=True))
                height = abs(int.from_bytes(head[22:26], "little", signed=True))
                return (width, height) if width and height else None
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                return _webp_size(fh)
            if head[:2] == b"\xff\xd8":
                return _jpeg_size(fh)
    except (OSError, ValueError):
        return None
    return None


def _webp_size(fh) -> tuple[int, int] | None:
    fh.seek(12)
    chunk = fh.read(18)
    if len(chunk) < 14:
        return None
    if chunk[:4] == b"VP8X":
        width = int.from_bytes(chunk[8:11], "little") + 1
        height = int.from_bytes(chunk[11:14], "little") + 1
        return width, height
    if chunk[:4] == b"VP8 " and len(chunk) >= 14:
        width = int.from_bytes(chunk[10:12], "little") & 0x3FFF
        height = int.from_bytes(chunk[12:14], "little") & 0x3FFF
        return (width, height) if width and height else None
    return None


def _jpeg_size(fh) -> tuple[int, int] | None:
    fh.seek(2)
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    for _ in range(512):
        marker = fh.read(2)
        if len(marker) < 2 or marker[0] != 0xFF:
            return None
        code = marker[1]
        if code in {0xD8, 0xD9, 0x01} or 0xD0 <= code <= 0xD7:
            continue
        length_bytes = fh.read(2)
        if len(length_bytes) < 2:
            return None
        length = int.from_bytes(length_bytes, "big")
        if length < 2:
            return None
        if code in sof_markers:
            data = fh.read(5)
            if len(data) < 5:
                return None
            height = int.from_bytes(data[1:3], "big")
            width = int.from_bytes(data[3:5], "big")
            return (width, height) if width and height else None
        fh.seek(length - 2, os.SEEK_CUR)
    return None


def probe_video(path: Path, *, ffprobe: str | None = None) -> dict[str, Any]:
    """Best-effort width/height/duration/audio presence via ffprobe.

    Both video and audio streams are listed so callers can tell whether a canvas
    carries an audio track. An empty dict means "unknown" (no ffprobe / parse
    failure); callers should treat a missing ``hasAudio`` conservatively.
    """
    ffprobe = ffprobe or shutil.which("ffprobe")
    if not ffprobe:
        return {}
    code, out = run_capture(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height,duration:format=duration",
            "-of",
            "json",
            str(path),
        ],
        timeout=20.0,
    )
    if code != 0:
        return {}
    try:
        data = json.loads(out)
    except (json.JSONDecodeError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    streams = [s for s in data.get("streams") or [] if isinstance(s, dict)]
    stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    result: dict[str, Any] = {}
    try:
        if stream.get("width") and stream.get("height"):
            result["width"] = int(stream["width"])
            result["height"] = int(stream["height"])
    except (TypeError, ValueError):
        pass
    duration = stream.get("duration")
    if duration is None and isinstance(data.get("format"), dict):
        duration = data["format"].get("duration")
    try:
        if duration is not None:
            result["durationS"] = round(float(duration), 3)
    except (TypeError, ValueError):
        pass
    result["hasAudio"] = any(s.get("codec_type") == "audio" for s in streams)
    return result


def probe_asset(raw: str) -> dict[str, Any]:
    path = _norm(raw)
    target = Path(path) if path else Path(str(raw or ""))
    kind = media_kind(target)
    base: dict[str, Any] = {
        "path": str(target),
        "exists": False,
        "kind": kind,
        "name": target.name,
        "sizeBytes": 0,
        "width": None,
        "height": None,
        "durationS": None,
        "error": "" if kind else "不支持的素材类型",
    }
    if not path:
        base["error"] = "路径不合法"
        return base
    base["exists"] = target.is_file()
    if not base["exists"]:
        base["error"] = "文件不存在"
        return base
    try:
        base["sizeBytes"] = target.stat().st_size
    except OSError as exc:
        base["error"] = f"无法读取文件：{exc}"
        return base
    if kind == "image":
        size = read_image_size(target)
        if size:
            base["width"], base["height"] = size
        else:
            base["error"] = "无法识别图片尺寸"
    elif kind == "video":
        base.update(probe_video(target))
    elif kind == "audio":
        # ``probe_video`` reads format duration even without a video stream, so
        # audio assets get the duration the MV workbench needs.
        probe = probe_video(target)
        if probe.get("durationS") is not None:
            base["durationS"] = probe["durationS"]
    return base


class MediaGuard:
    """Allow local media only under approved roots or explicitly picked paths."""

    def __init__(self, limit: int = MAX_REMEMBERED) -> None:
        self._lock = threading.Lock()
        self._limit = max(1, int(limit))
        self._seen: OrderedDict[str, None] = OrderedDict()

    def remembered_count(self) -> int:
        with self._lock:
            return len(self._seen)

    def remember(self, raw: str | Path) -> None:
        text = _norm(raw)
        if not text:
            return
        with self._lock:
            self._seen[text] = None
            self._seen.move_to_end(text)
            while len(self._seen) > self._limit:
                self._seen.popitem(last=False)

    def remember_many(self, paths: Iterable[str | Path]) -> None:
        for item in paths or []:
            self.remember(item)

    def allows(self, raw: str | Path, roots: Iterable[Path | str]) -> bool:
        target = _norm(raw)
        if not target:
            return False
        path = Path(target)
        try:
            if not path.is_file():
                return False
        except OSError:
            return False
        if not media_kind(path):
            return False
        with self._lock:
            if target in self._seen:
                return True
        for root in roots or []:
            base = _norm(root)
            if not base:
                continue
            parent = Path(base)
            try:
                if path == parent or parent in path.parents:
                    return True
            except OSError:
                continue
        return False


def _norm(raw: str | Path) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        return str(Path(os.path.expandvars(os.path.expanduser(text))).resolve())
    except (OSError, RuntimeError, ValueError):
        return ""

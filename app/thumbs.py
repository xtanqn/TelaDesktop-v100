"""Thumbnail rendering and disk cache.

Windows shell has no portable image scaler without extra dependencies, so the
GDI+ path is used directly. Videos have no still image GDI+ can decode, so the
first usable frame is extracted with ``ffmpeg`` — but only when one is actually
available (global ``PATH`` or the copy the application installed under
``tools/ffmpeg``). Without ffmpeg the video thumbnail is simply unavailable and
callers keep showing their existing placeholder.

Cache files are keyed by path + mtime + size: editing or replacing an output
file invalidates its thumbnail automatically.
"""

from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from .media import media_kind
from .util import CREATE_NO_WINDOW

log = logging.getLogger(__name__)

THUMB_SIZES = (256, 512)

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# Pull the frame a bit into the clip: the very first frame of generated videos is
# often a fade-in / blank canvas. Short clips fall back to 0 s when the seek
# lands past the end (ffmpeg then exits 0 but writes nothing).
_VIDEO_SEEK_S = 1.0
_FFMPEG_TIMEOUT_S = 20.0
# A grid opens dozens of video tiles at once; four decoders is plenty to keep
# the first paint responsive without letting ffmpeg saturate the CPU.
_FFMPEG_SLOTS = threading.BoundedSemaphore(4)
_THUMB_UNSET = object()


def render_thumb(path: Path, size: int) -> bytes | None:
    """Downscale an image with GDI+, returning PNG bytes.

    Returns ``None`` when the file is not a decodable image (video, audio,
    unreadable) so the caller can fall back to streaming the original bytes.
    """
    if os.name != "nt":
        return None
    try:
        gdiplus = ctypes.windll.gdiplus
        import tempfile
        from ctypes import wintypes

        class GdiplusStartupInput(ctypes.Structure):
            _fields_ = [
                ("GdiplusVersion", wintypes.UINT),
                ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", wintypes.BOOL),
                ("SuppressExternalCodecs", wintypes.BOOL),
            ]

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        gdiplus.GdiplusStartup.argtypes = [
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(GdiplusStartupInput),
            ctypes.c_void_p,
        ]
        gdiplus.GdiplusStartup.restype = ctypes.c_long
        gdiplus.GdipCreateBitmapFromFile.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipCreateBitmapFromFile.restype = ctypes.c_long
        gdiplus.GdipGetImageWidth.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
        gdiplus.GdipGetImageHeight.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
        gdiplus.GdipCreateBitmapFromScan0.restype = ctypes.c_long
        gdiplus.GdipCreateBitmapFromScan0.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        gdiplus.GdipGetImageGraphicsContext.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        gdiplus.GdipDrawImageRectI.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        gdiplus.GdipSetInterpolationMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdiplus.GdipSaveImageToFile.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.POINTER(GUID),
            ctypes.c_void_p,
        ]
        gdiplus.GdipDisposeImage.argtypes = [ctypes.c_void_p]
        gdiplus.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
        gdiplus.GdiplusShutdown.argtypes = [ctypes.c_void_p]

        token = ctypes.c_void_p()
        startup = GdiplusStartupInput(1, None, False, False)
        if gdiplus.GdiplusStartup(ctypes.byref(token), ctypes.byref(startup), None) != 0:
            return None
        try:
            image = ctypes.c_void_p()
            if gdiplus.GdipCreateBitmapFromFile(ctypes.c_wchar_p(str(path)), ctypes.byref(image)) != 0:
                return None
            try:
                width = ctypes.c_uint(0)
                height = ctypes.c_uint(0)
                if gdiplus.GdipGetImageWidth(image, ctypes.byref(width)) != 0:
                    return None
                if gdiplus.GdipGetImageHeight(image, ctypes.byref(height)) != 0:
                    return None
                if not width.value or not height.value:
                    return None

                scale = min(size / width.value, size / height.value, 1.0)
                new_w = max(1, int(width.value * scale))
                new_h = max(1, int(height.value * scale))

                thumb = ctypes.c_void_p()
                # PixelFormat32bppARGB == 0x26200A
                if gdiplus.GdipCreateBitmapFromScan0(new_w, new_h, 0, 0x26200A, None, ctypes.byref(thumb)) != 0:
                    return None
                try:
                    graphics = ctypes.c_void_p()
                    if gdiplus.GdipGetImageGraphicsContext(thumb, ctypes.byref(graphics)) != 0:
                        return None
                    try:
                        gdiplus.GdipSetInterpolationMode(graphics, 7)  # HighQualityBicubic
                        if gdiplus.GdipDrawImageRectI(graphics, image, 0, 0, new_w, new_h) != 0:
                            return None
                    finally:
                        gdiplus.GdipDeleteGraphics(graphics)

                    png_clsid = GUID(
                        0x557CF406,
                        0x1A04,
                        0x11D3,
                        (ctypes.c_ubyte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E),
                    )
                    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
                        tmp_path = Path(handle.name)
                    try:
                        if gdiplus.GdipSaveImageToFile(
                            thumb, ctypes.c_wchar_p(str(tmp_path)), ctypes.byref(png_clsid), None
                        ) != 0:
                            return None
                        return tmp_path.read_bytes()
                    finally:
                        tmp_path.unlink(missing_ok=True)
                finally:
                    gdiplus.GdipDisposeImage(thumb)
            finally:
                gdiplus.GdipDisposeImage(image)
        finally:
            gdiplus.GdiplusShutdown(token)
    except Exception:  # noqa: BLE001 - thumbnailing is best effort
        log.debug("thumbnail failed for %s", path, exc_info=True)
        return None


def find_ffmpeg() -> str | None:
    """Locate an ffmpeg usable for frame extraction.

    Mirrors the dependency probe's precedence for the two cases that need no
    settings: the global ``PATH`` entry first, then the copy the application
    installed under the data root. The server normally passes the path resolved
    by :class:`app.deps.DependencyManager` instead (it also honours the pinned
    override), so this is the fallback for direct callers and tests.
    """
    try:
        found = shutil.which("ffmpeg")
        if found:
            return found
        from . import paths

        managed = paths.ffmpeg_bin_dir() / "ffmpeg.exe"
        return str(managed) if managed.is_file() else None
    except Exception:  # noqa: BLE001 - discovery must never break thumbnails
        return None


def _run_ffmpeg_bytes(argv: list[str], *, timeout: float = _FFMPEG_TIMEOUT_S) -> bytes | None:
    """Run ffmpeg and capture binary stdout (``run_capture`` decodes text)."""
    kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "timeout": timeout,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        with _FFMPEG_SLOTS:
            proc = subprocess.run(argv, **kwargs)
    except (subprocess.TimeoutExpired, OSError):
        log.debug("ffmpeg thumbnail command failed: %s", argv, exc_info=True)
        return None
    if proc.returncode != 0:
        log.debug("ffmpeg thumbnail exited %s: %s", proc.returncode, (proc.stderr or b"")[-400:])
        return None
    return proc.stdout or b""


def render_video_thumb(path: Path, size: int, ffmpeg: str | Path) -> bytes | None:
    """Extract one frame as a PNG scaled to fit ``size``.

    Returns ``None`` when ffmpeg is missing, cannot decode the file, or the
    write is cut short — the caller then keeps its placeholder.
    """
    if not ffmpeg:
        return None
    exe = str(ffmpeg)
    scale = (
        f"scale='min({size},iw)':'min({size},ih)':"
        "force_original_aspect_ratio=decrease"
    )
    for seek in (_VIDEO_SEEK_S, 0.0):
        argv = [
            exe,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-ss",
            f"{seek:.3f}",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-map",
            "0:v:0",
            "-vf",
            scale,
            "-an",
            "-sn",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "pipe:1",
        ]
        data = _run_ffmpeg_bytes(argv)
        if data and data.startswith(_PNG_MAGIC):
            return data
        # Seeking past the end of a very short clip yields an empty file with
        # exit code 0, so fall through and retry from the first frame.
    return None


def _cache_key(path: Path, size: int) -> str:
    stat = path.stat()
    raw = f"{path.resolve()}|{stat.st_mtime_ns}|{stat.st_size}|{size}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def cached_thumb(
    path: Path,
    size: int,
    cache_dir: Path,
    *,
    ffmpeg: str | Path | None | object = _THUMB_UNSET,
) -> Path | None:
    """Render (or reuse) a thumbnail PNG and return its cache path.

    Images go through GDI+; videos are extracted with ffmpeg when ``ffmpeg`` is
    provided (or discoverable). Returning ``None`` means "no thumbnail": the
    file is not decodable, is audio, or no ffmpeg is available.
    """
    size = max(64, min(int(size or 256), 1024))
    try:
        if not path.is_file():
            return None
        key = _cache_key(path, size)
    except OSError:
        return None

    target = cache_dir / f"{key}.png"
    if target.is_file() and target.stat().st_size > 0:
        return target

    if media_kind(path) == "video":
        exe = find_ffmpeg() if ffmpeg is _THUMB_UNSET else ffmpeg
        data = render_video_thumb(path, size, exe) if exe else None
    else:
        data = render_thumb(path, size)
    if data is None:
        return None

    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
    except OSError:
        log.debug("thumbnail cache write failed for %s", path, exc_info=True)
        return None
    return target


def prune_cache(cache_dir: Path, keep: int = 4000) -> int:
    """Best-effort cap on cache entries; oldest files go first."""
    try:
        files = sorted(cache_dir.glob("*.png"), key=lambda item: item.stat().st_mtime)
    except OSError:
        return 0
    removed = 0
    for item in files[:-keep] if len(files) > keep else []:
        try:
            item.unlink()
            removed += 1
        except OSError:
            pass
    return removed

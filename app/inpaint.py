"""Shared helpers for localized inpainting / FaceFix (``--canvas`` / ``--mask``).

``MASK_SUFFIXES`` is what may reach argv for ``--mask`` (the UI normalizes JPG /
WebP masks to PNG, so ``.mp4`` is the only non-PNG case). ``CANVAS_SUFFIXES``
additionally includes ``.safetensors`` for engine-level latent canvases that the
UI does not offer.
"""

from __future__ import annotations

import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

INPAINT_DEFAULTS: dict[str, Any] = {
    "canvas": "",
    "mask": "",
    "invert": False,
    "grow": 0,
    "feather": 0,
    "denoise": 1.0,
    "diffDiffusion": "auto",
    "facefix": False,
    "followCanvas": True,
}
MASK_SUFFIXES = frozenset({".png", ".mp4"})
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})
VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".mkv", ".webm"})
LATENT_SUFFIXES = frozenset({".safetensors"})
CANVAS_SUFFIXES = IMAGE_SUFFIXES | VIDEO_SUFFIXES | LATENT_SUFFIXES
MAX_MASK_BYTES = 32 * 1024 * 1024
MAX_MASK_SIDE = 16384
SESSION_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
#: Windows reserves these device names for any extension (same set as ``app/tools.py``).
RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
#: 8-byte signature + 8-byte chunk header (length + type) + 13-byte IHDR body + 4-byte CRC.
_MIN_PNG_IHDR_BYTES = 8 + 8 + 13 + 4
_SAVE_ATTEMPTS = 8


class InpaintError(ValueError):
    """A user-correctable inpainting problem."""

    def __init__(self, message: str, code: str = "INPAINT_MASK_INVALID") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class InpaintTooLarge(InpaintError):
    """Mask PNG exceeds ``MAX_MASK_BYTES``."""

    def __init__(self, message: str, code: str = "INPAINT_MASK_TOO_LARGE") -> None:
        super().__init__(message, code)


def _suffix(path: str | None) -> str:
    return Path(str(path or "")).suffix.lower()


def valid_session(value: Any) -> bool:
    """True for a safe single path segment: lowercase, no device name, no trailing dot."""
    text = str(value or "")
    if not SESSION_RE.fullmatch(text) or text.endswith("."):
        return False
    return text.split(".")[0].lower() not in RESERVED


def canvas_is_image(path: str | None) -> bool:
    """True when the canvas path has an image extension (suffix only, no I/O)."""
    return _suffix(path) in IMAGE_SUFFIXES


def canvas_is_video(path: str | None) -> bool:
    """True when the canvas path has a video extension (suffix only, no I/O)."""
    return _suffix(path) in VIDEO_SUFFIXES


def follows_canvas(spec: dict[str, Any]) -> bool:
    """True when inpaint should inherit the canvas geometry instead of ``--size``/``--frames``."""
    inpaint = spec.get("inpaint") or {}
    return (
        str(spec.get("mode") or "") == "inpaint"
        and inpaint.get("followCanvas", True) is True
        and bool(str(inpaint.get("canvas") or "").strip())
    )


def png_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read IHDR width/height from PNG bytes without applying ``MAX_MASK_SIDE``."""
    if len(data) < _MIN_PNG_IHDR_BYTES or data[:8] != _PNG_SIG:
        return None
    if int.from_bytes(data[8:12], "big") != 13 or data[12:16] != b"IHDR":
        return None
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    if width <= 0 or height <= 0:
        return None
    return width, height


def png_size(data: bytes) -> tuple[int, int] | None:
    """Like :func:`png_dimensions`, but also enforce the ``MAX_MASK_SIDE`` mask cap."""
    dims = png_dimensions(data)
    if dims is None:
        return None
    width, height = dims
    if width > MAX_MASK_SIDE or height > MAX_MASK_SIDE:
        return None
    return dims


def _write_new_file(path: Path, data: bytes) -> None:
    """Create ``path`` exclusively and write ``data``; close the fd on every path."""
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o644)
    try:
        with os.fdopen(fd, "wb") as handle:
            fd = -1  # ownership transferred to the file object
            handle.write(data)
    finally:
        if fd != -1:
            try:
                os.close(fd)
            except OSError:
                pass


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def save_mask_png(png: bytes, *, session: str, root: Path) -> dict[str, Any]:
    """Validate and store an immutable mask PNG under ``root/inpaint/<session>/``.

    Content is written to a uniquely named ``.tmp`` file in the same directory
    (``O_CREAT | O_EXCL``) and then published with :func:`os.rename`, which fails
    with ``FileExistsError`` when the target already exists — the target is never
    overwritten. On such a collision the timestamp/token is re-rolled up to
    ``_SAVE_ATTEMPTS`` times, and every failure unlinks the temp file before
    raising ``INPAINT_WRITE_FAILED``.
    """
    if not valid_session(session):
        raise InpaintError(
            "session 名称只能包含小写字母、数字、点、下划线和连字符，且不能是 Windows 设备名或以点结尾",
            "INPAINT_SESSION_INVALID",
        )
    if len(png) > MAX_MASK_BYTES:
        raise InpaintTooLarge("遮罩 PNG 超过 32 MiB 上限")
    dims = png_size(png)
    if dims is None:
        raise InpaintError("遮罩必须是有效 PNG，且宽高不超过 16384")
    directory = Path(root) / "inpaint" / session
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise InpaintError(f"遮罩写入失败：{exc}", "INPAINT_WRITE_FAILED") from exc
    for _ in range(_SAVE_ATTEMPTS):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        token = secrets.token_hex(3)
        temp = directory / f"mask-{stamp}-{token}.tmp"
        target = directory / f"mask-{stamp}-{token}.png"
        try:
            _write_new_file(temp, png)
        except FileExistsError:
            continue  # temp-name collision (vanishingly unlikely): re-roll
        except OSError as exc:
            _unlink_quiet(temp)
            raise InpaintError(f"遮罩写入失败：{exc}", "INPAINT_WRITE_FAILED") from exc
        try:
            os.rename(temp, target)
        except FileExistsError:
            _unlink_quiet(temp)
            continue
        except OSError as exc:
            _unlink_quiet(temp)
            raise InpaintError(f"遮罩写入失败：{exc}", "INPAINT_WRITE_FAILED") from exc
        return {
            "path": str(target.resolve()),
            "width": dims[0],
            "height": dims[1],
            "bytes": len(png),
        }
    raise InpaintError("无法生成唯一的遮罩文件名，请稍后重试", "INPAINT_WRITE_FAILED")

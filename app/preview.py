"""Decode tela's live terminal preview into small PNG frames.

tela renders its sampling preview as an ANSI truecolor half-block HUD on
stderr.  With ``--preview on`` the same stream that already carries
``step n/m`` also contains a low-resolution image of the current denoising
step.  The runner used to discard those frames because they only made
``run.log`` unreadable; this module keeps the pixels instead.

The format is a terminal presentation, not a stable API.  Everything here is
therefore best-effort: a line that does not look exactly like a preview row is
ignored, and a stream that stops parsing simply produces no preview.  A broken
preview must never fail a render.
"""

from __future__ import annotations

import base64
import re
import struct
import time
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

RGB = tuple[int, int, int]

# TAEH3 is the tiny neural decoder tela 0.5.20+ uses for its live preview.  The
# engine looks for it under ``vae_approx/`` first and then ``vae/`` (one level,
# exact filename), so the app only has to mirror that lookup to decide whether
# ``--preview vae`` is safe: that value *fails the render* when the file is
# missing, while ``on`` silently downloads it (and can stall on a bad network).
TAEH3_FILENAMES = ("taeh3_decoder_int8.safetensors", "taeh3.safetensors")
TAEH3_SUBDIRS = ("vae_approx", "vae")

# tela's HUD uses ``▀`` for two vertically stacked pixels.  ``▄`` and ``█``
# are accepted too so a future HUD tweak does not blank the feature.
_BLOCK_CHARS = "▀▄█"
_BLOCK_SET = frozenset(_BLOCK_CHARS)
_CELL_RE = re.compile(r"\x1b\[([0-9;]*)m|([▀▄█])")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*(?:\x07|\x1b\\)")
# Kitty graphics: ``ESC_G<header>;<base64>ESC\\`` (ST) or BEL terminated.
_APC_RE = re.compile(r"\x1b_G([^;\x1b]*);([^\x1b]*)(?:\x1b\\|\x07)")

_DEFAULT_FG: RGB = (244, 239, 231)
_DEFAULT_BG: RGB = (0, 0, 0)


@dataclass(frozen=True)
class PreviewFrame:
    """One decoded preview image plus its pixel dimensions."""

    png: bytes
    width: int
    height: int


def _xterm256(index: int) -> RGB:
    """Approximate the xterm 256-colour cube (only used as a fallback)."""
    index = max(0, min(255, int(index)))
    if index < 16:
        basic = (
            (0, 0, 0),
            (128, 0, 0),
            (0, 128, 0),
            (128, 128, 0),
            (0, 0, 128),
            (128, 0, 128),
            (0, 128, 128),
            (192, 192, 192),
            (128, 128, 128),
            (255, 0, 0),
            (0, 255, 0),
            (255, 255, 0),
            (0, 0, 255),
            (255, 0, 255),
            (0, 255, 255),
            (255, 255, 255),
        )
        return basic[index]
    if index < 232:
        value = index - 16
        levels = (0, 95, 135, 175, 215, 255)
        return levels[(value // 36) % 6], levels[(value // 6) % 6], levels[value % 6]
    grey = 8 + (index - 232) * 10
    return grey, grey, grey


def _apply_sgr(codes: list[int], fg: RGB, bg: RGB) -> tuple[RGB, RGB]:
    i = 0
    while i < len(codes):
        code = codes[i]
        if code == 0:
            fg, bg = _DEFAULT_FG, _DEFAULT_BG
            i += 1
        elif code == 39:
            fg = _DEFAULT_FG
            i += 1
        elif code == 49:
            bg = _DEFAULT_BG
            i += 1
        elif code in (38, 48) and i + 4 < len(codes) and codes[i + 1] == 2:
            color = (codes[i + 2], codes[i + 3], codes[i + 4])
            if code == 38:
                fg = color
            else:
                bg = color
            i += 5
        elif code in (38, 48) and i + 2 < len(codes) and codes[i + 1] == 5:
            color = _xterm256(codes[i + 2])
            if code == 38:
                fg = color
            else:
                bg = color
            i += 3
        else:
            i += 1
    return fg, bg


def _plain(line: str) -> str:
    return _ANSI_RE.sub("", line).strip()


def _first_block_run(raw: str) -> int:
    """Length of the leading run of half-block glyphs, after ANSI stripping."""
    plain = _plain(raw)
    run = 0
    for char in plain:
        if char not in _BLOCK_SET:
            break
        run += 1
    return run


def _is_preview_row(raw: str, *, min_run: int = 24) -> bool:
    """Whether a line starts with a wide enough half-block pixel row.

    An image row can carry HUD text to its right (for example ``step 2/25``),
    so the rest of the line is not required to be blank.  A narrow run is a
    progress bar (``▀▀▀ ... step``), not a pixel row.
    """
    return _first_block_run(raw) >= min_run


def parse_halfblock_row(raw: str, *, min_run: int = 24) -> tuple[list[RGB], list[RGB]] | None:
    """Parse one ANSI truecolor half-block row into top/bottom pixel lists."""
    if not _is_preview_row(raw, min_run=min_run):
        return None

    fg, bg = _DEFAULT_FG, _DEFAULT_BG
    top: list[RGB] = []
    bottom: list[RGB] = []
    for match in _CELL_RE.finditer(raw):
        sgr, char = match.group(1), match.group(2)
        if sgr is not None:
            values = [int(value) for value in sgr.split(";") if value.isdigit()]
            fg, bg = _apply_sgr(values or [0], fg, bg)
            continue
        if char == "▀":
            top.append(fg)
            bottom.append(bg)
        elif char == "▄":
            top.append(bg)
            bottom.append(fg)
        elif char == "█":
            top.append(fg)
            bottom.append(fg)
    if not top:
        return None
    return top, bottom


def find_taeh3(roots: Iterable[str | Path]) -> Path | None:
    """First TAEH3 checkpoint the engine would accept, in engine lookup order.

    Mirrors ``vae_approx/`` before ``vae/`` and the INT8 decoder before the
    full checkpoint.  A missing file is not an error: it only means the runner
    must ask for ``--preview linear`` instead of ``vae``.
    """
    for root in roots:
        base = Path(root)
        for subdir in TAEH3_SUBDIRS:
            for name in TAEH3_FILENAMES:
                candidate = base / subdir / name
                try:
                    if candidate.is_file() and candidate.stat().st_size > 0:
                        return candidate
                except OSError:
                    continue
    return None


def strip_apc(text: str) -> str:
    """Remove Kitty graphics APC sequences from an engine output chunk.

    tela emits the high-resolution preview as ``ESC_G ... ESC\\`` blocks.  They
    are *not* ANSI CSI and would otherwise land in ``run.log`` as megabytes of
    base64 (the current log cleaner only strips CSI/OSC).
    """
    if "\x1b_G" not in text:
        return text
    return _APC_RE.sub("", text)


def encode_png(width: int, height: int, rgb: bytes, *, level: int = 3) -> bytes:
    """Encode raw RGB24 as a PNG using only the standard library."""
    if width <= 0 or height <= 0 or len(rgb) < width * height * 3:
        return b""
    stride = width * 3
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # PNG filter type: None
        start = y * stride
        raw.extend(rgb[start : start + stride])

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=max(0, min(9, int(level))))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _frame_from_rows(
    rows: list[str],
    *,
    min_run: int,
    min_width: int,
    max_width: int,
    min_rows: int,
    max_rows: int,
) -> PreviewFrame | None:
    if len(rows) < min_rows or len(rows) > max_rows:
        return None
    parsed = [parse_halfblock_row(row, min_run=min_run) for row in rows]
    parsed = [row for row in parsed if row is not None]
    if len(parsed) < min_rows or len(parsed) > max_rows:
        return None
    width = min(min(len(top), len(bottom)) for top, bottom in parsed)
    if width < min_width or width > max_width:
        return None

    height = len(parsed) * 2
    rgb = bytearray(width * height * 3)
    offset = 0
    for top, bottom in parsed:
        for r, g, b in top[:width]:
            rgb[offset : offset + 3] = bytes((r, g, b))
            offset += 3
        for r, g, b in bottom[:width]:
            rgb[offset : offset + 3] = bytes((r, g, b))
            offset += 3
    png = encode_png(width, height, bytes(rgb))
    if not png:
        return None
    return PreviewFrame(png=png, width=width, height=height)


class PreviewDecoder:
    """Collect HUD rows and turn the newest complete frame into a PNG.

    ``feed`` is deliberately cheap: it only classifies rows and keeps the raw
    strings.  Parsing/PNG encoding happens in ``take``, which the runner calls
    at step boundaries (and once at the end), not for every HUD redraw.
    """

    def __init__(
        self,
        *,
        min_run: int = 24,
        min_width: int = 24,
        max_width: int = 192,
        min_rows: int = 4,
        max_rows: int = 96,
        idle_s: float = 0.45,
    ) -> None:
        self.min_run = min_run
        self.min_width = min_width
        self.max_width = max_width
        self.min_rows = min_rows
        self.max_rows = max_rows
        self.idle_s = idle_s
        self._rows: list[str] = []
        self._pending: list[str] = []
        self._last_block = 0.0

    def reset(self) -> None:
        self._rows = []
        self._pending = []
        self._last_block = 0.0

    def feed(self, raw: str) -> None:
        """Feed one raw stdout chunk; returns nothing and never raises.

        An empty line ends the current frame.  HUD text lines that do not start
        with a wide pixel row (progress bars, loading lines) are ignored: they
        are painted *between* rows and must not split the image.
        """
        if not raw or not raw.strip():
            if self._rows:
                self._pending = self._rows
                self._rows = []
            return
        if _is_preview_row(raw, min_run=self.min_run):
            self._rows.append(raw)
            self._last_block = time.monotonic()
            return
        # A line with no half-block glyph at all is the boundary between two
        # HUD frames (or ordinary engine output after the image).
        if not any(char in raw for char in _BLOCK_CHARS):
            if self._rows:
                self._pending = self._rows
                self._rows = []
            return
        # A narrow block run is a HUD progress bar/loading spinner; ignore it
        # without breaking the image above/below it.

    def tick(self, *, force: bool = False) -> None:
        """Move an idle row block to pending so it can be taken later."""
        if not self._rows:
            return
        if force or time.monotonic() - self._last_block >= self.idle_s:
            self._pending = self._rows
            self._rows = []

    def take(self, *, force: bool = False) -> PreviewFrame | None:
        """Decode and consume the newest pending frame, if any.

        Only ``force`` promotes an unterminated row block (used once at the end
        of a render); normal calls consume frames already closed by a blank
        line.  This is what keeps a step line in the middle of a frame from
        publishing a cropped image.
        """
        if force:
            self.tick(force=True)
        if not self._pending:
            return None
        rows = self._pending
        self._pending = []
        return _frame_from_rows(
            rows,
            min_run=self.min_run,
            min_width=self.min_width,
            max_width=self.max_width,
            min_rows=self.min_rows,
            max_rows=self.max_rows,
        )


class KittyPreviewDecoder:
    """Decode tela's Kitty-graphics preview into PNG frames.

    With ``TELA_PREVIEW_PROTO=kitty`` the engine writes the *decoded* TAEH3
    frame as a base64 RGB24 Kitty image (long edge capped at ``256 * scale``)
    instead of a half-block grid.  That is 3-6x the linear resolution of the
    ANSI path, at the cost of a much heavier write: one ``ESC_G`` block per
    redraw, split into 4 KiB chunks.

    ``feed`` returns the chunk with every APC removed so the runner can keep
    using its normal log/progress handling; ``take`` returns the newest frame.
    Best-effort by design: a malformed header or a truncated payload drops that
    frame and never raises.
    """

    def __init__(self, *, max_pixels: int = 4_000_000, png_level: int = 1) -> None:
        self.max_pixels = max_pixels
        self.png_level = png_level
        self._carry = ""
        self._chunks: list[str] = []
        self._width = 0
        self._height = 0
        self._pending: PreviewFrame | None = None

    def reset(self) -> None:
        self._carry = ""
        self._chunks = []
        self._width = 0
        self._height = 0
        self._pending = None

    def feed(self, raw: str) -> str:
        """Consume APC blocks in ``raw`` and return the non-APC remainder."""
        if not raw:
            return ""
        if "\x1b_G" not in raw and not self._carry:
            return raw
        buf = self._carry + raw
        self._carry = ""
        out: list[str] = []
        pos = 0
        while True:
            start = buf.find("\x1b_G", pos)
            if start < 0:
                out.append(buf[pos:])
                break
            out.append(buf[pos:start])
            st = buf.find("\x1b\\", start)
            bel = buf.find("\x07", start)
            if bel >= 0 and (st < 0 or bel < st):
                end, step = bel, 1
            else:
                end, step = st, 2
            if end < 0:
                # Incomplete APC: keep it for the next chunk.  Bound the carry
                # so a truncated stream cannot grow without limit.
                self._carry = buf[start:]
                if len(self._carry) > 8 * 1024 * 1024:
                    self._carry = ""
                break
            self._consume(buf[start + 3 : end])
            pos = end + step
        return "".join(out)

    def take(self) -> PreviewFrame | None:
        frame = self._pending
        self._pending = None
        return frame

    # -- internals -------------------------------------------------------
    def _consume(self, payload: str) -> None:
        header, _, data = payload.partition(";")
        opts: dict[str, str] = {}
        for part in header.split(","):
            key, _, value = part.partition("=")
            if key:
                opts[key] = value
        if opts.get("a") == "d":
            self._chunks = []
            return
        try:
            if opts.get("s"):
                self._width = int(opts["s"])
            if opts.get("v"):
                self._height = int(opts["v"])
        except ValueError:
            self._chunks = []
            return
        if not data:
            return
        self._chunks.append(data)
        if opts.get("m", "0") == "1":
            return
        self._finish()

    def _finish(self) -> None:
        width, height = self._width, self._height
        chunks = self._chunks
        self._chunks = []
        if width <= 0 or height <= 0 or width * height > self.max_pixels:
            return
        try:
            raw = base64.b64decode("".join(chunks), validate=False)
        except (ValueError, TypeError):
            return
        expected = width * height * 3
        if len(raw) < expected:
            return
        png = encode_png(width, height, raw[:expected], level=self.png_level)
        if png:
            self._pending = PreviewFrame(png=png, width=width, height=height)

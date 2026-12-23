"""Thumbnail rendering tests.

Video thumbnails shell out to ffmpeg, which the test environment may or may not
have; every test here injects the ffmpeg path and the subprocess result, so the
suite stays offline and deterministic.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from app import paths
from app import thumbs


def make_png_bytes(width: int = 32, height: int = 24) -> bytes:
    raw = b""
    for _ in range(height):
        raw += b"\x00" + bytes([30, 120, 200] * width)

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = struct.pack(">I", len(data)) + tag + data
        return body + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw))
    png += chunk(b"IEND", b"")
    return png


def test_find_ffmpeg_prefers_path(monkeypatch) -> None:
    monkeypatch.setattr(thumbs.shutil, "which", lambda name: r"C:\tools\ffmpeg.exe")
    assert thumbs.find_ffmpeg() == r"C:\tools\ffmpeg.exe"


def test_find_ffmpeg_falls_back_to_managed_install(tmp_path: Path, monkeypatch) -> None:
    bin_dir = tmp_path / "tools" / "ffmpeg" / "bin"
    bin_dir.mkdir(parents=True)
    managed = bin_dir / "ffmpeg.exe"
    managed.write_bytes(b"fake")
    monkeypatch.setattr(thumbs.shutil, "which", lambda name: None)
    monkeypatch.setattr(paths, "ffmpeg_bin_dir", lambda: bin_dir)
    assert thumbs.find_ffmpeg() == str(managed)


def test_find_ffmpeg_returns_none_when_absent(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(thumbs.shutil, "which", lambda name: None)
    monkeypatch.setattr(paths, "ffmpeg_bin_dir", lambda: tmp_path / "missing")
    assert thumbs.find_ffmpeg() is None


def test_render_video_thumb_seeks_and_scales(tmp_path: Path, monkeypatch) -> None:
    calls: list[list[str]] = []
    png = make_png_bytes()

    def fake_run(argv, *, timeout=20.0):
        calls.append(argv)
        return png

    monkeypatch.setattr(thumbs, "_run_ffmpeg_bytes", fake_run)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"fake")

    assert thumbs.render_video_thumb(clip, 256, "ffmpeg.exe") == png
    assert len(calls) == 1
    argv = calls[0]
    assert argv[0] == "ffmpeg.exe"
    assert argv[argv.index("-ss") + 1] == "1.000"
    assert argv[argv.index("-i") + 1] == str(clip)
    assert argv[argv.index("-map") + 1] == "0:v:0"
    scale = argv[argv.index("-vf") + 1]
    assert "min(256,iw)" in scale and "force_original_aspect_ratio=decrease" in scale
    assert argv[-1] == "pipe:1"


def test_render_video_thumb_retries_from_first_frame(tmp_path: Path, monkeypatch) -> None:
    calls: list[list[str]] = []
    png = make_png_bytes()

    def fake_run(argv, *, timeout=20.0):
        calls.append(argv)
        # Short clip: seeking past the end yields exit 0 and no bytes.
        return b"" if len(calls) == 1 else png

    monkeypatch.setattr(thumbs, "_run_ffmpeg_bytes", fake_run)
    clip = tmp_path / "short.mp4"
    clip.write_bytes(b"fake")

    assert thumbs.render_video_thumb(clip, 128, "ffmpeg.exe") == png
    assert len(calls) == 2
    assert calls[1][calls[1].index("-ss") + 1] == "0.000"


def test_render_video_thumb_without_ffmpeg_does_nothing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        thumbs, "_run_ffmpeg_bytes", lambda *args, **kwargs: pytest.fail("should not run")
    )
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"fake")
    assert thumbs.render_video_thumb(clip, 128, "") is None


def test_cached_thumb_extracts_video_frame_and_caches(tmp_path: Path, monkeypatch) -> None:
    png = make_png_bytes()
    calls = {"n": 0}

    def fake_run(argv, *, timeout=20.0):
        calls["n"] += 1
        return png

    monkeypatch.setattr(thumbs, "_run_ffmpeg_bytes", fake_run)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 64)
    cache = tmp_path / "thumbs"

    first = thumbs.cached_thumb(clip, 128, cache, ffmpeg="ffmpeg.exe")
    assert first is not None and first.is_file()
    assert first.read_bytes() == png
    assert calls["n"] == 1

    second = thumbs.cached_thumb(clip, 128, cache, ffmpeg="ffmpeg.exe")
    assert second == first
    assert calls["n"] == 1


def test_cached_thumb_without_ffmpeg_keeps_placeholder(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        thumbs, "_run_ffmpeg_bytes", lambda *args, **kwargs: pytest.fail("should not run")
    )
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 64)
    assert thumbs.cached_thumb(clip, 128, tmp_path / "thumbs", ffmpeg=None) is None
    assert not (tmp_path / "thumbs").exists()


def test_cached_thumb_discards_non_png_output(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(thumbs, "_run_ffmpeg_bytes", lambda *args, **kwargs: b"not a png")
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 64)
    assert thumbs.cached_thumb(clip, 128, tmp_path / "thumbs", ffmpeg="ffmpeg.exe") is None

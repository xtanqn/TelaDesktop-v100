from __future__ import annotations

import base64
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.inpaint import (
    CANVAS_SUFFIXES,
    IMAGE_SUFFIXES,
    INPAINT_DEFAULTS,
    LATENT_SUFFIXES,
    MASK_SUFFIXES,
    MAX_MASK_BYTES,
    RESERVED,
    SESSION_RE,
    VIDEO_SUFFIXES,
    InpaintError,
    InpaintTooLarge,
    canvas_is_image,
    canvas_is_video,
    follows_canvas,
    png_dimensions,
    png_size,
    save_mask_png,
)

# Real 1x1 RGBA PNG (same fixture as tests/test_api_prompt.py).
_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z1xkAAAAASUVORK5CYII="
)


class _FrozenDatetime(datetime):
    """Pin the timestamp so filename-collision tests are deterministic."""

    @classmethod
    def now(cls, tz=None):  # noqa: ANN001 - datetime protocol
        return datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


def _png(width: int = 2, height: int = 2) -> bytes:
    # Only the signature and IHDR are needed for the server-side validation.
    return (
        b"\x89PNG\r\n\x1a\n"
        + (13).to_bytes(4, "big")
        + b"IHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
        + b"\x08\x02\x00\x00\x00"
        + b"\x00" * 4
    )


def _png_with_chunk_length(length: int, width: int = 2, height: int = 2) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + length.to_bytes(4, "big")
        + b"IHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
        + b"\x08\x02\x00\x00\x00"
        + b"\x00" * 4
    )


def test_follows_canvas_requires_mode_flag_and_canvas() -> None:
    assert follows_canvas({"mode": "inpaint", "inpaint": {"canvas": "a.mp4", "followCanvas": True}})
    assert not follows_canvas({"mode": "t2v", "inpaint": {"canvas": "a.mp4", "followCanvas": True}})
    assert not follows_canvas({"mode": "inpaint", "inpaint": {"canvas": "a.mp4", "followCanvas": False}})
    assert not follows_canvas({"mode": "inpaint", "inpaint": {"canvas": "", "followCanvas": True}})


def test_follows_canvas_defaults() -> None:
    # followCanvas 缺省为 true（设计 D4），但设计同时要求 canvas 非空。
    assert follows_canvas({"mode": "inpaint", "inpaint": {"canvas": "a.mp4"}})
    assert not follows_canvas({"mode": "inpaint", "inpaint": {"canvas": "   "}})
    assert not follows_canvas({"mode": "t2v", "inpaint": {"canvas": "a.mp4"}})
    # `inpaint` 整段缺失等价于画布为空，因此不跟随（设计 D4：canvas 非空）。
    assert not follows_canvas({"mode": "inpaint"})
    assert not follows_canvas({})


def test_canvas_kind_is_suffix_only() -> None:
    assert canvas_is_image("a.PNG")
    assert canvas_is_image("a.webp")
    assert not canvas_is_image("a.mp4")
    assert canvas_is_video("a.MP4")
    assert not canvas_is_video("a.png")
    assert not canvas_is_image(None)
    assert not canvas_is_video(None)


def test_constants_match_design_spec() -> None:
    assert INPAINT_DEFAULTS == {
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
    assert MASK_SUFFIXES == frozenset({".png", ".mp4"})
    assert IMAGE_SUFFIXES == frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})
    assert VIDEO_SUFFIXES == frozenset({".mp4", ".mov", ".mkv", ".webm"})
    assert LATENT_SUFFIXES == frozenset({".safetensors"})
    assert CANVAS_SUFFIXES == IMAGE_SUFFIXES | VIDEO_SUFFIXES | LATENT_SUFFIXES
    assert MAX_MASK_BYTES == 32 * 1024 * 1024
    assert SESSION_RE.pattern == r"^[a-z0-9][a-z0-9._-]{0,31}$"
    assert {"con", "com1", "com9", "lpt9"} <= RESERVED


def test_save_mask_png_writes_unique_immutable_files(tmp_path: Path) -> None:
    first = save_mask_png(_png(), session="inpaint", root=tmp_path)
    second = save_mask_png(_png(), session="inpaint", root=tmp_path)
    assert first["path"] != second["path"]
    assert Path(first["path"]).is_file() and Path(second["path"]).is_file()
    assert (first["width"], first["height"]) == (2, 2)
    directory = (tmp_path / "inpaint" / "inpaint").resolve()
    assert Path(first["path"]).parent == directory
    # 不可变：两次写入后第一个文件内容不变，且都逐字节等于上传内容。
    assert Path(first["path"]).read_bytes() == _png()
    assert Path(second["path"]).read_bytes() == _png()
    assert first["bytes"] == second["bytes"] == len(_png())


def test_save_mask_png_returns_absolute_path_inside_root(tmp_path: Path) -> None:
    saved = save_mask_png(_png(), session="inpaint", root=tmp_path)
    path = Path(saved["path"])
    assert path.is_absolute()
    assert path.resolve().is_relative_to((tmp_path / "inpaint" / "inpaint").resolve())


def test_save_mask_png_rejects_bad_input(tmp_path: Path) -> None:
    with pytest.raises(InpaintError):
        save_mask_png(b"not a png", session="inpaint", root=tmp_path)
    with pytest.raises(InpaintError):
        save_mask_png(_png(), session="../escape", root=tmp_path)
    with pytest.raises(InpaintError):
        save_mask_png(_png(20000, 2), session="inpaint", root=tmp_path)
    directory = tmp_path / "inpaint" / "inpaint"
    assert not directory.exists() or not any(directory.glob("*.png"))
    assert not any(tmp_path.rglob("*.tmp"))


@pytest.mark.parametrize("session", ["con", "com1", "lpt9", "a.", "", "Inpaint", "a" * 33, "../escape"])
def test_save_mask_png_rejects_bad_session(tmp_path: Path, session: str) -> None:
    with pytest.raises(InpaintError) as info:
        save_mask_png(_png(), session=session, root=tmp_path)
    assert info.value.code == "INPAINT_SESSION_INVALID"
    assert not (tmp_path / "inpaint").exists()


def test_save_mask_png_accepts_max_length_session(tmp_path: Path) -> None:
    saved = save_mask_png(_png(), session="a" * 32, root=tmp_path)
    assert Path(saved["path"]).is_file()


def test_save_mask_png_rejects_oversize(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.inpaint.MAX_MASK_BYTES", 16)
    with pytest.raises(InpaintTooLarge):
        save_mask_png(_png(), session="inpaint", root=tmp_path)
    assert not any(tmp_path.rglob("*.png"))
    assert not any(tmp_path.rglob("*.tmp"))


def test_save_mask_png_retries_on_filename_collision(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.inpaint.datetime", _FrozenDatetime)
    tokens = iter(["aaaaaa", "aaaaaa", "bbbbbb"])
    monkeypatch.setattr("app.inpaint.secrets.token_hex", lambda n=3: next(tokens))
    first = save_mask_png(_png(), session="inpaint", root=tmp_path)
    second = save_mask_png(_png(), session="inpaint", root=tmp_path)
    assert first["path"] != second["path"]
    assert Path(first["path"]).read_bytes() == _png()
    assert Path(second["path"]).read_bytes() == _png()


def test_save_mask_png_never_overwrites_and_gives_up(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.inpaint.datetime", _FrozenDatetime)
    monkeypatch.setattr("app.inpaint.secrets.token_hex", lambda n=3: "aaaaaa")
    directory = tmp_path / "inpaint" / "inpaint"
    directory.mkdir(parents=True)
    target = directory / "mask-20260102T030405-aaaaaa.png"
    target.write_bytes(b"ORIGINAL")
    with pytest.raises(InpaintError) as info:
        save_mask_png(_png(), session="inpaint", root=tmp_path)
    assert info.value.code == "INPAINT_WRITE_FAILED"
    assert target.read_bytes() == b"ORIGINAL"
    assert not any(directory.glob("*.tmp"))


def test_save_mask_png_cleans_temp_when_write_fails(tmp_path: Path, monkeypatch) -> None:
    def flaky_write(path: Path, data: bytes) -> None:
        path.write_bytes(b"partial")
        raise OSError("no space")

    monkeypatch.setattr("app.inpaint._write_new_file", flaky_write)
    with pytest.raises(InpaintError) as info:
        save_mask_png(_png(), session="inpaint", root=tmp_path)
    assert info.value.code == "INPAINT_WRITE_FAILED"
    directory = tmp_path / "inpaint" / "inpaint"
    assert not any(directory.glob("*.tmp"))
    assert not any(directory.glob("*.png"))


def test_save_mask_png_cleans_temp_when_rename_fails(tmp_path: Path, monkeypatch) -> None:
    real_rename = os.rename
    calls = {"n": 0}

    def flaky_rename(src, dst):  # noqa: ANN001 - os.rename protocol
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")
        return real_rename(src, dst)

    monkeypatch.setattr("app.inpaint.os.rename", flaky_rename)
    with pytest.raises(InpaintError) as info:
        save_mask_png(_png(), session="inpaint", root=tmp_path)
    assert info.value.code == "INPAINT_WRITE_FAILED"
    directory = tmp_path / "inpaint" / "inpaint"
    assert not any(directory.glob("*.tmp"))
    assert not any(directory.glob("*.png"))


def test_png_size_reads_ihdr() -> None:
    assert png_size(_png(4, 3)) == (4, 3)
    assert png_size(b"nope") is None


def test_png_size_accepts_real_browser_png() -> None:
    assert len(_ONE_PIXEL_PNG) > 33
    assert png_dimensions(_ONE_PIXEL_PNG) == (1, 1)
    assert png_size(_ONE_PIXEL_PNG) == (1, 1)


def test_png_dimensions_ignores_mask_side_cap() -> None:
    oversized = _png(20000, 2)
    assert png_dimensions(oversized) == (20000, 2)
    assert png_size(oversized) is None


def test_png_size_requires_real_ihdr_chunk() -> None:
    assert png_size(_png_with_chunk_length(13)) == (2, 2)
    # 声明长度为 0 的 IHDR 不是合法 IHDR（必须恰好 13 字节）。
    assert png_size(_png_with_chunk_length(0)) is None
    assert png_size(_png_with_chunk_length(12)) is None
    # 不足一个完整 IHDR（含 CRC）的输入直接拒绝。
    assert png_size(_png()[:32]) is None
    assert png_size(_png()) is not None

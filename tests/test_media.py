from __future__ import annotations

from pathlib import Path

from app.media import MediaGuard, content_type, media_kind, probe_asset, probe_video, read_image_size

PNG_1x1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000000020001e221bc330000000049454e44ae426082"
)


def _write_png(path: Path, size: tuple[int, int] = (1, 1)) -> Path:
    width, height = size
    header = PNG_1x1[:16] + width.to_bytes(4, "big") + height.to_bytes(4, "big")
    path.write_bytes(header + PNG_1x1[24:])
    return path


def _write_gif(path: Path, size: tuple[int, int] = (7, 5)) -> Path:
    width, height = size
    path.write_bytes(b"GIF89a" + width.to_bytes(2, "little") + height.to_bytes(2, "little") + b"\x00" * 8)
    return path


def _write_bmp(path: Path, size: tuple[int, int] = (9, 11)) -> Path:
    width, height = size
    header = b"BM" + b"\x00" * 16 + width.to_bytes(4, "little", signed=True) + height.to_bytes(4, "little", signed=True)
    path.write_bytes(header + b"\x00" * 8)
    return path


def _write_jpeg(path: Path, size: tuple[int, int] = (640, 480)) -> Path:
    width, height = size
    app0 = b"\xff\xe0" + (16).to_bytes(2, "big") + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0 = b"\xff\xc0" + (17).to_bytes(2, "big") + b"\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big")
    path.write_bytes(b"\xff\xd8" + app0 + sof0 + b"\xff\xd9")
    return path


def test_media_kind_by_extension(tmp_path: Path) -> None:
    assert media_kind(tmp_path / "a.png") == "image"
    assert media_kind(tmp_path / "a.MP4") == "video"
    assert media_kind(tmp_path / "a.wav") == "audio"
    assert media_kind(tmp_path / "a.txt") == ""


def test_content_type_defaults(tmp_path: Path) -> None:
    assert content_type(tmp_path / "a.png") == "image/png"
    assert content_type(tmp_path / "a.MOV") == "video/quicktime"
    assert content_type(tmp_path / "a.unknown") == "application/octet-stream"


def test_reads_png_dimensions(tmp_path: Path) -> None:
    path = _write_png(tmp_path / "a.png", (3552, 4736))
    assert read_image_size(path) == (3552, 4736)


def test_reads_gif_and_bmp_dimensions(tmp_path: Path) -> None:
    assert read_image_size(_write_gif(tmp_path / "a.gif")) == (7, 5)
    assert read_image_size(_write_bmp(tmp_path / "a.bmp")) == (9, 11)


def test_reads_jpeg_dimensions(tmp_path: Path) -> None:
    assert read_image_size(_write_jpeg(tmp_path / "a.jpg")) == (640, 480)


def test_read_image_size_survives_garbage(tmp_path: Path) -> None:
    path = tmp_path / "garbage.png"
    path.write_bytes(b"not an image at all")
    assert read_image_size(path) is None


def test_probe_reports_missing(tmp_path: Path) -> None:
    asset = probe_asset(tmp_path / "nope.png")
    assert asset["exists"] is False
    assert asset["error"]
    assert asset["kind"] == "image"


def test_probe_image_reports_size(tmp_path: Path) -> None:
    path = _write_png(tmp_path / "ref.png", (64, 32))
    asset = probe_asset(path)
    assert asset["exists"] is True
    assert asset["kind"] == "image"
    assert (asset["width"], asset["height"]) == (64, 32)
    assert asset["sizeBytes"] > 0
    assert asset["error"] == ""


def test_probe_rejects_unknown_type(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("hello", encoding="utf-8")
    asset = probe_asset(path)
    assert asset["kind"] == ""
    assert asset["error"]


def test_probe_audio_has_no_dimensions(tmp_path: Path) -> None:
    path = tmp_path / "voice.wav"
    path.write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt ")
    asset = probe_asset(path)
    assert asset["kind"] == "audio"
    assert asset["width"] is None
    assert asset["error"] == ""


def test_guard_allows_roots_and_rejects_outside(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    inside = _write_png(out / "a.png")
    outside = _write_png(tmp_path / "b.png")
    guard = MediaGuard()
    assert guard.allows(inside, [out])
    assert not guard.allows(outside, [out])
    guard.remember(str(outside))
    assert guard.allows(outside, [out])


def test_guard_rejects_traversal_escapes(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    outside = _write_png(tmp_path / "b.png")
    guard = MediaGuard()
    assert not guard.allows(out / ".." / "b.png", [out])
    assert outside.exists()


def test_guard_rejects_non_media(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    text = out / "a.txt"
    text.write_text("x", encoding="utf-8")
    assert not MediaGuard().allows(text, [out])


def test_guard_rejects_directories(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    assert not MediaGuard().allows(out, [out])


def test_guard_is_bounded(tmp_path: Path) -> None:
    guard = MediaGuard(limit=2)
    guard.remember_many(["a.png", "b.png", "c.png"])
    assert guard.remembered_count() == 2


def test_probe_video_reports_audio_presence(monkeypatch) -> None:
    import json

    payload = {
        "streams": [
            {"codec_type": "video", "width": 320, "height": 256, "duration": "3.04"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "3.04"},
    }

    def fake_run(argv, timeout=0.0):
        return 0, json.dumps(payload)

    monkeypatch.setattr("app.media.run_capture", fake_run, raising=False)
    probe = probe_video(Path("clip.mp4"), ffprobe="ffprobe")
    assert probe["hasAudio"] is True
    assert (probe["width"], probe["height"]) == (320, 256)

    payload["streams"] = [payload["streams"][0]]
    probe = probe_video(Path("silent.mp4"), ffprobe="ffprobe")
    assert probe["hasAudio"] is False

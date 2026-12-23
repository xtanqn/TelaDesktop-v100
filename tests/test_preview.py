from __future__ import annotations

import base64

from app.config import SettingsStore
from app.preview import (
    KittyPreviewDecoder,
    PreviewDecoder,
    encode_png,
    find_taeh3,
    parse_halfblock_row,
    strip_apc,
)


def _row(red: int = 10, width: int = 32) -> str:
    return f"\x1b[38;2;{red};20;30m" + "▀" * width + "\x1b[0m"


def test_parse_halfblock_row_uses_truecolor() -> None:
    parsed = parse_halfblock_row("\x1b[38;2;1;2;3m\x1b[48;2;4;5;6m" + "▀" * 32)
    assert parsed is not None
    top, bottom = parsed
    assert top[0] == (1, 2, 3)
    assert bottom[0] == (4, 5, 6)


def test_decoder_emits_png_after_blank_line() -> None:
    decoder = PreviewDecoder()
    for _ in range(8):
        decoder.feed(_row())
    assert decoder.take() is None
    decoder.feed("")
    frame = decoder.take(force=True)
    assert frame is not None
    assert (frame.width, frame.height) == (32, 16)
    assert frame.png.startswith(b"\x89PNG\r\n\x1a\n")


def test_narrow_hud_bar_does_not_split_the_image() -> None:
    decoder = PreviewDecoder()
    for _ in range(4):
        decoder.feed(_row())
    # A HUD progress bar is only 18 blocks wide; it must be ignored rather than
    # treated as a pixel row or a frame boundary.
    decoder.feed("\x1b[38;2;1;1;1m" + "▀" * 18 + "  step 1/2\x1b[0m")
    for _ in range(4):
        decoder.feed(_row())
    decoder.feed("")
    frame = decoder.take(force=True)
    assert frame is not None
    assert (frame.width, frame.height) == (32, 16)


def test_hud_text_on_a_wide_row_is_kept_as_pixels() -> None:
    decoder = PreviewDecoder()
    for _ in range(8):
        decoder.feed(_row() + "  step 2/2")
    decoder.feed("")
    frame = decoder.take(force=True)
    assert frame is not None
    assert (frame.width, frame.height) == (32, 16)


def test_too_narrow_frames_are_discarded() -> None:
    decoder = PreviewDecoder()
    for _ in range(8):
        decoder.feed(_row(width=18))
    decoder.feed("")
    assert decoder.take(force=True) is None


def test_encode_png_rejects_bad_geometry() -> None:
    assert encode_png(0, 1, b"") == b""
    assert encode_png(2, 2, b"\x00" * 4) == b""


def test_preview_scale_setting(tmp_path) -> None:
    settings = SettingsStore(tmp_path / "settings.json")
    assert settings.preview_scale() == "3"
    settings.update({"ui": {"samplingPreviewQuality": "high"}})
    assert settings.preview_scale() == "4"
    settings.update({"ui": {"samplingPreview": False}})
    assert settings.preview_scale() == "0.5"
    # Unknown quality values fall back to standard rather than failing.
    settings.update({"ui": {"samplingPreview": True, "samplingPreviewQuality": "ultra"}})
    assert settings.preview_scale() == "3"


def test_preview_scale_kitty_uses_a_different_scale(tmp_path) -> None:
    """Kitty caps its long edge at 256*scale, so 2/3 map to 512/768 px."""
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update({"ui": {"samplingPreviewTransport": "kitty"}})
    assert settings.sampling_preview_transport() == "kitty"
    assert settings.preview_scale() == "2"
    settings.update({"ui": {"samplingPreviewQuality": "high"}})
    assert settings.preview_scale() == "3"
    # Garbage transport values fall back to the ANSI stream.
    settings.update({"ui": {"samplingPreviewTransport": "sixel"}})
    assert settings.sampling_preview_transport() == "ansi"
    assert settings.preview_scale() == "4"


def test_find_taeh3_mirrors_the_engine_lookup(tmp_path) -> None:
    root = tmp_path / "models"
    assert find_taeh3([root]) is None
    (root / "vae").mkdir(parents=True)
    (root / "vae" / "taeh3.safetensors").write_bytes(b"x")
    assert find_taeh3([root]).name == "taeh3.safetensors"
    # ``vae_approx`` wins and the INT8 decoder wins inside it.
    (root / "vae_approx").mkdir()
    (root / "vae_approx" / "taeh3_decoder_int8.safetensors").write_bytes(b"x")
    assert find_taeh3([root]).name == "taeh3_decoder_int8.safetensors"
    # Empty files are not "available": the engine would reject them.
    (root / "vae_approx" / "taeh3_decoder_int8.safetensors").write_bytes(b"")
    assert find_taeh3([root]).name == "taeh3.safetensors"


def _apc(w: int, h: int, rgb: bytes, *, split: bool = True) -> str:
    payload = base64.b64encode(rgb).decode("ascii")
    head = f"\x1b_Ga=T,f=24,s={w},v={h},c={w},r={h},q=2,m="
    if not split:
        return head + "0;" + payload + "\x1b\\"
    half = len(payload) // 2
    return (
        head + "1;" + payload[:half] + "\x1b\\"
        + "\x1b_Gm=0;" + payload[half:] + "\x1b\\"
    )


def test_kitty_decoder_parses_chunked_apc() -> None:
    rgb = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 0]) * 2  # 4x2
    decoder = KittyPreviewDecoder()
    rest = decoder.feed("hud text " + _apc(4, 2, rgb) + " tail")
    assert "hud text" in rest and "tail" in rest
    assert "\x1b_G" not in rest
    frame = decoder.take()
    assert frame is not None
    assert (frame.width, frame.height) == (4, 2)
    assert frame.png.startswith(b"\x89PNG\r\n\x1a\n")
    assert decoder.take() is None


def test_kitty_decoder_handles_a_split_apc_and_rejects_garbage() -> None:
    rgb = bytes([1, 2, 3] * 12)  # 4x3
    apc = _apc(4, 3, rgb, split=False)
    decoder = KittyPreviewDecoder()
    decoder.feed(apc[:10])
    assert decoder.take() is None
    decoder.feed(apc[10:])
    assert decoder.take() is not None
    # A truncated payload is dropped, not raised.
    decoder.feed("\x1b_Ga=T,f=24,s=4,v=3;AAAA\x1b\\")
    assert decoder.take() is None


def test_strip_apc_removes_kitty_blocks() -> None:
    text = "before" + _apc(1, 1, b"\x01\x02\x03") + "after"
    stripped = strip_apc(text)
    assert stripped == "beforeafter"

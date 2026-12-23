from __future__ import annotations

from pathlib import Path

import pytest

from app import mvmedia
from app.mv import MvError


@pytest.fixture()
def fake_ffmpeg(tmp_path: Path) -> Path:
    path = tmp_path / "ffmpeg.exe"
    path.write_bytes(b"fake")
    return path


def test_slice_audio_uses_accurate_seek_and_pcm(tmp_path: Path, fake_ffmpeg: Path, monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(argv, *, timeout=30.0, env=None, cwd=None):
        calls.append(list(argv))
        Path(argv[-1]).write_bytes(b"RIFF" + b"\0" * 128)
        return 0, ""

    monkeypatch.setattr(mvmedia, "run_capture", fake_run)
    out = tmp_path / "seg.wav"
    mvmedia.slice_audio(fake_ffmpeg, "song.mp3", 14_990, 22_530, out)
    argv = calls[0]
    assert "-ss" in argv and argv[argv.index("-ss") + 1] == "14.990"
    assert "-t" in argv and argv[argv.index("-t") + 1] == "7.540"
    assert "pcm_s16le" in argv
    assert out.is_file()


def test_trim_shot_keeps_requested_frames_and_pads_audio(
    tmp_path: Path, fake_ffmpeg: Path, monkeypatch
) -> None:
    calls: list[list[str]] = []

    def fake_run(argv, *, timeout=30.0, env=None, cwd=None):
        calls.append(list(argv))
        Path(argv[-1]).write_bytes(b"mp4")
        return 0, ""

    monkeypatch.setattr(mvmedia, "run_capture", fake_run)
    out = tmp_path / "shot.mp4"
    mvmedia.trim_shot(fake_ffmpeg, "raw.mp4", "seg.wav", out, keep_frames=181)
    argv = calls[0]
    assert "-frames:v" in argv and argv[argv.index("-frames:v") + 1] == "181"
    assert "apad" in argv
    assert "-t" in argv and argv[argv.index("-t") + 1] == "7.541667"
    assert "libx264" in argv


def test_concat_list_escapes_quotes_and_ffmpeg_reencodes(
    tmp_path: Path, fake_ffmpeg: Path, monkeypatch
) -> None:
    calls: list[list[str]] = []

    def fake_run(argv, *, timeout=30.0, env=None, cwd=None):
        calls.append(list(argv))
        Path(argv[-1]).write_bytes(b"mp4")
        return 0, ""

    monkeypatch.setattr(mvmedia, "run_capture", fake_run)
    first = tmp_path / "it's.mp4"
    first.write_bytes(b"x")
    second = tmp_path / "two.mp4"
    second.write_bytes(b"x")
    out = tmp_path / "concat.mp4"
    mvmedia.concat_shots(fake_ffmpeg, [first, second], out)
    list_text = (tmp_path / "concat.txt").read_text(encoding="utf-8")
    assert "ffconcat version 1.0" in list_text
    assert "it'\\''s.mp4" in list_text
    argv = calls[0]
    assert "-f" in argv and "concat" in argv
    assert "-an" in argv


def test_mux_full_audio_uses_shortest(tmp_path: Path, fake_ffmpeg: Path, monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(argv, *, timeout=30.0, env=None, cwd=None):
        calls.append(list(argv))
        Path(argv[-1]).write_bytes(b"mp4")
        return 0, ""

    monkeypatch.setattr(mvmedia, "run_capture", fake_run)
    out = tmp_path / "final.mp4"
    mvmedia.mux_full_audio(fake_ffmpeg, "concat.mp4", "song.mp3", out)
    argv = calls[0]
    assert "-shortest" in argv
    assert "0:v:0" in argv and "1:a:0" in argv


def test_ffmpeg_missing_error(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(mvmedia.shutil, "which", lambda _name: None)
    with pytest.raises(MvError) as excinfo:
        mvmedia.slice_audio(tmp_path / "nope.exe", "song.mp3", 0, 1000, tmp_path / "o.wav")
    assert excinfo.value.code == "MV_FFMPEG_MISSING"


def test_probe_duration_parses_json(tmp_path: Path, fake_ffmpeg: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        mvmedia,
        "run_capture",
        lambda argv, *, timeout=30.0, env=None, cwd=None: (
            0,
            '{"format": {"duration": "227.530000"}}',
        ),
    )
    assert mvmedia.probe_duration(fake_ffmpeg, fake_ffmpeg) == 227.53

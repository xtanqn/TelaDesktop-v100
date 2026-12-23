from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from app import deps, paths
from app.config import SettingsStore


def _settings(tmp_path: Path) -> SettingsStore:
    return SettingsStore(tmp_path / "settings.json")


def _fake_run(argv, **_kwargs):
    name = Path(argv[0]).name.lower()
    if name == "llama-server.exe":
        if argv[1] == "--version":
            return 0, "version: 1.1.1 (build 13171, commit x)\n"
        return 0, "Available devices:\n  CUDA0: NVIDIA GeForce RTX 5090 (32579 MiB, 30991 MiB free)\n"
    if name == "ffmpeg.exe":
        return 0, "ffmpeg version 8.0.1-full_build\nconfiguration: --enable-libx264 --enable-nvenc\n"
    if name == "ffprobe.exe":
        return 0, "ffprobe version 8.0.1-full_build\n"
    return 127, "not found"


def _llama_release() -> dict:
    return {
        "build": 13171,
        "cuda": "13.5",
        "asset": {
            "name": "llama-b13171-bin-win-cuda-13.5-x64.zip",
            "browser_download_url": "https://example.invalid/llama.zip",
            "digest": "sha256:abc",
        },
        "cudart": None,
    }


def _write_zip(dest: Path, entries: dict[str, str]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)


def _manager(tmp_path: Path, monkeypatch, *, which=None, run=_fake_run):
    llama_root = tmp_path / "tools" / "llama"
    ffmpeg_root = tmp_path / "tools" / "ffmpeg"
    downloads = tmp_path / "downloads" / "tools"
    monkeypatch.setattr(paths, "llama_tools_dir", lambda: llama_root)
    monkeypatch.setattr(paths, "ffmpeg_tools_dir", lambda: ffmpeg_root)
    monkeypatch.setattr(paths, "ffmpeg_bin_dir", lambda: ffmpeg_root / "bin")
    monkeypatch.setattr(paths, "tools_downloads_dir", lambda: downloads)
    monkeypatch.setattr(deps, "_common_llama_paths", lambda: [])
    monkeypatch.setattr(deps, "_common_ffmpeg_paths", lambda: [])
    return deps.DependencyManager(
        _settings(tmp_path),
        run=run,
        which=which or (lambda _name: None),
        client_factory=lambda: _NoopClient(),
        hardware_provider=lambda: {"driverCudaCeiling": "13.1"},
    )


class _NoopClient:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_install_llama_extracts_and_activates(tmp_path: Path, monkeypatch) -> None:
    manager = _manager(tmp_path, monkeypatch)
    monkeypatch.setattr(manager, "_latest_llama_release", _llama_release)

    def fake_download(_url, dest, _sha, _emit, _cancel):
        _write_zip(
            dest,
            {
                "llama-server.exe": "fake",
                "ggml-cuda.dll": "fake",
                "README.txt": "fake",
            },
        )

    monkeypatch.setattr(manager, "_download", fake_download)
    phases: list[str] = []

    def emit(phase, *_args, **_kwargs):
        phases.append(phase)

    info = manager.install(deps.LLAMA, emit=emit)

    assert info.state == "ok"
    assert info.source == "managed"
    assert info.version == "b13171"
    target = tmp_path / "tools" / "llama" / "b13171"
    assert (target / "llama-server.exe").is_file()
    assert (tmp_path / "tools" / "llama" / "state.json").is_file()
    assert "done" in phases


def test_install_llama_cancel_cleans_staging(tmp_path: Path, monkeypatch) -> None:
    manager = _manager(tmp_path, monkeypatch)
    monkeypatch.setattr(manager, "_latest_llama_release", _llama_release)

    def cancel_download(_url, _dest, _sha, _emit, _cancel):
        raise deps.DependencyError("DEP_CANCELLED", "已取消安装")

    monkeypatch.setattr(manager, "_download", cancel_download)
    with pytest.raises(deps.DependencyError) as excinfo:
        manager.install(deps.LLAMA)
    assert excinfo.value.code == "DEP_CANCELLED"
    staging = tmp_path / "tools" / "llama" / ".staging"
    assert not staging.exists() or not any(staging.iterdir())


def test_install_ffmpeg_extracts_bin(tmp_path: Path, monkeypatch) -> None:
    manager = _manager(tmp_path, monkeypatch)

    def fake_download(_url, dest, _sha, _emit, _cancel):
        _write_zip(
            dest,
            {
                "ffmpeg-8.0.1-essentials_build/bin/ffmpeg.exe": "fake",
                "ffmpeg-8.0.1-essentials_build/bin/ffprobe.exe": "fake",
                "ffmpeg-8.0.1-essentials_build/README.txt": "fake",
            },
        )

    monkeypatch.setattr(manager, "_download", fake_download)
    info = manager.install(deps.FFMPEG)

    assert info.state == "ok"
    assert info.source == "managed"
    assert info.version.startswith("8.0.1")
    bin_dir = tmp_path / "tools" / "ffmpeg" / "bin"
    assert (bin_dir / "ffmpeg.exe").is_file()
    assert (bin_dir / "ffprobe.exe").is_file()


def test_already_installed_requires_force(tmp_path: Path, monkeypatch) -> None:
    manager = _manager(tmp_path, monkeypatch)
    monkeypatch.setattr(manager, "_latest_llama_release", _llama_release)
    monkeypatch.setattr(
        manager,
        "_download",
        lambda _url, dest, _sha, _emit, _cancel: _write_zip(
            dest, {"llama-server.exe": "fake", "ggml-cuda.dll": "fake"}
        ),
    )
    manager.install(deps.LLAMA)
    with pytest.raises(deps.DependencyError) as excinfo:
        manager.install(deps.LLAMA)
    assert excinfo.value.code == "DEP_ALREADY_INSTALLED"


def test_uninstall_only_managed(tmp_path: Path, monkeypatch) -> None:
    manager = _manager(tmp_path, monkeypatch)
    monkeypatch.setattr(manager, "_latest_llama_release", _llama_release)
    monkeypatch.setattr(
        manager,
        "_download",
        lambda _url, dest, _sha, _emit, _cancel: _write_zip(
            dest, {"llama-server.exe": "fake", "ggml-cuda.dll": "fake"}
        ),
    )
    manager.install(deps.LLAMA)
    manager.uninstall(deps.LLAMA)
    assert not (tmp_path / "tools" / "llama" / "b13171").exists()

    with pytest.raises(deps.DependencyError) as excinfo:
        manager.uninstall(deps.LLAMA)
    assert excinfo.value.code == "DEP_NOT_MANAGED"

from __future__ import annotations

import os
from pathlib import Path

from app import deps, paths
from app.config import SettingsStore


def _settings(tmp_path: Path, **tools) -> SettingsStore:
    store = SettingsStore(tmp_path / "settings.json")
    if tools:
        store.update({"tools": tools})
    return store


def _which_factory(files: dict[str, Path]):
    def fake_which(name: str) -> str | None:
        path = files.get(name)
        return str(path) if path else None

    return fake_which


def _run_factory(outputs: dict[str, str]):
    def fake_run(argv, **_kwargs):
        key = Path(argv[0]).name.lower()
        return 0, outputs.get(key, "")

    return fake_run


def test_missing_dependencies_are_reported(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(deps, "_common_llama_paths", lambda: [])
    monkeypatch.setattr(deps, "_common_ffmpeg_paths", lambda: [])
    manager = deps.DependencyManager(
        _settings(tmp_path),
        which=_which_factory({}),
        run=_run_factory({}),
    )
    snapshot = manager.snapshot()
    assert snapshot[deps.LLAMA].state == "missing"
    assert snapshot[deps.LLAMA].installed is False
    assert snapshot[deps.FFMPEG].state == "missing"
    assert snapshot[deps.FFMPEG].required is True


def test_global_llama_is_detected_with_build_and_compiler(tmp_path: Path) -> None:
    exe = tmp_path / "llama-server.exe"
    exe.write_text("fake", encoding="utf-8")
    output = (
        "version: 1.1.1-dev (build 13171, commit 88405c1af)\n"
        "built with Clang 22.1.8 for Windows x86_64\n"
    )
    manager = deps.DependencyManager(
        _settings(tmp_path),
        which=_which_factory({"llama-server": exe}),
        run=_run_factory({"llama-server.exe": output}),
    )
    info = manager.resolve(deps.LLAMA)
    assert info.state == "ok"
    assert info.source == "path"
    assert info.version == "b13171"
    assert info.extra["build"] == 13171
    assert info.extra["compiler"] == "Clang 22.1.8"


def test_global_path_inside_managed_tree_is_reported_as_managed(
    tmp_path: Path, monkeypatch
) -> None:
    managed_root = tmp_path / "tools" / "llama"
    build = managed_root / "b13171"
    build.mkdir(parents=True)
    exe = build / "llama-server.exe"
    exe.write_text("fake", encoding="utf-8")
    monkeypatch.setattr(paths, "llama_tools_dir", lambda: managed_root)
    manager = deps.DependencyManager(
        _settings(tmp_path),
        which=_which_factory({"llama-server": exe}),
        run=_run_factory(
            {"llama-server.exe": "version: 1.1.1 (build 13171, commit x)\n"}
        ),
    )
    info = manager.resolve(deps.LLAMA)
    assert info.source == "managed"
    assert info.managed is True


def test_explicit_override_does_not_fall_back(tmp_path: Path) -> None:
    global_exe = tmp_path / "llama-server.exe"
    global_exe.write_text("fake", encoding="utf-8")
    missing = tmp_path / "missing" / "llama-server.exe"
    manager = deps.DependencyManager(
        _settings(tmp_path, llamaPath=str(missing)),
        which=_which_factory({"llama-server": global_exe}),
        run=_run_factory({}),
    )
    info = manager.resolve(deps.LLAMA)
    assert info.state == "broken"
    assert info.source == "override"


def test_ffmpeg_requires_ffprobe(tmp_path: Path) -> None:
    exe = tmp_path / "ffmpeg.exe"
    exe.write_text("fake", encoding="utf-8")
    manager = deps.DependencyManager(
        _settings(tmp_path),
        which=_which_factory({"ffmpeg": exe}),
        run=_run_factory(
            {"ffmpeg.exe": "ffmpeg version 8.0.1-full_build Copyright\n"}
        ),
    )
    info = manager.resolve(deps.FFMPEG)
    assert info.state == "broken"
    assert "ffprobe" in info.detail


def test_ffmpeg_and_ffprobe_are_detected(tmp_path: Path) -> None:
    ffmpeg = tmp_path / "ffmpeg.exe"
    ffprobe = tmp_path / "ffprobe.exe"
    ffmpeg.write_text("fake", encoding="utf-8")
    ffprobe.write_text("fake", encoding="utf-8")
    manager = deps.DependencyManager(
        _settings(tmp_path),
        which=_which_factory({"ffmpeg": ffmpeg}),
        run=_run_factory(
            {
                "ffmpeg.exe": (
                    "ffmpeg version 8.0.1-full_build Copyright\n"
                    "configuration: --enable-libx264 --enable-nvenc\n"
                ),
                "ffprobe.exe": "ffprobe version 8.0.1-full_build Copyright\n",
            }
        ),
    )
    info = manager.resolve(deps.FFMPEG)
    assert info.state == "ok"
    assert info.version.startswith("8.0.1")
    assert info.extra["ffprobeVersion"].startswith("8.0.1")
    assert "libx264" in info.extra["features"]
    assert "nvenc" in info.extra["features"]


def test_deep_llama_probe_reads_cuda_devices(tmp_path: Path) -> None:
    exe = tmp_path / "llama-server.exe"
    exe.write_text("fake", encoding="utf-8")

    calls: list[str] = []

    def fake_run(argv, **_kwargs):
        calls.append(argv[1])
        if argv[1] == "--version":
            return 0, "version: 1.1.1 (build 13171, commit x)\n"
        return 0, "Available devices:\n  CUDA0: NVIDIA GeForce RTX 5090 (32579 MiB, 30991 MiB free)\n"

    manager = deps.DependencyManager(
        _settings(tmp_path),
        which=_which_factory({"llama-server": exe}),
        run=fake_run,
    )
    info = manager.resolve(deps.LLAMA, deep=True)
    assert info.state == "ok"
    assert info.extra["devices"] == [
        "CUDA0: NVIDIA GeForce RTX 5090 (32579 MiB, 30991 MiB free)"
    ]
    assert info.extra["backend"] == "CUDA"
    assert calls == ["--version", "--list-devices"]


def test_deep_probe_without_cuda_marks_broken(tmp_path: Path) -> None:
    exe = tmp_path / "llama-server.exe"
    exe.write_text("fake", encoding="utf-8")

    def fake_run(argv, **_kwargs):
        if argv[1] == "--version":
            return 0, "version: 1.1.1 (build 13171, commit x)\n"
        return 0, "Available devices:\n  CPU: ...\n"

    manager = deps.DependencyManager(
        _settings(tmp_path),
        which=_which_factory({"llama-server": exe}),
        run=fake_run,
    )
    info = manager.resolve(deps.LLAMA, deep=True)
    assert info.state == "broken"
    assert "CUDA" in info.detail


def test_tool_path_dirs_prefer_overrides_and_managed(
    tmp_path: Path, monkeypatch
) -> None:
    ffmpeg_bin = tmp_path / "tools" / "ffmpeg" / "bin"
    ffmpeg_bin.mkdir(parents=True)
    (ffmpeg_bin / "ffmpeg.exe").write_text("fake", encoding="utf-8")
    llama_root = tmp_path / "tools" / "llama"
    build = llama_root / "b13171"
    build.mkdir(parents=True)
    (build / "llama-server.exe").write_text("fake", encoding="utf-8")
    monkeypatch.setattr(paths, "ffmpeg_bin_dir", lambda: ffmpeg_bin)
    monkeypatch.setattr(paths, "llama_tools_dir", lambda: llama_root)

    settings = _settings(tmp_path)
    dirs = settings.tool_path_dirs()
    assert ffmpeg_bin in dirs
    assert build in dirs
    env = settings.env_for_engine()
    assert env["PATH"].split(os.pathsep)[0] == str(ffmpeg_bin)


def test_apply_process_path_is_idempotent(tmp_path: Path, monkeypatch) -> None:
    ffmpeg_bin = tmp_path / "tools" / "ffmpeg" / "bin"
    ffmpeg_bin.mkdir(parents=True)
    monkeypatch.setattr(paths, "ffmpeg_bin_dir", lambda: ffmpeg_bin)
    monkeypatch.setattr(paths, "llama_tools_dir", lambda: tmp_path / "missing")
    env = {"PATH": "C:\\Windows"}
    manager = deps.DependencyManager(_settings(tmp_path), env=env)
    manager.apply_process_path()
    manager.apply_process_path()
    parts = env["PATH"].split(os.pathsep)
    assert parts.count(str(ffmpeg_bin)) == 1
    assert parts[-1] == "C:\\Windows"


def test_cache_is_used_until_invalidated(tmp_path: Path) -> None:
    exe = tmp_path / "llama-server.exe"
    exe.write_text("fake", encoding="utf-8")
    calls = {"count": 0}

    def fake_run(argv, **_kwargs):
        calls["count"] += 1
        return 0, "version: 1.1.1 (build 13171, commit x)\n"

    manager = deps.DependencyManager(
        _settings(tmp_path),
        which=_which_factory({"llama-server": exe}),
        run=fake_run,
    )
    manager.resolve(deps.LLAMA)
    manager.resolve(deps.LLAMA)
    assert calls["count"] == 1
    manager.resolve(deps.LLAMA, refresh=True)
    assert calls["count"] == 2

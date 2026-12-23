"""Desktop-client self-update: release parsing, download and apply staging."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from app.updater import (
    AppUpdater,
    UpdateError,
    build_apply_script,
    _setup_asset,
)
from tests.hub_server import FakeHub


def make_release(
    *,
    version: str = "0.8.0",
    url: str = "https://example.test/setup.exe",
    data: bytes = b"setup-payload",
    digest: str | None = None,
    extra_assets: list[dict] | None = None,
) -> dict:
    sha = digest if digest is not None else "sha256:" + hashlib.sha256(data).hexdigest()
    assets = [
        {
            "name": f"TelaDesktop-Setup-{version}.exe",
            "size": len(data),
            "digest": sha,
            "browser_download_url": url,
        }
    ]
    assets.extend(extra_assets or [])
    return {
        "tag_name": f"v{version}",
        "name": f"Tela Desktop {version}",
        "body": "release notes",
        "published_at": "2026-12-15T00:00:00Z",
        "html_url": "https://github.com/mailzwj/TelaDesktop/releases/tag/v0.8.0",
        "prerelease": False,
        "draft": False,
        "assets": assets,
    }


def make_updater(tmp_path: Path, **kwargs) -> AppUpdater:
    return AppUpdater(
        current_version=kwargs.pop("current_version", "0.7.1"),
        download_dir=tmp_path / "updates",
        installable_provider=kwargs.pop("installable_provider", lambda: (True, "")),
        **kwargs,
    )


def test_setup_asset_prefers_exact_version_and_ignores_zips() -> None:
    release = make_release(
        version="0.8.0",
        extra_assets=[
            {"name": "TelaDesktop-0.8.0-portable.zip", "size": 1, "digest": ""},
            {
                "name": "TelaDesktop-Setup-0.7.9.exe",
                "size": 1,
                "digest": "sha256:" + "a" * 64,
                "browser_download_url": "https://example.test/old.exe",
            },
        ],
    )
    asset = _setup_asset(release, "0.8.0")
    assert asset is not None
    assert asset["name"] == "TelaDesktop-Setup-0.8.0.exe"
    assert len(asset["sha256"]) == 64


def test_release_public_marks_newer_and_exposes_installability(tmp_path: Path) -> None:
    updater = make_updater(tmp_path)
    public = updater.release_public(make_release())
    assert public["latest"] == "0.8.0"
    assert public["updateAvailable"] is True
    assert public["installable"] is True
    assert public["asset"]["name"].endswith("0.8.0.exe")
    assert public["notes"] == "release notes"


def test_release_public_does_not_offer_same_or_prerelease(tmp_path: Path) -> None:
    updater = make_updater(tmp_path, current_version="0.8.0")
    assert updater.release_public(make_release())["updateAvailable"] is False

    prerelease = make_release()
    prerelease["prerelease"] = True
    updater = make_updater(tmp_path)
    assert updater.release_public(prerelease)["updateAvailable"] is False


def test_check_is_cached_and_force_refetches(tmp_path: Path) -> None:
    updater = make_updater(tmp_path)
    calls = {"n": 0}

    def fetch():
        calls["n"] += 1
        return make_release()

    updater._fetch_release = fetch  # type: ignore[method-assign]
    first = updater.check()
    second = updater.check()
    assert first["cached"] is False
    assert second["cached"] is True
    assert calls["n"] == 1
    updater.check(force=True)
    assert calls["n"] == 2


def test_download_verifies_digest_and_reports_progress(tmp_path: Path) -> None:
    payload = b"x" * 4096
    with FakeHub() as hub:
        digest = hashlib.sha256(payload).hexdigest()
        hub.add("/TelaDesktop-Setup-0.8.0.exe", payload)
        updater = make_updater(tmp_path)
        release = make_release(
            url=hub.endpoint + "/TelaDesktop-Setup-0.8.0.exe",
            data=payload,
            digest="sha256:" + digest,
        )
        updater._fetch_release = lambda: release  # type: ignore[method-assign]
        check = updater.check()
        progress: list[tuple[str, float | None]] = []
        result = updater.download(check, emit=lambda phase, _m, pct, _e: progress.append((phase, pct)))
        target = Path(result["path"])
        assert target.is_file()
        assert target.read_bytes() == payload
        assert result["verified"] == "sha256"
        assert progress and progress[-1][0] in {"download", "verify"}
        # A second call reuses the verified file instead of downloading again.
        before = len(hub.requests)
        cached = updater.download(check)
        assert cached["cached"] is True
        assert len(hub.requests) == before


def test_download_rejects_hash_mismatch_and_removes_partial(tmp_path: Path) -> None:
    with FakeHub() as hub:
        hub.add("/bad.exe", b"actual-payload")
        updater = make_updater(tmp_path)
        release = make_release(url=hub.endpoint + "/bad.exe", data=b"different")
        updater._fetch_release = lambda: release  # type: ignore[method-assign]
        check = updater.check()
        with pytest.raises(UpdateError) as caught:
            updater.download(check)
        assert caught.value.code == "UPDATE_HASH_MISMATCH"
        assert not (tmp_path / "updates" / "0.8.0" / "TelaDesktop-Setup-0.8.0.exe").exists()


def test_download_requires_an_asset(tmp_path: Path) -> None:
    updater = make_updater(tmp_path)
    release = make_release()
    release["assets"] = [{"name": "notes.txt", "size": 1, "digest": "", "browser_download_url": ""}]
    updater._fetch_release = lambda: release  # type: ignore[method-assign]
    check = updater.check()
    with pytest.raises(UpdateError) as caught:
        updater.download(check)
    assert caught.value.code == "UPDATE_ASSET_MISSING"


def test_download_rejects_when_up_to_date(tmp_path: Path) -> None:
    updater = make_updater(tmp_path, current_version="0.8.0")
    updater._fetch_release = lambda: make_release()  # type: ignore[method-assign]
    with pytest.raises(UpdateError) as caught:
        updater.download(updater.check())
    assert caught.value.code == "UPDATE_NOT_AVAILABLE"


def test_apply_script_quotes_paths_and_waits_for_pid() -> None:
    script = build_apply_script(
        setup=Path(r"C:\Users\O'Brien\TelaDesktop-Setup-0.8.0.exe"),
        exe=Path(r"C:\Program Files\Tela\TelaDesktop.exe"),
        pid=4321,
        log_path=Path(r"C:\Users\O'Brien\apply.log"),
    )
    assert "$appPid = 4321" in script
    assert "O''Brien" in script
    assert "Start-Process -FilePath $setup -ArgumentList '/S' -Wait" in script
    assert "Start-Process -FilePath $exe" in script


def test_prepare_apply_writes_utf8_bom_helper(tmp_path: Path) -> None:
    updater = make_updater(tmp_path)
    setup = tmp_path / "updates" / "0.8.0" / "TelaDesktop-Setup-0.8.0.exe"
    setup.parent.mkdir(parents=True)
    setup.write_bytes(b"setup")
    exe = tmp_path / "TelaDesktop.exe"
    exe.write_bytes(b"exe")
    prepared = updater.prepare_apply(setup_path=setup, exe_path=exe, pid=99)
    script = Path(prepared["script"])
    raw = script.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    assert "TelaDesktop-Setup-0.8.0.exe" in text
    assert "TelaDesktop.exe" in text


def test_prepare_apply_requires_the_installer(tmp_path: Path) -> None:
    updater = make_updater(tmp_path)
    with pytest.raises(UpdateError) as caught:
        updater.prepare_apply(setup_path=tmp_path / "missing.exe")
    assert caught.value.code == "UPDATE_NOT_READY"


def test_launch_apply_uses_powershell_without_a_shell(tmp_path: Path) -> None:
    updater = make_updater(tmp_path)
    script = tmp_path / "apply-update.ps1"
    script.write_text("Write-Output hi", encoding="utf-8")
    captured: dict[str, object] = {}

    def spawn(argv, *, flags, cwd):
        captured.update(argv=argv, flags=flags, cwd=cwd)

    updater._spawn = spawn  # type: ignore[method-assign]
    updater.launch_apply(script)
    argv = captured["argv"]
    assert isinstance(argv, list)
    assert argv[0] == "powershell.exe"
    assert argv[-1] == str(script)
    assert "-File" in argv
    assert int(captured["flags"]) & 0x00000008  # detached process


def test_installable_gate_requires_frozen_build_and_registered_dir(tmp_path: Path, monkeypatch) -> None:
    from app import updater as updater_module

    updater = AppUpdater(current_version="0.7.1", download_dir=tmp_path / "updates")

    monkeypatch.setattr(updater_module.paths, "is_frozen", lambda: False)
    ok, reason = updater.installable()
    assert ok is False
    assert "源码" in reason

    monkeypatch.setattr(updater_module.paths, "is_frozen", lambda: True)
    monkeypatch.setattr(updater_module, "_registered_install_dir", lambda: "")
    ok, reason = updater.installable()
    assert ok is False
    assert "免安装" in reason

    install_dir = tmp_path / "install"
    install_dir.mkdir()
    (install_dir / "TelaDesktop.exe").write_bytes(b"exe")
    monkeypatch.setattr(updater_module, "_registered_install_dir", lambda: str(install_dir))
    monkeypatch.setattr(updater_module.paths, "install_root", lambda: install_dir)
    ok, reason = updater.installable()
    assert ok is True, reason

    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setattr(updater_module, "_registered_install_dir", lambda: str(other))
    ok, reason = updater.installable()
    assert ok is False
    assert "不一致" in reason

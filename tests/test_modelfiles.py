from __future__ import annotations

import json
import shutil
import struct
from pathlib import Path

import pytest

from app import recycle
from app.modelfiles import (
    ModelFileError,
    cache_stats,
    clean_cache,
    delete_model,
    import_models,
    move_model,
)
from app.recycle import RecycleError


def _write_safetensors(path: Path, header: dict | None = None) -> Path:
    """Minimal valid safetensors: 8-byte LE header length + JSON + padding."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps({"__metadata__": {}} if header is None else header).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0\0")
    return path


def _write_bytes(path: Path, payload: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def _temp_names(folder: Path) -> list[str]:
    return [item.name for item in folder.iterdir() if item.name.endswith(".tmp")]


# -- import -------------------------------------------------------------


def test_import_copies_valid_safetensors_into_role_dir(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    source = _write_safetensors(tmp_path / "incoming" / "h3.safetensors")
    result = import_models([primary], "diffusion", [str(source)])

    assert result["role"] == "diffusion"
    assert result["dir"] == str(primary / "diffusion_models")
    assert result["count"] == 1
    assert set(result) == {"role", "dir", "imported", "count"}
    item = result["imported"][0]
    assert set(item) == {"name", "path", "sizeBytes"}
    assert item["name"] == "h3.safetensors"
    assert Path(item["path"]).is_file()
    assert item["sizeBytes"] == source.stat().st_size
    # Copy, not move: the source stays put.
    assert source.is_file()
    # The temp file that made the copy atomic is gone.
    assert _temp_names(primary / "diffusion_models") == []


@pytest.mark.parametrize(
    "payload",
    [
        b"<html>404 not found</html>",
        struct.pack("<Q", 0),
        struct.pack("<Q", 70 * 1024 * 1024) + b"{}",
        struct.pack("<Q", 4) + b"nope",
        struct.pack("<Q", 100) + b"{}",
        struct.pack("<Q", 2) + b"[]",
    ],
    ids=["html", "zero-length", "too-large", "bad-json", "truncated", "not-object"],
)
def test_import_rejects_invalid_safetensors_header(tmp_path: Path, payload: bytes) -> None:
    primary = tmp_path / "primary"
    source = _write_bytes(tmp_path / "incoming" / "broken.safetensors", payload)
    with pytest.raises(ModelFileError) as info:
        import_models([primary], "vae", [str(source)])

    assert info.value.code == "MODEL_FILE_INVALID"
    assert not (primary / "vae" / "broken.safetensors").exists()


def test_import_conflict_does_not_overwrite(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    existing = _write_bytes(primary / "diffusion_models" / "h3.safetensors", b"original")
    source = _write_safetensors(tmp_path / "incoming" / "h3.safetensors")

    with pytest.raises(ModelFileError) as info:
        import_models([primary], "diffusion", [str(source)])

    assert info.value.code == "MODEL_EXISTS"
    assert "h3.safetensors" in info.value.message
    assert existing.read_bytes() == b"original"


def test_import_rejects_duplicate_names_in_one_batch(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    first = _write_safetensors(tmp_path / "a" / "same.safetensors")
    second = _write_safetensors(tmp_path / "b" / "same.safetensors")

    with pytest.raises(ModelFileError) as info:
        import_models([primary], "lora", [str(first), str(second)])

    assert info.value.code == "MODEL_EXISTS"
    assert not (primary / "loras" / "same.safetensors").exists()


def test_import_expands_directory_and_skips_unrelated_files(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    drop = tmp_path / "drop"
    _write_safetensors(drop / "a.safetensors")
    _write_safetensors(drop / "nested" / "b.safetensors")
    _write_bytes(drop / "README.md", b"not a model")
    _write_bytes(drop / "notes.txt", b"still not a model")

    result = import_models([primary], "lora", [str(drop)])

    names = sorted(item["name"] for item in result["imported"])
    assert names == ["a.safetensors", "b.safetensors"]
    assert not (primary / "loras" / "README.md").exists()
    assert not (primary / "loras" / "notes.txt").exists()


def test_import_rejects_non_model_single_source(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    source = _write_bytes(tmp_path / "notes.txt", b"text")
    with pytest.raises(ModelFileError) as info:
        import_models([primary], "vae", [str(source)])
    assert info.value.code == "MODEL_FILE_UNSUPPORTED"


def test_import_rejects_unknown_role(tmp_path: Path) -> None:
    source = _write_safetensors(tmp_path / "incoming" / "h3.safetensors")
    with pytest.raises(ModelFileError) as info:
        import_models([tmp_path / "primary"], "nope", [str(source)])
    assert info.value.code == "MODEL_ROLE_INVALID"


def test_import_only_writes_the_primary_root(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    borrowed = tmp_path / "borrowed"
    source = _write_safetensors(tmp_path / "incoming" / "v.safetensors")

    result = import_models([primary, borrowed], "vae", [str(source)])

    imported = Path(result["imported"][0]["path"])
    assert imported.parent == primary / "vae"
    assert "borrowed" not in str(imported)
    assert not (borrowed / "vae").exists()


# -- delete -------------------------------------------------------------


def test_delete_uses_injected_recycler(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    target = _write_safetensors(primary / "vae" / "v.safetensors")
    calls: list[Path] = []

    result = delete_model([primary], str(target), recycler=lambda p: calls.append(p))

    assert calls == [target]
    assert str(calls[0]) == str(target)
    assert result == {
        "path": str(target),
        "name": "v.safetensors",
        "sizeBytes": target.stat().st_size,
        "recycle": True,
    }


def test_delete_refuses_secondary_root_path(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    primary.mkdir()
    borrowed = tmp_path / "borrowed"
    target = _write_safetensors(borrowed / "vae" / "v.safetensors")
    calls: list[Path] = []

    with pytest.raises(ModelFileError) as info:
        delete_model([primary, borrowed], str(target), recycler=lambda p: calls.append(p))

    assert info.value.code == "MODEL_READ_ONLY"
    assert calls == []
    assert target.is_file()


def test_delete_refuses_non_model_suffix(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    target = _write_bytes(primary / "vae" / "notes.txt", b"text")
    calls: list[Path] = []

    with pytest.raises(ModelFileError) as info:
        delete_model([primary], str(target), recycler=lambda p: calls.append(p))

    assert info.value.code == "MODEL_FILE_UNSUPPORTED"
    assert calls == []
    assert target.is_file()


def test_delete_refuses_missing_and_outside_primary_files(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    primary.mkdir()
    with pytest.raises(ModelFileError) as info:
        delete_model([primary], str(primary / "vae" / "missing.safetensors"))
    assert info.value.code == "MODEL_FILE_NOT_FOUND"

    outside = _write_safetensors(tmp_path / "elsewhere" / "x.safetensors")
    with pytest.raises(ModelFileError) as info:
        delete_model([primary], str(outside))
    assert info.value.code == "MODEL_FILE_NOT_FOUND"


# -- move ---------------------------------------------------------------


def test_move_model_into_another_role(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    source = _write_safetensors(primary / "diffusion_models" / "dit.safetensors")

    result = move_model([primary], str(source), "vae")

    dest = primary / "vae" / "dit.safetensors"
    assert result == {
        "from": str(source),
        "to": str(dest),
        "name": "dit.safetensors",
        "role": "vae",
    }
    assert dest.is_file()
    assert not source.exists()


def test_move_model_refuses_conflict_and_same_path(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    source = _write_safetensors(primary / "diffusion_models" / "dit.safetensors")
    existing = _write_bytes(primary / "vae" / "dit.safetensors", b"old")

    with pytest.raises(ModelFileError) as info:
        move_model([primary], str(source), "vae")
    assert info.value.code == "MODEL_EXISTS"
    assert existing.read_bytes() == b"old"
    assert source.is_file()

    with pytest.raises(ModelFileError) as info:
        move_model([primary], str(source), "diffusion")
    assert info.value.code == "MODEL_SAME_PATH"


def test_move_model_refuses_unknown_role(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    source = _write_safetensors(primary / "vae" / "v.safetensors")
    with pytest.raises(ModelFileError) as info:
        move_model([primary], str(source), "nope")
    assert info.value.code == "MODEL_ROLE_INVALID"
    assert source.is_file()


# -- cache --------------------------------------------------------------


def test_cache_stats_counts_nested_files(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    (cache / "nested").mkdir(parents=True)
    (cache / "a.bin").write_bytes(b"x" * 10)
    (cache / "nested" / "b.bin").write_bytes(b"y" * 5)

    stats = cache_stats(cache)
    assert stats["exists"] is True
    assert stats["files"] == 2
    assert stats["bytes"] == 15
    assert stats["modifiedAt"].endswith("Z")
    assert len(stats["modifiedAt"]) == len("2026-01-01T00:00:00Z")

    missing = cache_stats(tmp_path / "missing")
    assert missing == {
        "path": str(tmp_path / "missing"),
        "exists": False,
        "files": 0,
        "bytes": 0,
        "modifiedAt": "",
    }


def test_clean_cache_refuses_when_protected_dir_is_inside(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    protected = cache / "data"
    (protected).mkdir(parents=True)
    (protected / "settings.json").write_text("{}", encoding="utf-8")
    calls: list[Path] = []

    with pytest.raises(ModelFileError) as info:
        clean_cache(cache, protected=[protected], recycler=lambda p: calls.append(p))

    assert info.value.code == "CACHE_UNSAFE"
    assert str(protected) in info.value.detail
    assert calls == []
    assert (protected / "settings.json").is_file()


def test_clean_cache_refuses_drive_root(tmp_path: Path) -> None:
    if not tmp_path.drive:
        pytest.skip("no drive letter on this platform")
    driveroot = Path(tmp_path.drive + "\\")
    calls: list[Path] = []

    with pytest.raises(ModelFileError) as info:
        clean_cache(driveroot, recycler=lambda p: calls.append(p))

    assert info.value.code == "CACHE_UNSAFE"
    assert calls == []


def test_clean_cache_refuses_missing_path(tmp_path: Path) -> None:
    with pytest.raises(ModelFileError) as info:
        clean_cache(tmp_path / "missing")
    assert info.value.code == "CACHE_NOT_FOUND"


def test_clean_cache_recycles_whole_dir_and_recreates_it(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    (cache / "nested").mkdir(parents=True)
    (cache / "a.bin").write_bytes(b"x" * 10)
    (cache / "nested" / "b.bin").write_bytes(b"y" * 5)
    calls: list[Path] = []

    def fake_recycler(path: Path) -> None:
        calls.append(path)
        shutil.rmtree(path)

    result = clean_cache(cache, recycler=fake_recycler)

    assert calls == [cache]
    assert result == {
        "path": str(cache),
        "files": 2,
        "bytes": 15,
        "freedBytes": 15,
    }
    assert cache.is_dir()
    assert list(cache.iterdir()) == []
    assert cache_stats(cache)["files"] == 0


# -- recycle helper -----------------------------------------------------


def test_recycle_helper_success_and_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "thing.bin"
    target.write_bytes(b"x")

    monkeypatch.setattr(recycle, "_shell_delete", lambda path: 0)
    recycle.move_to_recycle_bin(target)  # result 0 -> success, no exception

    monkeypatch.setattr(recycle, "_shell_delete", lambda path: 87)
    with pytest.raises(RecycleError) as info:
        recycle.move_to_recycle_bin(target)

    assert info.value.code == "RECYCLE_FAILED"
    assert info.value.detail == "87"
    assert info.value.message == "无法移入回收站"


def test_recycle_error_exposes_code_message_detail() -> None:
    err = RecycleError("失败", code="RECYCLE_FAILED", detail="21")
    assert err.code == "RECYCLE_FAILED"
    assert err.message == "失败"
    assert err.detail == "21"
    assert str(err) == "失败"

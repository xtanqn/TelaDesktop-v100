from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from app import refmods


def _write_refmod(path: Path, **meta) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "name": meta.pop("name", path.stem),
        "kind": "image",
        "source": "image",
        "concept_type": "character",
        "description": "a hero",
        "latent_h": 32,
        "latent_w": 32,
        "latent_t": 1,
        "_format_version": 4,
        "refmod_config": json.dumps({"retention": 0.8}),
        **meta,
    }
    header = {
        "__metadata__": {"refmod_meta": json.dumps(payload)},
        "latent": {"dtype": "F32", "shape": [1, 24, 1, 32, 32], "data_offsets": [0, 0]},
    }
    blob = json.dumps(header).encode("utf-8")
    path.write_bytes(struct.pack("<Q", len(blob)) + blob)
    return path


def test_target_path_resolves_under_refmods_and_rejects_bad_names(tmp_path: Path) -> None:
    root = tmp_path / "models"
    assert refmods.target_path(root, "hero") == root / "refmods" / "hero.safetensors"
    assert refmods.target_path(root, "hero.safetensors") == root / "refmods" / "hero.safetensors"
    # Path separators / reserved devices never become a target.
    assert refmods.target_path(root, "../evil") is None
    assert refmods.target_path(root, "con") is None
    assert refmods.target_path(root, "hero.mp4") is None
    assert refmods.target_path(None, "hero") is None


def test_scan_reads_engine_metadata_and_sorts_newest_first(tmp_path: Path) -> None:
    root = tmp_path / "models"
    old = _write_refmod(root / "refmods" / "old.safetensors", name="old", concept_type="object")
    new = _write_refmod(root / "refmods" / "new.safetensors", name="new", description="newer")
    import os

    os.utime(old, (1_700_000_000, 1_700_000_000))
    os.utime(new, (1_800_000_000, 1_800_000_000))

    items = refmods.scan_refmods(root)
    assert [item["id"] for item in items] == ["new", "old"]
    assert items[0]["concept"] == "character"
    assert items[0]["description"] == "newer"
    assert items[0]["dtype"] == "f32"
    assert items[0]["retention"] == 0.8
    assert items[0]["readable"] is True


def test_scan_skips_non_safetensors_and_broken_headers(tmp_path: Path) -> None:
    root = tmp_path / "models"
    directory = root / "refmods"
    directory.mkdir(parents=True)
    (directory / "notes.txt").write_text("x", encoding="utf-8")
    (directory / "broken.safetensors").write_bytes(b"not a header")
    _write_refmod(directory / "ok.safetensors")
    items = refmods.scan_refmods(root)
    assert [item["id"] for item in items] == ["ok"]


def test_find_and_rename(tmp_path: Path) -> None:
    root = tmp_path / "models"
    _write_refmod(root / "refmods" / "hero.safetensors")
    assert refmods.find_refmod(root, "hero")["name"] == "hero"
    assert refmods.find_refmod(root, "hero.safetensors")["name"] == "hero"

    renamed = refmods.rename_refmod(root, "hero", "lead")
    assert renamed["id"] == "lead"
    assert not (root / "refmods" / "hero.safetensors").exists()
    assert (root / "refmods" / "lead.safetensors").is_file()

    with pytest.raises(refmods.RefModError) as excinfo:
        refmods.rename_refmod(root, "lead", "../evil")
    assert excinfo.value.code == "REFMOD_NAME_INVALID"


def test_find_refmod_cannot_escape_the_refmods_directory(tmp_path: Path) -> None:
    root = tmp_path / "models"
    root.mkdir()
    outside = _write_refmod(tmp_path / "outside.safetensors")
    assert outside.is_file()
    for probe in ("../outside", "..\\outside", "C:/outside", "con"):
        with pytest.raises(refmods.RefModError):
            refmods.find_refmod(root, probe)


def test_rename_refuses_to_overwrite(tmp_path: Path) -> None:
    root = tmp_path / "models"
    _write_refmod(root / "refmods" / "a.safetensors")
    _write_refmod(root / "refmods" / "b.safetensors")
    with pytest.raises(refmods.RefModError) as excinfo:
        refmods.rename_refmod(root, "a", "b")
    assert excinfo.value.code == "REFMOD_EXISTS"


def test_delete_goes_through_the_recycler(tmp_path: Path) -> None:
    root = tmp_path / "models"
    target = _write_refmod(root / "refmods" / "hero.safetensors")
    moved: list[Path] = []

    def recycle(path: Path) -> None:
        moved.append(path)
        path.unlink()

    result = refmods.delete_refmod([root], root, "hero", recycler=recycle)
    assert moved == [target]
    assert result["recycle"] is True

    with pytest.raises(refmods.RefModError) as excinfo:
        refmods.find_refmod(root, "hero")
    assert excinfo.value.code == "REFMOD_NOT_FOUND"


def test_estimate_scales_with_frames_and_dtype(tmp_path: Path) -> None:
    small = refmods.estimate("hero", dtype="f32", frames=1)
    bigger = refmods.estimate("hero", dtype="f32", frames=10)
    half = refmods.estimate("hero", dtype="f16", frames=10)
    assert small["sizeBytes"] < bigger["sizeBytes"]
    assert half["sizeBytes"] < bigger["sizeBytes"]
    assert half["target"] == "hero.safetensors"
    assert small["seconds"] < bigger["seconds"]

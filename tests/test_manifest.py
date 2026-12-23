"""Tests for the bundled model manifest (parse, validate, URL, packs)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import paths
from app.manifest import (
    ManifestError,
    download_url,
    load_manifest,
    models_for_pack,
    normalize_endpoint,
    parse_manifest,
    recommend_pack,
)


def _sample() -> dict:
    return {
        "schema": 1,
        "defaults": {"revision": "main"},
        "packs": {
            "minimal": {"label": "极简包", "modelIds": ["dit-a"]},
            "standard": {"label": "标准包", "modelIds": ["dit-a", "text-b"]},
            "nvfp4": {
                "label": "NVFP4",
                "requiresArch": ["sm_120"],
                "modelIds": ["dit-nv"],
            },
        },
        "models": [
            {
                "id": "dit-a",
                "role": "diffusion",
                "repo": "owner/repo",
                "file": "dit/minimax-h3-ref2va-int4.safetensors",
                "target": "diffusion_models",
                "sizeBytes": 12,
            },
            {
                "id": "text-b",
                "role": "text_encoder",
                "repo": "owner/repo",
                "file": "text_encoders/qwen.safetensors",
                "target": "text_encoders",
                "sizeBytes": 34,
            },
            {
                "id": "dit-nv",
                "role": "diffusion",
                "repo": "owner/nv",
                "file": "dit/nv.safetensors",
                "target": "diffusion_models",
                "sizeBytes": 56,
                "arch": ["sm_120"],
                "optional": True,
            },
        ],
    }


def test_bundled_manifest_parses() -> None:
    data = load_manifest(paths.models_manifest_path())
    assert data["schema"] == 1
    ids = {item["id"] for item in data["models"]}
    # The three roles a render actually needs:
    assert {"dit-ref2va-int4", "text-qwen3vl-32b-int4", "vae-video-int8-convrot"} <= ids
    # Every pack references real models.
    for pack in data["packs"].values():
        assert set(pack["modelIds"]) <= ids


def test_bundled_manifest_targets_are_role_dirs() -> None:
    data = load_manifest(paths.models_manifest_path())
    allowed = {
        "diffusion_models",
        "text_encoders",
        "vae",
        # TAEH3 lives in the engine's own preview directory; it is optional and
        # deliberately not part of the renderable VAE role.
        "vae_approx",
        "loras",
        "refmods",
    }
    for item in data["models"]:
        assert item["target"] in allowed, item
        assert "/" not in item["fileName"]


def test_parse_derives_file_name() -> None:
    data = parse_manifest(_sample())
    entry = data["models"][0]
    assert entry["fileName"] == "minimax-h3-ref2va-int4.safetensors"
    assert entry["revision"] == "main"


def test_parse_rejects_bad_role() -> None:
    raw = _sample()
    raw["models"][0]["role"] = "weights"
    with pytest.raises(ManifestError):
        parse_manifest(raw)


def test_parse_rejects_path_traversal() -> None:
    raw = _sample()
    raw["models"][0]["file"] = "../evil.safetensors"
    with pytest.raises(ManifestError):
        parse_manifest(raw)
    raw = _sample()
    raw["models"][0]["target"] = "vae/.."
    with pytest.raises(ManifestError):
        parse_manifest(raw)


def test_parse_rejects_unknown_pack_member() -> None:
    raw = _sample()
    raw["packs"]["minimal"]["modelIds"] = ["nope"]
    with pytest.raises(ManifestError):
        parse_manifest(raw)


def test_parse_rejects_bad_sha() -> None:
    raw = _sample()
    raw["models"][0]["sha256"] = "deadbeef"
    with pytest.raises(ManifestError):
        parse_manifest(raw)


def test_parse_rejects_unknown_schema() -> None:
    raw = _sample()
    raw["schema"] = 99
    with pytest.raises(ManifestError):
        parse_manifest(raw)


def test_download_url_official_and_mirror() -> None:
    url = download_url("owner/repo", "dit/x.safetensors")
    assert url == "https://huggingface.co/owner/repo/resolve/main/dit/x.safetensors?download=true"
    mirror = download_url("owner/repo", "dit/x.safetensors", "rev2", "https://hf-mirror.com/")
    assert mirror == "https://hf-mirror.com/owner/repo/resolve/rev2/dit/x.safetensors?download=true"


def test_normalize_endpoint() -> None:
    assert normalize_endpoint("") == "https://huggingface.co"
    assert normalize_endpoint("https://hf-mirror.com/") == "https://hf-mirror.com"
    with pytest.raises(ManifestError):
        normalize_endpoint("hf-mirror.com")


def test_recommend_pack_thresholds() -> None:
    data = parse_manifest(_sample())
    # Big Blackwell card → native FP4 pack.
    assert recommend_pack(data, vram_total_mb=48000, arch="sm_120") == "nvfp4"
    # A 48 GB non-Blackwell card cannot run FP4.
    assert recommend_pack(data, vram_total_mb=48000, arch="sm_89") == "standard"
    assert recommend_pack(data, vram_total_mb=24000, arch="sm_120") == "standard"
    assert recommend_pack(data, vram_total_mb=8000, arch="sm_86") == "minimal"
    # Unknown VRAM falls back to minimal rather than promising too much.
    assert recommend_pack(data, vram_total_mb=None, arch="") == "minimal"


def test_models_for_pack_keeps_manifest_order() -> None:
    data = parse_manifest(_sample())
    assert [item["id"] for item in models_for_pack(data, "standard")] == ["dit-a", "text-b"]
    assert models_for_pack(data, "nope") == []


def test_load_manifest_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ManifestError):
        load_manifest(tmp_path / "nope.json")


def test_load_manifest_broken_json(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ManifestError):
        load_manifest(path)


def test_manifest_reads_with_bom(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(_sample()), encoding="utf-8-sig")
    assert load_manifest(path)["models"][0]["id"] == "dit-a"

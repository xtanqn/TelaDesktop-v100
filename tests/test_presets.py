from __future__ import annotations

from pathlib import Path

import pytest

from app.presets import BUILTIN_EXAMPLES, PresetError, PresetStore, builtin_presets


def test_builtin_examples_are_valid_modes() -> None:
    from app.spec import MODE_IDS, prepare_spec

    for preset in builtin_presets():
        assert preset["mode"] in MODE_IDS
        assert preset["builtin"] is True
        # A built-in must survive prepare_spec with its mode intact: if a mode id
        # is renamed later, loading the example would silently change mode.
        assert prepare_spec(preset["spec"])[0]["mode"] == preset["mode"]


def test_builtin_examples_reference_no_media() -> None:
    for preset in builtin_presets():
        spec = preset["spec"]
        assert spec["refs"] == []
        assert spec["firstFrame"] == ""
        assert spec["lastFrame"] == ""


def test_builtin_example_ids_are_stable() -> None:
    assert {preset["id"] for preset in BUILTIN_EXAMPLES} == {
        "example:t2v",
        "example:i2v",
        "example:fl2va",
        "example:long-video",
        "example:image",
        "example:v100-fp8",
        "example:v100-int8",
        "example:v100-int8-native",
    }


def test_save_and_list_user_preset(tmp_path: Path) -> None:
    store = PresetStore(tmp_path / "presets")
    store.save("my-look", {"mode": "t2v"}, title="我的配方")
    listed = store.list()
    mine = [item for item in listed if not item["builtin"]]
    assert [item["id"] for item in mine] == ["my-look"]
    assert mine[0]["title"] == "我的配方"


def test_list_puts_builtins_first(tmp_path: Path) -> None:
    store = PresetStore(tmp_path / "presets")
    store.save("aaa", {"mode": "t2v"}, title="a")
    assert store.list()[0]["builtin"] is True


@pytest.mark.parametrize("bad", ["../evil", "A-upper", "", "x" * 100])
def test_save_rejects_bad_id(tmp_path: Path, bad: str) -> None:
    store = PresetStore(tmp_path / "presets")
    with pytest.raises(PresetError):
        store.save(bad, {"mode": "t2v"})


def test_builtin_id_is_read_only(tmp_path: Path) -> None:
    store = PresetStore(tmp_path / "presets")
    with pytest.raises(PresetError) as excinfo:
        store.save("example:t2v", {"mode": "t2v"})
    assert excinfo.value.code == "PRESET_BUILTIN_READONLY"
    with pytest.raises(PresetError):
        store.delete("example:t2v")
    assert store.get("example:t2v")["mode"] == "t2v"


def test_get_and_delete_round_trip(tmp_path: Path) -> None:
    store = PresetStore(tmp_path / "presets")
    store.save("a", {"mode": "t2v", "output": {"seed": 3}}, title="a")
    assert store.get("a")["spec"]["output"]["seed"] == 3
    store.delete("a")
    with pytest.raises(PresetError) as excinfo:
        store.get("a")
    assert excinfo.value.code == "PRESET_NOT_FOUND"


def test_save_rejects_non_dict_spec(tmp_path: Path) -> None:
    store = PresetStore(tmp_path / "presets")
    with pytest.raises(PresetError):
        store.save("a", ["not", "a", "spec"])


def test_corrupt_preset_file_is_skipped(tmp_path: Path) -> None:
    root = tmp_path / "presets"
    root.mkdir()
    (root / "broken.json").write_text("{not json", encoding="utf-8")
    store = PresetStore(root)
    assert all(preset["id"] != "broken" for preset in store.list())


def test_save_updates_title_but_keeps_created_at(tmp_path: Path) -> None:
    store = PresetStore(tmp_path / "presets")
    first = store.save("a", {"mode": "t2v"}, title="one")
    second = store.save("a", {"mode": "i2v"}, title="two")
    assert second["title"] == "two"
    assert second["spec"]["mode"] == "i2v"
    assert second["createdAt"] == first["createdAt"]


def test_v100_builtin_presets_carry_full_panel_template() -> None:
    """Choosing a V100 preset must visibly drive sampling/quant/VRAM and disable Spark."""
    by_id = {p["id"]: p for p in builtin_presets()}
    fp8 = by_id["example:v100-fp8"]["spec"]
    int8 = by_id["example:v100-int8"]["spec"]
    for spec, vae_dec in ((fp8, "fp16"), (int8, "fp16")):
        assert spec["sampling"]["sampler"] == "euler"
        assert spec["sampling"]["steps"] == 4
        assert spec["sampling"]["cfg"] == 1.0
        assert spec["sampling"]["shift"] == "12/3"
        assert spec["quant"] == {
            "dit": "bf16",
            "text": "w4a8",
            "attn-dense": "sol",
            "vae-video-dec": vae_dec,
        }
        assert spec["memory"]["vramBudget"] == "16gb"
        assert spec["accel"]["spark"] is False

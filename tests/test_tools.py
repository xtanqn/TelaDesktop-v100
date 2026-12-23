from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from app.command import stored_storyboard_path
from app.spec import MAX_STORYBOARD_SHOTS
from app.tools import MAX_STORYBOARD_BYTES, StoryboardError, StoryboardStore


def _store(tmp_path: Path) -> StoryboardStore:
    return StoryboardStore(tmp_path / "storyboards")


def _shots(*prompts: str) -> list[dict]:
    return [{"prompt": text} for text in prompts]


def test_save_list_load_delete_round_trip(tmp_path: Path) -> None:
    store = _store(tmp_path)
    saved = store.save(None, "第一块板", _shots("a", "b"), {"model": {"checkpoint": "x.safetensors"}})
    assert saved["id"].startswith("sb-")
    assert saved["shotCount"] == 2
    listed = store.list()
    assert [item["id"] for item in listed] == [saved["id"]]
    loaded = store.load(saved["id"])
    assert loaded["shots"] == _shots("a", "b")
    assert loaded["spec"]["mode"] == "storyboard"
    assert store.delete(saved["id"]) is True
    with pytest.raises(StoryboardError) as excinfo:
        store.load(saved["id"])
    assert excinfo.value.code == "STORYBOARD_NOT_FOUND"


def test_save_keeps_created_at_and_updates_title(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = store.save(None, "one", _shots("a"), {})
    second = store.save(first["id"], "two", _shots("a", "b"), {})
    assert second["createdAt"] == first["createdAt"]
    assert second["title"] == "two"
    assert second["shotCount"] == 2


@pytest.mark.parametrize("bad", ["../evil", "Upper", "", "x" * 80])
def test_rejects_bad_id(tmp_path: Path, bad: str) -> None:
    store = _store(tmp_path)
    with pytest.raises(StoryboardError) as excinfo:
        store.load(bad)
    assert excinfo.value.code == "STORYBOARD_ID_INVALID"


@pytest.mark.parametrize("reserved", ["com5", "lpt9", "com1", "nul"])
def test_rejects_windows_reserved_device_names(tmp_path: Path, reserved: str) -> None:
    """Windows reserves COM1-COM9 / LPT1-LPT9 for any extension, not only 1-4."""
    store = _store(tmp_path)
    with pytest.raises(StoryboardError) as excinfo:
        store.save(reserved, "t", _shots("a"), {})
    assert excinfo.value.code == "STORYBOARD_ID_INVALID"
    assert store.list() == []


@pytest.mark.parametrize("segment", ["limits", "import", "preflight", "submit"])
def test_rejects_route_segments_as_storyboard_ids(tmp_path: Path, segment: str) -> None:
    """A board saved with one of these ids could never be fetched again.

    ``/api/storyboards/<id>`` shares its prefix with the fixed routes
    ``limits`` / ``import`` / ``preflight`` / ``submit``, so the fixed route wins
    the match and the board is unreachable. Reserve them outright.
    """
    store = _store(tmp_path)
    with pytest.raises(StoryboardError) as excinfo:
        store.save(segment, "t", _shots("a"), {})
    assert excinfo.value.code == "STORYBOARD_ID_INVALID"
    assert store.list() == []


def test_size_ceiling_measures_the_written_file(tmp_path: Path) -> None:
    """The 2 MiB ceiling must count the bytes ``atomic_write_json`` writes.

    ``atomic_write_json`` uses ``indent=2`` (and text mode, so Windows expands
    every ``\n`` to ``\r\n``). Measuring the compact form let a board through at
    just under the limit whose written file was then larger, and
    ``/api/storyboards/import`` — which checks the file size — refused a board
    the app had written itself.
    """
    store = _store(tmp_path)
    seed = "x" * 1024
    store.save("sb-near", "near", _shots("a"), {"accel": {"blob": seed}})
    path = store.root / "sb-near.json"
    raw = path.read_bytes()
    assert b'\n  "schema": 1' in raw  # indented on disk
    payload = json.loads(raw.decode("utf-8"))

    # Structural overhead of the indented (LF) form and of the bytes actually
    # written: the difference is the Windows CRLF expansion.
    indent_overhead = len(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")) - len(seed)
    file_overhead = len(raw) - len(seed)
    assert file_overhead >= indent_overhead

    # Compact form still fits, only the indented file is over: the old
    # measurement accepted this one.
    too_big = MAX_STORYBOARD_BYTES + 1 - indent_overhead
    payload["spec"]["accel"] = {"blob": "x" * too_big}
    assert len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) <= MAX_STORYBOARD_BYTES
    with pytest.raises(StoryboardError) as excinfo:
        store.save("sb-near", "near", _shots("a"), {"accel": {"blob": "x" * too_big}})
    assert excinfo.value.code == "STORYBOARD_TOO_LARGE"

    # At the ceiling in the LF form but over it once newlines are translated:
    # import would refuse the result, so the store must refuse it first.
    at_ceiling = MAX_STORYBOARD_BYTES - indent_overhead
    with pytest.raises(StoryboardError) as excinfo:
        store.save("sb-near", "near", _shots("a"), {"accel": {"blob": "x" * at_ceiling}})
    assert excinfo.value.code == "STORYBOARD_TOO_LARGE"

    # The rejected saves did not disturb the board already on disk.
    assert store.load("sb-near")["shots"] == _shots("a")

    # And the largest board the store does accept is always readable by the
    # import endpoint, which checks the file's size.
    near_limit = MAX_STORYBOARD_BYTES - file_overhead - 4
    store.save("sb-near", "near", _shots("a"), {"accel": {"blob": "x" * near_limit}})
    written = path.stat().st_size
    assert written <= MAX_STORYBOARD_BYTES
    assert written > MAX_STORYBOARD_BYTES - 64, written


def test_corrupt_file_is_skipped_and_save_overwrites_it(tmp_path: Path) -> None:
    root = tmp_path / "storyboards"
    root.mkdir()
    (root / "sb-broken.json").write_text("{not json", encoding="utf-8")
    store = StoryboardStore(root)
    assert store.list() == []
    store.save("sb-broken", "ok", _shots("a"), {})
    assert store.load("sb-broken")["shots"] == _shots("a")


def test_oversized_storyboard_is_rejected(tmp_path: Path) -> None:
    # 400 long shots get sliced to MAX_STORYBOARD_SHOTS (100) before the ceiling
    # is checked, so the shots alone never reach it. A large passthrough field
    # (``accel`` is kept verbatim by prepare_spec) is what pushes the encoded
    # spec past 2 MB — 100 shots alone would only be ~700 KB.
    store = _store(tmp_path)
    huge = [{"prompt": "x" * 7000} for _ in range(400)]
    assert len(huge) > MAX_STORYBOARD_SHOTS
    spec = {"accel": {"blob": "x" * (3 * 1024 * 1024)}}
    with pytest.raises(StoryboardError) as excinfo:
        store.save(None, "big", huge, spec)
    assert excinfo.value.code == "STORYBOARD_TOO_LARGE"
    assert store.list() == []


def test_oversized_title_is_rejected(tmp_path: Path) -> None:
    """``title`` goes into the same file as ``spec``, so it shares the 2 MB budget."""
    store = _store(tmp_path)
    with pytest.raises(StoryboardError) as excinfo:
        store.save(None, "x" * (3 * 1024 * 1024), _shots("a"), {})
    assert excinfo.value.code == "STORYBOARD_TOO_LARGE"
    assert store.list() == []


def test_save_keeps_optional_global_refs(tmp_path: Path) -> None:
    """Global refs are part of the board's spec, not the shots array.

    They have to survive the normalize-before-write step so a board reopened
    from disk still renders with its ``--ref`` arguments.
    """
    store = _store(tmp_path)
    saved = store.save(
        None,
        "refs",
        _shots("The woman from <Picture 1>."),
        {
            "refs": [
                {"kind": "image", "path": "D:/refs/dama.png", "sizeExpr": "0.92mp"},
                {"kind": "video", "path": "D:/refs/room.mp4"},
            ]
        },
    )
    loaded = store.load(saved["id"])["spec"]
    assert loaded["refs"] == [
        {"id": "r1", "kind": "image", "path": "D:/refs/dama.png", "sizeExpr": "0.92mp"},
        {"id": "r2", "kind": "video", "path": "D:/refs/room.mp4"},
    ]
    assert loaded["storyboard"]["shots"] == _shots("The woman from <Picture 1>.")


def test_save_forces_storyboard_mode(tmp_path: Path) -> None:
    store = _store(tmp_path)
    saved = store.save(None, "t", _shots("a"), {"mode": "t2v"})
    assert store.load(saved["id"])["spec"]["mode"] == "storyboard"


def test_list_is_newest_first(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.save("sb-a", "a", _shots("a"), {})
    time.sleep(0.01)  # savedAtEpoch is a float; keep the two saves off one instant
    store.save("sb-b", "b", _shots("b"), {})
    assert [item["id"] for item in store.list()] == ["sb-b", "sb-a"]


def test_new_id_is_unique_within_one_millisecond(tmp_path: Path) -> None:
    """Two ``save(None, ...)`` calls back to back must not collide or overwrite."""
    store = _store(tmp_path)
    first = store.save(None, "a", _shots("a"), {})
    second = store.save(None, "b", _shots("b"), {})
    assert first["id"] != second["id"]
    assert second["title"] == "b"
    assert first["title"] == "a"
    assert sorted(item["id"] for item in store.list()) == sorted([first["id"], second["id"]])


def test_save_trims_shots_to_the_engine_ceiling(tmp_path: Path) -> None:
    store = _store(tmp_path)
    saved = store.save(None, "long", _shots(*[f"shot-{i}" for i in range(MAX_STORYBOARD_SHOTS + 5)]), {})
    assert saved["shotCount"] == MAX_STORYBOARD_SHOTS


def test_saved_spec_renders_from_inline_shots(tmp_path: Path) -> None:
    """A stored board must be renderable: inline shots, not a stale file path."""
    store = _store(tmp_path)
    saved = store.save(
        None,
        "t",
        _shots("a"),
        {"storyboard": {"source": "file", "filePath": "C:/somewhere/shot.json"}},
    )
    spec = store.load(saved["id"])["spec"]
    assert spec["storyboard"]["source"] == "inline"
    assert spec["storyboard"]["filePath"] == ""
    assert stored_storyboard_path(spec) == ""


def test_delete_missing_board_is_not_found(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(StoryboardError) as excinfo:
        store.delete("sb-missing")
    assert excinfo.value.code == "STORYBOARD_NOT_FOUND"


def test_shots_must_be_a_list(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(StoryboardError) as excinfo:
        store.save(None, "t", "a", {})
    assert excinfo.value.code == "STORYBOARD_SPEC_INVALID"


def test_non_id_file_is_skipped_by_list(tmp_path: Path) -> None:
    root = tmp_path / "storyboards"
    root.mkdir()
    good = _store(tmp_path).save("sb-ok", "ok", _shots("a"), {})
    (root / "Upper.json").write_text('{"title": "x", "spec": {}}', encoding="utf-8")
    assert [item["id"] for item in StoryboardStore(root).list()] == [good["id"]]

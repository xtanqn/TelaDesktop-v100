from __future__ import annotations

from pathlib import Path

import pytest

from app.drafts import DraftError, DraftStore, valid_draft_id


def test_valid_ids() -> None:
    assert valid_draft_id("draft")
    assert valid_draft_id("img-16mp_2")
    assert not valid_draft_id("")
    assert not valid_draft_id("../evil")
    assert not valid_draft_id("a/b")
    assert not valid_draft_id("CON")
    assert not valid_draft_id("x" * 65)


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    store = DraftStore(tmp_path / "specs")
    saved = store.save("draft", {"mode": "i2v", "prompt": {"text": "hi"}}, title="测试")
    assert saved["id"] == "draft"
    assert saved["title"] == "测试"
    loaded = store.load("draft")
    assert loaded["spec"]["prompt"]["text"] == "hi"
    assert loaded["createdAt"]
    assert loaded["updatedAt"]


def test_save_keeps_created_at_and_title(tmp_path: Path) -> None:
    store = DraftStore(tmp_path / "specs")
    first = store.save("draft", {"mode": "i2v"}, title="原名")
    second = store.save("draft", {"mode": "t2v"})
    assert second["title"] == "原名"
    assert second["createdAt"] == first["createdAt"]


def test_list_orders_by_updated_at_desc(tmp_path: Path) -> None:
    store = DraftStore(tmp_path / "specs")
    store.save("a", {"mode": "i2v"})
    store.save("b", {"mode": "t2v"})
    store.save("a", {"mode": "image-16mp"})
    listed = store.list()
    assert [item["id"] for item in listed] == ["a", "b"]
    assert listed[0]["mode"] == "image-16mp"


def test_rejects_traversal_and_missing(tmp_path: Path) -> None:
    store = DraftStore(tmp_path / "specs")
    with pytest.raises(DraftError):
        store.load("../settings")
    with pytest.raises(DraftError):
        store.load("nope")


def test_rejects_oversized_spec(tmp_path: Path) -> None:
    store = DraftStore(tmp_path / "specs")
    with pytest.raises(DraftError):
        store.save("big", {"mode": "i2v", "prompt": {"text": "x" * (3 * 1024 * 1024)}})


def test_rejects_non_object_spec(tmp_path: Path) -> None:
    store = DraftStore(tmp_path / "specs")
    with pytest.raises(DraftError):
        store.save("list", ["mode", "i2v"])


def test_tolerates_corrupt_file(tmp_path: Path) -> None:
    root = tmp_path / "specs"
    root.mkdir(parents=True)
    (root / "broken.json").write_text("{not json", encoding="utf-8")
    store = DraftStore(root)
    assert store.list() == []
    with pytest.raises(DraftError):
        store.load("broken")


def test_delete(tmp_path: Path) -> None:
    store = DraftStore(tmp_path / "specs")
    store.save("draft", {"mode": "i2v"})
    assert store.delete("draft") is True
    with pytest.raises(DraftError):
        store.delete("draft")

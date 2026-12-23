from __future__ import annotations

import pytest

from app.queueio import MAX_IMPORT_JOBS, QUEUE_SCHEMA, export_jobs, plan_import


def test_export_keeps_only_portable_fields() -> None:
    jobs = [
        {
            "id": "2026-12-10-120000-abcd1234",
            "status": "succeeded",
            "mode": "t2v",
            "title": "shot",
            "spec": {"mode": "t2v", "output": {"seed": 1}},
            "argv": ["tela.exe", "render"],
            "artifacts": [{"path": "C:/out/a.mp4"}],
            "progress": {"phase": "saving"},
        }
    ]
    payload = export_jobs(jobs)
    assert payload["schema"] == QUEUE_SCHEMA
    assert len(payload["jobs"]) == 1
    assert set(payload["jobs"][0]) == {"title", "mode", "spec"}


def test_export_skips_entries_without_spec() -> None:
    payload = export_jobs([{"title": "a"}, {"title": "b", "spec": {"mode": "t2v"}}])
    assert [entry["title"] for entry in payload["jobs"]] == ["b"]


def test_export_rejects_empty_queue() -> None:
    with pytest.raises(ValueError):
        export_jobs([])


def test_export_rejects_queue_without_any_spec() -> None:
    with pytest.raises(ValueError):
        export_jobs([{"title": "a"}])


def test_plan_import_accepts_a_round_trip() -> None:
    payload = export_jobs([{"title": "a", "mode": "t2v", "spec": {"mode": "t2v"}}])
    assert plan_import(payload) == [{"title": "a", "spec": {"mode": "t2v"}}]


@pytest.mark.parametrize(
    "bad",
    [None, [], "x", {"schema": 99, "jobs": [{"spec": {"mode": "t2v"}}]}, {"schema": QUEUE_SCHEMA, "jobs": []}],
)
def test_plan_import_rejects_bad_envelope(bad) -> None:
    with pytest.raises(ValueError):
        plan_import(bad)


def test_plan_import_rejects_entry_without_spec() -> None:
    with pytest.raises(ValueError):
        plan_import({"schema": QUEUE_SCHEMA, "jobs": [{"title": "a"}]})


def test_plan_import_caps_entry_count() -> None:
    jobs = [{"spec": {"mode": "t2v"}}] * (MAX_IMPORT_JOBS + 1)
    with pytest.raises(ValueError):
        plan_import({"schema": QUEUE_SCHEMA, "jobs": jobs})

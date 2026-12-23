from __future__ import annotations

from pathlib import Path

import pytest

from app.jobs import JobError, JobStore, valid_job_id


def _spec(**overrides):
    spec = {
        "mode": "i2v",
        "model": {"checkpoint": "h3-image-int4.safetensors"},
        "prompt": {"text": "summary: a cat", "negative": ""},
        "output": {"dir": "", "frames": 73},
    }
    spec.update(overrides)
    return spec


def _store(tmp_path: Path) -> JobStore:
    return JobStore(tmp_path / "jobs")


def test_valid_job_ids() -> None:
    assert valid_job_id("20261207-120000-abcd1234")
    assert not valid_job_id("")
    assert not valid_job_id("../evil")
    assert not valid_job_id("a/b")
    assert not valid_job_id("CON")


def test_create_writes_snapshot_and_prompt(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(_spec(), title="测试任务", argv=["render", "--frames", "73"], display="tela render")
    assert job["status"] == "queued"
    assert job["title"] == "测试任务"
    assert job["argv"] == ["render", "--frames", "73"]
    root = store.root / job["id"]
    assert (root / "job.json").is_file()
    prompt = root / "assets" / "prompt.txt"
    assert prompt.read_text(encoding="utf-8") == "summary: a cat"
    raw = prompt.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert not (root / "assets" / "prompt-neg.txt").exists()


def test_create_writes_negative_prompt_when_present(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(
        _spec(prompt={"text": "desc", "negative": "blurry"}),
        title="",
        argv=[],
        display="",
    )
    neg = store.root / job["id"] / "assets" / "prompt-neg.txt"
    assert neg.read_text(encoding="utf-8") == "blurry"


def test_storyboard_job_writes_shots_not_prompt(tmp_path: Path) -> None:
    """A storyboard render passes ``--shots``; tela rejects that with ``--prompt``.

    Leaving a prompt.txt next to the shots invites exactly that combination when
    the job is re-exported or its command is copied out by hand.
    """
    store = _store(tmp_path)
    spec = {
        "mode": "storyboard",
        "prompt": {"text": "", "negative": ""},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}]},
    }
    job = store.create(spec, title="板", argv=["tela.exe", "render"], display="", output_path=None)
    assets = store.job_dir(job["id"]) / "assets"
    assert not (assets / "prompt.txt").exists()


def test_storyboard_job_skips_negative_prompt_file(tmp_path: Path) -> None:
    store = _store(tmp_path)
    spec = {
        "mode": "storyboard",
        "prompt": {"text": "ignored", "negative": "blurry"},
        "storyboard": {"source": "inline", "filePath": "", "shots": [{"prompt": "a"}]},
    }
    job = store.create(spec, title="板", argv=[], display="")
    assets = store.job_dir(job["id"]) / "assets"
    assert assets.is_dir()
    assert not (assets / "prompt.txt").exists()
    assert not (assets / "prompt-neg.txt").exists()
    assert store.get(job["id"])["spec"]["prompt"]["text"] == "ignored"


def test_get_roundtrip(tmp_path: Path) -> None:
    store = _store(tmp_path)
    created = store.create(_spec(), title="t", argv=["render"], display="d")
    loaded = store.get(created["id"])
    assert loaded["id"] == created["id"]
    assert loaded["spec"]["mode"] == "i2v"
    assert loaded["error"] is None
    assert loaded["progress"] is None
    assert loaded["preview"] is None


def test_set_preview_writes_png_and_metadata(tmp_path: Path) -> None:
    store = _store(tmp_path)
    created = store.create(_spec(), title="t", argv=["render"], display="d")
    png = b"\x89PNG\r\n\x1a\nfake"
    meta = store.set_preview(
        created["id"],
        png=png,
        width=32,
        height=16,
        seq=2,
        step=3,
        total=10,
    )

    assert meta["seq"] == 2
    assert meta["step"] == 3
    assert meta["total"] == 10
    assert meta["width"] == 32
    assert meta["height"] == 16
    assert store.preview_path(created["id"]).read_bytes() == png
    assert store.get(created["id"])["preview"] == meta


def test_delete_removes_preview(tmp_path: Path) -> None:
    store = _store(tmp_path)
    created = store.create(_spec(), title="t", argv=["render"], display="d")
    store.set_preview(created["id"], png=b"png", width=1, height=1, seq=1)
    store.delete(created["id"])
    assert not store.preview_path(created["id"]).exists()


def test_list_filters_and_orders(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = store.create(_spec(), title="a", argv=[], display="")
    second = store.create(_spec(mode="t2v"), title="b", argv=[], display="")
    listed = store.list()
    assert [item["id"] for item in listed] == [second["id"], first["id"]]
    assert store.list(status="queued")
    assert store.list(status="running") == []


def test_order_is_stable_within_one_second(tmp_path: Path) -> None:
    """Jobs created in the same second must still sort newest-first."""
    store = _store(tmp_path)
    created = [store.create(_spec(), title=str(index), argv=[], display="") for index in range(5)]
    listed = store.list()
    assert [item["id"] for item in listed] == [job["id"] for job in reversed(created)]
    # Repeated calls must not flip the order.
    assert [item["id"] for item in store.list()] == [item["id"] for item in listed]


def test_list_omits_heavy_fields(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.create(_spec(), title="a", argv=["render", "--x"], display="d")
    item = store.list()[0]
    assert "spec" not in item
    assert "argv" not in item


def test_mark_started_and_finished(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    store.mark_started(job["id"], pid=4321, engine_version="0.4.27")
    running = store.get(job["id"])
    assert running["status"] == "running"
    assert running["pid"] == 4321
    assert running["engineVersion"] == "0.4.27"
    assert running["startedAt"]

    store.finish(job["id"], "succeeded", exit_code=0, artifacts=[{"path": "a.mp4", "sizeBytes": 10, "kind": "video"}])
    done = store.get(job["id"])
    assert done["status"] == "succeeded"
    assert done["exitCode"] == 0
    assert done["durationS"] is not None
    assert done["artifacts"][0]["path"] == "a.mp4"


def test_finish_records_error(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    error = {"code": "JOB_OOM", "message": "显存不足", "detail": "d", "hint": "h"}
    store.finish(job["id"], "failed", exit_code=1, error=error)
    loaded = store.get(job["id"])
    assert loaded["error"]["code"] == "JOB_OOM"


def test_progress_and_log_seq(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    seq1 = store.append_log(job["id"], "stdout", "info", "line one")
    seq2 = store.append_log(job["id"], "stderr", "error", "line two")
    assert (seq1, seq2) == (1, 2)
    store.set_progress(job["id"], phase="sampling", step=1, total=4, pct=25.0)
    loaded = store.get(job["id"])
    assert loaded["progress"]["pct"] == 25.0
    assert loaded["progress"]["phase"] == "sampling"

    chunk = store.read_logs(job["id"], after=1, limit=10)
    assert [item["seq"] for item in chunk["lines"]] == [2]
    assert chunk["lines"][0]["line"] == "line two"
    assert chunk["nextSeq"] == 2
    assert chunk["total"] == 2


def test_read_logs_pagination(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    for index in range(5):
        store.append_log(job["id"], "stdout", "info", f"l{index}")
    chunk = store.read_logs(job["id"], after=0, limit=2)
    assert [item["line"] for item in chunk["lines"]] == ["l0", "l1"]
    assert chunk["nextSeq"] == 2
    assert chunk["total"] == 5
    tail = store.read_logs(job["id"], after=3, limit=10)
    assert [item["line"] for item in tail["lines"]] == ["l3", "l4"]


def test_log_tail_helper(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    for index in range(30):
        store.append_log(job["id"], "stdout", "info", f"line {index}")
    tail = store.tail_log_text(job["id"], lines=5)
    assert tail.splitlines()[-1] == "line 29"
    assert len(tail.splitlines()) == 5


def test_rejects_bad_id(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(JobError):
        store.get("../evil")
    with pytest.raises(JobError):
        store.get("missing")


def test_cancel_queued(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    store.cancel(job["id"])
    assert store.get(job["id"])["status"] == "cancelled"


def test_cancel_finished_raises(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    store.finish(job["id"], "succeeded", exit_code=0)
    with pytest.raises(JobError) as excinfo:
        store.cancel(job["id"])
    assert excinfo.value.code == "JOB_NOT_CANCELLABLE"


def test_recover_marks_interrupted(tmp_path: Path) -> None:
    import os

    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    # A PID that is essentially guaranteed not to exist.
    store.mark_started(job["id"], pid=999_999_999, engine_version="0.4.27")
    changed = store.recover()
    assert changed == [job["id"]]
    loaded = store.get(job["id"])
    assert loaded["status"] == "interrupted"
    assert loaded["error"]["code"] == "JOB_INTERRUPTED"
    assert loaded["pid"] in (None, 999_999_999)


def test_recover_keeps_live_running(tmp_path: Path) -> None:
    import os

    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    store.mark_started(job["id"], pid=os.getpid(), engine_version="0.4.27")
    assert store.recover() == []
    assert store.get(job["id"])["status"] == "running"


def test_recover_keeps_queued(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    assert store.recover() == []
    assert store.get(job["id"])["status"] == "queued"


def test_list_rebuilds_from_snapshots(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(_spec(), title="snapshot only", argv=[], display="")
    # Simulate a lost index by deleting the sqlite file.
    index = Path(store.index_path)
    assert index.is_file()
    index.unlink()
    listed = store.list()
    assert [item["id"] for item in listed] == [job["id"]]
    assert listed[0]["title"] == "snapshot only"


def test_duration_is_utc_not_local(tmp_path: Path) -> None:
    """Regression: ``mktime`` treated the ``...Z`` stamp as local time.

    On a UTC+8 host that inflated every duration by 8 hours (28800 s).
    """
    import time as _time

    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    started = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime(_time.time() - 5))
    store._patch(job["id"], {"status": "running", "startedAt": started})
    done = store.finish(job["id"], "succeeded", exit_code=0)
    assert done["durationS"] is not None
    assert 4.0 <= done["durationS"] <= 15.0, done["durationS"]


def test_delete_removes_dir_and_row(tmp_path: Path) -> None:
    store = _store(tmp_path)
    job = store.create(_spec(), title="a", argv=[], display="")
    store.delete(job["id"])
    assert not (store.root / job["id"]).exists()
    with pytest.raises(JobError):
        store.get(job["id"])


def test_concurrent_writer_and_readers_never_404(tmp_path: Path) -> None:
    """Regression: readers raced the atomic replace and saw a spurious 404.

    The queue page polls every couple of seconds while the runner updates the
    same snapshot, so ``get()`` must never report "not found" for a live job.
    """
    import threading

    store = _store(tmp_path)
    errors: list[BaseException] = []
    stop = threading.Event()

    def writer() -> None:
        try:
            for _ in range(80):
                job = store.create(_spec(), title="race", argv=[], display="")
                store.mark_started(job["id"], pid=None, engine_version="0.4.27")
                store.set_progress(job["id"], phase="sampling", step=1, total=4, pct=25.0)
                store.finish(job["id"], "succeeded", exit_code=0)
        except BaseException as exc:  # noqa: BLE001 - asserted below
            errors.append(exc)
        finally:
            stop.set()

    def reader() -> None:
        try:
            while not stop.is_set():
                for item in store.list():
                    store.get(item["id"])
        except BaseException as exc:  # noqa: BLE001 - asserted below
            errors.append(exc)

    threads = [threading.Thread(target=writer), threading.Thread(target=reader), threading.Thread(target=reader)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)

    assert errors == [], errors

"""Supervises model downloads: a small queue, pause/resume/cancel, and events.

Unlike ``EngineService`` (exactly one transfer at a time) the download centre
runs **two** concurrent files — a full stack is tens of GB, and more than two
parallel streams would saturate a home connection and make every ETA a lie.

State machine per model: ``queued`` → ``running`` → ``verifying`` →
``succeeded`` / ``failed`` / ``paused`` / ``cancelled``. The supervisor is the
single writer of that state: the per-file ``ModelDownloader`` only emits
progress, so a pause/cancel always wins over a late progress chunk.

Completed files stay in the jobs map as ``succeeded``; the on-disk scan is the
fallback for everything the service did not touch this session.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .downloader import (
    DownloadCancelled,
    DownloadError,
    DownloadPaused,
    ModelDownloader,
    read_download_state,
)
from .events import EventBus
from .manifest import ManifestError, load_manifest, models_for_pack, normalize_endpoint, recommend_pack
from .util import now_iso

log = logging.getLogger(__name__)

MAX_CONCURRENT = 2
IN_FLIGHT = {"queued", "running", "verifying", "succeeded"}
RUNNING_STATES = {"running", "verifying"}


class DownloadServiceError(Exception):
    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "detail": self.detail}


def entry_public(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": entry["id"],
        "role": entry["role"],
        "label": entry["label"],
        "repo": entry["repo"],
        "revision": entry.get("revision") or "main",
        "file": entry["file"],
        "fileName": entry["fileName"],
        "target": entry["target"],
        "sizeBytes": int(entry.get("sizeBytes") or 0),
        "precision": entry.get("precision") or "",
        "quantHint": entry.get("quantHint") or {},
        "arch": entry.get("arch") or [],
        "modes": entry.get("modes") or [],
        "packs": entry.get("packs") or [],
        "optional": bool(entry.get("optional")),
        "license": entry.get("license") or "",
        "homepage": entry.get("homepage") or "",
        "hasSha256": bool(entry.get("sha256")),
    }


class ModelDownloadService:
    def __init__(
        self,
        *,
        bus: EventBus,
        settings_provider: Callable[[], Any],
        hardware_provider: Callable[[], dict[str, Any]] | None = None,
        manifest_path: Path,
        incomplete_dir: Path,
        downloader_factory: Callable[..., ModelDownloader] | None = None,
        concurrency: int = MAX_CONCURRENT,
    ) -> None:
        self.bus = bus
        self._settings = settings_provider
        self._hardware = hardware_provider or (lambda: {})
        self.manifest_path = Path(manifest_path)
        self.incomplete_dir = Path(incomplete_dir)
        self._factory = downloader_factory or ModelDownloader
        self._concurrency = max(1, int(concurrency))
        # A worker thread has no way to be inspected from outside, so the
        # dispatch layer only kills it when the transfer clearly cannot notice
        # the signal yet: nothing written since it was started (or none of its
        # writes landed after the signal). Otherwise the worker ends itself.
        self._signal_grace_s = 0.4
        self._lock = threading.Lock()
        self._manifest: dict[str, Any] | None = None
        self._manifest_error: dict[str, Any] | None = None
        self._jobs: dict[str, dict[str, Any]] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._cancel: dict[str, threading.Event] = {}
        self._pause: dict[str, threading.Event] = {}
        self._turn_waiters: dict[str, ModelDownloader] = {}
        self._thread_started: dict[str, float] = {}
        self._last_emit: dict[str, float] = {}

    # -- manifest --------------------------------------------------------
    def manifest(self, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._manifest is not None and not refresh:
                return self._manifest
        try:
            data = load_manifest(self.manifest_path)
        except ManifestError as exc:
            with self._lock:
                self._manifest_error = {"message": exc.message, "detail": exc.detail}
            raise DownloadServiceError("MODEL_MANIFEST_INVALID", exc.message, exc.detail) from exc
        with self._lock:
            self._manifest = data
            self._manifest_error = None
        return data

    def entries(self) -> list[dict[str, Any]]:
        return list(self.manifest().get("models") or [])

    def entry(self, model_id: str) -> dict[str, Any]:
        for item in self.entries():
            if item["id"] == model_id:
                return item
        raise DownloadServiceError("MODEL_NOT_FOUND", f"模型清单里没有 {model_id}", str(model_id)[:80])

    # -- settings --------------------------------------------------------
    def _download_settings(self) -> dict[str, Any]:
        try:
            return self._settings().section("download")
        except Exception:  # pragma: no cover - settings are in memory
            return {}

    def endpoint(self) -> str:
        mirror = str(self._download_settings().get("mirror") or "huggingface").strip()
        if mirror in {"", "huggingface", "hf", "official"}:
            return "https://huggingface.co"
        try:
            return normalize_endpoint(mirror)
        except ManifestError:
            return "https://huggingface.co"

    def _proxy(self) -> str:
        return str(self._download_settings().get("proxy") or "").strip()

    def models_root(self) -> Path:
        return self._settings().models_dir()

    def _make(self, model_id: str, emit: Callable[[str, dict[str, Any]], None] | None = None) -> ModelDownloader:
        return self._factory(
            models_root=self.models_root(),
            incomplete_dir=self.incomplete_dir,
            emit=emit,
            cancel=self._cancel[model_id],
            pause=self._pause[model_id],
            proxy=self._proxy(),
            endpoint=self.endpoint(),
            progress_interval=float(self._download_settings().get("progressInterval") or 0.5),
            timeout=float(self._download_settings().get("timeout") or 30.0),
        )

    # -- status ----------------------------------------------------------
    def status(self) -> dict[str, Any]:
        manifest = self.manifest()
        root = self.models_root()
        entries = manifest.get("models") or []
        with self._lock:
            jobs = {key: dict(value) for key, value in self._jobs.items()}
        items: list[dict[str, Any]] = []
        for entry in entries:
            job = jobs.get(entry["id"])
            on_disk = self._disk_state(entry)
            if job and job["state"] in RUNNING_STATES | {"queued"}:
                merged = {
                    "state": "queued" if job["state"] == "queued" else "running",
                    "pct": job.get("pct"),
                    "message": job.get("message") or "",
                    "bytesDone": int(job.get("bytesDone") or 0),
                    "totalBytes": int(job.get("totalBytes") or on_disk.get("totalBytes") or 0),
                    "speedBps": int(job.get("speedBps") or 0),
                    "verified": "",
                    "error": None,
                }
            elif job and job["state"] == "succeeded":
                merged = {
                    "state": "complete",
                    "pct": 100.0,
                    "message": job.get("message") or "下载完成",
                    "bytesDone": int(job.get("bytesDone") or 0),
                    "totalBytes": int(job.get("totalBytes") or on_disk.get("totalBytes") or 0),
                    "speedBps": 0,
                    "verified": job.get("verified") or "",
                    "error": None,
                }
            elif job and job["state"] == "paused":
                merged = {
                    "state": "paused",
                    "pct": on_disk.get("pct"),
                    "message": "已暂停",
                    "bytesDone": int(job.get("bytesDone") or on_disk.get("bytesDone") or 0),
                    "totalBytes": int(job.get("totalBytes") or on_disk.get("totalBytes") or 0),
                    "speedBps": 0,
                    "verified": "",
                    "error": None,
                }
            elif job and job["state"] in {"failed", "cancelled"}:
                merged = {
                    "state": job["state"],
                    "pct": None,
                    "message": job.get("message") or "",
                    "bytesDone": int(on_disk.get("bytesDone") or 0),
                    "totalBytes": int(on_disk.get("totalBytes") or 0),
                    "speedBps": 0,
                    "verified": "",
                    "error": job.get("error"),
                }
            else:
                merged = {
                    "state": on_disk.get("state") or "missing",
                    "pct": on_disk.get("pct"),
                    "message": "",
                    "bytesDone": int(on_disk.get("bytesDone") or 0),
                    "totalBytes": int(on_disk.get("totalBytes") or 0),
                    "speedBps": 0,
                    "verified": "",
                    "error": None,
                }
            merged.update(entry_public(entry))
            merged["path"] = on_disk.get("path") or str(root / entry["target"] / entry["fileName"])
            merged["partialPath"] = on_disk.get("partialPath") or ""
            items.append(merged)
        return {
            "manifest": {
                "schema": manifest["schema"],
                "revision": manifest["revision"],
                "note": manifest["note"],
                "error": self._manifest_error,
            },
            "root": str(root),
            "endpoint": self.endpoint(),
            "concurrency": self._concurrency,
            "models": items,
            "packs": self._packs(manifest, items),
            "recommended": self.recommend(manifest=manifest),
            "active": [key for key, job in jobs.items() if job["state"] in RUNNING_STATES | {"queued"}],
        }

    def _disk_state(self, entry: dict[str, Any]) -> dict[str, Any]:
        """Read-only on-disk state used when the service has no job record."""
        target = self.models_root() / entry["target"] / entry["fileName"]
        partial = self.incomplete_dir / f"{entry['id']}.part"
        meta = read_download_state(self.incomplete_dir / f"{entry['id']}.part.json")
        expected = int(entry.get("sizeBytes") or 0)
        if target.is_file():
            size = target.stat().st_size
            total = int(meta.get("totalBytes") or 0)
            ok = bool(size) and (not total or size == total)
            return {
                "state": "complete" if ok else "partial",
                "path": str(target),
                "bytesDone": size,
                "totalBytes": total or expected,
                "pct": 100.0 if ok else None,
                "partialPath": str(partial) if partial.is_file() else "",
            }
        if partial.is_file():
            done = partial.stat().st_size
            total = int(meta.get("totalBytes") or expected or 0)
            return {
                "state": "partial",
                "path": str(target),
                "bytesDone": done,
                "totalBytes": total,
                "pct": round(done * 100.0 / total, 1) if total else None,
                "partialPath": str(partial),
            }
        return {
            "state": "missing",
            "path": str(target),
            "bytesDone": 0,
            "totalBytes": expected,
            "pct": None,
            "partialPath": "",
        }

    def _packs(self, manifest: dict[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_id = {item["id"]: item for item in items}
        out: list[dict[str, Any]] = []
        for pack in (manifest.get("packs") or {}).values():
            members = [by_id[mid] for mid in pack["modelIds"] if mid in by_id]
            missing = [item for item in members if item.get("state") != "complete"]
            remaining = 0
            for item in missing:
                total = int(item.get("totalBytes") or item.get("sizeBytes") or 0)
                done = int(item.get("bytesDone") or 0)
                remaining += max(total - done, 0) if done else total
            out.append(
                {
                    "id": pack["id"],
                    "label": pack["label"],
                    "summary": pack["summary"],
                    "requiresArch": pack["requiresArch"],
                    "modelIds": pack["modelIds"],
                    "totalBytes": sum(int(item.get("sizeBytes") or 0) for item in members),
                    "missingBytes": remaining,
                    "missingCount": len(missing),
                    "complete": not missing,
                }
            )
        return out

    def recommend(self, *, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
        """Which pack fits this machine, and how much a first run would pull."""
        manifest = manifest or self.manifest()
        gpu: dict[str, Any] = {}
        try:
            hardware = self._hardware() or {}
            gpu = hardware.get("gpu") or {}
        except Exception:  # pragma: no cover - hardware probe is best effort
            gpu = {}
        vram = gpu.get("vram_total_mb") or gpu.get("vramTotalMb")
        arch = str(gpu.get("sm_arch") or gpu.get("smArch") or "")
        pack_id = recommend_pack(manifest, vram_total_mb=int(vram) if vram else None, arch=arch)
        pack = (manifest.get("packs") or {}).get(pack_id) or {}
        members = models_for_pack(manifest, pack_id)
        return {
            "packId": pack_id,
            "label": pack.get("label") or pack_id,
            "summary": pack.get("summary") or "",
            "totalBytes": sum(int(item.get("sizeBytes") or 0) for item in members),
            "modelIds": [item["id"] for item in members],
            "vramTotalMb": int(vram) if vram else None,
            "arch": arch,
        }

    # -- control ---------------------------------------------------------
    def start(self, model_ids: list[str]) -> dict[str, Any]:
        wanted: list[str] = []
        for raw in model_ids or []:
            text = str(raw or "").strip()
            if text and text not in wanted:
                wanted.append(text)
        if not wanted:
            raise DownloadServiceError("MODEL_IDS_EMPTY", "没有选择要下载的模型")
        entries = [self.entry(item) for item in wanted]

        started: list[tuple[dict[str, Any], ModelDownloader]] = []
        with self._lock:
            running = sum(1 for job in self._jobs.values() if job["state"] in RUNNING_STATES)
            for entry in entries:
                current = self._jobs.get(entry["id"]) or {}
                if current.get("state") in IN_FLIGHT:
                    continue
                self._cancel[entry["id"]] = threading.Event()
                self._pause[entry["id"]] = threading.Event()
                has_slot = running < self._concurrency
                self._jobs[entry["id"]] = {
                    "modelId": entry["id"],
                    "state": "running" if has_slot else "queued",
                    "pct": None,
                    "message": "准备中…" if has_slot else "排队中",
                    "bytesDone": 0,
                    "totalBytes": 0,
                    "speedBps": 0,
                    "verified": "",
                    "error": None,
                }
                if has_slot:
                    running += 1
                downloader = self._make(entry["id"], emit=lambda _name, payload: self._apply(payload))
                # Hold the turn until a slot opens; the worker waits in
                # ``wait_turn`` so a queued file never opens a connection early.
                if has_slot:
                    downloader.grant_turn()
                self._turn_waiters[entry["id"]] = downloader
                thread = threading.Thread(
                    target=self._run,
                    args=(entry, downloader),
                    name=f"model-download-{entry['id']}",
                    daemon=True,
                )
                self._threads[entry["id"]] = thread
                self._thread_started[entry["id"]] = time.time()
                started.append((entry, downloader))
        for entry, _downloader in started:
            self._publish(entry)
        for entry, _downloader in started:
            self._threads[entry["id"]].start()
        return self.status()

    def _run(self, entry: dict[str, Any], downloader: ModelDownloader) -> None:
        model_id = entry["id"]
        try:
            downloader.wait_turn()
            downloader.run(entry)
        except DownloadCancelled:
            self._finish(entry, "cancelled", "已取消下载")
        except DownloadPaused:
            self._finish(entry, "paused", "已暂停")
            log.warning("model download %s paused", model_id)
        except DownloadError as exc:
            self._finish(entry, "failed", exc.message, error=exc.as_dict())
            log.warning("model download %s failed: %s", model_id, exc.message)
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("model download %s crashed", model_id)
            detail = f"{type(exc).__name__}: {exc}"
            self._finish(
                entry,
                "failed",
                "下载过程异常",
                error={"code": "MODEL_DOWNLOAD_INTERNAL", "message": "下载过程异常", "detail": detail},
            )
        else:
            with self._lock:
                job = self._jobs.get(model_id) or {}
                message = job.get("message") or "下载完成"
                verified = job.get("verified") or ""
            self._finish(entry, "succeeded", message or "下载完成", verified=verified)
        finally:
            with self._lock:
                self._threads.pop(model_id, None)
                self._turn_waiters.pop(model_id, None)
            self._drain()

    def _drain(self) -> None:
        """Promote queued jobs into the slots that just freed up."""
        promote: list[dict[str, Any]] = []
        with self._lock:
            running = sum(1 for job in self._jobs.values() if job["state"] in RUNNING_STATES)
            slots = self._concurrency - running
            if slots <= 0:
                return
            for model_id, job in self._jobs.items():
                if slots <= 0:
                    break
                if job["state"] != "queued":
                    continue
                if (self._cancel.get(model_id) or threading.Event()).is_set():
                    continue
                job["state"] = "running"
                job["message"] = "准备中…"
                slots -= 1
                waiter = self._turn_waiters.get(model_id)
                if waiter is not None:
                    waiter.grant_turn()
                promote.append(self._entry_cached(model_id))
        for entry in promote:
            if entry:
                self._publish(entry)

    def _entry_cached(self, model_id: str) -> dict[str, Any] | None:
        for item in self.entries():
            if item["id"] == model_id:
                return item
        return None

    def pause(self, model_id: str) -> dict[str, Any]:
        entry = self.entry(model_id)
        changed = False
        with self._lock:
            job = self._jobs.get(model_id)
            if job is None or job["state"] not in IN_FLIGHT - {"succeeded"}:
                return self.status()
            self._pause[model_id].set()
            if job["state"] == "queued":
                job["state"] = "paused"
                job["message"] = "已暂停"
                changed = True
        if changed:
            self._publish(entry)
            self._drain()
        return self.status()

    def cancel(self, model_id: str) -> dict[str, Any]:
        entry = self.entry(model_id)
        immediate = False
        with self._lock:
            job = self._jobs.get(model_id)
            if job is None or job["state"] not in IN_FLIGHT - {"succeeded"}:
                return self.status()
            self._cancel[model_id].set()
            if job["state"] == "queued":
                immediate = True
        if immediate:
            # A queued job has no worker ownership; finish it here so a slot is
            # freed immediately instead of waiting for a thread that never ran.
            self._finish(entry, "cancelled", "已取消下载")
            self._drain()
            self._maybe_kill_unaware(model_id)
        return self.status()

    def cancel_all(self) -> dict[str, Any]:
        with self._lock:
            active = [
                model_id
                for model_id, job in self._jobs.items()
                if job["state"] in IN_FLIGHT - {"succeeded"}
            ]
        for model_id in active:
            try:
                self.cancel(model_id)
            except DownloadServiceError:
                continue
        return self.status()

    def _maybe_kill_unaware(self, model_id: str) -> None:
        """Raise SIGINT in a worker that cannot possibly have seen the signal yet.

        A worker thread cannot be inspected from outside, so this is only safe
        while the transfer has written nothing (or nothing after the signal):
        at that point it is blocked in the first network read and ``run`` keeps
        the signal authoritative. Once a byte is on disk the worker ends the
        transfer itself — killing it then could interrupt a connection handler
        mid-write, and a later resume would splice onto a torn partial file.
        """
        downloader = self._turn_waiters.get(model_id)
        thread = self._threads.get(model_id)
        if downloader is None or thread is None or thread.ident is None:
            return
        if not thread.is_alive():
            return
        now = time.time()
        started_at = self._thread_started.get(model_id, now)
        flushed = getattr(downloader, "_flushed_at", 0.0) or 0.0
        if flushed > started_at and flushed > now - self._signal_grace_s:
            return
        code = ctypes.pythonapi.PyThreadState_SetAsyncExc(
            ctypes.c_ulong(thread.ident), ctypes.py_object(DownloadCancelled)
        )
        if code and code != 1:  # pragma: no cover - defensive
            ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread.ident), None)

    # -- state plumbing --------------------------------------------------
    def _apply(self, payload: dict[str, Any]) -> None:
        """Merge a file-level progress event into the supervisor's record."""
        model_id = str(payload.get("modelId") or "")
        if not model_id:
            return
        incoming = str(payload.get("state") or "")
        with self._lock:
            job = self._jobs.get(model_id)
            if job is None or job["state"] in {"paused", "cancelled", "failed"}:
                # A pause/cancel landed while this chunk was in flight: the
                # worker will end the file itself, so ignore the late progress.
                return
            if incoming in {"running", "retrying"}:
                job["state"] = "running"
            elif incoming == "verifying":
                job["state"] = "verifying"
            elif incoming == "complete":
                job["state"] = "succeeded"
            for key in ("pct", "message", "bytesDone", "totalBytes", "speedBps", "verified"):
                if payload.get(key) is not None:
                    job[key] = payload[key]
            now = time.time()
            noisy = incoming in {"running", "retrying"}
            last = self._last_emit.get(model_id, 0.0)
            if noisy and now - last < 0.25:
                return
            self._last_emit[model_id] = now
        self._publish(self._entry_cached(model_id) or {"id": model_id, "label": model_id, "role": ""})

    def _finish(
        self,
        entry: dict[str, Any],
        state: str,
        message: str,
        *,
        error: dict[str, Any] | None = None,
        verified: str = "",
    ) -> None:
        with self._lock:
            job = self._jobs.get(entry["id"])
            if job is None:
                return
            job.update(
                state=state,
                message=message,
                error=error,
                pct=100.0 if state == "succeeded" else None,
                speedBps=0,
                verified=verified or job.get("verified") or "",
            )
            if state in {"paused", "cancelled", "failed"}:
                job["pct"] = self._disk_state(entry).get("pct") if state == "paused" else None
        self._publish(entry)

    def _publish(self, entry: dict[str, Any]) -> None:
        model_id = str(entry.get("id") or "")
        with self._lock:
            job = dict(self._jobs.get(model_id) or {})
        self.bus.publish(
            "model.download.state",
            {
                "modelId": model_id,
                "label": entry.get("label") or model_id,
                "role": entry.get("role") or "",
                "state": job.get("state"),
                "pct": job.get("pct"),
                "message": job.get("message") or "",
                "bytesDone": job.get("bytesDone") or 0,
                "totalBytes": job.get("totalBytes") or 0,
                "speedBps": job.get("speedBps") or 0,
                "verified": job.get("verified") or "",
                "error": job.get("error"),
                "at": now_iso(),
            },
        )

    def restored(self) -> list[dict[str, Any]]:
        """Downloads that were interrupted by a previous exit."""
        try:
            entries = self.entries()
        except DownloadServiceError:
            return []
        out: list[dict[str, Any]] = []
        for entry in entries:
            record = read_download_state(self.incomplete_dir / f"{entry['id']}.state.json")
            if record.get("state") in {"running", "queued"}:
                out.append({"modelId": entry["id"], "label": entry["label"], "state": "interrupted"})
        return out

    def close(self) -> None:
        with self._lock:
            signals = list(self._cancel.values())
        for signal in signals:
            signal.set()

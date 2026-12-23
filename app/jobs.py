"""Job index (SQLite) plus the on-disk job snapshot.

Layout::

    jobs/
      index.sqlite3          # queryable index; rebuildable
      <jobId>/
        job.json             # the fact snapshot: spec, argv, status, artifacts
        run.log              # merged stdout/stderr, one line per record
        assets/prompt.txt    # UTF-8, no BOM; prompt renders only
        assets/prompt-neg.txt
        assets/storyboard.json  # ``--shots`` boards replace the prompt files

The index is only a cache: :meth:`JobStore.list` falls back to reading
``job.json`` when a row is missing, so a corrupt index never loses a job.
"""

from __future__ import annotations

import calendar
import contextlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

from .util import atomic_write_bytes, atomic_write_json, now_iso, read_json

JOB_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
MAX_PID = 2**31 - 1

STATUSES = ("queued", "running", "succeeded", "failed", "cancelled", "interrupted")
ACTIVE_STATUSES = ("queued", "running")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    created_epoch REAL,
    started_at TEXT,
    finished_at TEXT,
    duration_s REAL,
    exit_code INTEGER,
    pid INTEGER,
    engine_version TEXT,
    output_path TEXT,
    error_json TEXT,
    spec_json TEXT,
    argv_json TEXT
);
CREATE INDEX IF NOT EXISTS jobs_status_created ON jobs (status, created_epoch DESC);
"""

# Columns added after the first M1-C build. Missing ones are added on open so an
# older index file keeps working.
_MIGRATIONS: tuple[tuple[str, str], ...] = (("created_epoch", "REAL"),)


class JobError(ValueError):
    """A user-correctable job problem."""

    def __init__(self, message: str, code: str = "JOB_INVALID", detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


def valid_job_id(value: Any) -> bool:
    text = str(value or "")
    if not JOB_ID_RE.match(text):
        return False
    return text.split("-")[0] not in {"con", "prn", "aux", "nul"}


def _sanitize_id(value: Any) -> str:
    if not valid_job_id(value):
        raise JobError(f"任务标识不合法：{value}", "JOB_ID_INVALID")
    return str(value)


def new_job_id() -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def _pid_alive(pid: int | None) -> bool:
    """Best-effort liveness check that never raises."""
    if not pid or pid <= 0 or pid > MAX_PID:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    return True


class JobStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.index_path = self.root / "index.sqlite3"
        self._lock = threading.RLock()
        self.root.mkdir(parents=True, exist_ok=True)
        self._init_db()

    # -- index -----------------------------------------------------------
    @contextlib.contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """Open, commit and **close** a connection.

        ``with sqlite3.connect(...)`` only manages the transaction; the handle
        stays open, which on Windows keeps ``index.sqlite3`` locked and breaks
        deleting or replacing the index.
        """
        conn = sqlite3.connect(str(self.index_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            # A deleted index file must not break queries: sqlite would create an
            # empty database with no tables, so ensure the schema on every open.
            conn.executescript(_SCHEMA)
            self._migrate(conn)
            yield conn
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        for name, kind in _MIGRATIONS:
            if name not in existing:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} {kind}")

    def _init_db(self) -> None:
        with self._lock, self._db() as conn:
            conn.executescript(_SCHEMA)

    def _row(self, job_id: str) -> sqlite3.Row | None:
        with self._db() as conn:
            cur = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,))
            return cur.fetchone()

    def job_dir(self, job_id: str) -> Path:
        return self.root / _sanitize_id(job_id)

    def _snapshot_path(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "job.json"

    def _log_path(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "run.log"

    def preview_path(self, job_id: str) -> Path:
        """Latest decoded sampling preview for a job (PNG, overwritten)."""
        return self.job_dir(job_id) / "preview.png"

    # -- create / read ---------------------------------------------------
    def create(
        self,
        spec: dict[str, Any],
        *,
        title: str,
        argv: list[str],
        display: str,
        output_path: str | None = None,
    ) -> dict[str, Any]:
        job_id = new_job_id()
        root = self.root / job_id
        assets = root / "assets"
        assets.mkdir(parents=True, exist_ok=True)

        # A storyboard render passes ``--shots`` and tela rejects it combined with
        # ``--prompt``; a RefMod build has no prompt at all. Writing the file
        # anyway would leave a stale prompt.txt next to the job's inputs.
        if str(spec.get("mode") or "") not in {"storyboard", "refmod"}:
            prompt = str((spec.get("prompt") or {}).get("text") or "")
            (assets / "prompt.txt").write_text(prompt, encoding="utf-8")
            negative = str((spec.get("prompt") or {}).get("negative") or "").strip()
            if negative:
                (assets / "prompt-neg.txt").write_text(negative, encoding="utf-8")

        created = now_iso()
        created_epoch = time.time()
        snapshot: dict[str, Any] = {
            "schema": 1,
            "id": job_id,
            "status": "queued",
            "mode": str(spec.get("mode") or ""),
            "title": (title or "").strip() or str(spec.get("mode") or "render"),
            "createdAt": created,
            "createdEpoch": created_epoch,
            "startedAt": None,
            "finishedAt": None,
            "durationS": None,
            "exitCode": None,
            "pid": None,
            "engineVersion": None,
            "outputPath": output_path,
            "spec": spec,
            "argv": list(argv or []),
            "display": display or "",
            "artifacts": [],
            "error": None,
            "progress": None,
            "preview": None,
        }
        atomic_write_json(self._snapshot_path(job_id), snapshot)
        self._log_path(job_id).touch(exist_ok=True)
        with self._lock, self._db() as conn:
            conn.execute(
                "INSERT INTO jobs (id, status, mode, title, created_at, created_epoch, output_path, spec_json, argv_json)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    job_id,
                    "queued",
                    snapshot["mode"],
                    snapshot["title"],
                    created,
                    created_epoch,
                    output_path or "",
                    json.dumps(spec, ensure_ascii=False),
                    json.dumps(list(argv or []), ensure_ascii=False),
                ),
            )
        return self._public(snapshot, include_spec=True)

    def get(self, job_id: str) -> dict[str, Any]:
        job_id = _sanitize_id(job_id)
        # Readers share the writer lock: ``os.replace`` on Windows can make the
        # file briefly unreadable, which surfaced as a spurious 404 while the
        # queue page polled a job that was being updated.
        with self._lock:
            snapshot = read_json(self._snapshot_path(job_id), None)
        if not isinstance(snapshot, dict):
            raise JobError(f"任务不存在：{job_id}", "JOB_NOT_FOUND")
        return self._public(snapshot, include_spec=True)

    def exists(self, job_id: str) -> bool:
        try:
            return self._snapshot_path(job_id).is_file()
        except JobError:
            return False

    def count_queued(self) -> int:
        """Number of queued jobs; used by the local LLM render guard."""
        try:
            with self._lock, self._db() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM jobs WHERE status = 'queued'"
                ).fetchone()
                return int(row["n"] if row is not None else 0)
        except Exception:  # noqa: BLE001 - a broken index must not block prompts
            return 0

    def list(self, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit or 200), 1000))
        rows: list[dict[str, Any]] = []
        with self._lock, self._db() as conn:
            if status:
                cursor = conn.execute(
                    "SELECT * FROM jobs WHERE status = ? ORDER BY created_epoch DESC, created_at DESC, id DESC LIMIT ?",
                    (status, limit),
                )
            else:
                cursor = conn.execute(
                    "SELECT * FROM jobs ORDER BY created_epoch DESC, created_at DESC, id DESC LIMIT ?",
                    (limit,),
                )
            rows = [dict(row) for row in cursor.fetchall()]

        seen = {row["id"] for row in rows}
        items: list[dict[str, Any]] = []
        with self._lock:
            for row in rows:
                snapshot = read_json(self._snapshot_path(row["id"]), None)
                if isinstance(snapshot, dict):
                    items.append(self._public(snapshot, include_spec=False))
                else:
                    items.append(self._public_from_row(row))

        # Rebuild: snapshots on disk that the index lost still show up.
        if len(items) < limit:
            with self._lock:
                paths = sorted(
                    self.root.glob("*/job.json"),
                    key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
                    reverse=True,
                )
                for path in paths:
                    job_id = path.parent.name
                    if job_id in seen or not valid_job_id(job_id):
                        continue
                    snapshot = read_json(path, None)
                    if not isinstance(snapshot, dict):
                        continue
                    if status and str(snapshot.get("status")) != status:
                        continue
                    items.append(self._public(snapshot, include_spec=False))
                    if len(items) >= limit:
                        break

        if len({item["id"] for item in items}) != len(items):
            unique: dict[str, dict[str, Any]] = {}
            for item in items:
                unique.setdefault(item["id"], item)
            items = list(unique.values())
        # Newest first. Jobs created in the same second would otherwise fall back
        # to comparing random uuid suffixes, which is not stable.
        items.sort(key=lambda item: (item.get("createdEpoch") or 0.0, item.get("createdAt") or "", item["id"]), reverse=True)
        return items[:limit]

    # -- mutations -------------------------------------------------------
    def _patch(self, job_id: str, patch: dict[str, Any], columns: dict[str, Any] | None = None) -> dict[str, Any]:
        job_id = _sanitize_id(job_id)
        path = self._snapshot_path(job_id)
        # Read-modify-write must be one critical section: the runner thread and
        # an HTTP thread (cancel) can update the same snapshot concurrently.
        with self._lock:
            snapshot = read_json(path, None)
            if not isinstance(snapshot, dict):
                raise JobError(f"任务不存在：{job_id}", "JOB_NOT_FOUND")
            snapshot.update(patch)
            atomic_write_json(path, snapshot)
            if columns:
                assignments = ", ".join(f"{name} = ?" for name in columns)
                values = [columns[name] for name in columns]
                with self._db() as conn:
                    conn.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", (*values, job_id))
        return snapshot

    def update_plan(
        self,
        job_id: str,
        *,
        argv: list[str],
        display: str,
        aliases: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Persist the final argv once the job's asset paths are known.

        ``aliases`` records the ASCII workspace used when a media or output path
        is non-ASCII (see ``app/pathalias.py``); it is cleared, not carried over,
        when a job needs none.
        """
        patch: dict[str, Any] = {"argv": list(argv or []), "display": display or ""}
        patch["aliases"] = aliases
        snapshot = self._patch(
            job_id,
            patch,
            columns={"argv_json": json.dumps(list(argv or []), ensure_ascii=False)},
        )
        return self._public(snapshot, include_spec=True)

    def mark_started(self, job_id: str, *, pid: int | None, engine_version: str | None) -> dict[str, Any]:
        started = now_iso()
        snapshot = self._patch(
            job_id,
            {"status": "running", "startedAt": started, "pid": pid, "engineVersion": engine_version},
            columns={
                "status": "running",
                "started_at": started,
                "pid": pid,
                "engine_version": engine_version,
            },
        )
        return self._public(snapshot, include_spec=True)

    def set_progress(
        self,
        job_id: str,
        *,
        phase: str,
        step: int | None = None,
        total: int | None = None,
        pct: float | None = None,
    ) -> None:
        self._patch(
            job_id,
            {
                "progress": {
                    "phase": phase,
                    "step": step,
                    "total": total,
                    "pct": pct,
                    "activityAt": now_iso(),
                }
            },
        )

    def set_preview(
        self,
        job_id: str,
        *,
        png: bytes,
        width: int,
        height: int,
        seq: int,
        step: int | None = None,
        total: int | None = None,
        source: str = "",
        transport: str = "",
        fps: int = 0,
    ) -> dict[str, Any]:
        """Store the latest sampling preview and its provenance metadata.

        The PNG is overwritten in place (one frame per job, not a history);
        ``job.json`` gets a small metadata block so a page reload can build the
        image URL without waiting for an SSE event.  ``source`` records whether
        the pixels came from the TAEH3 decoder or the linear projection, and
        ``transport`` whether they arrived as half-blocks or a Kitty image —
        the job detail must not call a linear estimate "实时预览".
        """
        job_id = _sanitize_id(job_id)
        if not png:
            raise JobError("空的预览图", "JOB_PREVIEW_INVALID")
        if not self._snapshot_path(job_id).is_file():
            raise JobError(f"任务不存在：{job_id}", "JOB_NOT_FOUND")
        # ``os.replace`` fails with PermissionError while /api/jobs/{id}/preview
        # is serving the old file on Windows.  At 4 fps that race is common
        # enough to matter, so retry briefly instead of dropping the frame.
        for attempt in range(3):
            try:
                atomic_write_bytes(self.preview_path(job_id), png)
                break
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.02)
        meta = {
            "seq": max(1, int(seq)),
            "step": step,
            "total": total,
            "width": max(1, int(width)),
            "height": max(1, int(height)),
            "source": str(source or ""),
            "transport": str(transport or ""),
            "fps": max(0, int(fps)),
            "at": now_iso(),
        }
        self._patch(job_id, {"preview": meta})
        return meta

    def finish(
        self,
        job_id: str,
        status: str,
        *,
        exit_code: int | None = None,
        error: dict[str, Any] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if status not in {"succeeded", "failed", "cancelled", "interrupted"}:
            raise JobError(f"未知的结束状态：{status}", "JOB_STATUS_INVALID")
        job_id = _sanitize_id(job_id)
        existing = read_json(self._snapshot_path(job_id), None)
        if not isinstance(existing, dict):
            raise JobError(f"任务不存在：{job_id}", "JOB_NOT_FOUND")
        finished = now_iso()
        duration = _duration(existing.get("startedAt"), existing.get("createdAt"))
        patch: dict[str, Any] = {
            "status": status,
            "finishedAt": finished,
            "durationS": duration,
            "exitCode": exit_code,
            "error": error,
        }
        if artifacts is not None:
            patch["artifacts"] = artifacts
        if status == "succeeded":
            patch["progress"] = {**(existing.get("progress") or {}), "pct": 100.0, "phase": "done"}
        snapshot = self._patch(
            job_id,
            patch,
            columns={
                "status": status,
                "finished_at": finished,
                "duration_s": duration,
                "exit_code": exit_code,
                "error_json": json.dumps(error, ensure_ascii=False) if error else None,
            },
        )
        return self._public(snapshot, include_spec=True)

    def cancel(self, job_id: str, *, error: dict[str, Any] | None = None) -> dict[str, Any]:
        job = self.get(job_id)
        if job["status"] not in ACTIVE_STATUSES:
            raise JobError("任务已结束，无法取消", "JOB_NOT_CANCELLABLE")
        return self.finish(job_id, "cancelled", error=error)

    def delete(self, job_id: str) -> bool:
        job_id = _sanitize_id(job_id)
        target = self.job_dir(job_id)
        if not target.exists():
            raise JobError(f"任务不存在：{job_id}", "JOB_NOT_FOUND")
        from .util import remove_tree_safe

        remove_tree_safe(target)
        with self._lock, self._db() as conn:
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        return True

    # -- logs ------------------------------------------------------------
    def append_log(self, job_id: str, stream: str, level: str, line: str) -> int:
        job_id = _sanitize_id(job_id)
        path = self._log_path(job_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        seq = 1
        if path.is_file():
            try:
                seq = sum(1 for _ in path.open("rb")) + 1
            except OSError:
                seq = 1
        record = {
            "seq": seq,
            "stream": stream,
            "level": level,
            "line": line.rstrip("\r\n"),
            "ts": now_iso(),
        }
        with self._lock:
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return seq

    def read_logs(self, job_id: str, *, after: int = 0, limit: int = 500) -> dict[str, Any]:
        job_id = _sanitize_id(job_id)
        path = self._log_path(job_id)
        limit = max(1, min(int(limit or 500), 5000))
        after = max(0, int(after or 0))
        lines: list[dict[str, Any]] = []
        total = 0
        if path.is_file():
            with self._lock:
                with path.open("r", encoding="utf-8", errors="replace") as handle:
                    for raw in handle:
                        total += 1
                        if total <= after:
                            continue
                        if len(lines) >= limit:
                            continue
                        try:
                            lines.append(json.loads(raw))
                        except json.JSONDecodeError:
                            lines.append({"seq": total, "stream": "stdout", "level": "info", "line": raw.rstrip(), "ts": ""})
        return {
            "lines": lines,
            "nextSeq": lines[-1]["seq"] if lines else after,
            "total": total,
        }

    def tail_log_text(self, job_id: str, *, lines: int = 40, max_bytes: int = 64 * 1024) -> str:
        job_id = _sanitize_id(job_id)
        path = self._log_path(job_id)
        if not path.is_file():
            return ""
        try:
            with self._lock, path.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                handle.seek(max(0, size - max_bytes))
                data = handle.read().decode("utf-8", "replace")
        except OSError:
            return ""
        collected: list[str] = []
        for raw in data.splitlines():
            try:
                collected.append(str(json.loads(raw).get("line") or ""))
            except json.JSONDecodeError:
                collected.append(raw)
        return "\n".join(collected[-max(1, lines) :])

    # -- recovery --------------------------------------------------------
    def recover(self) -> list[str]:
        """Mark ``running`` jobs whose process vanished as ``interrupted``."""
        changed: list[str] = []
        with self._lock, self._db() as conn:
            cursor = conn.execute("SELECT id, pid FROM jobs WHERE status = 'running'")
            rows = [dict(row) for row in cursor.fetchall()]
        for row in rows:
            if _pid_alive(row.get("pid")):
                continue
            try:
                self.finish(
                    row["id"],
                    "interrupted",
                    error={
                        "code": "JOB_INTERRUPTED",
                        "message": "任务在上次退出时被中断",
                        "detail": "",
                        "hint": "可以点「重试」用同样的参数重新入队。",
                    },
                )
            except JobError:
                continue
            changed.append(row["id"])
        return changed

    # -- serialization ---------------------------------------------------
    def _public(self, snapshot: dict[str, Any], *, include_spec: bool) -> dict[str, Any]:
        created_at = snapshot.get("createdAt") or ""
        created_epoch = snapshot.get("createdEpoch")
        if not isinstance(created_epoch, (int, float)):
            created_epoch = _epoch_of(created_at)
        data: dict[str, Any] = {
            "id": snapshot.get("id"),
            "status": snapshot.get("status") or "queued",
            "mode": snapshot.get("mode") or "",
            "title": snapshot.get("title") or "",
            "createdAt": created_at,
            "createdEpoch": created_epoch,
            "startedAt": snapshot.get("startedAt"),
            "finishedAt": snapshot.get("finishedAt"),
            "durationS": snapshot.get("durationS"),
            "exitCode": snapshot.get("exitCode"),
            "pid": snapshot.get("pid"),
            "engineVersion": snapshot.get("engineVersion"),
            "outputPath": snapshot.get("outputPath"),
            "artifacts": snapshot.get("artifacts") or [],
            "error": snapshot.get("error"),
            "progress": snapshot.get("progress"),
            "preview": snapshot.get("preview"),
        }
        if include_spec:
            data["spec"] = snapshot.get("spec") or {}
            data["argv"] = snapshot.get("argv") or []
            data["display"] = snapshot.get("display") or ""
            # Execution detail: the ASCII workspace the runner used for a
            # non-ASCII asset/output path. Absent for the normal case.
            data["aliases"] = snapshot.get("aliases")
        return data

    def _public_from_row(self, row: dict[str, Any]) -> dict[str, Any]:
        try:
            error = json.loads(row["error_json"]) if row.get("error_json") else None
        except (TypeError, json.JSONDecodeError):
            error = None
        return {
            "id": row["id"],
            "status": row.get("status") or "queued",
            "mode": row.get("mode") or "",
            "title": row.get("title") or "",
            "createdAt": row.get("created_at") or "",
            "createdEpoch": row.get("created_epoch") or _epoch_of(row.get("created_at")),
            "startedAt": row.get("started_at"),
            "finishedAt": row.get("finished_at"),
            "durationS": row.get("duration_s"),
            "exitCode": row.get("exit_code"),
            "pid": row.get("pid"),
            "engineVersion": row.get("engine_version"),
            "outputPath": row.get("output_path"),
            "artifacts": [],
            "error": error,
            "progress": None,
            "preview": None,
        }


def _epoch_of(created_at: Any) -> float:
    return _utc_epoch(created_at) or 0.0


def _utc_epoch(value: Any) -> float | None:
    """Parse the ``...Z`` timestamps written by :func:`now_iso`.

    ``time.mktime`` treats the struct as *local* time, which silently shifted
    every duration by the timezone offset (8 h in CST). ``calendar.timegm``
    reads it as the UTC value it is.
    """
    text = str(value or "")
    if not text:
        return None
    try:
        return float(calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ")))
    except (ValueError, OverflowError):
        return None


def _duration(started_at: Any, created_at: Any) -> float | None:
    end = time.time()
    start = _utc_epoch(started_at) or _utc_epoch(created_at)
    if start is None:
        return None
    return round(max(0.0, end - start), 3)

"""Resumable model downloads against a Hugging Face compatible endpoint.

Design constraints that matter on a 30 GB transfer over a home connection:

* **Resume, never restart.** Progress lives in ``<incomplete dir>/<id>.part``
  plus a JSON sidecar recording the URL, ETag, expected size and bytes already
  on disk. A restart asks for ``Range: bytes=<done>-``. If the server answers
  ``200`` instead of ``206`` the partial file is discarded — it must not be
  appended to, or the result would be silently corrupt and only fail at SHA256.
* **Verify what we can.** ``Content-Length`` (and the ETag when it is a plain
  MD5) are checked on completion; a manifest SHA256, when present, is verified
  by streaming the finished file. An empty manifest hash means "size only",
  which is recorded as such in the result instead of pretending it was verified.
* **Recoverable errors.** Network drops and 5xx retry with exponential backoff;
  403/404/416 fail fast with an actionable message. Cancel deletes the partial
  file, pause keeps it.
* **Proxy/mirror only affect the child transfers.** Both come from settings and
  are used by this client alone; nothing is written to the environment.
"""

from __future__ import annotations

import errno
import hashlib
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .manifest import ManifestError, download_url
from .util import atomic_write_json, human_bytes, now_iso, read_json, sha256_file

log = logging.getLogger(__name__)

CHUNK = 1 << 20
PART_SUFFIX = ".part"
META_SUFFIX = ".part.json"
STATE_SUFFIX = ".state.json"

RETRYABLE = {408, 425, 429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3
# Seconds a transfer may run before its first byte without treating a pause or
# cancel as authoritative. The dispatch layer creates the worker and then may
# kill it immediately (a cancel racing with thread start); the worker cannot see
# that record yet, so it must not look authoritative while nothing is written.
STARTUP_GRACE_S = 1.0


class DownloadError(Exception):
    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "detail": self.detail}


class DownloadCancelled(DownloadError):
    def __init__(self) -> None:
        super().__init__("MODEL_DOWNLOAD_CANCELLED", "已取消下载")


class DownloadPaused(DownloadError):
    def __init__(self) -> None:
        super().__init__("MODEL_DOWNLOAD_PAUSED", "已暂停下载")


Emit = Callable[[str, dict[str, Any]], None]


def _safe_id(model_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(model_id or ""))[:80] or "model"


def _normalize_proxy(proxy: str | None) -> str:
    """Accept ``host:port`` as ``http://host:port``.

    httpx rejects a scheme-less proxy with ``ValueError: Unknown scheme``, which
    used to escape the downloader's ``httpx.HTTPError`` handler and surface as
    the opaque "下载过程异常" toast.  Users routinely paste ``127.0.0.1:7890``.
    """
    value = str(proxy or "").strip()
    if not value:
        return ""
    if "://" not in value:
        return "http://" + value
    return value


def _client(proxy: str | None, timeout: float):
    import httpx

    value = _normalize_proxy(proxy)
    if value.lower().startswith(("socks4://", "socks4a://", "socks5://", "socks5h://")):
        try:
            import socksio  # noqa: F401  (httpx imports it lazily for SOCKS)
        except ImportError as exc:
            raise DownloadError(
                "MODEL_PROXY_UNSUPPORTED",
                "代理类型不受支持",
                "SOCKS 代理需要 socksio 组件；请改用 http:// 代理，或安装 0.12.1 重打包及之后的版本。",
            ) from exc
    try:
        return httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(timeout, 20.0)),
            follow_redirects=True,
            proxy=value or None,
            headers={"User-Agent": "TelaDesktop/model-downloader"},
        )
    except (ValueError, TypeError) as exc:
        raise DownloadError(
            "MODEL_PROXY_INVALID",
            "代理地址无效",
            f"{exc}；请在设置 → 下载里填写 http://host:port",
        ) from exc


def _etag_md5(value: str) -> str:
    """Return the MD5 inside an ETag, or ``""`` when it is not a plain MD5."""
    text = str(value or "").strip().strip('"')
    if text.lower().startswith("w/"):
        return ""
    return text.lower() if re.fullmatch(r"[0-9a-fA-F]{32}", text) else ""


def _resolve_tail(url: str) -> str:
    """``<repo>/resolve/<rev>/<file>`` part of a hub URL, without the origin.

    Mirrors serve the same artifact under a different host, so resume must key
    on this tail rather than the full URL.
    """
    path = str(url or "").split("?", 1)[0]
    marker = "/resolve/"
    index = path.find(marker)
    if index < 0:
        return path.lower()
    return path[index:].lower().rstrip("/")


def _move_into_place(src: Path, dst: Path) -> None:
    """Move a finished ``.part`` onto the model root, across drives if needed.

    ``os.replace`` cannot rename between volumes: Windows raises
    ``WinError 17`` (ERROR_NOT_SAME_DEVICE) and POSIX raises ``EXDEV``.  The
    download directory lives under the app data root while the model root is
    often another drive, so copy next to the destination first and only then
    rename within that volume — that keeps the final file atomic and leaves the
    ``.part`` intact for a retry if the copy fails.
    """
    try:
        os.replace(src, dst)
        return
    except OSError as exc:
        same_device = getattr(exc, "winerror", None) == 17 or getattr(exc, "errno", None) == errno.EXDEV
        if not same_device:
            raise

    staging = dst.with_name(dst.name + ".incoming")
    try:
        with src.open("rb") as source, staging.open("wb") as sink:
            shutil.copyfileobj(source, sink, CHUNK)
            sink.flush()
            os.fsync(sink.fileno())
        os.replace(staging, dst)
    except BaseException:
        try:
            staging.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    try:
        src.unlink(missing_ok=True)
    except OSError:
        log.debug("could not remove cross-drive partial %s", src)


class ModelDownloader:
    """One resumable download, run on a worker thread by ``ModelDownloadService``."""

    def __init__(
        self,
        *,
        models_root: Path,
        incomplete_dir: Path,
        emit: Emit | None = None,
        cancel: threading.Event | None = None,
        pause: threading.Event | None = None,
        proxy: str = "",
        endpoint: str = "https://huggingface.co",
        timeout: float = 30.0,
        progress_interval: float = 0.5,
    ) -> None:
        self.models_root = Path(models_root)
        self.incomplete_dir = Path(incomplete_dir)
        self.emit = emit
        self.cancel = cancel or threading.Event()
        self.pause = pause or threading.Event()
        self.proxy = proxy
        self.endpoint = endpoint
        self.timeout = timeout
        # Emit at most one progress event per interval; tests set it to 0.
        self.progress_interval = max(float(progress_interval), 0.0)
        # Wall-clock of the last body byte written; used by the dispatch layer to
        # decide whether a signal arrived before the worker could have noticed.
        self._flushed_at = 0.0
        # Set by the supervisor once a concurrency slot is free; standalone
        # use (tests, one-off) starts with the turn already granted.
        self._turn = threading.Event()
        self._turn.set()

    # -- paths -----------------------------------------------------------
    def target_path(self, entry: dict[str, Any]) -> Path:
        return self.models_root / entry["target"] / entry["fileName"]

    def part_path(self, entry: dict[str, Any]) -> Path:
        return self.incomplete_dir / f"{_safe_id(entry['id'])}{PART_SUFFIX}"

    def meta_path(self, entry: dict[str, Any]) -> Path:
        return self.incomplete_dir / f"{_safe_id(entry['id'])}{META_SUFFIX}"

    def state_path(self, entry: dict[str, Any]) -> Path:
        return self.incomplete_dir / f"{_safe_id(entry['id'])}{STATE_SUFFIX}"

    def url(self, entry: dict[str, Any]) -> str:
        return download_url(entry["repo"], entry["file"], entry.get("revision") or "main", self.endpoint)

    # -- introspection ---------------------------------------------------
    def status(self, entry: dict[str, Any]) -> dict[str, Any]:
        """On-disk state of one model: complete / partial / missing."""
        target = self.target_path(entry)
        part = self.part_path(entry)
        expected = int(entry.get("sizeBytes") or 0)
        meta = read_json(self.meta_path(entry), {}) or {}
        if target.is_file():
            size = target.stat().st_size
            # Manifest sizes are approximate, so a completed file is "complete"
            # whenever it exists and is non-empty; the exact mismatch is only
            # reported when the server told us the real size during download.
            total = int(meta.get("totalBytes") or 0)
            matches = bool(size) and (not total or size == total)
            return {
                "state": "complete" if matches else "partial",
                "path": str(target),
                "sizeBytes": size,
                "expectedBytes": expected,
                "bytesDone": size,
                "totalBytes": total or expected,
                "pct": 100.0 if matches else None,
                "partialPath": str(part) if part.is_file() else "",
            }
        if part.is_file():
            done = part.stat().st_size
            total = int(meta.get("totalBytes") or expected or 0)
            pct = round(done * 100.0 / total, 1) if total else None
            return {
                "state": "partial",
                "path": str(target),
                "sizeBytes": 0,
                "expectedBytes": expected,
                "bytesDone": done,
                "totalBytes": total,
                "pct": pct,
                "partialPath": str(part),
            }
        return {
            "state": "missing",
            "path": str(target),
            "sizeBytes": 0,
            "expectedBytes": expected,
            "bytesDone": 0,
            "totalBytes": expected,
            "pct": None,
            "partialPath": "",
        }

    # -- control ---------------------------------------------------------
    def request_pause(self) -> None:
        self.pause.set()

    def request_cancel(self) -> None:
        self.cancel.set()

    def clear_signals(self) -> None:
        """Forget a previous pause/cancel before a fresh attempt."""
        self.pause.clear()
        self.cancel.clear()

    def grant_turn(self) -> None:
        self._turn.set()

    def revoke_turn(self) -> None:
        self._turn.clear()

    def _checkpoint(self) -> None:
        # Cancel wins over pause: a cancelled job must not leave a resumable file.
        if self.cancel.is_set():
            raise DownloadCancelled()
        if self.pause.is_set():
            raise DownloadPaused()

    def wait_turn(self) -> None:
        """Block while the supervisor has this file queued behind others.

        Cancel and pause are honoured while waiting, so a queued file that is
        cancelled never opens a connection.
        """
        while not self._turn.is_set():
            self._checkpoint()
            time.sleep(0.05)
        self._checkpoint()

    # -- transfer --------------------------------------------------------
    def run(self, entry: dict[str, Any]) -> dict[str, Any]:
        entry = dict(entry)
        target = self.target_path(entry)
        part = self.part_path(entry)
        meta_path = self.meta_path(entry)
        url = self.url(entry)
        expected_sha = str(entry.get("sha256") or "").lower()

        if target.is_file() and self._existing_ok(target, entry, expected_sha):
            state = {
                "modelId": entry["id"],
                "state": "complete",
                "pct": 100.0,
                "message": "已存在",
                "path": str(target),
                "verified": "sha256" if expected_sha else "size",
                "updatedAt": now_iso(),
            }
            self._emit(entry, state)
            return state

        # Verify the model root is writable before spending bandwidth.
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            self.incomplete_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise DownloadError("MODEL_TARGET_NOT_WRITABLE", "无法写入模型目录", f"{target.parent}: {exc}") from exc

        self._reset_partial(entry, part, meta_path)

        last_error: Exception | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                return self._transfer(entry, target, part, meta_path, url, expected_sha)
            except DownloadCancelled:
                self._discard(part, meta_path)
                raise
            except DownloadPaused:
                self._persist_state(entry, "paused", "已暂停")
                raise
            except DownloadError as exc:
                # Only transient failures are worth another attempt; a 403/404
                # or a bad hash will fail identically every time.
                if exc.code != "MODEL_DOWNLOAD_FAILED":
                    raise
                last_error = exc
            if attempt < MAX_ATTEMPTS:
                delay = min(2 ** attempt, 8)
                self._emit_state(entry, "retrying", f"网络中断，{delay} 秒后重试（{attempt}/{MAX_ATTEMPTS - 1}）")
                if self._sleep(delay):
                    self._persist_state(entry, "paused", "已暂停")
                    raise DownloadPaused()
        assert last_error is not None
        self._persist_state(entry, "failed", str(last_error))
        raise last_error

    def _existing_ok(self, target: Path, entry: dict[str, Any], expected_sha: str) -> bool:
        try:
            if target.stat().st_size <= 0:
                return False
        except OSError:
            return False
        meta = read_json(self.meta_path(entry), {}) or {}
        total = int(meta.get("totalBytes") or 0)
        if total and target.stat().st_size != total:
            return False
        if expected_sha:
            try:
                return sha256_file(target) == expected_sha
            except OSError:
                return False
        return True

    def _sleep(self, seconds: float) -> bool:
        """Sleep in short slices so cancel/pause stay responsive. Returns bool(paused)."""
        deadline = time.time() + seconds
        while time.time() < deadline:
            self._checkpoint()
            time.sleep(0.1)
        return False

    def _consume(self, resp, handle, *, entry: dict[str, Any], total: int, base: int) -> int:
        """Stream a response body into ``handle``; return the bytes received.

        A ``http.client`` read can hand back several 64 KiB blocks at once, so
        write failures are handled here as well as around the loop: callers
        must still see a clean :class:`DownloadError`.
        """
        received = base
        # Nothing has been written yet beyond ``base``. A dispatcher (or whoever
        # calls ``run``) both creates this thread and may kill it — waiting a
        # moment for the caller's state record is therefore worthwhile: once any
        # byte is written, the transfer is committed and must finish.
        started_at = time.time()
        last_tick = time.time()
        last_bytes = received
        last_emit = 0.0
        for chunk in resp.iter_bytes(chunk_size=CHUNK):
            handle.write(chunk)
            received += len(chunk)
            self._flushed_at = time.time()
            now = time.time()
            if now - last_emit >= self.progress_interval:
                elapsed = max(now - last_tick, 0.001)
                speed = int((received - last_bytes) / elapsed)
                last_tick, last_bytes = now, received
                last_emit = now
                pct = round(received * 100.0 / total, 1) if total else None
                self._emit_state(
                    entry,
                    "running",
                    f"{human_bytes(received)} / {human_bytes(total) if total else '?'}",
                    pct,
                    bytesDone=received,
                    totalBytes=total,
                    speedBps=speed,
                )
            if received == base:
                deadline = min(started_at + STARTUP_GRACE_S, now + STARTUP_GRACE_S)
                while time.time() < deadline:
                    self._checkpoint()
                    time.sleep(0.02)
            self._checkpoint()
        return received

    def _reset_partial(self, entry: dict[str, Any], part: Path, meta_path: Path) -> bool:
        """Drop a partial file that belongs to a different artifact.

        ``run`` is the only entry point and ``_transfer`` trusts whatever bytes
        are in ``.part``; this check runs *before* that trust is granted. The
        sidecar records the resolved URL, so a repo/revision change is caught
        here instead of splicing two files together (a hub mirror keeps the same
        ``/resolve/...`` tail and is therefore still resumable).
        """
        if not part.is_file():
            return False
        meta = read_json(meta_path, {}) or {}
        previous = str(meta.get("url") or "")
        if previous and _resolve_tail(previous) != _resolve_tail(self.url(entry)):
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                meta_path.unlink(missing_ok=True)
            except OSError:
                log.debug("could not remove stale download metadata %s", meta_path)
            log.info("discarded partial for %s: source changed", entry.get("id"))
            return True
        return False

    def _transfer(
        self,
        entry: dict[str, Any],
        target: Path,
        part: Path,
        meta_path: Path,
        url: str,
        expected_sha: str,
    ) -> dict[str, Any]:
        import httpx

        self._checkpoint()
        meta = read_json(meta_path, {}) or {}
        # Any bytes already on disk came from this artifact: ``run`` wiped the
        # partial when the source changed, so whatever is there is resumable.
        try:
            existing = part.stat().st_size if part.is_file() else 0
        except OSError:
            existing = 0
        if not existing:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass

        headers = {"Range": f"bytes={existing}-"} if existing else {}
        started = time.time()
        base_done = existing
        last_emit = 0.0
        total = int(meta.get("totalBytes") or entry.get("sizeBytes") or 0)
        etag = str(meta.get("etag") or "")

        self._emit_state(entry, "running", "连接中…" if not existing else f"续传 {human_bytes(existing)}…")
        try:
            with _client(self.proxy, self.timeout) as client:
                with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code == 416 and existing:
                        # The partial file is already past the end: drop it and
                        # fail as transient so the retry starts from zero.
                        part.unlink(missing_ok=True)
                        raise DownloadError(
                            "MODEL_DOWNLOAD_FAILED", "续传位置无效，已丢弃临时文件", "HTTP 416"
                        )
                    if resp.status_code not in (200, 206):
                        raise self._http_error(resp.status_code, entry)
                    length = int(resp.headers.get("Content-Length") or 0)
                    resumed = bool(existing) and resp.status_code == 206
                    if not resumed:
                        existing = 0
                        base_done = 0
                    total = (existing + length) if length else int(entry.get("sizeBytes") or 0)
                    etag = str(resp.headers.get("ETag") or etag or "")
                    atomic_write_json(
                        meta_path,
                        {
                            "modelId": entry["id"],
                            "url": url,
                            "etag": etag,
                            "totalBytes": total,
                            "updatedAt": now_iso(),
                        },
                    )
                    with part.open("ab" if resumed else "wb") as handle:
                        # Bytes that did arrive must survive a mid-stream abort,
                        # so each one is written and buffered before the
                        # pause/cancel check (``_consume``) — otherwise a paused
                        # transfer would forget its progress and start over.
                        self._consume(resp, handle, entry=entry, total=total, base=existing)
                        handle.flush()
                        os.fsync(handle.fileno())
        except (DownloadCancelled, DownloadPaused):
            # The chunk loop flushes after every write, so the bytes already on
            # disk are the resume point; run() keeps or deletes them.
            raise
        except DownloadError:
            raise
        except OSError as exc:
            # A write failure (disk full, path gone) is not retryable as-is.
            raise DownloadError("MODEL_TARGET_NOT_WRITABLE", "写入模型文件失败", str(exc)) from exc
        except httpx.HTTPError as exc:
            # Keep .part so the next attempt resumes instead of re-downloading.
            raise DownloadError("MODEL_DOWNLOAD_FAILED", "下载中断", str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - surface the real cause, never "内部异常"
            # Anything else (proxy parser, SOCKS support, a future httpx change)
            # must still be a DownloadError: the service maps unknown exceptions
            # to the opaque "下载过程异常" message.
            raise DownloadError(
                "MODEL_DOWNLOAD_INTERNAL",
                f"下载失败（{type(exc).__name__}）",
                f"{type(exc).__name__}: {exc}",
            ) from exc

        size = part.stat().st_size
        if total and size != total:
            raise DownloadError(
                "MODEL_DOWNLOAD_HTTP",
                "文件大小与服务器声明不一致",
                f"收到 {size} 字节，期望 {total} 字节",
            )

        self._emit_state(entry, "verifying", "校验中…", 100.0, bytesDone=size, totalBytes=total or size)
        verified = "size"
        etag_md5 = _etag_md5(etag)
        if expected_sha:
            digest = sha256_file(part)
            if digest != expected_sha:
                self._discard_meta(meta_path)
                part.unlink(missing_ok=True)
                raise DownloadError(
                    "MODEL_HASH_MISMATCH",
                    "SHA256 校验失败，已删除下载内容",
                    f"期望 {expected_sha}，实际 {digest}",
                )
            verified = "sha256"
        elif etag_md5:
            digest = hashlib.md5()
            with part.open("rb") as handle:
                for chunk in iter(lambda: handle.read(CHUNK), b""):
                    digest.update(chunk)
            if digest.hexdigest() != etag_md5:
                self._discard_meta(meta_path)
                part.unlink(missing_ok=True)
                raise DownloadError(
                    "MODEL_HASH_MISMATCH",
                    "MD5（ETag）校验失败，已删除下载内容",
                    f"期望 {etag_md5}，实际 {digest.hexdigest()}",
                )
            verified = "md5"

        self._checkpoint()
        try:
            _move_into_place(part, target)
        except OSError as exc:
            # Cross-drive copy can fail on a full/locked target volume; keep
            # the .part so the next attempt resumes instead of re-downloading.
            raise DownloadError(
                "MODEL_TARGET_NOT_WRITABLE",
                "无法写入模型文件",
                f"{target}: {exc}",
            ) from exc
        # The metadata file is only resume bookkeeping. Another thread (a
        # ``status()`` poll, or the next attempt's ``_reset_partial``) may still
        # hold it open, and Windows then refuses the unlink with ``PermissionError``
        # — which used to escape ``_transfer`` entirely and mark a *successful*
        # download as crashed. Failing to remove it is harmless: the target file
        # already exists, so ``status()`` reports "complete" regardless.
        self._discard_meta(meta_path)
        elapsed = max(time.time() - started, 0.001)
        speed = int((size - base_done) / elapsed) if size > base_done else 0
        state = {
            "modelId": entry["id"],
            "state": "complete",
            "pct": 100.0,
            "message": "下载完成",
            "path": str(target),
            "sizeBytes": size,
            "bytesDone": size,
            "totalBytes": total or size,
            "speedBps": speed,
            "verified": verified,
            "updatedAt": now_iso(),
        }
        self._emit(entry, state)
        log.info("model %s downloaded (%s, verified=%s)", entry["id"], human_bytes(size), verified)
        return state

    def _http_error(self, status: int, entry: dict[str, Any]) -> DownloadError:
        if status == 403:
            return DownloadError(
                "MODEL_DOWNLOAD_HTTP",
                "服务器拒绝访问（403）",
                "该仓库可能需要先在 Hugging Face 接受许可或提供访问令牌。",
            )
        if status == 404:
            return DownloadError(
                "MODEL_DOWNLOAD_HTTP",
                "文件不存在（404）",
                f"{entry.get('repo')}: {entry.get('file')} —— 检查镜像地址、revision，或上游是否改名。",
            )
        if status in RETRYABLE:
            return DownloadError("MODEL_DOWNLOAD_FAILED", f"下载失败（HTTP {status}），稍后重试")
        return DownloadError("MODEL_DOWNLOAD_HTTP", f"下载失败（HTTP {status}）")

    # -- bookkeeping -----------------------------------------------------
    def _discard_meta(self, meta_path: Path) -> None:
        """Best-effort removal of the resume metadata.

        Never raises: on Windows the file can still be open in another thread, and
        a failed cleanup must not turn a finished download into a failure.
        """
        try:
            meta_path.unlink(missing_ok=True)
        except OSError:
            log.debug("could not remove download metadata %s", meta_path)

    def _discard(self, part: Path, meta_path: Path) -> None:
        for path in (part, meta_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _persist_state(self, entry: dict[str, Any], state: str, message: str) -> None:
        try:
            _write_state(self.state_path(entry), entry["id"], state, message)
        except OSError:
            # A locked/removed incomplete dir must not turn a clean failure (or
            # a pause) into the opaque "下载过程异常" path.
            log.debug("could not persist download state for %s", entry.get("id"))

    def _emit(self, entry: dict[str, Any], payload: dict[str, Any]) -> None:
        if self.emit:
            try:
                self.emit("model.download.state", {**payload, "modelId": entry["id"]})
            except Exception:
                log.exception("model download event emit failed")

    def _emit_state(
        self,
        entry: dict[str, Any],
        state: str,
        message: str,
        pct: float | None = None,
        **extra: Any,
    ) -> None:
        payload: dict[str, Any] = {
            "modelId": entry["id"],
            "label": entry.get("label") or entry["id"],
            "role": entry.get("role") or "",
            "state": state,
            "message": message,
            "pct": pct,
            "updatedAt": now_iso(),
        }
        payload.update(extra)
        self._emit(entry, payload)


def _write_state(path: Path, model_id: str, state: str, message: str) -> None:
    try:
        atomic_write_json(path, {"modelId": model_id, "state": state, "message": message, "updatedAt": now_iso()})
    except OSError:
        log.warning("failed to persist download state for %s", model_id)


def read_download_state(path: Path) -> dict[str, Any]:
    data = read_json(path, {})
    return data if isinstance(data, dict) else {}


__all__ = [
    "DownloadCancelled",
    "DownloadError",
    "DownloadPaused",
    "ManifestError",
    "ModelDownloader",
    "read_download_state",
]

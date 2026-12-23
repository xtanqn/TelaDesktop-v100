"""Resumable single-file downloads shared by the engine and tool installers.

The engine used to own this loop. Keeping one implementation means Range
semantics, ``.part`` recovery and cancellation behave identically for tela,
llama.cpp and FFmpeg downloads.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable

from .util import human_bytes, sha256_file

Progress = Callable[[str, str, float | None, dict[str, Any]], None]


class FetchError(Exception):
    """A download failure with a stable machine-readable code."""

    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


def download_file(
    url: str,
    dest: Path,
    *,
    proxy: str | None = None,
    headers: dict[str, str] | None = None,
    expected_sha256: str = "",
    expected_size: int = 0,
    cancel: Any | None = None,
    progress: Progress | None = None,
    client_factory: Callable[[], Any] | None = None,
    timeout: float = 60.0,
) -> int:
    """Download ``url`` to ``dest``, resuming ``.part`` when possible.

    Returns the final size. A failed SHA256 check deletes the partial file so a
    retry cannot silently reuse a corrupt prefix.
    """
    import httpx

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    existing = part.stat().st_size if part.is_file() else 0
    request_headers = dict(headers or {})
    if existing:
        request_headers["Range"] = f"bytes={existing}-"
    started = time.time()
    last_emit = 0.0

    def emit(phase: str, message: str, pct: float | None, **extra: Any) -> None:
        if progress:
            progress(phase, message, pct, extra)

    def client() -> Any:
        if client_factory:
            return client_factory()
        return httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            proxy=proxy or None,
            headers=headers or {},
        )

    try:
        with client() as http:
            with http.stream("GET", url, headers=request_headers) as resp:
                if resp.status_code == 416 and existing:
                    part.unlink(missing_ok=True)
                    return download_file(
                        url,
                        dest,
                        proxy=proxy,
                        headers=headers,
                        expected_sha256=expected_sha256,
                        expected_size=expected_size,
                        cancel=cancel,
                        progress=progress,
                        client_factory=client_factory,
                        timeout=timeout,
                    )
                if resp.status_code not in (200, 206):
                    raise FetchError(
                        "FETCH_HTTP",
                        f"下载失败（HTTP {resp.status_code}）",
                        (resp.text or "")[:500],
                    )
                append = existing > 0 and resp.status_code == 206
                mode = "ab" if append else "wb"
                if not append:
                    existing = 0
                length = int(resp.headers.get("Content-Length") or 0)
                total = (existing + length) if length else int(expected_size or 0)
                received = existing
                with part.open(mode) as handle:
                    for chunk in resp.iter_bytes(chunk_size=1 << 20):
                        if cancel is not None and cancel.is_set():
                            raise FetchError("FETCH_CANCELLED", "已取消下载")
                        handle.write(chunk)
                        received += len(chunk)
                        now = time.time()
                        if now - last_emit >= 0.35:
                            last_emit = now
                            elapsed = max(now - started, 0.001)
                            speed = int((received - existing) / elapsed)
                            pct = round(received * 100.0 / total, 1) if total else None
                            emit(
                                "download",
                                f"下载中 {human_bytes(received)}"
                                + (f" / {human_bytes(total)}" if total else ""),
                                pct,
                                receivedBytes=received,
                                totalBytes=total,
                                speedBps=speed,
                            )
    except FetchError:
        raise
    except httpx.HTTPError as exc:
        raise FetchError("FETCH_OFFLINE", "下载时网络中断", str(exc)) from exc

    if expected_sha256:
        actual = sha256_file(part)
        if actual.lower() != expected_sha256.lower():
            part.unlink(missing_ok=True)
            raise FetchError(
                "FETCH_HASH_MISMATCH",
                "下载文件校验失败（SHA256 不匹配）",
                f"expected {expected_sha256}, got {actual}",
            )
    os.replace(part, dest)
    size = dest.stat().st_size
    emit("download", "下载完成", 100.0, receivedBytes=size, totalBytes=size)
    return size

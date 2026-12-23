"""Local HTTP server for download tests (Range / ETag / fault injection).

``httpx`` is the downloader's client, so a real server on 127.0.0.1 exercises the
same code path a real hub does — Range resume, 206 vs 200, ETag, 404/403 and
dropped connections — without any network access or large fixture files.
"""

from __future__ import annotations

import hashlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeHub:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.requests: list[dict[str, object]] = []
        self.support_range = True
        self.status_override: int | None = None
        self.etag_mode = "md5"  # "md5" | "opaque" | "none"
        self.drop_after: int | None = None  # close the connection mid-body
        self.throttle: float = 0.0  # seconds to sleep between body chunks
        self.drop_times = 0
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    # -- lifecycle -------------------------------------------------------
    def __enter__(self) -> "FakeHub":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()

    @property
    def endpoint(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://127.0.0.1:{port}"

    def add(self, path: str, data: bytes) -> str:
        self.files[path] = data
        return hashlib.md5(data).hexdigest()

    # -- server ----------------------------------------------------------
    def _handler(self):
        hub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):  # noqa: D401 - silence access log
                return

            def do_GET(self):  # noqa: N802 - http.server API
                path = self.path.split("?", 1)[0]
                range_header = self.headers.get("Range")
                hub.requests.append({"path": path, "range": range_header})
                if hub.status_override is not None:
                    self.send_response(hub.status_override)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                data = hub.files.get(path)
                if data is None:
                    body = b"not found"
                    self.send_response(404)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                start = 0
                status = 200
                if range_header and range_header.startswith("bytes=") and hub.support_range:
                    raw = range_header[len("bytes="):].split("-", 1)[0]
                    try:
                        start = int(raw)
                    except ValueError:
                        start = 0
                    if start >= len(data):
                        self.send_response(416)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    status = 206
                body = data[start:]
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Accept-Ranges", "bytes" if hub.support_range else "none")
                if hub.etag_mode == "md5":
                    self.send_header("ETag", '"%s"' % hashlib.md5(data).hexdigest())
                elif hub.etag_mode == "opaque":
                    self.send_header("ETag", '"opaque-version-1"')
                self.end_headers()
                if hub.drop_after is not None and hub.drop_times > 0:
                    hub.drop_times -= 1
                    # Keep-alive shutdown so the client sees an incomplete body
                    # (a full close can drop the segment before the client reads
                    # it, leaving an empty partial file and nothing to resume).
                    self.wfile.write(body[: hub.drop_after])
                    self.wfile.flush()
                    import socket

                    # httpx discards whatever was buffered when the stream dies,
                    # so give it a moment to consume the truncated body first.
                    time.sleep(0.25)
                    self.connection.shutdown(socket.SHUT_WR)
                    self.close_connection = True
                    return
                if hub.throttle:
                    # Pause a moment before the body so the client is blocked in
                    # a read and can observe a pause request mid-transfer. A
                    # byte-by-byte trickle is useless here: Nagle + delayed ACK
                    # coalesce it into rare 1 MiB reads (~500 s for 200 KB).
                    time.sleep(hub.throttle)
                    self.wfile.write(body)
                    return
                self.wfile.write(body)

        return Handler

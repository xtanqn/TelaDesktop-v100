"""Storyboards persisted as one JSON file per board under ``config/storyboards``.

The same layout and tolerance as :mod:`app.drafts`: ids validated, atomic
writes, a size ceiling, and corrupt files skipped by ``list()`` instead of
breaking the page. A separate module rather than a ``DraftStore`` subclass
because a storyboard is a shot list *plus* the full render spec: it is listed by
shot count, and ``save()`` always forces ``mode = "storyboard"``.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from .spec import MAX_STORYBOARD_SHOTS, SpecError, prepare_spec
from .util import atomic_write_json, now_iso, read_json

STORYBOARD_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
# Windows reserves these device names for any extension. ``COM1``-``COM9`` and
# ``LPT1``-``LPT9`` are all reserved, not just the first four.
RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
    # Route segments under ``/api/storyboards/``. A board saved with one of these
    # ids would be created but could never be fetched: the fixed route wins the
    # match. They are not plausible user ids, so reserve them outright.
    "limits",
    "import",
    "preflight",
    "submit",
}
MAX_STORYBOARD_BYTES = 2 * 1024 * 1024


class StoryboardError(ValueError):
    """A user-correctable storyboard problem."""

    def __init__(self, message: str, code: str = "STORYBOARD_INVALID") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def valid_storyboard_id(value: Any) -> bool:
    text = str(value or "")
    if not STORYBOARD_ID_RE.match(text):
        return False
    return text.split(".")[0].lower() not in RESERVED


def _sanitize_id(value: Any) -> str:
    if not valid_storyboard_id(value):
        raise StoryboardError(f"故事板标识不合法：{value}", "STORYBOARD_ID_INVALID")
    return str(value)


# Second + millisecond is *not* enough on its own: two saves inside the same
# millisecond produce the same id, and the "retry if the path exists" guard would
# just spin on the same generator. A process-wide counter makes every id handed
# out in this process distinct by construction; the on-disk check in ``save()``
# covers boards left by an earlier run.
_ID_COUNTER = itertools.count(1)
_ID_LOCK = threading.Lock()


def new_storyboard_id() -> str:
    """``sb-YYYYMMDD-HHMMSS-mmm-NNN``: readable, and unique within the process."""
    with _ID_LOCK:
        seq = next(_ID_COUNTER)
    now = time.time()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    return f"sb-{stamp}-{int(now * 1000) % 1000:03d}-{seq % 1000:03d}"


def _sort_key(entry: dict[str, Any], path: Path) -> tuple[float, str]:
    """Prefer the stored epoch; fall back to mtime for hand-written boards."""
    raw = entry.get("savedAtEpoch")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw), path.stem
    try:
        return path.stat().st_mtime, path.stem
    except OSError:
        return 0.0, path.stem


def _shot_count(entry: dict[str, Any]) -> int:
    spec = entry.get("spec") if isinstance(entry.get("spec"), dict) else {}
    storyboard = spec.get("storyboard") if isinstance(spec.get("storyboard"), dict) else {}
    shots = storyboard.get("shots")
    return len(shots) if isinstance(shots, list) else 0


class StoryboardStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _path(self, storyboard_id: str) -> Path:
        return self.root / f"{_sanitize_id(storyboard_id)}.json"

    def list(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for path in self.root.glob("*.json"):
            if not valid_storyboard_id(path.stem):
                continue
            raw = read_json(path, None)
            if not isinstance(raw, dict) or not isinstance(raw.get("spec"), dict):
                continue
            items.append(
                {
                    "id": path.stem,
                    "title": str(raw.get("title") or path.stem),
                    "shotCount": _shot_count(raw),
                    "createdAt": str(raw.get("createdAt") or ""),
                    "updatedAt": str(raw.get("updatedAt") or ""),
                    "_sort": _sort_key(raw, path),
                }
            )
        items.sort(key=lambda item: item["_sort"], reverse=True)
        for item in items:
            item.pop("_sort", None)
        return items

    def load(self, storyboard_id: str) -> dict[str, Any]:
        path = self._path(storyboard_id)
        raw = read_json(path, None)
        if not isinstance(raw, dict) or not isinstance(raw.get("spec"), dict):
            raise StoryboardError(f"故事板不存在或已损坏：{storyboard_id}", "STORYBOARD_NOT_FOUND")
        spec = raw["spec"]
        storyboard = spec.get("storyboard") if isinstance(spec.get("storyboard"), dict) else {}
        shots = storyboard.get("shots")
        return {
            "id": path.stem,
            "title": str(raw.get("title") or path.stem),
            "shots": shots if isinstance(shots, list) else [],
            "spec": spec,
            "shotCount": len(shots) if isinstance(shots, list) else 0,
            "createdAt": str(raw.get("createdAt") or ""),
            "updatedAt": str(raw.get("updatedAt") or ""),
        }

    def save(
        self,
        storyboard_id: str | None,
        title: str,
        shots: Any,
        spec: Any,
    ) -> dict[str, Any]:
        """Normalize before writing, so everything on disk is renderable.

        The board is always stored as an inline shot list: ``source`` is forced to
        ``inline`` and ``filePath`` cleared, which is what
        ``command.stored_storyboard_path`` reads as "render from these shots"
        instead of a stale external shots file.
        """
        if not isinstance(shots, list):
            raise StoryboardError("shots 必须是数组", "STORYBOARD_SPEC_INVALID")
        if len(shots) > MAX_STORYBOARD_SHOTS:
            shots = shots[:MAX_STORYBOARD_SHOTS]
        base: dict[str, Any] = dict(spec) if isinstance(spec, dict) else {}
        base["mode"] = "storyboard"
        storyboard = base.get("storyboard")
        base["storyboard"] = {
            **(storyboard if isinstance(storyboard, dict) else {}),
            "source": "inline",
            "filePath": "",
            "shots": shots,
        }
        try:
            normalized, _issues = prepare_spec(base)
        except SpecError as exc:
            raise StoryboardError(exc.message, "STORYBOARD_SPEC_INVALID") from exc

        if storyboard_id:
            clean_id = _sanitize_id(storyboard_id)
        else:
            # The counter already makes this unique in-process; the existence
            # check only rules out a board left behind by an earlier run.
            clean_id = new_storyboard_id()
            while (self.root / f"{clean_id}.json").exists():
                clean_id = new_storyboard_id()
        path = self._path(clean_id)

        existing = read_json(path, None) if path.is_file() else None
        if not isinstance(existing, dict):
            existing = {}
        stamp = now_iso()
        payload = {
            "schema": 1,
            "id": clean_id,
            "title": (title or "").strip() or str(existing.get("title") or "") or clean_id,
            "spec": normalized,
            "createdAt": str(existing.get("createdAt") or "") or stamp,
            "updatedAt": stamp,
            "savedAtEpoch": time.time(),
        }
        # Measure the file that will actually be written: ``title`` shares this
        # document, and a multi-megabyte title used to sail past a ceiling that
        # only counted the normalized spec. The bytes must match
        # ``atomic_write_json`` exactly — it writes ``indent=2`` in text mode, so
        # on Windows every ``\n`` becomes ``\r\n`` and a measurement of the LF
        # form undercounts the file by one byte per line. A board just under the
        # limit was therefore written just over it, and
        # ``/api/storyboards/import`` (which checks the file size) refused a board
        # the app had written itself.
        try:
            text = json.dumps(payload, ensure_ascii=False, indent=2)
            written = text.replace("\n", os.linesep) if os.linesep != "\n" else text
            encoded = written.encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise StoryboardError(f"故事板内容无法序列化：{exc}", "STORYBOARD_SPEC_INVALID") from exc
        if len(encoded) > MAX_STORYBOARD_BYTES:
            raise StoryboardError(
                f"故事板内容过大（{len(encoded) // 1024} KB，上限 {MAX_STORYBOARD_BYTES // 1024 // 1024} MB）",
                "STORYBOARD_TOO_LARGE",
            )

        atomic_write_json(path, payload)
        return self.load(clean_id)

    def delete(self, storyboard_id: str) -> bool:
        path = self._path(storyboard_id)
        if not path.is_file():
            raise StoryboardError(f"故事板不存在：{storyboard_id}", "STORYBOARD_NOT_FOUND")
        path.unlink()
        return True

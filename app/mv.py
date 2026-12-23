"""MV project storage under ``<data_root>/mv/<projectId>/``.

An MV project is not a storyboard: it owns song inputs, a generated shot JSON,
per-shot render state and intermediate media.  The JSON document stays small
(paths and statuses only); videos and audio slices live beside it.  Writes are
atomic and serialized by one process-wide lock because the render thread and
HTTP handlers update the same document.
"""

from __future__ import annotations

import itertools
import json
import math
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .mv_prompt import MAX_MV_SHOTS, SHOT_KEY_RE, parse_time_ms
from .spec import FRAMES_PER_SECOND, frames_for_duration
from .util import atomic_write_json, now_iso, read_json

MV_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
RESERVED_IDS = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
    "options",
    "projects",
    "storyboard",
    "preview",
    "render",
    "stop",
    "merge",
    "status",
}
MAX_PROJECT_BYTES = 4 * 1024 * 1024
SHOT_STATUSES = {
    "pending",
    "queued",
    "rendering",
    "succeeded",
    "failed",
    "cancelled",
    "interrupted",
}
PROJECT_STATUSES = {"confirmed", "rendering", "stopped", "done", "failed"}

DEFAULT_RENDER: dict[str, Any] = {
    "checkpoint": "",
    "quantDit": "int8",
    "aspect": "16:9",
    "megapixels": 0.5,
    "lora": "",
    "sampler": "euler",
    "steps": 8,
    "selfLift": {"enabled": True, "stage1Steps": 5, "scale": 2.0},
    "locked": False,
}

_ID_COUNTER = itertools.count(1)
_ID_LOCK = threading.Lock()


class MvError(ValueError):
    """A user-correctable MV problem; the API maps ``code`` to an envelope."""

    def __init__(self, message: str, code: str = "MV_INVALID", detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


def valid_mv_id(value: Any) -> bool:
    text = str(value or "")
    if not MV_ID_RE.match(text):
        return False
    return text.split(".")[0].lower() not in RESERVED_IDS


def _sanitize_id(value: Any) -> str:
    if not valid_mv_id(value):
        raise MvError(f"MV 项目标识不合法：{value}", "MV_ID_INVALID")
    return str(value)


def new_mv_id() -> str:
    with _ID_LOCK:
        seq = next(_ID_COUNTER)
    now = time.time()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    return f"mv-{stamp}-{int(now * 1000) % 1000:03d}-{seq % 1000:03d}"


def shot_frames(duration_s: float) -> tuple[int, int]:
    """Return ``(generation_frames, keep_frames)`` for one shot.

    ``duration < 14`` generates ``floor(duration) + 1`` seconds; longer shots
    cap at 15 seconds.  The generation length is then rounded up onto the H3
    ``5 + 17k`` grid.  The kept length is the literal requirement:
    ``ceil(duration * 24)`` frames.
    """
    try:
        duration = float(duration_s)
    except (TypeError, ValueError, OverflowError):
        raise MvError("分镜时长不合法", "MV_SHOT_DURATION_INVALID") from None
    if not math.isfinite(duration) or duration <= 0:
        raise MvError("分镜时长必须大于 0", "MV_SHOT_DURATION_INVALID")
    if duration > 15.0 + 1e-6:
        raise MvError(f"分镜时长 {duration:.3f}s 超过 15s 上限", "MV_SHOT_TOO_LONG")
    generate_seconds = math.floor(duration) + 1 if duration < 14 else 15
    generation = frames_for_duration(generate_seconds)
    keep = int(math.ceil(duration * FRAMES_PER_SECOND - 1e-9))
    if generation < keep:
        base = max(5, keep)
        generation = base + (5 - base % 17) % 17
    return generation, keep


def shots_from_storyboard(storyboard: Any) -> list[dict[str, Any]]:
    """Derive the mutable per-shot records from the confirmed shot JSON."""
    if not isinstance(storyboard, dict) or not storyboard:
        raise MvError("分镜数据为空", "MV_STORYBOARD_EMPTY")
    entries: list[tuple[int, dict[str, Any]]] = []
    for key, value in storyboard.items():
        match = SHOT_KEY_RE.match(str(key))
        if not match:
            continue
        if not isinstance(value, dict):
            raise MvError(f"分镜 {key} 不是对象", "MV_STORYBOARD_INVALID")
        entries.append((int(match.group(1)), value))
    entries.sort(key=lambda item: item[0])
    if not entries or len(entries) > MAX_MV_SHOTS:
        raise MvError(
            f"分镜数量必须在 1..{MAX_MV_SHOTS} 之间",
            "MV_STORYBOARD_INVALID",
        )
    shots: list[dict[str, Any]] = []
    previous_end: int | None = None
    for index, (number, value) in enumerate(entries, start=1):
        start = parse_time_ms(value.get("start_time"))
        end = parse_time_ms(value.get("end_time"))
        if start is None or end is None or end <= start:
            raise MvError(f"第 {number} 镜的起止时间不合法", "MV_STORYBOARD_INVALID")
        if index == 1 and start != 0:
            raise MvError("首个分镜必须从 00:00.000 开始", "MV_STORYBOARD_INVALID")
        if previous_end is not None and start != previous_end:
            raise MvError(f"第 {number} 镜与上一镜不连续", "MV_STORYBOARD_INVALID")
        duration = (end - start) / 1000.0
        generation, keep = shot_frames(duration)
        shots.append(
            {
                "index": number,
                "startMs": start,
                "endMs": end,
                "durationS": round(duration, 3),
                "genFrames": generation,
                "keepFrames": keep,
                "prompt": str(value.get("prompt") or ""),
                "status": "pending",
                "jobId": "",
                "audioPath": "",
                "rawPath": "",
                "videoPath": "",
                "error": "",
                "attempts": 0,
                "startedAt": "",
                "finishedAt": "",
            }
        )
        previous_end = end
    return shots


def _merge_render(raw: Any) -> dict[str, Any]:
    render = dict(DEFAULT_RENDER)
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key in {"selfLift"} and isinstance(value, dict):
                render["selfLift"] = {**DEFAULT_RENDER["selfLift"], **value}
            elif key in DEFAULT_RENDER:
                render[key] = value
    return render


class MvStore:
    """JSON-per-project store; media lives in the same project directory."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._lock = threading.RLock()

    def project_dir(self, project_id: str) -> Path:
        return self.root / _sanitize_id(project_id)

    def project_path(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "project.json"

    def media_dir(self, project_id: str, *parts: str) -> Path:
        path = self.project_dir(project_id).joinpath(*parts)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def list(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for path in self.root.glob("*/project.json"):
            if not valid_mv_id(path.parent.name):
                continue
            raw = read_json(path, None)
            if not isinstance(raw, dict):
                continue
            inputs = raw.get("inputs") if isinstance(raw.get("inputs"), dict) else {}
            shots = raw.get("shots") if isinstance(raw.get("shots"), list) else []
            items.append(
                {
                    "id": path.parent.name,
                    "title": str(raw.get("title") or inputs.get("songName") or path.parent.name),
                    "songName": str(inputs.get("songName") or ""),
                    "singerName": str(inputs.get("singerName") or ""),
                    "status": str(raw.get("status") or ""),
                    "shotCount": len(shots),
                    "finishedShots": sum(
                        1 for shot in shots if isinstance(shot, dict) and shot.get("status") == "succeeded"
                    ),
                    "updatedAt": str(raw.get("updatedAt") or ""),
                    "createdAt": str(raw.get("createdAt") or ""),
                    "_sort": float(raw.get("savedAtEpoch") or 0.0),
                }
            )
        items.sort(key=lambda item: item["_sort"], reverse=True)
        for item in items:
            item.pop("_sort", None)
        return items

    def load(self, project_id: str) -> dict[str, Any]:
        path = self.project_path(project_id)
        with self._lock:
            raw = read_json(path, None)
        if not isinstance(raw, dict) or not isinstance(raw.get("shots"), list):
            raise MvError(f"MV 项目不存在或已损坏：{project_id}", "MV_NOT_FOUND")
        return raw

    def create(
        self,
        *,
        inputs: Any,
        storyboard: Any,
        render: Any = None,
    ) -> dict[str, Any]:
        payload_inputs = self._clean_inputs(inputs)
        shots = shots_from_storyboard(storyboard)
        project_id = new_mv_id()
        while self.project_dir(project_id).exists():
            project_id = new_mv_id()
        stamp = now_iso()
        payload = {
            "schema": 1,
            "id": project_id,
            "title": payload_inputs["songName"] or project_id,
            "inputs": payload_inputs,
            "storyboard": storyboard,
            "render": _merge_render(render),
            "shots": shots,
            "final": {
                "status": "pending",
                "path": "",
                "concatPath": "",
                "videoDurationS": 0,
                "audioDurationS": 0,
                "error": "",
            },
            "status": "confirmed",
            "createdAt": stamp,
            "updatedAt": stamp,
            "savedAtEpoch": time.time(),
        }
        self._write(payload)
        return payload

    def save(self, project: Any) -> dict[str, Any]:
        if not isinstance(project, dict):
            raise MvError("MV 项目数据必须是对象", "MV_INVALID")
        project_id = _sanitize_id(project.get("id"))
        existing = read_json(self.project_path(project_id), None)
        if not isinstance(existing, dict):
            existing = {}
        payload = dict(project)
        payload["schema"] = 1
        payload["id"] = project_id
        payload["createdAt"] = str(existing.get("createdAt") or payload.get("createdAt") or now_iso())
        payload["updatedAt"] = now_iso()
        payload["savedAtEpoch"] = time.time()
        if not isinstance(payload.get("shots"), list):
            raise MvError("MV 项目缺少 shots", "MV_INVALID")
        for shot in payload["shots"]:
            if not isinstance(shot, dict) or str(shot.get("status") or "") not in SHOT_STATUSES:
                raise MvError("分镜状态不合法", "MV_INVALID")
        if str(payload.get("status") or "") not in PROJECT_STATUSES:
            raise MvError("项目状态不合法", "MV_INVALID")
        self._write(payload)
        return payload

    def update(
        self,
        project_id: str,
        mutator: Callable[[dict[str, Any]], dict[str, Any] | None],
    ) -> dict[str, Any]:
        """Read-modify-write under the store lock."""
        with self._lock:
            project = self.load(project_id)
            changed = mutator(project)
            if isinstance(changed, dict):
                project = changed
            return self.save(project)

    def delete(self, project_id: str) -> bool:
        directory = self.project_dir(project_id)
        with self._lock:
            if not directory.is_dir():
                raise MvError(f"MV 项目不存在：{project_id}", "MV_NOT_FOUND")
            shutil.rmtree(directory)
        return True

    def _write(self, payload: dict[str, Any]) -> None:
        project_id = _sanitize_id(payload.get("id"))
        try:
            text = json.dumps(payload, ensure_ascii=False, indent=2)
            written = text.replace("\n", os.linesep) if os.linesep != "\n" else text
            encoded = written.encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise MvError(f"MV 项目无法序列化：{exc}", "MV_INVALID") from exc
        if len(encoded) > MAX_PROJECT_BYTES:
            raise MvError(
                f"MV 项目数据过大（{len(encoded) // 1024} KB，上限 "
                f"{MAX_PROJECT_BYTES // 1024 // 1024} MB）",
                "MV_TOO_LARGE",
            )
        with self._lock:
            atomic_write_json(self.project_path(project_id), payload)

    def _clean_inputs(self, raw: Any) -> dict[str, Any]:
        data = raw if isinstance(raw, dict) else {}
        audio_path = str(data.get("audioPath") or "").strip()
        image_path = str(data.get("imagePath") or "").strip()
        song_name = str(data.get("songName") or "").strip()
        if not audio_path:
            raise MvError("请选择歌曲音频文件", "MV_AUDIO_REQUIRED")
        if not image_path:
            raise MvError("请选择歌手形象参考图", "MV_SINGER_IMAGE_REQUIRED")
        if not song_name:
            raise MvError("歌名不能为空", "MV_SONG_NAME_REQUIRED")
        try:
            duration = float(data.get("durationS"))
        except (TypeError, ValueError, OverflowError):
            duration = 0.0
        if not math.isfinite(duration) or duration <= 0:
            raise MvError("歌曲时长不合法", "MV_AUDIO_DURATION_INVALID")
        return {
            "audioPath": audio_path,
            "imagePath": image_path,
            "songName": song_name,
            "singerName": str(data.get("singerName") or "").strip() or "网络歌手",
            "style": str(data.get("style") or "").strip(),
            "lyrics": str(data.get("lyrics") or ""),
            "durationS": round(duration, 3),
        }

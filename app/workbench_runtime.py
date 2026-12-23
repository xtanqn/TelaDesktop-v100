"""Workbench hot-start runtime.

The V100 engine's ``tela serve`` keeps DiT/VAE/text-encoder weights resident
across requests. This module adapts the desktop workbench Spec to the engine's
``/v1/videos`` API and computes a model fingerprint that decides when the
resident process must be restarted.

Design rules:

* Cold ``tela render`` remains the default; hot start is explicit.
* The runtime never starts a process implicitly. The caller (JobRunner) asks
  for a resident engine through ``ensure_ready`` only after the user enabled
  the workbench hot-start option.
* A mode that cannot be represented by ``/v1/videos`` is rejected with a clear
  error instead of silently falling back to cold start.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import time
from pathlib import Path
from typing import Any, Callable

import httpx

from .command import format_lora, format_latent_upscaler
from .serve import ServeManager, ServeError

HOT_MODES = {"t2v", "i2v", "fl2va-keyframes", "ref2va-multi", "pih3-fast"}
# Fallback only; runtime normally reads the shared ``serve.port`` setting.
HOT_START_PORT = 8765


def can_hot_start_mode(mode: str) -> bool:
    """Whether a workbench mode can be represented by /v1/videos."""
    return str(mode or "") in HOT_MODES


class WorkbenchRuntimeError(Exception):
    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


def _as_data_url(path: str | Path) -> str:
    target = Path(path)
    mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    raw = target.read_bytes()
    encoded = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def model_fingerprint(spec: dict[str, Any], gpu_key: str = "") -> str:
    """Fingerprint settings that change engine loads or the bound GPU."""
    model = spec.get("model") or {}
    quant = spec.get("quant") or {}
    memory = spec.get("memory") or {}
    payload = {
        "checkpoint": str(model.get("checkpoint") or ""),
        "preset": str(model.get("preset") or ""),
        "loras": [
            [str(item.get("path") or ""), item.get("strength"), str(item.get("mode") or "")]
            for item in (model.get("loras") or [])
            if isinstance(item, dict) and str(item.get("path") or "")
        ],
        "textEncoder": str(model.get("textEncoder") or ""),
        "videoVae": str(model.get("videoVae") or ""),
        "videoVaeDecode": str(model.get("videoVaeDecode") or ""),
        "audioVae": str(model.get("audioVae") or ""),
        "dit": str(quant.get("dit") or ""),
        "text": str(quant.get("text") or ""),
        "attnDense": str(quant.get("attn-dense") or ""),
        "vaeVideoDec": str(quant.get("vae-video-dec") or ""),
        "vramBudget": str(memory.get("vramBudget") or ""),
        "spark": bool((spec.get("accel") or {}).get("spark")),
        "gpu": str(gpu_key or ""),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def serve_options_from_spec(spec: dict[str, Any], *, port: int = HOT_START_PORT) -> dict[str, Any]:
    """Build ServeManager options from a workbench Spec."""
    model = spec.get("model") or {}
    quant = spec.get("quant") or {}
    memory = spec.get("memory") or {}
    options: dict[str, Any] = {
        "checkpoint": str(model.get("checkpoint") or ""),
        "preset": str(model.get("preset") or ""),
        "port": int(port),
        "crf": int((spec.get("output") or {}).get("crf") or 16),
        "pixFmt": str((spec.get("output") or {}).get("pixFmt") or "yuv420p"),
        "preloadCodecs": True,
        "quant": ",".join(f"{key}={value}" for key, value in quant.items() if value),
        "loras": [
            {
                "path": str(item.get("path") or ""),
                "strength": item.get("strength"),
                "mode": str(item.get("mode") or ""),
            }
            for item in (model.get("loras") or [])
            if isinstance(item, dict) and str(item.get("path") or "")
        ],
        "textEncoder": str(model.get("textEncoder") or ""),
        "videoVae": str(model.get("videoVae") or ""),
        "videoVaeDecode": str(model.get("videoVaeDecode") or ""),
        "audioVae": str(model.get("audioVae") or ""),
        "extraArgs": ["--spark", "on"]
        if not str(model.get("profile") or "") and (spec.get("accel") or {}).get("spark")
        else [],
        "lan": False,
        "lanConfirmed": False,
        "vramBudget": str(memory.get("vramBudget") or ""),
    }
    return options


def video_payload_from_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Translate a supported workbench Spec into a /v1/videos request body."""
    mode = str(spec.get("mode") or "")
    if mode not in HOT_MODES:
        raise WorkbenchRuntimeError(
            "HOT_MODE_UNSUPPORTED",
            f"当前生成模式 {mode} 不支持常驻热启动",
            "支持：文生视频、单图动画、首尾帧、多参考、pi-H3 快速；故事板/refmod/replay 请使用冷启动。",
        )
    prompt = str((spec.get("prompt") or {}).get("text") or "").strip()
    if not prompt:
        raise WorkbenchRuntimeError("HOT_PROMPT_MISSING", "常驻热启动任务缺少提示词")
    out = spec.get("output") or {}
    sampling = spec.get("sampling") or {}
    payload: dict[str, Any] = {
        "prompt": prompt,
        "size": f"{int(out.get('width') or 0)}x{int(out.get('height') or 0)}",
        "frames": int(out.get("frames") or 0),
        "seed": int(out.get("seed") or -1),
        "steps": int(sampling.get("steps") or 0),
        "sampler": str(sampling.get("sampler") or ""),
        "cfg": sampling.get("cfg"),
        "shift": str(sampling.get("shift") or ""),
        "audio": str((spec.get("audio") or {}).get("mode") or "none"),
        "pix_fmt": str(out.get("pixFmt") or "yuv420p"),
        "crf": int(out.get("crf") or 16),
    }
    payload = {key: value for key, value in payload.items() if value not in (None, "", 0)}
    refs: list[str] = []
    for item in spec.get("refs") or []:
        path = str(item.get("path") or "") if isinstance(item, dict) else str(item)
        if path and Path(path).is_file():
            refs.append(_as_data_url(path))
    if refs:
        payload["refs"] = refs
    for key in ("firstFrame", "lastFrame"):
        value = str(spec.get(key) or "")
        if value and Path(value).is_file():
            payload[key] = _as_data_url(value)
    if sampling.get("knots"):
        payload["knots"] = str(sampling["knots"])
    # SelfLift / two-stage latent upscale. parse_spec_json() accepts arbitrary
    # key=value entries and apply_spec_field() routes latent-upscaler through the
    # H3 option parser, so the same CLI token works in /v1/videos options.
    options = list(payload.get("options") or [])
    spectral = str(sampling.get("spectral") or "").strip().lower()
    if spectral in {"on", "speed"}:
        # Request-level option: changing Spectral does not require restarting
        # the resident serve process.
        options.append(f"spectral={spectral}")
    latent_upscaler = format_latent_upscaler(spec)
    if latent_upscaler:
        options.append(f"latent-upscaler={latent_upscaler}")
    if options:
        payload["options"] = options
    return payload


class WorkbenchRuntime:
    """Own the workbench's resident engine requests."""

    def __init__(
        self,
        serve: ServeManager,
        *,
        port: int = HOT_START_PORT,
        port_provider: Callable[[], int] | None = None,
        gpu_key_provider: Callable[[], str] | None = None,
    ) -> None:
        self.serve = serve
        self.port = int(port)
        self._port_provider = port_provider
        self.gpu_key_provider = gpu_key_provider or (lambda: "")
        self._active_fingerprint = ""

    def _configured_port(self) -> int:
        """Current shared serve port, read fresh on every hot-start decision."""
        if self._port_provider is not None:
            try:
                value = int(self._port_provider())
            except (TypeError, ValueError):
                value = 0
            if 1 <= value <= 65535:
                return value
        return self.port if 1 <= self.port <= 65535 else HOT_START_PORT

    @property
    def fingerprint(self) -> str:
        return self._active_fingerprint

    def status(self) -> dict[str, Any]:
        state = self.serve.status()
        port = int(state.get("port") or self._configured_port())
        return {
            "enabled": True,
            "state": state.get("state"),
            "owner": state.get("owner"),
            "ready": bool(state.get("ready")),
            "port": port,
            "url": str(state.get("url") or f"http://127.0.0.1:{port}"),
            "logPath": str(state.get("logPath") or ""),
            "fingerprint": self._active_fingerprint,
            "checkpoint": str(state.get("checkpoint") or ""),
            "error": state.get("error"),
        }

    def ensure_ready(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Ensure the single shared serve process is ready for this Spec.

        The same process also serves the manual /api/serve page and external HTTP
        clients. Workbench hot start only supplies the initial model parameters
        when it starts that process; it does not create a second server. The port
        is read from the shared ``serve.port`` setting on every call so edits in
        the Service page apply to the next hot-start job without restarting the app.
        """
        fingerprint = model_fingerprint(spec, gpu_key=self.gpu_key_provider())
        port = self._configured_port()
        status = self.serve.status()
        if (
            status.get("ready")
            and int(status.get("port") or 0) == port
            and str(status.get("fingerprint") or "") == fingerprint
        ):
            self.port = port
            self._active_fingerprint = fingerprint
            return self.status()
        if status.get("running"):
            try:
                self.serve.stop(reason="serve model fingerprint or port changed")
            except Exception as exc:  # noqa: BLE001 - start will surface the real failure
                log_debug("hot-start stop failed", exc)
        self.port = port
        options = serve_options_from_spec(spec, port=port)
        self.serve.start(options, wait=True, owner="workbench", fingerprint=fingerprint)
        status = self.serve.status()
        if not status.get("ready"):
            raise WorkbenchRuntimeError(
                "HOT_START_FAILED",
                "常驻引擎未能就绪",
                str(status.get("error") or status.get("logPath") or ""),
            )
        self.port = int(status.get("port") or port)
        self._active_fingerprint = fingerprint
        return self.status()

    def stop(self) -> dict[str, Any]:
        self._active_fingerprint = ""
        return self.serve.stop(reason="workbench hot start disabled")

    def request(self, method: str, path: str, *, body: dict[str, Any] | None = None, timeout: float = 30.0) -> Any:
        url = f"http://127.0.0.1:{self.port}{path}"
        try:
            with httpx.Client(trust_env=False, timeout=timeout) as client:
                response = client.request(method, url, json=body)
        except Exception as exc:  # noqa: BLE001
            raise WorkbenchRuntimeError("HOT_HTTP_FAILED", "无法连接常驻引擎", str(exc)) from exc
        if response.status_code >= 400:
            raise WorkbenchRuntimeError(
                "HOT_HTTP_ERROR",
                f"常驻引擎返回 HTTP {response.status_code}",
                response.text[:500],
            )
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return response.content

    def create_video(self, spec: dict[str, Any]) -> str:
        payload = video_payload_from_spec(spec)
        created = self.request("POST", "/v1/videos", body=payload, timeout=60.0)
        job_id = str((created or {}).get("id") or "")
        if not job_id:
            raise WorkbenchRuntimeError("HOT_CREATE_FAILED", "常驻引擎没有返回任务 id", str(created)[:500])
        return job_id

    def video_status(self, job_id: str) -> dict[str, Any]:
        data = self.request("GET", f"/v1/videos/{job_id}")
        return data if isinstance(data, dict) else {}

    def read_new_log(self, offset: int = 0) -> tuple[str, int]:
        """Read complete new lines from the shared serve log.

        The resident server owns one log file. Workbench jobs mirror newly
        written lines into their own run.log so the queue detail is useful;
        only complete lines are consumed, leaving a partial tail for the next
        poll.
        """
        path_text = str(self.serve.status().get("logPath") or "")
        if not path_text:
            return "", offset
        path = Path(path_text)
        try:
            if not path.is_file():
                return "", offset
            size = path.stat().st_size
            if size < offset:
                offset = 0
            with path.open("rb") as handle:
                handle.seek(offset)
                data = handle.read()
        except OSError:
            return "", offset
        end = data.rfind(b"\n")
        if end < 0:
            return "", offset
        consumed = data[: end + 1]
        return consumed.decode("utf-8", "replace"), offset + len(consumed)

    def download_video(self, job_id: str, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        url = f"http://127.0.0.1:{self.port}/v1/videos/{job_id}/content"
        try:
            with httpx.Client(trust_env=False, timeout=600.0) as client:
                with client.stream("GET", url) as response:
                    if response.status_code >= 400:
                        raise WorkbenchRuntimeError(
                            "HOT_DOWNLOAD_FAILED",
                            f"下载成片失败 HTTP {response.status_code}",
                        )
                    with destination.open("wb") as handle:
                        for chunk in response.iter_bytes():
                            handle.write(chunk)
        except WorkbenchRuntimeError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise WorkbenchRuntimeError("HOT_DOWNLOAD_FAILED", "下载成片失败", str(exc)) from exc
        return destination

    def delete_video(self, job_id: str) -> None:
        try:
            self.request("DELETE", f"/v1/videos/{job_id}", timeout=10.0)
        except WorkbenchRuntimeError:
            pass


def log_debug(message: str, detail: str) -> None:
    # Keep this module logging-free for easy testing; callers can surface detail.
    _ = message, detail

"""User settings persisted as JSON under the data root."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from . import paths
from .hardware import detect_gpu
from .util import atomic_write_json, read_json

DEFAULT_SETTINGS: dict[str, Any] = {
    "schema": 1,
    "paths": {
        "models": "",
        "comfyui": "",
        "cache": "",
        "output": "",
    },
    "engine": {
        "keepZip": False,
        # GPU selection is the single source of truth for every tela child
        # process. ``auto`` prefers sm70/V100; ``manual`` pins one device by
        # UUID / PCI bus id / nvidia-smi index.
        "gpuSelection": "auto",
        "gpuSelectionKey": "",
        "gpuUuid": "",
        "gpuPciBusId": "",
        "gpuIndex": None,
    },
    "workbench": {
        # Explicit opt-in: no resident tela process is started unless the user
        # enables hot start in the workbench. Hot start shares ``serve.port``
        # with the manual tela serve console (single source of truth).
        "hotStart": False,
    },
    "modelDefaults": {
        # User-pinned assets from the Assets page. Explicit spec/profile values
        # and per-page selections always override these. Minimal generation
        # reads the same defaults; lora / latent_upscaler cover its optional
        # acceleration and SelfLift models.
        "diffusion": "",
        "text_encoder": "",
        "vae": "",
        "videoVaeDecode": "",
        "audioVae": "",
        "lora": "",
        "latent_upscaler": "",
    },
    "tools": {
        # Explicit overrides; empty means "detect global, then managed".
        "llamaPath": "",
        "ffmpegPath": "",
        "preferManaged": False,
    },
    "download": {
        "mirror": "huggingface",
        "proxy": "",
    },
    "serve": {
        # Port the service console offers by default. The engine may be started
        # on another port per run; this is only the form's initial value.
        "port": 8765,
        # LAN listening is opt-in and still requires a per-start confirmation.
        "allowLan": False,
    },
    "promptAssistant": {
        "provider": "off",
        "cloud": {
            "baseUrl": "",
            "model": "",
            "temperature": 0.6,
            "maxTokens": 4096,
            "timeoutS": 180,
        },
        "local": {
            "binaryPath": "",
            "modelPath": "",
            "mmprojPath": "",
            "ctxSize": 32768,
            # Thinking/reasoning models can spend the whole output budget before
            # emitting a final answer. Prompt compilation wants the answer, so
            # this is opt-in and off by default.
            "enableThinking": False,
            "gpuLayers": 99,
            "idleMinutes": 10,
            "unloadBeforeRender": True,
            "useMmproj": False,
            "extraArgs": [],
        },
        "vision": {
            # Reference-asset understanding. Cloud needs an image-capable model;
            # local needs llama-server started with --mmproj.
            "enabled": True,
            "model": "",
            "videoFrames": 6,
            "maxImageEdge": 1280,
            "timeoutS": 120,
        },
        "defaults": {
            "durationSeconds": 5,
            "shots": 1,
            "language": "en",
            "fullGuide": True,
        },
    },
    "ui": {
        "theme": "dark",
        "language": "zh-CN",
        # Check GitHub for a newer engine once when the app starts.
        "checkOnStart": True,
        # Check GitHub for a newer Tela Desktop build once when the app starts.
        # Independent from the engine check: the client and tela ship separately.
        "checkAppUpdate": True,
        # Restore the last visited page on launch. Off keeps `overview`.
        "startPage": "overview",
        # Keep Windows awake only while a render is running. Off by default.
        "preventSleep": False,
        # Show a Windows notification when a job finishes while the window is
        # not focused. The in-app toast covers the focused case.
        "notify": True,
        # Decode tela's terminal HUD into a low-resolution sampling preview in
        # the job detail.  The HUD is emitted anyway for step progress; this
        # only controls whether the runner spends CPU turning it into PNG.
        "samplingPreview": True,
        # ``standard`` keeps the terminal preview at 90x90 (scale 3);
        # ``high`` uses the engine maximum (scale 4, about 120x120).
        "samplingPreviewQuality": "standard",
        # How the engine ships preview pixels: ``ansi`` = truecolor half-block
        # rows (~160x90, works everywhere), ``kitty`` = base64 RGB images
        # (~512x288, sharper, more pipe traffic).  Kitty needs the engine to
        # advertise it and ``NO_COLOR`` to stay unset for that child.
        "samplingPreviewTransport": "ansi",
    },
    "library": {
        # Write a `<name>.json` sidecar next to every indexed artefact (E05).
        "sidecar": True,
    },
}


def _deep_merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def detect_comfyui() -> str:
    for candidate in paths.comfyui_candidates():
        if candidate.is_dir():
            return str(candidate)
    return ""


def normalize_comfy_models_path(path: Path) -> Path:
    """Mirror the engine's ``normalize_comfy_models`` path-shape handling.

    Accept either the models directory itself, a ComfyUI root containing
    ``models/``, or a parent containing ``ComfyUI/models/``. A path that already
    has role directories is left untouched. Absolute lexically-resolved form
    keeps symlink/junction aliases deterministic.
    """
    try:
        path = path.resolve()
    except OSError:
        path = Path(os.path.abspath(str(path)))
    for sub in ("diffusion_models", "text_encoders", "vae", "loras"):
        try:
            if (path / sub).is_dir():
                return path
        except OSError:
            pass
    for sub in (Path("models"), Path("ComfyUI") / "models"):
        try:
            if (path / sub).is_dir():
                return path / sub
        except OSError:
            pass
    return path


def _path_identity(path: Path) -> str:
    """Case-insensitive canonical identity for dedupe (follows symlinks)."""
    try:
        resolved = str(path.resolve())
    except OSError:
        resolved = str(path)
    return os.path.normcase(resolved).rstrip("\\/")


class SettingsStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.settings_path()
        self._data = self._load()

    def _load(self) -> dict:
        raw = read_json(self.path, None)
        if not isinstance(raw, dict):
            raw = {}
        return _deep_merge(DEFAULT_SETTINGS, raw)

    def reload(self) -> dict:
        self._data = self._load()
        return self._data

    @property
    def data(self) -> dict:
        return self._data

    def save(self) -> None:
        atomic_write_json(self.path, self._data)

    def update(self, patch: dict) -> dict:
        self._data = _deep_merge(self._data, patch or {})
        self._data["schema"] = 1
        self.save()
        return self._data

    def section(self, name: str) -> dict:
        """Return one settings section, never None (unknown sections are empty)."""
        value = self._data.get(name)
        return value if isinstance(value, dict) else {}

    # -- resolved paths -------------------------------------------------
    def models_dir(self) -> Path:
        value = str(self._data.get("paths", {}).get("models") or "").strip()
        return Path(value).expanduser() if value else paths.home_models_dir()

    def comfyui_dir(self) -> Path | None:
        value = str(self._data.get("paths", {}).get("comfyui") or "").strip()
        if value.lower() in {"off", "none"}:
            return None
        if value:
            return normalize_comfy_models_path(Path(value).expanduser())
        detected = detect_comfyui()
        return normalize_comfy_models_path(Path(detected)) if detected else None

    def comfyui_configured(self) -> Path | None:
        """The ComfyUI root the user pinned, ignoring auto-detection.

        Auto-detection only feeds the settings-page suggestion; merging a
        detected tree into the catalog behind the user's back would make the
        model list depend on whatever happens to live in ``~/ComfyUI``. The
        configured path is normalized the same way the engine does it.
        """
        value = str(self._data.get("paths", {}).get("comfyui") or "").strip()
        if not value or value.lower() in {"off", "none"}:
            return None
        return normalize_comfy_models_path(Path(value).expanduser())

    def model_roots(self) -> list[Path]:
        """Roots the model catalog scans, primary (writable) first.

        The engine searches every configured root (``TELA_MODELS`` and
        ``COMFYUI_MODELS``) for top-level role files, including fixed-name
        assets such as the text encoder and video VAE. Dedupe by resolved path
        so a symlink/junction pointing at the primary root does not create a
        second logical root.
        """
        roots: list[Path] = []
        seen: set[str] = set()
        for candidate in (self.models_dir(), self.comfyui_configured()):
            if candidate is None:
                continue
            key = _path_identity(candidate)
            if key in seen:
                continue
            seen.add(key)
            roots.append(candidate)
        return roots

    def cache_dir(self) -> Path:
        value = str(self._data.get("paths", {}).get("cache") or "").strip()
        path = Path(value).expanduser() if value else paths.install_root() / "output" / "temp"
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return path

    def output_dir(self) -> Path:
        value = str(self._data.get("paths", {}).get("output") or "").strip()
        path = Path(value).expanduser() if value else paths.install_root() / "output"
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return path

    def input_dir(self) -> Path:
        path = self.output_dir().parent / "input"
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return path

    def gpu_selection(self) -> dict[str, Any]:
        engine = self.section("engine")
        return {
            "gpuSelection": engine.get("gpuSelection") or "auto",
            "gpuSelectionKey": engine.get("gpuSelectionKey") or "",
            "gpuUuid": engine.get("gpuUuid") or "",
            "gpuPciBusId": engine.get("gpuPciBusId") or "",
            "gpuIndex": engine.get("gpuIndex"),
        }

    def active_gpu_index(self) -> int | None:
        """Resolve the configured GPU to an nvidia-smi index for this process."""
        try:
            gpu = detect_gpu(self.gpu_selection())
        except Exception:  # pragma: no cover - probing is best effort
            return None
        return gpu.index if gpu.present else None

    def env_for_engine(self) -> dict[str, str]:
        env = {
            "TELA_MODELS": str(self.models_dir()),
            "TELA_CACHE": str(self.cache_dir()),
            "TELA_OUTPUT_DIR": str(self.output_dir()),
        }
        # The preview transport is an env decision, not a flag: tela picks Kitty
        # graphics from TELA_PREVIEW_PROTO, but it refuses Kitty whenever
        # NO_COLOR is set.  Pin ANSI otherwise so a terminal that exports
        # TERM_PROGRAM=WezTerm cannot inject APC blobs into the log pipe.
        if self.sampling_preview_enabled() and self.sampling_preview_transport() == "kitty":
            env["TELA_PREVIEW_PROTO"] = "kitty"
        else:
            env["NO_COLOR"] = "1"
            env["TELA_PREVIEW_PROTO"] = "ansi"
        # Managed tools are not on the user's system PATH. Pass them explicitly
        # to every child (tela, doctor, ffprobe) so a one-click install works
        # without a restart or an environment edit.
        tool_dirs = self.tool_path_dirs()
        if tool_dirs:
            current = os.environ.get("PATH", "")
            parts = [str(directory) for directory in tool_dirs]
            if current:
                parts.append(current)
            env["PATH"] = os.pathsep.join(parts)
        # Bind every tela child to one physical GPU. CUDA remaps the selected
        # card to logical device 0, so tela's default --device 0 is enough.
        gpu_index = self.active_gpu_index()
        if gpu_index is not None:
            env["CUDA_VISIBLE_DEVICES"] = str(gpu_index)
        comfy = self.comfyui_configured()
        if comfy:
            env["COMFYUI_MODELS"] = str(comfy)
        proxy = str(self._data.get("download", {}).get("proxy") or "").strip()
        if proxy:
            env["HTTP_PROXY"] = proxy
            env["HTTPS_PROXY"] = proxy
        return env

    def tool_path_dirs(self) -> list[Path]:
        """Directories that must precede ``PATH`` for managed tools.

        Explicit file overrides contribute their parent directory; managed
        installs contribute ``tools/ffmpeg/bin`` and the highest
        ``tools/llama/<build>``. Missing directories are skipped so the value is
        safe to use before/after an install.
        """
        tools = self.section("tools")
        candidates: list[Path] = []

        def add(path: Path | None) -> None:
            if path is None:
                return
            try:
                if path.is_dir():
                    candidates.append(path)
            except OSError:
                return

        for key, managed in (
            ("ffmpegPath", paths.ffmpeg_bin_dir()),
            ("llamaPath", None),
        ):
            raw = str(tools.get(key) or "").strip()
            if raw:
                override = Path(raw).expanduser()
                add(override.parent if override.suffix else override)
            if managed is not None:
                add(managed)

        # CUDA runtime DLLs are shipped next to TelaDesktop.exe. Put the app dir
        # on PATH after explicit tool overrides so existing tool precedence is
        # preserved, while bundled tela.exe can still resolve them.
        add(paths.app_dir())

        llama_root = paths.llama_tools_dir()
        try:
            builds = [
                child
                for child in llama_root.iterdir()
                if (child / "llama-server.exe").is_file()
            ]
        except OSError:
            builds = []
        if builds:
            add(max(builds, key=lambda child: child.name.lower()))

        # Dedupe while keeping order.
        result: list[Path] = []
        seen: set[str] = set()
        for candidate in candidates:
            token = str(candidate).rstrip("\\/").lower()
            if token in seen:
                continue
            seen.add(token)
            result.append(candidate)
        return result

    def public(self) -> dict:
        gpu_comfy = self.comfyui_configured()
        return {
            "settings": self._data,
            "resolved": {
                "models": str(self.models_dir()),
                "comfyui": str(gpu_comfy) if gpu_comfy else "",
                "comfyuiDetected": detect_comfyui(),
                "cache": str(self.cache_dir()),
                "output": str(self.output_dir()),
                "dataRoot": str(paths.data_root()),
                "settingsPath": str(self.path),
                "logsPath": str(paths.logs_dir()),
                "engineRoot": str(paths.engine_root()),
            },
            "env": self.env_for_engine(),
        }

    def engine_env(self) -> dict[str, str]:
        return self.env_for_engine()

    def keep_engine_zip(self) -> bool:
        """Whether a successful engine install should keep its downloaded zip."""
        return bool(self.section("engine").get("keepZip", False))

    def prevent_sleep(self) -> bool:
        """Whether a running render should keep Windows out of system sleep."""
        return bool(self.section("ui").get("preventSleep", False))

    def sidecar_enabled(self) -> bool:
        """Whether indexed artefacts get a ``<name>.json`` sidecar (E05)."""
        return bool(self.section("library").get("sidecar", True))

    def notify_enabled(self) -> bool:
        """Whether finished jobs may raise a Windows notification (D10)."""
        return bool(self.section("ui").get("notify", True))

    def sampling_preview_enabled(self) -> bool:
        """Whether the runner should decode tela's HUD into a preview PNG."""
        return bool(self.section("ui").get("samplingPreview", True))

    def sampling_preview_quality(self) -> str:
        """``standard`` (scale 3) or ``high`` (scale 4); unknown falls back."""
        value = str(self.section("ui").get("samplingPreviewQuality") or "").strip().lower()
        return "high" if value == "high" else "standard"

    def sampling_preview_transport(self) -> str:
        """``ansi`` (half-block HUD) or ``kitty`` (base64 RGB APC)."""
        value = str(self.section("ui").get("samplingPreviewTransport") or "").strip().lower()
        return "kitty" if value == "kitty" else "ansi"

    def preview_scale(self, *, transport: str | None = None) -> str:
        """Value for ``--preview-scale``.

        Even when previews are disabled the HUD must stay on: it is what carries
        ``step n/m``.  The smallest scale keeps that progress stream cheap.

        Kitty images cap their long edge at ``256 * scale``, so the two
        transports need different scales to land near the same payload budget:
        ANSI uses 3/4 (~120/160 px wide), Kitty uses 2/3 (512/768 px edge).
        """
        if not self.sampling_preview_enabled():
            return "0.5"
        transport = transport or self.sampling_preview_transport()
        high = self.sampling_preview_quality() == "high"
        if transport == "kitty":
            return "3" if high else "2"
        return "4" if high else "3"

    def serve_port(self) -> int:
        """Default port for the ``tela serve`` console (UI form initial value)."""
        try:
            port = int(self.section("serve").get("port") or 8765)
        except (TypeError, ValueError):
            return 8765
        return port if 1 <= port <= 65535 else 8765

    def serve_allow_lan(self) -> bool:
        """Whether the service console may bind a LAN address at all."""
        return bool(self.section("serve").get("allowLan", False))


def ensure_user_dirs(settings: SettingsStore) -> None:
    for directory in (
        settings.models_dir(),
        settings.cache_dir(),
        settings.output_dir(),
    ):
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    if os.name != "nt":
        return

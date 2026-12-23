"""Parse tela's progress lines.

The upstream tool's TTY HUD redraws progress via stderr when not redirected.
In the desktop app the HUD is sanitized into plain text before parsing; its
explicit ``step n/m`` token is still the best available progress signal, while
bare percentages are ignored because they are redraw artifacts and jump.
"""

from __future__ import annotations

import re
from typing import Any

_STEP_RE = re.compile(r"\bstep\s+(\d+)\s*/\s*(\d+)", re.I)
_FRAME_RE = re.compile(r"\bframe\s+(\d+)\s*/\s*(\d+)", re.I)
# A bare percentage in the ANSI HUD is a rendering artifact of the TTY preview,
# not a machine-readable progress event. Do not treat it as job progress.

_ERROR_HINTS = (
    "error",
    "traceback",
    "exception",
    "failed",
    "failure",
    "fatal",
    " oom",
    "out of memory",
    "abort",
)
_WARN_HINTS = ("warn", "warning", "deprecated")
_DEBUG_HINTS = ("debug", "trace:", "verbose")

# Stage lines observed from real tela 0.4.27 output. They carry no percentage;
# they only let the queue label what the job is doing during the long stretch
# before the first ``step n/m`` line.
_STAGE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("loading", re.compile(r"\bloading\b|self-contained|weights\b|resident \(", re.I)),
    ("encoding", re.compile(r"^text_encoder\b|\bstages\b.*prompt_ms|\bencode\b.*\bms\b|text_weights\b", re.I)),
    ("decoding", re.compile(r"\bdecode video_vae\b|\bdecode_ms\b", re.I)),
    ("saving", re.compile(r"^saved\b|\b→ .*\.(mp4|png|webm)\b", re.I)),
)


def stage_of(line: str) -> str | None:
    """Best-effort phase for a line without a step/percentage token."""
    text = str(line or "")
    if not text.strip():
        return None
    for phase, pattern in _STAGE_PATTERNS:
        if pattern.search(text):
            return phase
    return None


def _pct(step: int, total: int) -> float:
    if total <= 0:
        return 100.0
    value = step / total * 100.0
    return round(min(100.0, max(0.0, value)), 1)


def parse_progress(line: str) -> dict[str, Any] | None:
    """Return ``{step, total, pct, phase}`` or ``None`` when not a progress line."""
    text = str(line or "")
    if not text.strip():
        return None

    match = _STEP_RE.search(text)
    if match:
        total = int(match.group(2))
        if total <= 0:
            return None
        step = int(match.group(1))
        return {"step": step, "total": total, "pct": _pct(step, total), "phase": "sampling"}

    match = _FRAME_RE.search(text)
    if match:
        total = int(match.group(2))
        if total <= 0:
            return None
        step = int(match.group(1))
        return {"step": step, "total": total, "pct": _pct(step, total), "phase": "rendering"}

    # Bare percentages are not accepted. The TTY HUD redraws percentages and
    # `step n/m` fragments through stderr; when the runner sanitizes those
    # frames, the remaining text is not a stable progress event and caused
    # jumpy/wrong bars. Only explicit, non-HUD `step n/m` / `frame n/m` tokens
    # above are treated as progress.
    return None


def normalize_selflift_progress(
    progress: dict[str, Any] | None, spec: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Put SelfLift's two local step counters onto the global step scale.

    ``--latent-upscaler`` runs S1 steps at the base size and S2 at the target
    size. tela reports each segment against its own denominator (``5/5`` then
    ``5/8`` for the default 5+3 split), so the queue's progress text would
    alternate between the two as the HUD and log lines interleave. This maps a
    segment-local numerator onto the global ``sampling.steps`` denominator; a
    line that already uses the global total is left alone.
    """
    if not progress or progress.get("phase") != "sampling":
        return progress
    up = (spec or {}).get("latentUpscale") or {}
    if not up.get("enabled"):
        return progress
    try:
        steps = int((spec or {}).get("sampling", {}).get("steps") or 0)
        stage1 = int(up.get("stage1Steps") or 0)
    except (TypeError, ValueError, OverflowError):
        return progress
    if steps <= 1 or stage1 <= 0 or stage1 >= steps:
        return progress

    step = progress.get("step")
    total = progress.get("total")
    if step is None or total is None:
        return progress

    if total == stage1:
        mapped = min(int(step), steps)
    elif total == steps - stage1:
        mapped = stage1 + min(int(step), steps - stage1)
    else:
        return progress
    return {**progress, "step": mapped, "total": steps, "pct": _pct(mapped, steps)}


def classify_line(line: str) -> str:
    """Best-effort level for one log line: error / warn / debug / info."""
    text = str(line or "").lower()
    if not text.strip():
        return "info"
    if any(hint in text for hint in _ERROR_HINTS):
        return "error"
    if any(hint in text for hint in _WARN_HINTS):
        return "warn"
    if any(hint in text for hint in _DEBUG_HINTS):
        return "debug"
    return "info"

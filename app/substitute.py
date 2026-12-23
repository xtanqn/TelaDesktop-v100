"""Placeholder substitution for output file names.

Deliberately dumb: ``{name}`` tokens are replaced from a flat dict of scalars,
unknown tokens are left verbatim, and nothing is ever evaluated. The same module
backs ``app.command.default_output_path`` so the workbench preview and the runner
always agree on the final file name.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping

#: Used when ``output.nameTemplate`` is empty. Must stay in sync with
#: ``DEFAULT_NAME_TEMPLATE`` in ``web/src/lib/spec.ts``.
DEFAULT_NAME_TEMPLATE = "{mode}_{seed}_{time}"

_TOKEN_RE = re.compile(r"\{([a-z_][a-z0-9_]*)\}")

# Windows reserves these device names regardless of extension.
_RESERVED = {
    "con", "prn", "aux", "nul",
    "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
    "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
}

_INVALID_CHARS = set('<>:"/\\|?*')

_SEPARATOR_RUN_RE = re.compile(r"[\s_\-]{2,}")


def substitute(template: str, values: Mapping[str, Any], *, default: str = "") -> str:
    """Replace ``{token}`` occurrences; unknown or non-scalar values stay as-is."""
    text = str(template or "").strip() or default
    if not text:
        return ""

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            return match.group(0)
        value = values[key]
        if value is None or isinstance(value, (dict, list, tuple)):
            return match.group(0)
        return str(value)

    return _TOKEN_RE.sub(_replace, text)


def safe_output_name(name: str, suffix: str = ".mp4") -> str:
    """Validate a rendered file name and append ``suffix`` when it lacks one.

    Raises ``ValueError`` for anything that could escape the output directory or
    hit a reserved Windows device name; ``default_output_path`` turns that into a
    ``None`` path and rule 29 names the offending template.
    """
    text = str(name or "").strip()
    # Collapse the separators a blank token leaves behind: ``i2v_{seed}`` with no
    # seed renders as ``i2v_``.
    text = _SEPARATOR_RUN_RE.sub("_", text).strip(" _-.")
    if not text:
        raise ValueError("文件名模板渲染为空")
    if any(char in _INVALID_CHARS for char in text):
        raise ValueError(f"文件名含非法字符：{text}")
    if any(ord(char) < 32 for char in text):
        raise ValueError("文件名含控制字符")
    if ".." in text:
        raise ValueError("文件名不允许包含 ..")
    if Path(text).stem.lower() in _RESERVED:
        raise ValueError(f"文件名与 Windows 保留设备名冲突：{text}")
    if not Path(text).suffix:
        text += suffix
    return text

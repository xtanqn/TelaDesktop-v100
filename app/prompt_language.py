"""Output language for AI prompt compilation.

The H3 prompt format keeps its field names, reference labels and ``<d>``
dialogue tags in English; only the descriptive prose follows the user's
choice. Every AI optimization path (H3, dub, FaceFix) shares this helper so
``options.outputLanguage`` and the saved default behave the same everywhere.
"""

from __future__ import annotations

OUTPUT_LANGUAGES = ("en", "zh")
DEFAULT_OUTPUT_LANGUAGE = "en"

_ALIASES = {
    "en": "en",
    "en-us": "en",
    "en-gb": "en",
    "english": "en",
    "英文": "en",
    "英语": "en",
    "zh": "zh",
    "zh-cn": "zh",
    "zh-hans": "zh",
    "cn": "zh",
    "chinese": "zh",
    "中文": "zh",
    "简体中文": "zh",
}


def normalize_output_language(value: object, default: str = DEFAULT_OUTPUT_LANGUAGE) -> str:
    """Map UI/legacy aliases to ``en`` / ``zh``; unknown values fall back."""
    if isinstance(value, str):
        raw = value.strip().lower().replace("_", "-")
        if raw in _ALIASES:
            return _ALIASES[raw]
    fallback = str(default or "").strip().lower().replace("_", "-")
    return _ALIASES.get(fallback, DEFAULT_OUTPUT_LANGUAGE)


def language_name(value: object) -> str:
    """English language name used inside system instructions."""
    return "Chinese" if normalize_output_language(value) == "zh" else "English"


def language_label(value: object) -> str:
    """User-facing label for UI/meta text."""
    return "中文" if normalize_output_language(value) == "zh" else "English"

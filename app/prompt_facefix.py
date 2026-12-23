"""Compile localized inpainting / FaceFix prompts.

With ``--canvas`` + ``--mask`` the engine regenerates only the masked region and
locks every untouched pixel. ``--facefix`` crops the union mask bounding box,
re-renders it at high detail and feathers it back into the canvas. A useful
prompt therefore describes only what should appear *inside the mask*: identity,
skin and the fine detail of the area being repaired, matched to the canvas.

The rules below mirror tela's own documentation and shipped examples:

- ``docs/cli.md`` -> Localized Inpainting & FaceFix (mask contract, ``--facefix``
  crop / feather, ``--denoise 0.65`` in the FaceFix recipes).
- ``skills/tela/tasks/minimax-h3/i2i.md`` -> still FaceFix recipe and prompt
  ``"Sharp natural skin texture and eyes matching <Picture 1>."``.
- ``README.md`` / CLI recipes -> video FaceFix prompt
  ``"Sharp natural eyes, lips, and skin texture matching her exact likeness."``
  and the masked-edit prompt shape
  ``"Tailored dark crimson wool coat matching the cool overcast window light."``.

Keep these in sync when the engine changes.
"""

from __future__ import annotations

import re
from typing import Any

from .prompt_language import normalize_output_language

_SYSTEM_TEMPLATE = """You are Tela Desktop's prompt compiler for localized inpainting and tela's `--facefix` mode.

HOW THE RENDER WORKS
- `--canvas` plus `--mask` regenerate ONLY the masked region; every untouched pixel is locked.
- `--facefix` crops the union mask bounding box, re-renders that crop at high detail and
  feathers the result back into the canvas. The official recipes use `--denoise 0.65`.
- Your prompt describes only what should appear INSIDE the masked region. Everything
  outside it is already finished and must not be restated.

OFFICIAL PROMPT SHAPE (follow this shape, not a scene description)
tela's own examples are one short noun phrase plus a matching clause:
- FaceFix, video: "Sharp natural eyes, lips, and skin texture matching her exact likeness."
- FaceFix, still: "Sharp natural skin texture and eyes matching <Picture 1>."
- Masked edit, object: "Tailored dark crimson wool coat matching the cool overcast window light."
- Whole-still refine: "Crisp 35mm candid photograph, fine fabric weave and natural skin texture."

So write: [quality adjectives] [the content inside the mask] matching [lighting / likeness / reference].
Two to three concrete visual clauses at most; no narrative, no sentence about what stays the same.

WHAT TO NAME
1. Identity when it must survive: the same person, same face structure, bone structure,
   proportions, age and expression. Do not rename a person the draft did not name.
2. The repaired detail inside the mask: sharp natural eyes, lips, eyebrows and eyelashes;
   natural skin texture with visible pores, fine lines and real subsurface softness.
   For non-face regions, name the material and colour precisely instead.
3. What it must match: the canvas lighting direction and hardness, colour temperature and
   white balance, grain or sensor noise, focus and depth of field. If a `<Picture N>`
   reference is available, end with "matching <Picture N>" (or "<Picture 1> and her exact
   likeness" when both apply); otherwise end with "matching the canvas lighting and likeness".

NEVER
- Never describe camera moves: no zoom, pan, dolly, crane, tilt, truck, framing or reframing.
- Never change the scene, background, hair, clothing, pose or expression.
- Never mention masks, mask edges, guides, wireframes or overlays, even to forbid them.
- Never use "before/after", "split-screen" or comparison wording.
- Never apply a style change that alters identity (no beautify, age shift, face swap or
  stylization).
- Never use empty buzzwords (cinematic, epic, 8K, high quality).
- Never open with "A photo of" / "An image of" / "Photograph of"; the official examples
  start with the detail itself.

OUTPUT
{output_rule}
- Plain prose only: no headings, no bullet lists, no quotes, no "Prompt:" prefix,
  no `<d>` dialogue tags and no XML tags.

Return the prompt text only."""

_OUTPUT_RULES = {
    "en": (
        "- ONE short English sentence (two at most), 8-40 words, at most 80 words hard limit."
    ),
    "zh": (
        "- ONE short Simplified Chinese sentence (two at most), about 20-80 Chinese "
        "characters, at most 160 characters. Use Simplified Chinese for the final prompt; "
        "keep `<Picture N>` labels verbatim."
    ),
}


def system_text(output_language: str = "en") -> str:
    """System prompt for the chosen output language."""
    language = normalize_output_language(output_language)
    text = _SYSTEM_TEMPLATE.replace("{output_rule}", _OUTPUT_RULES[language])
    if language == "zh":
        text = text.replace(
            "Return the prompt text only.",
            "Return the prompt text only, written in Simplified Chinese.",
        )
    return text


SYSTEM = system_text("en")

MAX_CHARS = 600
MAX_WORDS_WARN = 45

#: Camera moves / framing changes: the canvas is locked.
_CAMERA_RE = re.compile(
    r"\b(?:camera|zoom(?:s|ing|ed)?|pan(?:s|ning|ned)?|dolly|truck(?:s|ing)?|crane|"
    r"tilt(?:s|ing|ed)?|framing|refram(?:e|es|ing|ed))\b",
    re.I,
)
#: Mask / guide / wireframe wording, even when it only forbids them.
_MASK_RE = re.compile(r"\b(?:mask(?:s|ed|ing)?|guide(?:s|lines)?|wireframe(?:s)?)\b", re.I)
#: Before/after and split-screen comparison wording.
_OVERLAY_RE = re.compile(
    r"\bbefore\s*(?:[-/&]|and|vs\.?)?\s*after\b|\bsplit[-\s]?screen\b",
    re.I,
)
#: "A photo of ..." framing, which tela's examples avoid.
_FRAMING_RE = re.compile(r"^\s*(?:a|an)\s+(?:photo|image|picture)\s+of\b", re.I)
_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*$", re.M)
_PREFIX_RE = re.compile(r"^(?:prompt|提示词)\s*[:：]\s*", re.I)
_QUOTE_CHARS = {'"', "'", "“", "”", "‘", "’", "「", "」", "『", "』"}


def build_messages(
    *,
    existing: str,
    canvas_kind: str,
    facefix: bool,
    denoise: float | None,
    image_refs: int = 0,
    refmods: int = 0,
    output_language: str = "en",
) -> list[dict[str, str]]:
    """Chat messages for one inpainting / FaceFix prompt rewrite."""
    output_language = normalize_output_language(output_language)
    kind = "video" if str(canvas_kind or "").strip().lower() == "video" else "image"
    lines = [
        "Rewrite the draft below into one localized inpainting prompt for the masked region.",
        "",
        "CANVAS",
        f"- kind: {kind}",
        f"- facefix: {'on' if facefix else 'off'}",
    ]
    if denoise is not None:
        try:
            strength = float(denoise)
        except (TypeError, ValueError):
            strength = 1.0
        if strength < 1:
            lines.append(f"- denoise: {strength:g} (keep the change restrained)")
    refs = max(0, int(image_refs or 0))
    mods = max(0, int(refmods or 0))
    if refs or mods:
        lines += ["", "REFERENCES AVAILABLE TO THE RENDER"]
        if refs:
            labels = ", ".join(f"<Picture {index}>" for index in range(1, refs + 1))
            lines.append(f"- image refs: {labels} (cite at most one as the likeness target)")
        if mods:
            lines.append(
                f"- refmod latents: {mods} (already encoded; no <Picture> label, "
                "match them by likeness wording, not by tag)"
            )
    style_line = (
        "- 20-80 Chinese characters, one sentence (two at most), noun phrase + "
        "'匹配…' clause; keep <Picture N> labels verbatim."
        if output_language == "zh"
        else "- 8-40 words, one sentence (two at most), noun phrase + 'matching ...' clause."
    )
    lines += [
        "",
        "TARGET STYLE",
        style_line,
        "- Name the repaired detail and what it must match; do not narrate the scene.",
        "",
        "USER'S DRAFT",
        str(existing or "").strip() or "(empty)",
        "",
        "Keep the user's intent and any named detail. Answer with the prompt only.",
    ]
    return [
        {"role": "system", "content": system_text(output_language)},
        {"role": "user", "content": "\n".join(lines)},
    ]


def finalize(content: str) -> dict[str, Any]:
    """Normalize model output into ``{"text": str, "warnings": list[str]}``."""
    text = _clean(content or "")
    warnings: list[str] = []
    if _CAMERA_RE.search(text):
        warnings.append("camera")
    if _MASK_RE.search(text):
        warnings.append("mask")
    if _OVERLAY_RE.search(text):
        warnings.append("overlay")
    if _FRAMING_RE.search(text):
        warnings.append("framing")
    if len(text.split()) > MAX_WORDS_WARN:
        warnings.append("verbose")
    if len(text) > MAX_CHARS:
        text = _truncate(text, MAX_CHARS)
        warnings.append("too_long")
    return {"text": text, "warnings": warnings}


def _clean(raw: str) -> str:
    text = _FENCE_RE.sub("", raw).strip()
    while True:
        before = text
        text = _PREFIX_RE.sub("", text).strip()
        if len(text) >= 2 and text[0] == text[-1] and text[0] in _QUOTE_CHARS:
            text = text[1:-1].strip()
        if text == before:
            break
    return re.sub(r"\s+", " ", text).strip()


def _truncate(text: str, limit: int) -> str:
    head = text[:limit]
    if " " in head:
        head = head.rsplit(" ", 1)[0]
    head = head.rstrip()
    return head or text[:limit]

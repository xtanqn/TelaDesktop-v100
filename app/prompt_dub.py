"""Compile ``--dub`` soundtrack prompts.

The engine locks 100% of the source video latents (``mask_video = 0``), decodes
only the audio branch and remuxes the picture with ``-c:v copy``. That makes the
prompt a sound-only brief: the picture never changes and the dub source is not a
``<Video N>`` reference, so the text encoder is the only channel that can say who
is in frame, how the room sounds and what the audience should hear.

The rules below are the app-side digest of the tela docs
(``docs/cli.md`` -> ``--dub``, ``skills/tela/tasks/minimax-h3/v2v-edit.md`` and
``skills/tela/models/minimax-h3.md``) plus the official MiniMax-H3 base
prompting guide. Keep them in sync when the engine changes.
"""

from __future__ import annotations

import re
from typing import Any

from .prompt_language import language_name, normalize_output_language

DUB_TARGET = "DUB"
DUB_MAX_CHARS = 4000

# Banned reference labels: a dub render has no ``--ref`` slots at all.
_LABEL_RE = re.compile(r"<\s*(?:Picture|Video|Audio|Subject)\s+\d+\s*>", re.I)
_GEOMETRY_RE = re.compile(r"\b\d{3,4}\s*[x×]\s*\d{3,4}\b|\b(?:720p|1080p|2160p|4k|8k)\b", re.I)
_DIALOGUE_TAG_RE = re.compile(r"<d>(.*?)</d>", re.I | re.S)
_SPEAKER_RE = re.compile(r"\(\s*S\d+\s*\)")
_SPEECH_RE = re.compile(
    r"说话|台词|对白|喊|唱|耳语|低语|嘟囔|"
    r"\b(?:says?|speaks?|speaking|whispers?|shouts?|sings?|dialogue|line of dialogue)\b",
    re.I,
)
_FIELD_LINE_RE = re.compile(
    r"^\s*(?:overall_soundscape|non_diegetic_music|integrated_multimodal_description|"
    r"subject_definitions|summary|retention_analysis|detailed_description)\s*[:：]",
    re.I | re.M,
)
_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*$", re.M)
_PREFACE_RE = re.compile(r"^(?:here is|here's|sure|prompt|revised prompt|optimized prompt)\b", re.I)
_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z0-9']+")


def _system_text(seconds: float | None, output_language: str = "en") -> str:
    output_language = normalize_output_language(output_language)
    target_language = language_name(output_language)
    if output_language == "zh":
        style_translation = (
            "If the brief is in English, translate the description into Simplified Chinese "
            "but keep quoted dialogue in its original language."
        )
    else:
        style_translation = (
            "If the brief is in Chinese, translate the description into English but keep "
            "quoted dialogue in its original language."
        )
    if seconds and seconds > 0:
        budget = (
            f"about {max(2, round(seconds * 2))}-{max(3, round(seconds * 3))} spoken words "
            f"for this {seconds:.1f} s clip"
        )
    else:
        budget = "about 6-9 spoken words for a 3 s clip (2-3 words per second)"
    return f"""You are Tela Desktop's soundtrack prompt compiler for the tela engine's `--dub` mode.

HOW DUB WORKS
- The engine locks 100% of the source video latents and regenerates only the audio track,
  then remuxes the picture with `-c:v copy`. The picture never changes.
- The dub source is not a `<Video N>` reference and the text encoder sees only your prompt,
  so your text is the only place that can say who is in frame, how the room sounds and
  what the audience should hear.
- Geometry and duration come from the source clip; never restate them.

TASK
- Rewrite the user's dubbing brief into ONE ready-to-render {target_language} prompt.
- Output 1-3 sentences of plain prose, plus the dialogue lines when there are any.
- Keep `<d>[Language] ... </d>` tags, speaker ids like `(S1)` and the language names inside
  those tags exactly as specified below, even when the prose is in {target_language}.
- No section headers, no field names, no bullet points, no markdown, no preface.

WHAT TO INCLUDE (natural reading order)
1. A one-clause scene anchor that fixes the acoustic space: place, weather, room size,
   distance from the camera.
2. Ambience / room tone: what fills the space before anyone acts.
3. Foley in the order the picture shows it: doors, steps, fabric, dishes, water, impacts.
4. Non-verbal human sounds: breaths, sighs, laughter, a chair shifting under weight.
5. Dialogue when the user asks for it (see DIALOGUE).
6. Music only when the characters can hear it (a radio, phone, TV, live instrument).
   Put it in the same paragraph. Never add an audience-only score unless asked.

DIALOGUE
- Wrap the exact spoken words in `<d>[Language] ... </d>`. The tag is mandatory whenever
  anyone speaks, whispers, shouts or sings; without it the model produces gibberish.
- Write the language name in English inside the tag (`[Chinese]`, `[English]`, `[Italian]`).
- Give each speaker a stable id `(S1)`, `(S2)` and describe delivery OUTSIDE the tag, e.g.
  "A man in his forties (S1), close to the camera with a low, tired voice, says: <d>[Chinese] ...</d>".
- Preserve the user's exact words and punctuation inside the tag. Never translate, shorten
  or invent lines. If the user describes speech but gives no exact words, do not fabricate
  dialogue: describe only breathing, murmuring or the ambience instead.
- Budget {budget}: 2-3 spoken words per second.
- The picture is locked, so lips cannot move to match new lines: keep dialogue only where
  the source clip already shows someone speaking.

MUSIC AND SILENCE
- To keep music out, end with "ambient sound only" (state the target, never a negation).
- If the user wants a score, describe instrumentation, tempo and dynamics, not mood words.

NEVER
- Never write `<Picture N>`, `<Video N>` or `<Audio N>`: dub has no reference slots.
- Never write resolution, aspect ratio, frame rate or duration numbers.
- Never describe camera moves, re-lighting, re-grading, costume changes or any other
  picture change.
- Never name masks, guides, wireframes or overlays, even to forbid them.
- Never describe what should be removed; describe only the sound of the finished scene.
- Never use empty buzzwords (cinematic, epic, 8K, high quality).

STYLE
- Concrete sound nouns beat adjectives; one specific detail beats three generic ones.
- Keep every audible detail from the brief; drop visual details that no longer matter.
- {style_translation}
- Write the final prompt in {target_language}.

Return the prompt text only."""


def build_messages(
    *,
    existing: str,
    seconds: float | None = None,
    source_name: str = "",
    output_language: str = "en",
) -> list[dict[str, str]]:
    """Chat messages for one dub prompt rewrite."""
    output_language = normalize_output_language(output_language)
    duration = f"{seconds:.2f} s" if seconds and seconds > 0 else "unknown (inherit from the clip)"
    user = "\n".join(
        [
            "Rewrite the brief below into one sound-only dubbing prompt.",
            "",
            "SOURCE CLIP",
            f"- file: {source_name or '(not chosen)'}",
            f"- duration: {duration}",
            "",
            "USER'S DUBBING BRIEF",
            str(existing or "").strip() or "(empty)",
            "",
            "Keep the user's scene, speakers and exact lines. Do not add a story, characters",
            "or lines that the brief does not imply.",
        ]
    )
    return [
        {"role": "system", "content": _system_text(seconds, output_language)},
        {"role": "user", "content": user},
    ]


def finalize(
    raw: str,
    *,
    seconds: float | None = None,
    output_language: str = "en",
) -> dict[str, Any]:
    """Normalize model output into the shared prompt-result envelope."""
    output_language = normalize_output_language(output_language)
    text = _clean(raw or "")
    warnings = validate(text, seconds=seconds, output_language=output_language)
    if len(text) > DUB_MAX_CHARS:
        text = text[: DUB_MAX_CHARS - 3].rstrip() + "..."
        warnings.append(f"配音提示词超过 {DUB_MAX_CHARS} 字符，已截断")
    return {
        "text": text,
        "format": "dub",
        "h3Mode": DUB_TARGET,
        "sections": {},
        "missing": [],
        "warnings": _dedupe(warnings),
        "charCount": len(text),
    }


def needs_dialogue_repair(warnings: list[str]) -> bool:
    """Whether the single repair pass is worth one more chat call."""
    return any("台词标签" in item for item in warnings)


def dialogue_word_budget(seconds: float | None) -> tuple[int, int] | None:
    if not seconds or seconds <= 0:
        return None
    return max(2, round(seconds * 2)), max(3, round(seconds * 3))


def validate(
    text: str,
    *,
    seconds: float | None = None,
    output_language: str = "en",
) -> list[str]:
    """Checks that mirror the engine's dub guards and the prompt spec."""
    output_language = normalize_output_language(output_language)
    warnings: list[str] = []
    text = str(text or "")
    if not text.strip():
        return ["模型返回了空提示词"]

    if _LABEL_RE.search(text):
        warnings.append("配音提示词不能写 <Picture N> / <Video N> / <Audio N>：--dub 没有参考槽")
    if _GEOMETRY_RE.search(text):
        warnings.append("不要在配音提示词里写分辨率或画幅：尺寸由源视频决定")
    if _FIELD_LINE_RE.search(text):
        warnings.append("配音提示词只写一段声音描述，不要使用 H3 的字段名")
    if _SPEECH_RE.search(text) and not _DIALOGUE_TAG_RE.search(text):
        warnings.append("描述里提到说话/唱歌，但没有 <d>[语言] … </d> 台词标签")
    tags = _DIALOGUE_TAG_RE.findall(text)
    if tags and not _SPEAKER_RE.search(text):
        warnings.append("台词缺少稳定说话人 ID（如 (S1)）")
    for line in tags:
        content = re.sub(r"^\s*\[[^\]]*\]\s*", "", line).strip()
        if not content:
            warnings.append("存在空的 <d>…</d> 台词标签")
            break

    body = _DIALOGUE_TAG_RE.sub(" ", text)
    if output_language == "en" and _cjk_ratio(body) > 0.2:
        warnings.append("正文建议用英文写，仅台词保留原文语言")

    budget = dialogue_word_budget(seconds)
    spoken = _spoken_units(tags)
    if budget and spoken and spoken > budget[1] + 3:
        warnings.append(
            f"台词约 {spoken} 字/词，超出 {seconds:.1f}s 的 2-3 词/秒预算（建议 {budget[0]}-{budget[1]}）"
        )
    if len(text) > 1500:
        warnings.append("配音提示词偏长；1-3 句声音描述通常就够")
    return _dedupe(warnings)


def _spoken_units(tags: list[str]) -> int:
    """Rough spoken-length count: latin words plus CJK characters."""
    total = 0
    for line in tags:
        content = re.sub(r"^\s*\[[^\]]*\]\s*", "", line)
        total += len(_WORD_RE.findall(content))
        total += len(_CJK_RE.findall(content))
    return total


def _clean(raw: str) -> str:
    text = _FENCE_RE.sub("", raw).strip()
    lines = text.splitlines()
    while lines and (not lines[0].strip() or _PREFACE_RE.match(lines[0].strip())):
        lines.pop(0)
    text = "\n".join(lines).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'", "“", "”"}:
        text = text[1:-1].strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _cjk_ratio(text: str) -> float:
    if not text:
        return 0.0
    return len(_CJK_RE.findall(text)) / max(1, len(text))


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result

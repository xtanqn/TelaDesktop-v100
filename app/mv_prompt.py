"""MV storyboard prompting: skill injection, SRT parsing and JSON validation.

The MV workbench asks one vision-capable chat model for a single JSON object
(``shot_1..shot_N``).  This module owns the contract around that call:

* the bundled ``h3-mv-spec-v2`` guide is injected verbatim;
* SRT / ``[MM:SS.mmm]`` lyrics are parsed so the caller knows whether the model
  can align lip-sync at all;
* the reply is parsed leniently, normalized to ``MM:SS.mmm`` plus a decimal
  ``duration``, and checked for the structural mistakes a model actually makes
  (gaps, overlaps, an uncovered song tail, missing six-section fields).

Nothing here renders or touches the filesystem beyond reading the bundled
skill.  The service layer supplies the image bytes and persists the result.
"""

from __future__ import annotations

import base64
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

from . import paths
from .prompt_h3 import load_skill

MAX_MV_SHOTS = 100
MAX_SHOT_DURATION_MS = 15_000
MAX_SONG_DURATION_S = 60 * 60.0
# A shot key is normally ``shot_1`` but models sometimes drop the underscore.
SHOT_KEY_RE = re.compile(r"^shot[_-]?(\d+)$", re.IGNORECASE)
REF_FIELDS = (
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
)

_FALLBACK_SKILL = """You are a senior music-video director. Design a shot list for
the supplied song and write one MiniMax H3 Ref2VA prompt per shot. Every shot
reuses the supplied audio as its complete final track (`<Audio 1>`, fully_copy)
and never generates new vocals, music, or sound effects. Shots that show the
singer reference `<Picture 1>` for identity and lip-sync; other shots do not
reference the picture. Keep one consistent visual style across the whole MV."""

_JSON_CONTRACT = """Return exactly ONE JSON object. No markdown fences, no prose, no comments.

The object keys are `shot_1`, `shot_2`, ... in playback order, with no gaps:
{
  "shot_1": {
    "start_time": "00:00.000",
    "end_time": "00:06.480",
    "duration": 6.48,
    "prompt": "subject_definitions:\\n...\\nsummary:\\n...\\nretention_analysis:\\n...\\ndetailed_description:\\n...\\noverall_soundscape:\\n...\\nnon_diegetic_music:\\n..."
  }
}

Hard rules:
- The first shot starts at `00:00.000`; every next shot starts exactly where the
  previous one ends. Keep millisecond precision, never round timestamps.
- `duration = end_time - start_time`, in decimal seconds with up to 3 decimals.
- Each shot is at most 15 seconds. The last shot ends at the song duration.
- Each `prompt` is a complete Ref2VA six-section prompt with the exact section
  headers: subject_definitions, summary, retention_analysis,
  detailed_description, overall_soundscape, non_diegetic_music.
- Every prompt mentions `<Audio 1>` and marks it `fully_copy` as the complete
  final audio track. Never introduce a new speaker `(Sx)` for the copied song.
- Only shots that show the singer reference `<Picture 1>` (or `<Subject 1>`);
  shots without the singer must not mention any picture reference.
- Shot 1 must contain the song title and singer credit animation, with both
  names copied verbatim inside English double quotes.
- Write the prompts in English. Do not add keys other than start_time,
  end_time, duration, and prompt."""

_EMPTY_LYRICS_OVERRIDE = """NO TIMESTAMPED LYRICS WERE SUPPLIED. Treat the song as
instrumental / performance material. Cut shots by musical structure, energy and
emotion while still covering the whole song. The singer MAY appear on screen,
but there is no lip-sync guarantee: do not write `<d>` lyric tags, do not claim
that the singer lip-syncs, and do not invent lyrics. The singer reference
`<Picture 1>` must still be used in at least one shot."""

_DIALOGUE_TAG_RE = re.compile(r"<d>\s*\[[A-Za-z][A-Za-z -]*\]")


def _dialogue_tags_missing_language(text: str) -> int:
    """Count ``<d>`` tags whose language marker is missing.

    A prompt can contain several dialogue tags.  Checking only whether one
    valid tag exists (``search``) hides a later malformed tag, so validate every
    opening tag instead.
    """
    missing = 0
    for match in re.finditer(r"<d>", text):
        if not _DIALOGUE_TAG_RE.match(text, match.start()):
            missing += 1
    return missing


class MvPromptError(ValueError):
    """A user-correctable MV prompting problem."""

    def __init__(self, message: str, code: str = "MV_STORYBOARD_INVALID", detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


@dataclass
class MvStoryboardResult:
    storyboard: dict[str, dict[str, Any]] = field(default_factory=dict)
    defects: list[dict[str, str]] = field(default_factory=list)
    warnings: list[dict[str, str]] = field(default_factory=list)

    @property
    def shot_count(self) -> int:
        return len(self.storyboard)

    @property
    def total_duration_ms(self) -> int:
        total = 0
        for shot in self.storyboard.values():
            start = parse_time_ms(shot.get("start_time"))
            end = parse_time_ms(shot.get("end_time"))
            if start is not None and end is not None and end > start:
                total += end - start
        return total


def parse_time_ms(value: Any) -> int | None:
    """Parse ``MM:SS.mmm`` / ``HH:MM:SS.mmm`` / seconds into integer milliseconds.

    SRT commas, surrounding brackets and a bare decimal-seconds value are
    accepted because models mix all of them. Invalid input returns ``None``
    instead of guessing.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if not math.isfinite(number) or number < 0:
            return None
        return int(round(number * 1000))

    text = str(value).strip().strip("[]").replace(",", ".")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        number = None
    if number is not None:
        if not math.isfinite(number) or number < 0:
            return None
        return int(round(number * 1000))

    parts = text.split(":")
    if len(parts) == 2:
        hours = 0
        minutes_text, seconds_text = parts
    elif len(parts) == 3:
        hours_text, minutes_text, seconds_text = parts
        try:
            hours = int(hours_text)
        except ValueError:
            return None
        if hours < 0:
            return None
    else:
        return None
    try:
        minutes = int(minutes_text)
    except ValueError:
        return None
    if minutes < 0 or (len(parts) == 3 and minutes > 59):
        return None
    second_parts = seconds_text.split(".", 1)
    try:
        seconds = int(second_parts[0])
    except ValueError:
        return None
    if seconds < 0 or seconds > 59:
        return None
    millis = 0
    if len(second_parts) == 2:
        fraction = second_parts[1]
        if not fraction.isdigit():
            return None
        millis = int((fraction + "000")[:3])
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def format_time_ms(value: Any) -> str:
    """Format integer milliseconds as ``MM:SS.mmm`` (or ``HH:MM:SS.mmm``)."""
    total = max(0, int(round(float(value or 0))))
    hours, remainder = divmod(total, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"
    return f"{minutes:02d}:{seconds:02d}.{millis:03d}"


def parse_timed_lyrics(text: str) -> list[dict[str, Any]]:
    """Return timestamped lyric lines, or an empty list for plain lyrics.

    Two formats are accepted: SRT blocks (``00:00:14,990 --> 00:00:22,530``)
    and the skill's bracket form (``[00:14.990] lyric``). Plain text returns
    ``[]`` so callers can fall back to the "no lip-sync" branch.
    """
    raw = str(text or "").strip()
    if not raw:
        return []
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    entries: list[dict[str, Any]] = []

    for block in re.split(r"\n\s*\n", raw):
        lines = [line.strip().lstrip("\ufeff") for line in block.split("\n")]
        lines = [line for line in lines if line]
        if not lines:
            continue
        timeline_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timeline_index is None:
            continue
        left, _, right = lines[timeline_index].partition("-->")
        start = parse_time_ms(left)
        right_token = right.strip().split()[0] if right.strip() else ""
        end = parse_time_ms(right_token)
        if start is None:
            continue
        body = " ".join(lines[timeline_index + 1 :]).strip()
        if not body:
            continue
        entries.append(
            {
                "startMs": start,
                "endMs": end if end is not None and end > start else None,
                "text": body,
            }
        )
    if entries:
        return entries

    for line in raw.split("\n"):
        match = re.match(r"^\s*\[?(\d{1,3}:\d{2}(?:[.,]\d{1,3})?)\]?\s*(.+?)\s*$", line)
        if not match:
            continue
        start = parse_time_ms(match.group(1))
        body = match.group(2).strip()
        if start is None or not body:
            continue
        entries.append({"startMs": start, "endMs": None, "text": body})
    return entries


def lyrics_have_timeline(text: str) -> bool:
    return bool(parse_timed_lyrics(text))


def load_mv_skill() -> str:
    """Read the bundled ``h3-mv-spec-v2`` guide, with a safe fallback."""
    path = paths.mv_skill_dir() / "SKILL.md"
    try:
        if path.is_file():
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
    except OSError:
        pass
    return _FALLBACK_SKILL


def build_mv_messages(
    *,
    song_name: str,
    singer_name: str,
    style: str,
    lyrics: str,
    duration_s: float,
    image: dict[str, Any],
    image_name: str = "",
) -> list[dict[str, Any]]:
    """Build the vision chat messages for one MV storyboard generation."""
    song = str(song_name or "").strip()
    singer = str(singer_name or "").strip() or "网络歌手"
    if not song:
        raise MvPromptError("歌名不能为空", "MV_SONG_NAME_REQUIRED")
    try:
        duration = float(duration_s)
    except (TypeError, ValueError, OverflowError):
        duration = 0.0
    if not math.isfinite(duration) or duration <= 0:
        raise MvPromptError("无法读取歌曲时长", "MV_AUDIO_DURATION_INVALID")
    if duration > MAX_SONG_DURATION_S:
        raise MvPromptError("歌曲时长超过 60 分钟", "MV_AUDIO_TOO_LONG")
    if not isinstance(image, dict) or not image.get("data"):
        raise MvPromptError("缺少歌手形象参考图", "MV_SINGER_IMAGE_REQUIRED")

    timed = lyrics_have_timeline(lyrics)
    style_text = str(style or "").strip() or "（未指定，请根据歌词与情绪自动匹配）"
    lyrics_text = str(lyrics or "").strip() or "（未提供；按歌曲结构与情绪自行分段）"
    duration_ms = int(round(duration * 1000))
    duration_clock = format_time_ms(duration_ms)

    system_parts = [
        "You are a senior music-video director and storyboard artist with 20 years "
        "of experience. Follow the bundled skill guide and the MiniMax H3 Ref2VA "
        "prompt guide below, then obey the JSON contract at the very end.",
        load_mv_skill(),
        load_skill("Ref2VA"),
        _JSON_CONTRACT,
    ]
    if not timed:
        system_parts.append(_EMPTY_LYRICS_OVERRIDE)

    user_lines = [
        "详细描述歌手形象，作为分镜提示词参考形象<Picture 1>描述。"
        "根据以下歌曲信息，为歌曲创作MV分镜提示词。",
        f"歌名：{song}",
        f"时长：{duration_clock}（{duration:.3f} 秒，共 {duration_ms} 毫秒）",
        f"歌手：{singer}",
        f"歌曲风格：{style_text}",
        f"时间轴歌词：\n{lyrics_text}",
    ]
    if timed:
        user_lines.append(
            "歌词格式说明：以上歌词带时间轴（SRT 或 [MM:SS.mmm]）。分镜切点必须使用"
            "每段歌词的实际起始时间，保留毫秒精度，不做四舍五入；含歌词的分镜必须覆盖"
            "其首句与末句的实际时间。"
        )
    else:
        user_lines.append(
            "歌词说明：没有带时间轴的歌词。请按歌曲结构与情绪切分，不要写 <d> 台词标签，"
            "也不要声称歌手在做口型同步；歌手仍可出镜，<Picture 1> 至少在一个分镜中使用。"
        )
    user_lines.append(
        "画面文字要求：第一个分镜必须包含歌名与歌手名的展示动效；两个名称逐字使用原文，"
        "放在英文双引号内。"
    )
    if image_name:
        user_lines.append(f"参考图文件：{image_name}")
    user_text = "\n".join(user_lines)

    mime = str(image.get("mime") or "image/jpeg")
    encoded = base64.b64encode(bytes(image.get("data") or b"")).decode("ascii")
    return [
        {"role": "system", "content": "\n\n".join(system_parts)},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": user_text},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{encoded}"},
                },
            ],
        },
    ]


def parse_mv_storyboard(raw: str) -> dict[str, Any]:
    """Parse the model reply into a dict, tolerating fences and wrapped objects."""
    text = str(raw or "").strip().lstrip("\ufeff")
    if not text:
        raise MvPromptError("模型返回了空内容", "MV_STORYBOARD_EMPTY")
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise MvPromptError("模型返回的内容不是 JSON 对象", "MV_STORYBOARD_NOT_JSON", text[:400])
    candidate = text[start : end + 1]
    data = _loads_lenient(candidate)
    if not isinstance(data, dict):
        raise MvPromptError("模型返回的 JSON 不是对象", "MV_STORYBOARD_NOT_OBJECT")
    if "storyboard" in data and isinstance(data["storyboard"], dict):
        inner = data["storyboard"]
        if not any(SHOT_KEY_RE.match(str(key)) for key in data):
            data = inner
    return data


def _loads_lenient(text: str) -> Any:
    try:
        # Models frequently emit literal newlines inside prompt strings; Python's
        # strict parser rejects them even though JSON.parse in a browser would too.
        return json.loads(text, strict=False)
    except (ValueError, TypeError):
        cleaned = re.sub(r",\s*([}\]])", r"\1", text)
        try:
            return json.loads(cleaned, strict=False)
        except (ValueError, TypeError) as exc:
            raise MvPromptError(
                "分镜 JSON 无法解析",
                "MV_STORYBOARD_NOT_JSON",
                str(exc)[:300],
            ) from exc


def normalize_mv_storyboard(
    data: Any,
    *,
    duration_ms: int,
    lyrics_timeline: bool,
    song_name: str = "",
    singer_name: str = "",
) -> MvStoryboardResult:
    """Normalize timestamps and collect defects the caller can send back to the model."""
    result = MvStoryboardResult()
    if not isinstance(data, dict):
        _add(result.defects, "MV_STORYBOARD_NOT_OBJECT", "分镜数据必须是 JSON 对象", "")
        return result

    entries: list[tuple[int, Any]] = []
    seen: set[int] = set()
    for key, value in data.items():
        match = SHOT_KEY_RE.match(str(key))
        if not match:
            continue
        number = int(match.group(1))
        if number in seen:
            _add(result.defects, "MV_SHOT_KEY_DUPLICATE", f"镜头编号重复：{number}", str(key))
            continue
        seen.add(number)
        entries.append((number, value))
    if not entries:
        _add(result.defects, "MV_SHOTS_EMPTY", "没有找到 shot_1..shot_N 分镜", "")
        return result
    entries.sort(key=lambda item: item[0])
    expected = list(range(1, len(entries) + 1))
    if [number for number, _ in entries] != expected:
        _add(
            result.defects,
            "MV_SHOT_KEYS_NOT_SEQUENTIAL",
            "镜头键必须从 shot_1 开始连续编号",
            ",".join(f"shot_{number}" for number, _ in entries[:5]),
        )
    if len(entries) > MAX_MV_SHOTS:
        _add(
            result.defects,
            "MV_SHOTS_TOO_MANY",
            f"分镜数量 {len(entries)} 超过上限 {MAX_MV_SHOTS}",
            "",
        )
        entries = entries[:MAX_MV_SHOTS]

    previous_end: int | None = None
    for position, (number, value) in enumerate(entries, start=1):
        field_name = f"shot_{number}"
        if not isinstance(value, dict):
            _add(result.defects, "MV_SHOT_NOT_OBJECT", "分镜项必须是对象", field_name)
            continue
        raw_start = value.get("start_time", value.get("startTime"))
        raw_end = value.get("end_time", value.get("endTime"))
        start = parse_time_ms(raw_start)
        end = parse_time_ms(raw_end)
        if start is None:
            _add(result.defects, "MV_START_TIME_INVALID", "start_time 无法解析", f"{field_name}.start_time")
            continue
        if end is None:
            _add(result.defects, "MV_END_TIME_INVALID", "end_time 无法解析", f"{field_name}.end_time")
            continue
        if start < 0:
            _add(result.defects, "MV_START_TIME_NEGATIVE", "start_time 不能为负数", f"{field_name}.start_time")
            start = 0
        if end <= start:
            _add(result.defects, "MV_END_NOT_AFTER_START", "end_time 必须晚于 start_time", field_name)
            continue

        if position == 1:
            original_start = start
            if start <= 1:
                start = 0
            elif start <= 20:
                start = 0
                _add(
                    result.warnings,
                    "MV_FIRST_START_SNAPPED",
                    f"首镜起点 {original_start}ms 已吸附到 0",
                    f"{field_name}.start_time",
                )
            else:
                _add(
                    result.defects,
                    "MV_FIRST_START_NOT_ZERO",
                    "首个分镜必须从 00:00.000 开始",
                    f"{field_name}.start_time",
                )
        elif previous_end is not None:
            delta = start - previous_end
            if abs(delta) <= 20:
                if delta:
                    start = previous_end
                    _add(
                        result.warnings,
                        "MV_SHOT_BOUNDARY_SNAPPED",
                        f"分镜边界相差 {delta}ms，已对齐到上一镜结尾",
                        f"{field_name}.start_time",
                    )
            elif delta < 0:
                _add(
                    result.defects,
                    "MV_SHOT_OVERLAP",
                    f"分镜与上一镜重叠 {-delta}ms",
                    f"{field_name}.start_time",
                )
            else:
                _add(
                    result.defects,
                    "MV_SHOT_GAP",
                    f"分镜与上一镜之间有 {delta}ms 空隙",
                    f"{field_name}.start_time",
                )

        computed_ms = end - start
        if computed_ms > MAX_SHOT_DURATION_MS:
            _add(
                result.defects,
                "MV_SHOT_TOO_LONG",
                f"分镜时长 {computed_ms / 1000:.3f}s 超过 15s 上限",
                field_name,
            )
        raw_duration = value.get("duration")
        try:
            declared = float(raw_duration)
        except (TypeError, ValueError, OverflowError):
            declared = None
        if declared is not None and abs(computed_ms / 1000.0 - declared) > 0.05:
            _add(
                result.warnings,
                "MV_DURATION_MISMATCH",
                f"duration={declared:.3f}s 与起止时间不一致，已按起止时间计算",
                f"{field_name}.duration",
            )

        prompt = str(value.get("prompt") or "").strip()
        if not prompt:
            _add(result.defects, "MV_PROMPT_EMPTY", "prompt 不能为空", f"{field_name}.prompt")
        result.storyboard[f"shot_{number}"] = {
            "start_time": format_time_ms(start),
            "end_time": format_time_ms(end),
            "duration": round(computed_ms / 1000.0, 3),
            "prompt": prompt,
        }
        previous_end = end

    if not result.storyboard:
        return result

    # The song tail is the one place a small model error is worth repairing
    # instead of round-tripping: a shot that misses the outro by <1s is usually
    # a rounding mistake, not a creative choice.
    last_key = max(
        result.storyboard,
        key=lambda key: int(SHOT_KEY_RE.match(key).group(1)),  # type: ignore[union-attr]
    )
    last = result.storyboard[last_key]
    last_start = parse_time_ms(last["start_time"]) or 0
    last_end = parse_time_ms(last["end_time"]) or last_start
    if duration_ms > 0:
        if last_end < duration_ms:
            missing = duration_ms - last_end
            if missing <= 1000:
                last["end_time"] = format_time_ms(duration_ms)
                last["duration"] = round((duration_ms - last_start) / 1000.0, 3)
                _add(
                    result.warnings,
                    "MV_LAST_SHOT_EXTENDED",
                    f"末镜补齐到歌曲结尾（延长 {missing}ms）",
                    f"{last_key}.end_time",
                )
            else:
                _add(
                    result.defects,
                    "MV_SONG_NOT_COVERED",
                    f"末镜结束于 {last['end_time']}，歌曲结束于 {format_time_ms(duration_ms)}",
                    f"{last_key}.end_time",
                )
        elif last_end > duration_ms:
            overrun = last_end - duration_ms
            if overrun <= 500:
                last["end_time"] = format_time_ms(duration_ms)
                last["duration"] = round((duration_ms - last_start) / 1000.0, 3)
                _add(
                    result.warnings,
                    "MV_LAST_SHOT_TRIMMED",
                    f"末镜超出歌曲结尾 {overrun}ms，已裁剪",
                    f"{last_key}.end_time",
                )
            else:
                _add(
                    result.defects,
                    "MV_LAST_SHOT_OVERFLOW",
                    f"末镜超出歌曲结尾 {overrun}ms",
                    f"{last_key}.end_time",
                )
        last_duration = last.get("duration") or 0
        if last_duration <= 0:
            _add(result.defects, "MV_SHOT_TOO_SHORT", "末镜时长为 0", last_key)
        elif last_duration * 1000 > MAX_SHOT_DURATION_MS:
            _add(
                result.defects,
                "MV_SHOT_TOO_LONG",
                f"末镜补齐后时长 {last_duration:.3f}s 超过 15s 上限",
                last_key,
            )

    # Prompt-level checks.  A missing section or a missing audio reference
    # cannot be fixed by arithmetic, so it goes back to the model as a defect.
    any_picture = False
    any_dialogue = False
    for field_name, shot in result.storyboard.items():
        prompt = shot.get("prompt") or ""
        if not prompt:
            continue
        for name in REF_FIELDS:
            if not re.search(rf"(?im)^\s*{re.escape(name)}\s*:", prompt):
                _add(
                    result.defects,
                    "MV_PROMPT_SECTION_MISSING",
                    f"prompt 缺少 {name} 段",
                    f"{field_name}.prompt",
                )
        if "<Audio 1>" not in prompt:
            _add(
                result.defects,
                "MV_PROMPT_AUDIO_REF_MISSING",
                "prompt 未引用 <Audio 1>",
                f"{field_name}.prompt",
            )
        if "<Picture 1>" in prompt or "<Subject 1>" in prompt:
            any_picture = True
        if "<d>" in prompt:
            any_dialogue = True
            missing_language = _dialogue_tags_missing_language(prompt)
            if missing_language:
                _add(
                    result.warnings,
                    "MV_DIALOGUE_LANGUAGE_MISSING",
                    f"有 {missing_language} 个 <d> 标签缺少 [Language] 语言标记",
                    f"{field_name}.prompt",
                )

    if lyrics_timeline and not any_dialogue:
        _add(
            result.defects,
            "MV_PROMPT_LYRICS_MISSING",
            "提供了时间轴歌词，但所有分镜都没有 <d> 歌词标签",
            "",
        )
    if not lyrics_timeline:
        if any_dialogue:
            _add(
                result.warnings,
                "MV_UNEXPECTED_DIALOGUE_TAG",
                "没有时间轴歌词，但 prompt 中出现 <d> 标签",
                "",
            )
        if not any_picture:
            _add(
                result.defects,
                "MV_SINGER_NOT_USED",
                "没有时间轴歌词时，歌手参考图至少应在一个分镜中出现",
                "",
            )

    first = result.storyboard.get("shot_1")
    if first and first.get("prompt"):
        if song_name and not _contains_text(first["prompt"], song_name):
            _add(
                result.defects,
                "MV_TITLE_NAME_MISSING",
                "首镜 prompt 缺少歌名",
                "shot_1.prompt",
            )
        if singer_name and not _contains_text(first["prompt"], singer_name):
            _add(
                result.defects,
                "MV_SINGER_NAME_MISSING",
                "首镜 prompt 缺少歌手名",
                "shot_1.prompt",
            )
    return result


def validate_shot_prompt(
    prompt: str,
    *,
    shot_index: int = 1,
    song_name: str = "",
    singer_name: str = "",
    lyrics_timeline: bool = False,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Validate a single edited shot prompt (used on textarea blur).

    This is intentionally narrower than whole-board normalization: timestamps
    and cross-shot continuity stay owned by the storyboard, while the prompt can
    be checked in isolation before it is saved.
    """
    defects: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    text = str(prompt or "").strip()
    field_name = f"shot_{shot_index}.prompt"
    if not text:
        _add(defects, "MV_PROMPT_EMPTY", "提示词不能为空", field_name)
        return defects, warnings

    for name in REF_FIELDS:
        if not re.search(rf"(?im)^\s*{re.escape(name)}\s*:", text):
            _add(
                defects,
                "MV_PROMPT_SECTION_MISSING",
                f"提示词缺少 {name} 段",
                field_name,
            )
    if "<Audio 1>" not in text:
        _add(
            defects,
            "MV_PROMPT_AUDIO_REF_MISSING",
            "提示词未引用 <Audio 1>",
            field_name,
        )
    has_dialogue = "<d>" in text
    missing_language = _dialogue_tags_missing_language(text)
    if missing_language:
        _add(
            warnings,
            "MV_DIALOGUE_LANGUAGE_MISSING",
            f"有 {missing_language} 个 <d> 标签缺少 [Language] 语言标记",
            field_name,
        )
    if lyrics_timeline and not has_dialogue:
        _add(
            warnings,
            "MV_PROMPT_LYRICS_OMITTED",
            "该镜没有 <d> 台词标签；纯器乐 / 空镜可忽略",
            field_name,
        )
    if not lyrics_timeline and has_dialogue:
        _add(
            warnings,
            "MV_UNEXPECTED_DIALOGUE_TAG",
            "没有时间轴歌词，但提示词中出现 <d> 标签",
            field_name,
        )
    if int(shot_index) == 1:
        if song_name and not _contains_text(text, song_name):
            _add(defects, "MV_TITLE_NAME_MISSING", "首镜提示词缺少歌名", field_name)
        if singer_name and not _contains_text(text, singer_name):
            _add(defects, "MV_SINGER_NAME_MISSING", "首镜提示词缺少歌手名", field_name)
    return defects, warnings


def repair_instruction(result: MvStoryboardResult, *, max_items: int = 8) -> str:
    """Build the follow-up user message that asks the model to fix defects."""
    lines = ["Your previous JSON failed validation. Fix every item below and return the complete corrected JSON object only."]
    for item in result.defects[:max_items]:
        field_name = item.get("field") or "-"
        lines.append(f"- [{item.get('code')}] {field_name}: {item.get('message')}")
    if len(result.defects) > max_items:
        lines.append(f"- ... and {len(result.defects) - max_items} more structural problems.")
    lines.append(
        "Keep the same creative intent. Do not return markdown fences, explanations, or partial shots."
    )
    return "\n".join(lines)


def _contains_text(prompt: str, needle: str) -> bool:
    text = str(needle or "").strip()
    if not text:
        return True
    if text.lower() in prompt.lower():
        return True
    # Latin titles may be quoted with straight or curly quotes; the substring
    # check above already covers that. Chinese names are exact.
    return False


def _add(bucket: list[dict[str, str]], code: str, message: str, field_name: str) -> None:
    bucket.append({"code": code, "message": message, "field": field_name})

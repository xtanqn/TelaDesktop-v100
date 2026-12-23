from __future__ import annotations

import base64
import json

from app import mv_prompt, paths


def _prompt(
    *,
    picture: bool = True,
    dialogue: bool = False,
    title: bool = True,
    audio: bool = True,
    sections: bool = True,
) -> str:
    parts = [
        "subject_definitions:",
        "<Subject 1> is the singer in <Picture 1>." if picture else "<Audio 1> is the song track.",
        "summary:",
        "[reference generation + audio reuse] A singer performs in a studio.",
        "retention_analysis:",
        "<Audio 1>: fully_copy - reused 1:1 as the complete final audio track.",
        "detailed_description:",
        "[Shot 1] The singer performs under a practical lamp.",
        "overall_soundscape:",
        "Ambient sound is taken from <Audio 1>.",
        "non_diegetic_music:",
        "The backing of <Audio 1> is reused unchanged.",
    ]
    text = "\n".join(parts)
    if audio:
        text += "\nThe complete audio track is copied from <Audio 1> unchanged."
    if dialogue:
        text += "\n<d>[Chinese] 测试歌词</d>"
    if title:
        text += '\nSong title "测试歌名" and singer credit "网络歌手" appear on screen.'
    if not sections:
        text = "The singer performs in a studio."
    return text


def _shot(start: str, end: str, prompt: str, duration: float | None = None) -> dict:
    return {
        "start_time": start,
        "end_time": end,
        "duration": duration if duration is not None else round(
            (mv_prompt.parse_time_ms(end) - mv_prompt.parse_time_ms(start)) / 1000.0, 3
        ),
        "prompt": prompt,
    }


def test_parse_time_formats() -> None:
    assert mv_prompt.parse_time_ms("00:14.990") == 14_990
    assert mv_prompt.parse_time_ms("02:22.530") == 142_530
    assert mv_prompt.parse_time_ms("1:02:03.004") == 3_723_004
    assert mv_prompt.parse_time_ms("00:00:14,990") == 14_990
    assert mv_prompt.parse_time_ms("14.99") == 14_990
    assert mv_prompt.parse_time_ms("[00:12.480]") == 12_480
    assert mv_prompt.parse_time_ms("bad") is None
    assert mv_prompt.parse_time_ms("00:99.000") is None


def test_format_time_ms_roundtrip() -> None:
    assert mv_prompt.format_time_ms(0) == "00:00.000"
    assert mv_prompt.format_time_ms(14_990) == "00:14.990"
    assert mv_prompt.format_time_ms(142_530) == "02:22.530"
    assert mv_prompt.format_time_ms(3_723_004) == "01:02:03.004"


def test_parse_srt_lyrics() -> None:
    raw = """1
00:00:14,990 --> 00:00:22,530
第一句歌词

2
00:00:22,530 --> 00:00:28,530
第二句歌词
"""
    lines = mv_prompt.parse_timed_lyrics(raw)
    assert [line["startMs"] for line in lines] == [14_990, 22_530]
    assert [line["endMs"] for line in lines] == [22_530, 28_530]
    assert lines[0]["text"] == "第一句歌词"
    assert mv_prompt.lyrics_have_timeline(raw) is True


def test_parse_bracket_lyrics() -> None:
    lines = mv_prompt.parse_timed_lyrics("[00:12.480] 第一句\n[00:18.000]第二句")
    assert [line["startMs"] for line in lines] == [12_480, 18_000]
    assert lines[0]["endMs"] is None
    assert lines[1]["text"] == "第二句"


def test_last_shot_extension_cannot_exceed_fifteen_seconds() -> None:
    data = {"shot_1": _shot("00:00.000", "00:14.800", _prompt(), duration=14.8)}
    result = mv_prompt.normalize_mv_storyboard(
        data,
        duration_ms=15_500,
        lyrics_timeline=True,
        song_name="测试歌名",
        singer_name="网络歌手",
    )
    codes = {item["code"] for item in result.defects}
    assert "MV_SHOT_TOO_LONG" in codes


def test_plain_lyrics_have_no_timeline() -> None:
    assert mv_prompt.parse_timed_lyrics("只有一句没有时间的歌词") == []
    assert mv_prompt.lyrics_have_timeline("") is False


def test_parse_storyboard_tolerates_fences_and_literal_newlines() -> None:
    raw = """```json
{"shot_1": {"start_time": "00:00.000", "end_time": "00:03.000",
"duration": 3, "prompt": "line one
line two"}}
```"""
    parsed = mv_prompt.parse_mv_storyboard(raw)
    assert parsed["shot_1"]["prompt"] == "line one\nline two"


def test_parse_storyboard_unwraps_storyboard_key() -> None:
    parsed = mv_prompt.parse_mv_storyboard('{"storyboard": {"shot_1": {"prompt": "x"}}}')
    assert "shot_1" in parsed


def test_parse_storyboard_repairs_trailing_comma() -> None:
    parsed = mv_prompt.parse_mv_storyboard('{"shot_1": {"prompt": "x",},}')
    assert parsed["shot_1"]["prompt"] == "x"


def test_normalize_valid_storyboard() -> None:
    data = {
        "shot_1": _shot("00:00.000", "00:05.000", _prompt()),
        "shot_2": _shot("00:05.000", "00:10.000", _prompt(dialogue=True)),
    }
    result = mv_prompt.normalize_mv_storyboard(
        data,
        duration_ms=10_000,
        lyrics_timeline=True,
        song_name="测试歌名",
        singer_name="网络歌手",
    )
    assert result.defects == []
    assert result.warnings == []
    assert list(result.storyboard) == ["shot_1", "shot_2"]
    assert result.storyboard["shot_1"]["start_time"] == "00:00.000"
    assert result.storyboard["shot_2"]["end_time"] == "00:10.000"
    assert result.total_duration_ms == 10_000


def test_normalize_snaps_gap_and_extends_tail() -> None:
    data = {
        "shot_1": _shot("00:00.000", "00:04.000", _prompt()),
        "shot_2": _shot("00:04.005", "00:09.500", _prompt(dialogue=True)),
    }
    result = mv_prompt.normalize_mv_storyboard(
        data,
        duration_ms=10_000,
        lyrics_timeline=True,
        song_name="测试歌名",
        singer_name="网络歌手",
    )
    assert result.defects == []
    assert result.storyboard["shot_2"]["start_time"] == "00:04.000"
    assert result.storyboard["shot_2"]["end_time"] == "00:10.000"
    codes = {item["code"] for item in result.warnings}
    assert "MV_SHOT_BOUNDARY_SNAPPED" in codes
    assert "MV_LAST_SHOT_EXTENDED" in codes


def test_normalize_reports_missing_sections_and_audio() -> None:
    data = {"shot_1": _shot("00:00.000", "00:03.000", _prompt(sections=False), duration=3)}
    result = mv_prompt.normalize_mv_storyboard(
        data,
        duration_ms=3_000,
        lyrics_timeline=False,
        song_name="测试歌名",
        singer_name="网络歌手",
    )
    codes = {item["code"] for item in result.defects}
    assert "MV_PROMPT_SECTION_MISSING" in codes
    assert "MV_PROMPT_AUDIO_REF_MISSING" in codes
    assert "MV_SINGER_NOT_USED" in codes


def test_normalize_empty_lyrics_rejects_dialogue_and_missing_singer() -> None:
    data = {
        "shot_1": _shot(
            "00:00.000",
            "00:03.000",
            _prompt(picture=False, dialogue=True, title=True),
        )
    }
    result = mv_prompt.normalize_mv_storyboard(
        data,
        duration_ms=3_000,
        lyrics_timeline=False,
        song_name="测试歌名",
        singer_name="网络歌手",
    )
    codes = {item["code"] for item in result.defects}
    warnings = {item["code"] for item in result.warnings}
    assert "MV_SINGER_NOT_USED" in codes
    assert "MV_UNEXPECTED_DIALOGUE_TAG" in warnings


def test_normalize_reports_title_names() -> None:
    data = {
        "shot_1": _shot(
            "00:00.000",
            "00:03.000",
            _prompt(title=False),
        )
    }
    result = mv_prompt.normalize_mv_storyboard(
        data,
        duration_ms=3_000,
        lyrics_timeline=True,
        song_name="测试歌名",
        singer_name="网络歌手",
    )
    codes = {item["code"] for item in result.defects}
    assert "MV_TITLE_NAME_MISSING" in codes
    assert "MV_SINGER_NAME_MISSING" in codes


def test_normalize_reports_overlap_and_tail() -> None:
    data = {
        "shot_1": _shot("00:00.000", "00:05.000", _prompt()),
        "shot_2": _shot("00:04.000", "00:08.000", _prompt()),
    }
    result = mv_prompt.normalize_mv_storyboard(
        data,
        duration_ms=10_000,
        lyrics_timeline=True,
        song_name="测试歌名",
        singer_name="网络歌手",
    )
    codes = {item["code"] for item in result.defects}
    assert "MV_SHOT_OVERLAP" in codes
    assert "MV_SONG_NOT_COVERED" in codes


def test_build_mv_messages_injects_skill_and_image() -> None:
    image = {"data": b"\x89PNG\r\n", "mime": "image/png"}
    messages = mv_prompt.build_mv_messages(
        song_name="测试歌名",
        singer_name="网络歌手",
        style="国风史诗",
        lyrics="1\n00:00:01,000 --> 00:00:03,000\n第一句",
        duration_s=12.5,
        image=image,
        image_name="singer.png",
    )
    system = messages[0]["content"]
    assert "Return exactly ONE JSON object" in system
    assert "h3-mv-spec-v2" in system or "MV" in system
    user = messages[1]["content"]
    text = user[0]["text"]
    assert "歌名：测试歌名" in text
    assert "时长：00:12.500" in text
    assert "歌手：网络歌手" in text
    assert "歌曲风格：国风史诗" in text
    assert "时间轴歌词" in text
    assert user[1]["type"] == "image_url"
    encoded = user[1]["image_url"]["url"].split(",", 1)[1]
    assert base64.b64decode(encoded) == b"\x89PNG\r\n"


def test_build_mv_messages_empty_lyrics_override() -> None:
    messages = mv_prompt.build_mv_messages(
        song_name="测试歌名",
        singer_name="网络歌手",
        style="",
        lyrics="",
        duration_s=10,
        image={"data": b"x", "mime": "image/jpeg"},
    )
    system = messages[0]["content"]
    assert "NO TIMESTAMPED LYRICS WERE SUPPLIED" in system
    assert "未指定" in messages[1]["content"][0]["text"]


def test_repair_instruction_lists_defects() -> None:
    result = mv_prompt.MvStoryboardResult(
        defects=[
            {"code": "MV_SHOT_GAP", "message": "有 100ms 空隙", "field": "shot_2.start_time"}
        ]
    )
    text = mv_prompt.repair_instruction(result)
    assert "MV_SHOT_GAP" in text
    assert "shot_2.start_time" in text
    assert "complete corrected JSON object only" in text


def test_bundled_skill_exists() -> None:
    path = paths.mv_skill_dir() / "SKILL.md"
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert "h3-mv-spec-v2" in text
    assert "MV 分镜表" in text


def test_validate_shot_prompt_accepts_complete_prompt() -> None:
    issues, warnings = mv_prompt.validate_shot_prompt(
        _prompt(dialogue=True),
        shot_index=1,
        song_name="测试歌名",
        singer_name="网络歌手",
        lyrics_timeline=True,
    )
    assert issues == []
    assert warnings == []


def test_validate_shot_prompt_reports_sections_and_audio() -> None:
    issues, warnings = mv_prompt.validate_shot_prompt(
        "<Audio 1> is copied unchanged.",
        shot_index=2,
        lyrics_timeline=False,
    )
    codes = {item["code"] for item in issues}
    assert "MV_PROMPT_SECTION_MISSING" in codes
    assert "MV_PROMPT_AUDIO_REF_MISSING" not in codes
    assert warnings == []


def test_validate_shot_prompt_requires_first_shot_title() -> None:
    issues, _warnings = mv_prompt.validate_shot_prompt(
        _prompt(title=False),
        shot_index=1,
        song_name="测试歌名",
        singer_name="网络歌手",
        lyrics_timeline=True,
    )
    codes = {item["code"] for item in issues}
    assert "MV_TITLE_NAME_MISSING" in codes
    assert "MV_SINGER_NAME_MISSING" in codes


def test_validate_shot_prompt_rejects_empty() -> None:
    issues, _warnings = mv_prompt.validate_shot_prompt("  ", shot_index=1)
    assert [item["code"] for item in issues] == ["MV_PROMPT_EMPTY"]


def test_validate_shot_prompt_checks_every_dialogue_tag() -> None:
    prompt = _prompt(dialogue=False) + (
        "\n<d>[Chinese] 第一句</d>\n<d>第二句没有语言标记</d>"
    )
    issues, warnings = mv_prompt.validate_shot_prompt(
        prompt,
        shot_index=2,
        lyrics_timeline=True,
    )
    assert issues == []
    assert any(item["code"] == "MV_DIALOGUE_LANGUAGE_MISSING" for item in warnings)
    assert "1" in next(
        item["message"]
        for item in warnings
        if item["code"] == "MV_DIALOGUE_LANGUAGE_MISSING"
    )


def test_normalize_checks_every_dialogue_tag() -> None:
    data = {
        "shot_1": _shot(
            "00:00.000",
            "00:03.000",
            _prompt(dialogue=False) + "\n<d>[Chinese] 第一句</d>\n<d>第二句</d>",
        )
    }
    result = mv_prompt.normalize_mv_storyboard(
        data,
        duration_ms=3_000,
        lyrics_timeline=True,
        song_name="测试歌名",
        singer_name="网络歌手",
    )
    codes = {item["code"] for item in result.warnings}
    assert "MV_DIALOGUE_LANGUAGE_MISSING" in codes

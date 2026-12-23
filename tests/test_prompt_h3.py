from __future__ import annotations

from app import prompt_h3


def test_mode_matrix() -> None:
    assert prompt_h3.target_for("t2v") == "T2VA"
    assert prompt_h3.target_for("pih3-fast") == "T2VA"
    assert prompt_h3.target_for("i2v", {"firstFrame": "a.png"}) == "I2VA"
    assert prompt_h3.target_for("i2v", {"lastFrame": "b.png"}) == "L2VA"
    assert (
        prompt_h3.target_for(
            "fl2va-keyframes", {"firstFrame": "a.png", "lastFrame": "b.png"}
        )
        == "FL2VA"
    )
    assert prompt_h3.target_for("fl2va-keyframes", {"firstFrame": "a.png"}) == "I2VA"
    assert prompt_h3.target_for("ref2va-multi") == "Ref2VA"
    assert prompt_h3.target_for("viggle-remake") == "Ref2VA"
    assert prompt_h3.target_for("image-16mp") is None
    assert prompt_h3.target_for("storyboard") is None


def test_alignment_instructions_are_verbatim() -> None:
    assert prompt_h3.instruction_for("I2VA", seconds=5, shots=2).startswith(
        "For the target video, at 0.00 seconds"
    )
    fl2 = prompt_h3.instruction_for("FL2VA", seconds=5, shots=2)
    assert "Picture 1 (from Shot 1)" in fl2
    assert "Picture 2 (from Shot 2)" in fl2
    assert "5.00-second" in fl2
    l2 = prompt_h3.instruction_for("L2VA", seconds=5.5, shots=3)
    assert "<Picture 1> (from [Shot 3])" in l2
    assert "5.50-second" in l2
    assert prompt_h3.instruction_for("T2VA", seconds=5, shots=1) == ""


def test_finalize_i2va_strips_fences_and_adds_instruction() -> None:
    raw = """```text
Here is the prompt.
integrated_multimodal_description: [Shot 1] A woman looks up.
overall_soundscape: Rain on glass.
non_diegetic_music: Soft piano.
```"""
    result = prompt_h3.finalize(raw, target="I2VA", seconds=5, shots=1)
    assert result["text"].startswith("For the target video")
    assert "Here is the prompt" not in result["text"]
    assert result["missing"] == []
    assert result["format"] == "base"
    assert result["h3Mode"] == "I2VA"


def test_finalize_ref2va_orders_six_sections() -> None:
    raw = """subject_definitions: <Picture 1> is the runner.
summary: A runner opens an umbrella.
retention_analysis: <Picture 1> is preserved.
detailed_description: [Shot 1] The runner opens the umbrella.
overall_soundscape: Rain and a click.
non_diegetic_music: N/A"""
    result = prompt_h3.finalize(raw, target="Ref2VA", seconds=5, shots=1)
    assert result["format"] == "ref2va"
    assert result["missing"] == []
    positions = [
        result["text"].index(field)
        for field in prompt_h3.REF_FIELDS
    ]
    assert positions == sorted(positions)


def test_finalize_reports_missing_fields() -> None:
    raw = "integrated_multimodal_description: [Shot 1] A cat."
    result = prompt_h3.finalize(raw, target="T2VA", seconds=5, shots=1)
    assert "overall_soundscape" in result["missing"]
    assert "non_diegetic_music" in result["missing"]


def test_labels_for_keyframes_and_refs() -> None:
    keyframes = prompt_h3.labels_for(
        {"mode": "fl2va-keyframes", "firstFrame": "a.png", "lastFrame": "b.png"}
    )
    assert [item["label"] for item in keyframes] == ["<Picture 1>", "<Picture 2>"]
    refs = prompt_h3.labels_for(
        {
            "mode": "ref2va-multi",
            "refs": [
                {"kind": "image", "name": "hero.png"},
                {"kind": "video", "name": "guide.mp4"},
                {"kind": "audio", "name": "voice.wav"},
            ],
        }
    )
    assert [item["label"] for item in refs] == [
        "<Picture 1>",
        "<Video 1>",
        "<Audio 1>",
    ]


def test_bundled_skill_contains_contract_anchors() -> None:
    base = prompt_h3.load_skill("T2VA")
    ref = prompt_h3.load_skill("Ref2VA")
    compact = prompt_h3.load_skill("T2VA", compact=True)
    assert "integrated_multimodal_description" in base
    assert "subject_definitions" in ref
    assert "overall_soundscape" in compact


def test_validate_warns_on_bad_timestamps_and_labels() -> None:
    text = (
        "For the target video, at 0.00 seconds into the target video, <Picture 1> "
        "(from [Shot 1]) is fully referenced.\n\n"
        "integrated_multimodal_description: [Shot 1] A cat. [Shot 2] At 00:09.000, "
        "the shot cuts to <Picture 9>.\n\n"
        "overall_soundscape: Rain.\n\n"
        "non_diegetic_music: N/A"
    )
    missing, warnings = prompt_h3.validate_prompt(
        text,
        target="I2VA",
        seconds=5,
        shots=1,
        labels=[{"label": "<Picture 1>", "kind": "keyframe", "note": "a.png"}],
    )
    assert missing == []
    assert any("超出时长" in item for item in warnings)
    assert any("镜头数超过" in item for item in warnings)
    assert any("<Picture 9>" in item for item in warnings)


def test_localized_headers_are_accepted() -> None:
    raw = (
        "综合多模态描述： [镜头 1] 一只白猫蹲在窗台上，午后逆光。\n\n"
        "整体声景： 雨点敲打玻璃。\n\n"
        "非叙事音乐： 无"
    )
    result = prompt_h3.finalize(raw, target="T2VA", seconds=5, shots=1)
    assert set(result["sections"]) == set(prompt_h3.BASE_FIELDS)
    assert result["missing"] == []
    assert result["text"].startswith("integrated_multimodal_description:")
    assert "一只白猫蹲在窗台上" in result["text"]


def test_localized_ref2va_headers_are_mapped() -> None:
    raw = (
        "主体定义： <Picture 1> 是一名白衣女子。\n"
        "摘要： 女子在雨中撑伞。\n"
        "保留度分析： 保留 <Picture 1> 的面部特征。\n"
        "详细描述： [镜头 1] 女子撑伞走过街口。\n"
        "整体声景： 雨声。\n"
        "非叙事音乐： 无"
    )
    result = prompt_h3.finalize(raw, target="Ref2VA", seconds=5, shots=1)
    assert result["format"] == "ref2va"
    assert result["missing"] == []
    # The six canonical sections come out in the engine's required order.
    positions = [result["text"].index(field) for field in prompt_h3.REF_FIELDS]
    assert positions == sorted(positions)


def test_localized_format_tokens_are_normalized() -> None:
    raw = (
        "integrated_multimodal_description: 【镜头 1】女子看向＜图片 1＞。"
        "在 00:03.5 切到特写，她说：<d>你好。</d>\n\n"
        "overall_soundscape: 雨声。\n\n"
        "non_diegetic_music: 无"
    )
    result = prompt_h3.finalize(
        raw,
        target="Ref2VA",
        seconds=5,
        shots=2,
        labels=[{"label": "<Picture 1>", "kind": "image", "note": "a.png"}],
        output_language="zh",
    )
    text = result["text"]
    assert "<Picture 1>" in text
    assert "【镜头" not in text
    assert "At 00:03.500" in text
    assert "<d>[Chinese] 你好。</d>" in text


def test_missing_first_shot_marker_is_added() -> None:
    raw = (
        "integrated_multimodal_description: 一只猫蹲在窗台上。\n\n"
        "overall_soundscape: 雨声。\n\n"
        "non_diegetic_music: 无"
    )
    result = prompt_h3.finalize(
        raw, target="T2VA", seconds=5, shots=1, output_language="zh"
    )
    assert "integrated_multimodal_description: [Shot 1] 一只猫蹲在窗台上。" in result["text"]
    assert not any("缺少 [Shot 1]" in item for item in result["warnings"])


def test_defects_flag_structural_problems() -> None:
    raw = "integrated_multimodal_description: A woman says hello.\n"
    result = prompt_h3.finalize(raw, target="T2VA", seconds=5, shots=1)
    assert "overall_soundscape" in result["defects"]
    assert any("台词标签" in item for item in result["defects"])
    assert prompt_h3.is_critical_warning("描述中出现说话/唱歌，但没有 <d>[语言] … </d> 台词标签")
    assert not prompt_h3.is_critical_warning("配音提示词偏长；1-3 句声音描述通常就够")


def test_numbered_and_bracketed_headers_are_accepted() -> None:
    numbered = (
        "1. integrated multimodal description: [Shot 1] A cat sits by the window.\n\n"
        "2. overall soundscape: Rain and a purr.\n\n"
        "3. non diegetic music: N/A"
    )
    result = prompt_h3.finalize(numbered, target="T2VA", seconds=5, shots=1)
    assert result["missing"] == []
    assert "overall_soundscape: Rain and a purr." in result["text"]

    bracketed = (
        "【integrated_multimodal_description】[Shot 1] 一只猫蹲在窗台上。\n"
        "【overall_soundscape】雨声。\n"
        "【non_diegetic_music】无"
    )
    result = prompt_h3.finalize(
        bracketed, target="T2VA", seconds=5, shots=1, output_language="zh"
    )
    assert result["missing"] == []
    assert "雨声。" in result["text"]


def test_context_budget() -> None:
    guide = "x" * 4000
    assert prompt_h3.fits_context(system=guide, brief="short", max_tokens=512, ctx=16384)
    assert not prompt_h3.fits_context(system=guide, brief="short", max_tokens=4096, ctx=2048)

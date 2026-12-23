from __future__ import annotations

from pathlib import Path

from app import prompt_facefix, prompt_h3
from app.config import SettingsStore
from app.events import EventBus
from app.llm_common import ChatResult
from app.prompt_language import (
    language_name,
    normalize_output_language,
)
from app.prompts import PromptService
from app.secrets import SecretStore


class FakeCloud:
    def __init__(self, contents: list[str]) -> None:
        self.contents = list(contents)
        self.calls: list[list[dict]] = []

    def configured(self) -> bool:
        return True

    def public(self) -> dict:
        return {"baseUrl": "https://example/v1", "model": "m", "keySet": True, "envKey": False}

    def chat(self, messages, **_kwargs) -> ChatResult:
        self.calls.append(messages)
        return ChatResult(self.contents.pop(0), "m", "stop", 1, {})


def _service(tmp_path: Path, cloud: FakeCloud, *, default_language: str = "en") -> PromptService:
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "promptAssistant": {
                "provider": "cloud",
                "cloud": {"baseUrl": "https://example/v1", "model": "m"},
                "defaults": {"language": default_language},
            }
        }
    )
    return PromptService(
        settings,
        SecretStore(tmp_path / "secrets.json"),
        EventBus(),
        cloud=cloud,
    )


ZH_BASE_TEXT = (
    "integrated_multimodal_description: [Shot 1] 一只猫蹲在窗台上。\n\n"
    "overall_soundscape: 雨声和轻柔的呼噜声。\n\n"
    "non_diegetic_music: 无"
)

EN_BASE_TEXT = (
    "integrated_multimodal_description: [Shot 1] A cat sits on the windowsill.\n\n"
    "overall_soundscape: Rain and a soft purr.\n\n"
    "non_diegetic_music: N/A"
)

ZH_DUB_TEXT = (
    "雨点砸在铁皮屋顶上。一个男人 (S1) 低声说话，声音很轻："
    "<d>[Chinese] 雨太大了。</d> 只要环境声。"
)


def test_normalize_output_language_aliases() -> None:
    assert normalize_output_language("zh-CN") == "zh"
    assert normalize_output_language("中文") == "zh"
    assert normalize_output_language("zh-hans") == "zh"
    assert normalize_output_language("en-US") == "en"
    assert normalize_output_language("English") == "en"
    assert normalize_output_language("fr") == "en"
    assert normalize_output_language(None) == "en"
    assert language_name("zh") == "Chinese"


def test_h3_output_language_is_passed_to_prompt_and_validation(tmp_path: Path) -> None:
    cloud = FakeCloud([ZH_BASE_TEXT, ZH_BASE_TEXT, EN_BASE_TEXT])
    service = _service(tmp_path, cloud)

    zh = service.optimize(
        {"mode": "t2v", "output": {"frames": 121}},
        "一只猫",
        "draft",
        {"outputLanguage": "zh"},
    )
    assert zh["meta"]["outputLanguage"] == "zh"
    system_zh = cloud.calls[0][0]["content"]
    assert " Description language: Simplified Chinese" in system_zh
    assert "OUTPUT LANGUAGE OVERRIDE (highest priority)" in system_zh
    assert "integrated_multimodal_description: [Shot 1] 午后逆光" in system_zh
    assert system_zh.rstrip().endswith("Return the prompt text only.")
    assert "output language: Chinese" in cloud.calls[0][1]["content"]
    assert not any("与所选输出语言" in item for item in zh["prompt"]["warnings"])
    assert zh["meta"]["repaired"] is False

    # Chinese answer while English is requested: flagged as a language mismatch
    # and given one repair pass instead of silently returning Chinese.
    en = service.optimize(
        {"mode": "t2v", "output": {"frames": 121}},
        "A cat",
        "draft",
        {"outputLanguage": "en"},
    )
    assert en["meta"]["outputLanguage"] == "en"
    assert " Description language: English" in cloud.calls[1][0]["content"]
    assert "与所选输出语言" in cloud.calls[2][-1]["content"]
    assert en["meta"]["repaired"] is True
    assert en["prompt"]["text"].startswith("integrated_multimodal_description: [Shot 1] A cat")
    assert "Keep all descriptive field content in Simplified Chinese." not in cloud.calls[2][-1][
        "content"
    ]


def test_saved_default_language_is_used_and_option_overrides(tmp_path: Path) -> None:
    cloud = FakeCloud([ZH_BASE_TEXT, ZH_BASE_TEXT, EN_BASE_TEXT])
    service = _service(tmp_path, cloud, default_language="zh")

    default = service.optimize(
        {"mode": "t2v", "output": {"frames": 121}}, "A cat", "draft"
    )
    assert default["meta"]["outputLanguage"] == "zh"
    assert "Simplified Chinese" in cloud.calls[0][0]["content"]

    override = service.optimize(
        {"mode": "t2v", "output": {"frames": 121}},
        "A cat",
        "draft",
        {"outputLanguage": "en"},
    )
    assert override["meta"]["outputLanguage"] == "en"
    assert " Description language: English" in cloud.calls[1][0]["content"]
    assert override["prompt"]["text"].startswith("integrated_multimodal_description: [Shot 1] A cat")


def test_dub_output_language_in_system_and_validation(tmp_path: Path) -> None:
    cloud = FakeCloud([ZH_DUB_TEXT])
    result = _service(tmp_path, cloud).optimize(
        {"mode": "dub", "dub": {"source": ""}},
        "rain on a tin roof",
        "polish",
        {"existingPrompt": "rain on a tin roof", "outputLanguage": "zh"},
    )
    assert result["meta"]["outputLanguage"] == "zh"
    system = cloud.calls[0][0]["content"]
    assert "ready-to-render Chinese prompt" in system
    assert "Write the final prompt in Chinese" in system
    assert not any("正文建议用英文" in item for item in result["prompt"]["warnings"])


def test_dub_english_keeps_original_language_rule(tmp_path: Path) -> None:
    cloud = FakeCloud([ZH_DUB_TEXT])
    result = _service(tmp_path, cloud).optimize(
        {"mode": "dub", "dub": {"source": ""}},
        "rain on a tin roof",
        "polish",
        {"existingPrompt": "rain on a tin roof", "outputLanguage": "en"},
    )
    system = cloud.calls[0][0]["content"]
    assert "ready-to-render English prompt" in system
    assert "If the brief is in Chinese" in system
    assert any("正文建议用英文" in item for item in result["prompt"]["warnings"])


def test_facefix_output_language_controls_system_and_style() -> None:
    messages_en = prompt_facefix.build_messages(
        existing="sharpen",
        canvas_kind="image",
        facefix=True,
        denoise=0.65,
        output_language="en",
    )
    assert "ONE short English sentence" in messages_en[0]["content"]
    assert "8-40 words" in messages_en[1]["content"]

    messages_zh = prompt_facefix.build_messages(
        existing="sharpen",
        canvas_kind="image",
        facefix=True,
        denoise=0.65,
        output_language="zh",
    )
    assert "Simplified Chinese" in messages_zh[0]["content"]
    assert "20-80 Chinese characters" in messages_zh[1]["content"]
    assert "8-40 words" not in messages_zh[0]["content"]


def test_facefix_service_records_output_language(tmp_path: Path) -> None:
    cloud = FakeCloud(["清晰自然的眼睛、嘴唇与皮肤纹理，匹配她的样子。"])
    result = _service(tmp_path, cloud).optimize(
        {
            "mode": "inpaint",
            "inpaint": {
                "canvas": "D:/clips/canvas.png",
                "mask": "D:/clips/mask.png",
                "facefix": True,
                "denoise": 0.65,
            },
        },
        "make her eyes sharper",
        "polish",
        {"existingPrompt": "make her eyes sharper", "outputLanguage": "zh"},
    )
    assert result["meta"]["outputLanguage"] == "zh"
    assert "Simplified Chinese" in cloud.calls[0][0]["content"]


def test_h3_validate_cjk_warning_only_for_english_output() -> None:
    text = (
        "integrated_multimodal_description: [Shot 1] 一只白猫蹲在午后逆光的窗台上，"
        "毛发边缘被阳光勾出金边，镜头缓慢推近，猫转头看向窗外。\n\n"
        "overall_soundscape: 窗外的鸟鸣与远处的车流声。\n\n"
        "non_diegetic_music: N/A"
    )
    _, en_warnings = prompt_h3.validate_prompt(
        text, target="T2VA", seconds=5, shots=1, labels=[], output_language="en"
    )
    _, zh_warnings = prompt_h3.validate_prompt(
        text, target="T2VA", seconds=5, shots=1, labels=[], output_language="zh"
    )
    assert any("输出语言" in item for item in en_warnings)
    assert not any("输出语言" in item for item in zh_warnings)

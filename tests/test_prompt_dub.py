from __future__ import annotations

from pathlib import Path

from app import prompt_dub
from app.config import SettingsStore
from app.events import EventBus
from app.llm_common import ChatResult, LlmError
from app.promptlib import builtin_prompts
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


def _service(tmp_path: Path, cloud: FakeCloud) -> PromptService:
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update(
        {
            "promptAssistant": {
                "provider": "cloud",
                "cloud": {"baseUrl": "https://example/v1", "model": "m"},
            }
        }
    )
    return PromptService(
        settings,
        SecretStore(tmp_path / "secrets.json"),
        EventBus(),
        cloud=cloud,
    )


DUB_SPEC = {
    "mode": "dub",
    "dub": {"source": ""},
    "prompt": {"text": "rain on a tin roof", "negative": ""},
}

GOOD_TEXT = (
    "Rain hammers a corrugated metal roof and drips into a puddle. "
    "A man (S1), close to the camera with a low voice, says quietly: "
    "<d>[Chinese] 雨太大了。</d> Ambient sound only."
)


def test_finalize_returns_dub_envelope() -> None:
    result = prompt_dub.finalize("```text\n" + GOOD_TEXT + "\n```", seconds=5)
    assert result["format"] == "dub"
    assert result["h3Mode"] == "DUB"
    assert result["sections"] == {}
    assert result["missing"] == []
    assert result["warnings"] == []
    assert result["text"].startswith("Rain hammers")


def test_finalize_strips_preface_and_quotes() -> None:
    result = prompt_dub.finalize('Here is the prompt:\n"Rain on a roof."')
    assert result["text"] == "Rain on a roof."


def test_validate_flags_reference_labels_and_geometry() -> None:
    warnings = prompt_dub.validate(
        "Rain on <Picture 1> at 1920x1080, cinematic.", seconds=5
    )
    joined = " | ".join(warnings)
    assert "<Picture N>" in joined
    assert "分辨率" in joined


def test_validate_requires_dialogue_tags_and_speaker_ids() -> None:
    no_tag = prompt_dub.validate("A man says hello to the camera.", seconds=5)
    assert any("台词标签" in item for item in no_tag)

    no_speaker = prompt_dub.validate("A man says: <d>[English] Hello there.</d>", seconds=5)
    assert any("说话人 ID" in item for item in no_speaker)


def test_validate_budgets_spoken_words_by_duration() -> None:
    long_line = "<d>[English] " + " ".join(["word"] * 40) + ".</d>"
    warnings = prompt_dub.validate(f"A woman (S1) says: {long_line}", seconds=3)
    assert any("2-3 词/秒" in item for item in warnings)


def test_validate_rejects_empty_dialogue_tag() -> None:
    warnings = prompt_dub.validate("A man (S1) says: <d>[English] </d>", seconds=5)
    assert any("空" in item for item in warnings)


def test_validate_flags_field_names() -> None:
    warnings = prompt_dub.validate(
        "overall_soundscape: rain\nnon_diegetic_music: N/A", seconds=5
    )
    assert any("字段名" in item for item in warnings)


def test_builtin_dub_template_matches_the_spec() -> None:
    template = next(item for item in builtin_prompts() if item["id"] == "builtin:dub")
    assert prompt_dub.validate(template["text"], seconds=5) == []


def test_optimize_dub_rewrites_without_h3_fields(tmp_path: Path) -> None:
    cloud = FakeCloud([GOOD_TEXT])
    result = _service(tmp_path, cloud).optimize(
        DUB_SPEC, "rain on a tin roof", "polish", {"existingPrompt": "rain on a tin roof"}
    )
    assert result["prompt"]["format"] == "dub"
    assert result["prompt"]["h3Mode"] == "DUB"
    assert result["prompt"]["warnings"] == []
    assert result["meta"]["dub"] == {"durationSeconds": None, "source": ""}
    system = cloud.calls[0][0]["content"]
    assert "--dub" in system
    assert "<d>[Language] ... </d>" in system


def test_optimize_dub_uses_duration_hint_for_budget(tmp_path: Path) -> None:
    cloud = FakeCloud([GOOD_TEXT])
    service = _service(tmp_path, cloud)
    result = service.optimize(
        DUB_SPEC, "rain", "polish", {"existingPrompt": "rain", "durationSeconds": 3}
    )
    assert result["meta"]["dub"]["durationSeconds"] == 3.0
    system = cloud.calls[0][0]["content"]
    assert "6-9 spoken words" in system


def test_optimize_dub_repairs_missing_dialogue_tags(tmp_path: Path) -> None:
    cloud = FakeCloud(["A man says hello over the rain.", GOOD_TEXT])
    result = _service(tmp_path, cloud).optimize(
        DUB_SPEC, "rain", "polish", {"existingPrompt": "rain", "durationSeconds": 5}
    )
    assert result["meta"]["repaired"] is True
    assert result["prompt"]["warnings"] == []
    assert len(cloud.calls) == 2


def test_optimize_dub_rejects_empty_input(tmp_path: Path) -> None:
    service = _service(tmp_path, FakeCloud([]))
    try:
        service.optimize({"mode": "dub", "dub": {"source": ""}}, "", "polish")
    except LlmError as exc:
        assert exc.code == "PROMPT_EMPTY_BRIEF"
    else:  # pragma: no cover - the call must raise
        raise AssertionError("expected PROMPT_EMPTY_BRIEF")


def test_optimize_dub_reports_empty_model_output(tmp_path: Path) -> None:
    service = _service(tmp_path, FakeCloud(["   "]))
    try:
        service.optimize(DUB_SPEC, "rain", "polish", {"existingPrompt": "rain"})
    except LlmError as exc:
        assert exc.code == "PROMPT_EMPTY_RESULT"
    else:  # pragma: no cover - the call must raise
        raise AssertionError("expected PROMPT_EMPTY_RESULT")

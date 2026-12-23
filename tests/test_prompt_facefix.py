from __future__ import annotations

from pathlib import Path

from app import prompt_facefix
from app.config import SettingsStore
from app.events import EventBus
from app.llm_common import ChatResult, LlmError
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


GOOD_TEXT = (
    "Sharp natural eyes, lips and skin texture with visible pores and fine lines, "
    "matching her exact likeness under the canvas's warm side light."
)

INPAINT_SPEC = {
    "mode": "inpaint",
    "inpaint": {
        "canvas": "D:/clips/canvas.mp4",
        "mask": "D:/clips/mask.png",
        "facefix": True,
        "denoise": 0.35,
    },
    "prompt": {"text": "make her eyes and skin sharper", "negative": ""},
}


def test_system_prompt_forbids_the_wrong_thing() -> None:
    system = prompt_facefix.SYSTEM.lower()
    assert "masked region" in system
    assert "identity" in system
    assert "skin texture" in system
    assert "camera" in system
    assert "before" in system and "after" in system


def test_system_prompt_carries_official_tela_shape() -> None:
    system = prompt_facefix.SYSTEM.lower()
    # Official examples / wording from tela's docs and task playbooks.
    assert "matching her exact likeness" in system
    assert "matching <picture 1>" in system
    assert "--denoise 0.65" in system
    assert "8-40 words" in system
    assert "a photo of" in system  # explicitly forbidden as an opener


def test_build_messages_lists_reference_labels() -> None:
    user = prompt_facefix.build_messages(
        existing="sharpen",
        canvas_kind="image",
        facefix=True,
        denoise=0.65,
        image_refs=2,
        refmods=1,
    )[1]["content"]
    assert "<Picture 1>, <Picture 2>" in user
    assert "refmod latents: 1" in user

    plain = prompt_facefix.build_messages(
        existing="sharpen", canvas_kind="image", facefix=True, denoise=0.65
    )[1]["content"]
    assert "REFERENCES AVAILABLE" not in plain


def test_build_messages_carries_draft_and_canvas_kind() -> None:
    messages = prompt_facefix.build_messages(
        existing="make her eyes and skin sharper",
        canvas_kind="video",
        facefix=True,
        denoise=0.35,
    )
    assert messages[0]["role"] == "system"
    assert "masked region" in messages[0]["content"].lower()
    user = messages[1]["content"]
    assert "make her eyes and skin sharper" in user
    assert "kind: video" in user
    assert "facefix: on" in user
    assert "denoise: 0.35" in user


def test_build_messages_omits_full_denoise_and_flags_off() -> None:
    user = prompt_facefix.build_messages(
        existing="clean the lips", canvas_kind="image", facefix=False, denoise=1.0
    )[1]["content"]
    assert "kind: image" in user
    assert "facefix: off" in user
    assert "denoise" not in user


def test_finalize_strips_fences_prefix_and_quotes() -> None:
    raw = '```text\nPrompt: "Sharp natural eyes,\nand skin texture."\n```'
    result = prompt_facefix.finalize(raw)
    assert result["text"] == "Sharp natural eyes, and skin texture."
    assert result["warnings"] == []


def test_finalize_strips_chinese_prefix_and_collapses_newlines() -> None:
    result = prompt_facefix.finalize("提示词： 清晰自然的眼睛\n以及皮肤纹理。")
    assert result["text"] == "清晰自然的眼睛 以及皮肤纹理。"


def test_finalize_truncates_at_word_boundary() -> None:
    raw = "word " * 200
    result = prompt_facefix.finalize(raw)
    assert len(result["text"]) <= prompt_facefix.MAX_CHARS
    assert "too_long" in result["warnings"]
    assert not result["text"].endswith(" ")
    assert "word" in result["text"]


def test_finalize_warns_on_banned_content() -> None:
    camera = prompt_facefix.finalize("Slow camera pan across sharper eyes.")
    assert "camera" in camera["warnings"]

    mask = prompt_facefix.finalize("Paint inside the mask with sharper lips.")
    assert "mask" in mask["warnings"]

    overlay = prompt_facefix.finalize("A before and after split of her face.")
    assert "overlay" in overlay["warnings"]

    framing = prompt_facefix.finalize("A photo of a woman with sharper eyes.")
    assert "framing" in framing["warnings"]


def test_finalize_warns_when_the_prompt_is_too_verbose() -> None:
    long = " ".join(["word"] * (prompt_facefix.MAX_WORDS_WARN + 1))
    assert "verbose" in prompt_facefix.finalize(long)["warnings"]
    assert prompt_facefix.finalize(GOOD_TEXT)["warnings"] == []


def test_optimize_inpaint_routes_to_facefix(tmp_path: Path) -> None:
    cloud = FakeCloud([GOOD_TEXT])
    result = _service(tmp_path, cloud).optimize(
        INPAINT_SPEC,
        "make her eyes and skin sharper",
        "polish",
        {"existingPrompt": "make her eyes and skin sharper"},
    )
    assert result["prompt"]["text"] == GOOD_TEXT
    assert result["prompt"]["warnings"] == []
    assert result["meta"]["provider"] == "cloud"
    assert result["meta"]["model"] == "m"
    assert result["meta"]["mode"] == "inpaint"
    assert result["meta"]["inpaint"] == {
        "canvasKind": "video",
        "facefix": True,
        "denoise": 0.35,
    }
    assert len(cloud.calls) == 1
    system = cloud.calls[0][0]["content"]
    assert "masked region" in system.lower()
    assert "skin texture" in system.lower()
    user = cloud.calls[0][1]["content"]
    assert "kind: video" in user
    assert "make her eyes and skin sharper" in user


def test_optimize_inpaint_uses_brief_when_no_existing(tmp_path: Path) -> None:
    cloud = FakeCloud([GOOD_TEXT])
    result = _service(tmp_path, cloud).optimize(
        INPAINT_SPEC, "sharpen the lips", "polish"
    )
    assert result["prompt"]["text"] == GOOD_TEXT
    assert "sharpen the lips" in cloud.calls[0][1]["content"]


def test_optimize_inpaint_passes_reference_labels(tmp_path: Path) -> None:
    cloud = FakeCloud([GOOD_TEXT])
    spec = {
        **INPAINT_SPEC,
        "refs": [
            {"kind": "image", "path": "D:/faces/face.png"},
            {"kind": "audio", "path": "D:/audio/voice.wav"},
        ],
        "refmods": [{"ref": "dama_1mp"}],
    }
    _service(tmp_path, cloud).optimize(
        spec, "sharpen", "polish", {"existingPrompt": "sharpen"}
    )
    user = cloud.calls[0][1]["content"]
    assert "<Picture 1>" in user
    assert "<Picture 2>" not in user  # audio refs do not get picture labels
    assert "refmod latents: 1" in user


def test_optimize_inpaint_rejects_empty_input(tmp_path: Path) -> None:
    service = _service(tmp_path, FakeCloud([]))
    try:
        service.optimize(INPAINT_SPEC, "", "polish")
    except LlmError as exc:
        assert exc.code == "PROMPT_EMPTY_BRIEF"
    else:  # pragma: no cover - the call must raise
        raise AssertionError("expected PROMPT_EMPTY_BRIEF")


def test_optimize_inpaint_reports_empty_model_output(tmp_path: Path) -> None:
    service = _service(tmp_path, FakeCloud(["   "]))
    try:
        service.optimize(INPAINT_SPEC, "sharpen", "polish", {"existingPrompt": "sharpen"})
    except LlmError as exc:
        assert exc.code == "PROMPT_EMPTY_RESULT"
    else:  # pragma: no cover - the call must raise
        raise AssertionError("expected PROMPT_EMPTY_RESULT")

"""Reusable prompt snippets: user library on disk plus read-only built-ins.

The workbench prompt card is the only editor, so this store deliberately keeps
the data model smaller than a Spec: a title, free-form text, tags and an
optional mode hint. Loading a snippet *replaces or appends prompt text*; it never
touches sampling / output parameters (those belong to drafts and presets).

Storage follows the other user stores: one JSON file per snippet under
``config/prompts``, atomic writes, a size cap, and a ``builtin:`` prefix for
code-defined templates that cannot be edited or deleted.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .drafts import RESERVED, DRAFT_ID_RE
from .util import atomic_write_json, now_iso, read_json

PROMPT_ID_RE = DRAFT_ID_RE
BUILTIN_PREFIX = "builtin:"
MAX_PROMPT_BYTES = 256 * 1024
MAX_TITLE = 120
MAX_TEXT = 64 * 1024
MAX_TAGS = 12
MAX_TAG_LEN = 24
MAX_IMPORT = 200


class PromptLibraryError(ValueError):
    """A user-correctable prompt-library problem."""

    def __init__(self, message: str, code: str = "PROMPT_LIBRARY_INVALID") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def _builtin(
    prompt_id: str,
    title: str,
    tags: list[str],
    text: str,
    *,
    mode: str = "",
) -> dict[str, Any]:
    return {
        "id": prompt_id,
        "title": title,
        "tags": tags,
        "text": text.strip() + "\n",
        "mode": mode,
        "builtin": True,
        "createdAt": "",
        "updatedAt": "",
    }


BUILTIN_PROMPTS: tuple[dict[str, Any], ...] = (
    _builtin(
        "builtin:h3-ref2va",
        "H3 · Ref2VA 六段式骨架",
        ["内置", "Ref2VA", "六段式"],
        """
subject_definitions:
<Picture 1> is the protagonist. State age, build, hair, outfit and one identifying detail.
summary:
One sentence describing the story, location and emotional turn.
retention_analysis:
<Picture 1> — keep face shape, hairstyle and outfit; allow lighting and camera angle to change.
detailed_description:
[Shot 1] Wide establishing shot; describe camera, subject action and environment.
[Shot 2] Medium shot; describe the key beat and how the subject reacts.
[Shot 3] Close-up; describe the final expression and the last visible action.
overall_soundscape:
Room tone, footsteps, cloth movement and other diegetic sounds in sync with the action.
non_diegetic_music:
Restrained score; state instrumentation, tempo and where it enters or drops out.
""".strip(),
    ),
    _builtin(
        "builtin:h3-t2va",
        "H3 · T2VA 三字段骨架",
        ["内置", "T2VA", "三字段"],
        """
integrated_multimodal_description:
A cinematic shot of [subject] in [location]. Describe composition, lens, lighting, subject action and camera movement in one continuous paragraph.
overall_soundscape:
Diegetic ambience and action sounds only; no music and no dialogue.
non_diegetic_music:
Describe score genre, instrumentation and dynamics, or write "none".
""".strip(),
    ),
    _builtin(
        "builtin:character-ref",
        "角色替换 · 多参考模板",
        ["内置", "Ref2VA", "角色"],
        """
subject_definitions:
<Picture 1> supplies the protagonist's face and hair. <Picture 2> supplies the outfit and material details. Keep both identities consistent in every shot.
summary:
The character walks through a rain-soaked night market and pauses under a neon sign.
retention_analysis:
<Picture 1> — preserve facial structure and hairstyle. <Picture 2> — preserve garment silhouette and fabric.
detailed_description:
[Shot 1] Tracking shot from behind as the character enters the crowd.
[Shot 2] Profile medium close-up as neon light sweeps across the face.
[Shot 3] The character looks directly at camera and exhales; rain droplets catch the light.
overall_soundscape:
Rain on awnings, crowd murmur, wet footsteps, distant traffic.
non_diegetic_music:
Low synth drone with a slow pulse; no melody until the final shot.
""".strip(),
    ),
    _builtin(
        "builtin:shot-fragment",
        "镜头片段 · 单镜动作",
        ["内置", "片段", "动作"],
        """
[Shot] Medium tracking shot, 35mm lens. The subject pushes open a metal door and steps into a dim corridor; dust drifts through a shaft of window light. Camera follows at shoulder height, then settles as the subject stops and listens. Sound: door hinge, footsteps, distant ventilation hum.
""".strip(),
    ),
    _builtin(
        "builtin:dialogue",
        "台词片段 · 中英双语",
        ["内置", "片段", "台词"],
        """
[Shot] Medium close-up on two people at a rainy window, soft window light from screen left.
Woman: <d>[Chinese] 雨越下越大了，我们得在天黑前离开。</d>
Man: <d>[English] Then stop talking and help me with the bags.</d>
Sound: rain against glass, bags shifting, a short breath before the reply.
""".strip(),
    ),
    _builtin(
        "builtin:dub",
        "配音 · 声音层",
        ["内置", "配音", "声音"],
        """
A narrow wet alley behind a restaurant kitchen at night. Steady rain hammers a metal awning and drips into a puddle; a wooden back door creaks open, boots step onto wet concrete, and a plastic crate scrapes across the ground. A man (S1), close to the camera with a low, tired voice, says quietly: <d>[Chinese] 雨太大了，先回去吧。</d> Ambient sound only.
""".strip(),
    ),
    _builtin(
        "builtin:negative",
        "负面提示词 · 通用",
        ["内置", "负面提示词"],
        """
watermark, logo, text overlay, subtitles, border, frame, signature, low resolution, blurry, out of focus, distorted face, extra fingers, malformed hands, duplicate limbs, warped geometry, oversaturated, flat lighting, plastic skin, cartoon, anime, 3d render
""".strip(),
    ),
)


def builtin_prompts() -> list[dict[str, Any]]:
    return [json.loads(json.dumps(item)) for item in BUILTIN_PROMPTS]


def _is_builtin(value: Any) -> bool:
    return str(value or "").startswith(BUILTIN_PREFIX)


def _tags(value: Any) -> list[str]:
    raw = value if isinstance(value, list) else str(value or "").replace("，", ",").split(",")
    seen: set[str] = set()
    tags: list[str] = []
    for item in raw:
        tag = str(item or "").strip().lstrip("#").strip()
        if not tag:
            continue
        if len(tag) > MAX_TAG_LEN:
            raise PromptLibraryError(f"单个标签最多 {MAX_TAG_LEN} 个字符", "PROMPT_LIBRARY_TAGS")
        key = tag.lower()
        if key in seen:
            continue
        seen.add(key)
        tags.append(tag)
        if len(tags) > MAX_TAGS:
            raise PromptLibraryError(f"标签最多 {MAX_TAGS} 个", "PROMPT_LIBRARY_TAGS")
    return tags


def _slug(title: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return text[:48] or "prompt"


def _path(root: Path, prompt_id: str) -> Path:
    if _is_builtin(prompt_id):
        raise PromptLibraryError("内置模板只读", "PROMPT_LIBRARY_BUILTIN_READONLY")
    if not PROMPT_ID_RE.match(str(prompt_id or "")) or str(prompt_id).split(".")[0].lower() in RESERVED:
        raise PromptLibraryError(f"提示词标识不合法：{prompt_id}", "PROMPT_LIBRARY_ID_INVALID")
    return root / f"{prompt_id}.json"


def _item_from_file(path: Path) -> dict[str, Any] | None:
    raw = read_json(path, None)
    if not isinstance(raw, dict):
        return None
    text = raw.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return {
        "id": path.stem,
        "title": str(raw.get("title") or path.stem),
        "tags": [str(tag) for tag in raw.get("tags") or [] if str(tag).strip()],
        "text": text,
        "mode": str(raw.get("mode") or ""),
        "builtin": False,
        "createdAt": str(raw.get("createdAt") or ""),
        "updatedAt": str(raw.get("updatedAt") or ""),
        "sizeBytes": size,
    }


class PromptLibrary:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def list(self) -> list[dict[str, Any]]:
        items = builtin_prompts()
        if self.root.is_dir():
            for path in sorted(self.root.glob("*.json")):
                if not PROMPT_ID_RE.match(path.stem):
                    continue
                item = _item_from_file(path)
                if item is not None:
                    items.append(item)
        items.sort(
            key=lambda item: (0 if item["builtin"] else 1, item.get("updatedAt") or ""),
            reverse=False,
        )
        # Built-ins keep their curated order; user items are newest first.
        builtins = [item for item in items if item["builtin"]]
        user = [item for item in items if not item["builtin"]]
        user.sort(key=lambda item: item.get("updatedAt") or "", reverse=True)
        return builtins + user

    def tags(self) -> list[str]:
        seen: dict[str, str] = {}
        for item in self.list():
            for tag in item["tags"]:
                seen.setdefault(tag.lower(), tag)
        return sorted(seen.values(), key=lambda tag: tag.lower())

    def get(self, prompt_id: str) -> dict[str, Any]:
        for item in self.list():
            if item["id"] == prompt_id:
                return item
        raise PromptLibraryError(f"提示词不存在：{prompt_id}", "PROMPT_LIBRARY_NOT_FOUND")

    def save(
        self,
        prompt_id: str | None,
        *,
        title: str,
        text: str,
        tags: Any = None,
        mode: str = "",
    ) -> dict[str, Any]:
        title = str(title or "").strip()
        if not title:
            raise PromptLibraryError("请填写标题", "PROMPT_LIBRARY_INVALID")
        if len(title) > MAX_TITLE:
            raise PromptLibraryError(f"标题最多 {MAX_TITLE} 个字符", "PROMPT_LIBRARY_INVALID")
        if not isinstance(text, str) or not text.strip():
            raise PromptLibraryError("提示词内容不能为空", "PROMPT_LIBRARY_INVALID")
        if len(text) > MAX_TEXT:
            raise PromptLibraryError(f"提示词内容最多 {MAX_TEXT} 个字符", "PROMPT_LIBRARY_INVALID")
        tag_list = _tags(tags)

        if prompt_id:
            path = _path(self.root, prompt_id)
        else:
            base = _slug(title)
            candidate = base
            index = 2
            while (self.root / f"{candidate}.json").exists():
                candidate = f"{base}-{index}"
                index += 1
            path = self.root / f"{candidate}.json"

        encoded = json.dumps({"title": title, "text": text, "tags": tag_list}).encode("utf-8")
        if len(encoded) > MAX_PROMPT_BYTES:
            raise PromptLibraryError("提示词内容过大（上限 256 KB）", "PROMPT_LIBRARY_TOO_LARGE")
        self.root.mkdir(parents=True, exist_ok=True)
        existing = read_json(path, None)
        existing = existing if isinstance(existing, dict) else {}
        stamp = now_iso()
        atomic_write_json(
            path,
            {
                "schema": 1,
                "id": path.stem,
                "title": title,
                "tags": tag_list,
                "text": text,
                "mode": str(mode or "").strip(),
                "createdAt": str(existing.get("createdAt") or "") or stamp,
                "updatedAt": stamp,
                "savedAtEpoch": time.time(),
            },
        )
        return self.get(path.stem)

    def delete(self, prompt_id: str) -> bool:
        path = _path(self.root, prompt_id)
        if not path.is_file():
            raise PromptLibraryError(f"提示词不存在：{prompt_id}", "PROMPT_LIBRARY_NOT_FOUND")
        path.unlink()
        return True

    def export(self, path: str | Path) -> dict[str, Any]:
        target = Path(path).expanduser()
        if target.suffix.lower() != ".json":
            raise PromptLibraryError("导出文件必须使用 .json 后缀", "PROMPT_LIBRARY_INVALID")
        payload = {
            "schema": 1,
            "exportedAt": now_iso(),
            "prompts": [item for item in self.list() if not item["builtin"]],
        }
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(target, payload)
        except OSError as exc:
            raise PromptLibraryError(f"无法写入导出文件：{exc}", "PROMPT_LIBRARY_INVALID") from exc
        return {"path": str(target), "count": len(payload["prompts"])}

    def import_file(self, path: str | Path) -> dict[str, Any]:
        source = Path(path).expanduser()
        if not source.is_file():
            raise PromptLibraryError(f"找不到文件：{source}", "PROMPT_LIBRARY_INVALID")
        raw = read_json(source, None)
        if isinstance(raw, dict):
            items = raw.get("prompts")
        else:
            items = raw
        if not isinstance(items, list) or not items:
            raise PromptLibraryError("文件里没有可导入的提示词", "PROMPT_LIBRARY_INVALID")
        if len(items) > MAX_IMPORT:
            raise PromptLibraryError(f"一次最多导入 {MAX_IMPORT} 条", "PROMPT_LIBRARY_INVALID")

        imported: list[dict[str, Any]] = []
        skipped: list[str] = []
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                skipped.append(f"第 {index + 1} 条不是对象")
                continue
            title = str(item.get("title") or "").strip()
            text = item.get("text")
            if not title or not isinstance(text, str) or not text.strip():
                skipped.append(f"第 {index + 1} 条缺少标题或正文")
                continue
            try:
                saved = self.save(
                    None,
                    title=title,
                    text=text,
                    tags=item.get("tags"),
                    mode=str(item.get("mode") or ""),
                )
            except PromptLibraryError as exc:
                skipped.append(f"{title}：{exc.message}")
                continue
            imported.append(saved)
        if not imported and skipped:
            raise PromptLibraryError("没有导入任何提示词", "PROMPT_LIBRARY_INVALID")
        return {"imported": imported, "count": len(imported), "skipped": skipped}

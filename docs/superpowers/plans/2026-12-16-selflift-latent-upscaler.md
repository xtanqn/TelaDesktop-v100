# SelfLift 潜空间放大 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 tela 0.5.20+ 的 `--latent-upscaler` 两段式（SelfLift）接进 tela-gui：可在工作台配置、校验、预览、入队，可从成品 RenderSpec 回填，并且旧引擎 / 不兼容模式不会误发。

**Architecture:** 不新增 mode，而是在 Spec 里增加一个可组合的 `latentUpscale` 段；`sampling.steps` 仍是总步数，`stage2 = steps - stage1Steps`。`app/command.py` 把它翻译成 `--latent-upscaler <model>:<S1>+<S2>[:size=WxH|:x<scale>][:split=<sigma>]`。能力门控用**引擎版本**而不是 `--help`，因为 tela 有意不在 `render --help` 里列这个 flag。模型放在 `<模型根>/latent_upscale_models/`，扫描为独立角色。

**Tech Stack:** Python 3.12+/3.14、FastAPI 后端、pytest；React 18 + TypeScript strict + Vite 6 前端；tela 0.5.22（cu134 / abi v5，RTX 5090 真机验收）。

---

## 0. 背景与硬约束

- 上游事实：tela **0.5.20** 的 release notes 把 “Native 3D-Conv Latent Upscaler & SelfLift” 列为该版本新增能力（[v0.5.20](https://github.com/sfumato-ai/tela/releases/tag/v0.5.20)）；CLI 文档的 §10e 给出 `--latent-upscaler` 语法，并明确 “Accepted by `render`, but not listed in `tela render --help`”（[docs/cli.md](https://github.com/sfumato-ai/tela/blob/main/docs/cli.md)）。
- 当前基线：应用 `0.11.0`，受管引擎 `0.5.22`；`tela.exe render --latent-upscaler` 已实测能解析，`--sampler selflift` 仍会被拒绝。**不要**把 `selflift` 加进采样器列表。
- 0.5.22 修复了 split 跨段的 `audio_state` / step noise 连续性（#310）。含音频的 H3 渲染推荐 `>= 0.5.22`；本计划的能力门仍按 `>= 0.5.20`，但在提示文案里建议 0.5.22。
- 不改变现有 argv：`latentUpscale.enabled=false`（默认）时，`tests/test_command.py` 的黄金 argv 必须逐字节不变。
- 不新增 API 端点；Spec 会随 `/api/validate`、`/api/command/preview`、`/api/jobs` 自动传递。
- `SelfLift` **省时间不省显存**：峰值按第二阶段目标分辨率估算，不能拿首段尺寸当峰值。
- 模型权重不由应用内置：`latent_upscale_models/minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors`（691 MB，Apache-2.0，[Hugging Face](https://huggingface.co/LBH-123-AI/Minimax_h3_latent_Upscaler/tree/main/minimax_h3_latent_upscaler_3d_conv_v1)）。MVP 只做“扫描 + 缺失提示 + 下载链接”，不改下载中心清单。

### 0.1 测试环境

普通环境直接跑 `python -m pytest -q`。在当前 DSH 沙箱里按 `AGENTS.md` §8 加 ACL 插件：

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt tests/test_command.py -k latent
```

若 `.tmp\aclfix.py` 不存在，先用仓库既有生成方式补上；本计划的每条测试命令都可以把 `tests/test_command.py -k latent` 换成对应文件与 `-k` 表达式。

---

## 1. 文件结构（先锁定边界）

| 文件 | 责任 | 本计划改动 |
| --- | --- | --- |
| `app/spec.py` | Spec 默认值、白名单归一化 | 新增 `latentUpscale` 段与归一化 |
| `app/command.py` | Spec → argv、输出名 | `format_latent_upscaler()`、有效输出尺寸 |
| `app/engine.py` | 引擎能力探测 | `capabilities.latentUpscaler` 版本门 |
| `app/models.py` | 模型根扫描 | 新增 `latent_upscaler` 角色 |
| `app/validate.py` | 规则 33 | 版本 / 步数 / 尺寸 / 模型 / 互斥 |
| `app/estimate.py` | 粗略耗时 / 显存 | 两段式估算 |
| `app/renderspec.py` | 成品参数回填 | 解析 `latent-upscaler` option |
| `web/src/lib/types.ts` | 前端 Spec 类型 | `latentUpscale?` |
| `web/src/components/workbench/ParamsPanel.tsx` | 工作台参数面板 | 新卡片 + 能力门 |
| `tests/test_spec.py` / `test_command.py` / `test_engine.py` / `test_models.py` / `test_validate.py` / `test_estimate.py` / `test_renderspec.py` | 回归 | 每层至少 1 条正向 + 1 条负向 |
| `README.md` / `AGENTS.md` / `docs/usage.md` / `docs/api.md` / `docs/eval-selflift-sampling.md` | 文档 | 规则数 32→33、用法与限制、纠正旧结论 |

**不碰：** `app/runner.py` 的取消/Job Object、`app/serve.py`、`app/downloads.py`、`app/manifest.py`、故事板 JSON schema、`versions/` / `state.json` 布局。

---

## 2. 实施任务

### Task 1: Spec 形状与归一化

**Files:**
- Modify: `app/spec.py:495-562`（`_base_spec`）与 `app/spec.py:1006-1016`（sampling 归一化之后）
- Modify: `web/src/lib/types.ts:730-742`
- Test: `tests/test_spec.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_spec.py` 末尾追加：

```python
def test_latent_upscale_defaults_to_disabled() -> None:
    spec = default_spec("t2v")
    assert spec["latentUpscale"] == {
        "enabled": False,
        "model": "",
        "stage1Steps": 0,
        "scale": 2.0,
        "targetWidth": 0,
        "targetHeight": 0,
        "splitSigma": None,
    }


def test_latent_upscale_normalizes_steps_scale_and_target() -> None:
    spec, _issues = prepare_spec(
        {
            "mode": "t2v",
            "sampling": {"steps": 8},
            "latentUpscale": {
                "enabled": True,
                "model": " minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors ",
                "stage1Steps": 99,
                "scale": 99,
                "targetWidth": 1921,
                "targetHeight": 1089,
                "splitSigma": 1.5,
            },
        }
    )
    latent = spec["latentUpscale"]
    assert latent["enabled"] is True
    assert latent["model"] == "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors"
    assert latent["stage1Steps"] == 7  # clamped to steps - 1
    assert latent["scale"] == 2.0  # out-of-range resets to the default
    assert (latent["targetWidth"], latent["targetHeight"]) == (1920, 1088)
    assert latent["splitSigma"] is None  # (0, 1) only
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_spec.py -k latent`
Expected: FAIL，`KeyError: 'latentUpscale'`。

- [ ] **Step 3: 在 `_base_spec()` 里加默认段**

在 `app/spec.py` 的 `sampling` 字典之后、`dials` 之前加入：

```python
        "latentUpscale": {
            "enabled": False,
            "model": "",
            "stage1Steps": 0,
            "scale": 2.0,
            "targetWidth": 0,
            "targetHeight": 0,
            "splitSigma": None,
        },
```

- [ ] **Step 4: 在 `prepare_spec()` 的 sampling 归一化之后加白名单归一化**

在 `spec["sampling"] = {...}` 之后插入：

```python
    latent = _as_dict(spec.get("latentUpscale"))
    steps = max(1, _as_int(spec["sampling"].get("steps"), 1))
    stage1 = _as_int(latent.get("stage1Steps"), 0)
    stage1 = max(0, min(stage1, steps - 1))
    scale = _as_float(latent.get("scale"), 2.0)
    if not (1.0 <= scale <= 8.0):
        scale = 2.0
    target_w = _as_int(latent.get("targetWidth"), 0)
    target_h = _as_int(latent.get("targetHeight"), 0)
    target_w = snap_dimension(target_w) if target_w > 0 else 0
    target_h = snap_dimension(target_h) if target_h > 0 else 0
    split_sigma = None
    split_raw = latent.get("splitSigma")
    if split_raw is not None:
        try:
            parsed_split = float(split_raw)
        except (TypeError, ValueError):
            parsed_split = None
        if parsed_split is not None and 0 < parsed_split < 1:
            split_sigma = parsed_split
    spec["latentUpscale"] = {
        "enabled": bool(latent.get("enabled")),
        "model": _as_str(latent.get("model"), "").strip(),
        "stage1Steps": stage1,
        "scale": round(scale, 2),
        "targetWidth": target_w,
        "targetHeight": target_h,
        "splitSigma": split_sigma,
    }
```

- [ ] **Step 5: 前端类型加可选字段**

在 `web/src/lib/types.ts` 的 `sampling` 字段之后、`dials` 之前加入：

```ts
  /** 0.5.20+: two-stage latent upscale (`--latent-upscaler`). */
  latentUpscale?: {
    enabled: boolean;
    model: string;
    /** Steps spent at `output.width/height`; stage 2 = sampling.steps - this. */
    stage1Steps: number;
    /** `:x<scale>` when targetWidth/targetHeight are 0. */
    scale: number;
    /** `:size=WxH` override; both must be 32-aligned and larger than the base. */
    targetWidth: number;
    targetHeight: number;
    /** Optional `:split=<sigma>` override. */
    splitSigma: number | null;
  };
```

- [ ] **Step 6: 跑测试确认通过**

Run: `python -m pytest -q tests/test_spec.py -k latent`
Expected: `2 passed`。

- [ ] **Step 7: 提交**

```powershell
git add app/spec.py web/src/lib/types.ts tests/test_spec.py
git commit -m "feat(spec): add latent upscale section and normalization"
```

---

### Task 2: argv、有效输出尺寸与默认值

**Files:**
- Modify: `app/command.py:128-176`（格式化函数区）、`app/command.py:317-331`（sampling 段）、`app/command.py:179-222`（`default_output_path`）
- Test: `tests/test_command.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_command.py` 末尾追加，并先补 import：

```python
from app.command import default_output_path, format_latent_upscaler  # noqa: E402
```

然后在文件末尾追加：

```python
def test_latent_upscaler_argv_golden() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "t2v",
            "model": {"checkpoint": "h3.safetensors"},
            "prompt": {"text": "a cat"},
            "sampling": {"sampler": "euler", "steps": 8, "cfg": 1.0, "shift": "6/3"},
            "latentUpscale": {
                "enabled": True,
                "model": "up.safetensors",
                "stage1Steps": 6,
                "scale": 2,
            },
        }
    )
    args = build_args(spec, prompt_path="p.txt")
    assert args[args.index("--latent-upscaler") + 1] == "up.safetensors:6+2:x2"


def test_latent_upscaler_argv_uses_explicit_target_size() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "t2v",
            "model": {"checkpoint": "h3.safetensors"},
            "prompt": {"text": "a cat"},
            "sampling": {"sampler": "euler", "steps": 8},
            "latentUpscale": {
                "enabled": True,
                "model": "up.safetensors",
                "stage1Steps": 6,
                "scale": 2,
                "targetWidth": 1920,
                "targetHeight": 1088,
            },
        }
    )
    assert format_latent_upscaler(spec) == "up.safetensors:6+2:size=1920x1088"


def test_latent_upscaler_is_omitted_when_disabled() -> None:
    spec, _ = prepare_spec({"mode": "t2v", "prompt": {"text": "a cat"}})
    args = build_args(spec, prompt_path="p.txt")
    assert "--latent-upscaler" not in args


def test_latent_upscaler_name_template_uses_the_target_size() -> None:
    spec, _ = prepare_spec(
        {
            "mode": "t2v",
            "prompt": {"text": "a cat"},
            "output": {"dir": "D:/out", "nameTemplate": "{size}", "width": 960, "height": 544},
            "latentUpscale": {
                "enabled": True,
                "model": "up.safetensors",
                "stage1Steps": 6,
                "scale": 2,
            },
        }
    )
    assert default_output_path(spec) == "D:\\out\\1920x1088.mp4"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_command.py -k latent`
Expected: FAIL，`ImportError: cannot import name 'format_latent_upscaler'`。

- [ ] **Step 3: 加格式化函数**

在 `app/command.py` 的 `format_dial()` 之后加入：

```python
def format_latent_upscaler(spec: dict[str, Any]) -> str:
    """``<model>:<S1>+<S2>[:size=WxH|:x<scale>][:split=<sigma>]`` or ``""``."""
    up = spec.get("latentUpscale") or {}
    if not up.get("enabled"):
        return ""
    model = str(up.get("model") or "").strip()
    steps = _safe_int((spec.get("sampling") or {}).get("steps"), 0) or 0
    stage1 = _safe_int(up.get("stage1Steps"), 0) or 0
    stage2 = steps - stage1
    if not model or stage1 <= 0 or stage2 <= 0:
        return ""
    token = f"{model}:{stage1}+{stage2}"
    target_w = _safe_int(up.get("targetWidth"), 0) or 0
    target_h = _safe_int(up.get("targetHeight"), 0) or 0
    if target_w > 0 and target_h > 0:
        token += f":size={target_w}x{target_h}"
    else:
        token += f":x{_number(up.get('scale') or 2)}"
    split = _safe_float(up.get("splitSigma"))
    if split is not None:
        token += f":split={_number(split)}"
    return token
```

- [ ] **Step 4: 在 `_render_argv()` 里发出 flag**

在 `for dial in spec.get("dials") or []:` 循环之后、`quant = spec.get("quant")` 之前加入：

```python
    latent = format_latent_upscaler(spec)
    if latent:
        argv.extend(["--latent-upscaler", latent])
```

- [ ] **Step 5: 加有效输出尺寸辅助并改 `default_output_path()`**

在 `default_output_path()` 之前加入：

```python
def _snap32(value: float) -> int:
    return max(32, int(math.floor(value / 32.0 + 0.5)) * 32)


def effective_output_size(spec: dict[str, Any]) -> tuple[int, int]:
    """The size of the finished file, including a latent-upscale target."""
    out = spec.get("output") or {}
    width = _safe_int(out.get("width"), 0) or 0
    height = _safe_int(out.get("height"), 0) or 0
    up = spec.get("latentUpscale") or {}
    if up.get("enabled"):
        target_w = _safe_int(up.get("targetWidth"), 0) or 0
        target_h = _safe_int(up.get("targetHeight"), 0) or 0
        if target_w > 0 and target_h > 0:
            return target_w, target_h
        scale = _safe_float(up.get("scale")) or 2.0
        if width > 0 and height > 0:
            return _snap32(width * scale), _snap32(height * scale)
    return width, height
```

把 `default_output_path()` 里的：

```python
    size = str(out.get("size") or "").strip()
    if not size and out.get("width") and out.get("height"):
        size = f"{out['width']}x{out['height']}"
```

替换为：

```python
    display_width, display_height = effective_output_size(spec)
    size = str(out.get("size") or "").strip()
    if not size and display_width > 0 and display_height > 0:
        size = f"{display_width}x{display_height}"
```

- [ ] **Step 6: 跑测试确认通过**

Run: `python -m pytest -q tests/test_command.py -k latent`
Expected: `4 passed`。

再跑完整 command 测试，确认旧黄金 argv 未变：

Run: `python -m pytest -q tests/test_command.py`
Expected: 全通过。

- [ ] **Step 7: 提交**

```powershell
git add app/command.py tests/test_command.py
git commit -m "feat(command): emit latent upscaler and size output names by target"
```

---

### Task 3: 引擎能力版本门

**Files:**
- Modify: `app/engine.py:390-431`（`capabilities()`）
- Test: `tests/test_engine.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_engine.py` 末尾追加：

```python
def test_capabilities_latent_upscaler_is_version_gated(
    manager: EngineManager, tmp_path: Path, monkeypatch, fake_probe
) -> None:
    monkeypatch.setattr(engine_module.paths, "capabilities_dir", lambda: tmp_path / "capabilities")

    def fake_help(argv, **kwargs):
        if len(argv) > 1 and argv[1] == "--help":
            # Deliberately no --latent-upscaler: tela does not advertise it.
            return 0, "Usage: tela render --prompt <text> --steps <n>"
        return fake_probe(argv, **kwargs)

    monkeypatch.setattr(engine_module, "run_capture", fake_help)

    manager.install_zip(make_engine_zip(tmp_path / "0.5.18.zip", "0.5.18"))
    assert manager.capabilities(refresh=True)["latentUpscaler"] is False

    manager.install_zip(make_engine_zip(tmp_path / "0.5.22.zip", "0.5.22"))
    assert manager.capabilities(refresh=True)["latentUpscaler"] is True
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_engine.py -k latent`
Expected: FAIL，`KeyError: 'latentUpscaler'`。

- [ ] **Step 3: 在缓存命中分支补字段**

在 `app/engine.py` 的：

```python
        if cached and not refresh and cached.get("exeMtime") == mtime:
            return cached
```

改为：

```python
        if cached and not refresh and cached.get("exeMtime") == mtime:
            # Older cache files predate this capability; compute it on read so
            # an upgrade does not hide the control until the probe is refreshed.
            cached.setdefault("latentUpscaler", version_key(version) >= (0, 5, 20))
            return cached
```

- [ ] **Step 4: 在探测结果里写字段**

在 `data = { ... "textQuant": ... }` 字典里、`"textQuant"` 之后加入：

```python
            # ``tela render --help`` deliberately omits --latent-upscaler even
            # though the engine accepts it. Gate by version, not by help text.
            "latentUpscaler": version_key(version) >= (0, 5, 20),
```

- [ ] **Step 5: 前端 Capabilities 类型补字段**

在 `web/src/lib/types.ts` 的 `Capabilities` 接口里、`textQuant?: string[];` 之后加入：

```ts
  /** 0.5.20+: `--latent-upscaler` is accepted but omitted from `--help`. */
  latentUpscaler?: boolean;
```

- [ ] **Step 6: 跑测试确认通过**

Run: `python -m pytest -q tests/test_engine.py -k latent`
Expected: `1 passed`。

- [ ] **Step 7: 提交**

```powershell
git add app/engine.py web/src/lib/types.ts tests/test_engine.py
git commit -m "feat(engine): expose latent upscaler capability by version"
```

---

### Task 4: `latent_upscale_models` 模型角色

**Files:**
- Modify: `app/models.py:17-30`（`ROLE_DIRS` / `ROLE_LABELS`）
- Test: `tests/test_models.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_models.py` 末尾追加：

```python
def test_scan_groups_latent_upscaler_models(tmp_path: Path) -> None:
    name = "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors"
    _touch(tmp_path / "latent_upscale_models" / name)
    catalog = scan_models(tmp_path)

    assert catalog["roles"]["latent_upscaler"][0]["name"] == name
    assert catalog["roles"]["latent_upscaler"][0]["role"] == "latent_upscaler"
    assert catalog["roleLabels"]["latent_upscaler"] == "潜空间放大器"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_models.py -k latent`
Expected: FAIL，`KeyError: 'latent_upscaler'`。

- [ ] **Step 3: 加角色与标签**

把 `app/models.py` 的 `ROLE_DIRS` 改为：

```python
ROLE_DIRS: dict[str, tuple[str, ...]] = {
    "diffusion": ("diffusion_models",),
    "text_encoder": ("text_encoders", "text_encoder"),
    "vae": ("vae",),
    "lora": ("loras", "lora"),
    "refmod": ("refmods",),
    "latent_upscaler": ("latent_upscale_models",),
}
```

把 `ROLE_LABELS` 改为：

```python
ROLE_LABELS = {
    "diffusion": "DiT / Checkpoint",
    "text_encoder": "文本编码器",
    "vae": "VAE",
    "lora": "LoRA",
    "refmod": "RefMod",
    "latent_upscaler": "潜空间放大器",
}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest -q tests/test_models.py -k latent`
Expected: `1 passed`。

再跑完整 `tests/test_models.py`，确认 `count` 断言没有被新空角色影响。
Expected: 全通过。

- [ ] **Step 5: 提交**

```powershell
git add app/models.py tests/test_models.py
git commit -m "feat(models): scan latent_upscale_models as a model role"
```

---

### Task 5: 规则 33（版本、步数、尺寸、模型、互斥）

**Files:**
- Modify: `app/validate.py:53-61`（`HIDDEN_FLAGS`）、`app/validate.py:164-200`（调用）、`app/validate.py:1676` 之后（新函数）
- Test: `tests/test_validate.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_validate.py` 末尾追加：

```python
def _latent_ctx(root: Path, *, version: str = "0.5.22", supported: bool = True) -> ValidationContext:
    (root / "diffusion_models").mkdir(parents=True, exist_ok=True)
    (root / "latent_upscale_models").mkdir(parents=True, exist_ok=True)
    (root / "diffusion_models" / "h3.safetensors").write_bytes(b"x" * 16)
    (root / "latent_upscale_models" / "up.safetensors").write_bytes(b"x" * 16)
    return ValidationContext(
        models=scan_models(root),
        capabilities={
            "version": version,
            "latentUpscaler": supported,
            "flags": [],  # avoid V27 noise; this rule is tested separately
            "subcommands": ["render"],
        },
    )


def _latent_spec(**overrides) -> dict:
    raw = {
        "mode": "t2v",
        "model": {"checkpoint": "h3.safetensors"},
        "prompt": {"text": "integrated_multimodal_description: a cat"},
        "sampling": {"sampler": "euler", "steps": 8},
        "latentUpscale": {
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "scale": 2,
        },
    }
    raw.update(overrides)
    return _spec(raw)


def test_latent_upscale_clean_spec_has_no_rule_33(tmp_path: Path) -> None:
    codes = _codes(validate_spec(_latent_spec(), _latent_ctx(tmp_path)))
    assert not {code for code in codes if code.startswith("V33_")}, codes


def test_latent_upscale_blocks_old_engine(tmp_path: Path) -> None:
    caps = _latent_ctx(tmp_path, version="0.5.18", supported=False)
    assert "V33_LATENT_UNSUPPORTED" in _codes(validate_spec(_latent_spec(), caps))


def test_latent_upscale_requires_a_stage_before_total_steps(tmp_path: Path) -> None:
    spec = _latent_spec()
    spec["latentUpscale"]["stage1Steps"] = 0  # bypass normalization to model a hand-edited draft
    assert "V33_LATENT_STEPS" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_knots_must_match_total_steps(tmp_path: Path) -> None:
    spec = _latent_spec(sampling={"sampler": "euler", "steps": 8, "knots": "1.0,0.5,0.0"})
    assert "V33_LATENT_KNOTS" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_rejects_missing_model(tmp_path: Path) -> None:
    ctx = _latent_ctx(tmp_path)
    (tmp_path / "latent_upscale_models" / "up.safetensors").unlink()
    assert "V33_LATENT_MODEL_MISSING" in _codes(validate_spec(_latent_spec(), ctx))


def test_latent_upscale_rejects_a_smaller_target(tmp_path: Path) -> None:
    spec = _latent_spec(
        latentUpscale={
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "targetWidth": 320,
            "targetHeight": 192,
        }
    )
    assert "V33_LATENT_SIZE" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))


def test_latent_upscale_rejects_windowed_mode(tmp_path: Path) -> None:
    spec = _latent_spec(memory={"windowFrames": 141})
    assert "V33_LATENT_WINDOW" in _codes(validate_spec(spec, _latent_ctx(tmp_path)))
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_validate.py -k latent`
Expected: FAIL（规则尚未存在）。

- [ ] **Step 3: 把 flag 加入隐藏白名单**

在 `app/validate.py` 的 `HIDDEN_FLAGS` 集合里加入：

```python
    "--latent-upscaler",
```

- [ ] **Step 4: 在 `validate_spec()` 里注册规则 33**

在 `_rule_advanced_sampling(spec, ctx, issues)` 之后加入：

```python
    _rule_latent_upscale(spec, ctx, issues)
```

- [ ] **Step 5: 实现规则 33**

在 `_rule_advanced_sampling()` 之后（`_rule_replay()` 之前）加入：

```python
LATENT_MIN_ENGINE = (0, 5, 20)
LATENT_BLOCKED_MODES = {"dub", "refmod", "quantize", "replay", "storyboard", "long-video"}


def _latent_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def _latent_supported(ctx: ValidationContext) -> bool:
    caps = ctx.capabilities
    if not caps:
        return True
    if "latentUpscaler" in caps:
        return bool(caps["latentUpscaler"])
    return version_key(str(caps.get("version") or "")) >= LATENT_MIN_ENGINE


def _rule_latent_upscale(
    spec: dict[str, Any], ctx: ValidationContext, issues: list[dict[str, Any]]
) -> None:
    """Rule 33: SelfLift / ``--latent-upscaler`` split-mode constraints."""
    up = spec.get("latentUpscale") or {}
    if not up.get("enabled"):
        return

    if not _latent_supported(ctx):
        _add(
            issues,
            "V33_LATENT_UNSUPPORTED",
            33,
            "block",
            "当前引擎不支持 --latent-upscaler",
            field="latentUpscale.enabled",
            hint="升级到 tela 0.5.20+（含音频建议 0.5.22+），或关闭这个开关。",
        )

    mode = str(spec.get("mode") or "")
    if mode in LATENT_BLOCKED_MODES or mode.startswith("image"):
        _add(
            issues,
            "V33_LATENT_MODE",
            33,
            "block",
            f"模式 {mode} 不支持两段式潜空间放大",
            field="latentUpscale.enabled",
            hint="SelfLift 只用于单段视频；故事板 / 长视频 / 配音 / 静图请先关闭。",
        )

    sampling = spec.get("sampling") or {}
    steps = _latent_int(sampling.get("steps"))
    stage1 = _latent_int(up.get("stage1Steps"))
    if stage1 <= 0 or stage1 >= steps:
        _add(
            issues,
            "V33_LATENT_STEPS",
            33,
            "block",
            "首段步数必须大于 0 且小于总步数",
            field="latentUpscale.stage1Steps",
            hint=f"当前 stage1={stage1}，steps={steps}；第二段步数 = steps - stage1。",
        )
    knots = [item for item in str(sampling.get("knots") or "").split(",") if item.strip()]
    if knots and len(knots) != steps:
        _add(
            issues,
            "V33_LATENT_KNOTS",
            33,
            "block",
            "自定义 knots 的数量必须等于总步数",
            field="sampling.knots",
            hint=f"knots 有 {len(knots)} 个，steps={steps}。",
        )

    model = str(up.get("model") or "").strip()
    if not model:
        _add(
            issues,
            "V33_LATENT_MODEL",
            33,
            "block",
            "缺少潜空间放大模型",
            field="latentUpscale.model",
            hint="把权重放到 <模型根>/latent_upscale_models/，然后在下拉框选择。",
        )
    elif ctx.models is not None:
        item = find_model(ctx.models, model, "latent_upscaler")
        if item is None or not Path(str(item.get("path") or "")).is_file():
            _add(
                issues,
                "V33_LATENT_MODEL_MISSING",
                33,
                "block",
                f"找不到潜空间放大模型：{model}",
                field="latentUpscale.model",
                hint="下载 minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors 到 latent_upscale_models/。",
            )
        elif item.get("engineResolvable") is False and not Path(model).is_absolute():
            _add(
                issues,
                "V33_LATENT_MODEL_RELATIVE",
                33,
                "block",
                "该模型不在模型根的顶层目录，引擎找不到",
                field="latentUpscale.model",
                hint="在下拉框里重新选择一次，让它写入绝对路径。",
            )

    target_w = _latent_int(up.get("targetWidth"))
    target_h = _latent_int(up.get("targetHeight"))
    if (target_w > 0) != (target_h > 0):
        _add(
            issues,
            "V33_LATENT_SIZE",
            33,
            "block",
            "目标宽高要么都填，要么都不填",
            field="latentUpscale.targetWidth",
        )
    elif target_w > 0 and target_h > 0:
        out = spec.get("output") or {}
        base_w = _latent_int(out.get("width"))
        base_h = _latent_int(out.get("height"))
        if target_w % 32 or target_h % 32:
            _add(
                issues,
                "V33_LATENT_SIZE",
                33,
                "block",
                "目标宽高必须是 32 的倍数",
                field="latentUpscale.targetWidth",
                hint="改成 1920x1088 这类值，或留空使用倍率。",
            )
        elif base_w and base_h and (target_w <= base_w or target_h <= base_h):
            _add(
                issues,
                "V33_LATENT_SIZE",
                33,
                "block",
                "目标尺寸必须大于首段尺寸",
                field="latentUpscale.targetWidth",
                hint=f"首段 {base_w}x{base_h}，目标 {target_w}x{target_h}。",
            )

    memory = spec.get("memory") or {}
    try:
        window_frames = int(memory.get("windowFrames") or 0)
    except (TypeError, ValueError):
        window_frames = 0
    if window_frames > 0:
        _add(
            issues,
            "V33_LATENT_WINDOW",
            33,
            "block",
            "--latent-upscaler 的 split 模式不能与 --window-frames 同时使用",
            field="memory.windowFrames",
            hint="把 window-frames 设为 0，或关闭 SelfLift。",
        )

    inpaint = spec.get("inpaint") or {}
    if inpaint.get("canvas") or inpaint.get("mask") or inpaint.get("facefix"):
        _add(
            issues,
            "V33_LATENT_INPAINT",
            33,
            "block",
            "两段式潜空间放大不能与 canvas / mask / facefix 同时使用",
            field="inpaint.canvas",
        )
    try:
        denoise = float(inpaint.get("denoise")) if inpaint.get("denoise") is not None else 1.0
    except (TypeError, ValueError):
        denoise = 1.0
    if denoise < 1.0:
        _add(
            issues,
            "V33_LATENT_DENOISE",
            33,
            "block",
            "两段式潜空间放大不能与 denoise < 1.0 同时使用",
            field="inpaint.denoise",
        )

    if str((spec.get("model") or {}).get("dwdAdapter") or "").strip():
        _add(
            issues,
            "V33_LATENT_DWD",
            33,
            "block",
            "两段式潜空间放大不能与 --dwd-adapter 同时使用",
            field="model.dwdAdapter",
        )
    if (spec.get("viggle") or {}).get("remake"):
        _add(
            issues,
            "V33_LATENT_REMAKE",
            33,
            "block",
            "两段式潜空间放大不能与 --remake 同时使用",
            field="viggle.remake",
        )
    if any(not item.get("soft") for item in spec.get("extend") or []):
        _add(
            issues,
            "V33_LATENT_EXTEND",
            33,
            "block",
            "两段式潜空间放大只能与 :soft 续写源同时使用",
            field="extend",
            hint="给每个续写源勾选 soft，或移除续写源。",
        )

    for token in (spec.get("advanced") or {}).get("extraArgs") or []:
        text = str(token)
        if text in {
            "--upscaler",
            "--spectral",
            "--controlnet",
            "--stop-after-step",
            "--resume-step",
            "--canvas",
            "--mask",
            "--facefix",
        } or text.startswith(("--upscaler=", "--spectral=", "--controlnet=", "--stop-after-step=", "--resume-step=")):
            _add(
                issues,
                "V33_LATENT_EXTRA_FLAG",
                33,
                "block",
                f"两段式潜空间放大不能与附加参数 {text} 同时使用",
                field="advanced.extraArgs",
            )

    if str(sampling.get("guidance") or "").strip() or str(sampling.get("slg") or "").strip():
        _add(
            issues,
            "V33_LATENT_GUIDANCE",
            33,
            "warn",
            "guidance / slg 与两段式放大的组合尚未真机验证",
            field="sampling.guidance",
            hint="先清空 guidance / slg，或渲染一小段确认质量与步号。",
        )
```

- [ ] **Step 6: 跑测试确认通过**

Run: `python -m pytest -q tests/test_validate.py -k latent`
Expected: `7 passed`。

再跑完整 `tests/test_validate.py`，确认 `V27` 没有被 `--latent-upscaler` 误伤。
Expected: 全通过。

- [ ] **Step 7: 提交**

```powershell
git add app/validate.py tests/test_validate.py
git commit -m "feat(validate): add rule 33 for latent upscaler constraints"
```

---

### Task 6: 两段式耗时 / 显存估算

**Files:**
- Modify: `app/estimate.py:51-114`
- Test: `tests/test_estimate.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_estimate.py` 末尾追加：

```python
def test_latent_upscale_changes_time_and_peak_vram() -> None:
    base = _spec(frames=73, width=960, height=544, steps=8)
    split = {
        **base,
        "latentUpscale": {
            "enabled": True,
            "model": "up.safetensors",
            "stage1Steps": 6,
            "scale": 2,
            "targetWidth": 1920,
            "targetHeight": 1088,
        },
    }

    plain = estimate_job(base)
    lifted = estimate_job(split)

    assert lifted["seconds"] > plain["seconds"]
    assert lifted["vramPeakMb"] > plain["vramPeakMb"]
    assert lifted["basis"]["latentUpscale"] is True
    assert lifted["basis"]["stage1Steps"] == 6
    assert any("SelfLift" in note for note in lifted["notes"])


def test_latent_upscale_keeps_the_existing_numbers_when_disabled() -> None:
    base = _spec(frames=73, width=960, height=544, steps=8)
    disabled = {
        **base,
        "latentUpscale": {
            "enabled": False,
            "model": "",
            "stage1Steps": 0,
            "scale": 2,
            "targetWidth": 0,
            "targetHeight": 0,
            "splitSigma": None,
        },
    }
    assert estimate_job(disabled)["vramPeakMb"] == estimate_job(base)["vramPeakMb"]
    assert estimate_job(disabled)["seconds"] == estimate_job(base)["seconds"]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_estimate.py -k latent`
Expected: FAIL，`KeyError: 'latentUpscale'` 或数值不相等。

- [ ] **Step 3: 重写估算主体**

把 `app/estimate.py` 中从 `megapixels = ...` 到 `seconds += 2.0`（含）的计算替换为：

```python
    megapixels = max(0.05, (width * height) / 1_000_000)
    up = spec.get("latentUpscale") or {}
    latent_on = bool(up.get("enabled"))
    stage1 = 0
    target_mp = megapixels
    if latent_on:
        stage1 = max(1, min(_int(up.get("stage1Steps"), 1), max(1, steps - 1)))
        target_w = _int(up.get("targetWidth"), 0)
        target_h = _int(up.get("targetHeight"), 0)
        if target_w > 0 and target_h > 0:
            target_mp = max(0.05, (target_w * target_h) / 1_000_000)
        else:
            try:
                scale = float(up.get("scale") or 2.0)
            except (TypeError, ValueError):
                scale = 2.0
            target_mp = max(0.05, megapixels * scale * scale)
    else:
        stage1 = steps

    precision = str(quant.get("dit") or "").strip().lower()
    weight_gb = _DIT_WEIGHT_GB.get(precision, _DEFAULT_WEIGHT_GB)

    if frames <= 1:
        activation_gb = 1.4 * target_mp
    else:
        window = min(frames, 17)
        activation_gb = (1.4 + 0.8 * (window / 17)) * target_mp

    overhead_gb = 1.3  # CUDA context, decoders, fragmentation
    upscaler_gb = 0.7 if latent_on else 0.0
    vram_gb = weight_gb + activation_gb + upscaler_gb + overhead_gb

    stage2 = max(0, steps - stage1)
    sampling_mp = stage1 * megapixels + stage2 * target_mp
    seconds = _SECONDS_PER_STEP_FRAME_MP * max(1, frames) * sampling_mp
    if frames > 1:
        seconds += 0.35 * frames * target_mp
    else:
        seconds += 2.0
```

保留原有的 `notes: list[str] = []` 以及它后面的 `if precision not in _DIT_WEIGHT_GB:` / 显存上限 / “估算值” 三段逻辑；**不要**重复写 `notes = []`，否则会把新提示清掉。在 `notes: list[str] = []` 之后、`if precision not in _DIT_WEIGHT_GB:` 之前插入：

```python
    if latent_on:
        notes.append(
            f"SelfLift 两段式：首段 {stage1} 步 @ {width}x{height}，"
            f"目标 {stage2} 步 @ {target_mp * 1_000_000:.0f}px"
        )
        notes.append("SelfLift 省时间不省显存，峰值按目标分辨率估算")
```

- [ ] **Step 4: 在 `basis` 里暴露新字段**

把 `return` 里的 `basis` 改为：

```python
        "basis": {
            "frames": frames,
            "megapixels": round(megapixels, 2),
            "steps": steps,
            "precision": precision or "unknown",
            "latentUpscale": latent_on,
            "stage1Steps": stage1,
            "targetMegapixels": round(target_mp, 2),
        },
```

- [ ] **Step 5: 跑测试确认通过**

Run: `python -m pytest -q tests/test_estimate.py -k latent`
Expected: `2 passed`。

再跑完整 `tests/test_estimate.py`，确认旧数值不变。
Expected: 全通过。

- [ ] **Step 6: 提交**

```powershell
git add app/estimate.py tests/test_estimate.py
git commit -m "feat(estimate): account for two-stage latent upscaling"
```

---

### Task 7: RenderSpec 回填

**Files:**
- Modify: `app/renderspec.py:146-302`
- Test: `tests/test_renderspec.py`

- [ ] **Step 1: 写失败测试**

在 `tests/test_renderspec.py` 末尾追加：

```python
def test_to_app_spec_maps_latent_upscaler() -> None:
    raw = {
        "prompt": "a cat",
        "frames": 73,
        "width": 960,
        "height": 544,
        "options": [
            "steps=8",
            "latent-upscaler=F:\\models\\latent_upscale_models\\up.safetensors:6+2:size=1920x1088",
        ],
    }
    spec, issues = renderspec.to_app_spec(raw)

    assert not issues
    assert spec["latentUpscale"] == {
        "enabled": True,
        "model": "F:\\models\\latent_upscale_models\\up.safetensors",
        "stage1Steps": 6,
        "scale": 2.0,
        "targetWidth": 1920,
        "targetHeight": 1088,
        "splitSigma": None,
    }


def test_to_app_spec_ignores_a_non_split_latent_upscaler() -> None:
    raw = {
        "prompt": "a cat",
        "frames": 73,
        "width": 960,
        "height": 544,
        "options": ["latent-upscaler=upscale-only.safetensors:x2"],
    }
    spec, issues = renderspec.to_app_spec(raw)

    assert spec["latentUpscale"]["enabled"] is False
    assert any(issue["code"] == "RENDERSPEC_LATENT_UPSCALE_UNSUPPORTED" for issue in issues)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest -q tests/test_renderspec.py -k latent`
Expected: FAIL，`KeyError: 'latentUpscale'`。

- [ ] **Step 3: 加解析函数**

在 `app/renderspec.py` 的 `_parse_lora()` 之后加入：

```python
def _empty_latent_upscale() -> dict[str, Any]:
    return {
        "enabled": False,
        "model": "",
        "stage1Steps": 0,
        "scale": 2.0,
        "targetWidth": 0,
        "targetHeight": 0,
        "splitSigma": None,
    }


def _parse_latent_upscaler(token: str) -> dict[str, Any] | None:
    """Parse ``<model>:<S1>+<S2>[:size=WxH|:x<scale>][:split=<sigma>]``.

    The model is allowed to contain ``:`` (Windows drive / ADS), so the split
    marker is located from the right instead of with ``split(":")[0]``.
    """
    text = str(token or "").strip()
    if not text or text.lower() in {"off", "none"}:
        return None
    matches = list(re.finditer(r":(\d+)\+(\d+)(.*)$", text))
    if not matches:
        return None
    match = matches[-1]
    model = text[: match.start()].strip()
    if not model:
        return None
    stage1 = int(match.group(1))
    rest = match.group(3)
    scale = 2.0
    target_w = 0
    target_h = 0
    split_sigma = None
    for part in rest.split(":")[1:]:
        key, _, value = part.partition("=")
        if key == "size":
            size_match = re.fullmatch(r"(\d+)x(\d+)", value)
            if size_match:
                target_w = int(size_match.group(1))
                target_h = int(size_match.group(2))
        elif key.startswith("x") and key[1:].replace(".", "", 1).isdigit():
            scale = float(key[1:])
        elif key == "split":
            try:
                split_sigma = float(value)
            except ValueError:
                split_sigma = None
    return {
        "enabled": True,
        "model": model,
        "stage1Steps": stage1,
        "scale": scale,
        "targetWidth": target_w,
        "targetHeight": target_h,
        "splitSigma": split_sigma,
    }
```

- [ ] **Step 4: 在 `to_app_spec()` 里映射**

在 `sampling` 字典之前加入：

```python
    latent_token = _pick(options, "latent-upscaler")
    latent = _parse_latent_upscaler(latent_token)
    if latent_token and latent is None:
        issues.append(
            _issue(
                "RENDERSPEC_LATENT_UPSCALE_UNSUPPORTED",
                "warn",
                "RenderSpec 里的 --latent-upscaler 不是两段式格式，已忽略",
            )
        )
```

在 `spec` 字典的 `"advanced"` 之前加入：

```python
        "latentUpscale": latent or _empty_latent_upscale(),
```

- [ ] **Step 5: 跑测试确认通过**

Run: `python -m pytest -q tests/test_renderspec.py -k latent`
Expected: `2 passed`。

- [ ] **Step 6: 提交**

```powershell
git add app/renderspec.py tests/test_renderspec.py
git commit -m "feat(renderspec): restore latent upscaler settings from finished files"
```

---

### Task 8: 工作台前端卡片

**Files:**
- Modify: `web/src/components/workbench/ParamsPanel.tsx:54-63`（常量）、`:85-111`（能力门 / 模型列表）、`:198-260`（helpers）、`:850` 之后（卡片）
- Test: `pnpm exec tsc --noEmit` + `pnpm build`

- [ ] **Step 1: 写常量与空对象**

在 `ParamsPanel.tsx` 的 `W4A16_MIN_ENGINE` 之后加入：

```ts
// `--latent-upscaler` is accepted from 0.5.20 but deliberately absent from
// `tela render --help`, so the flag set cannot be used as the capability gate.
const LATENT_MIN_ENGINE = "0.5.20";
const LATENT_SCALES = [2, 3, 4] as const;
const LATENT_BLOCKED_MODES = new Set([
  "dub",
  "refmod",
  "quantize",
  "replay",
  "storyboard",
  "long-video",
]);
type LatentUpscale = NonNullable<Spec["latentUpscale"]>;
const EMPTY_LATENT: LatentUpscale = {
  enabled: false,
  model: "",
  stage1Steps: 0,
  scale: 2,
  targetWidth: 0,
  targetHeight: 0,
  splitSigma: null,
};
```

- [ ] **Step 2: 加能力门、模式门与模型下拉**

在 `const supportsExtend = ...` 之后加入：

```ts
  const supportsLatent =
    !caps ||
    caps.latentUpscaler === true ||
    (caps.latentUpscaler === undefined &&
      compareVersion(caps.version, LATENT_MIN_ENGINE) >= 0);
  const latentModeOk = !LATENT_BLOCKED_MODES.has(spec.mode) && !spec.mode.startsWith("image");
```

在 `const vaeOptions = ...` 之后加入：

```ts
  const latentModels = modelsQuery.data?.models.roles.latent_upscaler ?? [];
  const latentOptions = useMemo(() => toOptions(latentModels, primaryRoot), [latentModels, primaryRoot]);
```

- [ ] **Step 3: 加局部 Spec helper**

在 `const latentOptions = ...` 之后加入（这样 `toggleLatent` 能引用到它）：

```ts
  const setLatent = (key: keyof LatentUpscale, value: unknown) =>
    patch((draft) => {
      draft.latentUpscale = {
        ...(draft.latentUpscale ?? EMPTY_LATENT),
        [key]: value,
      } as LatentUpscale;
    });

  const toggleLatent = (enabled: boolean) =>
    patch((draft) => {
      const current = draft.latentUpscale ?? EMPTY_LATENT;
      const steps = Math.max(1, draft.sampling.steps || 1);
      const defaultStage1 = Math.max(1, steps - Math.max(1, Math.round(steps * 0.25)));
      draft.latentUpscale = {
        ...current,
        enabled,
        model: current.model || latentOptions[0]?.value || "",
        stage1Steps:
          current.stage1Steps > 0
            ? current.stage1Steps
            : enabled
              ? defaultStage1
              : 0,
      };
    });
```

- [ ] **Step 4: 计算展示值**

在 `const width = actualSize?.width; const height = actualSize?.height;` 之后加入：

```ts
  const latent = spec.latentUpscale ?? EMPTY_LATENT;
  const latentStage2 = (spec.sampling.steps || 0) - latent.stage1Steps;
  const latentTarget =
    latent.targetWidth > 0 && latent.targetHeight > 0
      ? { width: latent.targetWidth, height: latent.targetHeight }
      : width && height
        ? {
            width: Math.max(32, Math.round((width * latent.scale) / 32) * 32),
            height: Math.max(32, Math.round((height * latent.scale) / 32) * 32),
          }
        : null;
```

- [ ] **Step 5: 在输出卡片之后插入新卡片**

在 `</section>`（输出卡片结束，`<section className="wb-card">` 精度卡片开始之前）插入：

```tsx
      {supportsLatent && latentModeOk && (
        <section className="wb-card">
          <header className="wb-card-head">
            <Layers size={15} />
            <h3>SelfLift 潜空间放大</h3>
            <span className="muted small">两段式 · 省时间不省显存</span>
          </header>
          <div className="wb-card-body">
            <Switch
              checked={latent.enabled}
              onCheckedChange={toggleLatent}
              label="启用 --latent-upscaler"
              description="首段在 output 尺寸采样，提升 latent 后到目标尺寸收尾。"
            />
            {latent.enabled && (
              <>
                <label className="field" data-field="latentUpscale.model">
                  <span className="field-label">潜空间放大模型</span>
                  <Select value={latent.model} onChange={(event) => setLatent("model", event.target.value)}>
                    <option value="">（选择 latent_upscale_models 里的模型）</option>
                    {latentOptions.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}
                      </option>
                    ))}
                    {latent.model && !latentOptions.some((item) => item.value === latent.model) && (
                      <option value={latent.model}>{latent.model}（当前）</option>
                    )}
                  </Select>
                  <span className="field-hint">
                    放在 &lt;模型根&gt;/latent_upscale_models/；
                    <a
                      href="https://huggingface.co/LBH-123-AI/Minimax_h3_latent_Upscaler/tree/main/minimax_h3_latent_upscaler_3d_conv_v1"
                      target="_blank"
                      rel="noreferrer"
                    >
                      下载 BF16 权重（691 MB）
                    </a>
                  </span>
                </label>
                <div className="form-grid-2">
                  <label className="field" data-field="latentUpscale.stage1Steps">
                    <span className="field-label">首段步数（S1）</span>
                    <Input
                      type="number"
                      min={1}
                      max={Math.max(1, spec.sampling.steps - 1)}
                      value={latent.stage1Steps}
                      onChange={(event) => setLatent("stage1Steps", num(event.target.value, 0))}
                    />
                    <span className="field-hint">第二段 = 总步数 − S1 = {latentStage2} 步。</span>
                  </label>
                  <label className="field" data-field="latentUpscale.scale">
                    <span className="field-label">目标倍率</span>
                    <Select value={String(latent.scale)} onChange={(event) => setLatent("scale", Number(event.target.value))}>
                      {LATENT_SCALES.map((scale) => (
                        <option key={scale} value={String(scale)}>
                          {scale}×
                        </option>
                      ))}
                    </Select>
                  </label>
                </div>
                <div className="form-grid-2">
                  <label className="field" data-field="latentUpscale.targetWidth">
                    <span className="field-label">目标宽（可空）</span>
                    <Input
                      type="number"
                      min={32}
                      step={32}
                      value={latent.targetWidth || ""}
                      placeholder="自动"
                      onChange={(event) => setLatent("targetWidth", num(event.target.value, 0))}
                    />
                  </label>
                  <label className="field" data-field="latentUpscale.targetHeight">
                    <span className="field-label">目标高（可空）</span>
                    <Input
                      type="number"
                      min={32}
                      step={32}
                      value={latent.targetHeight || ""}
                      placeholder="自动"
                      onChange={(event) => setLatent("targetHeight", num(event.target.value, 0))}
                    />
                  </label>
                </div>
                <span className="field-hint">
                  首段 {width ?? "—"}×{height ?? "—"} → 成片{" "}
                  {latentTarget ? `${latentTarget.width}×${latentTarget.height}` : "—"}；总步数{" "}
                  {spec.sampling.steps}（S1 必须小于总步数）。
                </span>
                {latentStage2 <= 0 && (
                  <span className="field-hint">当前 S1 不小于总步数，入队会被规则 33 阻断。</span>
                )}
              </>
            )}
          </div>
        </section>
      )}
```

- [ ] **Step 6: 类型检查与构建**

Run: `cd web; pnpm exec tsc --noEmit`
Expected: 无输出、退出码 0。

Run: `cd web; pnpm build`
Expected: `tsc` 与 Vite 构建通过（当前沙箱若报 `spawn EPERM`，按 AGENTS §8 在完整权限环境重跑）。

- [ ] **Step 7: 提交**

```powershell
git add web/src/components/workbench/ParamsPanel.tsx
git commit -m "feat(workbench): add SelfLift latent upscale controls"
```

---

### Task 9: 文档、规则数与旧评估纠正

**Files:**
- Modify: `README.md:179`、`AGENTS.md:82`、`docs/api.md:439`、`docs/usage.md:37`
- Modify: `docs/usage.md`（新增 SelfLift 小节）
- Modify: `docs/eval-selflift-sampling.md`（结论纠正）

- [ ] **Step 1: 全局改规则数 32 → 33**

把以下四处 `32 条` 改为 `33 条`：

- `README.md` 的 `validate.py        32 条硬约束规则、Issue 分级与修复建议`
- `AGENTS.md` 的 `validate.py            32 条硬约束规则（含故事板 V30 / RefMod V31 / 复现与高级控制 V32）`
- `docs/api.md` 的 `POST | /api/validate | 32 条硬约束校验`
- `docs/usage.md` 的 `32 条硬约束的阻断与警告都能定位到具体控件。`

并在这四处补上 `V33` 的说明（示例：`复现与高级控制 V32 / SelfLift V33`）。

- [ ] **Step 2: 给 `docs/usage.md` 加使用小节**

在“引擎版本”或“高清 / 放大”相关小节之后加入：

````markdown
### SelfLift 潜空间放大（tela 0.5.20+）

工作台「SelfLift 潜空间放大」卡片对应 `--latent-upscaler` 的两段式 split：

```text
首段（S1 步，output 尺寸）→ 3D latent 提升 → 目标阶段（S2 步，目标尺寸）
```

- 总步数仍是 `--steps`；第二段 = 总步数 − 首段步数。首段必须 ≥ 1 且小于总步数。
- 目标倍率走 `:x2`；自定义目标走 `:size=WxH`，宽高必须 32 的倍数且大于首段。
- 模型放在 `<模型根>/latent_upscale_models/`，推荐
  `minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors`（691 MB，Apache-2.0）。
- **省时间不省显存**：峰值在目标分辨率阶段；24 GB 卡不要直接把 960x544 拉到 4K。
- 不能与 `--window-frames`、`--denoise < 1`、`--dwd-adapter`、`--remake`、`--dub`、
  `--canvas` / `--mask` / `--facefix`、像素域 `--upscaler`、`--spectral` 同时使用；
  `--extend` 只允许 `:soft` 源。
- 含音频的 H3 建议 tela 0.5.22+（0.5.22 修复了 split 跨段音频连续性）。
- 这个 flag **不在** `tela render --help` 里；应用按引擎版本 `>= 0.5.20` 判断能力。
````

- [ ] **Step 3: 纠正 `docs/eval-selflift-sampling.md`**

把 §0 的“一句话”与 §2.4 的结论改为：

```markdown
> 2026-12-16 补充：tela 0.5.20 已经把 SelfLift 做成 `--latent-upscaler` 的
> `<S1>+<S2>` split（不是 `--sampler selflift`；该采样器值至今仍被拒绝）。
> 本文 §2.4 的“引擎今天会拒绝”只适用于采样器值，不适用于 `--latent-upscaler`。
> 应用侧接入方案见 `docs/superpowers/plans/2026-12-16-selflift-latent-upscaler.md`。
```

- [ ] **Step 4: 检查文档没有把 `--upscaler` 与 `--latent-upscaler` 混写**

Run:

```powershell
Select-String -Path README.md,AGENTS.md,docs\usage.md,docs\api.md,docs\eval-selflift-sampling.md -Pattern "latent-upscaler|SelfLift"
```

Expected: 每处要么明确是潜空间两段式，要么明确是像素域 `--upscaler`；没有把两者当同一个 flag。

- [ ] **Step 5: 提交**

```powershell
git add README.md AGENTS.md docs/api.md docs/usage.md docs/eval-selflift-sampling.md
git commit -m "docs: document SelfLift latent upscaler and rule 33"
```

---

### Task 10: 真机验收与全量回归

**Files:**
- No source changes expected; if the real RenderSpec key or step logs differ, fix the owning parser/test in Task 7 / Task 6 and re-run.

- [ ] **Step 1: 安装权重**

```powershell
$root = "F:\Workspace\tela-models"
$dir = Join-Path $root "latent_upscale_models"
New-Item -ItemType Directory -Force $dir | Out-Null
$url = "https://huggingface.co/LBH-123-AI/Minimax_h3_latent_Upscaler/resolve/main/minimax_h3_latent_upscaler_3d_conv_v1/minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors"
curl.exe -L --fail --output (Join-Path $dir "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors") $url
Get-FileHash (Join-Path $dir "minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors") -Algorithm SHA256
```

Expected: `4F57821F5837F32F7142B67D815606DBD7550F194E5C769F7D6C3F83B146A5E6`（691 MB）。

- [ ] **Step 2: 两段式冒烟渲染**

```powershell
$root = "F:\Workspace\tela-models"
$tela = "F:\Workspace\tela-windows-x86_64-cu134-0.5.22\bin\tela.exe"
$model = Join-Path $root "latent_upscale_models\minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors"
& $tela render `
  --checkpoint "minimax_h3_hybrid_fl2va_ref2va_b25-49-int4.safetensors" `
  --quant dit=w4a8 `
  --prompt "a cat walking through a sunlit room" `
  --size 256x256 --frames 5 --steps 2 `
  --latent-upscaler "${model}:1+1:x2" `
  -o ".tmp\selflift-smoke.mp4"
if ($LASTEXITCODE -ne 0) { throw "selflift smoke failed: $LASTEXITCODE" }
```

Expected: 退出码 0，`.tmp\selflift-smoke.mp4` 生成。

- [ ] **Step 3: 检查 RenderSpec 回填**

```powershell
python -c "from app import renderspec; raw, issues = renderspec.extract(r'.tmp\selflift-smoke.mp4'); print(raw.get('options') if raw else issues)"
```

Expected: `options` 里能看到 `latent-upscaler=...:1+1:x2`。如果真实键是 `latent_upscaler`，把 `app/renderspec.py` 的 `_pick(options, "latent-upscaler")` 和 `tests/test_renderspec.py` 的键一起改掉，重跑 Task 7。

- [ ] **Step 4: 跑全量 Python 测试**

Run:

```powershell
$env:PYTHONPATH=".tmp"; python -m pytest -q -p aclfix --basetemp .tmp\pt
```

Expected: 全部通过（至少新增 15 条测试）。

- [ ] **Step 5: 前端全量检查**

```powershell
cd web
pnpm exec tsc --noEmit
pnpm build
```

Expected: 均通过；`pnpm build` 产物正常。

- [ ] **Step 6: 打包冒烟**

```powershell
.\build.ps1 -SkipWeb
```

Expected: PyInstaller + 冒烟 health 通过；安装包生成。若 `AuthorizationManager check failed`，按 `AGENTS.md` §5.5 用 scriptblock 方式运行，并先把 `$PSScriptRoot` 换成绝对路径。

- [ ] **Step 7: 真机质量 / 进度验收**

用同一 prompt / seed 跑两组：

```text
A: --size 960x544 --frames 73 --steps 8
B: --size 960x544 --frames 73 --steps 8 --latent-upscaler <model>:6+2:size=1920x1088
```

记录：

- 端到端耗时（B 应显著低于直接 1920x1088 的 8 步渲染，但不保证低于 A）；
- 峰值显存（B 按 1920x1088 计，必须高于 A）；
- 音轨是否连续、口型是否漂移（0.5.22）；
- 进度条是否单调（若阶段二把 `step n/m` 重置成 `1/S2`，在 `runner.py` 的进度事件里加阶段偏移，或在 UI 上标注阶段）；
- 成品 RenderSpec 回填后 `latentUpscale` 字段一致。

- [ ] **Step 8: 提交验收记录**

把真机结果写入 `docs/history.md` 的新小节（版本号、模型哈希、命令、耗时、峰值、结论），然后：

```powershell
git add docs/history.md
git commit -m "docs: record SelfLift latent upscaler validation"
```

---

## 3. 风险与回滚

| 风险 | 处置 |
| --- | --- |
| `--help` 不含 flag，能力探测误判 | 用 `capabilities.latentUpscaler`（版本门）+ 旧缓存 `setdefault` 兜底；不要改成 help 文本探测 |
| 旧引擎上误发 flag | 规则 33 `V33_LATENT_UNSUPPORTED` 在入队前 block；`enabled=false` 时 argv 逐字节不变 |
| 步数 / knots 不匹配导致引擎参数解析失败 | 规则 33 在本地先算 `S1+S2` 与 knots 数量 |
| 目标尺寸不是 32 的倍数 | 归一化 `snap_dimension` + 规则 33 双保险 |
| 模型不在顶层目录，引擎找不到 | 下拉框写入绝对路径；规则 33 检查 `engineResolvable` |
| 峰值显存被低估 | 估算按目标分辨率 + 0.7 GB upscaler 权重；UI 明示“省时间不省显存” |
| 与 window / denoise / remake / dub 冲突 | 规则 33 逐条 block，并在 UI 隐藏卡片（故事板 / 长视频 / 配音 / 静图） |
| 阶段二进度重置 | 真机验收必查；必要时在 runner 的进度映射里加阶段偏移，不改 `jobprobe` 的解析规则 |
| 输出名 `{size}` 误写首段尺寸 | `effective_output_size()` 统一给 `default_output_path` 使用 |

**回滚：** 每个 Task 独立 commit；关闭 `latentUpscale.enabled` 即回到旧行为，无数据迁移、无 `state.json` 变更。删除新模型角色不会影响既有模型扫描。

---

## 4. 验收标准（DoD）

- [ ] `tela 0.5.20+` 引擎上，工作台可启用 SelfLift，命令行预览出现 `--latent-upscaler <model>:S1+S2...`。
- [ ] `tela 0.5.18` 链接引擎上，开关不出现；手工带入的 spec 被 `V33_LATENT_UNSUPPORTED` 阻断。
- [ ] 步数不等于 `S1+S2`、knots 数量不符、目标尺寸非 32 倍数、目标不大于首段、模型缺失，均入队前 block。
- [ ] `--window-frames`、`--denoise < 1`、`--dwd-adapter`、`--remake`、`--dub`、`--canvas` / `--mask` / `--facefix`、像素 `--upscaler`、`--spectral` 均被规则 33 拦下。
- [ ] `enabled=false` 时 `tests/test_command.py` 的旧黄金 argv 逐字节不变。
- [ ] 成品 RenderSpec 能回填 `latentUpscale`，再渲染不会丢设置。
- [ ] `pytest`、`tsc --noEmit`、`pnpm build`、`build.ps1 -SkipWeb` 全通过。
- [ ] 真机至少一条带音频的两段式片段，记录耗时、峰值显存、进度单调性与音轨连续性。

---

## 5. 工作量

| 批次 | 内容 | 人日 |
| --- | --- | --- |
| A | Task 1–2（Spec / argv / 输出名） | 1.5 |
| B | Task 3–4（能力 / 模型角色） | 0.5 |
| C | Task 5（规则 33） | 1.0 |
| D | Task 6–7（估算 / RenderSpec） | 1.0 |
| E | Task 8（前端） | 1.5 |
| F | Task 9–10（文档 / 真机 / 打包） | 1.5–2.5 |
| **合计** | MVP（不含故事板 / 下载中心） | **7–8 人日** |

故事板 / 长视频支持、下载中心清单、`--from` 1:1 回放增强不在本计划；需要时另开计划。

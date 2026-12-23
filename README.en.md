# TelaDesktop-v100 (Unofficial V100 Fork)

> 🌐 语言 / Language: [简体中文](README.md) · **English** ([README.en.md](README.en.md))

> This project is the **V100 sm70 custom fork** of [mailzwj/TelaDesktop](https://github.com/mailzwj/TelaDesktop) (app version `0.16.0`), with no official affiliation to the upstream community client. Pair it with the sm70/CUDA 12.8 release of [xtanqn/tela-v100](https://github.com/xtanqn/tela-v100) (engine version `0.5.25`). Both projects retain their respective upstream licenses (client Apache-2.0, engine BUSL-1.1).

Tela Desktop is a Windows desktop workbench for the [tela](https://github.com/sfumato-ai/tela) inference engine. It turns tela's CLI capabilities into a local GUI: hardware detection, engine installation and rollback, generation workbench, job queue, model assets and download center, library, and diagnostics — all running locally with **no telemetry and no upload of user data** (network access occurs only when checking/downloading the tela engine, downloading model weights from Hugging Face or a mirror, fetching llama.cpp / FFmpeg on demand, or when **you explicitly use the cloud prompt assistant / asset understanding** to send short descriptions, reference images, or video frames to your configured endpoint; local llama.cpp mode is fully offline).

Currently wired CLI capabilities are `render` (including full-storyboard rendering via `render --shots`), `refmod`, `doctor`, and `serve` (local service console). `quantize` has no GUI yet (the Spec layer can still generate valid argv). The tools page `#/tools` includes a storyboard editor, prompt assistant, RefMod builder (with batch creation / external import), and inpaint / FaceFix; the workbench prompt card has a searchable snippet library, and the dub page has AI rewriting for `--dub` specifications.

- Current version: `0.16.0` (V100 sm70 special branch; upstream baseline `0.16.0`)
- Platform: Windows 10/11 x64 (NVIDIA RTX 30/40/50 series `sm_86` / `sm_89` / `sm_120` / `sm_121`; Tesla V100 `sm_70` requires the V100-specific engine, see [`docs/v100-profile.md`](docs/v100-profile.md))
- Form factor: single-instance desktop process, WebView2 window + local FastAPI, SPA and API on the same origin

## Downloads and Version Compatibility

| Asset | Description |
|---|---|
| [`TelaDesktop-v100-win64-with-engine.zip`](https://github.com/xtanqn/TelaDesktop-v100/releases/download/v0.16.0-v100.1/TelaDesktop-v100-win64-with-engine.zip) | One-click onedir package with the `tela-v100` engine already installed under `engines/tela/versions/0.5.25/` |
| [`TelaDesktop-v100-win64.zip`](https://github.com/xtanqn/TelaDesktop-v100/releases/download/v0.16.0-v100.1/TelaDesktop-v100-win64.zip) | Client only (no engine); import `tela-v100-windows-x86_64-cu128-sm70.zip` via **Engine Update → Import zip** |
| [`SHA256SUMS.txt`](https://github.com/xtanqn/TelaDesktop-v100/releases/download/v0.16.0-v100.1/SHA256SUMS.txt) | Checksums for both archives |

| Client release | Engine version | Companion engine release |
|---|---|---|
| `v0.16.0-v100.1` | `0.5.25` (ABI v5) | [`tela-v100 v0.5.25-v100.1`](https://github.com/xtanqn/tela-v100/releases/tag/v0.5.25-v100.1) |

The built-in engine uses the upstream-compatible `bin/` layout (`engines/tela/versions/0.5.25/bin/tela.exe`), which the client detects automatically via `find_engine_exe()` — no `state.json` or manual configuration is needed. CUDA 12 runtime DLLs are carried inside the engine's `bin/` directory; there are no duplicate DLLs in the app root. The client Apache-2.0 license and the engine's BUSL-1.1 license / third-party notices are both included in the one-click package.

## V100-Specific Adaptations

This is not merely an engine swap: the client includes a full V100 (sm70 / 16 GB) adaptation layer covering presets, default models, asset upload, process residency, and port management. See [`docs/v100-profile.md`](docs/v100-profile.md) for the operating spec and [`docs/history.md`](docs/history.md) for delivery records.

### Hardware Detection and V100 Mode

- `sm_70` is recognized as **V100 dedicated mode** with readiness `warn` rather than `block`; the overview banner's author link (`.readiness-link`) is styled to match all three themes.
- Official RTX architectures (`sm_86 / sm_89 / sm_120 / sm_121`) retain upstream behavior. `sm_70` forbids `dit=int8`, `nvfp4`, and `attn=fp4`; `support=untested` from `tela doctor --json` is treated as a warning, not a blocker.
- The companion engine is fixed to `xtanqn/tela-v100` `0.5.25` (sm70 / CUDA 12.8, SolAttn + SolVAE + resident FP8 + `fold_fp8_fast`). Legacy `0.5.20` has been removed from the client and payload; no rollback backup is kept.
- No system CUDA Toolkit is required for packaging: the engine zip carries `cudart64_12.dll` / `cublasLt64_12.dll`, and `build.ps1` skips duplicate copies in the app root, avoiding ~660 MB of redundancy and potential DLL conflicts.

### Three V100 Presets (Shared by Workbench and Serve Page)

| Preset | `v100-h3-fp8-turbo-4step` (V100 · FP8 · turbo 4-step) | `v100-h3-int8-turbo-4step` (V100 · INT8 · turbo 4-step, compatibility) | `v100-h3-int8-native-turbo-4step` (V100 · INT8 Native · turbo 4-step) |
|---|---|---|---|
| DiT | `minimax_h3_hybrid_fl2va_ref2va_b25-49-fp8_scaled.safetensors` | `minimax_h3_hybrid_fl2va_ref2va_b25-49-int8.safetensors` | Same as INT8 compatibility preset |
| Text Encoder | `qwen3vl_32b_minimax_h3_int4_convrot.safetensors` | Same | Same |
| Video VAE (encode / decode unified) | `minimax_h3_sol_vae_fp16.safetensors` | Same | Same |
| Audio VAE | `minimax_h3_audio_vae_fp32.safetensors` | Same | Same |
| LoRA | `minimax_h3_turbo_v4_step600_ema_pruned_comfyui.safetensors`, strength `0.75`, `fold` | Same | Same |
| Quantization | `text=w4a8`, `dit=bf16`, `attn-dense=sol`, `vae-video-dec=fp16` | Same | **`dit=int8`**, rest identical (native W8A16) |
| Sampling | `euler` / `4 steps` / `cfg 1.0` / `shift 12/3` | Same | Same |
| VRAM & acceleration | `vram-budget=16gb`, `spark=False` | Same | Same |
| Geometry | `0.4mp / 0.5mp / 0.6mp / 0.9mp` (`864×480`, etc., multiples of 32), frames `124 / 240 / 360`, default `73`, `seed 666` | Same | Same |

**Native INT8 mode (W8A16)**: on the V100 kernel, `dit=int8` keeps 1-byte INT8 weights resident in VRAM (~18.1 GiB), casts online INT8→FP16, and runs `cuBLASLtMatmul` on Volta FP16 Tensor Cores — no separate client switch is needed. Measured 22f DiT: 15.63s → 8.79s (−44%), DiT host heap 36.9 GiB → 18.5 GiB; long videos (124f / 240f) show no speed gain, but the chunked attention path is fixed and bit-exact regression passes. The original `dit=bf16` and FP8 presets are unchanged.

- Presets are **explicit, visible configuration templates**, not background injections: selecting one fills the Spec, and subsequent user edits remain authoritative. Both the workbench and the serve page share `app/v100_profile.py`.
- SolVAE's encoder tensors are byte-identical to the standard FP16 VAE (A/B on 73 frames: identical frame MD5, both 15.19 GiB peak VRAM), so encode and decode are unified on SolVAE; `vae-video-dec=fp16` uses the native unified FP16 path.
- On 0.5.25, V100 defaults to `dense=sol, sparse=sol`, and `--spark on` is bypassed with a warning. The real Spark path on sm70 uses software-emulated INT8 MMA and is much slower than Sol, so `spark` is always `False` in the presets.
- Preset paths are portable bare filenames resolved against `TELA_MODELS` / `COMFYUI_MODELS` multi-roots; legacy `E:/models/...` absolute paths are migrated automatically.

### Default Models and Component Selection

- **Set as default** on the Assets page writes `settings.modelDefaults`: `diffusion`, `text_encoder`, `vae` (default video VAE · encode), `videoVaeDecode` (default video VAE · decode), `audioVae`, `lora`, and `latent_upscaler`. The video VAE uses a role dropdown so one file does not overwrite all three VAE roles at once.
- The workbench parameter panel **always shows** four component selects for both official and V100 presets: `text encoder`, `video VAE (encode)`, `video VAE decode`, and `audio VAE`, with a first option of `(unspecified / engine default)`.
- Switching from a V100 preset back to an official preset resets those four fields to the corresponding `modelDefaults` assets while keeping checkpoint / LoRA / sampling selections intact. `resolveModelValue()` maps absolute paths back to dropdown option values, avoiding duplicate entries and preserving missing-file hints.
- **Minimal generation** `GET /api/minimal/profile` prefers these default models (matching names, relative paths, absolute paths, or resolved paths). Under V100 it inherits the preset's sampling, quantization, LoRA strength, and VRAM budget, but **keeps 8 steps (5+3 SelfLift)** and never overrides the user's selected models.

### Asset Library Upload and Output Directory

- The default output directory is `output` next to the app, and the cache directory is `output/temp` (`TELA_CACHE` and spill default here); both are created automatically.
- A dedicated `input` asset directory is added: the library scans both `input` and `output` — `input` holds uploaded and manually placed reference assets (marked "Asset"), while `output` holds generated results (retaining result semantics).
- The library page has an **upload button** at the top; files are saved directly into `input` and indexed immediately. Workbench asset selection uses the indexed path directly without copying the file again. Both the library page and "Pick from library" support source filtering, grouped by creation date by default.
- The cold-start output name template defaults to `{mode}_{seed}_{time}`, preventing repeated renders with the same mode and seed from overwriting earlier outputs.

### Process Residency (Hot Start) and Custom Port

- The workbench has a **Process Residency (Hot Start)** switch, off by default. When enabled, jobs run through an internal `tela serve` via `/v1/videos`, reusing one engine process across consecutive jobs.
- **Single port source of truth**: the serve page and workbench hot start share `settings.serve.port` (default `8765`). Editing the port on the serve page saves on blur and before/after service startup; the workbench reads the port dynamically on each hot-start decision and restarts the resident serve if it changes, without restarting the client. The old `workbench.hotStartPort` (`8766`) has been removed.
- **Model identity fingerprint** covers checkpoint, LoRA path/strength, `quant.dit`, `quant.text`, `quant.vae-video-dec`, text encoder / VAE paths, `vram-budget`, GPU, and spark. When the fingerprint is unchanged, changing only prompt / seed / resolution / frames / steps / sampler / cfg / shift does not reload DiT; when it changes, the old resident process is stopped and restarted with the new configuration.
- Workbench hot start and the manual serve page are **mutually exclusive** — only one resident engine process may exist at a time. Storyboard, RefMod, and Replay always use the cold-start path.
- The `#/serve` console supports a custom port, LAN listening (with confirmation), `/health` status, VRAM freeing, and endpoint browsing. The 0.5.25 engine does not provide sampling preview images for resident serve jobs (upstream 0.5.26's server-side preview endpoint has not been backported).

### V100 Known Limitations and Follow-ups

- Cold-start renders support TAEH3 live preview (ANSI / Kitty, falling back to linear estimation when the decoder is absent); resident serve jobs do not.
- `--spectral on` is wired and verified on V100; `speed` mode is pending. `--extend`, LiteCa, TaoMate-RefVSR, Ideogram4, and other 0.5.25 capabilities have not yet completed end-to-end V100 regression — see [`docs/v100-profile.md`](docs/v100-profile.md) for item-by-item status.
- The engine does not support ComfyUI `asym_w4a8_int8` 4-bit codebook checkpoints or the FP8 AdaLN projection in the E-drive Singularity v2 FP8 checkpoint; use the hybrid FP8 / INT8 checkpoints from the two presets above.

## UI Preview

![Tela Desktop job queue page: completed jobs, run info, and video artifact preview](docs/preview.png)

Job queue page: workspace navigation and hardware / engine status on the left, job list in the middle, and status, run info, logs, and artifact preview on the right. Images show thumbnails, videos play directly; full parameters and one-click reproduction are in the library.

## Quick Start (Development)

Requirements:

- Windows 10/11 x64
- Python 3.12+ (the packaged build uses `C:\flash-attention-v100-25.11\python-3.12.10\python.exe`)
- Node.js 18+ with pnpm (for the frontend)
- A `tela` engine binary: either download the [`tela-v100` release](https://github.com/xtanqn/tela-v100/releases/tag/v0.5.25-v100.1) and import it in the app, or pass `-EngineDir <extracted archive>` to `build.ps1`

```bash
pip install -r requirements.txt
cd web && pnpm install && pnpm build && cd ..
python main.py
```

The app opens a WebView2 window and serves the API locally. See [`docs/usage.md`](docs/usage.md) for page-level usage and [`docs/api.md`](docs/api.md) for the full local API endpoint table.

## Tests

```bash
pytest -q
```

For frontend type checking: `cd web && pnpm exec tsc --noEmit`.

## Packaging

```powershell
# Full build with the V100 engine bundled (produces a clean onedir under dist\TelaDesktop)
.\build.ps1 -Version 0.16.0 `
  -PythonExe "C:\flash-attention-v100-25.11\python-3.12.10\python.exe" `
  -EngineDir "<extracted tela-v100-windows-x86_64-cu128-sm70.zip>"
```

`build.ps1` validates `assets/` and `presets/` in the engine payload, runs `--smoke-test`, and executes `doctor --json` on the packaged engine. When the engine archive already carries `cudart64_12.dll` / `cublasLt64_12.dll` in `bin/`, the script skips copying duplicates to the app root. This V100 branch does **not** generate an NSIS installer; the release form is the onedir `dist\TelaDesktop`.

## Directory and Data Layout

- `app/` — FastAPI backend, Spec/validation, job runner, engine/serve management, V100 profiles
- `web/` — React + TypeScript frontend (Vite)
- `tests/` — pytest suite
- `docs/` — usage, API, release history, and V100 profile docs
- `dist/TelaDesktop/` — built onedir application (ignored by git)

Runtime data lives next to `TelaDesktop.exe`: `config/`, `jobs/`, `library/`, `logs/`, `output/` (including `output/temp` for `TELA_CACHE` / spill), `input/`, `mv/`, `downloads/`, `updates/`, `tools/`. `TELA_DATA_DIR` can override the data root for isolated testing. **Do not include these user-data directories in distributed archives** — build a clean package via `build.ps1` before releasing.

## Feature Overview

### Installation, Environment, and Engine

- Hardware detection with V100 readiness banner, engine version management (install / activate / rollback / import zip), capability probing, and local `tela serve` control.
- Engine update supports importing upstream-layout zip archives (`bin/tela.exe` or flat `tela.exe`), with SHA256 and `--version` verification.

### Models and Assets

- Model catalog by role (Diffusion, Text Encoder, Video VAE, Video VAE Decode, Audio VAE, LoRA, Latent Upscaler), "Set as default" for each role, and V100 profiles/asset defaults.
- Model downloads from Hugging Face / mirrors and managed FFmpeg / llama.cpp tools.

### Generation Workbench

- Modes: T2V, I2V, FL2VA keyframes, multi-reference, pi-H3 fast, plus V100 two profiles and minimal generation.
- Four component selects (`text encoder`, `video VAE (encode)`, `video VAE decode`, `audio VAE`) are always visible for both official and V100 presets, with `（未指定 / 引擎默认）` fallback.
- Prompt assistant, snippet library, drag-and-drop assets, `@` references, inpaint / FaceFix, and live command preview.

### Queue and Library

- Job queue with live sampling preview (TAEH3 / linear / ANSI or Kitty HUD), logs, diagnosis, reproduction, and artifact browsing.
- Library indexing with sidecar metadata and thumbnails.

### Platform

- Local `tela serve` console (OpenAI-compatible API), optional LAN access, and process-resident hot start (`workbench.hotStart`) sharing the configured serve port.

## Licenses and Upstream Dependencies

### This Project's License

Apache-2.0 — see [LICENSE](LICENSE).

### tela Engine

The bundled engine is [`xtanqn/tela-v100`](https://github.com/xtanqn/tela-v100), based on [sfumato-ai/tela](https://github.com/sfumato-ai/tela) v0.5.25, licensed under **BUSL-1.1** ([engine LICENSE](https://github.com/xtanqn/tela-v100/blob/main/LICENSE)). Free for personal, academic, evaluation, and commercial use under USD $1M in revenue/funding; commercial licensing is handled by Sfumato AI. The one-click client package includes the engine's `LICENSE`, `THIRD_PARTY_NOTICES.txt`, and `LICENSE.LGPL-2.1`.

### Other Third-Party Components

See the engine's `THIRD_PARTY_NOTICES.txt`, plus `requirements.txt` and `web/package.json` for client dependencies.

## Contributing

Contributions and issue reports are welcome. See the Chinese README's contribution section for the full collaboration notes; please test on a real V100 (sm70) before submitting engine-related changes.

---

> Maintainer: [@xtanqn](https://github.com/xtanqn) · Fork based on `mailzwj/TelaDesktop` 0.16.0 · Engine: `xtanqn/tela-v100` 0.5.25-v100.1

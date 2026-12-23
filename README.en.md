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

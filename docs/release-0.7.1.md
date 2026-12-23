# Tela Desktop 0.7.1

> 2026-12-14 · 应用 `0.7.0` → `0.7.1`。本轮把 M5 的 **RefMod** 从开发分支正式发版，
> 并重打前端、免安装目录版与 NSIS 安装包。

## 新增

- **RefMod 构建器（`#/tools/refmod`）**：三步向导——参考素材 → 概念 / 描述 / 保留度 / 尺寸 →
  输出名与预检。支持 concept、description、retention 0–1、dtype（f32 / f16 / bf16）、`--size`、
  `--frames`、`--max-seconds`、可选 mask。
- **预检**：最终路径 `<模型根>\refmods\<名字>.safetensors`、同名阻断 + 覆盖开关、体积/耗时估算、
  规则 31 问题列表、与实际任务一致的 `tela refmod` 命令预览。
- **已有 RefMod 列表**：直接读取 safetensors 头部的 `refmod_meta`（标题 / 概念 / 描述 / 来源 /
  dtype / 体积 / 时间），支持定位、重命名、移入回收站；外部放入 `refmods/` 的文件也会列出。
- **生成页挂载**：工作台「RefMod」卡支持多个 RefMod、strength 0–1、copies 1–10、一键清空；
  Viggle Remake 可用它替代 sheet。
- **后端**：`app/refmods.py`、`build_refmod_args()`、rule 31（`V31_*`）、7 条 `/api/refmods*`、
  runner 的 `refmod` 子命令支持与 `.safetensors` 产物收集。

## 修复

- RefMod 预检不再误报 `V14_LCM_NO_LORA`（“6 步 lcm 且没有挂 LoRA”）：构建任务不跑采样器，
  页面也没有采样器 / 步数控件；规则 14 现在对 `refmod` / `quantize` 跳过。
- RefMod 不再把 `--max-seconds 0` / `--frames 0` 传给引擎。`0` 是“交给引擎决定”的哨兵值，
  而 tela 对非正的 `--max-seconds` 会直接报 `must be positive`；构建器现在只在值大于 0 时发这两个 flag。

## 验证

- `pytest`：**893 passed**（新增 43 条 RefMod 覆盖，含默认参数与规则 14 豁免）。
- `tsc --noEmit`：通过。
- Vite build：通过（`index-BYx27_st.js` 651.31 kB / `index-DmPNcRdv.css` 80.53 kB）。
- `build.ps1 -SkipWeb`：通过；冒烟 health 通过；`TelaDesktop.exe` FileVersion/ProductVersion
  均为 `0.7.1`。
- 真实引擎：`tela 0.5.18 refmod --frames 5 --size 0.25mp --dtype f16` 输出 98,784 字节 / 0.9 s，
  头部元数据可读。

## 已知限制

- RefMod 的**批量创建**与**外部导入向导**（F05）未做；外部文件放进 `refmods/` 可被列出。
- runner 的完整真机 RefMod 链路未在沙箱内跑（无法在模型根创建 `refmods/`）；发布前建议用真实模型根
  跑一次构建 → 列表 → 生成页挂载的闭环。
- 构建产物仍未签名，SmartScreen 可能拦截。

## 产物

- `dist\TelaDesktop\TelaDesktop.exe` —— 免安装目录版（45.1 MB）。
- `dist\TelaDesktop-Setup-0.7.1.exe` —— NSIS 安装包（21.6 MB，22,644,107 字节）。
- `F:\TelaStudio-发布\TelaDesktop-Setup-0.7.1.exe` —— 工作区外的发布副本。

## 升级

**0.7.0 → 0.7.1 无破坏性变更**，无需迁移数据；安装目录与 `APP_ID` 不变，老用户原地升级。

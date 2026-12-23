# M1-D 结果预览与作品库 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让产物"能用起来"：任务成功后自动入库，队列页可直接预览图片/视频，`#/library` 提供网格浏览、过滤、详情与一键复现，`/api/files` 提供带 Range 的流式访问与磁盘缓存的缩略图。

**Architecture:** 新增 `app/library.py`（SQLite 索引 + 磁盘缩略图缓存 + 元数据旁车）与 `app/thumbs.py`（GDI+ 缩略图渲染 + 按 path/mtime/size 缓存）。`app/server.py` 增加 `/api/files/*` 与 `/api/library*`，所有文件访问都以"索引里存在"为准，而不是信任任意路径。前端新增 `#/library` 页与预览组件，队列页复用同一预览组件。

**Tech Stack:** Python 标准库 `sqlite3` / `ctypes`(GDI+) / FastAPI Range 流；React 18 + TypeScript strict + TanStack Query + Zustand。

---

## 1. 范围与口径

### 1.1 本阶段交付（features.md C28、E01–E06）

| 分层 | 内容 |
|---|---|
| 索引 | 扫描输出目录 + 任务产物，增量 upsert（path+mtime+size），忽略隐藏/临时文件 |
| 旁车 | 每个产物写 `<name>.json`（argv、spec、seed、模型、tela 版本、耗时、路径），可关闭 |
| 缩略图 | 磁盘缓存 `cache/thumbs/`，图片 GDI+ 缩放，视频回退占位 |
| 文件 API | `GET /api/files/stream`（Range）、`GET /api/files/thumb`、`GET /api/files/meta` |
| 作品库 API | 列表/过滤/搜索/排序、详情、收藏、标签、删除、重扫、取 spec |
| 前端 | `#/library` 网格 + 过滤 + 详情 + 预览 + 收藏/删除/定位 + 一键复现；队列页成功任务可跳转 |

### 1.2 明确不做（留待 M2+）

- 虚拟滚动（先用分页 + "加载更多"）。
- 标签的批量编辑 UI、收藏夹集合、多用户。
- 视频逐帧/倍速控件（用原生 `<video controls>`）。
- 云端同步、去重扫描。

### 1.3 版本与提交

- 版本保持 `0.1.0`（M1-E 验收后才升 `0.2.0`）。
- 每个 Task 一次提交，前缀 `M1-D:`。

---

## 2. 文件结构

| 文件 | 责任 |
|---|---|
| `app/thumbs.py` | GDI+ 缩略图渲染；按 (path, mtime, size) 命名缓存到 `cache/thumbs/` |
| `app/library.py` | LibraryStore：SQLite 索引、增量扫描、过滤查询、收藏/标签、旁车写读、删除 |
| `app/server.py` | `/api/files/*`、`/api/library*`；`features.library = true` |
| `tests/test_library.py` | 扫描/增量/过滤/收藏/删除/旁车/损坏容忍 |
| `tests/test_api_files.py` | 白名单、Range、缩略图缓存命中、meta |
| `tests/test_api_library.py` | 列表/详情/收藏/删除/重扫/spec |
| `web/src/pages/Library.tsx` | 作品库页 |
| `web/src/components/library/*` | 网格卡片、过滤条、详情面板、预览器 |
| `web/src/lib/queries.ts` | `useLibrary` / `useLibraryItem` |
| `web/src/lib/types.ts` | `LibraryItem`、`LibraryList` |

---

## 3. 关键不变量

1. **文件访问只认索引**：`/api/files/stream` 与 `/api/files/thumb` 只放行 `library` 表里的 path（外加既有草稿引用/任务产物白名单），不做任意路径读取。
2. **增量扫描幂等**：同一批文件重复扫描不产生重复行，不重写合成时间；mtime+size 未变则跳过。
3. **缩略图缓存可失效**：缓存键含 mtime，文件被覆盖后自动重建。
4. **旁车失败不阻塞索引**：旁车写入失败只记日志，不影响入库。
5. **删除默认只删索引**：`DELETE /api/library/{id}` 不动文件；显式 `?delete=1` 才删磁盘文件，且必须位于允许的输出根内。
6. **一键复现不改写历史**：从库加载 spec 到工作台草稿，不修改已存在的 job 记录。

---

## 4. Task 拆解

- [ ] **T1** `app/thumbs.py`：迁移 GDI+ 渲染，新增磁盘缓存 + 单测（命中/失效/非图片返回 None）。
- [ ] **T2** `app/library.py`：schema、增量扫描、upsert、列表过滤、收藏、删除、旁车；单测。
- [ ] **T3** `/api/files/*`：流式（Range）+ 缩略图 + meta；白名单来自索引；单测。
- [ ] **T4** `/api/library*`：列表/详情/PATCH 收藏标签/DELETE/scan/spec；bootstrap `features.library`；单测。
- [ ] **T5** 前端：`Library.tsx` + 网格/过滤/详情/预览 + 一键复现；路由与侧栏接上。
- [ ] **T6** 队列页：成功任务产物区可直接播放/预览，并提供"在作品库查看"。
- [ ] **T7** 文档与验收：README API 表、AGENTS 状态、`pytest` 全绿、`tsc`/`pnpm build`、打包冒烟。

---

## 5. 验收

- 任务成功后，`/api/library` 能列出该产物，缩略图可加载。
- 在作品库点击"一键复现"，工作台草稿被替换为该产物的参数，且可直接再次入队。
- 删除索引后文件仍在；`?delete=1` 才删除文件。
- `pytest` 全绿；`tsc --noEmit` 与 `pnpm build` 通过；安装包可安装并冒烟。

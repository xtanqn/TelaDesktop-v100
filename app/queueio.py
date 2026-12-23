"""Queue import/export as plain JSON.

Exported entries carry only what is needed to re-enqueue a render: the title and
the spec. Job ids, argv, artifacts and progress are dropped on purpose — they are
machine-specific and would make an export look re-runnable when the files behind
it are gone.
"""

from __future__ import annotations

from typing import Any

QUEUE_SCHEMA = 1
MAX_IMPORT_JOBS = 50


def export_jobs(jobs: list[dict[str, Any]]) -> dict[str, Any]:
    if not jobs:
        raise ValueError("队列为空，没有可导出的任务")
    entries: list[dict[str, Any]] = []
    for job in jobs:
        spec = job.get("spec")
        if not isinstance(spec, dict) or not spec:
            continue
        entries.append(
            {
                "title": str(job.get("title") or ""),
                "mode": str(job.get("mode") or spec.get("mode") or ""),
                "spec": spec,
            }
        )
    if not entries:
        raise ValueError("没有包含 spec 的任务可导出")
    return {"schema": QUEUE_SCHEMA, "jobs": entries}


def plan_import(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ValueError("导入文件必须是 JSON 对象")
    if payload.get("schema") != QUEUE_SCHEMA:
        raise ValueError(f"不支持的队列 schema：{payload.get('schema')!r}（需要 {QUEUE_SCHEMA}）")
    jobs = payload.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("jobs 必须是非空数组")
    if len(jobs) > MAX_IMPORT_JOBS:
        raise ValueError(f"一次最多导入 {MAX_IMPORT_JOBS} 个任务（当前 {len(jobs)} 个）")
    planned: list[dict[str, Any]] = []
    for index, entry in enumerate(jobs, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"第 {index} 项不是对象")
        spec = entry.get("spec")
        if not isinstance(spec, dict) or not spec:
            raise ValueError(f"第 {index} 项缺少 spec")
        planned.append({"title": str(entry.get("title") or ""), "spec": spec})
    return planned

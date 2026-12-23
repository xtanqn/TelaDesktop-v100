"""Expand a batch request into concrete specs.

A batch is the cartesian product of the request's axes; an absent axis is a single
value, so the M2-D seed sweep falls out as the degenerate case. Expansion is pure
— every row still goes through ``prepare_spec``/``validate_spec`` inside
``JobRunner.submit``, so grid snapping happens per row and not here.
"""

from __future__ import annotations

import copy
from typing import Any, Iterable

#: Hard ceiling on jobs per request. 50 was the seed-sweep cap; a matrix makes it
#: far easier to ask for thousands, so the cap stays.
MAX_BATCH_JOBS = 50

STEPS_RANGE = (1, 100)
CFG_RANGE = (0.0, 20.0)


class BatchPlanError(ValueError):
    """A malformed or oversized matrix, with the code the API should report.

    Oversized plans and unparseable axes both used to surface as
    ``JOB_BATCH_TOO_LARGE``, so a typo in the CFG field told the user to shrink a
    plan that was never too large.
    """

    def __init__(self, message: str, code: str = "JOB_BATCH_INVALID") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def _numbers(values: Iterable[Any] | None, label: str, cast) -> list[Any] | None:
    cleaned = _clean(values)
    if not cleaned:
        return None
    try:
        return [cast(value) for value in cleaned]
    except (TypeError, ValueError) as exc:
        raise BatchPlanError(f"{label} 里有无法解析的值：{exc}") from exc


def _clean(values: Iterable[Any] | None) -> list[Any]:
    return [value for value in (values or []) if value is not None and value != ""]


def _clone(spec: dict[str, Any]) -> dict[str, Any]:
    # Deep copy: rows are mutated independently, and a shallow copy would leak
    # the output/sampling axes across the whole batch.
    clone = copy.deepcopy(spec)
    clone.setdefault("output", {})
    clone.setdefault("sampling", {})
    return clone


def expand_matrix(
    spec: dict[str, Any],
    *,
    seed_count: int = 1,
    seed_step: int = 1,
    steps: Iterable[int] | None = None,
    samplers: Iterable[str] | None = None,
    sizes: Iterable[str] | None = None,
    cfgs: Iterable[float] | None = None,
) -> list[dict[str, Any]]:
    """Return one spec per matrix cell, in seed-major order."""
    try:
        count = max(1, min(int(seed_count or 1), MAX_BATCH_JOBS))
        step = int(seed_step or 1) or 1
    except (TypeError, ValueError) as exc:
        raise BatchPlanError(f"seed 数量 / 步进无法解析：{exc}") from exc

    base_seed = (spec.get("output") or {}).get("seed", -1)
    try:
        base_seed = 0 if base_seed is None or int(base_seed) < 0 else int(base_seed)
    except (TypeError, ValueError) as exc:
        raise BatchPlanError(f"起始 seed 无法解析：{exc}") from exc

    step_axis: list[int | None] = _numbers(steps, "步数", int) or [None]
    sampler_axis: list[str | None] = [str(value) for value in _clean(samplers)] or [None]
    size_axis: list[str | None] = [str(value) for value in _clean(sizes)] or [None]
    cfg_axis: list[float | None] = _numbers(cfgs, "CFG", float) or [None]

    total = count * len(step_axis) * len(sampler_axis) * len(size_axis) * len(cfg_axis)
    if total > MAX_BATCH_JOBS:
        raise BatchPlanError(
            f"批量组合超过上限 {MAX_BATCH_JOBS} 个任务（当前 {total} 个）",
            "JOB_BATCH_TOO_LARGE",
        )

    rows: list[dict[str, Any]] = []
    for index in range(count):
        seed = base_seed + index * step
        for step_value in step_axis:
            for sampler in sampler_axis:
                for size in size_axis:
                    for cfg in cfg_axis:
                        row = _clone(spec)
                        axes: dict[str, Any] = {"seed": seed}
                        row["output"]["seed"] = seed
                        if step_value is not None:
                            axes["steps"] = max(STEPS_RANGE[0], min(STEPS_RANGE[1], int(step_value)))
                            row["sampling"]["steps"] = axes["steps"]
                        if sampler is not None:
                            axes["sampler"] = sampler
                            row["sampling"]["sampler"] = sampler
                        if size is not None:
                            axes["size"] = size
                            row["output"]["size"] = size
                        if cfg is not None:
                            axes["cfg"] = max(CFG_RANGE[0], min(CFG_RANGE[1], float(cfg)))
                            row["sampling"]["cfg"] = axes["cfg"]
                        row["output"]["axes"] = axes
                        rows.append(row)
    return rows


def batch_title(base: str, index: int, axes: dict[str, Any]) -> str:
    """Human title for one matrix cell, e.g. ``批量 · #3 · steps=25``."""
    parts = [str(base or "批量"), f"#{index + 1}"]
    extras = [f"{key}={value}" for key, value in axes.items() if key != "seed"]
    if extras:
        parts.append(" · ".join(extras))
    return " · ".join(parts)

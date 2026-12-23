from __future__ import annotations

import pytest

from app.batchplan import MAX_BATCH_JOBS, batch_title, expand_matrix


def _spec() -> dict:
    return {
        "mode": "t2v",
        "output": {"seed": 10, "frames": 73, "size": "0.32mp"},
        "sampling": {"steps": 25, "sampler": "euler", "cfg": 1.0, "shift": "6/3"},
    }


def test_empty_axes_are_the_single_seed_sweep() -> None:
    rows = expand_matrix(_spec(), seed_count=3, seed_step=5)
    assert [row["output"]["seed"] for row in rows] == [10, 15, 20]


def test_matrix_crosses_seeds_and_steps() -> None:
    rows = expand_matrix(_spec(), seed_count=2, seed_step=1, steps=[10, 25, 40])
    assert len(rows) == 6
    assert [(r["output"]["seed"], r["sampling"]["steps"]) for r in rows] == [
        (10, 10), (10, 25), (10, 40), (11, 10), (11, 25), (11, 40),
    ]


def test_sampler_and_size_axes_apply() -> None:
    rows = expand_matrix(_spec(), seed_count=1, seed_step=1, samplers=["euler", "lcm"], sizes=["0.32mp", "0.92mp"])
    assert len(rows) == 4
    assert {row["sampling"]["sampler"] for row in rows} == {"euler", "lcm"}
    assert {row["output"]["size"] for row in rows} == {"0.32mp", "0.92mp"}


def test_rows_are_independent_copies() -> None:
    rows = expand_matrix(_spec(), seed_count=2, seed_step=1, steps=[10, 40])
    rows[0]["sampling"]["steps"] = 99
    rows[0]["output"]["size"] = "x"
    # Rows are seed-major, so rows[1] is the *second* steps cell of the same seed:
    # with opt-in axes it has to keep its own value, not the one this test wrote.
    assert rows[1]["sampling"]["steps"] == 40
    assert rows[2]["sampling"]["steps"] == 10
    assert rows[2]["output"]["size"] == "0.32mp"
    assert rows[2]["sampling"]["sampler"] == "euler"


def test_each_row_records_its_axes() -> None:
    rows = expand_matrix(_spec(), seed_count=1, seed_step=1, steps=[25], cfgs=[2.5])
    assert rows[0]["output"]["axes"] == {"seed": 10, "steps": 25, "cfg": 2.5}


def test_cfg_is_clamped() -> None:
    rows = expand_matrix(_spec(), seed_count=1, seed_step=1, cfgs=[-5, 999])
    assert [row["sampling"]["cfg"] for row in rows] == [0.0, 20.0]


def test_steps_are_clamped() -> None:
    rows = expand_matrix(_spec(), seed_count=1, seed_step=1, steps=[0, 5000])
    assert [row["sampling"]["steps"] for row in rows] == [1, 100]


def test_matrix_cap_is_enforced() -> None:
    with pytest.raises(ValueError) as excinfo:
        expand_matrix(
            _spec(),
            seed_count=50,
            seed_step=1,
            steps=[1, 2, 3, 4],
            samplers=["euler", "lcm"],
            sizes=["a", "b", "c", "d"],
        )
    assert str(MAX_BATCH_JOBS) in str(excinfo.value)


def test_negative_seed_starts_from_zero() -> None:
    spec = _spec()
    spec["output"]["seed"] = -1
    rows = expand_matrix(spec, seed_count=2, seed_step=1)
    assert [row["output"]["seed"] for row in rows] == [0, 1]


def test_batch_title_lists_non_seed_axes() -> None:
    assert batch_title("批量", 0, {"seed": 10, "steps": 25}) == "批量 · #1 · steps=25"
    assert batch_title("批量", 2, {"seed": 12}) == "批量 · #3"


def test_oversized_plan_reports_its_own_code() -> None:
    from app.batchplan import BatchPlanError

    with pytest.raises(BatchPlanError) as excinfo:
        expand_matrix(_spec(), seed_count=50, steps=[1, 2, 3, 4], samplers=["euler", "lcm"], sizes=["a", "b", "c"])
    assert excinfo.value.code == "JOB_BATCH_TOO_LARGE"


def test_malformed_axis_is_not_blamed_on_the_cap() -> None:
    # A typo in CFG must not tell the user their (perfectly small) plan is too large.
    from app.batchplan import BatchPlanError

    with pytest.raises(BatchPlanError) as excinfo:
        expand_matrix(_spec(), seed_count=1, cfgs=["loud"])
    assert excinfo.value.code == "JOB_BATCH_INVALID"
    assert "上限" not in excinfo.value.message

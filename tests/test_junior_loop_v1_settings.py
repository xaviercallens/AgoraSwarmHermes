"""Harness settings of v1.0.0 (loops 1 and 2 lessons), each off by default.

Every test that turns a setting on has a twin that leaves it off and checks the old result key for key: the runs
frozen before v1.0.0 (loop 1, loop 2) never carry these settings and must keep their behaviour on this harness.
"""

from __future__ import annotations

import json

import pytest

import junior_loop_fakes as fk
from agora_control import junior_loop as jl
from test_junior_pr_loop_runner import runner  # noqa: F401 - fixture

REPOS = [f"own/r{i}" for i in range(5)]
LOOP1_SUMMARY_KEYS = ["anchor", "categories", "dryrun", "loop", "main", "n_tasks", "pilot", "pilot_per_repo", "repos",
                      "reserve", "reserve_per_repo", "shape", "specialisations"]


def loop_rows(main: int = 100) -> list[dict]:
    rows = [fk.task(f"m{i:03d}", repo=REPOS[i % 5], pilot=i < 10, cluster=f"main-{i}") for i in range(main)]
    rows += [fk.task(f"a{i:02d}", repo=REPOS[i % 5], set="anchor", cluster=f"anchor-{i}") for i in range(20)]
    rows += [fk.task(f"r{i:02d}", repo=REPOS[i % 5], set="reserve", cluster=f"reserve-{i}") for i in range(10)]
    return rows


def parsed(rows: list[dict]) -> list[jl.Task]:
    return [jl.parse_task(r) for r in rows]


# ------------------------------------------------------------------ (a) loop size

def test_a_loop_of_100_keeps_the_summary_of_loop_1():
    tasks = parsed(loop_rows())
    default = jl.check_task_set(tasks)
    assert sorted(default) == LOOP1_SUMMARY_KEYS and "loop_size" not in default
    assert jl.check_task_set(tasks, loop_size=jl.LOOP_SIZE) == default  # the default written out: the same summary


def test_a_loop_of_50_freezes_with_the_shape_loop():
    tasks = parsed(loop_rows(50))  # loop 2: 50 main (10 pilot), 20 anchor, 10 reserve on 5 repositories
    with pytest.raises(jl.TaskError, match="a loop has 100 main tasks, found 50"):
        jl.check_task_set(tasks)
    s = jl.check_task_set(tasks, loop_size=50)
    assert (s["shape"], s["main"], s["pilot"], s["anchor"], s["reserve"], s["loop_size"]) == ("loop", 50, 10, 20, 10, 50)
    assert sorted(s) == sorted([*LOOP1_SUMMARY_KEYS, "loop_size"])
    with pytest.raises(jl.TaskError, match="a loop has 60 main tasks, found 50"):
        jl.check_task_set(tasks, loop_size=60)
    # the other rules of the shape stay
    bad = loop_rows(50)
    bad[0]["pilot"] = False
    with pytest.raises(jl.TaskError, match="pilot set must hold 2"):
        jl.check_task_set(parsed(bad), loop_size=50)


@pytest.mark.parametrize("size", [19, 101, 0, True, "50", 50.0])
def test_a_loop_size_is_a_whole_number_in_range(size):
    with pytest.raises(jl.TaskError, match="loop size is a whole number"):
        jl.check_task_set(parsed(loop_rows(50)), loop_size=size)


def test_a_loop_size_is_for_the_loop_shape_only():
    tasks = parsed(loop_rows(50))
    with pytest.raises(jl.TaskError, match="shape 'loop' only"):
        jl.check_task_set(tasks, shape="free", loop_size=50)
    assert "loop_size" not in jl.check_task_set(tasks, shape="free")


def test_a_runner_validates_and_freezes_a_loop_of_50(runner, tmp_path, capsys):  # noqa: F811
    tasks_file = tmp_path / "tasks.jsonl"
    tasks_file.write_text("".join(json.dumps(r) + "\n" for r in loop_rows(50)))
    run_dir = tmp_path / "run"
    assert runner.main(["validate", "--tasks", str(tasks_file), "--loop-size", "50"]) == 0
    assert json.loads(capsys.readouterr().out)["loop_size"] == 50
    assert runner.main(["validate", "--tasks", str(tasks_file)]) == jl.EXIT_REFUSED
    assert runner.main(["freeze", "--tasks", str(tasks_file), "--run-dir", str(run_dir), "--loop-size", "50"]) == 0
    lock = json.loads((run_dir / "tasks.lock.json").read_text())
    assert lock["summary"]["shape"] == "loop" and lock["summary"]["loop_size"] == 50
    assert runner.main(["freeze", "--tasks", str(tasks_file), "--run-dir", str(tmp_path / "run2"),
                        "--shape", "free", "--loop-size", "50"]) == jl.EXIT_REFUSED
    inventory = tmp_path / "inventory.jsonl"
    inventory.write_text("".join(json.dumps({k: v for k, v in r.items() if k not in ("set", "pilot")}) + "\n"
                                 for r in loop_rows(50)))
    out = tmp_path / "drawn.jsonl"
    capsys.readouterr()
    assert runner.main(["draw-sets", "--inventory", str(inventory), "--out", str(out), "--loop-size", "50"]) == 0
    assert json.loads(capsys.readouterr().out)["loop_size"] == 50
    assert jl.check_task_set(jl.parse_tasks_text(out.read_text()), loop_size=50)["main"] == 50

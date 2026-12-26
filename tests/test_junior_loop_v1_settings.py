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


# ------------------------------------------------------------------ (d) few-shot guide cut

LOOP2_SWITCHES_SHA = "660f6cbed6fa15f24215a34942e3bf3b28ca268198fde0c91ae91733f7cf4940"  # tasks.lock.json of loop 2
LONG_GUIDE = "Add a test for sub(). " * 100  # 2200 characters: every tests row of loop 2 was longer than 1500


def fewshot_success(tid, **over):
    row = {"task_id": tid, "repo": "own/proj", "category": "tests", "role": "main", "guide": f"Guide of {tid}.",
           "answer": ("TITLE: T\nRATIONALE: R\nFILE: tests/test_calc.py\n<<<<<<< SEARCH\n=======\n"
                      "def test_x():\n    assert True\n>>>>>>> REPLACE\n")}
    row.update(over)
    return jl.fewshot_row(row)


def make_tests_task():
    return jl.parse_task(fk.task("t1", category="tests", allowed_files=["tests/test_sub.py"],
                                 mutation={"path": "calc.py", "search": "    return a - b", "replace": "    return a + b"}))


def test_d_the_switch_file_of_loop_2_still_gives_the_lock_of_loop_2(runner):  # noqa: F811
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "docs" / "junior_pr_loops" / "loop2_switches.json"
    switches = runner.load_switches(str(path))
    assert "fewshot_guide_cut" not in switches and jl.switches_sha256(switches) == LOOP2_SWITCHES_SHA
    on = jl.switches_dict(jl.parse_switches({**json.loads(path.read_text()), "fewshot_guide_cut": True}))
    assert on["fewshot_guide_cut"] is True and jl.parse_switches(on).fewshot_guide_cut
    assert jl.switches_sha256(on) != LOOP2_SWITCHES_SHA
    assert jl.LOOP1_SWITCHES.fewshot_guide_cut is False and jl.parse_switches({}).fewshot_guide_cut is False
    with pytest.raises(jl.SwitchError, match="true or false"):
        jl.parse_switches({"fewshot_guide_cut": "yes"})


def test_d_off_a_long_guide_is_left_out_as_before():
    task, excluded = make_tests_task(), {"ids": set(), "hashes": set(), "clusters": set()}
    long_row = fewshot_success("a1", guide=LONG_GUIDE)
    assert jl.choose_fewshot(task, [long_row], excluded) is None
    short = fewshot_success("b2")
    assert jl.fewshot_block(short) == jl.fewshot_block(short, cut_guide=True)  # a short guide: the same text
    assert jl.shown_guide(LONG_GUIDE) == LONG_GUIDE.strip()


def test_d_on_a_long_guide_is_shown_cut_with_a_mark():
    task, excluded = make_tests_task(), {"ids": set(), "hashes": set(), "clusters": set()}
    long_row = fewshot_success("a1", guide=LONG_GUIDE)
    assert jl.choose_fewshot(task, [long_row], excluded, cut_guide=True)["task_id"] == "a1"
    block = jl.fewshot_block(long_row, cut_guide=True)
    guide = block.split("Its guide:\n-----\n", 1)[1].split("\n-----\n", 1)[0]
    assert guide.endswith("\n" + jl.FEWSHOT_GUIDE_CUT_MARK)
    assert len(guide) <= jl.FEWSHOT_MAX_GUIDE_CHARS + 1 + len(jl.FEWSHOT_GUIDE_CUT_MARK)
    assert LONG_GUIDE.strip().startswith(guide[: -len(jl.FEWSHOT_GUIDE_CUT_MARK) - 1])
    # the answer cap and the other rules stay
    too_long = fewshot_success("c3", guide=LONG_GUIDE, answer="TITLE: T\nRATIONALE: R\nFILE: tests/test_calc.py\n"
                               "<<<<<<< SEARCH\n=======\n" + "x = 1\n" * 500 + ">>>>>>> REPLACE\n")
    assert jl.choose_fewshot(task, [too_long], excluded, cut_guide=True) is None


def test_d_a_hidden_line_in_the_cut_part_still_excludes_the_row():
    task, excluded = make_tests_task(), {"ids": set(), "hashes": set(), "clusters": set()}
    hidden = "HIDDEN_ACCEPTANCE_LINE = 'only the runner and the frontier see this'"
    row = fewshot_success("a1", guide=LONG_GUIDE + "\n" + hidden)
    assert hidden not in jl.shown_guide(row["guide"], cut_guide=True)
    assert jl.choose_fewshot(task, [row], excluded, cut_guide=True) is None


def test_d_the_runner_passes_the_switch_to_the_example(runner):  # noqa: F811
    from types import SimpleNamespace
    task = make_tests_task()
    long_row = fewshot_success("a1", guide=LONG_GUIDE)
    for cut, expected in ((False, ""), (True, "a1")):
        switches = jl.parse_switches({"fewshot": True, **({"fewshot_guide_cut": True} if cut else {})})
        fake = SimpleNamespace(extras=jl.prompt_extras(switches), switches=switches, fewshot_rows=[long_row], tasks=[task])
        extras = runner.Loop.task_extras(fake, task, {"tests/test_sub.py": None})
        assert extras.fewshot_task == expected
        assert (jl.FEWSHOT_GUIDE_CUT_MARK in extras.fewshot) is cut

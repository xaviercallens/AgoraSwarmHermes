"""Loop 2, stage 3: the number of draws per category and the optional thinking per category (switches
``draws_by_category``, ``think_for``)."""

from __future__ import annotations

import json

import pytest

import junior_loop_fakes as fk
from agora_control import junior_loop as jl
from agora_control import junior_loop_supervisor as sup
from test_junior_pr_loop_runner import PY, README_GOOD, README_MISS, SUB_GOOD, Toy, _future, runner  # noqa: F401


def test_draws_and_think_switches_parse_and_round_trip():
    s = jl.parse_switches({"draws_by_category": {"maintenance": 3, "tests": 5, "improvement": 5},
                           "think_for": ["improvement"]})
    assert s.draws_by_category == (("improvement", 5), ("maintenance", 3), ("tests", 5))
    assert s.think_for == ("improvement",)
    assert jl.parse_switches(jl.switches_dict(s)) == s
    assert jl.switches_dict(jl.LOOP1_SWITCHES)["draws_by_category"] is None
    assert jl.parse_switches(jl.switches_dict(jl.LOOP1_SWITCHES)) == jl.LOOP1_SWITCHES
    for bad in ({"draws_by_category": {"docs": 3}}, {"draws_by_category": {"tests": 0}},
                {"draws_by_category": {"tests": 11}}, {"draws_by_category": {"tests": True}},
                {"draws_by_category": [3]}):
        with pytest.raises(jl.SwitchError, match="draws_by_category"):
            jl.parse_switches(bad)
    for bad in ({"think_for": "tests"}, {"think_for": ["docs"]}, {"think_for": ["tests", "tests"]}):
        with pytest.raises(jl.SwitchError, match="think_for"):
            jl.parse_switches(bad)


def test_k_and_think_per_task():
    s = jl.parse_switches({"draws_by_category": {"tests": 5}, "think_for": ["improvement"]})
    maint = jl.parse_task(fk.task("m1"))
    tests = jl.parse_task(fk.task("t1", category="tests", allowed_files=["tests/test_x.py"],
                                  mutation={"path": "x.py", "search": "a", "replace": "b"}))
    improve = jl.parse_task(fk.task("i1", category="improvement"))
    assert [jl.draws_for(t, s, 3) for t in (maint, tests, improve)] == [3, 5, 3]
    assert [jl.draws_for(t, jl.LOOP1_SWITCHES, 3) for t in (maint, tests, improve)] == [3, 3, 3]
    assert [jl.think_for(t, s, False) for t in (maint, tests, improve)] == [False, False, True]
    assert jl.think_for(improve, jl.LOOP1_SWITCHES, None) is None
    # candidates past the third take the last temperature; seeds stay distinct
    params = [jl.draw_params(1, i) for i in range(5)]
    assert [p["temperature"] for p in params] == [0.2, 0.7, 0.7, 0.7, 0.7]
    assert len({p["seed"] for p in params}) == 5


def test_runner_draws_per_category_and_thinks_for_one(tmp_path, runner, monkeypatch, capsys):  # noqa: F811
    toy = Toy(tmp_path, runner, ["readme", "subtest"], monkeypatch)
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"draws_by_category": {"maintenance": 2, "tests": 1}, "think_for": ["tests"]}))
    assert toy.freeze("--switches", str(switches)) == 0
    assert toy.cli("selfcheck", *PY) == 0
    capsys.readouterr()
    assert toy.cli("attempt", "--attempt", "1", "--hard-stop", _future(), "--dry-run", *PY) == 0
    out = capsys.readouterr().out
    assert "3 model call(s) to make (3 per task except by category, maintenance: 2, tests: 1" in out
    assert "readme [main] " in out and "draws [0, 1]" in out and "draws [0] " in out
    assert toy.attempt(1, [README_MISS, README_GOOD, SUB_GOOD]) == 0
    assert [toy.draw("readme", 1, i)["passed"] for i in range(2)] == [False, True]
    assert not (toy.run_dir / "draws" / "readme" / "a1-c2.json").exists()
    assert toy.draw("subtest", 1, 0)["passed"] and not (toy.run_dir / "draws" / "subtest" / "a1-c1.json").exists()
    assert toy.draw("readme", 1, 0)["think"] is False and toy.draw("subtest", 1, 0)["think"] is True
    sel = json.loads((toy.run_dir / "selection" / "a1" / "readme.json").read_text())
    assert sel["selected"] == 1
    cfg = json.loads((toy.run_dir / "run_config.json").read_text())
    assert cfg["k"] == 3 and cfg["switches"]["draws_by_category"] == {"maintenance": 2, "tests": 1}


def test_without_think_for_a_draw_records_no_think_field(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = Toy(tmp_path, runner, ["readme"], monkeypatch)
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"draws_by_category": {"maintenance": 1}}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
    assert toy.attempt(1, [README_GOOD]) == 0
    assert "think" not in toy.draw("readme", 1, 0)


def test_the_supervisor_reads_k_per_task_from_the_lock(tmp_path):
    rows = [fk.task("m1"), fk.task("t1", category="tests", allowed_files=["tests/test_x.py"],
                                   mutation={"path": "x.py", "search": "a", "replace": "b"})]
    run = fk.make_run(tmp_path, rows)
    lock = json.loads((run / "tasks.lock.json").read_text())
    lock["switches"] = jl.switches_dict(jl.parse_switches({"draws_by_category": {"tests": 5, "maintenance": 1}}))
    (run / "tasks.lock.json").write_text(json.dumps(lock))
    view = sup.RunView(run)
    assert [view.k_for(t) for t in view.tasks] == [1, 5] and not view.problems
    fk.write(run / "selfcheck.json", {"tasks_sha256": lock["tasks_sha256"],
                                      "results": {t.id: {"ok": True, "problems": []} for t in view.tasks}})
    fk.write(run / "draws" / "m1" / "a1-c0.json", {"task_id": "m1", "attempt": 1, "candidate": 0, "gated": True})
    p = sup.plan(sup.RunView(run), sup.Config(), adopted_at=fk.T0, acks={}, now=fk.T0)
    assert p.steps[0].key == "attempt-1-main" and p.steps[0].gpu  # t1 still owes 5 draws
    for i in range(5):
        fk.write(run / "draws" / "t1" / f"a1-c{i}.json", {"task_id": "t1", "attempt": 1, "candidate": i, "gated": True})
    p = sup.plan(sup.RunView(run), sup.Config(), adopted_at=fk.T0, acks={}, now=fk.T0)
    assert p.steps[0].key == "attempt-1-main" and not p.steps[0].gpu  # every draw is there: gates only, on CPU
    lock["switches"] = {"draws_by_category": {"tests": 99}}
    (run / "tasks.lock.json").write_text(json.dumps(lock))
    bad = sup.RunView(run)
    assert any("draws_by_category" in x for x in bad.problems) and bad.k_for(bad.tasks[1]) == 3

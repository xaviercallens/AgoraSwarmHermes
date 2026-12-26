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


# ------------------------------------------------------------------ (b) kill criterion 4

MERGE, PARENT, T_NOW = "d" * 40, "e" * 40, fk.T0


def check(name, conclusion, cid, *, run=100, status="completed", actions=True):
    url = f"https://github.com/own/proj/actions/runs/{run}/job/{cid}" if actions else "https://ci.example.org/x"
    return {"name": name, "status": status, "conclusion": conclusion, "id": cid, "details_url": url,
            "output": {"annotations_count": 0}}


def as_items(raw):
    return [{"__typename": "CheckRun", "name": c["name"], "status": c["status"].upper(),
             "conclusion": str(c["conclusion"] or "").upper(), "id": c["id"], "detailsUrl": c["details_url"]} for c in raw]


def test_b_preexisting_only_counts_a_failed_parent():
    after = {"total": 2, "success": ["lint"], "skipped": [], "pending": [], "failed": ["ci", "soak"], "infra": []}
    out = jl.kill4_split_preexisting(after, {"failed": ["soak"], "pending": ["ci"]}, PARENT)
    assert (out["failed"], out["preexisting"], out["first_parent"]) == (["ci"], ["soak"], {"sha": PARENT, "failed": ["soak"]})
    assert after["failed"] == ["ci", "soak"]  # the input is not changed
    for parent in (None, {"error": "HTTP 502", "failed": ["ci"]}):
        unread = jl.kill4_split_preexisting(after, parent, "")
        assert unread["failed"] == ["ci", "soak"] and unread["preexisting"] == [] and "error" in unread["first_parent"]


def test_b_rerun_plan_states():
    fail = as_items([check("ci", "failure", 11), check("lint", "success", 12)])
    after = jl.ci_summary(fail)
    first = jl.kill4_rerun_plan(fail, after, None, merge_sha=MERGE, now=T_NOW)
    assert first["action"] == "rerun" and first["runs"] == ["100"] and first["failed_ids"] == {"ci": "11"}
    assert first["after"]["failed"] == [] and first["after"]["pending"] == ["ci"] and first["after"]["rerun_pending"] == ["ci"]
    state = {"merge_commit": MERGE, "result": "rerun_requested", "requested_at": jl.iso_utc(T_NOW), "failed_ids": {"ci": "11"}}
    stale = jl.kill4_rerun_plan(fail, after, state, merge_sha=MERGE, now=T_NOW + jl.dt.timedelta(minutes=5))
    assert stale["action"] == "wait" and stale["after"]["failed"] == []          # the old reading: not the re-run yet
    late = jl.kill4_rerun_plan(fail, after, state, merge_sha=MERGE, now=T_NOW + jl.dt.timedelta(minutes=181))
    assert late["action"] == "stop" and "did not report" in late["why"]
    again = as_items([check("ci", "failure", 21), check("lint", "success", 12)])
    stop = jl.kill4_rerun_plan(again, jl.ci_summary(again), state, merge_sha=MERGE, now=T_NOW)
    assert stop["action"] == "stop" and "failed too" in stop["why"] and stop["after"]["failed"] == ["ci"]
    running = as_items([check("ci", None, 21, status="in_progress"), check("lint", "success", 12)])
    assert jl.kill4_rerun_plan(running, jl.ci_summary(running), state, merge_sha=MERGE, now=T_NOW)["action"] == "wait"  # still running: no pass yet
    passed = as_items([check("ci", "success", 21), check("lint", "success", 12)])
    flaky = jl.kill4_rerun_plan(passed, jl.ci_summary(passed), state, merge_sha=MERGE, now=T_NOW)
    assert flaky["action"] == "none" and flaky["result"] == "flaky"
    assert jl.kill4_rerun_plan(passed, jl.ci_summary(passed), None, merge_sha=MERGE, now=T_NOW) == {
        "action": "none", "why": "", "after": jl.ci_summary(passed), "failed_ids": {}, "runs": []}
    for final in jl.KILL4_FINAL:  # one re-run per merge commit, never a second one
        assert jl.kill4_rerun_plan(again, jl.ci_summary(again), {**state, "result": final}, merge_sha=MERGE,
                                   now=T_NOW)["action"] == "stop"
    bad_time = jl.kill4_rerun_plan(fail, after, {**state, "requested_at": "never"}, merge_sha=MERGE, now=T_NOW)
    assert bad_time["action"] == "stop"


def test_b_rerun_waits_for_running_checks_and_refuses_what_is_not_an_actions_job():
    busy = as_items([check("ci", "failure", 11), check("slow", None, 13, status="in_progress")])
    wait = jl.kill4_rerun_plan(busy, jl.ci_summary(busy), None, merge_sha=MERGE, now=T_NOW)
    assert wait["action"] == "wait" and wait["after"]["rerun_wait"] == ["ci"] and set(wait["after"]["pending"]) == {"ci", "slow"}
    other = as_items([check("ci", "failure", 11, actions=False)])
    assert jl.kill4_rerun_plan(other, jl.ci_summary(other), None, merge_sha=MERGE, now=T_NOW)["action"] == "stop"
    # a state of another merge commit is not this one's
    fail = as_items([check("ci", "failure", 11)])
    old = {"merge_commit": "c" * 40, "result": "flaky", "failed_ids": {"ci": "1"}}
    assert jl.kill4_rerun_plan(fail, jl.ci_summary(fail), old, merge_sha=MERGE, now=T_NOW)["action"] == "rerun"


class Kill4Gh:
    """Fake ``gh`` for collect: one merged PR whose merge commit has the checks ``merge``; its first parent ``parent``."""

    def __init__(self, merge, parent, rerun_rc=0):
        self.merge, self.parent, self.rerun_rc, self.reruns = merge, parent, rerun_rc, []

    def json(self, cmd):
        if cmd[:2] == ["pr", "view"]:
            return {"state": "MERGED", "mergeCommit": {"oid": MERGE}, "statusCheckRollup": [], "headRefOid": "a" * 40}
        path = cmd[1]
        if path == f"repos/own/proj/commits/{MERGE}/check-runs?per_page=100":
            return {"check_runs": self.merge}
        if path == f"repos/own/proj/commits/{PARENT}/check-runs?per_page=100":
            return {"check_runs": self.parent}
        if path == f"repos/own/proj/commits/{MERGE}":
            return {"sha": MERGE, "parents": [{"sha": PARENT}, {"sha": "f" * 40}]}
        raise AssertionError(cmd)

    def run(self, cmd, **kw):
        from types import SimpleNamespace
        assert cmd[:3] == ["gh", "run", "rerun"], cmd
        self.reruns.append(cmd)
        return SimpleNamespace(returncode=self.rerun_rc, stdout="", stderr="HTTP 403" if self.rerun_rc else "")


def kill4_setup(tmp_path, runner, monkeypatch, gh):  # noqa: F811
    run = fk.make_run(tmp_path, [fk.task("m1"), fk.task("a1", set="anchor", cluster="own/proj::anchor")])
    (run / "prs").mkdir()
    (run / "prs" / "m1.json").write_text(json.dumps({"task_id": "m1", "repo": "own/proj", "pr_number": 7, "merged": True,
                                                       "head_sha": "a" * 40, "producer": "direct"}))
    monkeypatch.setattr(runner, "gh_json", gh.json)
    monkeypatch.setattr(runner, "run", gh.run)
    return run, lambda *flags: runner.main(["collect", "--run-dir", str(run), "--cache", str(tmp_path / "cache"), *flags])


def record(run):
    return json.loads((run / "prs" / "m1.json").read_text())


def test_b_collect_without_the_options_stops_as_before(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([check("ci", "failure", 11)], [check("ci", "failure", 9)])
    run, collect = kill4_setup(tmp_path, runner, monkeypatch, gh)
    assert collect() == jl.EXIT_REFUSED
    text = (run / "STOP_MERGING").read_text()
    assert "the merge commit of ['m1'] fails CI on the default branch." in text and "revert PR" in text
    rec = record(run)
    assert rec["base_ci_after_merge"] == jl.ci_summary(as_items(gh.merge))  # key for key: the record of loop 1
    assert "kill4" not in rec and not (run / "kill4.jsonl").exists() and gh.reruns == []


def test_b_collect_records_a_preexisting_failure_and_goes_on(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([check("ci", "failure", 11), check("lint", "success", 12)], [check("ci", "failure", 9)])
    run, collect = kill4_setup(tmp_path, runner, monkeypatch, gh)
    assert collect("--kill4-preexisting") == 0 and not (run / "STOP_MERGING").exists()
    after = record(run)["base_ci_after_merge"]
    assert after["failed"] == [] and after["preexisting"] == ["ci"] and after["first_parent"]["sha"] == PARENT
    rows = [json.loads(x) for x in (run / "kill4.jsonl").read_text().splitlines()]
    assert rows[0]["action"] == "preexisting" and rows[0]["checks"] == ["ci"]
    gh.parent = [check("ci", None, 9, status="in_progress")]  # not failed on the parent: a break, as before
    assert collect("--kill4-preexisting") == jl.EXIT_REFUSED and (run / "STOP_MERGING").exists()


def test_b_collect_reruns_once_then_records_flaky(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([check("ci", "failure", 11), check("lint", "success", 12)], [check("ci", "success", 9)])
    run, collect = kill4_setup(tmp_path, runner, monkeypatch, gh)
    assert collect("--kill4-preexisting", "--kill4-rerun") == 0 and not (run / "STOP_MERGING").exists()
    assert gh.reruns == [["gh", "run", "rerun", "100", "--failed", "-R", "own/proj"]]
    rec = record(run)
    assert rec["kill4"]["result"] == "rerun_requested" and rec["base_ci_after_merge"]["pending"] == ["ci"]
    assert collect("--kill4-rerun") == 0 and len(gh.reruns) == 1  # the same old reading: wait, never a second re-run
    gh.merge = [check("ci", "success", 21), check("lint", "success", 12)]
    assert collect("--kill4-rerun") == 0 and record(run)["kill4"]["result"] == "flaky"
    actions = [json.loads(x)["action"] for x in (run / "kill4.jsonl").read_text().splitlines()]
    assert actions == ["rerun", "flaky"] and not (run / "STOP_MERGING").exists()  # a wait is not logged


def test_b_collect_stops_when_the_rerun_fails_too_or_cannot_be_asked(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([check("ci", "failure", 11)], [])
    run, collect = kill4_setup(tmp_path, runner, monkeypatch, gh)
    assert collect("--kill4-rerun") == 0
    gh.merge = [check("ci", "failure", 21)]
    assert collect("--kill4-rerun") == jl.EXIT_REFUSED and (run / "STOP_MERGING").exists()
    assert record(run)["kill4"]["result"] == "failed_again"
    gh2 = Kill4Gh([check("ci", "failure", 11)], [], rerun_rc=1)
    run2, collect2 = kill4_setup(tmp_path / "two", runner, monkeypatch, gh2)
    assert collect2("--kill4-rerun") == jl.EXIT_REFUSED and record(run2)["kill4"]["result"] == "stopped"
    assert "HTTP 403" in record(run2)["kill4"]["why"]


def test_b_dry_run_asks_for_no_rerun_and_writes_nothing(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([check("ci", "failure", 11)], [])
    run, collect = kill4_setup(tmp_path, runner, monkeypatch, gh)
    assert collect("--kill4-rerun", "--dry-run") == 0 and gh.reruns == [] and not (run / "kill4.jsonl").exists()
    assert "kill4" not in record(run)


def test_b_merge_reviewed_reads_the_default_branch_without_preexisting_failures(runner, monkeypatch):  # noqa: F811
    gh = Kill4Gh([check("ci", "failure", 11)], [check("ci", "failure", 9)])
    monkeypatch.setattr(runner, "gh_json", gh.json)
    base = runner.commit_checks("own/proj", MERGE)
    assert base["failed"] == ["ci"]
    assert runner.without_preexisting("own/proj", MERGE, base)["failed"] == []
    assert runner.without_preexisting("own/proj", MERGE, {"failed": []}) == {"failed": []}
    gh_bad = Kill4Gh([], [])
    gh_bad.json = lambda cmd: {"error": "HTTP 502"}
    monkeypatch.setattr(runner, "gh_json", gh_bad.json)
    assert runner.without_preexisting("own/proj", MERGE, base)["failed"] == ["ci"]


def test_b_supervisor_passes_the_options_only_when_set():
    from agora_control import junior_loop_supervisor as sup
    from pathlib import Path
    collect, merge = sup.Step("collect", "collect"), sup.Step("merge-reviewed", "merge-reviewed", ("--loop", "1"))
    old = sup.Config()
    assert sup.step_argv(Path("/r"), old, collect, None) == ["collect", "--run-dir", "/r"]
    assert sup.step_argv(Path("/r"), old, merge, None) == ["merge-reviewed", "--run-dir", "/r", "--loop", "1"]
    on = sup.parse_config({"kill4_preexisting": True, "kill4_rerun": True})
    assert sup.step_argv(Path("/r"), on, collect, None)[-2:] == ["--kill4-preexisting", "--kill4-rerun"]
    assert sup.step_argv(Path("/r"), on, merge, None)[-1] == "--kill4-preexisting"
    assert "--kill4-rerun" not in sup.step_argv(Path("/r"), on, merge, None)


# ------------------------------------------------------------------ (c) repositories whose loop PRs get no CI

from agora_control.control_center import policy as owner_policy  # noqa: E402
from test_junior_loop import HEAD, merge_inputs  # noqa: E402

POLICY = {"schema": owner_policy.SCHEMA,
          "no_ci_repos": [{"repo": "own/proj", "approved_by": "owner", "approved_at": "2026-12-25T18:00:00+00:00",
                           "note": "the loop's paths run no CI"}],
          "known_failures": [{"repo": "own/qc", "check": "Nightly roadmap PR", "approved_by": "owner",
                              "approved_at": "2026-12-26T17:40:00+00:00"}]}


def no_ci_inputs(**over):
    base = merge_inputs()
    base["pr"] = {**base["pr"], "statusCheckRollup": []}
    base["record"] = {**base["record"], "opened_at": "2026-12-24T10:00:00+00:00"}
    base.update(over)
    return base


def test_c_policy_file_rules(tmp_path):
    p = owner_policy.parse_policy(POLICY)
    assert p.allows_no_ci("own/proj") and not p.allows_no_ci("own/other")
    assert p.is_known_failure("own/qc", "Nightly roadmap PR") and not p.is_known_failure("own/qc", "tests")
    assert owner_policy.load_policy(None) == owner_policy.EMPTY and not owner_policy.EMPTY.allows_no_ci("own/proj")
    f = tmp_path / "policy.json"
    f.write_text(json.dumps(POLICY))
    assert owner_policy.load_policy(f) == p and len(owner_policy.load_policy(str(f)).entries) == 2
    for bad, match in (([], "JSON object"), ({"extra": 1}, "unknown keys"), ({"schema": "x"}, "schema"),
                       ({"no_ci_repos": {}}, "must be a list"), ({"no_ci_repos": ["own/proj"]}, "not an object"),
                       ({"no_ci_repos": [{"repo": "own/proj", "approved_by": "o", "approved_at": "2026-12-25T18:00:00+00:00",
                                          "why": "x"}]}, "unknown keys"),
                       ({"no_ci_repos": [{"repo": "proj", "approved_by": "o", "approved_at": "x"}]}, "owner/name"),
                       ({"no_ci_repos": [{"repo": "own/proj", "approved_at": "2026-12-25T18:00:00+00:00"}]}, "approved_by"),
                       ({"no_ci_repos": [{"repo": "own/proj", "approved_by": "o", "approved_at": "2026-12-25T18:00:00Z"}]},
                        "approved_at"),
                       ({"known_failures": [{"repo": "own/qc", "check": " ", "approved_by": "o",
                                             "approved_at": "2026-12-25T18:00:00+00:00"}]}, "check must be")):
        with pytest.raises(owner_policy.PolicyError, match=match):
            owner_policy.parse_policy(bad)
    with pytest.raises(owner_policy.PolicyError, match="No such file|nope"):
        owner_policy.load_policy(tmp_path / "nope.json")
    f.write_text("{oops")
    with pytest.raises(owner_policy.PolicyError, match="policy.json"):
        owner_policy.load_policy(f)


def test_c_without_the_policy_a_pr_without_checks_waits_as_before():
    d = jl.merge_decision(**no_ci_inputs())
    assert d["merge"] is False and d["reasons"] == ["ci_has_reported_no_check_yet"] and d["ci_basis"] == "ci"


def test_c_with_the_policy_it_merges_on_the_ok_row_after_the_grace():
    d = jl.merge_decision(**no_ci_inputs(no_ci_approved=True))
    assert d["merge"] is True and d["ci_basis"] == "owner_no_ci" and d["head_sha"] == HEAD
    young = no_ci_inputs(no_ci_approved=True)
    young["record"] = {**young["record"], "opened_at": "2026-12-24T11:45:00+00:00"}  # 15 minutes before NOW
    assert jl.merge_decision(**young)["reasons"] == ["no_ci_grace_not_over"]
    unknown = no_ci_inputs(no_ci_approved=True)
    unknown["record"] = {k: v for k, v in unknown["record"].items() if k != "opened_at"}
    assert jl.merge_decision(**unknown)["reasons"] == ["no_ci_grace_not_over"]
    assert jl.merge_decision(**no_ci_inputs(no_ci_approved=True, gates_passed=False))["reasons"] == [
        "no_ci_and_no_passing_sandbox_record"]
    defect = no_ci_inputs(no_ci_approved=True)
    defect["review"] = jl.MergeReview("t1", "defect", HEAD, "2026-12-24T11:00:00+00:00", "claude-code")
    assert jl.merge_decision(**defect)["reasons"] == ["merge_review_not_ok"]
    # a PR with checks keeps every CI rule, listed or not
    pending = no_ci_inputs(no_ci_approved=True)
    pending["pr"] = {**pending["pr"], "statusCheckRollup": [{"__typename": "CheckRun", "name": "ci", "status": "QUEUED"}]}
    assert "ci_pending" in jl.merge_decision(**pending)["reasons"]


def test_c_supervisor_passes_the_policy_only_when_set():
    from pathlib import Path
    from agora_control import junior_loop_supervisor as sup
    merge = sup.Step("merge-reviewed", "merge-reviewed", ("--loop", "1"))
    assert sup.Config().owner_policy_file is None
    assert sup.parse_config({"owner_policy_file": None}).owner_policy_file is None
    cfg = sup.parse_config({"owner_policy_file": "/p/policy.json"})
    assert sup.step_argv(Path("/r"), cfg, merge, None)[-2:] == ["--owner-policy", "/p/policy.json"]
    assert "--owner-policy" not in sup.step_argv(Path("/r"), cfg, sup.Step("collect", "collect"), None)


def test_c_runner_refuses_a_policy_file_it_cannot_read(runner, tmp_path):  # noqa: F811
    run = fk.make_run(tmp_path, [fk.task("m1")])
    rc = runner.main(["merge-reviewed", "--run-dir", str(run), "--cache", str(tmp_path / "cache"), "--loop", "1",
                      "--owner-policy", str(tmp_path / "missing.json")])
    assert rc == jl.EXIT_REFUSED


from test_junior_pr_loop_runner import merge_log, merge_reviews, open_all, toy4  # noqa: E402,F401 - fixture


def test_c_runner_merges_a_listed_repository_without_checks(toy4, tmp_path, capsys):  # noqa: F811
    toy = toy4
    open_all(toy)
    merge_reviews(toy, ["readme"])
    toy.gh.rollup = []  # the repository has workflows, but none ran on this PR
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme") == 0
    assert merge_log(toy)[-1]["reasons"] == ["ci_has_reported_no_check_yet"]  # without the policy: as before
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps(POLICY))
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme", "--owner-policy", str(policy)) == 0
    assert merge_log(toy)[-1]["reasons"] == ["no_ci_grace_not_over"]  # just opened: CI may still register
    rec_f = toy.run_dir / "prs" / "readme.json"
    rec_f.write_text(json.dumps({**json.loads(rec_f.read_text()), "opened_at": "2026-12-01T00:00:00+00:00"}))
    capsys.readouterr()
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme", "--owner-policy", str(policy)) == 0
    row = merge_log(toy)[-1]
    assert row["decision"] == "merged" and row["ci_basis"] == "owner_no_ci"
    assert "the owner policy lists own/proj" in capsys.readouterr().out


# ------------------------------------------------------------------ (e) update-branch planned by the supervisor

from agora_control import junior_loop_supervisor as sup  # noqa: E402
from test_junior_loop_supervisor import reviewed_rig  # noqa: E402


def planned(rig, cfg):
    p = sup.plan(sup.RunView(rig.run), cfg, adopted_at=fk.T0, acks={}, now=rig.clock())
    return {s.command: s for s in p.steps}, p


def test_e_supervisor_plans_update_branch_only_for_listed_strict_repositories(tmp_path):
    rig = reviewed_rig(tmp_path, prs="open")
    for _ in range(3):
        rig.tick()                                      # prs, collect, seal
    fk.add_merge_reviews(rig.run, ["t1"], head="e" * 40, clock=rig.clock)  # ok, for an older head of t1
    before, p_before = planned(rig, rig.cfg)
    assert "update-branch" not in before                # without the setting: the plan of before
    cfg = sup.parse_config({**sup.config_dict(rig.cfg), "strict_update_repos": ["own/proj", "own/other"]})
    after, p_after = planned(rig, cfg)
    step = after["update-branch"]
    assert step.args == ("--loop", "1", "--repos", "own/proj") and step.interval_minutes == cfg.merge_minutes
    assert set(after) - {"update-branch"} == set(before) and p_after.items == p_before.items
    assert [s.command for s in p_after.steps][-2:] == ["update-branch", "collect"]
    (rig.run / "STOP_MERGING").write_text("stop\n")
    assert "update-branch" not in planned(rig, cfg)[0]
    (rig.run / "STOP_MERGING").unlink()
    fk.add_merge_reviews(rig.run, ["t1"], verdict="defect", clock=rig.clock)
    assert "update-branch" not in planned(rig, cfg)[0]  # only an ok merge row is updated
    assert "strict_update_repos" not in sup.config_dict(sup.Config())  # a late key: written only when set
    assert sup.config_dict(cfg)["strict_update_repos"] == ["own/other", "own/proj"]
    with pytest.raises(sup.ConfigError, match="owner/name"):
        sup.parse_config({"strict_update_repos": ["proj"]})


class UpdateGh:
    """Fake ``gh`` for the runner's update-branch: a strict repository with PRs 5 (m1) and 6 (m2)."""

    def __init__(self, same=True):
        self.same, self.calls = same, []

    def __call__(self, cmd, **kw):
        from types import SimpleNamespace
        assert cmd[0] == "gh", cmd
        self.calls.append(cmd)

        def out(obj, rc=0):
            return SimpleNamespace(returncode=rc, stdout=json.dumps(obj), stderr="")
        if cmd[1:3] == ["api", "repos/own/proj"]:
            return out({"default_branch": "main"})
        if cmd[1:3] == ["api", "repos/own/proj/branches/main/protection"]:
            return out({"required_status_checks": {"strict": True, "contexts": ["ci"]}})
        if cmd[1:3] == ["pr", "list"]:
            green = [{"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}]
            return out([{"number": 5, "headRefName": "agora/junior/L1-m1", "headRefOid": "2" * 40,
                         "mergeStateStatus": "CLEAN", "statusCheckRollup": green},
                        {"number": 6, "headRefName": "agora/junior/L1-m2", "headRefOid": "1" * 40,
                         "mergeStateStatus": "BEHIND", "statusCheckRollup": green}])
        if "/compare/" in cmd[2]:
            head = cmd[2].rsplit("...", 1)[1]
            body = "-a\n+b" if self.same or head == "1" * 40 else "-a\n+c"
            return out({"files": [{"filename": "README.md", "status": "modified", "patch": "@@ -1 +1 @@\n" + body}]})
        if cmd[1:3] == ["pr", "update-branch"]:
            return out("")
        raise AssertionError(cmd)


def update_run(tmp_path):
    run = fk.make_run(tmp_path, [fk.task("m1"), fk.task("m2")])
    (run / "prs").mkdir()
    for tid, n in (("m1", 5), ("m2", 6)):
        (run / "prs" / f"{tid}.json").write_text(json.dumps({"task_id": tid, "repo": "own/proj", "pr_number": n}))
    fk.add_merge_reviews(run, ["m1", "m2"], head="1" * 40)
    return run


def test_e_runner_update_branch_carries_over_then_updates_one(runner, tmp_path, monkeypatch):  # noqa: F811
    run = update_run(tmp_path)
    gh = UpdateGh()
    monkeypatch.setattr(runner, "run", gh)
    cli = ["update-branch", "--run-dir", str(run), "--cache", str(tmp_path / "cache"), "--loop", "1",
           "--repos", "own/proj,own/elsewhere"]
    assert runner.main(cli) == 0
    rows = jl.parse_merge_reviews_text((run / "reviews_merge.jsonl").read_text())
    assert rows["m1"].head_sha == "2" * 40 and rows["m1"].reviewer == "update-branch-carry-over"
    assert json.loads((run / "update_branch.jsonl").read_text().splitlines()[-1])["action"] == "carried"
    assert runner.main(cli) == 0  # m1 now waits for its merge; nothing else is done
    assert json.loads((run / "update_branch.jsonl").read_text().splitlines()[-1])["action"] == "wait"
    fk.add_merge_reviews(run, ["m1"], head="1" * 40)  # the change differs from the reviewed one: no carry-over
    gh.same = False
    assert runner.main(cli) == 0
    assert ["gh", "pr", "update-branch", "6", "-R", "own/proj"] in gh.calls
    assert json.loads((run / "update_branch_state.json").read_text())["own/proj"]["pr"] == 6
    calls = len(gh.calls)
    assert runner.main([*cli, "--dry-run"]) == 0 and len(gh.calls) == calls
    (run / "STOP_MERGING").write_text("stop\n")
    assert runner.main(cli) == 0 and len(gh.calls) == calls
    assert runner.main([c for c in cli if c not in ("--loop", "1")]) == jl.EXIT_REFUSED
    runner.PAUSE_FILE.parent.mkdir(parents=True)
    runner.PAUSE_FILE.write_text("")
    assert runner.main(cli) == jl.EXIT_NEVER_STARTED


# ------------------------------------------------------------------ review fixes: config golden, fair ticks, re-run

OLD_CONFIG_SHA = "71051c2511ed7cd26b5bddce36859a19a34a9dacf49f49459c8ea83bb90d7ec6"  # config_dict(Config()) at b39870ea


def test_config_written_at_defaults_is_the_config_of_before():
    import hashlib
    cfg = sup.config_dict(sup.Config())
    assert hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest() == OLD_CONFIG_SHA
    on = sup.config_dict(sup.parse_config({"kill4_rerun": True, "owner_policy_file": "/p"}))
    assert on["kill4_rerun"] is True and on["owner_policy_file"] == "/p" and "kill4_preexisting" not in on
    assert sup.parse_config(on) == sup.parse_config({"kill4_rerun": True, "owner_policy_file": "/p"})


def run_ticks(steps, n=12):
    """Ticks every 5 minutes; each runs the step choose_step picks and records it as the runner would."""
    state = {"retry": {}, "steps": {}}
    ran = []
    for i in range(n):
        now = fk.T0 + jl.dt.timedelta(minutes=5 * i)
        step = sup.choose_step(sup.Plan(steps=list(steps)), state, sup.Config(), now)[0]
        ran.append(step.command if step else None)
        if step:
            state["steps"][step.key] = {"last_at": jl.iso_utc(now)}
    return ran


def test_polling_steps_share_the_ticks_when_update_branch_is_planned():
    merge = sup.Step("merge-reviewed", "merge-reviewed", interval_minutes=10)
    update = sup.Step("update-branch", "update-branch", interval_minutes=10)
    collect = sup.Step("collect", "collect", interval_minutes=10)
    before = run_ticks([merge, collect])                       # without the setting: the order of before
    assert before == ["merge-reviewed", "collect"] * 6
    ran = run_ticks([merge, update, collect])
    assert ran.count("collect") >= 3 and ran.count("update-branch") >= 3 and ran.count("merge-reviewed") >= 3
    gaps = [b - a for a, b in zip([i for i, c in enumerate(ran) if c == "collect"],
                                  [i for i, c in enumerate(ran) if c == "collect"][1:])]
    assert max(gaps) <= 3                                      # collect (kill criterion 4) runs at least every 15 min


def test_b_a_cancelled_rerun_is_no_pass():
    fail = as_items([check("ci", "failure", 11)])
    state = {"merge_commit": MERGE, "result": "rerun_requested", "requested_at": jl.iso_utc(T_NOW), "failed_ids": {"ci": "11"}}
    cancelled = as_items([check("ci", "cancelled", 21)])
    plan = jl.kill4_rerun_plan(cancelled, jl.ci_summary(cancelled), state, merge_sha=MERGE, now=T_NOW)
    assert plan["action"] == "wait" and "result" not in plan and plan["after"]["pending"] == ["ci"]
    gone = jl.kill4_rerun_plan([], jl.ci_summary([]), state, merge_sha=MERGE, now=T_NOW)
    assert gone["action"] == "wait" and gone["after"]["rerun_pending"] == ["ci"]
    late = jl.kill4_rerun_plan(cancelled, jl.ci_summary(cancelled), state, merge_sha=MERGE,
                               now=T_NOW + jl.dt.timedelta(minutes=181))
    assert late["action"] == "stop" and late["after"]["failed"] == ["ci"]
    assert jl.kill4_rerun_plan(fail, jl.ci_summary(fail), None, merge_sha=MERGE, now=T_NOW)["action"] == "rerun"


def test_b_collect_stops_when_a_rerun_never_passes(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([check("ci", "failure", 11)], [])
    run, collect = kill4_setup(tmp_path, runner, monkeypatch, gh)
    assert collect("--kill4-rerun") == 0
    gh.merge = [check("ci", "cancelled", 21)]
    assert collect("--kill4-rerun") == 0 and record(run)["kill4"]["result"] == "rerun_requested"
    rec = record(run)
    rec["kill4"]["requested_at"] = "2026-12-01T00:00:00+00:00"
    (run / "prs" / "m1.json").write_text(json.dumps(rec))
    assert collect("--kill4-rerun") == jl.EXIT_REFUSED and (run / "STOP_MERGING").exists()
    assert record(run)["kill4"]["result"] == "failed_again"

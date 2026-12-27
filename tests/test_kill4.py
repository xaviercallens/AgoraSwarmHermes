"""Kill criterion 4 after a loop merge, with the v1.0.0 options ``--kill4-preexisting`` and ``--kill4-rerun``.

Checks are matched by identity, never by name alone (review of PR #56, B2): on one commit (app, Actions run id,
check name); across commits (app, workflow file, check name).  The 180-minute clock starts at the first failed
reading (B1).  The scenarios of the review's probes p2 and p4 are kept here as regression tests.
"""

from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import junior_loop_fakes as fk
from agora_control import junior_loop as jl
from test_junior_pr_loop_runner import runner  # noqa: F401 - fixture

M, P, T0 = "a" * 40, "e" * 40, dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc)
MIN = dt.timedelta(minutes=1)


def cr(name, status, concl, cid, run, *, workflow=None, app="github-actions"):
    item = {"__typename": "CheckRun", "name": name, "status": status, "conclusion": concl, "id": cid, "app": app,
            "detailsUrl": f"https://github.com/o/r/actions/runs/{run}/job/{cid}"}
    if workflow:
        item["workflow"] = workflow
    return item


def plan(checks, state=None, minutes=0, pre=()):
    return jl.kill4_rerun_plan(checks, state, merge_sha=M, now=T0 + minutes * MIN, preexisting=pre)


def asked(p, minutes=0):
    """The state after the runner asked for the re-run of plan ``p``."""
    return {**p["state"], "result": "rerun_requested", "requested_at": jl.iso_utc(T0 + minutes * MIN)}


# ------------------------------------------------------------------ identities

def test_check_identity_is_never_the_name_alone():
    a, b = cr("test", "COMPLETED", "FAILURE", 1, 100), cr("test", "COMPLETED", "SUCCESS", 2, 200)
    assert jl.check_key(a) != jl.check_key(b) and jl.check_key(a) == "github-actions|run:100|test"
    rerun = cr("test", "COMPLETED", "SUCCESS", 3, 100)
    assert jl.check_key(rerun) == jl.check_key(a)  # a re-run keeps the run id and the name
    assert jl.latest_checks([a, rerun])[jl.check_key(a)]["id"] == 3
    ext = {"name": "ci/ext", "state": "FAILURE", "app": "ext-app"}
    assert jl.check_key(ext) == jl.check_workflow_key(ext) == "ext-app|ci/ext"
    assert jl.check_workflow_key(a) is None  # an Actions check whose workflow is unknown is never matched
    assert jl.check_workflow_key(cr("test", "COMPLETED", "FAILURE", 1, 100, workflow="ci.yml")) == "github-actions|wf:ci.yml|test"


# ------------------------------------------------------------------ pre-existing (probe p2 (b))

def test_preexisting_needs_the_same_workflow_and_job_to_fail_on_the_parent():
    parent = [cr("test", "COMPLETED", "FAILURE", 10, 200, workflow="a.yml"),
              cr("test", "COMPLETED", "SUCCESS", 11, 201, workflow="b.yml")]
    merge = [cr("test", "COMPLETED", "SUCCESS", 20, 300, workflow="a.yml"),
             cr("test", "COMPLETED", "FAILURE", 21, 301, workflow="b.yml")]
    pre, seen = jl.kill4_split_preexisting(merge, parent, P)
    assert pre == [] and seen == {"sha": P, "failed": ["github-actions|wf:a.yml|test"]}  # b.yml/test passed on the parent
    same = [cr("test", "COMPLETED", "FAILURE", 22, 302, workflow="a.yml")]
    pre, _ = jl.kill4_split_preexisting(same, parent, P)
    assert pre == ["github-actions|run:302|test"]
    after = jl.kill4_summary(same, preexisting=pre)
    assert after["failed"] == [] and after["preexisting"] == ["test"] and after["total"] == 1
    unknown = [cr("test", "COMPLETED", "FAILURE", 23, 303)]  # its workflow could not be read
    assert jl.kill4_split_preexisting(unknown, parent, P)[0] == []
    for unread in ({"error": "HTTP 502"}, None):
        pre, seen = jl.kill4_split_preexisting(same, unread, "")
        assert pre == [] and "error" in seen
    pending_parent = [cr("test", "QUEUED", "", 12, 204, workflow="a.yml")]
    assert jl.kill4_split_preexisting(same, pending_parent, P)[0] == []


# ------------------------------------------------------------------ the 180-minute clock (probe p2 (a), B1)

def test_a_failure_held_for_a_running_run_stops_180_minutes_after_the_first_failed_reading():
    checks = [cr("test", "COMPLETED", "FAILURE", 1, 100), cr("deploy-preview", "QUEUED", "", 2, 100)]
    first = plan(checks)
    assert first["action"] == "wait" and first["after"]["failed"] == [] and first["changed"]
    assert first["state"]["first_failed_at"] == jl.iso_utc(T0)
    state = first["state"]
    later = plan(checks, state, 179)
    assert later["action"] == "wait" and not later["changed"]  # the clock is not restarted
    stop = plan(checks, state, 180)
    assert stop["action"] == "stop" and stop["after"]["failed"] == ["test"] and stop["state"]["result"] == "stopped"
    for hours in (24, 24 * 7):
        assert plan(checks, state, 60 * hours)["action"] == "stop"


def test_a_pending_check_of_another_run_does_not_delay_the_rerun():
    checks = [cr("test", "COMPLETED", "FAILURE", 1, 100), cr("deploy-preview", "QUEUED", "", 2, 101)]
    p = plan(checks)
    assert p["action"] == "rerun" and p["runs"] == ["100"] and p["state"]["failed"] == {"github-actions|run:100|test": "1"}


# ------------------------------------------------------------------ the re-run (probes p2 (c)-(f), p4)

def test_the_rerun_follows_the_same_check_not_a_namesake():
    first = plan([cr("test", "COMPLETED", "FAILURE", 30, 400), cr("test", "COMPLETED", "SUCCESS", 31, 401)])
    assert first["action"] == "rerun" and first["runs"] == ["400"]  # the failed one, never its namesake of run 401
    state = asked(first)
    running = [cr("test", "IN_PROGRESS", "", 32, 400), cr("test", "COMPLETED", "SUCCESS", 31, 401)]
    p = plan(running, state, 5)
    assert p["action"] == "wait" and p["after"]["rerun_pending"] == ["test"] and p["state"]["result"] == "rerun_requested"
    passed = [cr("test", "COMPLETED", "SUCCESS", 33, 400), cr("test", "COMPLETED", "SUCCESS", 31, 401)]
    p = plan(passed, state, 20)
    assert p["action"] == "none" and p["state"]["result"] == "flaky"


def test_a_failed_listed_last_is_still_the_one_re_run_and_a_cancelled_rerun_stops_at_once():
    c1 = [cr("test", "COMPLETED", "SUCCESS", 31, 401), cr("test", "COMPLETED", "FAILURE", 30, 400)]
    first = plan(c1)
    assert first["runs"] == ["400"]
    c2 = [cr("test", "COMPLETED", "SUCCESS", 31, 401), cr("test", "COMPLETED", "CANCELLED", 32, 400)]
    p = plan(c2, asked(first), 20)
    assert p["action"] == "stop" and p["after"]["failed"] == ["test"] and p["state"]["result"] == "failed_again"


def test_any_rerun_that_does_not_complete_success_stops_at_once():
    first = plan([cr("soak", "COMPLETED", "FAILURE", 40, 500)])
    state = asked(first)
    for concl in ("CANCELLED", "SKIPPED", "TIMED_OUT", "FAILURE", "STARTUP_FAILURE", "NEUTRAL"):
        p = plan([cr("soak", "COMPLETED", concl, 41, 500)], state, 10)
        assert p["action"] == "stop" and p["after"]["failed"] == ["soak"], concl
    stale = plan([cr("soak", "COMPLETED", "FAILURE", 40, 500)], state, 10)  # the old reading: no new attempt yet
    assert stale["action"] == "wait"
    assert plan([cr("soak", "COMPLETED", "FAILURE", 40, 500)], state, 180)["action"] == "stop"
    gone = plan([], state, 10)
    assert gone["action"] == "wait" and gone["after"]["pending"] == ["soak"]
    assert plan([], state, 181)["after"]["failed"] == ["soak"]


def test_a_new_failure_after_the_rerun_and_any_failure_after_a_final_result_stop():
    first = plan([cr("a", "COMPLETED", "FAILURE", 1, 100)])
    state = asked(first)
    p = plan([cr("a", "COMPLETED", "SUCCESS", 2, 100), cr("b", "COMPLETED", "FAILURE", 3, 101)], state, 10)
    assert p["action"] == "stop" and p["after"]["failed"] == ["b"]
    flaky = {**state, "result": "flaky"}
    later = [cr("a", "COMPLETED", "SUCCESS", 2, 100), cr("a2", "COMPLETED", "CANCELLED", 4, 100)]
    assert plan(later, flaky, 60)["action"] == "none"  # a stopped check is no failure: the supervisor waits on it
    p = plan([cr("a", "COMPLETED", "FAILURE", 5, 100)], flaky, 60)
    assert p["action"] == "stop" and p["state"]["result"] == "failed_again"
    p = plan([cr("a", "COMPLETED", "FAILURE", 5, 100)], {**state, "result": "stopped"}, 60)
    assert p["action"] == "stop" and not p["changed"]


def test_what_cannot_be_rerun_stops_and_preexisting_failures_are_left_out():
    ext = {"name": "ci/ext", "state": "FAILURE", "app": "ext-app", "id": 9}
    assert plan([ext])["action"] == "stop"
    item = cr("test", "COMPLETED", "FAILURE", 1, 100)
    p = plan([item], pre=[jl.check_key(item)])
    assert p["action"] == "none" and p["after"]["preexisting"] == ["test"] and p["state"] == {}
    old = {"merge_commit": "c" * 40, "result": "flaky"}  # another merge commit's state is not this one's
    assert plan([item], old)["action"] == "rerun"
    bad_clock = {"merge_commit": M, "first_failed_at": "never"}
    assert plan([item], bad_clock)["action"] == "stop"


# ------------------------------------------------------------------ collect end to end

class Kill4Gh:
    """Fake ``gh`` for collect: one merged PR whose merge commit has ``merge`` checks; its first parent ``parent``."""

    def __init__(self, merge, parent, rerun_rc=0, workflows=None):
        self.merge, self.parent, self.rerun_rc, self.reruns = merge, parent, rerun_rc, []
        self.workflows = workflows or {}
        self.calls = []

    def json(self, cmd):
        self.calls.append(cmd)
        if cmd[:2] == ["pr", "view"]:
            return {"state": "MERGED", "mergeCommit": {"oid": M}, "statusCheckRollup": [], "headRefOid": "b" * 40}
        path = cmd[1]
        if path == f"repos/own/proj/commits/{M}/check-runs?per_page=100":
            return {"check_runs": self.merge}
        if path == f"repos/own/proj/commits/{P}/check-runs?per_page=100":
            return {"check_runs": self.parent}
        if path == f"repos/own/proj/commits/{M}":
            return {"sha": M, "parents": [{"sha": P}, {"sha": "f" * 40}]}
        if path.startswith("repos/own/proj/actions/runs/"):
            run = path.rsplit("/", 1)[1]
            return {"path": self.workflows[run]} if run in self.workflows else {"error": "HTTP 404"}
        raise AssertionError(cmd)

    def run(self, cmd, **kw):
        assert cmd[:3] == ["gh", "run", "rerun"], cmd
        self.reruns.append(cmd)
        return SimpleNamespace(returncode=self.rerun_rc, stdout="", stderr="HTTP 403" if self.rerun_rc else "")


def api(name, conclusion, cid, run=100, status="completed"):
    return {"name": name, "status": status, "conclusion": conclusion, "id": cid, "app": {"slug": "github-actions"},
            "details_url": f"https://github.com/own/proj/actions/runs/{run}/job/{cid}", "output": {"annotations_count": 0}}


def setup(tmp_path, runner, monkeypatch, gh):  # noqa: F811
    run = fk.make_run(tmp_path, [fk.task("m1"), fk.task("a1", set="anchor", cluster="own/proj::anchor")])
    (run / "prs").mkdir()
    (run / "prs" / "m1.json").write_text(json.dumps({"task_id": "m1", "repo": "own/proj", "pr_number": 7, "merged": True,
                                                     "head_sha": "b" * 40, "producer": "direct"}))
    monkeypatch.setattr(runner, "gh_json", gh.json)
    monkeypatch.setattr(runner, "run", gh.run)
    return run, lambda *flags: runner.main(["collect", "--run-dir", str(run), "--cache", str(tmp_path / "cache"), *flags])


def record(run):
    return json.loads((run / "prs" / "m1.json").read_text())


def rows(run):
    f = run / "kill4.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def test_collect_without_the_options_stops_as_before(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([api("ci", "failure", 11)], [api("ci", "failure", 9, run=90)], workflows={"100": "ci.yml", "90": "ci.yml"})
    run, collect = setup(tmp_path, runner, monkeypatch, gh)
    assert collect() == jl.EXIT_REFUSED
    text = (run / "STOP_MERGING").read_text()
    assert "the merge commit of ['m1'] fails CI on the default branch." in text and "revert PR" in text
    rec = record(run)
    expected = jl.ci_summary([{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "FAILURE",
                               "id": 11}])
    assert rec["base_ci_after_merge"] == expected  # key for key: the record of loop 1
    assert "kill4" not in rec and rows(run) == [] and gh.reruns == []
    assert not any("actions/runs" in c[1] for c in gh.calls if c[0] == "api")  # no new API call either


def test_collect_records_a_preexisting_failure_once_and_goes_on(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([api("ci", "failure", 11), api("lint", "success", 12)], [api("ci", "failure", 9, run=90)],
                 workflows={"100": "ci.yml", "90": "ci.yml"})
    run, collect = setup(tmp_path, runner, monkeypatch, gh)
    for _ in range(3):
        assert collect("--kill4-preexisting") == 0 and not (run / "STOP_MERGING").exists()
    after = record(run)["base_ci_after_merge"]
    assert after["failed"] == [] and after["preexisting"] == ["ci"]
    assert [r["action"] for r in rows(run)] == ["preexisting"]  # once, not at every collect (N3)
    gh.workflows["90"] = "other.yml"  # the parent's failure was another workflow's job of the same name
    assert collect("--kill4-preexisting") == jl.EXIT_REFUSED and (run / "STOP_MERGING").exists()


def test_collect_reruns_once_then_records_flaky(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([api("ci", "failure", 11), api("lint", "success", 12, run=101)], [api("ci", "success", 9, run=90)],
                 workflows={"100": "ci.yml", "90": "ci.yml"})
    run, collect = setup(tmp_path, runner, monkeypatch, gh)
    assert collect("--kill4-preexisting", "--kill4-rerun") == 0 and not (run / "STOP_MERGING").exists()
    assert gh.reruns == [["gh", "run", "rerun", "100", "--failed", "-R", "own/proj"]]
    rec = record(run)
    assert rec["kill4"]["result"] == "rerun_requested" and rec["base_ci_after_merge"]["pending"] == ["ci"]
    assert collect("--kill4-rerun") == 0 and len(gh.reruns) == 1  # the same old reading: wait, never a second re-run
    gh.merge = [api("ci", "success", 21), api("lint", "success", 12, run=101)]
    assert collect("--kill4-rerun") == 0 and record(run)["kill4"]["result"] == "flaky"
    assert collect("--kill4-rerun") == 0
    assert [r["action"] for r in rows(run)] == ["rerun", "flaky"] and not (run / "STOP_MERGING").exists()


def test_collect_stops_when_the_rerun_does_not_pass_or_cannot_be_asked(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([api("ci", "failure", 11)], [])
    run, collect = setup(tmp_path, runner, monkeypatch, gh)
    assert collect("--kill4-rerun") == 0
    gh.merge = [api("ci", "cancelled", 21)]
    assert collect("--kill4-rerun") == jl.EXIT_REFUSED and (run / "STOP_MERGING").exists()
    assert record(run)["kill4"]["result"] == "failed_again"
    gh2 = Kill4Gh([api("ci", "failure", 11)], [], rerun_rc=1)
    run2, collect2 = setup(tmp_path / "two", runner, monkeypatch, gh2)
    assert collect2("--kill4-rerun") == jl.EXIT_REFUSED and record(run2)["kill4"]["result"] == "stopped"
    assert "HTTP 403" in record(run2)["kill4"]["why"]


def test_collect_holds_a_failure_while_its_run_runs_then_stops_at_180_minutes(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([api("ci", "failure", 11), api("deploy", None, 12, status="queued")], [])
    run, collect = setup(tmp_path, runner, monkeypatch, gh)
    assert collect("--kill4-rerun") == 0 and gh.reruns == []
    rec = record(run)
    assert rec["kill4"]["first_failed_at"] and rec["base_ci_after_merge"]["rerun_pending"] == ["ci"]
    rec["kill4"]["first_failed_at"] = "2026-12-01T00:00:00+00:00"
    (run / "prs" / "m1.json").write_text(json.dumps(rec))
    assert collect("--kill4-rerun") == jl.EXIT_REFUSED and record(run)["kill4"]["result"] == "stopped"


def test_dry_run_asks_for_no_rerun_and_writes_nothing(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([api("ci", "failure", 11)], [])
    run, collect = setup(tmp_path, runner, monkeypatch, gh)
    assert collect("--kill4-rerun", "--dry-run") == 0 and gh.reruns == [] and rows(run) == []
    assert "kill4" not in record(run)


def test_merge_reviewed_judges_preexisting_only_on_this_runs_merge_commit(runner, tmp_path, monkeypatch):  # noqa: F811
    gh = Kill4Gh([api("ci", "failure", 11)], [api("ci", "failure", 9, run=90)], workflows={"100": "ci.yml", "90": "ci.yml"})
    base_json = gh.json

    def json_with_head(cmd):
        if cmd[:2] == ["api", "repos/own/proj/commits/main"]:
            return {"sha": M, "parents": [{"sha": P}]}
        return base_json(cmd)
    monkeypatch.setattr(runner, "gh_json", json_with_head)
    loop = SimpleNamespace()
    own = runner.own_merge_ci(loop, "own/proj", "main", {M: "m1"})
    assert own["failed"] == [] and own["preexisting"] == ["ci"] and own["head_sha"] == M
    other = runner.own_merge_ci(loop, "own/proj", "main", {})  # another run's (or a person's) head: blocks
    assert other["failed"] == ["ci"] and "preexisting" not in other
    heads = [c for c in gh.calls if c[:2] == ["api", f"repos/own/proj/commits/{M}/check-runs?per_page=100"]]
    assert len(heads) == 2  # the head's checks read by its commit id, resolved once per call
    monkeypatch.setattr(runner, "gh_json", lambda cmd: {"error": "HTTP 502"})
    assert "error" in runner.own_merge_ci(loop, "own/proj", "main", {M: "m1"})

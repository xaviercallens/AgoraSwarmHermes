"""Loop supervisor of the guided junior PR loop: the state machine, with a fake runner.

What is checked: one mechanical step per tick; truth read from the runner's files, so a tick after a
crash or a restart repeats nothing and opens no PR twice; every exit code of the runner; the waits for
the frontier; pause, deadline, GPU window; the kill criteria; the chained event log; AMCP events that
never block the loop.  Fakes only (``junior_loop_fakes``): no git, no GPU, no network, no subprocess.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from agora_control import junior_loop as jl
from agora_control import junior_loop_supervisor as sup
from junior_loop_fakes import (FAILED, GREEN, HEAD, INFRA, PENDING, T0, Clock, Rig, add_merge_reviews, add_reviews, defect,
                               make_run, ok, task, toy_rows, write)

ROOT = Path(__file__).resolve().parents[1]


def tree(path: Path) -> dict[str, bytes]:
    return {str(p.relative_to(path)): p.read_bytes() for p in sorted(path.rglob("*")) if p.is_file()}


# ------------------------------------------------------------------ configuration and small helpers

def test_configuration_defaults_are_the_cautious_ones_and_typos_are_refused(tmp_path):
    cfg = sup.parse_config({})
    assert cfg.prs == "ask" and cfg.accept_remote_after_hours is None and cfg.remote_reviews is False
    assert cfg.pilot_gate and cfg.anchor_reference == "require" and cfg.gpu_window_utc is None and cfg.deadline is None
    assert not cfg.include_dryrun and not cfg.include_frontier_patches and not cfg.allow_harness_change
    full = sup.parse_config({"prs": "open", "deadline": "2026-12-28T20:00:00+00:00", "gpu_window_utc": "20:00-04:30",
                             "draft": True, "accept_remote_after_hours": 6, "max_attempt_minutes": 90.0,
                             "runner_args": {"common": ["--cache", "c"]}, "remote_senders": ["agy-*", "claude-code-*", "x1"],
                             "frontier_senders": ["agy-*"], "private_names_file": None, "status_publish_hours": 0})
    assert full.accept_remote_after_hours == 6.0 and full.max_attempt_minutes == 90 and full.draft is True
    assert full.runner_args == {"common": ("--cache", "c")} and full.status_publish_hours == 0.0
    assert sup.parse_config(sup.config_dict(full)) == full          # what is written reads back the same
    for bad, match in (([], "must be a JSON object"), ({"prz": "open"}, "unknown configuration keys"),
                       ({"prs": "yes"}, "ask, open or skip"), ({"prs": 1}, "must be a string"),
                       ({"pilot_gate": "no"}, "true or false"), ({"draft": 1}, "true or false"),
                       ({"max_merges": -1}, "zero or more"), ({"max_merges": True}, "must be a number"),
                       ({"anchor_reference": "maybe"}, "require or skip"), ({"deadline": "2026-12-28T20:00:00Z"}, "never 'Z'"),
                       ({"gpu_window_utc": "8pm-4am"}, "HH:MM-HH:MM"), ({"runner_args": {"gpu": []}}, "runner_args must map"),
                       ({"runner_args": {"common": [1]}}, "runner_args must map"), ({"remote_senders": "agy-*"}, "list of sender"),
                       ({"remote_senders": ["bad name"]}, "list of sender"),
                       ({"frontier_senders": ["codex-*"]}, "part of remote_senders"),
                       ({"min_attempt_minutes": 2}, "at least 6"), ({"amcp_sender": "agy-*"}, "plain sender name")):
        with pytest.raises(sup.ConfigError, match=match):
            sup.parse_config(bad)
    assert sup.load_config(tmp_path) == sup.Config()
    (tmp_path / sup.CONFIG_FILE).write_text("{not json")
    with pytest.raises(sup.ConfigError, match=sup.CONFIG_FILE):
        sup.load_config(tmp_path)
    (tmp_path / sup.CONFIG_FILE).write_text(json.dumps({"prs": "skip"}))
    assert sup.load_config(tmp_path).prs == "skip"


def test_gpu_window_backoff_and_times():
    def at(h, m=0):
        return dt.datetime(2026, 12, 26, h, m, tzinfo=dt.timezone.utc)

    assert sup.in_window(None, at(3)) == (True, None)
    assert sup.in_window("08:00-12:00", at(9)) == (True, at(12)) and sup.in_window("08:00-12:00", at(12)) == (False, None)
    assert sup.in_window("08:00-12:00", at(7, 59)) == (False, None)
    # a window over midnight: the evening part ends tomorrow, the morning part today
    assert sup.in_window("20:00-04:30", at(21)) == (True, at(4, 30) + dt.timedelta(days=1))
    assert sup.in_window("20:00-04:30", at(2)) == (True, at(4, 30)) and sup.in_window("20:00-04:30", at(12)) == (False, None)
    with pytest.raises(sup.ConfigError):
        sup.in_window("soon", at(1))
    cfg = sup.Config()
    assert [sup.backoff_minutes(n, cfg) for n in (1, 2, 3, 4, 5, 9, 99)] == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0]
    assert sup.parse_time("2026-12-26T08:00:00+00:00") == T0 and sup.parse_time("2026-12-26T08:00:00Z") is None
    assert sup.parse_time(None) is None and sup.minutes_since(None, T0) is None
    assert sup.minutes_since("2026-12-26T07:30:00+00:00", T0) == 30.0
    stop, why = sup.attempt_hard_stop(sup.parse_config({"gpu_window_utc": "08:00-09:00"}), at(8, 10), gpu=True)
    assert stop == at(9) and why == ""                                    # the window ends before the 4 hours
    assert sup.attempt_hard_stop(sup.parse_config({"gpu_window_utc": "08:00-09:00"}), at(8, 50), gpu=True) == (
        None, "less than 20 minutes before the end of the GPU window or the deadline")
    assert sup.attempt_hard_stop(sup.parse_config({"gpu_window_utc": "08:00-09:00"}), at(10), gpu=True)[1] == \
        "outside the GPU window 08:00-09:00 UTC"
    # an attempt whose draws are all there only runs gates on CPU: the window does not hold it
    assert sup.attempt_hard_stop(sup.parse_config({"gpu_window_utc": "08:00-09:00"}), at(10), gpu=False)[0] == at(14)
    cfg = sup.parse_config({"deadline": "2026-12-26T09:00:00+00:00"})
    assert sup.attempt_hard_stop(cfg, at(8), gpu=True)[0] == at(9)


def test_launcher_harness_fingerprint_is_the_one_freeze_records():
    launcher = ROOT / "scripts" / "run_junior_pr_loop.sh"
    files = [ROOT / rel for rel in sup.HARNESS_RELATIVE]
    assert sup.launcher_harness_fingerprint(str(launcher)) == jl.harness_fingerprint(files)
    assert sup.launcher_harness_fingerprint("") is None
    assert sup.launcher_harness_fingerprint("/nowhere/scripts/run_junior_pr_loop.sh") is None  # a test double


# ------------------------------------------------------------------ the whole loop, one step per tick

def test_a_loop_runs_one_step_per_tick_and_waits_where_a_frontier_agent_is_needed(tmp_path):
    rig = Rig(tmp_path)
    r = rig.tick()
    assert r["ran"]["step"] == "selfcheck" and r["state"] == sup.READY and rig.steps() == ["selfcheck"]
    r = rig.tick()
    assert r["ran"]["step"] == "attempt-1-pilot" and r["state"] == sup.WAITING_FRONTIER
    argv = rig.runner.calls[-1]
    assert argv[:7] == ["attempt", "--run-dir", str(rig.run), "--attempt", "1", "--only", "pilot"]
    assert argv[argv.index("--hard-stop") + 1] == jl.iso_utc(T0 + dt.timedelta(minutes=10 + 240))  # 4 hours from its start
    # it waits: a review is the frontier's, the supervisor never writes one
    for _ in range(3):
        r = rig.tick()
        assert r["ran"] is None and r["state"] == sup.WAITING_FRONTIER and r["phase"] == "pilot: review of attempt 1"
    assert r["waiting_for"] == [{"kind": "review", "who": "frontier", "attempt": 1, "set": "pilot", "n": 2,
                                 "task_ids": ["p1", "p2"], "text": r["waiting_for"][0]["text"]}]
    assert "reviews_attempt1.jsonl" in r["waiting_for"][0]["text"] and not (rig.run / "reviews_attempt1.jsonl").exists()
    # one review is not enough: attempt 2 of a set needs every review of the set
    add_reviews(rig.run, 1, [ok("p1")])
    assert rig.tick()["waiting_for"][0]["task_ids"] == ["p2"]
    add_reviews(rig.run, 1, [defect("p2")])
    r = rig.tick()
    assert r["ran"]["step"] == "attempt-2-pilot" and r["state"] == sup.WAITING_FRONTIER and r["phase"] == "pilot: review of attempt 2"
    add_reviews(rig.run, 2, [ok("p2")])
    # the pilot validates the harness only: the other tasks wait for a recorded go
    r = rig.tick()
    assert r["ran"] is None and r["phase"] == "pilot: go / no-go" and r["waiting_for"][0]["kind"] == "pilot_go"
    rig.ack("pilot-go")
    r = rig.tick()
    assert r["ran"]["step"] == "attempt-1-main"
    add_reviews(rig.run, 1, [ok("m1"), defect("m2")])
    assert rig.tick()["ran"]["step"] == "attempt-2-main"
    add_reviews(rig.run, 2, [defect("m2")])          # m2 fails twice
    # the main set is finished: PRs wait for the owner's word, the anchor run for the frontier reference,
    # the seal for the escalation to be closed
    r = rig.tick()
    assert r["ran"] is None and r["state"] == sup.WAITING_FRONTIER
    assert sorted(w["kind"] for w in r["waiting_for"]) == ["anchor_reference", "escalation", "open_prs"]
    assert [w["task_ids"] for w in r["waiting_for"] if w["kind"] == "escalation"] == [["m2"]]
    rig.frontier_reference("a1")
    assert rig.tick()["ran"]["step"] == "attempt-1-anchor"
    add_reviews(rig.run, 1, [ok("a1")])
    rig.ack("escalation-closed")
    r = rig.tick()
    assert r["ran"] is None and [w["kind"] for w in r["waiting_for"]] == ["open_prs"] and r["phase"] == "prs"
    assert rig.runner.opened == []                   # no PR without the owner's word

    names = tmp_path / "private_names.txt"
    names.write_text("Secret-Repo-X\n")
    rig.configure(prs="open", private_names_file=str(names))
    r = rig.tick()
    assert r["ran"]["step"] == "prs" and rig.runner.opened == ["p1", "p2", "m1"]      # never the anchor, never a failure
    assert rig.runner.calls[-1][3:] == ["--open-prs", "--private-names-file", str(names)]
    rig.runner.ci = {"p1": PENDING}
    assert rig.tick()["ran"]["step"] == "collect"
    r = rig.tick()                                    # CI of one PR is pending: nothing to do but poll, every 10 minutes
    assert r["ran"] is None and r["state"] == sup.WAITING_FRONTIER and r["waiting_for"][0]["kind"] == "merge_review"
    assert r["waiting_for"][0]["task_ids"] == ["p2", "m1"] and "never taken from AMCP" in r["waiting_for"][0]["text"]
    rig.runner.ci = {}
    assert rig.tick()["ran"]["step"] == "collect"
    r = rig.tick()
    assert r["ran"]["step"] == "seal" and rig.runner.calls[-1][3:] == ["--export-training"]
    assert r["state"] == sup.WAITING_FRONTIER and r["phase"] == "merge"

    # merging: only on a merge review of the control center, one PR per repository and call
    assert "merge-reviewed" not in rig.steps()
    add_merge_reviews(rig.run, ["p1", "p2"], clock=rig.clock)
    r = rig.tick()
    assert r["ran"]["step"] == "merge-reviewed"
    assert rig.runner.calls[-1][3:] == ["--loop", "1", "--max-merges", "5", "--task-ids", "p1"]
    assert rig.tick()["ran"]["step"] == "collect"     # the default branch after the merge
    seen = []
    for _ in range(12):
        r = rig.tick()
        seen.append(r["ran"]["step"] if r["ran"] else None)
    assert seen.count("merge-reviewed") == 1 and rig.runner.calls[-1][0] in ("collect", "merge-reviewed")
    assert json.loads((rig.run / "prs" / "p2.json").read_text())["merged"] is True
    assert r["state"] == sup.WAITING_FRONTIER and r["waiting_for"][0]["task_ids"] == ["m1"]
    add_merge_reviews(rig.run, ["m1"], verdict="defect", clock=rig.clock)   # a refused PR is left to the owner
    for _ in range(6):
        r = rig.tick()
    assert r["state"] == sup.DONE and r["phase"] == "done" and r["ran"] is None
    assert "PR of m1: merge review 'defect', not merged (left to the owner)" in r["notes"]
    calls = len(rig.runner.calls)
    assert rig.tick()["state"] == sup.DONE and len(rig.runner.calls) == calls     # done: nothing more is launched

    # every step ran once, in order, and each tick launched at most one
    steps = rig.steps()
    assert [s for s in steps if s != "collect" and s != "merge-reviewed"] == [
        "selfcheck", "attempt-1-pilot", "attempt-2-pilot", "attempt-1-main", "attempt-2-main", "attempt-1-anchor", "prs", "seal"]
    assert steps.count("merge-reviewed") == 2 and rig.runner.opened == ["p1", "p2", "m1"]
    assert len(rig.runner.draws_written) == len(set(rig.runner.draws_written)) == 21   # 5 + 2 second tries, 3 draws each
    log = rig.log()
    assert jl.check_chain(log) and [e["seq"] for e in log] == list(range(1, len(log) + 1))
    assert sum(1 for e in log if e["kind"] == "step_start") == sum(1 for e in log if e["kind"] == "step_end") == calls
    assert [e["name"] for e in log if e["kind"] == "ack"] == ["pilot-go", "escalation-closed"]
    # STATUS.md: one table, from the runner's files; it names the run, never its path
    status = (rig.run / "STATUS.md").read_text()
    assert "# Junior PR loop status: junior_loop_L1 (loop 1, free)" in status and "| state | **DONE**" in status
    assert "| outcomes of the scored tasks | direct 2, corrected 1, frontier 0, failed 1, not finished 0 (of 4) |" in status
    assert "| anchor set | 1 direct of 1 reviewed (1 tasks) |" in status and "| phase | done (sealed) |" in status
    assert "| PRs with CI | opened 3, merged 2, closed 0, open 1 (CI green 1, pending 0, failed 0, ci_infra 0, no CI 0) |" in status
    assert "| agreement control (reported) | selected candidates: AGREED 7, SINGLE 0 |" in status
    assert "| GPU seconds | lease 42.0, model 31.5 |" in status and str(tmp_path) not in status
    assert "| tasks | 5 (4 main of which 2 pilot, 1 anchor, 0 reserve; the pilot counts) |" in status
    # one AMCP event per change of state or phase, none for a tick that changed nothing
    changes = [e for e in log if e["kind"] == "state"]
    assert len(rig.events) == len(changes) and all(e["kind"] == "loop" for e in rig.events)
    last = rig.events[-1]["data"]
    assert last["state"] == "DONE" and last["run"] == "junior_loop_L1" and last["loop"] == 1
    assert last["counts"] == {"tasks": 5, "direct": 2, "corrected": 1, "frontier": 0, "failed": 1, "pending_review": 0}
    assert last["prs"] == {"opened": 3, "merged": 2} and last["at"].endswith("+00:00")
    waiting = next(e["data"] for e in rig.events if e["data"]["phase"] == "pilot: review of attempt 1")
    assert waiting["state"] == "WAITING_FRONTIER" and waiting["waiting_for"] == [
        {"kind": "review", "who": "frontier", "attempt": 1, "set": "pilot", "n": 2}]
    assert all(len(json.dumps(e)) < 4000 and str(tmp_path) not in json.dumps(e) for e in rig.events)


def test_reserve_tasks_run_when_the_pilot_does_not_count(tmp_path):
    rows = [task("p1", pilot=True), task("m1"), task("r1", set="reserve")]
    rig = Rig(tmp_path, rows)
    rig.configure(pilot_gate=False)
    rig.tick(), rig.tick()
    add_reviews(rig.run, 1, [ok("p1")])
    # the harness changed after the pilot: the draws of the other tasks carry another fingerprint
    assert rig.tick()["ran"]["step"] == "attempt-1-main"
    for i in range(3):
        path = rig.run / "draws" / "m1" / f"a1-c{i}.json"
        write(path, {**json.loads(path.read_text()), "harness": "H2"})
    add_reviews(rig.run, 1, [ok("m1")])
    r = rig.tick()
    assert r["ran"]["step"] == "attempt-1-reserve"           # the reserve takes the place of the pilot
    add_reviews(rig.run, 1, [ok("r1")])
    r = rig.tick()
    assert r["waiting_for"][0]["kind"] == "open_prs" and r["waiting_for"][0]["task_ids"] == ["p1", "m1", "r1"]
    assert "the pilot does not count" in (rig.run / "STATUS.md").read_text()
    # with the pilot counting, the reserve is never run
    other = Rig(tmp_path / "b", rows)
    other.configure(pilot_gate=False, prs="skip")
    other.tick(), other.tick()
    add_reviews(other.run, 1, [ok("p1")])
    other.tick()
    add_reviews(other.run, 1, [ok("m1")])
    assert other.tick()["ran"]["step"] == "seal" and "attempt-1-reserve" not in other.steps()


# ------------------------------------------------------------------ exit codes of the runner

def started_rig(tmp_path, **cfg):
    """A run whose selfcheck is done: the next step is attempt 1 of the pilot."""
    rig = Rig(tmp_path)
    if cfg:
        rig.configure(**cfg)
    assert rig.tick()["ran"]["step"] == "selfcheck"
    return rig


def test_exit_3_is_resumed_at_the_next_tick_and_only_what_is_missing_is_done(tmp_path):
    rig = started_rig(tmp_path)
    rig.runner.script = [("partial", 2), ("partial", 3)]
    r = rig.tick()
    assert r["ran"] == {"step": "attempt-1-pilot", "rc": 3, "outcome": "partial", "log": r["ran"]["log"]}
    assert r["state"] == sup.READY and len(rig.runner.draws_written) == 2
    assert rig.tick()["ran"]["outcome"] == "partial" and len(rig.runner.draws_written) == 5
    r = rig.tick()
    assert r["ran"]["outcome"] == "ok" and r["state"] == sup.WAITING_FRONTIER
    assert sorted(rig.runner.draws_written) == sorted(set(rig.runner.draws_written)) and len(rig.runner.draws_written) == 6
    c = rig.state()["steps"]["attempt-1-pilot"]
    assert (c["runs"], c["ok"], c["partials"], c["stalls"]) == (3, 1, 0, 0)
    logs = sorted((rig.run / "supervisor" / "logs").glob("*-attempt-1-pilot.log"))    # one log file per launch
    assert len(logs) == 3 and "stopped early" in logs[0].read_text() and "attempt done" in logs[2].read_text()


def test_exit_3_without_anything_new_is_bounded(tmp_path):
    rig = started_rig(tmp_path, max_stalls=2)
    rig.runner.script = [("partial", 0), ("partial", 0), ("ok",)]
    assert rig.tick()["state"] == sup.READY
    r = rig.tick()
    assert r["state"] == sup.NEEDS_HUMAN and "2 times in a row without writing anything new" in r["reason"]
    calls = len(rig.runner.calls)
    assert rig.tick()["ran"] is None and len(rig.runner.calls) == calls      # no blind retry
    # a step that keeps moving but never ends is bounded too
    slow = started_rig(tmp_path / "b", max_partials=2)
    slow.runner.script = [("partial", 1), ("partial", 1), ("partial", 1)]
    slow.tick(), slow.tick()
    r = slow.tick()
    assert r["state"] == sup.NEEDS_HUMAN and "more than 2 times in a row" in r["reason"]


def test_exit_75_is_tried_again_later_with_a_backoff(tmp_path):
    rig = started_rig(tmp_path)
    busy = ("rc", 75, "generation never started")
    rig.runner.script = [busy, busy, busy]
    write(rig.run / "phases" / "20261226T080000-generate-a1.json", {"never_started": "GPU lease held by 'someone-else'"})
    r = rig.tick()
    assert r["ran"]["outcome"] == "never_started" and r["state"] == sup.WAITING_GPU
    assert "GPU lease held by 'someone-else'" in r["reason"] and "next try at" in r["reason"]
    assert rig.state()["retry"]["attempt-1-pilot"]["count"] == 1
    # the waits double: 5, 10, then 20 minutes. A tick every 5 minutes launches only when the wait is over
    seen = []
    for _ in range(8):
        r = rig.tick()
        seen.append(r["ran"]["outcome"] if r["ran"] else None)
    assert seen == ["never_started", None, "never_started", None, None, None, "ok", None]
    assert r["state"] == sup.WAITING_FRONTIER and rig.state()["steps"]["attempt-1-pilot"]["never_started"] == 0
    assert rig.state()["retry"] == {} and len(rig.runner.draws_written) == 6
    # with a limit, a step that never starts ends in NEEDS_HUMAN
    capped = started_rig(tmp_path / "b", max_never_started=1, backoff_base_minutes=1, backoff_max_minutes=1)
    capped.runner.script = [busy, busy]
    capped.tick()
    r = capped.tick()
    assert r["state"] == sup.NEEDS_HUMAN and "never started 2 times in a row" in r["reason"]


def test_exit_4_exit_2_a_crash_and_a_timeout_need_a_human_and_resume_goes_on(tmp_path):
    cases = {"trusted_timeout": (("rc", 4, "STOPPED: 'git fetch ...' did not end within 900 s"), "exit code 4"),
             "refused": (("rc", 2, "REFUSED: selfcheck missing or failed for: ['p1']"), "refused by the runner (exit code 2): REFUSED"),
             "unexpected": (("crash", 2), "unexpected exit code 1"),
             "supervisor_timeout": (("timeout",), "its outcome is unknown")}
    for n, (outcome, (how, text)) in enumerate(cases.items()):
        rig = started_rig(tmp_path / str(n))
        rig.runner.script = [how]
        r = rig.tick()
        assert r["ran"]["outcome"] == outcome and r["state"] == sup.NEEDS_HUMAN and text in r["reason"], outcome
        flag = rig.state()["needs_human"]
        assert flag["step"] == "attempt-1-pilot" and "pgrep -c git" in flag["check_before_retry"]
        assert "oom|Killed process" in flag["check_before_retry"]
        calls = len(rig.runner.calls)
        for _ in range(3):
            assert rig.tick()["state"] == sup.NEEDS_HUMAN
        assert len(rig.runner.calls) == calls                                # never a blind retry
        status = (rig.run / "STATUS.md").read_text()
        assert "| before any retry | `pgrep -c git" in status and "resume --by NAME --note WHAT_WAS_CHECKED" in status
        assert 'journalctl -k --since "-20 min" \\| grep -i -E "oom\\|Killed process"' in status   # pipes escaped, not lost
        with pytest.raises(sup.ConfigError, match="--by and --note"):
            sup.resume(rig.run, by="xc", note="", now=rig.clock())
        cleared = sup.resume(rig.run, by="xc", note="pgrep -c git: 0; no OOM line in the kernel log", now=rig.clock())
        assert cleared["outcome"] == outcome and sup.resume(rig.run, by="xc", note="again", now=rig.clock()) is None
        r = rig.tick()
        assert r["ran"]["outcome"] == "ok" and r["state"] == sup.WAITING_FRONTIER
        # the crash wrote 2 draws before it died: the resumed step wrote the 4 others, none twice
        assert len(rig.runner.draws_written) == len(set(rig.runner.draws_written)) == 6
    assert sup.resume(tmp_path / "nothing-here", by="xc", note="x", now=T0) is None


def test_a_launcher_that_cannot_be_started_is_said_and_nothing_is_left_in_flight(tmp_path):
    rig = started_rig(tmp_path)

    def missing(argv, log_path, timeout_s, started):
        raise FileNotFoundError(2, "No such file or directory", "/home/someone/checkout/scripts/run_junior_pr_loop.sh")

    fx = rig.fx()
    fx.launch = missing
    rig.clock.forward(minutes=5)
    r = sup.tick(rig.run, rig.cfg, fx)
    assert r["ran"]["outcome"] == "not_launched" and r["ran"]["rc"] is None and r["state"] == sup.NEEDS_HUMAN
    assert "could not be launched (nothing ran): FileNotFoundError" in r["reason"] and "/home/" not in r["reason"]
    assert rig.state()["in_flight"] is None and rig.log()[-2]["kind"] in ("step_end", "state")
    # a dry run of a run whose step is in flight says so (another tick is working, or one died)
    state = rig.state()
    state["needs_human"], state["in_flight"] = None, {"step": "attempt-1-pilot", "seq": 9, "boot_id": "boot-1", "pid": 1,
                                                    "started_at": jl.iso_utc(rig.clock()), "argv": [], "log": "x"}
    write(rig.run / sup.STATE_FILE, state)
    assert rig.tick(dry_run=True)["in_flight"] == "attempt-1-pilot"


def test_exit_2_of_a_busy_cache_and_a_sigterm_are_not_a_reason_to_stop(tmp_path):
    rig = started_rig(tmp_path)
    rig.runner.script = [("rc", 2, "REFUSED: another junior-loop runner is using /cache"), ("rc", 143, "terminated"), ("ok",)]
    r = rig.tick()
    assert r["ran"]["outcome"] == "busy" and r["state"] == sup.WAITING_GPU and "next try at" in r["reason"]
    assert rig.state()["needs_human"] is None and rig.state()["retry"]["attempt-1-pilot"]["why"].startswith("REFUSED: another")
    r = rig.tick()                                    # 5 minutes later, the base wait: tried again
    assert r["ran"]["outcome"] == "signalled" and r["state"] == sup.READY      # the runner was stopped cleanly: resumed
    assert rig.tick()["ran"]["outcome"] == "ok"
    assert [sup.classify(rc, False, "") for rc in (0, 3, 75, 4, 2, 129, 143, -15, 1, 137, -9)] == [
        "ok", "partial", "never_started", "trusted_timeout", "refused", "signalled", "signalled", "signalled",
        "unexpected", "unexpected", "unexpected"]
    assert sup.classify(None, False, "") == sup.classify(0, True, "") == "supervisor_timeout"


# ------------------------------------------------------------------ crash of the supervisor, restart of the VM

def test_a_supervisor_killed_in_the_same_boot_is_not_retried_blindly(tmp_path):
    rig = started_rig(tmp_path)
    rig.runner.script = [("die", 2)]
    with pytest.raises(SystemExit):
        rig.tick()
    flight = rig.state()["in_flight"]                 # written before the launcher was called, with the runner's pid
    assert flight["step"] == "attempt-1-pilot" and flight["pid"] == 4001 and flight["boot_id"] == "boot-1"
    assert rig.state()["state"] == sup.RUNNING and rig.log()[-1]["kind"] == "step_start"
    # the runner is still there (same boot, its pid is alive): the tick does nothing
    rig.alive = True
    r = rig.tick()
    assert r["state"] == sup.RUNNING and r["ran"] is None and len(rig.runner.calls) == 2
    # the runner is gone and nothing was recorded: the outcome is unknown, a human must look
    rig.alive = False
    r = rig.tick()
    assert r["state"] == sup.NEEDS_HUMAN and "ended without a recorded result in the same boot" in r["reason"]
    assert rig.state()["in_flight"] is None and len(rig.runner.calls) == 2
    kinds = [e["kind"] for e in rig.log()]
    assert kinds.count("step_lost") == 1 and kinds.index("step_lost") < len(kinds) - 1 - kinds[::-1].index("state")
    sup.resume(rig.run, by="xc", note="no git process left, no OOM line", now=rig.clock())
    assert rig.tick()["ran"]["outcome"] == "ok" and len(rig.runner.draws_written) == len(set(rig.runner.draws_written)) == 6


def test_after_a_restart_of_the_vm_the_step_is_resumed_from_the_runner_files(tmp_path):
    rig = started_rig(tmp_path)
    rig.runner.script = [("die", 4)]
    with pytest.raises(SystemExit):
        rig.tick()
    # the VM restarts (a preemption): a new boot id, no process survives, the state is read again from disk
    rig.boot = "boot-2"
    r = rig.tick()
    assert r["ran"] == {"step": "attempt-1-pilot", "rc": 0, "outcome": "ok", "log": r["ran"]["log"]}
    assert sorted(rig.runner.draws_written) == sorted(set(rig.runner.draws_written)) and len(rig.runner.draws_written) == 6
    events = [e for e in rig.log() if e["kind"] == "reboot_during_step"]
    assert len(events) == 1 and events[0]["resumed"] is True and events[0]["previous_boot_oom"] is False
    assert rig.state()["steps"]["attempt-1-pilot"]["reboot_resumes"] == 0      # the step ended: the count starts again

    # restarts in a row during the same step are bounded (default: 2 automatic resumes)
    loop = started_rig(tmp_path / "b")
    for n in (2, 3):
        loop.runner.script = [("die", 0)]
        with pytest.raises(SystemExit):
            loop.tick()
        loop.boot = f"boot-{n}"
    loop.runner.script = [("die", 0)]
    with pytest.raises(SystemExit):
        loop.tick()
    loop.boot = "boot-4"
    r = loop.tick()
    assert r["state"] == sup.NEEDS_HUMAN and "restarted 3 times while step attempt-1-pilot ran" in r["reason"]

    # a restart after an out-of-memory kill is not a preemption: no automatic resume
    oom = started_rig(tmp_path / "c")
    oom.runner.script = [("die", 1)]
    with pytest.raises(SystemExit):
        oom.tick()
    oom.boot, oom.oom = "boot-2", True
    r = oom.tick()
    assert r["state"] == sup.NEEDS_HUMAN and "out-of-memory kill" in r["reason"] and len(oom.runner.calls) == 2
    # the kernel log of the boot before could not be read: resumed, within the same bound
    unknown = started_rig(tmp_path / "d")
    unknown.runner.script = [("die", 1)]
    with pytest.raises(SystemExit):
        unknown.tick()
    unknown.boot, unknown.oom = "boot-2", None
    assert unknown.tick()["ran"]["outcome"] == "ok"


def test_a_crash_between_the_log_and_the_state_is_settled_from_the_log(tmp_path):
    rig = started_rig(tmp_path)
    assert rig.tick()["ran"]["outcome"] == "ok"
    # put the state back to "in flight": as if the supervisor died after it logged the end of the step
    state = rig.state()
    end = [e for e in rig.log() if e["kind"] == "step_end"][-1]
    start = [e for e in rig.log() if e["kind"] == "step_start"][-1]
    state["in_flight"] = {"step": "attempt-1-pilot", "argv": start["argv"], "started_at": start["at"], "pid": 4001,
                          "boot_id": "boot-1", "log": "x", "seq": end["flight"]}
    state["steps"]["attempt-1-pilot"] = {"runs": 0, "ok": 0, "partials": 0, "stalls": 0, "never_started": 0,
                                         "reboot_resumes": 0, "last_rc": None, "last_at": None, "last_outcome": None}
    state["events"] = {"seq": start["seq"], "last_sha256": start["row_sha256"]}   # the pointer is behind the log
    write(rig.run / sup.STATE_FILE, state)
    calls = len(rig.runner.calls)
    r = rig.tick()
    assert r["state"] == sup.WAITING_FRONTIER and len(rig.runner.calls) == calls   # nothing is run again
    assert rig.state()["steps"]["attempt-1-pilot"]["ok"] == 1 and rig.state()["in_flight"] is None
    assert jl.check_chain(rig.log())


# ------------------------------------------------------------------ PRs, CI, merges

def reviewed_rig(tmp_path, **cfg):
    """Two tasks, both direct successes: the PR phase is next."""
    rig = Rig(tmp_path, [task("t1"), task("t2", repo="own/other")])
    names = tmp_path / "names.txt"
    names.write_text("Secret-Repo-X\n")
    rig.configure(private_names_file=str(names), **cfg)
    rig.tick(), rig.tick()
    add_reviews(rig.run, 1, [ok("t1"), ok("t2")])
    return rig


def test_prs_are_opened_once_only_on_the_owners_word_and_retried_with_care(tmp_path):
    rig = reviewed_rig(tmp_path)
    r = rig.tick()
    assert r["ran"] is None and r["waiting_for"][0]["kind"] == "open_prs" and r["waiting_for"][0]["who"] == "owner"
    rig.configure(prs="open", private_names_file=None)
    r = rig.tick()
    assert r["ran"] is None and r["waiting_for"][0]["kind"] == "config" and rig.runner.opened == []
    names = tmp_path / "names.txt"
    rig.configure(private_names_file=str(names), draft=True)
    rig.runner.pr_outcome = {"t2": "max_open_reached"}
    r = rig.tick()
    assert r["ran"]["step"] == "prs" and rig.runner.opened == ["t1"] and "--draft" in rig.runner.calls[-1]
    # t2 was not opened (10 open PRs on its repository): tried again, but not at every tick
    seen = [(rig.tick()["ran"] or {}).get("step") for _ in range(7)]
    assert seen.count("prs") == 1 and rig.runner.opened == ["t1", "t2"]
    assert seen.index("prs") >= 5                     # 30 minutes after the first call
    for _ in range(4):
        rig.tick()
    assert rig.steps().count("prs") == 2 and rig.runner.opened == ["t1", "t2"]     # nothing is opened twice
    # an outcome that a retry cannot mend is left to a human, and said
    other = reviewed_rig(tmp_path / "b", prs="open")
    other.runner.pr_outcome = {"t2": "push_refused"}
    other.tick()
    r = other.tick()
    assert "PR of t2 not opened (push_refused): left to a human" in r["notes"] and other.steps().count("prs") == 1
    # prs: skip: no PR, the loop is sealed without
    skip = reviewed_rig(tmp_path / "c", prs="skip")
    assert skip.tick()["ran"]["step"] == "seal" and skip.runner.opened == []
    assert skip.tick()["state"] == sup.DONE


def test_kill_criteria_stop_the_loop_until_the_owner_says_so(tmp_path):
    rig = reviewed_rig(tmp_path, prs="open")
    rig.runner.pr_outcome = {"t2": "integrity_error"}          # the staged diff was not the reviewed diff
    r = rig.tick()
    assert r["ran"]["step"] == "prs" and r["state"] == sup.NEEDS_HUMAN
    assert "kill criterion met (policy_bypasses: ['t2'])" in r["reason"] and "section 9" in r["reason"]
    calls = len(rig.runner.calls)
    assert rig.tick()["state"] == sup.NEEDS_HUMAN and len(rig.runner.calls) == calls   # not even a poll
    assert rig.state()["needs_human"] is None           # read from the files at every tick, not a sticky flag
    with pytest.raises(sup.ConfigError, match="unknown acknowledgement"):
        sup.acknowledge(rig.run, "go-on", by="xc", note="", now=rig.clock())
    with pytest.raises(sup.ConfigError, match="needs --by"):
        sup.acknowledge(rig.run, "kill-override", by=" ", note="", now=rig.clock())
    entry = sup.acknowledge(rig.run, "kill-override", by="owner", note="t2 dropped, go on with t1", now=rig.clock())
    assert entry["covers"]["policy_bypasses"] == ["t2"]
    # a new flag is not covered by the old word: a PR whose CI fails stops the loop again
    rig.runner.ci = {"t1": FAILED}
    r = rig.tick()
    assert r["ran"]["step"] == "collect"
    assert r["state"] == sup.NEEDS_HUMAN and "prs_breaking_checks: ['t1']" in r["reason"]
    assert "t2" not in r["reason"]
    assert "CI green 0, pending 0, failed 1 (t1)" in (rig.run / "STATUS.md").read_text()


def test_false_descriptions_above_20_percent_stop_the_loop(tmp_path):
    rows = [task(f"t{i}") for i in range(10)]
    rig = Rig(tmp_path, rows)
    rig.configure(prs="skip")
    rig.tick(), rig.tick()
    false = {"verdict": "defect", "description_true": False, "candidate": 0, "feedback": "The description is false."}
    add_reviews(rig.run, 1, [{"task_id": f"t{i}", **false} for i in range(3)] + [ok(f"t{i}") for i in range(3, 10)])
    r = rig.tick()
    assert r["state"] == sup.NEEDS_HUMAN and "false descriptions above 20 %" in r["reason"] and r["ran"] is None
    assert sup.kill_covers(sup.RunView(rig.run))["false_description_rate"] is True
    rig.ack("kill-override")
    assert rig.tick()["ran"]["step"] == "attempt-2-main"


def test_merges_need_a_merge_review_and_the_default_branch_is_read_after_each(tmp_path):
    rig = reviewed_rig(tmp_path, prs="open")
    rig.tick()                                         # prs
    rig.tick()                                         # collect: CI green
    assert rig.tick()["ran"]["step"] == "seal"
    for _ in range(4):
        r = rig.tick()
    assert "merge-reviewed" not in rig.steps() and r["waiting_for"][0]["kind"] == "merge_review"
    # a review for another commit than the head of the PR is no review of this PR
    add_merge_reviews(rig.run, ["t1"], head="e" * 40)
    for _ in range(3):
        r = rig.tick()
    assert "merge-reviewed" not in rig.steps() and r["waiting_for"][0]["task_ids"] == ["t1", "t2"]
    add_merge_reviews(rig.run, ["t1", "t2"], clock=rig.clock)
    r = rig.tick()
    assert r["ran"]["step"] == "merge-reviewed" and rig.runner.calls[-1][-1] == "t1,t2"   # one per repository
    # after the merge: the CI of the default branch must be read, and it is pending at first
    rig.runner.base_ci = dict(PENDING)
    assert rig.tick()["ran"]["step"] == "collect"
    r = rig.tick()
    assert r["state"] == sup.WAITING_CI and r["ran"] is None
    rig.runner.base_ci = dict(FAILED)                  # the merged PR breaks the default branch
    r = rig.tick()
    assert r["ran"]["step"] == "collect" and r["ran"]["outcome"] == "refused" and r["state"] == sup.NEEDS_HUMAN
    assert (rig.run / "STOP_MERGING").exists()
    sup.resume(rig.run, by="owner", note="revert PR opened", now=rig.clock())
    r = rig.tick()
    assert r["state"] == sup.NEEDS_HUMAN and "merged_breaking_base: ['t1', 't2']" in r["reason"]


def test_stop_merging_file_blocks_merges_even_after_an_override(tmp_path):
    rig = reviewed_rig(tmp_path, prs="open")
    for _ in range(3):
        rig.tick()
    add_merge_reviews(rig.run, ["t1"], clock=rig.clock)
    (rig.run / "STOP_MERGING").write_text("owner: stop\n")
    for _ in range(4):
        r = rig.tick()
    assert "merge-reviewed" not in rig.steps()
    assert "STOP_MERGING is present: nothing is merged until the owner removes it" in r["notes"]
    (rig.run / "STOP_MERGING").unlink()
    assert "merge-reviewed" in [(rig.tick()["ran"] or {}).get("step") for _ in range(3)]


def test_dry_run_and_frontier_prs_and_a_run_with_merging_off_are_left_to_the_owner(tmp_path):
    rows = [task(f"d{i}", repo="own/proj") for i in range(5)]
    rig = Rig(tmp_path, rows, shape="dryrun", name="junior_loop_L1_dryrun")
    names = tmp_path / "names.txt"
    names.write_text("x\n")
    rig.configure(prs="open", private_names_file=str(names))
    rig.tick()
    r = rig.tick()
    assert r["ran"]["step"] == "attempt-1-dryrun" and rig.runner.calls[-1][5:7] == ["--only", "dryrun"]
    add_reviews(rig.run, 1, [ok(f"d{i}") for i in range(5)])
    assert rig.tick()["ran"]["step"] == "prs" and "--draft" in rig.runner.calls[-1]     # a dry run opens drafts only
    add_merge_reviews(rig.run, [f"d{i}" for i in range(5)])
    rig.tick()
    assert rig.tick()["ran"]["step"] == "seal" and "--export-training" in rig.runner.calls[-1]
    r = rig.tick()
    assert r["state"] == sup.DONE and "merge-reviewed" not in rig.steps()
    assert sum("a dry-run PR is not merged by the supervisor" in n for n in r["notes"]) == 5
    assert "5 (dry run: never counted in a loop)" in (rig.run / "STATUS.md").read_text()
    # the owner may say otherwise
    rig.configure(include_dryrun=True, delete_merged_branch=True, include_frontier_patches=True)
    r = rig.tick()
    assert r["ran"]["step"] == "merge-reviewed"
    assert rig.runner.calls[-1][-3:] == ["--include-dryrun", "--include-frontier-patches", "--delete-merged-branch"]

    # a PR written by the frontier waits for the owner; with merging off, every PR does
    front = reviewed_rig(tmp_path / "b", prs="open")
    front.tick()
    rec = json.loads((front.run / "prs" / "t1.json").read_text())
    write(front.run / "prs" / "t1.json", {**rec, "producer": "frontier"})
    add_merge_reviews(front.run, ["t1", "t2"])
    front.configure(merge_reviewed=False)
    for _ in range(3):
        r = front.tick()
    assert "PR of t1: written by the frontier, it waits for the owner" in r["notes"]
    assert "PR of t2: merging is off for this run (left to the owner)" in r["notes"] and r["state"] == sup.DONE
    assert "merge-reviewed" not in front.steps()


def test_a_pushed_branch_without_pr_a_closed_pr_and_a_receipt_with_a_broken_seal(tmp_path):
    rig = reviewed_rig(tmp_path, prs="open")
    rig.tick()
    rec = json.loads((rig.run / "prs" / "t2.json").read_text())
    # the branch of t2 was pushed but 'gh pr create' failed: the runner creates the PR at a later call, pushing nothing
    write(rig.run / "prs" / "t2.json", {**rec, "pr_url": None, "pr_number": None, "outcome": "pr_create_failed"})
    p = sup.plan(sup.RunView(rig.run), rig.cfg, adopted_at=T0, acks={}, now=rig.clock())
    assert [(s.key, s.interval_minutes) for s in p.steps if s.key == "prs"] == [("prs", 30.0)]
    assert "0 PR(s) to open, 1 to try again" in p.steps[0].why
    # a PR closed by hand is final: nothing is polled or merged for it
    write(rig.run / "prs" / "t2.json", {**rec, "state": "CLOSED", "force_state": "CLOSED"})   # the fake gh keeps saying so
    add_merge_reviews(rig.run, ["t2"])
    for _ in range(3):
        r = rig.tick()
    assert "closed 1, open 1" in (rig.run / "STATUS.md").read_text() and "merge-reviewed" not in rig.steps()
    assert r["waiting_for"][0]["task_ids"] == ["t1"]
    # a receipt whose seal does not verify was edited: a human must look
    receipt = json.loads((rig.run / "receipt_loop1.json").read_text())
    write(rig.run / "receipt_loop1.json", {**receipt, "loop": 2})
    r = rig.tick()
    assert r["state"] == sup.NEEDS_HUMAN and "receipt_loop1.json does not carry a valid seal" in r["reason"]


def test_seal_waits_for_the_first_ci_reading_but_not_for_ever(tmp_path):
    rig = reviewed_rig(tmp_path, prs="open", seal_ci_wait_hours=1)
    rig.tick()
    rig.runner.ci = {"t1": PENDING, "t2": {"total": 0, "success": [], "skipped": [], "pending": [], "failed": []}}
    rig.tick()
    r = rig.tick()
    assert r["ran"] is None and r["state"] == sup.WAITING_CI and r["phase"] == "ci before the seal"
    seen = [(rig.tick()["ran"] or {}).get("step") for _ in range(12)]
    assert "seal" in seen and seen.index("seal") >= 8      # after one hour the loop is sealed with CI still pending
    assert sup.ci_state({"collected_at": "x", "ci": GREEN}, T0) == "green"
    assert sup.ci_state({}, T0) == "unread" and sup.ci_state({"collected_at": "x", "ci": FAILED}, T0) == "failed"
    old = {"collected_at": "x", "ci": {"total": 0}, "opened_at": jl.iso_utc(T0 - dt.timedelta(hours=1))}
    assert sup.ci_state(old, T0) == "none" and sup.ci_state({**old, "opened_at": jl.iso_utc(T0)}, T0) == "pending"


def test_ci_stopped_by_github_infrastructure_waits_suggests_one_rerun_and_stops_nothing(tmp_path):
    """rusty-SUNDIALS #107, 25 Dec 2026: a macOS job never got a runner and ended 'cancelled'.  It is not a failed
    check: no kill criterion, no merge, a suggested re-run that the supervisor never runs."""
    rig = reviewed_rig(tmp_path, prs="open")
    rig.tick()                                         # prs
    rig.runner.ci = {"t1": INFRA}
    rig.runner.reruns = {"t1": ["gh run rerun 51767890786 --failed -R own/proj"]}
    add_merge_reviews(rig.run, ["t1", "t2"], clock=rig.clock)
    seen = [rig.tick() for _ in range(6)]
    assert all(r["state"] != sup.NEEDS_HUMAN for r in seen)
    assert sup.RunView(rig.run).kill_flags()["prs_with_ci_infra"] == ["t1"]
    assert sup.RunView(rig.run).kill_flags()["stop"] is False
    merges = [argv for argv in rig.runner.calls if argv[0] == "merge-reviewed"]
    assert merges and all(argv[-1] == "t2" for argv in merges)          # t1 is never a merge candidate on infra
    note = [n for n in seen[-1]["notes"] if n.startswith("PR of t1: CI stopped by GitHub infrastructure")]
    assert note and "(macos)" in note[0] and "gh run rerun 51767890786 --failed -R own/proj" in note[0]
    assert "suggested, not run" in note[0]
    status = (rig.run / "STATUS.md").read_text()
    assert "ci_infra 1 (t1)" in status and "failed 0" in status
    # the seal waits for an infra check like for a pending one (within seal_ci_wait_hours)
    assert "seal" not in [r["ran"]["step"] for r in seen if r["ran"]] and seen[-1]["phase"] == "ci before the seal"
    # once the re-run passed (read at the next slow poll, every 60 minutes), the loop is sealed and t1 is merged
    rig.runner.ci = {"t1": GREEN}
    steps = [(rig.tick()["ran"] or {}).get("step") for _ in range(16)]
    assert "seal" in steps and "merge-reviewed" in steps
    assert any(argv[0] == "merge-reviewed" and argv[-1] == "t1" for argv in rig.runner.calls)
    # the order of the readings: a failed check is read before an infra one, an infra one before a success
    assert sup.ci_state({"collected_at": "x", "ci": INFRA}, T0) == "infra"
    assert sup.ci_state({"collected_at": "x", "ci": {**INFRA, "failed": ["lint"]}}, T0) == "failed"
    assert sup.ci_state({"collected_at": "x", "ci": {**INFRA, "pending": ["win"]}}, T0) == "pending"
    after = {"pr_number": 1, "merged": True, "merged_at": jl.iso_utc(T0), "collected_at": jl.iso_utc(T0 + dt.timedelta(hours=2)),
             "base_ci_after_merge": INFRA}
    assert sup.pr_phase(after, T0 - dt.timedelta(hours=1)) == "merged_unchecked"   # not settled on an infra reading


def test_infra_on_the_default_branch_after_a_merge_is_waited_for_with_a_suggested_rerun(tmp_path):
    """The merge commit's own CI has a job that no runner took: no STOP_MERGING, no NEEDS_HUMAN, a note with the
    suggested re-run, a slow poll; once the default branch is green, the merge is settled."""
    rig = reviewed_rig(tmp_path, prs="open")
    rig.tick()                                         # prs
    rig.tick()                                         # collect: CI green
    add_merge_reviews(rig.run, ["t1", "t2"], clock=rig.clock)
    rig.runner.base_ci = {**INFRA, "infra_rerun": ["gh run rerun 77 --failed -R own/proj"]}
    seen = [rig.tick() for _ in range(8)]
    assert any((r["ran"] or {}).get("step") == "merge-reviewed" for r in seen)
    assert all(r["state"] != sup.NEEDS_HUMAN for r in seen) and not (rig.run / "STOP_MERGING").exists()
    notes = [n for n in seen[-1]["notes"] if "after the merge of" in n]
    assert notes and "CI stopped by GitHub infrastructure (macos), not a failure" in notes[0]
    assert "gh run rerun 77 --failed -R own/proj" in notes[0] and "suggested, not run" in notes[0]
    assert sup.RunView(rig.run).kill_flags()["merged_breaking_base"] == []
    p = sup.plan(sup.RunView(rig.run), rig.cfg, adopted_at=jl.parse_utc(rig.state()["adopted_at"]), acks={},
                 now=rig.clock())
    assert [s.interval_minutes for s in p.steps if s.key == "collect"] == [float(rig.cfg.collect_idle_minutes)]
    assert p.waiting_ci and not p.done
    rig.runner.base_ci = dict(GREEN)                   # the re-run passed
    states = [rig.tick()["state"] for _ in range(30)]
    assert states[-1] == sup.DONE


def test_a_moved_head_needs_a_merge_review_of_the_new_head(tmp_path):
    """rusty-SUNDIALS #106: "Update branch" moved the head; the supervisor asks for a review of the new head."""
    rig = reviewed_rig(tmp_path, prs="open")
    rig.tick()                                         # prs
    new = "e" * 40
    rig.runner.pr_head = {"t1": new}
    add_merge_reviews(rig.run, ["t1", "t2"], clock=rig.clock)   # reviews of the loop's own commits
    seen = [rig.tick() for _ in range(4)]
    assert any(n.startswith("PR of t1: its head moved after the loop's push (cccccccc -> eeeeeeee)") for n in seen[-1]["notes"])
    assert not any(argv[0] == "merge-reviewed" and "t1" in argv[-1].split(",") for argv in rig.runner.calls)
    items = [w for w in seen[-1]["waiting_for"] if w["kind"] == "merge_review"]
    assert items and items[0]["task_ids"] == ["t1"]
    assert "merge: 1" in (rig.run / "STATUS.md").read_text()
    add_merge_reviews(rig.run, ["t1"], head=new, clock=rig.clock)
    for _ in range(3):
        rig.tick()
    assert any(argv[0] == "merge-reviewed" and argv[-1] == "t1" for argv in rig.runner.calls)
    assert json.loads((rig.run / "prs" / "t1.json").read_text())["merged"] is True


# ------------------------------------------------------------------ pause, deadline, window, harness

def test_pause_deadline_and_gpu_window(tmp_path):
    rig = started_rig(tmp_path)
    rig.pause = True
    r = rig.tick()
    assert r["state"] == sup.PAUSED and r["ran"] is None and len(rig.runner.calls) == 1
    rig.pause = False
    rig.configure(gpu_window_utc="20:00-04:30")
    r = rig.tick()                                     # 08:15 UTC: outside the window, the model is not called
    assert r["state"] == sup.WAITING_GPU and r["reason"] == "attempt-1-pilot: outside the GPU window 20:00-04:30 UTC"
    rig.clock.forward(hours=12)
    r = rig.tick()
    assert r["ran"]["step"] == "attempt-1-pilot"
    assert rig.runner.calls[-1][rig.runner.calls[-1].index("--hard-stop") + 1] == jl.iso_utc(rig.clock() + dt.timedelta(hours=4))
    add_reviews(rig.run, 1, [ok("p1"), ok("p2")])
    rig.ack("pilot-go")
    rig.configure(deadline=jl.iso_utc(rig.clock() + dt.timedelta(minutes=25)))
    r = rig.tick()                                     # 20 minutes are left: an attempt may start, its hard stop is the deadline
    assert r["ran"]["step"] == "attempt-1-main" and rig.runner.calls[-1][rig.runner.calls[-1].index("--hard-stop") + 1] == \
        rig.cfg.deadline
    add_reviews(rig.run, 1, [ok("m1"), ok("m2")])
    rig.clock.forward(hours=1)
    r = rig.tick()
    assert r["state"] == sup.DEADLINE and r["ran"] is None and "hard deadline" in r["reason"]
    assert "| hard deadline |" in (rig.run / "STATUS.md").read_text() and "| GPU window (UTC) | 20:00-04:30 |" in \
        (rig.run / "STATUS.md").read_text()
    # too close to the deadline: no attempt is started
    late = started_rig(tmp_path / "b")
    late.configure(deadline=jl.iso_utc(late.clock() + dt.timedelta(minutes=15)))
    r = late.tick()
    assert r["state"] == sup.WAITING_GPU and "less than 20 minutes" in r["reason"] and len(late.runner.calls) == 1


def test_attempts_do_not_start_on_a_harness_that_is_not_the_frozen_one(tmp_path, monkeypatch):
    rig = started_rig(tmp_path)
    monkeypatch.setattr(sup, "launcher_harness_fingerprint", lambda launcher: "another-harness")
    r = rig.tick()
    assert r["state"] == sup.NEEDS_HUMAN and r["ran"] is None and len(rig.runner.calls) == 1
    assert "not the harness this run was frozen with" in r["reason"] and "--allow-harness-change" in r["reason"]
    rig.configure(allow_harness_change=True)           # after the amendment, the owner's word
    assert rig.tick()["ran"]["step"] == "attempt-1-pilot"
    same = started_rig(tmp_path / "b")
    monkeypatch.setattr(sup, "launcher_harness_fingerprint", lambda launcher: "frozen-harness")
    assert same.tick()["ran"]["step"] == "attempt-1-pilot"


# ------------------------------------------------------------------ what the files say, case by case

def test_plan_reads_the_state_of_a_run_from_its_files(tmp_path):
    def look(run, **acks):
        return sup.plan(sup.RunView(run), sup.Config(), adopted_at=T0, acks=acks, now=T0)

    empty = tmp_path / "empty"
    empty.mkdir()
    p = look(empty)
    assert p.phase == "not frozen" and [i.kind for i in p.items] == ["freeze"] and not p.steps and not p.done
    run = make_run(tmp_path)
    assert [s.key for s in look(run).steps] == ["selfcheck"]
    # the frozen file changed after the freeze: a human must look
    changed = make_run(tmp_path / "c")
    (changed / "tasks.frozen.jsonl").write_text((changed / "tasks.frozen.jsonl").read_text() + "\n")
    p = look(changed)
    assert not p.steps and "task file changed after the freeze" in p.blockers[0]
    # tasks with trusted 'prepare' commands: the supervisor does not run them
    prep = make_run(tmp_path / "p", [task("t1", prepare=[{"cmd": ["cargo", "fetch"]}])])
    assert [(i.kind, i.who) for i in look(prep).items] == [("prepare", "operator")] and look(prep).phase == "prepare"
    write(prep / "prepare.json", {"results": {}})
    assert [s.key for s in look(prep).steps] == ["selfcheck"]
    # a failed selfcheck is not run again: the task file must be fixed
    write(run / "selfcheck.json", {"tasks_sha256": sup.RunView(run).lock["tasks_sha256"],
                                   "results": {"p1": {"ok": False, "problems": ["x"]}}})
    p = look(run)
    assert not p.steps and p.blockers == ["selfcheck failed for ['p1']: fix the task file and freeze again"]
    write(run / "selfcheck.json", {"tasks_sha256": "of another file", "results": {}})
    assert [s.key for s in look(run).steps] == ["selfcheck"]
    write(run / "selfcheck.json", {"tasks_sha256": sup.RunView(run).lock["tasks_sha256"], "results": {"p1": {"ok": True}}})
    assert [s.key for s in look(run).steps] == ["selfcheck"]         # a selfcheck that stopped half way
    # unreadable files of the runner are a reason to stop, never a reason to start again
    (run / "selfcheck.json").write_text("{half")
    assert "selfcheck.json is not readable JSON" in look(run).blockers[0]


def test_review_files_that_the_runner_would_refuse_are_work_items_not_steps(tmp_path):
    rig = started_rig(tmp_path)
    rig.tick()
    (rig.run / "reviews_attempt1.jsonl").write_text("not json\n")
    r = rig.tick()
    assert r["ran"] is None and r["waiting_for"][0]["kind"] == "fix_review_file" and "not JSON" in r["waiting_for"][0]["text"]
    (rig.run / "reviews_attempt1.jsonl").unlink()
    add_reviews(rig.run, 1, [ok("p1", candidate=2), ok("p2")])       # p1: another candidate than the selected one
    r = rig.tick()
    assert r["ran"] is None and [w["kind"] for w in r["waiting_for"]] == ["fix_review_row"]
    assert "the selected one is 0" in r["waiting_for"][0]["text"] and len(rig.runner.calls) == 2
    (rig.run / "reviews_attempt1.jsonl").unlink()
    add_reviews(rig.run, 1, [ok("p1"), ok("p2")])
    (rig.run / "reviews_merge.jsonl").write_text(json.dumps({"task_id": "p1", "verdict": "fine"}) + "\n")
    r = rig.tick()
    assert [w["kind"] for w in r["waiting_for"]] == ["fix_review_file", "pilot_go"]
    assert "reviews_merge.jsonl is refused" in r["waiting_for"][0]["text"]


def test_an_adopted_run_that_is_sealed_and_merged_is_done_and_a_dry_run_writes_nothing(tmp_path):
    """The shape of the real dry-run directory of 25 Dec 2026: sealed, its 5 PRs merged by the frontier
    session after the last ``collect`` (the records still say OPEN, no reading of the default branch)."""
    rows = [task(f"d{i}") for i in range(5)]
    rig = Rig(tmp_path, rows, shape="dryrun", name="junior_loop_L1_dryrun")
    rig.configure(prs="open", private_names_file=str(tmp_path / "n.txt"), include_dryrun=True)
    (tmp_path / "n.txt").write_text("x\n")
    for _ in range(2):
        rig.tick()
    add_reviews(rig.run, 1, [ok(f"d{i}") for i in range(5)])
    for _ in range(3):
        rig.tick()
    assert rig.steps()[-1] == "seal"
    for i in range(5):
        rec = json.loads((rig.run / "prs" / f"d{i}.json").read_text())
        write(rig.run / "prs" / f"d{i}.json", {**rec, "merged": True, "merged_at": jl.iso_utc(rig.clock()), "state": "OPEN"})
    for name in (sup.STATE_FILE, sup.EVENTS_FILE, sup.STATUS_FILE, sup.CONFIG_FILE):
        (rig.run / name).unlink(missing_ok=True)
    for extra in ((rig.run / "supervisor").rglob("*")):
        if extra.is_file():
            extra.unlink()
    before = tree(rig.run)
    rig.events.clear()
    rig.cfg = sup.Config()                                  # no configuration at all: the defaults
    r = rig.tick(dry_run=True)
    assert r["state"] == sup.DONE and r["sealed"] is True and r["would_run"] is None and r["waiting_for"] == []
    assert r["adopted_before"] is False and r["dry_run"] is True
    assert r["notes"] == ["5 PR(s) were merged before this supervisor adopted the run: the CI of the default branch after "
                          "those merges is not in the records ('collect' reads it)"]
    assert r["status_event"]["data"]["state"] == "DONE" and r["status_event"]["data"]["prs"] == {"opened": 5, "merged": 5}
    assert tree(rig.run) == before and rig.events == []      # nothing written, nothing launched, nothing published
    # a real tick adopts it as finished: still DONE, still no step
    calls = len(rig.runner.calls)
    assert rig.tick()["state"] == sup.DONE and len(rig.runner.calls) == calls
    # a dry run on a run that has work to do shows the command a real tick would launch
    fresh = Rig(tmp_path / "b")
    r = fresh.tick(dry_run=True)
    assert r["state"] == sup.READY and r["would_run"] == ["<launcher>", "selfcheck", "--run-dir", str(fresh.run)]
    assert not (fresh.run / sup.STATE_FILE).exists() and fresh.runner.calls == []
    unfrozen = tmp_path / "u"
    unfrozen.mkdir()
    r = sup.tick(unfrozen, sup.Config(), fresh.fx(), dry_run=True)
    assert r["state"] == sup.WAITING_FRONTIER and "status_event" not in r and list(unfrozen.iterdir()) == []
    r = sup.tick(unfrozen, sup.Config(), fresh.fx())         # a real tick on it: recorded, no STATUS.md without tasks
    assert r["state"] == sup.WAITING_FRONTIER and not (unfrozen / sup.STATUS_FILE).exists()
    with pytest.raises(sup.ConfigError, match="nothing to acknowledge"):
        sup.acknowledge(unfrozen, "pilot-go", by="xc", note="", now=T0)


def test_a_merge_made_under_the_supervisor_needs_a_settled_reading_of_the_default_branch():
    adopted = T0
    later, before = jl.iso_utc(T0 + dt.timedelta(hours=1)), jl.iso_utc(T0 - dt.timedelta(hours=1))
    rec = {"pr_number": 7, "merged": True, "merged_at": later}
    assert sup.pr_phase(None, adopted) == sup.pr_phase({"outcome": "gh_error"}, adopted) == "none"
    assert sup.pr_phase({"pr_number": 7, "state": "OPEN"}, adopted) == "open"
    assert sup.pr_phase({"pr_number": 7, "state": "CLOSED"}, adopted) == "closed"
    assert sup.pr_phase({**rec, "merged_at": before}, adopted) == "merged"            # merged before the adoption
    assert sup.pr_phase(rec, adopted) == "merged_unchecked"
    read = {**rec, "base_ci_after_merge": dict(GREEN), "collected_at": jl.iso_utc(T0 + dt.timedelta(hours=1, minutes=3))}
    assert sup.pr_phase(read, adopted) == "merged_unchecked"                          # read 3 minutes after: CI may not have started
    assert sup.pr_phase({**read, "collected_at": jl.iso_utc(T0 + dt.timedelta(hours=2))}, adopted) == "merged"
    assert sup.pr_phase({**read, "base_ci_after_merge": dict(PENDING)}, adopted) == "merged_unchecked"
    assert sup.pr_phase({**read, "base_ci_after_merge": {"error": "HTTP 502"}}, adopted) == "merged_unchecked"
    # merged by hand on GitHub (no merged_at in the record): settled once collect read the default branch
    by_hand = {"pr_number": 7, "state": "MERGED", "merged": True}
    assert sup.pr_phase(by_hand, adopted) == "merged_unchecked"
    assert sup.pr_phase({**by_hand, "base_ci_after_merge": dict(GREEN)}, adopted) == "merged"


# ------------------------------------------------------------------ the event log and the state file

def test_event_log_is_chained_and_an_edit_a_cut_or_a_torn_line_is_seen(tmp_path):
    rig = started_rig(tmp_path)
    rig.tick()
    path = rig.run / sup.EVENTS_FILE
    good = path.read_text()
    rows, valid, torn = sup.read_events(rig.run)
    assert valid and torn == b"" and rows[0]["kind"] == "adopted" and rows[0]["previous_sha256"] == ""
    # a line torn by a crash in the middle of an append is dropped and said; the chain goes on
    path.write_text(good + '{"seq": 99, "kind": "sta')
    r = rig.tick()
    assert r["state"] == sup.WAITING_FRONTIER and jl.check_chain(rig.log())
    repaired = [e for e in rig.log() if e["kind"] == "log_repaired"]
    assert len(repaired) == 1 and repaired[0]["dropped_bytes"] == 24
    # an edited row breaks the chain: the loop stops and nothing is launched
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0].replace("adopted", "adoptee"), *lines[1:]]) + "\n")
    add_reviews(rig.run, 1, [ok("p1"), defect("p2")])
    r = rig.tick()
    assert r["state"] == sup.NEEDS_HUMAN and "not a valid chain: it was edited" in r["reason"] and len(rig.runner.calls) == 2
    with pytest.raises(sup.StateError, match="not a valid chain"):
        sup.record(rig.run, "note", rig.clock(), text="x")
    # a log cut behind the state's pointer is seen too
    cut = started_rig(tmp_path / "b")
    cut.tick()
    (cut.run / sup.EVENTS_FILE).write_text("\n".join((cut.run / sup.EVENTS_FILE).read_text().splitlines()[:2]) + "\n")
    assert "it was cut or replaced" in cut.tick()["reason"]
    # a broken row in the middle (not the last line) is an edit, not a torn line
    mid = started_rig(tmp_path / "c")
    text = (mid.run / sup.EVENTS_FILE).read_text().splitlines()
    (mid.run / sup.EVENTS_FILE).write_text("\n".join([text[0], "[1, 2]", *text[1:]]) + "\n")
    assert sup.read_events(mid.run)[1] is False
    # a state file that cannot be read is never written over
    bad = started_rig(tmp_path / "d")
    (bad.run / sup.STATE_FILE).write_text("{half a state")
    with pytest.raises(sup.StateError, match="nothing is written over it"):
        bad.tick()
    assert (bad.run / sup.STATE_FILE).read_text() == "{half a state"
    (bad.run / sup.STATE_FILE).write_text(json.dumps({"schema": "other"}))
    with pytest.raises(sup.StateError):
        sup.load_state(bad.run)
    # the state file was lost but the log is there: the new state follows the log, the chain is kept
    lost = started_rig(tmp_path / "e")
    (lost.run / sup.STATE_FILE).unlink()
    assert lost.tick()["ran"]["step"] == "attempt-1-pilot" and jl.check_chain(lost.log())
    assert [e["kind"] for e in lost.log()].count("adopted") == 2
    assert sup.read_events(tmp_path / "nowhere") == ([], True, b"")


def test_record_and_ack_adopt_a_run_that_was_never_ticked(tmp_path):
    run = make_run(tmp_path)
    row = sup.record(run, "config", T0, changed=["prs"])
    assert row["seq"] == 2 and [e["kind"] for e in sup.read_events(run)[0]] == ["adopted", "config"]
    sup.acknowledge(run, "pilot-go", by="xc", note="read the pilot report", now=T0)
    state = sup.load_state(run)
    assert state["acks"]["pilot-go"]["by"] == "xc" and state["events"]["seq"] == 3 and jl.check_chain(sup.read_events(run)[0])


# ------------------------------------------------------------------ AMCP: never in the way of the loop

def test_publishing_failures_never_block_the_loop_and_are_retried(tmp_path):
    rig = Rig(tmp_path)
    rig.publish_error = RuntimeError("kafka-console-producer.sh: broker down at /home/someone/kafka")
    states = [rig.tick()["state"] for _ in range(4)]
    assert states == [sup.READY, sup.WAITING_FRONTIER, sup.WAITING_FRONTIER, sup.WAITING_FRONTIER]   # the loop went on
    box = sorted(p.name for p in (rig.run / "supervisor" / "outbox").glob("*.json"))
    assert len(box) == 2 and rig.events == []
    failed = [e for e in rig.log() if e["kind"] == "amcp_publish_failed"]
    assert failed and "/home/" not in json.dumps(failed) and "broker down" in failed[0]["error"]
    assert rig.state()["amcp"]["failed"] >= 4
    rig.publish_error = None                           # the broker is back: the queue goes out, oldest first
    rig.tick()
    assert [e["data"]["phase"] for e in rig.events] == ["pilot: attempt 1", "pilot: review of attempt 1"]
    assert not list((rig.run / "supervisor" / "outbox").glob("*.json")) and rig.state()["amcp"]["published"] == 2
    # STATUS.md goes out too, at most every 3 hours
    assert len(rig.status_files) == 1 and "# Junior PR loop status: junior_loop_L1" in rig.status_files[0]
    for _ in range(30):
        rig.tick()
    assert len(rig.status_files) == 1
    for _ in range(8):
        rig.tick()
    assert len(rig.status_files) == 2
    assert [e["kind"] for e in rig.log()].count("status_published") == 2

    # without a publisher (or with AMCP off) nothing is sent and nothing is lost or queued for ever
    quiet = Rig(tmp_path / "b")
    quiet.configure(amcp_enabled=False)
    quiet.tick(), quiet.tick()
    assert quiet.events == [] and quiet.status_files == [] and not (quiet.run / "supervisor" / "outbox").exists()
    state = sup.load_state(quiet.run)
    sup.queue_event(quiet.run, state, {"kind": "loop", "summary": "s", "data": {}})
    assert sup.flush_outbox(quiet.run, state, None, T0) == {"sent": 0, "queued": 1}
    # an outbox that only grows is cut at its oldest end, and the cut is logged
    for n in range(sup.MAX_OUTBOX + 3):
        write(quiet.run / "supervisor" / "outbox" / f"9{n:05d}-loop.json", {"kind": "loop", "summary": str(n), "data": {}})
    sent: list = []
    out = sup.flush_outbox(quiet.run, state, lambda e: sent.append(e) or "id", T0)
    assert out == {"sent": sup.MAX_OUTBOX, "queued": 0} and len(sent) == sup.MAX_OUTBOX
    assert [e["kind"] for e in sup.read_events(quiet.run)[0]].count("amcp_dropped") == 4
    assert sup.publish_status_file(quiet.run, state, sup.snapshot(sup.RunView(quiet.run), state, quiet.cfg, T0),
                                   lambda path, ev: (_ for _ in ()).throw(OSError("gcloud not found")), T0) is None


# ------------------------------------------------------------------ registry

def test_registry_lists_the_active_runs(tmp_path):
    reg = tmp_path / "sup" / "registry.json"
    assert sup.active_runs(reg) == []
    a, b = make_run(tmp_path / "a"), make_run(tmp_path / "b")
    sup.register(reg, a, active=True, now=T0)
    sup.register(reg, b, active=True, now=T0)
    sup.register(reg, a, active=True, now=T0 + dt.timedelta(hours=1))          # again: one entry, not two
    assert sup.active_runs(reg) == [a.resolve(), b.resolve()] and len(sup.load_registry(reg)["runs"]) == 2
    sup.register(reg, b, active=False, now=T0)
    assert sup.active_runs(reg) == [a.resolve()]
    reg.write_text(json.dumps({"runs": "all"}))
    with pytest.raises(sup.ConfigError, match="not a supervisor registry"):
        sup.active_runs(reg)
    reg.write_text("[")
    with pytest.raises(sup.ConfigError):
        sup.load_registry(reg)


def test_clock_of_the_fakes_moves_only_when_told():
    clock = Clock()
    assert clock() == T0
    clock.forward(minutes=5)
    assert clock() == T0 + dt.timedelta(minutes=5) and HEAD == "c" * 40 and toy_rows()[0]["id"] == "p1"

"""Loop supervisor of the guided junior PR loop: the commands, the wrapper, the units text, and one
loop driven through the REAL runner.

Fakes only: a fake share module instead of AMCP (no event is published), fake ``systemd-run`` /
``systemctl`` / ``loginctl`` programs, a fake runner or the real runner on a tiny complete bare
repository in the pytest temp directory with a scripted model and a fake ``gh``.  No GPU, no lease, no
unit installed, nothing outside the temp directory.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agora_control import junior_loop as jl
from agora_control import junior_loop_review_queue as rq
from agora_control import junior_loop_supervisor as sup
from agora_control import ow_autonomy as ow
from junior_loop_fakes import FakeRunner, add_reviews, defect, make_run, ok, task
from test_junior_loop_guards import _fake_program
from test_junior_pr_loop_runner import (  # noqa: F401 - 'runner' is a fixture
    DOC_BAD, GUIDE_GOOD, OK, PY, README_GOOD, SUB_GOOD, SUB_VACUOUS, SUBDOC_GOOD, Toy, runner)

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "scripts" / "junior_loop_supervisor.sh"
INSTALLER = ROOT / "scripts" / "install_junior_loop_supervisor.sh"


class FakeShare:
    """Stands in for ``scripts/agora_share.py``: records what would be published, serves scripted events."""

    def __init__(self) -> None:
        self.published: list[dict] = []
        self.inbox: list[SimpleNamespace] = []
        self.fail: Exception | None = None

    def resolve_transport(self, choice):
        return "fake"

    def publish(self, sender, kind, summary, files, transport, data=None):
        if self.fail is not None:
            raise self.fail
        self.published.append({"sender": sender, "kind": kind, "summary": summary, "transport": transport, "data": data,
                               "files": {Path(f).name: Path(f).read_text() for f in files}})
        return f"amcp-{len(self.published):016x}"

    def events(self, transport, since=None):
        if self.fail is not None:
            raise self.fail
        return list(self.inbox)

    def verdict(self, run, tid, **over):
        row = {"task_id": tid, "attempt": 1, "candidate": 0, "verdict": "ok", "description_true": True, "feedback": "",
               "reviewed_at": jl.iso_utc(jl.parse_utc("2026-12-01T00:00:00+00:00")), "harness": "agy",
               "sender": "agy-oncology", "run": Path(run).name, **over}
        self.inbox.append(SimpleNamespace(event_id=f"amcp-v{len(self.inbox):015x}", sender_id=row["sender"], issued_at=1.0,
                                          payload={"kind": "review_verdict", "summary": "v", "files": [], "data": row}))


@pytest.fixture()
def cli(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("junior_supervisor_cli", ROOT / "scripts" / "junior_loop_supervisor.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "PAUSE_FILE", tmp_path / "ops" / "PAUSE")
    monkeypatch.setenv("JUNIOR_SUPERVISOR_REGISTRY", str(tmp_path / "registry.json"))
    for k in list(os.environ):
        if ow.FRONTIER_KEY_RE.search(k):
            monkeypatch.delenv(k)
    mod.share = FakeShare()
    monkeypatch.setattr(mod, "load_share", lambda: mod.share)
    monkeypatch.setattr(mod, "previous_boot_oom", lambda: False)
    mod.STOP.update(signal=None, child=None)
    return mod


def frozen_run(cli, tmp_path, rows=None, **kw):
    """A run frozen with the harness of this checkout, so that the default launcher is the frozen one."""
    return make_run(tmp_path, rows, harness=sup.launcher_harness_fingerprint(str(cli.DEFAULT_LAUNCHER)), **kw)


def with_fake_runner(cli, monkeypatch, run):
    fake = FakeRunner(run, cli.now)
    monkeypatch.setattr(cli, "make_launch", lambda launcher: fake)
    return fake


def out_json(capsys):
    return [json.loads(x) for x in capsys.readouterr().out.strip().splitlines() if x.startswith("{") and x.endswith("}")]


# ------------------------------------------------------------------ register, list, tick --all

def test_register_writes_the_configuration_and_tick_all_serves_every_active_run(cli, tmp_path, monkeypatch, capsys):
    a, b = make_run(tmp_path / "a"), make_run(tmp_path / "b", name="junior_loop_L1_b")
    launcher = tmp_path / "frozen" / "scripts" / "run_junior_pr_loop.sh"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/bash\nexit 0\n")
    assert cli.main(["register", "--run-dir", str(a), "--launcher", str(launcher), "--deadline", "2099-12-28T20:00:00+00:00",
                     "--gpu-window", "20:00-04:30", "--no-pilot-gate", "--set", "max_stalls=5",
                     "--set", 'runner_args={"common": ["--cache", "x"]}']) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["run"] == "junior_loop_L1" and shown["active"] is True and shown["prs"] == "ask"
    assert shown["accept_remote_after_hours"] is None and shown["remote_reviews"] is False     # the cautious defaults
    cfg = sup.load_config(a)
    assert cfg.launcher == str(launcher) and cfg.deadline == "2099-12-28T20:00:00+00:00" and cfg.max_stalls == 5
    assert cfg.pilot_gate is False and cfg.gpu_window_utc == "20:00-04:30" and cfg.runner_args == {"common": ("--cache", "x")}
    # registering again changes only what is given; the change is in the event log, without any path
    assert cli.main(["register", "--run-dir", str(a), "--prs", "skip", "--no-merge"]) == 0
    cfg = sup.load_config(a)
    assert cfg.prs == "skip" and cfg.merge_reviewed is False and cfg.deadline == "2099-12-28T20:00:00+00:00"
    events = [e for e in sup.read_events(a)[0] if e["kind"] == "config"]
    assert events[-1]["changed"] == ["merge_reviewed", "prs"] and events[-1]["values"] == {"merge_reviewed": False, "prs": "skip"}
    assert str(tmp_path) not in json.dumps(events)
    assert cli.main(["register", "--run-dir", str(b), "--inactive"]) == 0
    assert sup.load_config(b).launcher == str(cli.DEFAULT_LAUNCHER)      # the launcher of this checkout by default
    capsys.readouterr()
    assert cli.main(["list"]) == 0
    rows = out_json(capsys)
    assert [(r["run"], r["active"]) for r in rows] == [("junior_loop_L1", True), ("junior_loop_L1_b", False)]
    # refusals: a typo, a value that is not JSON, a launcher that is not there, a directory that is not there
    for argv, text in ((["--set", "prz=1"], "unknown configuration keys"), (["--set", "max_stalls=many"], "must be JSON"),
                       (["--launcher", str(tmp_path / "nope.sh")], "launcher: no such file"),
                       (["--deadline", "tomorrow"], "deadline must be ISO-8601")):
        assert cli.main(["register", "--run-dir", str(a), *argv]) == 2
        assert text in capsys.readouterr().err
    assert cli.main(["register", "--run-dir", str(tmp_path / "nowhere")]) == 2 and "not a directory" in capsys.readouterr().err

    # tick --all: one step for every active run, none for the inactive one
    fakes = {}
    monkeypatch.setattr(cli, "make_launch", lambda launcher: fakes.setdefault("r", FakeRunner(a, cli.now)))
    assert cli.main(["tick", "--all"]) == 0
    reports = out_json(capsys)
    assert len(reports) == 1 and reports[0]["run"] == "junior_loop_L1" and reports[0]["ran"]["step"] == "selfcheck"
    assert sup.load_state(b)["tick_count"] == 0 and sup.load_state(a)["tick_count"] == 1   # b was registered, never ticked
    assert cli.main(["unregister", "--run-dir", str(a)]) == 0
    capsys.readouterr()
    assert cli.main(["tick", "--all"]) == 0 and json.loads(capsys.readouterr().out)["runs"] == 0
    assert cli.main(["tick"]) == 2 and "--run-dir DIR or --all" in capsys.readouterr().err
    assert cli.main(["tick", "--run-dir", str(a), "--all"]) == 2
    assert cli.main(["tick", "--run-dir", str(tmp_path / "nowhere")]) == 2 and "REFUSED" in capsys.readouterr().err
    assert cli.registry_path("x.json") == Path("x.json")
    monkeypatch.delenv("JUNIOR_SUPERVISOR_REGISTRY")
    monkeypatch.setenv("AGORA_CONTROL_ROOT", str(tmp_path / "ac"))
    assert cli.registry_path(None) == (tmp_path / "ac").resolve() / "junior_loop_supervisor" / "registry.json"


def test_the_default_launcher_does_not_start_an_attempt_of_a_run_frozen_with_another_harness(cli, tmp_path, monkeypatch, capsys):
    run = make_run(tmp_path)                                 # frozen with a harness that is not this checkout's
    fake = with_fake_runner(cli, monkeypatch, run)
    assert cli.main(["tick", "--run-dir", str(run)]) == 0 and cli.main(["tick", "--run-dir", str(run)]) == 0
    report = out_json(capsys)[-1]                             # no configuration at all: the launcher of this checkout
    assert report["state"] == "NEEDS_HUMAN" and report["ran"] is None and len(fake.calls) == 1      # selfcheck only
    assert "not the harness this run was frozen with" in report["reason"]
    assert cli.main(["register", "--run-dir", str(run), "--allow-harness-change"]) == 0
    assert cli.main(["tick", "--run-dir", str(run)]) == 0 and out_json(capsys)[-1]["ran"]["step"] == "attempt-1-pilot"


def test_tick_dry_run_prints_the_plan_and_one_amcp_event_and_writes_nothing(cli, tmp_path, monkeypatch, capsys):
    run = make_run(tmp_path)
    fake = with_fake_runner(cli, monkeypatch, run)
    before = sorted(p.name for p in run.iterdir())
    assert cli.main(["tick", "--run-dir", str(run), "--dry-run"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["state"] == "READY" and report["would_run"][1:] == ["selfcheck", "--run-dir", str(run)]
    assert report["would_run"][0] == str(cli.DEFAULT_LAUNCHER) and report["dry_run"] is True and "snapshot" not in report
    assert report["status_event"]["kind"] == "loop" and report["status_event"]["data"]["state"] == "READY"
    assert sorted(p.name for p in run.iterdir()) == before and fake.calls == [] and cli.share.published == []


def test_a_provider_key_in_the_environment_is_refused(cli, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder")
    assert cli.main(["list"]) == 2
    assert "provider credential variable present in the environment: ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_a_second_command_on_the_same_run_waits_or_skips(cli, tmp_path, monkeypatch, capsys):
    run = frozen_run(cli, tmp_path)
    fake = with_fake_runner(cli, monkeypatch, run)
    with cli.run_lock(run, wait=False) as held:
        assert held is True
        assert cli.main(["tick", "--run-dir", str(run)]) == 0            # the timer comes while a command works: skipped
        assert "holds the lock of this run" in json.loads(capsys.readouterr().out)["skipped"] and fake.calls == []
    assert cli.main(["tick", "--run-dir", str(run)]) == 0 and len(fake.calls) == 1


# ------------------------------------------------------------------ ack, resume, status

def test_ack_resume_and_status_commands(cli, tmp_path, monkeypatch, capsys):
    run = frozen_run(cli, tmp_path)
    fake = with_fake_runner(cli, monkeypatch, run)
    assert cli.main(["status", "--run-dir", str(run), "--publish"]) == 2
    assert "never ticked" in capsys.readouterr().err
    fake.script = [("ok",), ("rc", 4, "STOPPED: 'git fetch' did not end within 900 s")]
    assert cli.main(["tick", "--run-dir", str(run)]) == 0 and cli.main(["tick", "--run-dir", str(run)]) == 0
    assert out_json(capsys)[-1]["state"] == "NEEDS_HUMAN"
    assert cli.main(["resume", "--run-dir", str(run), "--by", "xc", "--note", "pgrep -c git: 0, no OOM line"]) == 0
    assert "cleared. The next tick looks at the runner's files again" in capsys.readouterr().out
    assert cli.main(["resume", "--run-dir", str(run), "--by", "xc", "--note", "again"]) == 0
    assert "nothing to clear" in capsys.readouterr().out
    assert cli.main(["tick", "--run-dir", str(run)]) == 0
    add_reviews(run, 1, [ok("p1"), ok("p2")])
    assert cli.main(["tick", "--run-dir", str(run)]) == 0
    assert out_json(capsys)[-1]["waiting_for"][0]["kind"] == "pilot_go"
    assert cli.main(["ack", "pilot-go", "--run-dir", str(run), "--by", "claude-code-control", "--note", "pilot report read"]) == 0
    assert json.loads(capsys.readouterr().out)["ack"] == "pilot-go"
    assert cli.main(["tick", "--run-dir", str(run)]) == 0 and out_json(capsys)[-1]["ran"]["step"] == "attempt-1-main"
    # status: writes STATUS.md; --publish shares it once, then not again before N hours
    (run / "STATUS.md").unlink()
    cli.share.published.clear()
    assert cli.main(["status", "--run-dir", str(run)]) == 0
    text = capsys.readouterr().out
    assert "# Junior PR loop status: junior_loop_L1" in text and (run / "STATUS.md").read_text() + "\n" == text
    assert cli.share.published == []
    sup_state = sup.load_state(run)
    sup_state["amcp"]["last_status_publish_at"] = None
    sup.write_json_atomic(run / sup.STATE_FILE, sup_state)
    assert cli.main(["status", "--run-dir", str(run), "--publish"]) == 0
    assert "published as amcp-" in capsys.readouterr().out
    sent = cli.share.published[-1]
    assert sent["kind"] == "loop" and sent["sender"] == "junior-loop-supervisor" and list(sent["files"]) == ["STATUS.md"]
    assert sent["data"]["run"] == "junior_loop_L1" and "junior_loop_L1" in sent["files"]["STATUS.md"]
    assert cli.main(["status", "--run-dir", str(run), "--publish"]) == 0
    assert "not published: the last STATUS.md went out" in capsys.readouterr().out and len(cli.share.published) == 1
    cli.share.fail = RuntimeError("broker down")
    assert cli.main(["status", "--run-dir", str(run), "--publish", "--every-hours", "0"]) == 0
    assert "not published: the transport failed" in capsys.readouterr().out
    assert cli.main(["register", "--run-dir", str(run), "--no-amcp"]) == 0
    assert cli.main(["status", "--run-dir", str(run), "--publish"]) == 2 and "AMCP is off for this run" in capsys.readouterr().err
    empty = tmp_path / "empty"
    empty.mkdir()
    assert cli.main(["status", "--run-dir", str(empty)]) == 2 and "no frozen task file" in capsys.readouterr().err


# ------------------------------------------------------------------ AMCP around a tick

def test_tick_publishes_state_changes_requests_reviews_and_reads_verdicts_without_ever_blocking(cli, tmp_path, monkeypatch, capsys):
    run = frozen_run(cli, tmp_path, [task("t1"), task("t2")])
    fake = with_fake_runner(cli, monkeypatch, run)
    names = tmp_path / "names.txt"
    names.write_text("Secret-Repo-X\n\n")
    assert cli.main(["register", "--run-dir", str(run), "--remote-reviews", "--private-names-file", str(names),
                     "--status-publish-hours", "0"]) == 0
    assert cli.main(["tick", "--run-dir", str(run)]) == 0 and cli.main(["tick", "--run-dir", str(run)]) == 0
    reports = out_json(capsys)
    assert reports[-1]["state"] == "WAITING_FRONTIER"
    kinds = [p["kind"] for p in cli.share.published]
    assert kinds == ["loop", "loop", "review_request", "review_request"]           # two changes of state, two requests
    request = cli.share.published[-1]
    assert request["data"]["task_id"] == "t2" and list(request["files"]) == ["t2.md"]
    assert "HIDDEN_ACCEPTANCE_LINE" not in request["files"]["t2.md"] and "## For a remote reviewer" in request["files"]["t2.md"]
    assert [p["key"] for p in reports[-1]["review_requests"]["published"]] == ["a1/t1", "a1/t2"]
    # a verdict arrives: stored as advisory, the loop still waits for the control center
    cli.share.verdict(run, "t1")
    cli.share.verdict(run, "t2", sender="someone-else")                             # not on the allow-list
    assert cli.main(["tick", "--run-dir", str(run)]) == 0
    report = out_json(capsys)[-1]
    assert report["state"] == "WAITING_FRONTIER" and [s["task_id"] for s in report["review_ingest"]["stored"]] == ["t1"]
    assert report["review_ingest"]["refused"][0]["reason"] == "sender_not_on_the_allow_list"
    assert report["review_ingest"]["reviewers"]["agy-oncology"]["pending"] == 1 and report["review_ingest"]["accepted"] == []
    assert not (run / "reviews_attempt1.jsonl").exists() and (run / rq.REMOTE_DIR / "REVIEWER_AGREEMENT.md").exists()
    log = [e for e in sup.read_events(run)[0] if e["kind"] in ("remote_reviews", "review_requests")]
    assert [e["kind"] for e in log] == ["review_requests", "remote_reviews"] and jl.check_chain(sup.read_events(run)[0])

    # AMCP is down: the tick still does its step, the failure is logged, nothing is lost
    add_reviews(run, 1, [ok("t1"), defect("t2")])
    cli.share.fail = RuntimeError("kafka-console-consumer.sh: connection refused")
    assert cli.main(["tick", "--run-dir", str(run)]) == 0
    report = out_json(capsys)[-1]
    assert report["ran"]["step"] == "attempt-2-main" and "connection refused" in report["review_ingest"]["error"]
    assert "connection refused" in report["review_requests"]["error"] and report["review_requests"]["published"] == []
    assert [e["what"] for e in sup.read_events(run)[0] if e["kind"] == "amcp_failed"][0] == "review-ingest"
    assert len(list((run / "supervisor" / "outbox").glob("*.json"))) == 1               # the state change waits in the outbox
    cli.share.fail = None
    assert cli.main(["tick", "--run-dir", str(run)]) == 0
    assert not list((run / "supervisor" / "outbox").glob("*.json"))
    assert [p["data"]["task_id"] for p in cli.share.published if p["kind"] == "review_request"][-1] == "t2"   # attempt 2
    # the share module itself cannot be loaded (no key on this machine): the tick still runs, without publishing
    monkeypatch.setattr(cli, "make_publishers", lambda cfg: (_ for _ in ()).throw(ValueError("no AMCP share key on this machine")))
    add_reviews(run, 2, [ok("t2")])
    assert cli.main(["tick", "--run-dir", str(run)]) == 0
    assert out_json(capsys)[-1]["waiting_for"][0]["kind"] == "open_prs"
    assert "publisher" in [e["what"] for e in sup.read_events(run)[0] if e["kind"] == "amcp_failed"]


def test_accept_remote_policy_is_off_unless_the_owner_turns_it_on(cli, tmp_path, monkeypatch, capsys):
    run = frozen_run(cli, tmp_path, [task("t1")])
    with_fake_runner(cli, monkeypatch, run)
    assert cli.main(["register", "--run-dir", str(run), "--remote-reviews", "--status-publish-hours", "0"]) == 0
    cli.main(["tick", "--run-dir", str(run)]), cli.main(["tick", "--run-dir", str(run)])
    cli.share.verdict(run, "t1")
    for path in (run / "draws" / "t1").glob("*.json"):       # the draws were gated two days ago: the review is long due
        path.write_text(json.dumps({**json.loads(path.read_text()), "gated_at": "2026-12-01T00:00:00+00:00"}))
    assert cli.main(["tick", "--run-dir", str(run)]) == 0
    capsys.readouterr()
    assert not (run / "reviews_attempt1.jsonl").exists()      # advisory: days of waiting change nothing by default
    assert cli.main(["review-ingest", "--run-dir", str(run), "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict_events_seen"] == 1
    assert cli.main(["review-ingest", "--run-dir", str(run), "--accept-remote-after-hours", "24"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [(a["task_id"], a["verdict"]) for a in out["accepted"]] == [("t1", "ok")] and out["stored"] == []
    row = json.loads((run / "reviews_attempt1.jsonl").read_text())
    assert row["source"] == "remote" and row["reviewer"] == "remote:agy"
    logged = [e for e in sup.read_events(run)[0] if e["kind"] == "remote_reviews"]
    assert [len(e["stored"]) for e in logged] == [1, 0] and logged[-1]["accepted"][0]["task_id"] == "t1"
    # the same policy from the configuration of the run: applied by the tick
    other = frozen_run(cli, tmp_path / "b", [task("t1")], name="junior_loop_L1_other")
    with_fake_runner(cli, monkeypatch, other)
    assert cli.main(["register", "--run-dir", str(other), "--remote-reviews", "--accept-remote-after-hours", "1",
                     "--status-publish-hours", "0"]) == 0
    cli.main(["tick", "--run-dir", str(other)]), cli.main(["tick", "--run-dir", str(other)])
    for path in (other / "draws" / "t1").glob("*.json"):
        path.write_text(json.dumps({**json.loads(path.read_text()), "gated_at": "2026-12-01T00:00:00+00:00"}))
    cli.share.inbox.clear()
    cli.share.verdict(other, "t1", verdict="defect", feedback="The edit changes the title too.")
    capsys.readouterr()
    assert cli.main(["tick", "--run-dir", str(other)]) == 0
    report = out_json(capsys)[-1]
    assert report["review_ingest"]["accepted"][0]["verdict"] == "defect" and report["ran"]["step"] == "attempt-2-main"


def test_review_requests_command_lists_in_a_dry_run_and_publishes_once(cli, tmp_path, monkeypatch, capsys):
    run = frozen_run(cli, tmp_path, [task("t1"), task("t2")])
    with_fake_runner(cli, monkeypatch, run)
    cli.main(["tick", "--run-dir", str(run)]), cli.main(["tick", "--run-dir", str(run)])
    capsys.readouterr()
    cli.share.published.clear()
    assert cli.main(["review-requests", "--run-dir", str(run), "--dry-run"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["dry_run"] is True and [p["key"] for p in listed["published"]] == ["a1/t1", "a1/t2"]
    assert cli.share.published == [] and not (run / rq.REQUEST_DIR).exists()
    assert cli.main(["review-requests", "--run-dir", str(run), "--max", "1"]) == 0
    assert json.loads(capsys.readouterr().out)["left"] == 1 and len(cli.share.published) == 1
    assert cli.main(["review-requests", "--run-dir", str(run)]) == 0 and len(cli.share.published) == 2
    assert cli.main(["review-requests", "--run-dir", str(run)]) == 0 and len(cli.share.published) == 2
    cli.share.fail = OSError("gcloud: command not found")
    assert cli.main(["review-ingest", "--run-dir", str(run)]) == 2 and "ERROR: OSError" in capsys.readouterr().err


# ------------------------------------------------------------------ the real effects

def test_real_launch_writes_the_log_returns_the_exit_code_and_stops_a_step_that_overruns(cli, tmp_path, monkeypatch):
    launcher = tmp_path / "launcher.sh"
    _fake_program(launcher, 'echo "step $*"\nif [ "$1" = "slow" ]; then sleep 30; fi\nexit 3\n')
    launch = cli.make_launch(launcher)
    pids: list[int] = []
    log = tmp_path / "step.log"
    assert launch(["attempt", "--attempt", "1"], log, 20.0, pids.append) == (3, False)
    assert log.read_text() == "step attempt --attempt 1\n" and len(pids) == 1 and cli.STOP["child"] is None
    monkeypatch.setattr(cli, "STOP_GRACE_S", 5.0)
    t0 = time.time()
    rc, timed_out = launch(["slow"], log, 0.5, pids.append)             # the supervisor's own time limit
    assert timed_out is True and rc == -signal.SIGTERM and time.time() - t0 < 10
    assert cli.pid_alive(pids[-1]) is False and cli.pid_alive(os.getpid()) is False     # not a runner of the junior loop
    assert cli.boot_id() and cli.now().tzinfo is not None
    # a stop of the unit while a step runs: the signal goes to the runner, the tick gets its end
    monkeypatch.setattr(subprocess.Popen, "wait", _signal_then_wait(cli), raising=True)
    rc, timed_out = launch(["slow"], log, 20.0, pids.append)
    assert (rc, timed_out) == (-signal.SIGTERM, False) and cli.STOP["signal"] == signal.SIGTERM
    # the signal came before the step could start: the step is stopped at once
    rc, timed_out = launch(["slow"], log, 20.0, pids.append)
    assert rc == -signal.SIGTERM
    cli.STOP.update(signal=None, child=None)
    cli.on_signal(signal.SIGHUP, None)                                    # no step is running: only remembered
    assert cli.STOP["signal"] == signal.SIGHUP


def _signal_then_wait(cli):
    real = subprocess.Popen.wait
    sent = []

    def wait(self, timeout=None):
        if not sent:
            sent.append(1)
            cli.on_signal(signal.SIGTERM, None)
        return real(self, timeout)

    return wait


def test_tick_all_stops_after_a_signal(cli, tmp_path, monkeypatch, capsys):
    a, b = make_run(tmp_path / "a"), make_run(tmp_path / "b", name="junior_loop_L1_b")
    fake = FakeRunner(a, cli.now)

    def launch(argv, log_path, timeout_s, started):
        cli.STOP["signal"] = signal.SIGTERM          # the unit is stopped while the first run's step runs
        return fake(argv, log_path, timeout_s, started)

    monkeypatch.setattr(cli, "make_launch", lambda launcher: launch)
    cli.main(["register", "--run-dir", str(a), "--no-amcp"]), cli.main(["register", "--run-dir", str(b), "--no-amcp"])
    capsys.readouterr()
    assert cli.main(["tick", "--all"]) == 0
    assert [r["run"] for r in out_json(capsys)] == ["junior_loop_L1"] and sup.load_state(b)["tick_count"] == 0


def test_tick_all_goes_on_after_a_run_that_cannot_be_ticked(cli, tmp_path, monkeypatch, capsys):
    a, b, c = (make_run(tmp_path / n, name=f"junior_loop_L1_{n}") for n in "abc")
    runners = {str(d.resolve()): FakeRunner(d, cli.now) for d in (a, b, c)}
    monkeypatch.setattr(cli, "make_launch", lambda launcher: lambda argv, *rest: runners[argv[2]](argv, *rest))
    for d in (a, b, c):
        assert cli.main(["register", "--run-dir", str(d), "--no-amcp"]) == 0
    (a / sup.STATE_FILE).write_text("{half a state")                 # unreadable: refused, never written over
    real = cli.tick_one
    monkeypatch.setattr(cli, "tick_one", lambda run_dir, **kw: real(run_dir, **kw) if run_dir != b.resolve()
                        else (_ for _ in ()).throw(KeyError("an unexpected error in /home/someone/x")))
    capsys.readouterr()
    assert cli.main(["tick", "--all"]) == 2
    out = capsys.readouterr()
    assert [json.loads(x)["run"] for x in out.out.strip().splitlines()] == ["junior_loop_L1_c"]      # the third run was served
    assert "REFUSED: junior_loop_L1_a" in out.err and "ERROR: junior_loop_L1_b: KeyError" in out.err and "/home/" not in out.err
    assert (a / sup.STATE_FILE).read_text() == "{half a state" and len(runners[str(c.resolve())].calls) == 1


def test_previous_boot_oom_reads_the_kernel_log_and_says_when_it_cannot(cli, monkeypatch):
    spec = importlib.util.spec_from_file_location("junior_supervisor_cli2", ROOT / "scripts" / "junior_loop_supervisor.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    calls: list[list[str]] = []
    real_reads = mod.reads_system_journal

    def answers(*results):
        queue = list(results)

        def run(cmd, **kw):
            calls.append(cmd)
            r = queue.pop(0)
            if isinstance(r, Exception):
                raise r
            return SimpleNamespace(stdout=r[0], stderr=r[1], returncode=r[2])
        return run

    monkeypatch.setattr(mod, "reads_system_journal", lambda: True)
    monkeypatch.setattr(mod.subprocess, "run", answers(("Dec 24 kernel: Out of memory: Killed process 4242 (git)\n", "", 0)))
    assert mod.previous_boot_oom() is True and calls[-1][:4] == ["journalctl", "-k", "-b", "-1"]
    monkeypatch.setattr(mod.subprocess, "run", answers(("", "", 1)))
    assert mod.previous_boot_oom() is False
    # the journal is not open to this user: an empty answer is not "no kill"; sudo -n is asked, and may refuse
    monkeypatch.setattr(mod, "reads_system_journal", lambda: False)
    monkeypatch.setattr(mod.subprocess, "run", answers(("", "sudo: a password is required\n", 1)))
    assert mod.previous_boot_oom() is None and calls[-1][:2] == ["sudo", "-n"]
    monkeypatch.setattr(mod.subprocess, "run", answers(OSError("no sudo")))
    assert mod.previous_boot_oom() is None
    monkeypatch.setattr(mod.subprocess, "run", answers(("", "", 0)))
    assert mod.previous_boot_oom() is False
    monkeypatch.setattr(mod.os, "geteuid", lambda: 0)
    assert real_reads() is True
    monkeypatch.setattr(mod.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(mod.os, "getgroups", lambda: [999999999])          # a group id with no name
    assert real_reads() is False
    assert mod.private_names(sup.Config()) == []


# ------------------------------------------------------------------ the wrapper and the units

def _wrapper(tmp_path: Path, *, systemd: str = "ok", **env_over: str):
    fake, log = tmp_path / "fakebin", tmp_path / "calls.log"
    fake.mkdir(parents=True)
    strip = 'while [ "$1" != "--" ]; do shift; done; shift; exec "$@"\n'
    if systemd == "ok":
        _fake_program(fake / "systemd-run", f'echo "systemd-run $*" >> {log}\n{strip}')
    elif systemd == "fails":
        _fake_program(fake / "systemd-run", f'echo "systemd-run $*" >> {log}\nexit 1\n')
    _fake_program(fake / "fakepython", f'echo "python $*" >> {log}\nenv | sort > {tmp_path}/env.txt\n')
    for tool in ("id", "dirname", "env", "true"):
        (fake / tool).symlink_to(shutil.which(tool))
    env = {"PATH": str(fake), "HOME": str(tmp_path / "home"), "JUNIOR_LOOP_PYTHON": str(fake / "fakepython"),
           "ANTHROPIC_API_KEY": "placeholder", "OPENAI_API_KEY": "placeholder", "SOMETHING_ELSE": "x",
           "AGORA_SHARE_TRANSPORT": "gcs", "JUNIOR_SUPERVISOR_REGISTRY": str(tmp_path / "reg.json"), "JUNIOR_LOOP_MEM": "6G",
           **env_over}
    cp = subprocess.run(["/bin/bash", str(WRAPPER), "tick", "--all"], env=env, capture_output=True, text=True, timeout=60)
    calls = log.read_text().splitlines() if log.exists() else []
    seen = dict(x.split("=", 1) for x in (tmp_path / "env.txt").read_text().splitlines()) if (tmp_path / "env.txt").exists() else {}
    return cp, calls, seen


def test_wrapper_caps_itself_and_passes_an_allowlisted_environment(tmp_path):
    cp, calls, env = _wrapper(tmp_path)
    assert cp.returncode == 0 and cp.stderr == ""
    assert calls[0] == "systemd-run --user --scope --quiet -p MemoryMax=64M -p TasksMax=16 -- true"          # the probe
    assert calls[1].startswith("systemd-run --user --scope --quiet -p MemoryMax=2G -p TasksMax=256 -- env -i HOME=")
    assert calls[2] == f"python -I {ROOT}/scripts/junior_loop_supervisor.py tick --all"
    assert not [k for k in env if "ANTHROPIC" in k or "OPENAI" in k] and "SOMETHING_ELSE" not in env
    assert env["JUNIOR_SUPERVISOR_CAP"] == "systemd-scope" and env["AGORA_SHARE_TRANSPORT"] == "gcs"
    assert env["JUNIOR_LOOP_MEM"] == "6G" and env["JUNIOR_SUPERVISOR_REGISTRY"] == str(tmp_path / "reg.json")
    assert env["PATH"] == "/usr/local/bin:/usr/bin:/bin:/snap/bin" and env["HOME"] == str(tmp_path / "home")
    assert set(env) <= {"HOME", "USER", "LANG", "TZ", "PATH", "XDG_RUNTIME_DIR", "JUNIOR_SUPERVISOR_CAP", "AGORA_SHARE_TRANSPORT",
                        "JUNIOR_SUPERVISOR_REGISTRY", "JUNIOR_LOOP_MEM", "JUNIOR_LOOP_PYTHON", "PWD", "OLDPWD", "SHLVL", "_"}


def test_wrapper_inside_the_unit_makes_no_second_scope_and_says_when_nothing_caps_it(tmp_path):
    cp, calls, env = _wrapper(tmp_path / "a", JUNIOR_SUPERVISOR_IN_UNIT="1", JUNIOR_SUPERVISOR_MEM="1G")
    assert cp.returncode == 0 and len(calls) == 1 and calls[0].startswith("python -I ")    # the unit is the capped cgroup
    assert env["JUNIOR_SUPERVISOR_CAP"] == "systemd-unit" and not [k for k in env if "ANTHROPIC" in k]
    cp, calls, env = _wrapper(tmp_path / "b", systemd="fails")
    assert cp.returncode == 0 and "the supervisor itself has NO cap" in cp.stderr and env["JUNIOR_SUPERVISOR_CAP"] == "none"
    cp, calls, env = _wrapper(tmp_path / "c", JUNIOR_SUPERVISOR_TASKS="many")
    assert cp.returncode == 2 and "JUNIOR_SUPERVISOR_TASKS must be a number" in cp.stderr and env == {}


def test_units_are_printed_by_default_and_installed_only_on_request(tmp_path):
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path / "home")}
    cp = subprocess.run(["/bin/bash", str(INSTALLER)], env=env, capture_output=True, text=True, timeout=60)
    assert cp.returncode == 0 and "# Nothing was installed." in cp.stdout and not (tmp_path / "home").exists()
    out = cp.stdout
    assert "OnBootSec=2min" in out and "OnUnitActiveSec=5min" in out and "WantedBy=timers.target" in out
    assert f"ExecStart={ROOT}/scripts/junior_loop_supervisor.sh tick --all" in out and "Type=oneshot" in out
    assert "MemoryMax=2G" in out and "TasksMax=256" in out and "Environment=JUNIOR_SUPERVISOR_IN_UNIT=1" in out
    assert "TimeoutStartSec=infinity" in out and "KillMode=mixed" in out
    assert subprocess.run(["/bin/bash", str(INSTALLER), "--print"], env=env, capture_output=True, text=True).stdout == out
    bad = subprocess.run(["/bin/bash", str(INSTALLER), "--enable"], env=env, capture_output=True, text=True)
    assert bad.returncode == 2 and "unknown argument" in bad.stderr
    assert subprocess.run(["/bin/bash", str(INSTALLER), "--help"], env=env, capture_output=True, text=True).returncode == 0
    caps = subprocess.run(["/bin/bash", str(INSTALLER)], env={**env, "JUNIOR_SUPERVISOR_MEM": "lots"}, capture_output=True, text=True)
    assert caps.returncode == 2
    nowhere = subprocess.run(["/bin/bash", str(INSTALLER), "--checkout", str(tmp_path)], env=env, capture_output=True, text=True)
    assert nowhere.returncode == 2 and "is not an executable file" in nowhere.stderr

    # --install, with fake systemctl and loginctl and a HOME in the temp directory: nothing real is touched
    log = tmp_path / "calls.log"
    _fake_program(tmp_path / "systemctl", f'echo "systemctl $*" >> {log}\n')
    _fake_program(tmp_path / "loginctl", 'echo "Linger=yes"\n')
    fake = {**env, "SYSTEMCTL": str(tmp_path / "systemctl"), "LOGINCTL": str(tmp_path / "loginctl"), "JUNIOR_SUPERVISOR_MEM": "3G"}
    cp = subprocess.run(["/bin/bash", str(INSTALLER), "--install"], env=fake, capture_output=True, text=True, timeout=60)
    assert cp.returncode == 0 and "lingering is enabled (Linger=yes)" in cp.stdout and cp.stderr == ""
    units = tmp_path / "home" / ".config" / "systemd" / "user"
    assert sorted(p.name for p in units.iterdir()) == ["junior-loop-supervisor.service", "junior-loop-supervisor.timer"]
    assert "MemoryMax=3G" in (units / "junior-loop-supervisor.service").read_text()
    assert log.read_text().splitlines() == ["systemctl --user daemon-reload",
                                            "systemctl --user enable --now junior-loop-supervisor.timer"]
    _fake_program(tmp_path / "loginctl", 'echo "Linger=no"\n')
    cp = subprocess.run(["/bin/bash", str(INSTALLER), "--install"], env=fake, capture_output=True, text=True, timeout=60)
    assert cp.returncode == 0 and "WARNING: lingering is not enabled (Linger=no)" in cp.stderr and "enable-linger" in cp.stderr


# ------------------------------------------------------------------ one loop through the REAL runner

def test_supervisor_drives_the_real_runner_to_a_sealed_and_merged_loop(tmp_path, runner, monkeypatch, capsys, cli):
    """The supervisor's reading of a run directory, against the files the real runner writes: a tiny loop
    (three main tasks, one anchor) from selfcheck to DONE, with a scripted model and a fake ``gh``."""
    toy = Toy(tmp_path, runner, ["readme", "subtest", "docstring", "guide"], monkeypatch)
    assert toy.freeze() == 0
    answers = {1: tmp_path / "a1.json", 2: tmp_path / "a2.json"}
    answers[1].write_text(json.dumps([README_GOOD, SUB_VACUOUS, DOC_BAD, GUIDE_GOOD]))

    def launch(argv, log_path, timeout_s, started):
        started(os.getpid())
        extra = []
        if argv[0] == "attempt":
            n = int(argv[argv.index("--attempt") + 1])
            answers[2].write_text(json.dumps([SUB_GOOD, DOC_BAD]))
            extra = ["--no-gpu", "--fake-responses", str(answers[n]), "--k", "1"]
            if argv[argv.index("--only") + 1] == "anchor":
                answers[1].write_text(json.dumps([GUIDE_GOOD]))
        rc = runner.main([*argv, *extra])
        Path(log_path).write_text(capsys.readouterr().err[-2000:])
        return rc, False

    monkeypatch.setattr(cli, "make_launch", lambda launcher: launch)
    # one clock for the supervisor and the runner, which the test can move forward
    shift = {"minutes": 0.0}
    real_now = cli.now

    def moved_now():
        return real_now() + dt.timedelta(minutes=shift["minutes"])

    monkeypatch.setattr(cli, "now", moved_now)
    monkeypatch.setattr(runner, "now", moved_now)
    runner_args = {"common": ["--cache", str(toy.cache), "--remote-base", str(toy.base), "--allow-local-remote"], "sandbox": PY}
    assert cli.main(["register", "--run-dir", str(toy.run_dir), "--prs", "open", "--private-names-file", str(toy.names_file),
                     "--no-amcp", "--set", "runner_args=" + json.dumps(runner_args),
                     "--set", "collect_minutes=0", "--set", "merge_minutes=0", "--set", "collect_idle_minutes=0"]) == 0
    capsys.readouterr()

    def tick():
        assert cli.main(["tick", "--run-dir", str(toy.run_dir)]) == 0
        return json.loads(capsys.readouterr().out.strip().splitlines()[-1])

    assert tick()["ran"]["step"] == "selfcheck"
    r = tick()
    assert r["ran"] == {"step": "attempt-1-main", "rc": 0, "outcome": "ok", "log": r["ran"]["log"]}
    assert r["state"] == "WAITING_FRONTIER" and r["waiting_for"][0]["task_ids"] == ["readme", "subtest", "docstring"]
    # the packet for a remote reviewer is the runner's own review file, plus the rubric
    view = sup.RunView(toy.run_dir)
    task_, _, sel = rq.pending_reviews(view)[0]
    packet = rq.build_packet(view, task_, 1, sel)
    assert packet["text"].startswith((toy.run_dir / "reviews" / "attempt1" / "readme.md").read_text().rstrip())
    hidden = rq.build_packet(view, view.by_id["docstring"], 1, view.selection("docstring", 1))
    assert hidden["ok"] and "HIDDEN_ACCEPTANCE_MARKER" not in hidden["text"]
    fb = "It does not pass yet. Read the guide again and keep the edit small."
    toy.review(1, [{"task_id": "readme", "candidate": 0, **OK},
                   {"task_id": "subtest", "candidate": None, "verdict": "defect", "description_true": None, "feedback": fb},
                   {"task_id": "docstring", "candidate": None, "verdict": "defect", "description_true": None, "feedback": fb}])
    assert tick()["ran"]["step"] == "attempt-2-main"
    with (toy.run_dir / "reviews_attempt2.jsonl").open("a") as fh:
        fh.write(json.dumps({"task_id": "subtest", "attempt": 2, "candidate": 0, "reviewer": "claude-code", "feedback": "",
                             "reviewed_at": jl.iso_utc(cli.now()), **OK}) + "\n")
    # docstring failed twice (no candidate at the second try): escalation; the anchor run waits for the reference
    r = tick()
    assert r["ran"]["step"] == "prs" and sorted(w["kind"] for w in r["waiting_for"]) == ["anchor_reference", "escalation"]
    assert toy.branches() == ["agora/junior/L1-readme", "agora/junior/L1-subtest"]
    patches = tmp_path / "patches"
    patches.mkdir()
    (patches / "guide.proposal").write_text(GUIDE_GOOD)
    assert toy.cli("frontier", "--patches", str(patches), "--only", "anchor", *PY) == 0     # the frontier's own step
    assert cli.main(["ack", "escalation-closed", "--run-dir", str(toy.run_dir), "--by", "claude-code-control"]) == 0
    capsys.readouterr()
    seen = []
    for _ in range(6):
        r = tick()
        seen.append(r["ran"]["step"] if r["ran"] else None)
        if seen[-1] == "attempt-1-anchor":
            with (toy.run_dir / "reviews_attempt1.jsonl").open("a") as fh:
                fh.write(json.dumps({"task_id": "guide", "attempt": 1, "candidate": 0, "reviewer": "claude-code",
                                     "feedback": "", "reviewed_at": jl.iso_utc(cli.now()), **OK}) + "\n")
        if seen[-1] == "seal":
            break
    # the anchor run, then the first reading of the PRs' CI, then the seal: each once
    assert seen == ["attempt-1-anchor", "collect", "seal"]
    receipt = json.loads((toy.run_dir / "receipt_loop1.json").read_text())
    assert jl.seal_is_valid(receipt) and receipt["metrics"]["all"]["direct"] == 1 and receipt["metrics"]["all"]["corrected"] == 1
    assert (toy.run_dir / "training_export" / "manifest.json").exists()                 # seal --export-training
    assert len(toy.gh.prs) == 2 and not any(c[1:3] == ["pr", "merge"] for c in toy.gh.calls)   # no merge without a merge review

    # merge reviews by the control center, for the head of each PR; then one merge per call (one repository)
    for tid in ("readme", "subtest"):
        rec = json.loads((toy.run_dir / "prs" / f"{tid}.json").read_text())
        with (toy.run_dir / "reviews_merge.jsonl").open("a") as fh:
            fh.write(json.dumps({"task_id": tid, "verdict": "ok", "head_sha": rec["head_sha"], "reviewer": "claude-code",
                                 "reviewed_at": jl.iso_utc(cli.now() + dt.timedelta(minutes=1))}) + "\n")
    states = [tick() for _ in range(5)]
    merges = [c for c in toy.gh.calls if c[1:3] == ["pr", "merge"]]
    assert len(merges) == 2 and all("--match-head-commit" in c and "--admin" not in c for c in merges)
    assert [(r["ran"] or {}).get("step") for r in states].count("merge-reviewed") == 2
    # merged, and the default branch was read seconds after the merges: not final yet, the supervisor keeps polling
    assert states[-1]["state"] != "DONE" and states[-1]["ran"]["step"] == "collect"
    shift["minutes"] = 15                     # a quarter of an hour later the reading of the default branch is taken as final
    assert tick()["ran"]["step"] == "collect"
    r = tick()
    assert r["state"] == "DONE" and r["ran"] is None and tick()["ran"] is None
    final = sup.RunView(toy.run_dir)
    assert all(final.facts()[t].pr["merged"] for t in ("readme", "subtest")) and len(toy.gh.prs) == 2    # never a third PR
    assert [e["kind"] for e in sup.read_events(toy.run_dir)[0]].count("step_start") == len(
        [e for e in sup.read_events(toy.run_dir)[0] if e["kind"] == "step_end"])
    assert jl.check_chain(sup.read_events(toy.run_dir)[0])
    status = (toy.run_dir / "STATUS.md").read_text()
    assert "direct 1, corrected 1, frontier 0, failed 1" in status and "opened 2, merged 2" in status
    assert str(tmp_path) not in status

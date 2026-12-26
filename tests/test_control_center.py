"""Control-center tools (``agora_control.control_center``), each with fakes: no ``gh``, no session, no network."""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

import pytest

import junior_loop_fakes as fk
from agora_control import junior_loop as jl
from agora_control.control_center import (cli, common, diffs, frontier_rows, hand_merge, known_failures, night_reviewer,
                                          policy, reviews, strict_updates)
from agora_control.control_center.gh import Gh, GhError

ROOT = Path(__file__).resolve().parents[1]
T0 = fk.T0
AUTH = common.Authorisation("owner", T0 + dt.timedelta(days=2))
H1, H2 = "1" * 40, "2" * 40


class FakeGh:
    """Duck-typed ``Gh``: ``handler(args)`` returns an object (JSON), a text, or ``(rc, out, err)``."""

    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def call(self, *args):
        self.calls.append(list(args))
        res = self.handler(list(args))
        if isinstance(res, tuple):
            return res
        return 0, res if isinstance(res, str) else json.dumps(res), ""

    def json(self, *args):
        rc, out, err = self.call(*args)
        if rc:
            raise GhError(err)
        return json.loads(out)


def patch_of(lines):
    return "@@ -1,2 +1,2 @@\n" + "\n".join(lines)


# ------------------------------------------------------------------ diffs

GIT_DIFF = """diff --git a/README.md b/README.md
index 1..2 100644
--- a/README.md
+++ b/README.md
@@ -1 +1 @@
-Hello teh world
+Hello the world
diff --git a/new.py b/new.py
new file mode 100644
--- /dev/null
+++ b/new.py
@@ -0,0 +1 @@
+x = 1
diff --git a/old.py b/old.py
deleted file mode 100644
--- a/old.py
+++ /dev/null
@@ -1 +0,0 @@
-y = 2
diff --git a/a.txt b/b.txt
similarity index 90%
rename from a.txt
rename to b.txt
--- a/a.txt
+++ b/b.txt
@@ -3 +3 @@
-k
+K
diff --git a/img.png b/img.png
Binary files differ
"""


def test_unified_diff_files_reads_status_names_and_patches():
    files = diffs.unified_diff_files(GIT_DIFF)
    assert [(f["filename"], f["status"]) for f in files] == [
        ("README.md", "modified"), ("new.py", "added"), ("old.py", "removed"), ("b.txt", "renamed"), ("img.png", "modified")]
    assert files[0]["patch"] == "@@ -1 +1 @@\n-Hello teh world\n+Hello the world"
    assert files[3]["previous_filename"] == "a.txt" and "patch" not in files[4]


def test_same_change_compares_changed_lines_per_file_and_is_never_equal_when_not_comparable():
    a = [{"filename": "x.lean", "status": "modified", "patch": "@@ -1,2 +1,1 @@\n-- old comment\n theorem t"}]
    moved = [{"filename": "x.lean", "status": "modified", "patch": "@@ -9,2 +9,1 @@\n-- old comment\n theorem t"}]
    assert diffs.same_change(a, moved) is True  # only the hunk line numbers differ
    context = [{"filename": "x.lean", "status": "modified", "patch": "@@ -4,2 +4,1 @@\n-- old comment\n theorem u"}]
    assert diffs.same_change(a, context) is True  # the base changed a context line: the change is the same
    reordered = [{"filename": "x.lean", "status": "modified", "patch": "@@ -1,3 +1,3 @@\n+b\n-a"}]
    assert diffs.same_change([{**reordered[0], "patch": "@@ -1,3 +1,3 @@\n-a\n+b"}], reordered) is False  # order kept
    # the line "--- old comment" (a removed Lean comment) is a change: the live tools dropped it
    without = [{"filename": "x.lean", "status": "modified", "patch": "@@ -1,1 +1,1 @@\n theorem t"}]
    assert diffs.same_change(a, without) is False
    other_file = [{**a[0], "filename": "y.lean"}]
    assert diffs.same_change(a, other_file) is False
    for bad in (None, [], [{"filename": "x.lean", "status": "modified"}], "text"):
        assert diffs.same_change(a, bad) is None and diffs.same_change(bad, a) is None


def test_review_probes_of_the_diff_rule():
    """Probes p3 and p4 of the review of PR #56."""
    ref = ("diff --git a/A.lean b/A.lean\nindex 1..2 100644\n--- a/A.lean\n+++ b/A.lean\n@@ -1,3 +1,2 @@\n theorem t\n"
           "--- old comment\n+-- new comment\n@@ -10,2 +9,2 @@\n--- a/fake\n+++ b/fake\n"
           "diff --git a/old.py b/new.py\nsimilarity index 90%\nrename from old.py\nrename to new.py\n--- a/old.py\n"
           "+++ b/new.py\n@@ -1 +1 @@\n-x\n+y\n"
           "diff --git a/img.png b/img.png\nBinary files a/img.png and b/img.png differ\n")
    files = diffs.unified_diff_files(ref)
    assert [(f["filename"], f["status"], "patch" in f) for f in files] == [
        ("A.lean", "modified", True), ("new.py", "renamed", True), ("img.png", "modified", False)]
    gh = [{"filename": "A.lean", "status": "modified",
           "patch": "@@ -1,3 +1,2 @@\n theorem t\n--- old comment\n+-- new comment\n@@ -10,2 +9,2 @@\n--- a/fake\n+++ b/fake"},
          {"filename": "new.py", "status": "renamed", "previous_filename": "old.py", "patch": "@@ -1 +1 @@\n-x\n+y"}]
    text = [f for f in files if f["filename"] != "img.png"]
    assert diffs.same_change(gh, files) is None and diffs.same_change(gh, text) is True
    dropped = [dict(gh[0], patch=gh[0]["patch"].replace("--- old comment\n", "")), gh[1]]
    assert diffs.same_change(dropped, text) is False  # the removed "-- old comment" line is a change
    assert diffs.same_change([], []) is None and diffs.same_change(None, gh) is None
    a = [{"filename": "x.lean", "status": "modified", "patch": "@@ -1 +1 @@\n+a\u2028b"}]
    b = [{"filename": "x.lean", "status": "modified", "patch": "@@ -1 +1 @@\n+a\u2028c"}]
    assert diffs.same_change(a, b) is False  # N1: a line is split on newlines only, never on U+2028


# ------------------------------------------------------------------ append and claim

def attempt_run(tmp_path):
    run = fk.make_run(tmp_path, [fk.task("m1"), fk.task("m2")])
    tasks = {t.id: t for t in jl.load_tasks(run / "tasks.frozen.jsonl")[0]}
    (run / "reviews_attempt1.template.jsonl").write_text(
        "".join(json.dumps(jl.review_template_row(tasks[t], 1, 0)) + "\n" for t in ("m1", "m2")))
    return run


def row(tid, **over):
    return json.dumps({"task_id": tid, "attempt": 1, "candidate": 0, "verdict": "ok", "description_true": True,
                       "feedback": "", "reviewer": "night-reviewer-claude", "reviewed_at": jl.iso_utc(T0), **over})


def test_append_attempt_rows_checks_every_rule_and_writes_all_or_nothing(tmp_path):
    run = attempt_run(tmp_path)
    res = reviews.append_rows(run, "attempt1", [row("m1")], check_only=True)
    assert res["written"] == 0 and not (run / "reviews_attempt1.jsonl").exists() and "this package" in res["harness"]
    assert reviews.append_rows(run, "attempt1", [row("m1")])["written"] == 1
    for bad, match in (([row("m1")], "already reviewed"), ([row("zz")], "not in the template"),
                       ([row("m2", candidate=1)], "candidate 1 != template 0"),
                       ([json.dumps({"task_id": "m2"})], "lacks template keys"),
                       ([row("m2", attempt=2)], "attempt"),
                       ([row("m2", verdict="ok", description_true=False)], "false description"),
                       ([row("m2", verdict="defect", feedback="")], "needs feedback"),
                       ([row("m2"), row("m2")], "already reviewed"), ([], "no rows")):
        with pytest.raises(reviews.RefusedRows, match=match):
            reviews.append_rows(run, "attempt1", bad)
    assert len((run / "reviews_attempt1.jsonl").read_text().splitlines()) == 1  # nothing more was written
    (run / "reviews_attempt1.jsonl").write_text(row("m1"))  # no final newline: the next row starts on its own line
    reviews.append_rows(run, "attempt1", [row("m2")])
    assert len(jl.parse_reviews_text((run / "reviews_attempt1.jsonl").read_text(), 1)) == 2
    with pytest.raises(ValueError, match="unknown review kind"):
        reviews.target_file(run, "attempt3")


def merge_row(tid="m1", head=H1, **over):
    return json.dumps({"task_id": tid, "verdict": "ok", "head_sha": head, "reviewed_at": jl.iso_utc(T0),
                       "reviewer": "claude-code", "notes": "", **over})


def test_append_merge_rows(tmp_path):
    run = attempt_run(tmp_path)
    reviews.append_rows(run, "merge", [merge_row()], harness_src=None)
    with pytest.raises(reviews.RefusedRows, match="merge reviews line"):
        reviews.append_rows(run, "merge", [merge_row(head="short")])
    assert len(common.merge_reviews(run)) == 1


def frozen_checkout(tmp_path, rule):
    """A checkout whose harness refuses every merge row with ``rule``: the rows must be checked by it."""
    src = tmp_path / "frozen" / "src" / "agora_control"
    src.mkdir(parents=True)
    (src / "__init__.py").write_text("")
    (src / "junior_loop.py").write_text(
        "class ReviewError(ValueError):\n    '''refused'''\n\n\n"
        f"def parse_merge_reviews_text(text):\n    raise ReviewError({rule!r})\n")
    (tmp_path / "frozen" / "scripts").mkdir()
    return tmp_path / "frozen"


def test_rows_are_checked_by_the_frozen_harness_of_the_run(tmp_path):
    run = attempt_run(tmp_path)
    checkout = frozen_checkout(tmp_path, "frozen rule of the run")
    (run / "supervisor_config.json").write_text(json.dumps({"launcher": str(checkout / "scripts" / "run_junior_pr_loop.sh")}))
    assert reviews.frozen_harness_src(run) == checkout / "src"
    with pytest.raises(reviews.RefusedRows, match="frozen rule of the run"):
        reviews.append_rows(run, "merge", [merge_row()])
    assert reviews.append_rows(run, "merge", [merge_row()], harness_src=None)["written"] == 1  # this package's rule
    # the lock's keys are read too; a folder without the harness is skipped
    (run / "supervisor_config.json").write_text(json.dumps({"launcher": str(tmp_path / "nowhere" / "x" / "y.sh")}))
    lock = json.loads((run / "tasks.lock.json").read_text())
    (run / "tasks.lock.json").write_text(json.dumps({**lock, "checkout": str(checkout)}))
    assert reviews.frozen_harness_src(run) == checkout / "src"
    (run / "supervisor_config.json").write_text("{broken")
    assert reviews.frozen_harness_src(run) == checkout / "src"
    # a harness that cannot run says so, and nothing is written
    (checkout / "src" / "agora_control" / "junior_loop.py").write_text("import nothing_here\n")
    with pytest.raises(reviews.RefusedRows, match="could not check the rows"):
        reviews.append_rows(run, "merge", [merge_row("m2")])


def test_review_validator_script_usage(capsys):
    from agora_control.control_center import reviews_validate
    assert reviews_validate.main(["--wrong"]) == 2 and "usage" in capsys.readouterr().out


def test_review_claim(tmp_path):
    f = tmp_path / "nr" / "review_claim.json"
    assert reviews.claim_status(f) is None
    taken, c = reviews.claim_take(f, "control-center", 60, "reviews", now=T0)
    assert taken and c["until"] == jl.iso_utc(T0 + dt.timedelta(minutes=60))
    taken, c = reviews.claim_take(f, "night-reviewer", 60, now=T0 + dt.timedelta(minutes=5))
    assert not taken and c["holder"] == "control-center"
    assert reviews.claim_take(f, "control-center", 90, now=T0 + dt.timedelta(minutes=5))[0]  # renewal
    assert not reviews.claim_release(f, "night-reviewer", now=T0) and f.exists()
    assert reviews.claim_status(f, now=T0 + dt.timedelta(hours=3)) is None  # expired: free
    assert reviews.claim_take(f, "night-reviewer", 30, now=T0 + dt.timedelta(hours=3))[0]
    assert reviews.claim_release(f, "night-reviewer", now=T0 + dt.timedelta(hours=3)) and not f.exists()
    with pytest.raises(ValueError):
        reviews.claim_take(f, " ", 10)
    f.write_text("not json")
    assert reviews.claim_status(f) is None


# ------------------------------------------------------------------ night reviewer

def nr_config(tmp_path, **over):
    base = dict(control_dir=tmp_path / "ctl", supervisor=tmp_path / "sup" / "scripts" / "junior_loop_supervisor.sh",
                claude="claude", workdir=tmp_path / "loops", authorised_until=T0 + dt.timedelta(days=2),
                authorised_by="owner", ops_dir=tmp_path / "ops", python="py", append_tool="py cc.py append-reviews")
    base.update(over)
    return night_reviewer.Config(**base)


ITEMS = [{"kind": "merge_review", "who": "frontier", "text": "merge review", "n": 1, "task_ids": ["m1"]}]


def test_pending_decision_rules(tmp_path):
    cfg = nr_config(tmp_path)
    state: dict = {}
    ticks = {"/r1": {"state": "WAITING_FRONTIER", "waiting_for": ITEMS},
             "/r2": {"state": "NEEDS_HUMAN", "waiting_for": ITEMS}, "/r3": {"state": "READY", "waiting_for": []},
             "/r4": None}
    tick = ticks.get
    d = night_reviewer.pending_decision(state, list(ticks), tick, T0, cfg)
    assert not d["due"] and "pending 0 of 30 min" in d["why"] and "NEEDS_HUMAN" in state["runs"]["/r2"]["note"]
    d = night_reviewer.pending_decision(state, list(ticks), tick, T0 + dt.timedelta(minutes=31), cfg)
    assert d["due"] and d["run_dir"] == "/r1" and d["key"] == night_reviewer.pending_set_key(ITEMS)
    for i in range(2):
        night_reviewer.record_launch(state, d["key"], "/r1", T0 + dt.timedelta(minutes=31 + i))
    d = night_reviewer.pending_decision(state, list(ticks), tick, T0 + dt.timedelta(minutes=40), cfg)
    assert not d["due"] and "2 launch(es) already" in d["why"]
    state["launches"] += [{"at": jl.iso_utc(T0 + dt.timedelta(minutes=35)), "key": f"k{i}"} for i in range(6)]
    d = night_reviewer.pending_decision(state, list(ticks), tick, T0 + dt.timedelta(minutes=40), cfg)
    assert "8 launches in 24 h" in d["why"]
    d = night_reviewer.pending_decision(state, list(ticks), tick, T0 + dt.timedelta(hours=25), cfg)
    assert d["due"] and state["launches"] == []  # launches older than 24 h no longer count
    ticks["/r1"] = {"state": "READY", "waiting_for": []}
    assert night_reviewer.pending_decision(state, ["/r1"], ticks.get, T0, cfg) == {
        "due": False, "why": "no frontier review work pending"}
    assert state["runs"]["/r1"] == {}


def test_templates_render_without_machine_paths(tmp_path):
    cfg = nr_config(tmp_path, kill3_status="Loop 1 stood at 19 false descriptions of 99.")
    values = night_reviewer.prompt_values(cfg, "/runs/L2", tmp_path / "w", ITEMS, "/users/me")
    prompt = night_reviewer.render(night_reviewer.PROMPT_TEMPLATE.read_text(), values)
    settings = json.loads(night_reviewer.render(night_reviewer.SETTINGS_TEMPLATE.read_text(), values))
    assert "/runs/L2" in prompt and "19 false descriptions" in prompt and "STOP_MERGING in the run directory" in prompt
    assert f"Edit(/{cfg.control_dir}/verified_runs/**)" in settings["permissions"]["deny"]
    assert "Edit(//users/me/.claude/**)" in settings["permissions"]["deny"]
    record = night_reviewer.prompt_values(nr_config(tmp_path, kill3_mode="record"), "/r", tmp_path, [], "/h")
    assert "keep merging" in record["KILL3_RULE"]
    with pytest.raises(ValueError, match=r"\{MISSING\}"):
        night_reviewer.render("a {MISSING} b", {})
    for f in (night_reviewer.PROMPT_TEMPLATE, night_reviewer.SETTINGS_TEMPLATE):
        text = f.read_text()
        assert "/home/" not in text and "/mnt/" not in text and not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)


def test_config_checks(tmp_path):
    for over, match in (({"kill3_mode": "x"}, "kill3_mode"), ({"authorised_by": " "}, "authorised_by"),
                        ({"budget_usd": 0}, "budget_usd"), ({"claim_minutes": 100}, "claim_minutes")):
        with pytest.raises(ValueError, match=match):
            night_reviewer.check_config(nr_config(tmp_path, **over))
    assert nr_config(tmp_path).claim_file == tmp_path / "ctl" / "maintenance" / "night_reviewer" / "review_claim.json"


def test_tamper_check_and_journal_lines(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "reviews_merge.jsonl").write_text("a\n")
    before = night_reviewer.review_snapshot(run)
    (run / "reviews_merge.jsonl").write_text("a\nb\n")  # appended: fine
    assert night_reviewer.tampered(run, before) == []
    (run / "reviews_merge.jsonl").write_text("x\nb\n")
    assert night_reviewer.tampered(run, before) == ["reviews_merge.jsonl"]
    (run / "reviews_merge.jsonl").unlink()
    assert night_reviewer.tampered(run, before) == ["reviews_merge.jsonl"]
    text = "## x\nFALSE DESCRIPTION: RS-M03\nKILL CRITERION 3: LM-T04.\n  FALSE DESCRIPTION: indented\nFALSE DESCRIPTION: RS-M03\n"
    assert night_reviewer.false_description_ids(text) == ["RS-M03", "LM-T04"]
    assert night_reviewer.false_description_ids("nothing\nFALSE DESCRIPTION:\n") == []
    assert "cost_usd=1.50" in night_reviewer.session_summary('{"is_error": false, "total_cost_usd": 1.5}')
    assert night_reviewer.session_summary("") == "no JSON result (IndexError)"


def nr_effects(tmp_path, ticks, journal_line="", tamper=False, calls=None):
    calls = [] if calls is None else calls

    def launch(argv, cwd, out_f, err_f, timeout_s):
        calls.append((argv, cwd, timeout_s))
        out_f.write_text(json.dumps({"is_error": False, "num_turns": 3, "total_cost_usd": 2.0}))
        nr = tmp_path / "ctl" / "maintenance" / "night_reviewer"
        with (nr / "JOURNAL.md").open("a") as fh:
            fh.write(f"## t night reviewer\n{journal_line}\n")
        if tamper:
            (Path(ticks_run(ticks)) / "reviews_merge.jsonl").write_text("changed\n")
        return 0

    return night_reviewer.Effects(now=lambda: T0 + dt.timedelta(minutes=45), runs=lambda: list(ticks), tick=ticks.get,
                                  launch=launch, home=lambda: tmp_path / "home")


def ticks_run(ticks):
    return next(iter(ticks))


def nr_run(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "reviews_merge.jsonl").write_text(merge_row() + "\n")
    return run


def test_night_reviewer_launches_once_due_and_checks_after(tmp_path):
    run = nr_run(tmp_path)
    ticks = {str(run): {"state": "WAITING_FRONTIER", "waiting_for": ITEMS}}
    cfg = nr_config(tmp_path)
    nr = cfg.nr_dir
    nr.mkdir(parents=True)
    (nr / "state.json").write_text(json.dumps({"runs": {str(run): {"since": jl.iso_utc(T0)}}, "launches": []}))
    calls: list = []
    res = night_reviewer.run_once(cfg, nr_effects(tmp_path, ticks, calls=calls))
    assert res["launched"] and res["rc"] == 0 and "cost_usd=2.00" in res["summary"] and "kill3" not in res
    argv, cwd, timeout_s = calls[0]
    assert argv[0] == "claude" and "--max-budget-usd" in argv and argv[argv.index("--max-budget-usd") + 1] == "30"
    assert cwd == cfg.workdir and timeout_s == 140 * 60
    work = Path(res["work"])
    assert str(run) in (work / "prompt.md").read_text() and json.loads((work / "settings.json").read_text())
    assert reviews.claim_status(cfg.claim_file) is None  # released after the session
    assert len(json.loads((nr / "state.json").read_text())["launches"]) == 1
    assert "tamper check: earlier rows unchanged" in (nr / "night_reviewer.log").read_text()


def kill3_rig(tmp_path):
    """A run with 10 reviewed candidates, one of them with a false description (10 %)."""
    rig = fk.Rig(tmp_path, [fk.task(f"t{i}") for i in range(10)])
    rig.configure(prs="skip")
    rig.tick(), rig.tick()
    false = {"verdict": "defect", "description_true": False, "candidate": 0, "feedback": "The description is false."}
    fk.add_reviews(rig.run, 1, [{"task_id": "t0", **false}] + [fk.ok(f"t{i}") for i in range(1, 10)])
    return rig


def test_kill3_status_counts_merge_findings_with_the_attempt_reviews(tmp_path):
    rig = kill3_rig(tmp_path)
    base = night_reviewer.kill3_status(rig.run, [])
    assert (base["reviewed"], base["false"], base["crossed"]) == (10, 1, False)
    one = night_reviewer.kill3_status(rig.run, ["t1", "t0", "nope"])  # t0 already counted; an unknown id is not
    assert (one["false"], one["from_merge_review"], one["crossed"]) == (2, ["t1"], False)  # 20 %: not above
    two = night_reviewer.kill3_status(rig.run, ["t1", "t2"])
    assert (two["false"], two["crossed"]) == (3, True)


def test_night_reviewer_kill3_stops_only_above_the_line(tmp_path):
    rig = kill3_rig(tmp_path / "r")
    run = rig.run
    ticks = {str(run): {"state": "WAITING_FRONTIER", "waiting_for": ITEMS}}
    nr = tmp_path / "ctl" / "maintenance" / "night_reviewer"

    def due():
        nr.mkdir(parents=True, exist_ok=True)
        (nr / "state.json").write_text(json.dumps({"runs": {str(run): {"since": jl.iso_utc(T0)}}}))

    due()
    res = night_reviewer.run_once(nr_config(tmp_path), nr_effects(tmp_path, ticks, "FALSE DESCRIPTION: t1"))
    assert res["false_descriptions"] == ["t1"] and not res["kill3_status"]["crossed"] and "kill3" not in res
    assert not (run / "STOP_MERGING").exists()  # the first finding of a loop is no stop: 2 of 10 is not above 20 %
    res = night_reviewer.run_once(nr_config(tmp_path), nr_effects(tmp_path, ticks, "FALSE DESCRIPTION: t2"),
                                  test_run=(str(run), ITEMS))
    assert res["kill3_status"]["crossed"] and not (run / "STOP_MERGING").exists()  # a test run: no stop, not stored
    due()
    res = night_reviewer.run_once(nr_config(tmp_path, kill3_mode="record"),
                                  nr_effects(tmp_path, ticks, "FALSE DESCRIPTION: t2"))
    assert "3 false descriptions of 10" in res["kill3"] and not (run / "STOP_MERGING").exists()
    assert "recorded for the report" in (nr / "JOURNAL.md").read_text()
    due()
    res = night_reviewer.run_once(nr_config(tmp_path), nr_effects(tmp_path, ticks, "FALSE DESCRIPTION: t3"))
    assert "4 false descriptions of 10" in res["kill3"] and "KILL CRITERION 3" in (run / "STOP_MERGING").read_text()
    assert json.loads((nr / night_reviewer.FINDINGS_FILE).read_text())[str(run)] == ["t1", "t2", "t3"]
    (run / "tasks.lock.json").write_text("{broken")
    due()
    res = night_reviewer.run_once(nr_config(tmp_path), nr_effects(tmp_path, ticks, "FALSE DESCRIPTION: t4"))
    assert res["kill3_status"]["crossed"] is None or "error" in res["kill3_status"] or res["kill3_status"]["reviewed"] == 0


def test_night_reviewer_tamper_alert_stops_merging(tmp_path):
    run = nr_run(tmp_path)
    ticks = {str(run): {"state": "WAITING_FRONTIER", "waiting_for": ITEMS}}
    res = night_reviewer.run_once(nr_config(tmp_path), nr_effects(tmp_path, ticks, tamper=True), test_run=(str(run), ITEMS))
    assert res["tampered"] == ["reviews_merge.jsonl"]
    assert "ALERT (wrapper)" in (tmp_path / "ctl" / "maintenance" / "night_reviewer" / "JOURNAL.md").read_text()
    assert "were changed in reviews_merge.jsonl" in (run / "STOP_MERGING").read_text()


def test_night_reviewer_rows_must_come_from_the_append_tool(tmp_path):
    run = nr_run(tmp_path)
    ticks = {str(run): {"state": "WAITING_FRONTIER", "waiting_for": ITEMS}}

    def effects(write):
        fx = nr_effects(tmp_path, ticks)
        launch = fx.launch

        def session(argv, cwd, out_f, err_f, timeout_s):
            write()
            return launch(argv, cwd, out_f, err_f, timeout_s)
        fx.launch = session
        return fx

    tool = lambda: reviews.append_rows(run, "merge", [merge_row("m2", H2)], harness_src=None)  # noqa: E731
    res = night_reviewer.run_once(nr_config(tmp_path), effects(tool), test_run=(str(run), ITEMS))
    assert "tampered" not in res and not (run / "STOP_MERGING").exists()
    assert "every new row appended by the append tool" in (night_reviewer.Config.nr_dir.fget(nr_config(tmp_path)) /
                                                          "night_reviewer.log").read_text()

    def by_hand():
        with (run / "reviews_merge.jsonl").open("a") as fh:
            fh.write(merge_row("m3", H2) + "\n")
    res = night_reviewer.run_once(nr_config(tmp_path), effects(by_hand), test_run=(str(run), ITEMS))
    assert res["tampered"] == ["reviews_merge.jsonl"]
    assert "appended without the append tool" in (run / "STOP_MERGING").read_text()
    (run / reviews.LEDGER_NAME).write_text("not json\n")
    assert night_reviewer.unledgered(run, {}, 0) == ["(append ledger unreadable)"]


def test_night_reviewer_settings_deny_the_ways_to_write_or_merge():
    values = night_reviewer.prompt_values(nr_config(Path("/c")), "/r", Path("/w"), [], "/h")
    deny = json.loads(night_reviewer.render(night_reviewer.SETTINGS_TEMPLATE.read_text(), values))["permissions"]["deny"]
    for rule in ("Bash(gh api *-X*)", "Bash(gh api *--method*)", "Bash(gh api */merge*)", "Bash(git * push*)",
                 "Bash(git push*)", "Bash(*junior_loop_supervisor* ack*)", "Bash(*junior_loop_supervisor* resume*)",
                 "Bash(*junior_loop_supervisor* register*)", "Bash(*run_junior_pr_loop*)",
                 "Bash(*control_center.py hand-merge-no-ci*)", "Bash(*control_center.py known-failure-stop*)",
                 "Bash(*>*verified_runs*)", "Write(//c/ctl/verified_runs/**)", "Edit(//c/ctl/verified_runs/**)"):
        assert rule in deny, rule
    assert not any("append-reviews" in r for r in deny)  # the one write path the session has


def test_night_reviewer_does_nothing_when_off_ended_not_due_or_claimed(tmp_path):
    run = nr_run(tmp_path)
    ticks = {str(run): {"state": "WAITING_FRONTIER", "waiting_for": ITEMS}}
    cfg = nr_config(tmp_path)
    (tmp_path / "ops").mkdir()
    (tmp_path / "ops" / "NO_NIGHT_REVIEWER").write_text("")
    assert night_reviewer.run_once(cfg, nr_effects(tmp_path, ticks))["why"] == "NO_NIGHT_REVIEWER present"
    (tmp_path / "ops" / "NO_NIGHT_REVIEWER").unlink()
    ended = nr_config(tmp_path, authorised_until=T0)
    assert night_reviewer.run_once(ended, nr_effects(tmp_path, ticks))["why"] == "authorisation ended"
    assert "pending 0 of 30" in night_reviewer.run_once(cfg, nr_effects(tmp_path, ticks))["why"]
    reviews.claim_take(cfg.claim_file, "control-center", 600, now=T0)
    res = night_reviewer.run_once(cfg, nr_effects(tmp_path, ticks), test_run=(str(run), ITEMS))
    assert res == {"launched": False, "why": "claim held"}


# ------------------------------------------------------------------ strict updates

def pr(n, tid, head, state="CLEAN", ci="green", review_head=None, verdict="ok", run_dir=""):
    rv = None if review_head is None else jl.MergeReview(tid, verdict, review_head, jl.iso_utc(T0), "claude-code")
    return strict_updates.PrInfo(n, tid, head, state, ci, rv, run_dir)


def step(prs, state=None, same=True, carry_err=None, update_err=None):
    log = []
    res = strict_updates.step_repo(
        prs, state, same_change=lambda p: log.append(("same", p.number)) or same,
        carry=lambda p: log.append(("carry", p.number)) or carry_err,
        update=lambda p: log.append(("update", p.number)) or update_err)
    return res, log


def test_strict_protection_and_required_checks():
    assert strict_updates.strict_contexts({"required_status_checks": {"strict": True, "contexts": ["ci"],
                                                                      "checks": [{"context": "lint"}]}}) == ["ci", "lint"]
    for prot in ({"required_status_checks": {"strict": False}}, {"error": "x"}, None, {"required_status_checks": []}):
        assert strict_updates.strict_contexts(prot) is None
    roll = [{"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"name": "lint", "status": "IN_PROGRESS", "conclusion": ""}, {"context": "ext", "state": "FAILURE"},
            {"name": "x", "status": "COMPLETED", "conclusion": "CANCELLED"}]
    assert strict_updates.required_state(roll, ["ci"]) == "green"
    assert strict_updates.required_state(roll, ["ci", "lint"]) == "pending"
    assert strict_updates.required_state(roll, ["ext"]) == "failed"
    assert strict_updates.required_state(roll, ["x"]) == "cancelled"
    assert strict_updates.required_state(roll, ["missing"]) == "pending"
    # nothing required: every check counts, and no check at all is never "green" (probe p4)
    assert strict_updates.required_state(None, []) == "none"
    assert strict_updates.required_state([{"name": "lint", "status": "COMPLETED", "conclusion": "FAILURE"}], []) == "failed"
    assert strict_updates.required_state(roll[:1], []) == "green" and strict_updates.required_state(roll, []) == "failed"
    assert strict_updates.strict_contexts({"required_status_checks": {"strict": True, "contexts": [], "checks": []}}) == []


def test_strict_step_one_action_per_repository():
    # 1. the PR updated last is still being checked
    res, log = step([pr(1, "a", H2, ci="pending", review_head=H1)], {"pr": 1})
    assert res["action"] == "wait" and res["state"] == {"pr": 1} and log == []
    # 2. an up-to-date PR has an ok row for its head: the supervisor merges it
    res, _ = step([pr(1, "a", H1, review_head=H1), pr(2, "b", H2, state="BEHIND", review_head=H2)], {"pr": 9})
    assert res["action"] == "wait" and res["state"] is None and "supervisor merges" in res["why"]
    # 3. carry-over when the change is the same; not when it differs, or the checks are not green
    res, log = step([pr(1, "a", H2, review_head=H1)])
    assert res["action"] == "carried" and log == [("same", 1), ("carry", 1)]
    res, log = step([pr(1, "a", H2, review_head=H1), pr(2, "b", H1, state="BEHIND", review_head=H1)], same=False)
    assert res["action"] == "updated" and res["state"] == {"pr": 2, "task_id": "b"} and "differs from" in res["why"]
    res, _ = step([pr(1, "a", H2, review_head=H1)], same=None)
    assert res["action"] == "none" and "cannot be compared" in res["why"]
    res, _ = step([pr(1, "a", H2, ci="failed", review_head=H1)])
    assert res["action"] == "none" and "checks failed: not carried over" in res["why"]
    # the carry-over needs EVERY check green, not only the required ones
    res, _ = step([strict_updates.PrInfo(1, "a", H2, "CLEAN", "green", pr(1, "a", H2, review_head=H1).review,
                                         all_ci="failed")])
    assert res["action"] == "none" and "every check must be green" in res["why"]
    res, _ = step([pr(1, "a", H2, ci="pending", review_head=H1)])
    assert res["action"] == "wait" and "still being checked" in res["why"]
    res, _ = step([pr(1, "a", H2, review_head=H1)], carry_err="refused row")
    assert res["action"] == "none" and "carry-over refused" in res["why"]
    # 4. update the lowest-numbered BEHIND PR with an ok row; never one with a defect row or none
    res, log = step([pr(3, "c", H1, state="BEHIND", review_head=H1), pr(2, "b", H1, state="BEHIND", review_head=H1),
                     pr(1, "a", H1, state="BEHIND", review_head=H1, verdict="defect"), pr(4, "d", H1, state="BEHIND")])
    assert res["action"] == "updated" and log == [("update", 2)]
    res, _ = step([pr(2, "b", H1, state="BEHIND", review_head=H1)], update_err="HTTP 422")
    assert res["action"] == "refused" and "HTTP 422" in res["why"]


def test_strict_step_never_waits_forever_on_a_pr_merge_reviewed_refuses():
    ok = pr(1, "a", H1, state="BLOCKED", review_head=H1).review
    failed = strict_updates.PrInfo(1, "a", H1, "BLOCKED", "green", ok, all_ci="failed")  # probe p4: an optional check failed
    behind = pr(2, "b", H2, state="BEHIND", review_head=H2)
    res, log = step([failed, behind])
    assert res["action"] == "updated" and log == [("update", 2)] and "a check failed" in res["why"]
    refused = strict_updates.PrInfo(1, "a", H1, "CLEAN", "green", ok, refusals=strict_updates.MAX_REFUSALS)
    res, _ = step([refused, behind])
    assert res["action"] == "updated" and "refused 3 times by merge-reviewed" in res["why"]
    fresh = strict_updates.PrInfo(1, "a", H1, "CLEAN", "green", ok, refusals=strict_updates.MAX_REFUSALS - 1)
    assert step([fresh, behind])[0]["action"] == "wait"


def strict_gh(tmp_path, *, strict=True, same=True, update_rc=0):
    def handler(args):
        if args[:2] == ["api", "repos/own/proj"]:
            return {"default_branch": "main"}
        if args[1] == "repos/own/proj/branches/main/protection":
            return {"required_status_checks": {"strict": strict, "contexts": ["ci"]}}
        if args[:2] == ["pr", "list"]:
            return [{"number": 5, "headRefName": "agora/junior/L1-m1", "headRefOid": H2, "mergeStateStatus": "CLEAN",
                     "statusCheckRollup": [{"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}]},
                    {"number": 6, "headRefName": "agora/junior/L1-m2", "headRefOid": H1, "mergeStateStatus": "BEHIND",
                     "statusCheckRollup": []},
                    {"number": 7, "headRefName": "agora/junior/L3-x", "headRefOid": H1, "mergeStateStatus": "BEHIND"},
                    {"number": 8, "headRefName": "feature/other", "headRefOid": H1, "mergeStateStatus": "BEHIND"}]
        if "/compare/" in args[1]:
            head = args[1].rsplit("...", 1)[1]
            body = "-a\n+b" if same or head == H1 else "-a\n+c"
            return {"files": [{"filename": "README.md", "status": "modified", "patch": "@@ -1 +1 @@\n" + body}]}
        if args[:2] == ["pr", "update-branch"]:
            return (update_rc, "", "HTTP 422" if update_rc else "")
        raise AssertionError(args)
    return FakeGh(handler)


def strict_run(tmp_path):
    run = attempt_run(tmp_path)
    (run / "prs").mkdir()
    for tid, n in (("m1", 5), ("m2", 6)):
        (run / "prs" / f"{tid}.json").write_text(json.dumps({"task_id": tid, "pr_number": n}))
    (run / "reviews_merge.jsonl").write_text(merge_row("m1", H1) + "\n" + merge_row("m2", H1) + "\n")
    return run


def test_strict_tool_carries_over_then_updates(tmp_path):
    run = strict_run(tmp_path)
    state_d, logs = tmp_path / "su", []
    state_f = strict_updates.state_paths(state_d, "own/proj")[0]
    gh = strict_gh(tmp_path)
    out = strict_updates.run_tool(gh, ["own/proj"], [run], AUTH, T0, state_d, logs.append, harness_src=None)
    assert out["own/proj"]["action"] == "carried"
    rows = common.merge_reviews(run)
    assert rows["m1"].head_sha == H2 and rows["m1"].reviewer == strict_updates.REVIEWER
    out = strict_updates.run_tool(gh, ["own/proj"], [run], AUTH, T0, state_d, logs.append, harness_src=None)
    assert out["own/proj"]["action"] == "wait"  # m1 now has an ok row for its head: the supervisor merges it
    (run / "reviews_merge.jsonl").write_text(merge_row("m1", H1) + "\n" + merge_row("m2", H1) + "\n")
    gh = strict_gh(tmp_path, same=False)
    out = strict_updates.run_tool(gh, ["own/proj"], [run], AUTH, T0, state_d, logs.append, harness_src=None)
    assert out["own/proj"]["action"] == "updated" and ["pr", "update-branch", "6", "-R", "own/proj"] in gh.calls
    assert json.loads(state_f.read_text())["pr"] == 6 and state_f.name == "state_own__proj.json"
    out = strict_updates.run_tool(strict_gh(tmp_path, strict=False), ["own/proj"], [run], AUTH, T0, state_d, logs.append)
    assert out == {} and "not a repository that requires" in logs[-1]
    with pytest.raises(common.AuthorisationEnded):
        strict_updates.run_tool(gh, ["own/proj"], [run], AUTH, AUTH.until, state_d, logs.append)
    (run / "reviews_merge.jsonl").write_text("{broken\n")
    out = strict_updates.run_tool(gh, ["own/proj"], [run], AUTH, T0, state_d, logs.append)
    assert out["own/proj"]["action"] == "none" and "left alone" in "\n".join(logs)


def test_strict_tool_unreadable_answers(tmp_path):
    run = strict_run(tmp_path)
    bad = FakeGh(lambda args: (1, "", "HTTP 502"))
    assert strict_updates.repo_protection(bad, "own/proj") == ("", None)
    assert strict_updates.compare_files(bad, "own/proj", "main", H1) is None
    logs: list = []

    def handler(args):
        if args[:2] == ["pr", "list"]:
            return (1, "", "HTTP 502")
        return strict_gh(tmp_path).handler(args)
    out = strict_updates.run_tool(FakeGh(handler), ["own/proj"], [run], None, T0, tmp_path / "s", logs.append)
    assert out == {} and "HTTP 502" in logs[-1]


# ------------------------------------------------------------------ frontier rows

def frontier_setup(tmp_path, checks, pr_patch, state="OPEN"):
    run = attempt_run(tmp_path)
    (run / "prs").mkdir()
    (run / "prs" / "m1.json").write_text(json.dumps({"task_id": "m1", "repo": "own/proj", "pr_number": 9,
                                                     "producer": "frontier"}))
    (run / "prs" / "m2.json").write_text(json.dumps({"task_id": "m2", "repo": "own/proj", "pr_number": 10,
                                                     "producer": "direct"}))
    ref = tmp_path / "ref"
    ref.mkdir()
    (ref / "m1.patch").write_text(GIT_DIFF.split("diff --git a/new.py")[0])

    def handler(args):
        if args[:2] == ["pr", "view"]:
            return {"state": state, "headRefOid": H2, "statusCheckRollup": checks}
        if args[1].endswith("/pulls/9/files?per_page=100"):
            return [{"filename": "README.md", "status": "modified", "patch": pr_patch}]
        raise AssertionError(args)
    return run, ref, FakeGh(handler)


GOOD_PATCH = "@@ -1 +1 @@\n-Hello teh world\n+Hello the world"
DONE = [{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}]


def test_frontier_rows_only_for_the_validated_patch_with_finished_checks(tmp_path):
    run, ref, gh = frontier_setup(tmp_path, DONE, GOOD_PATCH)
    out = frontier_rows.run_once([(run, ref)], gh, AUTH, T0, tmp_path / "fr", harness_src=None)
    assert out == {run.name: ["m1"]} and common.merge_reviews(run)["m1"].head_sha == H2
    assert frontier_rows.run_once([(run, ref)], gh, AUTH, T0, tmp_path / "fr") == {}  # already ok for this head
    logs: list = []
    for i, (checks, patch, match) in enumerate((
            ([{"__typename": "CheckRun", "name": "ci", "status": "IN_PROGRESS"}], GOOD_PATCH, None),
            ([{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "FAILURE"}], GOOD_PATCH, "failed"),
            ([{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "CANCELLED"}], GOOD_PATCH,
             "stopped by GitHub"),
            ([], "@@ -1 +1 @@\n-Hello teh world\n+Hello THE world", "is not"),
    )):
        r2, ref2, gh2 = frontier_setup(tmp_path / f"case{i}", checks, patch)
        logs.clear()
        assert frontier_rows.rows_for_run(r2, ref2, gh2, AUTH, T0, logs.append) == []
        assert (match is None and logs == []) or match in "\n".join(logs)
    r3, ref3, gh3 = frontier_setup(tmp_path / "closed", DONE, GOOD_PATCH, state="MERGED")
    assert frontier_rows.rows_for_run(r3, ref3, gh3, AUTH, T0, logs.append) == []
    (ref3 / "m1.patch").unlink()
    r4, ref4, gh4 = frontier_setup(tmp_path / "noref", DONE, GOOD_PATCH)
    (ref4 / "m1.patch").unlink()
    logs.clear()
    assert frontier_rows.rows_for_run(r4, ref4, gh4, AUTH, T0, logs.append) == [] and "m1.patch" in logs[0]
    (r4 / "reviews_merge.jsonl").write_text("{broken\n")
    assert frontier_rows.rows_for_run(r4, ref4, gh4, AUTH, T0, logs.append) == [] and "refused" in logs[-1]
    r5, ref5, _ = frontier_setup(tmp_path / "gherr", DONE, GOOD_PATCH)
    assert frontier_rows.rows_for_run(r5, ref5, FakeGh(lambda a: (1, "", "HTTP 404")), AUTH, T0, logs.append) == []


def test_frontier_rows_refused_append_writes_nothing(tmp_path, monkeypatch):
    run, ref, gh = frontier_setup(tmp_path, DONE, GOOD_PATCH)

    def refuse(*a, **k):
        raise reviews.RefusedRows("bad row")
    monkeypatch.setattr(reviews, "append_rows", refuse)
    assert frontier_rows.run_once([(run, ref)], gh, AUTH, T0, tmp_path / "fr") == {run.name: []}
    assert "nothing written" in (tmp_path / "fr" / "log.txt").read_text()


# ------------------------------------------------------------------ hand merge

GREEN_CHECK = [{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}]


def hand_setup(tmp_path, *, mergeable=("UNKNOWN", "MERGEABLE"), checks=tuple(GREEN_CHECK), merge_rc=0,
               pushed="2026-12-20T00:00:00Z", on_view=None):
    run = attempt_run(tmp_path)
    (run / "reviews_merge.jsonl").write_text(merge_row("m1", H1) + "\n" + merge_row("m2", H2, verdict="defect") + "\n")
    seq = list(mergeable)

    def handler(args):
        if args[:2] == ["pr", "list"]:
            return [{"number": 3, "headRefName": "agora/junior/L1-m1"}, {"number": 4, "headRefName": "agora/junior/L1-m2"},
                    {"number": 5, "headRefName": "agora/junior/L2-m1"}]
        if args[:2] == ["pr", "view"] and args[-1].startswith("mergeable,headRefOid,statusCheckRollup"):
            if on_view:
                on_view(run)
            m = seq.pop(0) if len(seq) > 1 else seq[0]
            return {"mergeable": m, "headRefOid": H1 if args[2] == "3" else H2, "statusCheckRollup": list(checks),
                    "commits": [{"committedDate": pushed}]}
        if args[:2] == ["pr", "merge"]:
            return (merge_rc, "", "blocked" if merge_rc else "")
        if args[:2] == ["pr", "view"]:
            return {"state": "MERGED", "mergeCommit": {"oid": "d" * 40}}
        raise AssertionError(args)
    return run, FakeGh(handler)


def hand(run, gh, tmp_path, out, **kw):
    return hand_merge.merge_all("own/proj", run, gh, AUTH, now=lambda: T0, sleep=lambda s: None,
                                log_file=tmp_path / "hm.jsonl", out=out.append, **kw)


def test_hand_merge_merges_only_ok_rows_for_the_head(tmp_path):
    run, gh = hand_setup(tmp_path)
    sleeps, out = [], []
    done = hand_merge.merge_all("own/proj", run, gh, AUTH, now=lambda: T0, sleep=sleeps.append,
                                log_file=tmp_path / "hm.jsonl", out=out.append)
    assert [d["pr"] for d in done] == [3] and done[0]["merge_commit"] == "d" * 40
    merge = [c for c in gh.calls if c[:2] == ["pr", "merge"]][0]
    assert merge[merge.index("--match-head-commit") + 1] == H1 and "--squash" in merge and "--delete-branch" in merge
    assert any("SKIP" in line and "no ok merge row" in line for line in out)  # m2: defect row
    assert hand_merge.MERGEABLE_WAIT_S in sleeps and json.loads((tmp_path / "hm.jsonl").read_text())["pr"] == 3
    run2, gh2 = hand_setup(tmp_path / "b", checks=[{"__typename": "CheckRun", "name": "ci", "status": "IN_PROGRESS"}])
    out.clear()
    assert hand(run2, gh2, tmp_path, out) == [] and "checks not all finished and green" in out[0]
    with pytest.raises(ValueError):
        hand_merge.merge_all("own/proj", run2, gh2, AUTH, now=lambda: T0, sleep=sleeps.append,
                             log_file=tmp_path / "x", method="force")


def test_hand_merge_reads_the_merge_rows_again_just_before_each_merge(tmp_path):
    def defect_meanwhile(run):
        with (run / "reviews_merge.jsonl").open("a") as fh:
            fh.write(merge_row("m1", H1, verdict="defect") + "\n")
    run, gh = hand_setup(tmp_path, on_view=defect_meanwhile)
    out: list = []
    assert hand(run, gh, tmp_path, out) == [] and "no ok merge row" in out[0]
    assert not any(c[:2] == ["pr", "merge"] for c in gh.calls)


def test_hand_merge_of_a_pr_without_checks_needs_the_owner_policy_and_the_grace(tmp_path):
    out: list = []
    run, gh = hand_setup(tmp_path / "a", checks=())
    assert hand(run, gh, tmp_path, out) == [] and "does not list this repository" in out[0]
    listed = policy.parse_policy({"no_ci_repos": [{"repo": "own/proj", "approved_by": "owner",
                                                   "approved_at": "2026-12-25T18:00:00+00:00",
                                                   "until": "2099-01-01T00:00:00+00:00"}]})
    run, gh = hand_setup(tmp_path / "b", checks=(), pushed=jl.iso_utc(T0 - dt.timedelta(minutes=10)).replace("+00:00", "Z"))
    out.clear()
    assert hand(run, gh, tmp_path, out, policy=listed) == [] and "grace" in out[0]
    run, gh = hand_setup(tmp_path / "c", checks=())
    assert [d["pr"] for d in hand(run, gh, tmp_path, out, policy=listed)] == [3]
    other_run = policy.parse_policy({"no_ci_repos": [{"repo": "own/proj", "approved_by": "owner", "runs": ["junior_loop_L9"],
                                                      "approved_at": "2026-12-25T18:00:00+00:00",
                                                      "until": "2099-01-01T00:00:00+00:00"}]})
    run, gh = hand_setup(tmp_path / "d", checks=())
    out.clear()
    assert hand(run, gh, tmp_path, out, policy=other_run) == [] and "does not list" in out[0]


def test_hand_merge_refuses_on_stop_merging(tmp_path):
    run, gh = hand_setup(tmp_path)
    (run / "STOP_MERGING").write_text("the merge commit of ['m9'] fails CI")
    with pytest.raises(hand_merge.StopMerging, match="STOP_MERGING"):
        hand_merge.merge_all("own/proj", run, gh, AUTH, now=lambda: T0, sleep=lambda s: None, log_file=tmp_path / "h")
    assert gh.calls == []


# ------------------------------------------------------------------ known failures

KNOWN_ROW = {"repo": "own/qc", "workflow": ".github/workflows/nightly.yml", "check": "roadmap-pr", "approved_by": "owner",
             "approved_at": "2026-12-26T17:40:00+00:00", "until": "2099-01-01T00:00:00+00:00"}
KNOWN = policy.parse_policy({"known_failures": [KNOWN_ROW]})


def stop_setup(tmp_path, failed=("roadmap-pr",), text=None, *, workflow=".github/workflows/nightly.yml", running=()):
    run = attempt_run(tmp_path)
    (run / "prs").mkdir()
    (run / "prs" / "m1.json").write_text(json.dumps({"task_id": "m1", "repo": "own/qc", "merge_commit": "d" * 40}))
    (run / "STOP_MERGING").write_text(text or "2026-12-26T17:00:00+00:00: the merge commit of ['m1'] fails CI on the "
                                              "default branch.\n")

    def check(name, status, concl, run_id):
        return {"name": name, "status": status, "conclusion": concl,
                "details_url": f"https://github.com/own/qc/actions/runs/{run_id}/job/1"}
    runs = [check(n, "completed", "failure", 50) for n in failed] + [check("tests", "completed", "success", 60)]
    runs += [check(n, "in_progress", None, 70) for n in running]
    workflows = {"50": {"path": workflow, "name": "Nightly"}, "60": {"path": ".github/workflows/ci.yml"},
                 "70": {"path": ".github/workflows/ci.yml", "name": "CI"}}

    def handler(args):
        if "/actions/runs/" in args[1]:
            rid = args[1].rsplit("/", 1)[1]
            return workflows[rid] if rid in workflows else (1, "", "HTTP 404")
        return {"check_runs": runs}
    return run, FakeGh(handler)


def test_known_failure_stop_lifts_only_known_failures(tmp_path):
    calls: list = []
    sup = lambda args: calls.append(args) or 0  # noqa: E731
    run, gh = stop_setup(tmp_path)
    res = known_failures.run_once([run], KNOWN, gh, AUTH, T0, sup, tmp_path / "kf")
    assert res[run.name]["lifted"] and not (run / "STOP_MERGING").exists()
    assert [c[:2] for c in calls] == [["ack", "kill-override"], ["resume", "--run-dir"]]
    assert list((tmp_path / "kf").glob("STOP_MERGING_*.lifted"))
    # the default (empty) policy never lifts; an unknown failure, the same job name in another workflow, an unknown
    # check still running, another kind of stop, no failure, or an ended entry keep it
    ended = policy.parse_policy({"known_failures": [{**KNOWN_ROW, "until": "2026-12-26T18:00:00+00:00"}]})
    for i, (pol, kw, why) in enumerate((
            (policy.EMPTY, {}, "not known"), (KNOWN, {"failed": ("roadmap-pr", "tests-2")}, "not known"),
            (KNOWN, {"workflow": ".github/workflows/other.yml"}, "not known"),
            (KNOWN, {"running": ("slow-tests",)}, "running checks not known"),
            (KNOWN, {"text": "kill criterion 3 crossed"}, "another kind"), (KNOWN, {"failed": ()}, "none failed"),
            (ended, {}, "not known"))):
        r, g = stop_setup(tmp_path / f"case{i}", **kw)
        res = known_failures.run_once([r], pol, g, AUTH, T0 + dt.timedelta(days=1), sup, tmp_path / "kf")[r.name]
        assert not res["lifted"] and why in res["why"] and (r / "STOP_MERGING").exists(), (i, res)
    r, _ = stop_setup(tmp_path / "unread")
    assert not known_failures.run_once([r], KNOWN, FakeGh(lambda a: (1, "", "x")), AUTH, T0, sup, tmp_path / "kf")[
        r.name]["lifted"]
    r2, g2 = stop_setup(tmp_path / "noworkflow")
    g2.handler = lambda args: (1, "", "HTTP 404") if "/actions/runs/" in args[1] else {"check_runs": [
        {"name": "roadmap-pr", "status": "completed", "conclusion": "failure",
         "details_url": "https://github.com/own/qc/actions/runs/50/job/1"}]}
    assert not known_failures.run_once([r2], KNOWN, g2, AUTH, T0, sup, tmp_path / "kf")[r2.name]["lifted"]
    (r / "STOP_MERGING").unlink()
    assert known_failures.run_once([r], KNOWN, gh, AUTH, T0, sup, tmp_path / "kf")[r.name] == {
        "lifted": False, "why": "no STOP_MERGING"}
    assert known_failures.flagged_tasks("merge commit of ['a', \"b\"] fails CI") == ["a", "b"]


# ------------------------------------------------------------------ common, gh, CLI

def test_common_rules(tmp_path, monkeypatch):
    monkeypatch.delenv(common.ENV_CONTROL_DIR, raising=False)
    with pytest.raises(ValueError, match="AGORA_CONTROL_DIR"):
        common.control_dir(None)
    monkeypatch.setenv(common.ENV_CONTROL_DIR, str(tmp_path))
    assert common.control_dir(None) == tmp_path and common.control_dir("/x") == Path("/x")
    for by, until in ((None, "2026-12-29T00:00:00+00:00"), ("owner", None), ("owner", "2026-12-29")):
        with pytest.raises(common.NotAuthorised):
            common.Authorisation.parse(by, until)
    a = common.Authorisation.parse(" owner ", "2026-12-29T00:00:00+00:00")
    assert a.by == "owner"
    a.check(T0)
    (tmp_path / "PAUSE").write_text("")
    assert common.switched_off(tmp_path, "X") == "PAUSE"
    assert common.task_of_branch("agora/junior/L2-RS-M05") == (2, "RS-M05") and common.task_of_branch("main") is None


def test_gh_wrapper():
    from types import SimpleNamespace
    gh = Gh(runner=lambda argv, **kw: SimpleNamespace(returncode=0, stdout='{"a": 1}', stderr=""))
    assert gh.json("api", "x") == {"a": 1}
    with pytest.raises(GhError, match="not JSON"):
        Gh(runner=lambda argv, **kw: SimpleNamespace(returncode=0, stdout="oops", stderr="")).json("api")
    with pytest.raises(GhError, match="HTTP 500"):
        Gh(runner=lambda argv, **kw: SimpleNamespace(returncode=1, stdout="", stderr="HTTP 500")).json("api")


AUTH_ARGS = ["--authorised-by", "owner", "--authorised-until", "2099-01-01T00:00:00+00:00"]


def test_cli_commands(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(common.ENV_CONTROL_DIR, str(tmp_path / "ctl"))
    run = attempt_run(tmp_path)
    rows = tmp_path / "rows.jsonl"
    rows.write_text(row("m1") + "\n")
    assert cli.main(["append-reviews", "--run-dir", str(run), "--attempt", "1", "--check-only", str(rows)]) == 0
    assert cli.main(["append-reviews", "--run-dir", str(run), "--attempt", "1", "--harness-src", "this", str(rows)]) == 0
    assert cli.main(["append-reviews", "--run-dir", str(run), "--attempt", "1", str(rows)]) == 2
    assert "REFUSED, nothing written" in capsys.readouterr().out
    claim = ["review-claim", "--ops-dir", str(tmp_path / "ops")]
    assert cli.main([*claim[:1], "status", *claim[1:]]) == 0
    assert cli.main([claim[0], "take", "--holder", "a", "--minutes", "5"]) == 0
    assert cli.main([claim[0], "take", "--holder", "b"]) == 3 and cli.main([claim[0], "status"]) == 3
    assert cli.main([claim[0], "take"]) == 2
    assert cli.main([claim[0], "release", "--holder", "a"]) == 0
    assert (tmp_path / "ctl" / "maintenance" / "night_reviewer").is_dir()
    # authorisation: missing -> 2 (argparse), malformed -> 2, ended -> 0 with nothing done
    common_args = ["--repo", "own/proj", "--run-dir", str(run), "--ops-dir", str(tmp_path / "ops")]
    assert cli.main(["strict-branch-updater", *common_args, "--authorised-by", "o", "--authorised-until", "soon"]) == 2
    monkeypatch.setattr(cli, "Gh", lambda: strict_gh(tmp_path))
    assert cli.main(["strict-branch-updater", *common_args, "--authorised-by", "o", "--authorised-until",
                     "2020-01-01T00:00:00+00:00"]) == 0
    assert "nothing done" in capsys.readouterr().out
    assert cli.main(["strict-branch-updater", *common_args, *AUTH_ARGS]) == 0
    (tmp_path / "ops").mkdir(exist_ok=True)
    (tmp_path / "ops" / "NO_BRANCH_UPDATER").write_text("")
    assert cli.main(["strict-branch-updater", *common_args, *AUTH_ARGS]) == 0
    assert "NO_BRANCH_UPDATER present" in capsys.readouterr().out


def test_cli_frontier_hand_and_known(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(common.ENV_CONTROL_DIR, str(tmp_path / "ctl"))
    run, ref, gh = frontier_setup(tmp_path / "f", DONE, GOOD_PATCH)
    monkeypatch.setattr(cli, "Gh", lambda: gh)
    ops = ["--ops-dir", str(tmp_path / "ops")]
    assert cli.main(["frontier-merge-rows", "--run-dir", str(run), "--run-dir", str(run), "--reference-dir", str(ref),
                     *ops, *AUTH_ARGS]) == 2  # one reference folder per run
    assert cli.main(["frontier-merge-rows", "--run-dir", str(run), "--reference-dir", str(ref), "--harness-src", "this",
                     *ops, *AUTH_ARGS]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {run.name: ["m1"]}
    hrun, hgh = hand_setup(tmp_path / "h")
    monkeypatch.setattr(cli, "Gh", lambda: hgh)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    assert cli.main(["hand-merge-no-ci", "own/proj", "--run-dir", str(hrun), *ops, *AUTH_ARGS]) == 0
    assert (tmp_path / "ctl" / "maintenance" / "hand_merges.jsonl").exists()
    (hrun / "STOP_MERGING").write_text("stop")
    assert cli.main(["hand-merge-no-ci", "own/proj", "--run-dir", str(hrun), *ops, *AUTH_ARGS]) == 2
    srun, sgh = stop_setup(tmp_path / "k")
    monkeypatch.setattr(cli, "Gh", lambda: sgh)
    pol = tmp_path / "policy.json"
    pol.write_text(json.dumps({"known_failures": [KNOWN_ROW]}))
    fake_sup = tmp_path / "sup.sh"
    fake_sup.write_text("#!/bin/sh\nexit 0\n")
    fake_sup.chmod(0o755)
    assert cli.main(["known-failure-stop", "--run-dir", str(srun), "--owner-policy", str(pol), "--supervisor",
                     str(fake_sup), *ops, *AUTH_ARGS]) == 0 and not (srun / "STOP_MERGING").exists()
    assert cli.main(["known-failure-stop", "--run-dir", str(srun), "--owner-policy", str(tmp_path / "no.json"),
                     "--supervisor", str(fake_sup), *ops, *AUTH_ARGS]) == 2
    (tmp_path / "ops").mkdir()
    for name, cmd in (("NO_HAND_MERGE", ["hand-merge-no-ci", "own/proj", "--run-dir", str(hrun)]),
                      ("NO_FRONTIER_ROWS", ["frontier-merge-rows", "--run-dir", "r", "--reference-dir", "f"]),
                      ("NO_KNOWN_FALSE_STOP", ["known-failure-stop", "--run-dir", "r", "--owner-policy", "p",
                                               "--supervisor", "s"])):
        (tmp_path / "ops" / name).write_text("")
        assert cli.main([*cmd, *ops, *AUTH_ARGS]) == 0 and f"{name} present" in capsys.readouterr().out


def test_cli_night_reviewer_and_session_launch(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(common.ENV_CONTROL_DIR, str(tmp_path / "ctl"))
    sup = tmp_path / "sup" / "scripts" / "junior_loop_supervisor.sh"
    sup.parent.mkdir(parents=True)
    sup.write_text('#!/bin/sh\nif [ "$1" = list ]; then echo \'{"active": true, "run_dir": "/r1"}\'; echo junk; '
                   'else printf \'{\\n "state": "READY",\\n "waiting_for": []\\n}\\n\'; fi\n')  # tick: indented JSON
    sup.chmod(0o755)
    args = ["night-reviewer", "--supervisor", str(sup), "--claude", "true", "--workdir", str(tmp_path),
            "--ops-dir", str(tmp_path / "ops"), *AUTH_ARGS]
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == {"launched": False, "why": "no frontier review work pending"}
    assert cli.supervisor_json_lines(str(sup), "list")[0]["run_dir"] == "/r1"
    assert cli.supervisor_json(str(sup), "tick", "--run-dir", "/r1", "--dry-run") == {"state": "READY", "waiting_for": []}
    assert cli.supervisor_json(str(sup), "list") is None  # two documents: not one JSON
    out_f, err_f = tmp_path / "o", tmp_path / "e"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert cli.launch_session(["sh", "-c", "echo ${ANTHROPIC_API_KEY:-unset}"], tmp_path, out_f, err_f, 30,
                              ("ANTHROPIC_API_KEY",)) == 0
    assert out_f.read_text().strip() == "unset"
    assert cli.launch_session(["sleep", "30"], tmp_path, out_f, err_f, 1) == 124


def test_new_public_files_hold_no_machine_path_or_email():
    files = [*sorted((ROOT / "src" / "agora_control" / "control_center").rglob("*")),
             *sorted((ROOT / "deploy" / "control_center").rglob("*")), ROOT / "scripts" / "control_center.py"]
    email = re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}")
    for f in files:
        if f.is_file() and f.suffix in (".py", ".md", ".json", ".service", ".timer", ".txt", ""):
            text = f.read_text()
            assert "/home/" not in text and "/mnt/" not in text and "disk-socrateai" not in text, f
            assert not email.search(text), f


def test_strict_tool_counts_merge_reviewed_refusals_and_shares_one_locked_state_per_repo(tmp_path):
    run = strict_run(tmp_path)
    (run / "reviews_merge.jsonl").write_text(merge_row("m1", H2) + "\n" + merge_row("m2", H1) + "\n")
    rows = [{"task_id": "m1", "head_sha": H2, "decision": "refused"}] * 3 + [{"task_id": "m1", "head_sha": H1,
                                                                               "decision": "refused"}]
    (run / "merges.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows) + "not json\n")
    assert strict_updates.refusals(run, "m1", H2) == 3 and strict_updates.refusals(run, "m2", H1) == 0
    logs: list = []
    gh = strict_gh(tmp_path)
    out = strict_updates.run_tool(gh, ["own/proj"], [run], AUTH, T0, tmp_path / "su", logs.append, harness_src=None)
    assert out["own/proj"]["action"] == "updated" and "refused 3 times" in out["own/proj"]["why"]
    state_f, lock_f = strict_updates.state_paths(tmp_path / "su", "own/proj")
    assert json.loads(state_f.read_text())["pr"] == 6 and lock_f.exists()
    assert strict_updates.refusals(tmp_path / "nowhere", "m1", H2) == 0

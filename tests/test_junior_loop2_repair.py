"""Loop 2, stage 6: mechanical self-repair, attempts 2 to 5 (switch ``self_repair``).

After attempt 1, a task with no passing draw whose furthest draw stopped at a gate whose output it may see gets up
to three mechanical attempts with that output and no reviewer; then the frontier review and one feedback attempt.
A draw that fails only the hidden acceptance goes straight to the review.  The output of a hidden check never
reaches the junior (tested on the prompts themselves)."""

from __future__ import annotations

import json

import pytest

import junior_loop_fakes as fk
from agora_control import junior_loop as jl
from agora_control import junior_loop_review_queue as rq
from agora_control import junior_loop_supervisor as sup
from test_junior_pr_loop_runner import (OK, PY, README_GOOD, README_MISS, Toy, ans, runner)  # noqa: F401 - fixture

SR = {"max_mechanical": 3, "max_total": 5, "draws": 1}


def task(**over):
    return jl.parse_task(fk.task("m1", **over))


def gated(gate, status="failed", detail="", passed=False, **extra):
    g = [jl.gate(name, "passed") for name in jl.GATES[1:jl.GATES.index(gate)]]
    g.append(jl.gate(gate, status, detail, **extra))
    return {"passed": passed, "failed_gate": None if passed else gate, "gates": g, "candidate": 0}


# ------------------------------------------------------------------ the switch and the pure rules

def test_self_repair_switch():
    s = jl.parse_switches({"self_repair": SR})
    assert s.self_repair == jl.SelfRepair(3, 5, 1) and jl.parse_switches(jl.switches_dict(s)) == s
    assert jl.switches_dict(jl.LOOP1_SWITCHES)["self_repair"] is None
    assert jl.parse_switches({"self_repair": {"max_mechanical": 0, "max_total": 2}}).self_repair.draws == 1
    for bad in ({"max_total": 6}, {"max_mechanical": 4, "max_total": 5}, {"draws": 0}, {"max_total": 1},
                {"max_total": True}, {"rounds": 3}, [3, 5]):
        with pytest.raises(jl.SwitchError, match="self_repair"):
            jl.parse_switches({"self_repair": bad})


def test_failing_lines_keep_the_errors_and_their_context():
    out = "\n".join(["Compiling x", "running 3 tests", "ok one", "warning: unused import: `os`", " --> src/a.rs:3:5",
                     "  |", "3 | use os;", "more noise"] + [f"line {i}" for i in range(80)])
    kept = jl.failing_lines(out)
    assert "warning: unused import" in kept and "src/a.rs:3:5" in kept and "line 79" not in kept
    assert jl.failing_lines("\n".join(f"plain {i}" for i in range(100))).startswith("plain 60")  # the end, no match
    assert len(jl.failing_lines("error " * 2000, limit=500)) == 500
    assert "F401" in jl.failing_lines("a.py:1:1: F401 `os` imported but unused\nFound 1 error.")


def test_which_gate_output_a_repair_may_use():
    t = task()
    for name in ("parse", "apply", "policy", "scope", "checks"):
        assert jl.repair_visible(t, gated(name))
    for name in ("acceptance", "mutation", "public", "prompt"):
        assert not jl.repair_visible(t, gated(name))
        assert jl.repair_output(t, gated(name, detail="x", tail="y")) == ""
    shown = task(acceptance={"cmd": ["grep", "-q", "x", "README.md"], "visible": True})
    assert jl.repair_visible(shown, gated("acceptance"))
    out = jl.repair_output(t, gated("checks", detail="check 'ruff' failed", tail="noise\nE   assert 1 == 2\n",
                                    repair_output="a.py:3:1: F401 `os` imported but unused"))
    assert out.startswith("Gate 'checks' failed: check 'ruff' failed") and "F401" in out and "assert 1 == 2" not in out
    assert jl.repair_output(t, gated("apply", detail="SEARCH text not found in README.md")).endswith("README.md")
    # fail-closed: a line of a hidden acceptance file is never sent
    leak = gated("checks", detail="check failed", repair_output="HIDDEN_ACCEPTANCE_LINE = 'only the runner and the frontier see this'")
    assert "withheld" in jl.repair_output(t, leak) and "HIDDEN" not in jl.repair_output(t, leak)


def test_failure_signatures_ignore_paths_positions_and_times():
    a = gated("checks", detail="check 'x' failed", tail="/tmp/jl-a/tree/a.py:3:5: F401 `os` unused (0.31s) at 0x7f12")
    b = gated("checks", detail="check 'x' failed", tail="/tmp/jl-b/tree/a.py:9:1: F401 `os` unused (1.2s) at 0x7e00")
    c = gated("checks", detail="check 'x' failed", tail="/tmp/jl-b/tree/a.py:9:1: F841 `y` unused")
    assert jl.failure_signature(a) == jl.failure_signature(b) != jl.failure_signature(c)
    assert jl.failure_signature(None) == "none"
    assert jl.failure_signature(gated("apply", detail="line 3")) == jl.failure_signature(gated("apply", detail="line 7"))


def test_repair_decisions():
    s = jl.parse_switches({"self_repair": SR})
    t = task()
    apply_fail = {**gated("apply", detail="SEARCH text not found"), "candidate": 0}
    assert jl.repair_decision(t, [[apply_fail]], jl.LOOP1_SWITCHES)["why"] == "no self-repair in this run"
    assert "anchor" in jl.repair_decision(task(set="anchor", cluster="c"), [[apply_fail]], s)["why"]
    assert jl.repair_decision(t, [[apply_fail, {"passed": True, "candidate": 1}]], s)["why"] == "a draw passed every gate"
    assert jl.repair_decision(t, [[]], s)["why"] == "no answer"
    hidden = jl.repair_decision(t, [[gated("acceptance", detail="acceptance check failed (rc=1)")]], s)
    assert not hidden["due"] and "straight to the frontier review" in hidden["why"] and hidden["gate"] == "acceptance"
    due = jl.repair_decision(t, [[apply_fail]], s)
    assert due["due"] and due["next_attempt"] == 2 and due["output"].startswith("Gate 'apply' failed")
    again = jl.repair_decision(t, [[apply_fail], [dict(apply_fail)]], s)
    assert not again["due"] and "same output" in again["why"]
    moved = {**gated("checks", detail="check 'pytest' failed", tail="E   assert 1 == 2"), "candidate": 0}
    assert jl.repair_decision(t, [[apply_fail], [moved]], s)["due"]
    limit = jl.repair_decision(t, [[apply_fail], [moved], [apply_fail], [moved]], s)
    assert not limit["due"] and limit["why"] == "3 mechanical attempt(s) made"
    assert jl.feedback_attempt_number(None) == 2 and jl.feedback_attempt_number({"repair_round": 2}) == 4


def test_outcomes_texts_and_reports_with_repairs():
    ok = jl.Review("m1", 1, 0, "ok", "", True, "claude-code", "2026-12-26T08:00:00+00:00")
    defect = jl.Review("m1", 1, None, "defect", "Look again.", None, "claude-code", "2026-12-26T08:00:00+00:00")
    ok2 = jl.Review("m1", 2, 0, "ok", "", True, "claude-code", "2026-12-26T08:00:00+00:00")
    assert jl.task_outcome(selected1=0, review1=ok) == {"outcome": "direct", "complete": True, "owed": None}
    assert jl.task_outcome(selected1=0, review1=ok, repair_round1=0)["outcome"] == "direct"
    assert jl.task_outcome(selected1=0, review1=ok, repair_round1=2) == {
        "outcome": "corrected", "complete": True, "owed": None, "corrected_by": "mechanical"}
    after = jl.task_outcome(selected1=None, review1=defect, attempt2_done=True, selected2=0, review2=ok2, repair_round1=1)
    assert after["corrected_by"] == "frontier"
    assert "corrected_by" not in jl.task_outcome(selected1=None, review1=defect, attempt2_done=True, selected2=0, review2=ok2)
    text = jl.producer_statement("corrected", model="m", model_digest="d", k=1, candidate=0, corrected_by="mechanical",
                                 attempt_number=3)
    assert "after mechanical repair" in text and "attempt 3" in text and "never the hidden acceptance" in text
    feedback = jl.producer_statement("corrected", model="m", model_digest="d", k=5, candidate=1, attempt_number=4)
    assert "after the reviewer's feedback" in feedback and "attempt 4" in feedback
    assert "second" not in feedback
    loop1 = jl.producer_statement("corrected", model="m", model_digest="d", k=3, candidate=0)
    assert loop1.startswith("**Junior, after one correction.**")  # loop 1's text is kept
    assert "mechanical repair" in jl.commit_message(task(), producer="corrected", model="m", model_digest="d",
                                                    corrected_by="mechanical")
    assert "one written correction" in jl.commit_message(task(), producer="corrected", model="m", model_digest="d")
    rows = [{"outcome": "corrected", "corrected_by": "mechanical", "repair_rounds": 1, "repair_stop": "a draw passed every gate"},
            {"outcome": "corrected", "corrected_by": "frontier", "repair_rounds": 2, "repair_stop": "no progress"},
            {"outcome": "direct", "repair_rounds": 0}, {"outcome": "failed"}]
    draws = [{"physical_attempt": 1, "passed": False, "model_seconds": 2.0}, {"physical_attempt": 2, "passed": True,
                                                                             "model_seconds": 1.5}, {"attempt": 2}]
    block = jl.self_repair_block(rows, draws)
    assert block["success_after_mechanical_repair_only"]["k"] == 1 and block["success_after_frontier_feedback"]["k"] == 1
    assert block["tasks_with_repairs"] == 2 and block["repair_rounds"] == 3
    assert block["by_attempt"]["2"] == {"draws": 2, "passed": 1, "model_seconds": 1.5}
    assert block["stops"] == {"a draw passed every gate": 1, "no progress": 1}


def test_review_file_and_export_know_the_round():
    t = task()
    history = [{"physical_attempt": 1, "candidate": 0, "failed_gate": "apply",
                "gates": [jl.gate("apply", "failed", "SEARCH text not found")]}]
    sel = {"selected": 0, "rule": "agreement_then_first", "repair_round": 1, "repair_stop": "a draw passed every gate"}
    md = jl.review_markdown(t, 1, [{"candidate": 0, "passed": True, "diff": "d", "title": "T", "rationale": "R"}], sel, history)
    assert "## Mechanical repair: earlier attempts (no reviewer; the draws above are of attempt 2)" in md
    assert "| 1 | 0 | apply | SEARCH text not found |" in md and "Repairs stopped: a draw passed every gate." in md
    assert "Mechanical repair" not in jl.review_markdown(t, 1, [], {"selected": None})
    review = jl.Review("m1", 1, 0, "ok", "", True, "claude-code", "2026-12-26T08:00:00+00:00")
    draws = [{"attempt": 1, "candidate": 0, "passed": False, "failed_gate": "apply", "repair_round": 0, "physical_attempt": 1},
             {"attempt": 1, "candidate": 0, "passed": True, "repair_round": 1, "physical_attempt": 2, "text": "fixed"}]
    rows = jl.training_rows(t, prompts={1: "first prompt"}, draws=draws, selected={1: 0}, reviews={1: review},
                            review_rounds={1: 1}, round_prompts={1: "repair prompt"})
    assert [(r["label"], r["label_kind"], r["prompt"]) for r in rows] == [
        (0, "junior_failure", "first prompt"), (1, "junior_success", "repair prompt")]
    assert rows[1]["physical_attempt"] == 2 and rows[1]["has_frontier_feedback"] is False


def test_repair_prompts_and_their_budget():
    t = task()
    files = {"README.md": "# Proj\nHello teh world\n"}
    repair = jl.Repair(previous_answer="TITLE: x\n" + "p" * 2000, output="Gate 'apply' failed: SEARCH text not found",
                       attempt=2, max_total=5)
    extras = jl.PromptExtras(heuristics=True, self_repair=True, repair=repair)
    built = jl.build_prompt(t, files, extras=extras)
    assert "This is attempt 2 of at most 5. Your previous answer was NOT applied" in built["prompt"]
    assert "What the automatic check said:\n-----\nGate 'apply' failed" in built["prompt"]
    assert built["prompt"].endswith(jl.CHECKLIST) and built["extras"]["repair_attempt"] == 2
    assert not built["dropped_previous_answer"] and built["leaves_room_for_correction"] is built["fits"]
    plain = jl.build_prompt(t, files, extras=jl.PromptExtras(heuristics=True))["estimated_tokens"]
    small = jl.build_prompt(t, files, extras=extras, num_ctx=2048 + 344 + plain + 260, num_predict=2048)
    assert small["dropped_previous_answer"] and small["fits"]
    huge = jl.replace(extras, repair=jl.replace(repair, output="E   " + "x" * 6000))
    cut = jl.build_prompt(t, files, extras=huge, num_ctx=2048 + 344 + plain + 600, num_predict=2048)
    assert cut["fits"] and "repair_output_cut" in cut["extras"]["dropped"] and "x" * 600 in cut["prompt"]
    corr = jl.Correction(previous_answer="TITLE: x", mechanical="m", feedback="Look at the guide again.")
    last = jl.build_prompt(t, files, corr, extras=jl.PromptExtras(self_repair=True))["prompt"]
    assert "This is your last try. Your earlier answers were not accepted" in last and "second and last" not in last


# ------------------------------------------------------------------ the runner, with a fake model

def repair_toy(tmp_path, runner, monkeypatch, names, switches=None):
    toy = Toy(tmp_path, runner, names, monkeypatch)
    f = tmp_path / "switches.json"
    f.write_text(json.dumps(switches or {"self_repair": SR, "draws_by_category": {"maintenance": 1, "tests": 1,
                                                                                   "improvement": 1}}))
    assert toy.freeze("--switches", str(f)) == 0 and toy.cli("selfcheck", *PY) == 0
    return toy


def rdraw(toy, tid, rnd, i=0):
    return json.loads((toy.run_dir / "draws" / tid / f"a1r{rnd}-c{i}.json").read_text())


COMMENT_ONLY = ans("Comment add", "Adds a comment.", "calc.py", "def add(a, b):", "def add(a, b):  # adds two numbers")


def test_a_visible_failure_is_repaired_without_a_reviewer(tmp_path, runner, monkeypatch, capsys):  # noqa: F811
    toy = repair_toy(tmp_path, runner, monkeypatch, ["readme", "docstring"])
    capsys.readouterr()
    assert toy.cli("attempt", "--attempt", "1", "--hard-stop", "2099-01-01T00:00:00+00:00", "--dry-run", *PY) == 0
    assert "up to 3 mechanical attempt(s) of 1 draw(s)" in capsys.readouterr().out
    # readme: attempt 1 misses its SEARCH text (apply, visible) and the repair passes; docstring: a hidden failure
    assert toy.attempt(1, {"attempt 2 of at most": README_GOOD, "Task readme": README_MISS, "Task docstring": COMMENT_ONLY}) == 0
    first, fixed = toy.draw("readme", 1, 0), rdraw(toy, "readme", 1)
    assert first["failed_gate"] == "apply" and first["physical_attempt"] == 1 and first["attempt_kind"] == "first"
    assert fixed["passed"] and fixed["physical_attempt"] == 2 and fixed["attempt_kind"] == "mechanical"
    assert fixed["seed"] == jl.SEED_BASE + 100 and fixed["temperature"] == 0.2
    prompt = (toy.run_dir / "prompts" / "readme" / "a1r1.txt").read_text()
    assert "This is attempt 2 of at most 5" in prompt and "SEARCH text not found in README.md" in prompt
    assert "Hello tehh world" in prompt  # its own previous answer
    sel = json.loads((toy.run_dir / "selection" / "a1" / "readme.json").read_text())
    assert (sel["selected"], sel["repair_round"], sel["physical_attempt"]) == (0, 1, 2)
    assert sel["repair_stop"] == "a draw passed every gate"
    decisions = json.loads((toy.run_dir / "repairs" / "readme.json").read_text())["decisions"]
    assert [d["due"] for d in decisions] == [True, False] and decisions[0]["from_candidate"] == 0
    md = (toy.run_dir / "reviews" / "attempt1" / "readme.md").read_text()
    assert "earlier attempts" in md and "Hello the world" in md
    # the hidden acceptance failure went straight to the review: no mechanical attempt, no a1r1 file
    doc = json.loads((toy.run_dir / "selection" / "a1" / "docstring.json").read_text())
    assert doc["selected"] is None and "hidden" in doc["repair_stop"] and doc["repair_round"] == 0
    assert not (toy.run_dir / "draws" / "docstring" / "a1r1-c0.json").exists()
    assert not (toy.run_dir / "prompts" / "docstring" / "a1r1.txt").exists()

    toy.review(1, [{"task_id": "readme", "candidate": 0, **OK},
                   {"task_id": "docstring", "candidate": None, "verdict": "defect", "description_true": None,
                    "feedback": "add() still has no docstring. Write one line that says what it returns."}])
    assert toy.attempt(2, [ans("Document add", "Adds a docstring to add().", "calc.py", "def add(a, b):",
                               'def add(a, b):\n    """Return the sum of a and b."""')]) == 0
    second = toy.draw("docstring", 2, 0)
    assert second["passed"] and second["physical_attempt"] == 2 and second["attempt_kind"] == "feedback"
    assert "This is your last try" in (toy.run_dir / "prompts" / "docstring" / "a2.txt").read_text()
    toy.review(2, [{"task_id": "docstring", "candidate": 0, **OK}])
    assert toy.cli("report") == 0
    report = json.loads((toy.run_dir / "report.json").read_text())
    rows = {r["task_id"]: r for r in report["tasks"]}
    assert (rows["readme"]["outcome"], rows["readme"]["corrected_by"], rows["readme"]["repair_rounds"]) == (
        "corrected", "mechanical", 1)
    assert (rows["docstring"]["outcome"], rows["docstring"]["corrected_by"]) == ("corrected", "frontier")
    assert rows["readme"]["draws"] == 2  # the mechanical attempt is counted in tokens and model seconds
    block = report["self_repair"]
    assert block["success_after_mechanical_repair_only"]["k"] == 1 and block["success_after_frontier_feedback"]["k"] == 1
    assert report["metrics"]["all"]["direct"] == 0 and report["metrics"]["all"]["corrected"] == 2
    assert {d["physical_attempt"] for d in report["draws"]} == {1, 2}
    assert toy.cli("prs") == 0 and "agora/junior/L1-readme -> main  [corrected]" in capsys.readouterr().out
    assert toy.cli("export-training") == 0
    rows = [json.loads(x) for split in ("train", "heldout") for x in
            (toy.run_dir / "training_export" / f"{split}.jsonl").read_text().splitlines()]
    mine = sorted((r["task_id"], r["physical_attempt"], r["label_kind"]) for r in rows if r["source"] == "junior")
    assert ("readme", 2, "junior_success") in mine and ("readme", 1, "junior_failure") in mine


def test_no_progress_stops_the_repairs_and_the_feedback_attempt_is_numbered_after_them(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = repair_toy(tmp_path, runner, monkeypatch, ["readme"])
    assert toy.attempt(1, {"attempt 3 of at most": README_GOOD, "Task readme": README_MISS}) == 0
    sel = json.loads((toy.run_dir / "selection" / "a1" / "readme.json").read_text())
    assert sel["selected"] is None and sel["repair_round"] == 1 and "same output" in sel["repair_stop"]
    assert not (toy.run_dir / "draws" / "readme" / "a1r2-c0.json").exists()
    toy.review(1, [{"task_id": "readme", "candidate": None, "verdict": "defect", "description_true": None,
                    "feedback": "Copy the line of the README exactly as it is shown."}])
    assert toy.attempt(2, [README_GOOD]) == 0
    second = toy.draw("readme", 2, 0)
    assert second["physical_attempt"] == 3 and second["seed"] == jl.SEED_BASE + 200 and second["passed"]


def test_the_limit_of_mechanical_attempts(tmp_path, runner, monkeypatch):  # noqa: F811
    switches = {"self_repair": {"max_mechanical": 1, "max_total": 3}, "draws_by_category": {"maintenance": 1}}
    toy = repair_toy(tmp_path, runner, monkeypatch, ["readme"], switches)
    other = ans("Fix typo", "Fixes it.", "README.md", "Hello tehhh world", "Hello the world")
    assert toy.attempt(1, {"attempt 3 of at most": README_GOOD, "attempt 2 of at most": other, "Task readme": README_MISS}) == 0
    sel = json.loads((toy.run_dir / "selection" / "a1" / "readme.json").read_text())
    assert sel["selected"] is None and sel["repair_stop"] == "1 mechanical attempt(s) made"
    assert "attempt 2 of at most 3" in (toy.run_dir / "prompts" / "readme" / "a1r1.txt").read_text()


LEAKY_CHECK = ["{python}", "-c", "import sys; print('HIDDEN_ACCEPTANCE_MARKER_ONLY_FOR_THE_REVIEWER'); "
                                  "sys.exit(1 if 'BROKEN' in open('calc.py').read() else 0)"]


def test_hidden_acceptance_output_never_reaches_the_junior(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = Toy(tmp_path, runner, ["docstring"], monkeypatch)
    toy.rows["docstring"]["checks"].append({"name": "a check that prints a hidden line", "cmd": LEAKY_CHECK})
    toy.rows["docstring"]["acceptance"]["visible"] = False
    toy.write_tasks(["docstring"])
    f = tmp_path / "switches.json"
    f.write_text(json.dumps({"self_repair": SR, "draws_by_category": {"improvement": 1}}))
    assert toy.freeze("--switches", str(f)) == 0 and toy.cli("selfcheck", *PY) == 0
    broken = ans("Document add", "Adds a docstring.", "calc.py", "def add(a, b):", 'def add(a, b):\n    """BROKEN."""')
    assert toy.attempt(1, [broken]) == 0
    marker = "HIDDEN_ACCEPTANCE_MARKER"
    first = toy.draw("docstring", 1, 0)
    assert first["failed_gate"] == "checks" and marker in first["gates"][-1]["repair_output"]  # recorded, for the reviewer
    prompts = list((toy.run_dir / "prompts" / "docstring").glob("*.txt"))
    assert len(prompts) == 2 and all(marker not in p.read_text() for p in prompts)
    assert "its output is withheld" in (toy.run_dir / "prompts" / "docstring" / "a1r1.txt").read_text()
    decisions = json.loads((toy.run_dir / "repairs" / "docstring.json").read_text())["decisions"]
    assert all(marker not in str(d.get("output", "")) for d in decisions)


def test_an_anchor_task_gets_no_mechanical_attempt(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = repair_toy(tmp_path, runner, monkeypatch, ["guide"])
    assert toy.attempt(1, {"attempt 2": README_GOOD, "Task guide": ans("Fix", "R", "docs/guide.md", "Use tehh tool.", "Use the tool.")}) == 0
    sel = json.loads((toy.run_dir / "selection" / "a1" / "guide.json").read_text())
    assert sel["selected"] is None and "anchor" in sel["repair_stop"]
    assert not (toy.run_dir / "draws" / "guide" / "a1r1-c0.json").exists()


# ------------------------------------------------------------------ the supervisor and the review queue

def test_the_supervisor_runs_repair_steps_before_the_review(tmp_path):
    run = fk.make_run(tmp_path, [fk.task("m1"), fk.task("m2")])
    lock = json.loads((run / "tasks.lock.json").read_text())
    lock["switches"] = jl.switches_dict(jl.parse_switches({"self_repair": SR, "draws_by_category": {"maintenance": 1}}))
    (run / "tasks.lock.json").write_text(json.dumps(lock))
    fk.write(run / "selfcheck.json", {"tasks_sha256": lock["tasks_sha256"],
                                      "results": {t: {"ok": True, "problems": []} for t in ("m1", "m2")}})

    def plan():
        return sup.plan(sup.RunView(run), sup.Config(), adopted_at=fk.T0, acks={}, now=fk.T0)

    p = plan()
    assert p.steps[0].key == "attempt-1-main" and p.steps[0].gpu
    for tid in ("m1", "m2"):
        fk.write(run / "draws" / tid / "a1-c0.json", {"task_id": tid, "attempt": 1, "candidate": 0, "gated": True,
                                                      "passed": False, "failed_gate": "apply", "model_seconds": 2.0})
    fk.write(run / "repairs" / "m1.json", {"decisions": [{"round": 0, "due": True}]})
    fk.write(run / "selection" / "a1" / "m2.json", {"task_id": "m2", "attempt": 1, "selected": None, "repair_round": 0})
    p = plan()
    assert [s.key for s in p.steps] == ["repair-1-main"] and p.steps[0].gpu and p.steps[0].args[:2] == ("--attempt", "1")
    assert p.phase == "main: mechanical repair" and not p.items  # no review item while a repair is due
    fk.write(run / "draws" / "m1" / "a1r1-c0.json", {"task_id": "m1", "attempt": 1, "candidate": 0, "gated": True,
                                                     "passed": True, "repair_round": 1, "physical_attempt": 2,
                                                     "model_seconds": 1.0, "diff": "d", "title": "t", "rationale": "r"})
    fk.write(run / "selection" / "a1" / "m1.json", {"task_id": "m1", "attempt": 1, "selected": 0, "repair_round": 1})
    view = sup.RunView(run)
    assert [d["physical_attempt"] for d in view.reviewed_draws("m1", 1)] == [2] and len(view.all_draws("m1")) == 2
    assert view.gpu_seconds()["model_seconds"] == 5.0 and not view.repair_due("m1")
    p = plan()
    assert [i.kind for i in p.items] == ["review"] and p.items[0].task_ids == ("m1", "m2")
    packets = rq.pending_reviews(view)
    assert [(t.id, n) for t, n, _ in packets] == [("m1", 1), ("m2", 1)]
    packet = rq.build_packet(view, packets[0][0], 1, packets[0][2])
    assert packet["ok"] and packet["data"]["candidate"] == 0
    fk.add_reviews(run, 1, [fk.ok("m1"), fk.defect("m2", None)])
    facts = sup.RunView(run).facts()
    assert (facts["m1"].outcome, facts["m1"].complete) == ("corrected", True)
    assert facts["m2"].owed == "attempt 2"


def test_frontier_texts_in_a_run_with_repairs():
    text = jl.producer_statement("frontier", model="m", model_digest="d", k=3, candidate=None, self_repair=True)
    assert "did not solve this task in its tries" in text and "twice" not in text
    assert "twice" in jl.producer_statement("frontier", model="m", model_digest="d", k=3, candidate=None)
    assert "did not solve the task in its tries" in jl.commit_message(task(), producer="frontier", model="m",
                                                                     model_digest="d", self_repair=True)


def test_a_run_of_reserve_rows_counts_nothing_so_the_check_freezes_them_as_main_rows():
    """PREREG_LOOP2 section 6: the 10 reserve tasks of loop 1 are frozen with --shape free and without 'set'."""
    reserve = [jl.parse_task(fk.task(f"r{i}", set="reserve", cluster=f"c{i}")) for i in range(3)]
    assert jl.counted_tasks(reserve, {})["counted"] == []
    main = [jl.parse_task({k: v for k, v in fk.task(f"r{i}", cluster=f"c{i}").items() if k != "set"}) for i in range(3)]
    assert jl.counted_tasks(main, {})["counted"] == ["r0", "r1", "r2"]
    assert [t.content_sha256 for t in main] != [t.content_sha256 for t in reserve]  # their own runs, never paired


def test_the_review_of_a_repaired_draw_and_its_pr(tmp_path, runner, monkeypatch):  # noqa: F811
    switches = {"self_repair": SR, "strict_blocks": True, "draws_by_category": {"maintenance": 1}}
    toy = repair_toy(tmp_path, runner, monkeypatch, ["readme"], switches)
    two = ("TITLE: Fix the README\nRATIONALE: Two fixes.\nFILE: README.md\n<<<<<<< SEARCH\n# Proj\n=======\n# Project\n"
           ">>>>>>> REPLACE\n\n<<<<<<< SEARCH\nHello teh world\n=======\nHello the world\n>>>>>>> REPLACE\n")
    assert toy.attempt(1, {"attempt 2 of at most": two, "Task readme": README_MISS}) == 0
    fixed = rdraw(toy, "readme", 1)
    assert fixed["passed"] and fixed["gates"][0]["attached_blocks"] == 1 and fixed["attempt_kind"] == "mechanical"
    loop = runner.Loop(runner.build_parser().parse_args(
        ["report", "--run-dir", str(toy.run_dir), "--cache", str(toy.cache), "--remote-base", str(toy.base),
         "--allow-local-remote"]))
    loop.candidate_tree(loop.by_id["readme"], fixed, tmp_path / "copy")  # strict parsing again, no Refused
    assert "# Project\nHello the world" in (tmp_path / "copy" / "README.md").read_text()
    toy.review(1, [{"task_id": "readme", "candidate": 0, **OK}])
    assert toy.cli("prs", "--open-prs", "--private-names-file", str(toy.names_file)) == 0
    body = toy.gh.prs[1]["body"]
    assert "**Junior, after mechanical repair.**" in body and "at attempt 2 (candidate 1 of 1)" in body
    record = json.loads((toy.run_dir / "prs" / "readme.json").read_text())
    assert record["producer"] == "corrected" and record["corrected_by"] == "mechanical"

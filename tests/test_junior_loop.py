"""Guided junior PR loop: unit tests of the deterministic core (no GPU, no network, no subprocess)."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from agora_control import junior_loop as jl
from agora_control import ow_autonomy as ow
from agora_control.loops.pr_swarm_loop import parse_pr_task_contract

SHA = "a" * 40
NOW = dt.datetime(2026, 12, 24, 12, 0, tzinfo=dt.timezone.utc)


def task_row(**over):
    row = {"id": "t1", "loop": 1, "repo": "own/proj", "base_sha": SHA, "category": "maintenance",
           "specialisation": "python", "allowed_files": ["README.md"],
           "guide": "Fix the typo 'teh' in README.md. Readers stumble on it.",
           "acceptance": {"cmd": ["grep", "-q", "Hello the world", "README.md"]},
           "pr_title": "Fix a typo in the README", "pr_body": "Fixes the typo `teh` in the README."}
    row.update(over)
    return row


def mutation_row(**over):
    return task_row(id="t2", category="tests", allowed_files=["tests/test_sub.py"],
                    guide="Add a test for sub() in calc.py.",
                    checks=[{"name": "existing tests", "cmd": ["{python}", "-m", "pytest", "-q"], "timeout_s": 120}],
                    acceptance={"cmd": ["{python}", "-m", "pytest", "-q", "tests/test_sub.py"],
                                "files": {"tests/conftest_acc.py": "ACCEPTANCE_SECRET_LINE = 'only the reviewer sees this'\n"}},
                    mutation={"path": "calc.py", "search": "return a - b", "replace": "return a + b"},
                    pr_title="Add a test for sub", pr_body="Adds a unit test for `sub`.", **over)


# ------------------------------------------------------------------ task file

def test_parse_task_defaults_and_content_hash():
    t = jl.parse_task(task_row())
    assert (t.role, t.pilot, t.base_branch, t.cluster) == ("main", False, "main", "own/proj::README.md")
    assert t.acceptance.visible is False and t.mutation is None and t.checks == ()
    # the content hash ignores the loop number: an anchor task is the same task in every loop
    assert t.content_sha256 == jl.parse_task(task_row(loop=7)).content_sha256
    assert t.content_sha256 != jl.parse_task(task_row(guide="Fix the typo.")).content_sha256
    t2 = jl.parse_task(mutation_row(context_files=[{"path": "calc.py", "lines": [1, 20]}, {"path": "README.md"}],
                                 env={"MPLBACKEND": "Agg"}, prepare=[{"cmd": ["cargo", "fetch"]}],
                                 prepared_dirs=[".lake"], cluster="c9", set="reserve"))
    assert t2.mutation.path == "calc.py" and t2.checks[0].name == "existing tests" and t2.checks[0].timeout_s == 120
    assert t2.context_files[0].ranges == ((1, 20),) and t2.context_files[1].ranges == ()
    assert t2.env == (("MPLBACKEND", "Agg"),) and t2.prepare[0].name == "cargo" and t2.role == "reserve"
    assert jl.required_gates(t2)[-1] == "mutation" and "mutation" not in jl.required_gates(t)


@pytest.mark.parametrize("over,match", [
    ({"extra": 1}, "unknown task keys"),
    ({"id": "bad id"}, "bad task id"),
    ({"loop": 11}, "loop must be"),
    ({"loop": True}, "loop must be"),
    ({"repo": "noslash"}, "owner/name"),
    ({"base_branch": "a..b"}, "base_branch"),
    ({"base_sha": "abc123"}, "40-hex"),
    ({"category": "feature"}, "category"),
    ({"specialisation": "go"}, "specialisation"),
    ({"set": "holdout"}, "set must be"),
    ({"pilot": "yes"}, "pilot must be"),
    ({"set": "anchor", "pilot": True}, "only a main task"),
    ({"allowed_files": []}, "1 to 5 files"),
    ({"allowed_files": ["a.md", "a.md"]}, "duplicate allowed_files"),
    ({"allowed_files": ["../x.md"]}, "escapes"),
    ({"allowed_files": [7]}, "must be a string"),
    ({"allowed_files": [".github/workflows/ci.yml"]}, "off limits"),
    ({"allowed_files": ["pyproject.toml"]}, "off limits"),
    ({"context_files": "calc.py"}, "must be a list"),
    ({"context_files": [{"lines": [1, 2]}]}, "path, lines"),
    ({"context_files": [{"path": "a.py", "lines": [3, 1]}]}, "1-based"),
    ({"context_files": [{"path": "a.py"}, {"path": "a.py"}]}, "duplicate context_files"),
    ({"guide": "  "}, "guide must be"),
    ({"guide": "Do this:\nFILE: a.py\n<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE\n"}, "SEARCH/REPLACE"),
    ({"checks": {"cmd": ["x"]}}, "expected a list"),
    ({"checks": [{"cmd": "pytest -q"}]}, "argv, not a shell line"),
    ({"checks": [{"cmd": ["x"], "shell": True}]}, "name, cmd, timeout_s"),
    ({"checks": [{"cmd": ["x"], "timeout_s": 0}]}, "timeout_s"),
    ({"acceptance": {"files": {}}}, "acceptance must be"),
    ({"acceptance": {"cmd": []}}, "non-empty list"),
    ({"acceptance": {"cmd": ["x"], "files": {"a.py": 3}}}, "path to its text"),
    ({"acceptance": {"cmd": ["x"], "files": {"README.md": "x"}}}, "also an allowed file"),
    ({"acceptance": {"cmd": ["x"], "visible": "no"}}, "visible must be"),
    ({"mutation": {"path": "calc.py", "search": "x"}}, "path, search, replace"),
    ({"mutation": {"path": "calc.py", "search": "x", "replace": "x"}}, "different replace"),
    ({"category": "tests"}, "needs a mutation"),
    ({"pr_title": "two\nlines"}, "pr_title"),
    ({"pr_body": ""}, "pr_body"),
    ({"pr_body": "see\n```yaml\nx: 1\n```"}, "yaml block"),
    ({"pr_body": "Log is in /home/someone/run.log"}, "not safe for a public repository"),
    ({"pr_title": "Mail me at someone@example.org"}, "not safe for a public repository"),
    ({"cluster": "x" * 201}, "cluster"),
    ({"prepared_dirs": ".lake"}, "prepared_dirs must be a list"),
    ({"env": {"A": 1}}, "env must map"),
    ({"env": {"OPENAI_API_KEY": "x"}}, "not allowed"),
    ({"env": {"PATH": "/x"}}, "not allowed"),
])
def test_parse_task_refusals(over, match):
    with pytest.raises(jl.TaskError, match=match):
        jl.parse_task(task_row(**over))


def test_parse_task_needs_an_object_and_every_required_key():
    with pytest.raises(jl.TaskError, match="JSON object"):
        jl.parse_task([1])
    row = task_row()
    del row["guide"]
    with pytest.raises(jl.TaskError, match="missing task keys"):
        jl.parse_task(row)


def test_load_tasks_and_frozen_check(tmp_path):
    f = tmp_path / "tasks.jsonl"
    f.write_text(json.dumps(task_row()) + "\n" + json.dumps(mutation_row()) + "\n")
    tasks, sha = jl.load_tasks(f)
    assert [t.id for t in tasks] == ["t1", "t2"] and sha == jl.sha256_bytes(f.read_bytes())
    lock = jl.freeze_record(sha, {"loop": 1}, "codefp", NOW)
    assert lock["frozen_at"] == "2026-12-24T12:00:00+00:00" and lock["tasks_sha256"] == sha
    jl.check_frozen(lock, f.read_bytes())
    with pytest.raises(jl.TaskError, match="changed after the freeze"):
        jl.check_frozen(lock, f.read_bytes() + b"\n")
    for text, match in (("", "empty"), (json.dumps(task_row()) + "\n\n", "blank line"), ("{not json\n", "not JSON"),
                        (json.dumps(task_row(loop=0)) + "\n", "line 1: task t1: loop"),
                        (json.dumps(task_row()) + "\n" + json.dumps(task_row()) + "\n", "duplicate task id")):
        with pytest.raises(jl.TaskError, match=match):
            jl.parse_tasks_text(text)


def _loop_rows():
    repos = [f"own/r{i}" for i in range(5)]
    rows = []
    for i in range(100):
        rows.append(task_row(id=f"m{i:03d}", repo=repos[i % 5], pilot=i < 10, cluster=f"main-{i}"))
    rows += [task_row(id=f"a{i:02d}", repo=repos[i % 5], set="anchor", cluster=f"anchor-{i}") for i in range(20)]
    rows += [task_row(id=f"r{i:02d}", repo=repos[i % 5], set="reserve", cluster=f"reserve-{i}") for i in range(10)]
    return rows


def test_task_set_shape_of_a_real_loop():
    tasks = [jl.parse_task(r) for r in _loop_rows()]
    s = jl.check_task_set(tasks)
    assert (s["main"], s["pilot"], s["anchor"], s["reserve"]) == (100, 10, 20, 10)
    assert set(s["pilot_per_repo"].values()) == {2} and s["categories"]["maintenance"] == 100
    free = jl.check_task_set(tasks[:3], shape="free")
    assert free["n_tasks"] == 3 and free["shape"] == "free"

    def broken(change, match):
        rows = _loop_rows()
        change(rows)
        with pytest.raises(jl.TaskError, match=match):
            jl.check_task_set([jl.parse_task(r) for r in rows])

    broken(lambda r: r.pop(50), "100 main tasks")
    broken(lambda r: r.pop(105), "anchor set has 20")
    broken(lambda r: [x.update(repo="own/r0") for x in r], "5 repositories")
    broken(lambda r: r[0].update(pilot=False), "pilot set must hold 2")
    broken(lambda r: r.pop(125), "reserve set must hold 2")
    broken(lambda r: r[1].update(loop=2), "one loop")
    broken(lambda r: r[100].update(cluster="main-3"), "anchor clusters are shared")
    with pytest.raises(jl.TaskError, match="unknown shape"):
        jl.check_task_set(tasks, shape="x")


def test_sets_are_drawn_with_a_seed_and_keep_anchor_clusters_apart():
    inventory = []
    for r in range(5):
        for i in range(26):  # 26 per repository: 20 main (2 pilot), 4 anchor, 2 reserve
            row = task_row(id=f"r{r}-{i:02d}", repo=f"own/r{r}", cluster=f"r{r}-file-{i // 2}")
            inventory.append(row)
    drawn = jl.assign_sets(inventory, seed=20261224)
    assert [d["id"] for d in drawn] == [r["id"] for r in inventory] and "set" not in inventory[0]  # input untouched
    summary = jl.check_task_set([jl.parse_task(d) for d in drawn])  # the shape of a real loop, anchor clusters apart
    assert (summary["main"], summary["pilot"], summary["anchor"], summary["reserve"]) == (100, 10, 20, 10)
    assert drawn == jl.assign_sets(inventory, seed=20261224)            # same seed, same draw
    other = jl.assign_sets(inventory, seed=1)
    assert [d["set"] for d in other] != [d["set"] for d in drawn]       # another seed, another draw
    no_cluster = [task_row(id=f"n{i}", allowed_files=[f"docs/f{i}.md"]) for i in range(3)]
    free = jl.assign_sets(no_cluster, seed=3, anchor_per_repo=1, reserve_per_repo=0, pilot_per_repo=0)
    assert sum(d["set"] == "anchor" for d in free) == 1 and free[0]["cluster"] == "own/proj::docs/f0.md"  # default cluster
    for bad, match in (([{**inventory[0], "set": "main"}], "already carries"), ([{"id": "x"}], "needs id, repo"),
                       ([task_row(id=f"t{i}", cluster="one") for i in range(6)], "cannot fill an anchor set"),
                       ([task_row(id=f"t{i}", cluster=f"c{i}") for i in range(5)], "too few tasks")):
        with pytest.raises(jl.TaskError, match=match):
            jl.assign_sets(bad, seed=1)


def test_dry_run_shape_is_five_tasks_on_one_repository_and_one_specialisation():
    rows = [task_row(id=f"d{i}", cluster=f"c{i}") for i in range(5)]
    rows[0]["set"] = "dryrun"                       # the role may be written, or left out
    tasks = [jl.parse_task(r) for r in rows]
    s = jl.check_task_set(tasks, shape="dryrun")
    assert (s["dryrun"], s["main"], s["pilot"], s["anchor"], s["shape"]) == (5, 0, 0, 0, "dryrun")
    assert (s["dryrun_repo"], s["dryrun_specialisation"], s["categories"]["maintenance"]) == ("own/proj", "python", 5)
    dry = jl.as_dryrun(tasks)
    assert {t.role for t in dry} == {"dryrun"} and tasks[1].role == "main"   # the input is not changed
    # never counted in a loop, never an anchor
    counted = jl.counted_tasks(dry, {t.id: ["h1"] for t in dry})
    assert counted["counted"] == [] and counted["dryrun"] == [f"d{i}" for i in range(5)]

    def refused(change, match):
        bad = [dict(r) for r in rows]
        change(bad)
        with pytest.raises(jl.TaskError, match=match):
            jl.check_task_set([jl.parse_task(r) for r in bad], shape="dryrun")

    refused(lambda r: r.pop(), "exactly 5 tasks, found 4")
    refused(lambda r: r.append(task_row(id="d5", cluster="c5")), "exactly 5 tasks, found 6")
    refused(lambda r: r[1].update(repo="own/other"), "one repository")
    refused(lambda r: r[1].update(specialisation="rust"), "one specialisation")
    refused(lambda r: r[1].update(set="anchor"), "not an anchor, a reserve or a pilot")
    refused(lambda r: r[1].update(pilot=True), "not an anchor, a reserve or a pilot")
    # the file of a real loop holds no dry-run task
    loop_rows = _loop_rows()
    loop_rows.append(task_row(id="dx", set="dryrun", cluster="dx"))
    with pytest.raises(jl.TaskError, match="holds no dry-run task"):
        jl.check_task_set([jl.parse_task(r) for r in loop_rows])
    with pytest.raises(jl.TaskError, match="only a main task can be a pilot"):
        jl.parse_task(task_row(set="dryrun", pilot=True))


def test_dry_run_pr_is_labelled_drafted_and_not_merged_without_the_switch():
    dry = jl.as_dryrun([jl.parse_task(task_row())])[0]
    assert jl.pr_labels(dry) == ["agora:junior-loop", "agora:junior-dryrun"]
    assert jl.pr_labels(jl.parse_task(task_row())) == ["agora:junior-loop"]
    body = _body("direct", task=dry)
    assert "part of the **dry run** of the loop harness (5 tasks)" in body and "dry run" not in _body("direct")
    refused = jl.merge_decision(**merge_inputs(task=dry))
    assert refused["merge"] is False and refused["reasons"] == ["dry_run_pr_is_not_merged_without_include_dryrun"]
    assert jl.merge_decision(**merge_inputs(task=dry, include_dryrun=True))["merge"] is True
    row = jl.training_rows(dry, prompts={1: "P"}, selected={}, reviews={},
                           draws=[{"attempt": 1, "candidate": 0, "passed": False, "failed_gate": "parse"}])[0]
    assert row["role"] == "dryrun"


def test_harness_changes_name_the_files_and_settings_that_changed(tmp_path):
    a, b = tmp_path / "a.py", tmp_path / "b.py"
    a.write_text("x = 1\n")
    b.write_text("y = 2\n")
    h1 = jl.harness_file_hashes([b, a])
    assert list(h1) == ["a.py", "b.py"] and h1["a.py"] == jl.sha256_bytes(b"x = 1\n")
    b.write_text("y = 3\n")
    h2 = jl.harness_file_hashes([a, b])
    before = {"harness_files": h1, "run_config": {"k": 3, "num_ctx": 8192}, "receipt_sha256": "abc"}
    same = jl.harness_changes(before, {"harness_files": h1, "run_config": {"k": 3, "num_ctx": 8192}})
    assert same == {"harness_changed": False, "files_changed": [], "settings_changed": [], "compared_with_receipt": "abc"}
    diff = jl.harness_changes(before, {"harness_files": h2, "run_config": {"k": 3, "num_ctx": 4096, "think": "off"}})
    assert diff["harness_changed"] and diff["files_changed"] == ["b.py"] and diff["settings_changed"] == ["num_ctx", "think"]
    assert jl.harness_changes({}, {})["harness_changed"] is False


def test_harness_fingerprint_changes_with_code_and_settings(tmp_path):
    a, b = tmp_path / "a.py", tmp_path / "b.py"
    a.write_text("x = 1\n")
    b.write_text("y = 2\n")
    fp = jl.harness_fingerprint([a, b])
    assert fp == jl.harness_fingerprint([b, a])
    b.write_text("y = 3\n")
    assert fp != jl.harness_fingerprint([a, b])
    assert jl.config_fingerprint(fp, {"k": 3}) != jl.config_fingerprint(fp, {"k": 4})
    assert jl.config_fingerprint(fp, {"k": 3, "m": "q"}) == jl.config_fingerprint(fp, {"m": "q", "k": 3})


# ------------------------------------------------------------------ time

def test_times_use_plus_zero_zero_never_z():
    assert jl.iso_utc(dt.datetime(2026, 12, 25, 5, 30, 1, 999, tzinfo=dt.timezone(dt.timedelta(hours=1)))) == \
        "2026-12-25T04:30:01+00:00"
    assert jl.parse_utc("2026-12-25T04:30:00+00:00") == dt.datetime(2026, 12, 25, 4, 30, tzinfo=dt.timezone.utc)
    for bad in ("2026-12-25T04:30:00Z", "2026-12-25T04:30:00", "2026-12-25T05:30:00+01:00", 5):
        with pytest.raises(ValueError, match="never 'Z'"):
            jl.parse_utc(bad)
    assert jl.parse_github_time("2026-12-24T14:09:44Z") == jl.parse_github_time("2026-12-24T14:09:44+00:00")


# ------------------------------------------------------------------ feedback rule

def test_feedback_may_not_carry_the_solution():
    jl.check_no_solution("Your test never calls sub(). Call it with two numbers and compare with the expected value.")
    jl.check_no_solution("Use the same style as:\n```python\nassert add(1, 2) == 3\n```\nbut for sub.")
    five = "```\n" + "\n".join(f"l{i}" for i in range(5)) + "\n```"
    six = "```\n" + "\n".join(f"l{i}" for i in range(6)) + "\n```"
    jl.check_no_solution(five)
    assert jl.longest_fence(five) == 5 and jl.longest_fence("~~~\na\nb\n") == 2 and jl.longest_fence("no fence") == 0
    for text, match in (
            (six, "code fence of 6 lines"),
            ("```\n" + "x\n" * 9, "code fence of 9 lines"),  # a fence that is never closed
            ("FILE: a.py\n<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE", "SEARCH/REPLACE"),
            ("apply this\n=======\n", "SEARCH/REPLACE"),
            ("diff --git a/x b/x\n", "unified diff"),
            ("@@ -1,2 +1,2 @@\n-a\n+b\n", "unified diff"),
            ("--- a/calc.py\n+++ b/calc.py\n", "unified diff"),
            ("x" * (jl.MAX_FEEDBACK_CHARS + 1), "too long")):
        with pytest.raises(jl.FeedbackRefused, match=match):
            jl.check_no_solution(text)
    assert issubclass(jl.FeedbackRefused, ow.PolicyViolation)


def test_feedback_may_not_quote_a_hidden_acceptance_file():
    hidden = jl.parse_task(mutation_row())
    jl.check_feedback(hidden, "Your test asserts nothing about sub().")
    with pytest.raises(jl.FeedbackRefused, match="hidden acceptance file"):
        jl.check_feedback(hidden, "Hint:   ACCEPTANCE_SECRET_LINE = 'only the reviewer sees this'")
    row = mutation_row()
    row["acceptance"]["visible"] = True
    jl.check_feedback(jl.parse_task(row), "ACCEPTANCE_SECRET_LINE = 'only the reviewer sees this'")


# ------------------------------------------------------------------ prompt

def test_prompt_hides_the_acceptance_check_unless_visible():
    t = jl.parse_task(mutation_row(context_files=[{"path": "calc.py", "lines": [2, 3]}]))
    files = {"calc.py": "def add(a, b):\n    return a + b\ndef sub(a, b):\n    return a - b\n", "tests/test_sub.py": None}
    p = jl.task_prompt(t, files)
    assert "ACCEPTANCE_SECRET_LINE" not in p and "acceptance check" not in p
    assert "=== FILE: calc.py (lines 2-3 of 4) ===\n    return a + b\ndef sub(a, b):" in p
    assert "- tests/test_sub.py (does not exist yet: create it with an empty SEARCH)" in p and "empty SEARCH section" in p
    # a file that does not exist gets one line and no FILE block: nothing in it looks like text to copy into SEARCH
    assert "=== FILE: tests/test_sub.py" not in p and "(this file does not exist yet" not in p
    assert "tests/test_sub.py: this file does not exist yet, there is no text to copy into SEARCH." in p
    assert "Add a test for sub() in calc.py." in p and p.rstrip().endswith("Keep the total change under 100 lines.")
    assert [c.path for c in jl.prompt_paths(t)] == ["calc.py", "tests/test_sub.py"]
    row = mutation_row()
    row["acceptance"]["visible"] = True
    shown = jl.task_prompt(jl.parse_task(row), files)
    assert "ACCEPTANCE_SECRET_LINE" in shown and "command: {python} -m pytest -q tests/test_sub.py" in shown
    whole = jl.show_file("a.md", "one\ntwo\n", (1, 50))
    assert whole == "=== FILE: a.md ===\none\ntwo\n=== END FILE ==="


def test_correction_prompt_and_budget():
    t = jl.parse_task(task_row())
    files = {"README.md": "# Proj\nHello teh world\n"}
    corr = jl.Correction(previous_answer="TITLE: x\n" + "y" * 3000, mechanical="Gate 'apply' failed: SEARCH text not found",
                         feedback="Copy the line exactly as it is in the file.")
    p = jl.task_prompt(t, files, corr)
    assert "second and last try" in p and "Copy the line exactly" in p and "Gate 'apply' failed" in p
    assert "y" * 1190 in p and "y" * 1300 not in p  # the first answer is cut
    assert "your previous answer (NOT the current file content); it may be cut here:" in p
    assert "it was NOT applied: the files shown above are the original files" in p
    assert "it may be cut here" not in jl.task_prompt(t, files, corr, with_previous=False)
    assert "(nothing)" in jl.task_prompt(t, files, jl.Correction("", "", "fb"))
    ok = jl.build_prompt(t, files)
    assert (jl.NUM_CTX, jl.NUM_PREDICT) == (8192, 2048)  # the loop default; both are parameters of the runner
    assert ok["fits"] and ok["budget_tokens"] == 8192 - 2048 - 344 == 5800 and len(ok["prompt_sha256"]) == 64
    assert ok["estimated_tokens"] == jl.estimate_tokens(jl.JUNIOR_SYSTEM_PROMPT) + jl.estimate_tokens(ok["prompt"])
    # a correction that does not fit first drops the copy of the first answer
    tight = jl.build_prompt(t, files, corr, num_ctx=jl.NUM_PREDICT + jl.PROMPT_MARGIN_TOKENS + ok["estimated_tokens"] + 260)
    assert tight["dropped_previous_answer"] and tight["fits"] and "it may be cut here" not in tight["prompt"]
    big = jl.build_prompt(t, {"README.md": "x" * 20000})
    assert not big["fits"] and big["estimated_tokens"] > big["budget_tokens"]
    assert jl.build_prompt(t, {"README.md": "x" * 20000}, num_ctx=16384)["fits"]  # the context is a parameter


def test_edit_rules_are_in_the_system_prompt_every_task_prompt_and_before_the_feedback():
    rules = (jl.RULE_SEARCH_ORIGINAL, jl.RULE_CREATE_FILE)
    assert rules == ("SEARCH must copy text of the ORIGINAL file as shown in this prompt, never text of an earlier answer.",
                     "To create a new file, leave SEARCH empty and put the whole file in REPLACE.")
    assert all(r in jl.JUNIOR_SYSTEM_PROMPT for r in rules)
    t = jl.parse_task(task_row())
    files = {"README.md": "# Proj\nHello teh world\n"}
    first = jl.task_prompt(t, files)
    assert all(first.count(r) == 1 for r in rules) and first.index(jl.EDIT_RULES) < first.index("Answer in EXACTLY")
    corr = jl.Correction(previous_answer="TITLE: x\nFILE: README.md\n<<<<<<< SEARCH\nHello the world\n=======\nHi\n"
                                         ">>>>>>> REPLACE", mechanical="Gate 'apply' failed: SEARCH text not found",
                         feedback="Keep the greeting, fix the typo only.")
    for with_previous in (True, False):
        second = jl.task_prompt(t, files, corr, with_previous=with_previous)
        assert all(second.count(r) == 2 for r in rules)  # once right before the feedback, once with the format
        feedback_at = second.index("Feedback from the senior reviewer")
        again = second.index("Before the feedback, the edit rules again:")
        assert second.index("What the automatic checks said") < again < feedback_at
        assert all(again < second.index(r, again) < feedback_at for r in rules)
    # the previous answer is labelled, and it comes after the original file, never in its place
    second = jl.task_prompt(t, files, corr)
    label = second.index("your previous answer (NOT the current file content")
    assert second.index("=== FILE: README.md ===\n# Proj\nHello teh world\n=== END FILE ===") < label
    assert second.index("Hello the world") > label


def test_first_prompt_keeps_room_for_the_largest_correction_round():
    t = jl.parse_task(task_row())
    budget = jl.NUM_CTX - jl.NUM_PREDICT - jl.PROMPT_MARGIN_TOKENS
    # the largest first prompt that selfcheck accepts
    base = jl.build_prompt(t, {"README.md": ""})
    filler = (budget - jl.CORRECTION_RESERVE_TOKENS - base["estimated_tokens"]) * 3 - 3
    files = {"README.md": "x" * filler}
    first = jl.build_prompt(t, files)
    assert first["leaves_room_for_correction"] and budget - jl.CORRECTION_RESERVE_TOKENS - first["estimated_tokens"] <= 2
    assert not jl.build_prompt(t, {"README.md": "x" * (filler + 30)})["leaves_room_for_correction"]
    # the largest correction: a full first answer, feedback at its limit, a gate detail and an output tail at theirs
    worst = jl.Correction(previous_answer="a" * 5000, feedback="f" * jl.MAX_FEEDBACK_CHARS,
                          mechanical=jl.mechanical_summary(t, {"failed_gate": "checks", "gates": [
                              jl.gate("checks", "failed", "d" * 900, tail="t" * 900)]}))
    second = jl.build_prompt(t, files, worst)
    assert second["fits"] and not second["dropped_previous_answer"] and second["leaves_room_for_correction"]
    assert second["estimated_tokens"] - first["estimated_tokens"] <= jl.CORRECTION_RESERVE_TOKENS


def test_prompt_token_block_reads_the_measured_sizes():
    draws = [{"tokens": {"prompt": 5200}, "estimated_prompt_tokens": 5600},
             {"tokens": {"prompt": 6200}, "estimated_prompt_tokens": 5700},      # leaves less than 2048 for the answer
             {"tokens": {"prompt": 8192}, "estimated_prompt_tokens": 5750},      # reached the context: Ollama cut it
             {"tokens": {"prompt": 0}, "estimated_prompt_tokens": 9000, "failed_gate": "prompt"}]  # never sent
    b = jl.prompt_token_block(draws, num_ctx=8192, num_predict=2048)
    assert b == {"num_ctx": 8192, "num_predict": 2048, "budget_tokens": 5800, "draws_with_a_model_call": 3,
                 "max_measured_prompt_tokens": 8192, "max_estimated_prompt_tokens": 9000, "answers_with_less_room": 2,
                 "prompts_at_or_over_context": 1, "prompt_gate_failures": 1}
    assert jl.prompt_token_block([], num_ctx=4096, num_predict=2048)["max_measured_prompt_tokens"] == 0


def test_draw_params_and_thinking():
    assert jl.draw_params(1, 0) == {"seed": jl.SEED_BASE, "temperature": 0.2}
    assert jl.draw_params(1, 2) == {"seed": jl.SEED_BASE + 2, "temperature": 0.7}
    assert jl.draw_params(2, 5, seed_base=10, temperatures=[0.1]) == {"seed": 115, "temperature": 0.1}
    assert jl.strip_thinking("<think>plan the edit</think>\nTITLE: x") == ("TITLE: x", 13)
    assert jl.strip_thinking("<think>cut by the token limit") == ("", 22)
    assert jl.strip_thinking("TITLE: x") == ("TITLE: x", 0)


# ------------------------------------------------------------------ gates

def _gates(*pairs):
    return [jl.gate(n, s) for n, s in pairs]


def test_draw_verdict_fails_closed():
    plain, tests = jl.parse_task(task_row()), jl.parse_task(mutation_row())
    full = [("parse", "passed"), ("apply", "passed"), ("policy", "passed"), ("public", "passed"), ("scope", "passed"),
            ("checks", "not_applicable"), ("acceptance", "passed")]
    assert jl.draw_verdict(plain, _gates(*full)) == (True, None)
    # "not_applicable" is a pass only for a task that declares no repository check
    assert jl.draw_verdict(tests, _gates(*full, ("mutation", "passed"))) == (False, "checks")
    with_checks = [p if p[0] != "checks" else ("checks", "passed") for p in full]
    assert jl.draw_verdict(tests, _gates(*with_checks)) == (False, "mutation")  # missing gate = not passed
    assert jl.draw_verdict(tests, _gates(*with_checks, ("mutation", "passed"))) == (True, None)
    assert jl.draw_verdict(plain, _gates(*full[:-1], ("acceptance", "not_run"))) == (False, "acceptance")
    assert jl.draw_verdict(plain, _gates(("parse", "passed"), ("apply", "not_run"), ("policy", "failed"))) == (False, "policy")
    assert jl.draw_verdict(plain, []) == (False, "parse")
    assert jl.draw_verdict(plain, _gates(("prompt", "failed"))) == (False, "prompt")
    for bad in (("review", "passed"), ("parse", "maybe")):
        with pytest.raises(ValueError):
            jl.gate(*bad)


def test_scope_furthest_draw_and_mechanical_summary():
    t = jl.parse_task(task_row())
    jl.check_scope(t, ["README.md"])
    with pytest.raises(ow.PolicyViolation, match="outside the task scope"):
        jl.check_scope(t, ["README.md", "calc.py"])
    d_parse = {"candidate": 0, "passed": False, "failed_gate": "parse", "gates": _gates(("parse", "failed"))}
    d_checks = {"candidate": 1, "passed": False, "failed_gate": "checks",
                "gates": [jl.gate("checks", "failed", "check 'pytest' failed", tail="E assert 1 == 2")]}
    d_acc = {"candidate": 2, "passed": False, "failed_gate": "acceptance",
             "gates": [jl.gate("acceptance", "failed", "rc=1", tail="SECRET OUTPUT OF THE HIDDEN TEST")]}
    assert jl.furthest_draw([d_parse, d_checks]) is d_checks and jl.furthest_draw([]) is None
    assert jl.furthest_draw([d_acc, {"candidate": 3, "passed": True}])["candidate"] == 3
    assert jl.furthest_draw([{"candidate": 0, "failed_gate": None}])["candidate"] == 0
    assert jl.mechanical_summary(t, None) == "No answer was produced."
    assert "did not accept" in jl.mechanical_summary(t, {"passed": True})
    assert jl.mechanical_summary(t, d_checks) == "Gate 'checks' failed: check 'pytest' failed\nOutput tail:\nE assert 1 == 2"
    hidden = jl.mechanical_summary(t, d_acc)
    assert "SECRET OUTPUT" not in hidden and "not shown to you" in hidden
    tests = jl.parse_task(mutation_row())
    assert "deliberately broken" in jl.mechanical_summary(tests, {"failed_gate": "mutation", "gates": []})
    row = task_row()
    row["acceptance"]["visible"] = True
    assert "SECRET OUTPUT" in jl.mechanical_summary(jl.parse_task(row), d_acc)  # visible check: its output may be told


# ------------------------------------------------------------------ selection (judge = ranking only)

def test_judge_scores_only_order_candidates_that_passed():
    draws = [{"candidate": 0, "passed": False}, {"candidate": 1, "passed": True}, {"candidate": 2, "passed": True},
             {"candidate": 3, "passed": True}]
    assert jl.select_candidate(draws) == {"selected": 1, "rule": "first_passing", "passing": [1, 2, 3]}
    # the failed draw has the best score and is still never selected
    ranked = jl.select_candidate(draws, {0: 99.0, 1: -2.0, 2: 5.0})
    assert ranked["selected"] == 2 and ranked["rule"] == "judge_ranked" and ranked["scores"] == {"1": -2.0, "2": 5.0, "3": None}
    assert jl.select_candidate(draws, {1: 1.0, 2: 1.0})["selected"] == 1  # tie: draw order
    assert jl.select_candidate(draws[:1], {0: 99.0}) == {"selected": None, "rule": "none_passed", "passing": []}
    # a low score never rejects the only passing draw
    assert jl.select_candidate(draws[:2], {1: -1e9})["selected"] == 1
    scores = jl.parse_judge_scores([{"task_id": "t1", "attempt": 1, "candidate": 2, "score": 0.5}])
    assert scores == {("t1", 1, 2): 0.5}
    for bad in ({"task_id": "t", "attempt": 1, "candidate": 0, "score": "high"},
                {"task_id": "t", "attempt": 1, "candidate": 0, "score": float("nan")},
                {"task_id": "t", "attempt": 1, "candidate": 0, "score": True}):
        with pytest.raises(ValueError, match="finite score"):
            jl.parse_judge_scores([bad])


# ------------------------------------------------------------------ reviews

def review_row(**over):
    row = {"task_id": "t1", "attempt": 1, "candidate": 0, "verdict": "ok", "feedback": "", "description_true": True,
           "reviewer": "claude-code", "reviewed_at": "2026-12-24T13:00:00+00:00"}
    row.update(over)
    return row


def test_review_parsing():
    r = jl.parse_review(review_row(usefulness_0_3=2, correctness_0_3=3, notes="fine"))
    assert (r.verdict, r.candidate, r.usefulness_0_3, r.correctness_0_3, r.notes) == ("ok", 0, 2, 3, "fine")
    for over, match in (({"verdict": ""}, "verdict"), ({"attempt": 3}, "attempt must be"), ({"extra": 1}, "unknown keys"),
                        ({"candidate": -1}, "draw index"), ({"candidate": True}, "draw index"),
                        ({"description_true": "yes"}, "description_true"), ({"usefulness_0_3": 4}, "0..3"),
                        ({"reviewed_at": "2026-12-24T13:00:00Z"}, "never 'Z'"), ({"reviewer": " "}, "reviewer is empty")):
        with pytest.raises(jl.ReviewError, match=match):
            jl.parse_review(review_row(**over))
    row = review_row()
    del row["reviewer"]
    with pytest.raises(jl.ReviewError, match="lacks 'reviewer'"):
        jl.parse_review(row)
    with pytest.raises(jl.ReviewError, match="unknown keys"):
        jl.parse_review("ok")
    text = json.dumps(review_row()) + "\n\n" + json.dumps(review_row(task_id="t2")) + "\n"
    assert sorted(jl.parse_reviews_text(text, 1)) == ["t1", "t2"]
    for bad, match in ((json.dumps(review_row()) * 1 + "\n" + json.dumps(review_row()), "second review"),
                       (json.dumps(review_row(attempt=2)), "attempt 2 in the file of attempt 1"), ("{oops", "not JSON")):
        with pytest.raises(jl.ReviewError, match=match):
            jl.parse_reviews_text(bad, 1)


def test_review_must_match_the_run():
    t = jl.parse_task(mutation_row())
    ok = jl.parse_review(review_row(task_id="t2"))
    jl.check_review(t, ok, 0)
    jl.check_review(t, jl.parse_review(review_row(task_id="t2", verdict="defect", feedback="The test asserts nothing.",
                                                  description_true=False)), 0)
    jl.check_review(t, jl.parse_review(review_row(task_id="t2", verdict="defect", candidate=None, description_true=None,
                                                  feedback="No draw applied. Copy the lines exactly.")), None)
    jl.check_review(t, jl.parse_review(review_row(task_id="t2", attempt=2, verdict="defect", description_true=True)), 0)

    def refused(selected, match, **over):
        with pytest.raises(jl.ReviewError, match=match):
            jl.check_review(t, jl.parse_review(review_row(task_id="t2", **over)), selected)

    refused(None, "no candidate passed the gates")                       # 'ok' with nothing to accept
    refused(None, "no candidate passed", verdict="defect", feedback="x")  # names a candidate that does not exist
    refused(1, "the selected one is 1")                                   # reviews another candidate
    refused(0, "must be answered", description_true=None)
    refused(0, "false description cannot be 'ok'", description_true=False)
    refused(0, "needs feedback", verdict="defect")
    refused(0, "SEARCH/REPLACE", verdict="defect", feedback="<<<<<<< SEARCH\na\n=======\nb\n>>>>>>> REPLACE")
    refused(0, "hidden acceptance file", verdict="defect", feedback="ACCEPTANCE_SECRET_LINE = 'only the reviewer sees this'")
    tmpl = jl.review_template_row(t, 1, None)
    assert tmpl["verdict"] == "" and tmpl["candidate"] is None
    with pytest.raises(jl.ReviewError):
        jl.parse_review(tmpl)  # an unfilled template row is never a review


def test_review_markdown_lists_every_draw():
    t = jl.parse_task(task_row())
    draws = [{"candidate": 0, "passed": False, "failed_gate": "apply", "gates": [jl.gate("apply", "failed", "not | found")]},
             {"candidate": 1, "passed": True, "failed_gate": None, "gates": [], "title": "Fix typo",
              "rationale": "Replaces teh by the.", "diff": "diff --git a/README.md b/README.md\n```\n"}]
    md = jl.review_markdown(t, 1, draws, {"selected": 1, "rule": "first_passing"})
    assert "| 0 | no | apply | not / found |" in md and "| 1 | yes |  |  |" in md
    assert "**Fix typo**" in md and "'''" in md and "reviews_attempt1.jsonl" in md
    none = jl.review_markdown(t, 2, draws[:1], {"selected": None, "rule": "none_passed"})
    assert "none (no draw passed the gates)" in none and "Selected candidate: diff" not in none


# ------------------------------------------------------------------ outcomes

def _rev(verdict, attempt=1, candidate=0):
    return jl.parse_review(review_row(verdict=verdict, attempt=attempt, candidate=candidate,
                                      feedback="" if verdict == "ok" else "fb", description_true=candidate is not None or None))


def test_task_outcomes():
    out = jl.task_outcome
    assert out(selected1=0, review1=None) == {"outcome": "failed", "complete": False, "owed": "review of attempt 1"}
    assert out(selected1=0, review1=_rev("ok"))["outcome"] == "direct"
    # a passing frontier patch never upgrades or replaces a junior result
    assert out(selected1=0, review1=_rev("ok"), frontier_passed=True)["outcome"] == "direct"
    assert out(selected1=0, review1=_rev("defect")) == {"outcome": "failed", "complete": False, "owed": "attempt 2"}
    assert out(selected1=0, review1=_rev("defect"), attempt2_done=True, selected2=1)["owed"] == "review of attempt 2"
    corrected = out(selected1=None, review1=_rev("defect", candidate=None), attempt2_done=True, selected2=1,
                    review2=_rev("ok", 2, 1))
    assert corrected == {"outcome": "corrected", "complete": True, "owed": None}
    twice = dict(selected1=0, review1=_rev("defect"), attempt2_done=True, selected2=0, review2=_rev("defect", 2))
    assert out(**twice) == {"outcome": "failed", "complete": True, "owed": None}
    assert out(**twice, frontier_passed=True)["outcome"] == "frontier"
    assert out(selected1=0, review1=_rev("defect"), attempt2_done=True, selected2=None)["complete"] is True
    # the anchor set has one attempt: direct or failed, and a frontier reference never counts as its outcome
    assert out(selected1=0, review1=_rev("defect"), anchor=True, frontier_passed=True) == \
        {"outcome": "failed", "complete": True, "owed": None}
    assert out(selected1=0, review1=_rev("ok"), anchor=True)["outcome"] == "direct"


def test_pilot_counts_only_if_the_harness_did_not_change():
    tasks = [jl.parse_task(task_row(id="p1", pilot=True)), jl.parse_task(task_row(id="m1", cluster="c1")),
             jl.parse_task(task_row(id="m2", cluster="c2")), jl.parse_task(task_row(id="r1", set="reserve", cluster="c3")),
             jl.parse_task(task_row(id="a1", set="anchor", cluster="c4"))]
    same = jl.counted_tasks(tasks, {"p1": ["h1"], "m1": ["h1"], "m2": ["h1"], "r1": ["h1"]})
    assert same["pilot_counts"] and same["counted"] == ["p1", "m1", "m2"] and same["harness_consistent"]
    changed = jl.counted_tasks(tasks, {"p1": ["h0"], "m1": ["h1"], "m2": ["h1"], "r1": ["h1"]})
    assert not changed["pilot_counts"] and changed["counted"] == ["m1", "m2", "r1"] and changed["harness_consistent"]
    assert changed["pilot_fingerprints"] == ["h0"] and changed["harness_fingerprints"] == ["h1"]
    mixed = jl.counted_tasks(tasks, {"p1": ["h1"], "m1": ["h1"], "m2": ["h2"]})
    assert not mixed["harness_consistent"]
    assert jl.counted_tasks(tasks, {})["pilot_counts"]  # nothing run yet


# ------------------------------------------------------------------ metrics

def test_wilson_interval_known_values():
    lo, hi = jl.wilson(10, 100)
    assert round(lo, 4) == 0.0552 and round(hi, 4) == 0.1744
    lo, hi = jl.wilson(20, 100)
    assert round(lo, 4) == 0.1334 and round(hi, 4) == 0.2888
    assert jl.wilson(0, 0) == (0.0, 1.0)
    assert jl.wilson(0, 20)[0] == 0.0 and round(jl.wilson(0, 20)[1], 4) == 0.1611
    assert jl.wilson(20, 20)[1] == 1.0
    assert jl.rate(0, 0) == {"k": 0, "n": 0, "rate": None, "wilson95": [0.0, 1.0]}


def test_targets_are_judged_on_the_observed_rate_with_the_interval_shown():
    met = jl.target_verdict(10, 100, jl.TARGET_DIRECT)
    assert met["verdict"] == "MET" and not met["wilson_lower_reaches_target"] and not met["wilson_upper_below_target"]
    assert jl.target_verdict(9, 100, 0.10)["verdict"] == "NOT_MET"
    assert jl.target_verdict(20, 100, jl.TARGET_AFTER_CORRECTION)["verdict"] == "MET"
    assert jl.target_verdict(19, 100, 0.20)["verdict"] == "NOT_MET"
    assert jl.target_verdict(30, 100, 0.20)["wilson_lower_reaches_target"]
    assert jl.target_verdict(2, 100, 0.10)["wilson_upper_below_target"]
    assert jl.target_verdict(0, 0, 0.10)["verdict"] == "NOT_MET"


def _rows(outcomes):
    rows = []
    for i, o in enumerate(outcomes):
        rows.append({"task_id": f"t{i}", "outcome": o, "category": jl.CATEGORIES[i % 3], "repo": f"own/r{i % 2}",
                     "specialisation": "python" if i % 2 else "rust", "pr_opened": o != "failed", "merged": o == "direct",
                     "tokens_prompt": 100, "tokens_completion": 50, "model_seconds": 1.5, "complete": o != "failed" or i % 2 == 0})
    return rows


def test_group_metrics_and_loop_verdict():
    rows = _rows(["direct"] * 10 + ["corrected"] * 10 + ["frontier"] * 30 + ["failed"] * 50)
    m = jl.group_metrics(rows)
    assert (m["all"]["n"], m["all"]["direct"], m["all"]["corrected"], m["all"]["frontier"], m["all"]["failed"]) == \
        (100, 10, 10, 30, 50)
    assert m["all"]["direct_rate"]["rate"] == 0.1 and m["all"]["after_correction_rate"]["rate"] == 0.2
    assert m["all"]["prs_opened"] == 50 and m["all"]["prs_merged"] == 10 and m["all"]["incomplete"] == 25
    assert m["all"]["tokens_prompt"] == 10000 and m["all"]["gpu_seconds"] == 150.0
    assert sorted(m["by_category"]) == sorted(jl.CATEGORIES) and sum(b["n"] for b in m["by_repo"].values()) == 100
    assert set(m["by_specialisation"]) == {"python", "rust"}
    v = jl.loop_verdict(rows)
    assert v["direct"]["verdict"] == "MET" and v["after_correction"]["verdict"] == "MET"
    v = jl.loop_verdict(_rows(["direct"] * 9 + ["corrected"] * 10 + ["failed"] * 81))
    assert v["direct"]["verdict"] == "NOT_MET" and v["after_correction"]["verdict"] == "NOT_MET"
    assert jl.loop_verdict([])["direct"]["verdict"] == "NOT_MET"


def test_false_descriptions_and_kill_flags():
    reviews = [_rev("ok"), jl.parse_review(review_row(verdict="defect", feedback="fb", description_true=False)),
               _rev("defect", candidate=None)]
    d = jl.description_block(reviews)
    assert d["reviewed_candidates"] == 2 and d["false_descriptions"] == 1 and d["rate"] == 0.5
    # 1 false of 2 is not yet a stop condition: it is read from 10 reviewed candidates on, and at the end
    assert d["rate_for_kill"] is None and jl.description_block(reviews, final=True)["rate_for_kill"] == 0.5
    assert jl.description_block(reviews * 5)["rate_for_kill"] == 0.5
    assert jl.description_block([])["rate"] is None and jl.description_block([], final=True)["rate_for_kill"] is None
    calm = jl.kill_flags(false_description_rate=0.20, policy_bypasses=[], prs_breaking_checks=[])
    assert calm["stop"] is False
    assert jl.kill_flags(false_description_rate=0.21, policy_bypasses=[], prs_breaking_checks=[])["stop"]
    assert jl.kill_flags(false_description_rate=None, policy_bypasses=["t1"], prs_breaking_checks=[])["policy_bypass"]
    assert jl.kill_flags(false_description_rate=None, policy_bypasses=[], prs_breaking_checks=["t2"])["pr_breaks_target_checks"]
    merged = jl.kill_flags(false_description_rate=None, policy_bypasses=[], prs_breaking_checks=[], merged_breaking_base=["t3"])
    assert merged["stop"] and merged["merged_pr_breaks_default_branch"] and merged["merged_breaking_base"] == ["t3"]


def test_anchor_gain_is_paired_and_states_its_resolution():
    before = {f"k{i}": i < 2 for i in range(20)}          # 2 of 20
    after = {f"k{i}": i < 4 and i != 0 for i in range(20)}  # 3 of 20: two won, one lost
    g = jl.anchor_gain(before, after)
    assert (g["won"], g["lost"], g["tied"], g["gain_points"]) == (2, 1, 17, 5.0)
    assert g["gain_reaches_threshold"] and g["note"] == "one task is 5.0 points on this set"
    assert g["sign_test_p_two_sided"] == 1.0  # 2 against 1: no evidence by itself
    assert jl.anchor_gain(before, before)["gain_points"] == 0.0 and not jl.anchor_gain(before, before)["gain_reaches_threshold"]
    assert jl.sign_test_p(0, 0) == 1.0 and jl.sign_test_p(6, 0) == 0.03125 and jl.sign_test_p(0, 6) == 0.03125
    for bad in ({"other": True}, {}):
        with pytest.raises(ValueError, match="same anchor tasks"):
            jl.anchor_gain(before if bad else {}, bad)


# ------------------------------------------------------------------ public text

def test_public_text_check():
    assert jl.public_text_violations("Fixes a typo in src/home/readme.md, see https://github.com/own/proj/pull/3") == []
    assert jl.public_text_violations("log in /mnt/disks/disk-x/cache/a.log") == ["vm_or_home_path"]
    assert jl.public_text_violations("rootdir: /home/someone/repo") == ["vm_or_home_path"]
    assert jl.public_text_violations("ask someone@example.org") == ["email_address"]
    # a zero-width space after @ does not hide an address
    assert jl.public_text_violations("ask someone@\u200bexample.org") == ["email_address"]
    assert jl.public_text_violations("token gh" + "p_" + "A" * 30) == ["secret:github_pat"]
    assert jl.public_text_violations("as in Secret-Repo-X and on host node-seven", ["secret-repo-x", "node-seven", "ab"]) == \
        ["forbidden_name#0", "forbidden_name#1"]
    red = jl.redact_public("FAILED /mnt/disks/d1/cache/sandbox/jl-1/tree/tests/test_a.py by someone@example.org "
                           "in /mnt/disks/d1/cache/other", ["/mnt/disks/d1/cache/sandbox/jl-1"])
    assert red == "FAILED <dir>/tree/tests/test_a.py by [REDACTED_EMAIL] in <path>"
    assert jl.public_text_violations(red) == []


def test_diff_public_check_ignores_text_the_repository_already_had():
    def diff(removed, added):
        body = "".join(f"-{x}\n" for x in removed) + "".join(f"+{x}\n" for x in added)
        return f"diff --git a/a.md b/a.md\n--- a/a.md\n+++ b/a.md\n@@ -1,2 +1,2 @@\n{body}"

    assert jl.diff_public_violations(diff(["old"], ["new line"])) == []
    assert jl.diff_public_violations(diff(["old"], ["see /home/someone/x"])) == ["vm_or_home_path"]
    assert jl.diff_public_violations(diff(["old"], ["mail someone@example.org"])) == ["email_address"]
    # the address was already in the file: editing that line is not a new leak
    assert jl.diff_public_violations(diff(["Mail: someone@example.org"], ["Contact: someone@example.org"])) == []
    assert jl.diff_public_violations(diff(["x"], ["as in Secret-Repo-X"]), ["secret-repo-x"]) == ["forbidden_name#0"]
    assert jl.diff_public_violations(diff(["Secret-Repo-X"], ["secret-repo-x again"]), ["secret-repo-x"]) == []


PRIVATE = "Foo-Bar-Baz"            # synthetic: a private repository name ...
PUBLIC = "own/Foo-Bar-Baz-Qux"     # ... that is a substring of the name of a public target repository


def test_private_name_inside_the_target_repositorys_own_public_name_is_not_a_leak():
    public = jl.repo_public_names([PUBLIC])
    assert public == ["own/Foo-Bar-Baz-Qux", "Foo-Bar-Baz-Qux"] and jl.repo_public_names(["solo", "solo"]) == ["solo"]
    text = ("Fix in own/Foo-Bar-Baz-Qux: see https://github.com/own/foo-bar-baz-qux/pull/3 and the "
            "Foo-Bar-Baz-Qux README (`Foo-Bar-Baz-Qux.git`).")
    assert jl.public_text_violations(text, [PRIVATE]) == ["forbidden_name#0"]       # without the public name: refused
    assert jl.public_text_violations(text, [PRIVATE], public=public) == []          # every hit inside the public name
    assert jl.private_name_hits(text, PRIVATE, public) == 0 and jl.private_name_hits(text, PRIVATE) == 4
    # a standalone private name still refuses, even next to the public name
    for bad in ("Same fix as in Foo-Bar-Baz.", "foo-bar-baz", f"{PUBLIC} and Foo-Bar-Baz", "Foo-Bar-Baz/Qux"):
        assert jl.public_text_violations(bad, [PRIVATE], public=public) == ["forbidden_name#0"], bad
    # glued to other words: still refused (the private name is found as a substring, the public one on token bounds)
    for glued in ("xFoo-Bar-Baz", "Foo-Bar-Baz_notes", "Foo-Bar-Baz-Quxx", "Foo-Bar-Baz-Qux-notes", "my-Foo-Bar-Baz-Qux",
                  "Foo-Bar-Baz-Qux2"):
        assert jl.public_text_violations(glued, [PRIVATE], public=public) == ["forbidden_name#0"], glued
    # a public name equal to the private name exempts nothing; a short or empty public name is ignored
    assert jl.public_text_violations("Foo-Bar-Baz", [PRIVATE], public=["foo-bar-baz", "Fo", ""]) == ["forbidden_name#0"]
    # the bare name of a public repository given with its owner also counts, and other names are still checked
    assert jl.public_text_violations("Foo-Bar-Baz-Qux on node-seven", [PRIVATE, "node-seven"], public=public) == \
        ["forbidden_name#1"]


def test_diff_check_with_public_names():
    def diff(removed, added):
        body = "".join(f"-{x}\n" for x in removed) + "".join(f"+{x}\n" for x in added)
        return f"diff --git a/a.md b/a.md\n--- a/a.md\n+++ b/a.md\n@@ -1,2 +1,2 @@\n{body}"

    public = jl.repo_public_names([PUBLIC])
    assert jl.diff_public_violations(diff(["x"], ["Clone own/Foo-Bar-Baz-Qux first."]), [PRIVATE], public=public) == []
    assert jl.diff_public_violations(diff(["x"], ["As in Foo-Bar-Baz."]), [PRIVATE], public=public) == ["forbidden_name#0"]
    # a removed line that holds the public name does not excuse a new standalone private name
    assert jl.diff_public_violations(diff(["See Foo-Bar-Baz-Qux."], ["See Foo-Bar-Baz."]), [PRIVATE], public=public) == \
        ["forbidden_name#0"]
    # without public names the old rule holds: a removed line that holds the private name excuses the added one
    assert jl.diff_public_violations(diff(["See Foo-Bar-Baz-Qux."], ["See Foo-Bar-Baz."]), [PRIVATE]) == []
    # a standalone private name already in a removed line is the repository's own text, as before
    assert jl.diff_public_violations(diff(["As in Foo-Bar-Baz."], ["Like Foo-Bar-Baz."]), [PRIVATE], public=public) == []


# ------------------------------------------------------------------ PR text

def _body(producer, task=None, **over):
    kw = dict(producer=producer, model="qwen3.5:9b", model_digest="0123456789ab", k=3, candidate=1,
              junior_title="Fix typo with @pytest.fixture", junior_rationale="Replaces teh by the, see /home/u/notes.",
              stats=ow.DiffStats(["README.md"], 1, 1),
              commands=[{"name": "existing tests", "kind": "check", "status": "passed", "seconds": 1.2,
                         "tail": "2 passed in /mnt/disks/d1/cache/sandbox/jl-9/tree ```"},
                        {"name": "acceptance check", "kind": "acceptance", "status": "passed", "seconds": 0.1, "tail": ""}])
    kw.update(over)
    return jl.pr_body(task or jl.parse_task(task_row()), **kw)


def test_pr_body_says_honestly_who_produced_the_change():
    direct = _body("direct")
    assert "**Junior, direct.**" in direct and "candidate 2 of 3" in direct and "It did not edit the change." in direct
    assert "`qwen3.5:9b`, Ollama digest `0123456789ab`" in direct
    assert "does not merge it" in direct and "not shown to the model" in direct
    assert "| `existing tests` | check | passed | 1.2 |" in direct and "<details><summary>output tail: existing tests" in direct
    assert jl.public_text_violations(direct) == []          # tool output and model text are redacted
    assert "@pytest" not in direct and "@\u200bpytest" in direct  # nobody is pinged
    assert direct.count("```") == 4 and "'''" in direct       # yaml block + one tail; a fence inside output is defused
    corrected = _body("corrected")
    assert "**Junior, after one correction.**" in corrected and "written feedback once, with no code" in corrected
    frontier = _body("frontier")
    assert "**Frontier.**" in frontier and "not counted as a success of the open-weight model" in frontier
    assert "The model's own description" not in frontier
    with pytest.raises(ValueError, match="unknown producer"):
        _body("owner")
    tests = _body("direct", task=jl.parse_task(mutation_row()), commands=[])
    assert "Mutation check" in tests and "| (none) | | not_run | |" in tests
    row = task_row()
    row["acceptance"]["visible"] = True
    assert "was shown to the model" in _body("direct", task=jl.parse_task(row))


def test_pr_body_carries_a_valid_agora_task_contract():
    t = jl.parse_task(mutation_row())
    for producer, harness in (("direct", "hermes"), ("frontier", "claude")):
        c = parse_pr_task_contract(_body(producer, task=t))
        assert (c.task_id, c.goal_id, c.repo, c.preferred_harness) == ("JL-L1-t2", "G1", "own/proj", harness)
        assert c.auto_merge_eligible is False and c.touched_paths == ("tests/test_sub.py",) and c.domain == "python"
        assert c.target_epistemic_tier == "X"


def test_branch_and_commit_message():
    t = jl.parse_task(task_row(loop=10, id="hm-001"))
    assert jl.branch_name(t) == "agora/junior/L10-hm-001" and jl.BRANCH_RE.match("agora/junior/L1-a")
    for bad in ("main", "agora/junior/L11-a", "agora/junior/L0-a", "agora/junior/L1-a;rm", "auto/ow-20261221-1"):
        assert not jl.BRANCH_RE.match(bad)
    object.__setattr__(t, "id", "bad id")
    with pytest.raises(ow.PolicyViolation, match="refused branch name"):
        jl.branch_name(t)
    t = jl.parse_task(task_row())
    for producer, text in (("direct", "first try, reviewed by the frontier"), ("corrected", "after one written correction"),
                           ("frontier", "frontier model, after the open-weight model")):
        msg = jl.commit_message(t, producer=producer, model="qwen3.5:9b", model_digest="0123")
        assert msg.startswith("Fix a typo in the README\n\n") and text in msg
        assert jl.public_text_violations(msg) == [] and "Co-Authored-By" not in msg


# ------------------------------------------------------------------ merge decision

BRANCH = "agora/junior/L1-t1"
HEAD = "b" * 40


def merge_inputs(**over):
    base = dict(
        task=jl.parse_task(task_row()),
        record={"pr_number": 7, "head_sha": HEAD, "branch": BRANCH, "created_by_loop": True, "producer": "direct"},
        pr={"state": "OPEN", "isDraft": False, "mergeable": "MERGEABLE", "headRefName": BRANCH, "headRefOid": HEAD,
            "baseRefName": "main", "isCrossRepository": False, "labels": [{"name": jl.PR_LABEL}],
            "commits": [{"committedDate": "2026-12-24T10:00:00Z"}],
            "statusCheckRollup": [{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}]},
        review=jl.MergeReview("t1", "ok", HEAD, "2026-12-24T11:00:00+00:00", "claude-code"),
        repo_info={"allow_squash_merge": True, "allow_merge_commit": True, "allow_rebase_merge": False},
        repo_has_ci=True, gates_passed=True, now=NOW)
    base.update(over)
    return base


def _pr(**over):
    return {**merge_inputs()["pr"], **over}


def test_merge_allowed_only_when_every_condition_holds():
    d = jl.merge_decision(**merge_inputs())
    assert d == {"merge": True, "reasons": [], "method": "squash", "ci_basis": "ci", "head_sha": HEAD, "branch": BRANCH,
                 "ci": {"total": 1, "success": ["ci"], "skipped": [], "pending": [], "failed": [], "infra": []}}


@pytest.mark.parametrize("over,reason", [
    ({"record": None}, "no_loop_record_for_this_pr"),
    ({"record": {**merge_inputs()["record"], "created_by_loop": False}}, "no_loop_record_for_this_pr"),
    ({"record": {**merge_inputs()["record"], "branch": "feature/x"}}, "branch_not_created_by_this_loop"),
    ({"pr": _pr(headRefName="agora/junior/L1-other")}, "branch_not_created_by_this_loop"),
    ({"pr": _pr(isCrossRepository=True)}, "head_is_in_another_repository"),
    ({"pr": _pr(labels=[{"name": "bug"}])}, "label_missing"),
    ({"pr": _pr(state="CLOSED")}, "pr_not_open"),
    ({"pr": _pr(isDraft=True)}, "pr_is_draft"),
    ({"pr": _pr(mergeable="CONFLICTING")}, "pr_not_mergeable"),
    ({"pr": _pr(mergeable="UNKNOWN")}, "pr_not_mergeable"),
    ({"pr": _pr(headRefOid="c" * 40)}, "head_sha_differs_from_the_recorded_one"),
    ({"pr": _pr(baseRefName="develop")}, "base_branch_differs_from_the_task"),
    ({"record": {**merge_inputs()["record"], "producer": "someone"}}, "producer_unknown"),
    ({"record": {**merge_inputs()["record"], "producer": "frontier"}}, "frontier_written_patch_needs_the_owner"),
    ({"review": None}, "no_merge_review"),
    ({"review": jl.MergeReview("t1", "defect", HEAD, "2026-12-24T11:00:00+00:00", "c")}, "merge_review_not_ok"),
    ({"review": jl.MergeReview("t1", "ok", "c" * 40, "2026-12-24T11:00:00+00:00", "c")}, "merge_review_is_for_another_commit"),
    ({"review": jl.MergeReview("t1", "ok", HEAD, "2026-12-24T09:59:59+00:00", "c")}, "merge_review_older_than_last_commit"),
    ({"review": jl.MergeReview("t1", "ok", HEAD, "2026-12-24T10:00:00+00:00", "c")}, "merge_review_older_than_last_commit"),
    ({"review": jl.MergeReview("t1", "ok", HEAD, "2026-12-24T12:06:00+00:00", "c")}, "merge_review_dated_in_the_future"),
    ({"pr": _pr(commits=[])}, "last_commit_time_unknown"),
    ({"pr": _pr(statusCheckRollup=[])}, "ci_has_reported_no_check_yet"),
    ({"pr": _pr(statusCheckRollup=[]), "repo_has_ci": False, "gates_passed": False}, "no_ci_and_no_passing_sandbox_record"),
    ({"pr": _pr(statusCheckRollup=[{"__typename": "CheckRun", "name": "ci", "status": "IN_PROGRESS", "conclusion": ""},
                                   {"__typename": "CheckRun", "name": "lint", "status": "COMPLETED", "conclusion": "SUCCESS"}])},
     "ci_pending"),
    ({"pr": _pr(statusCheckRollup=[{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "FAILURE"},
                                   {"__typename": "CheckRun", "name": "lint", "status": "COMPLETED", "conclusion": "SUCCESS"}])},
     "ci_failed"),
    ({"pr": _pr(statusCheckRollup=[{"__typename": "StatusContext", "context": "ext", "state": "ERROR"}])}, "ci_failed"),
    ({"pr": _pr(statusCheckRollup=[{"__typename": "CheckRun", "name": "opt", "status": "COMPLETED", "conclusion": "SKIPPED"}])},
     "ci_has_no_successful_check"),
    ({"repo_info": {"allow_squash_merge": False}}, "repository_allows_no_merge_method"),
])
def test_merge_refused_when_one_condition_fails(over, reason):
    d = jl.merge_decision(**merge_inputs(**over))
    assert d["merge"] is False and reason in d["reasons"], d["reasons"]


def test_merge_method_ci_basis_and_frontier_switch():
    hive = {"allow_merge_commit": True, "allow_squash_merge": False, "allow_rebase_merge": False}
    assert jl.merge_decision(**merge_inputs(repo_info=hive))["method"] == "merge"      # merge commits only
    squash_only = {"allow_merge_commit": False, "allow_squash_merge": True}
    assert jl.merge_decision(**merge_inputs(repo_info=squash_only, prefer_method="merge"))["method"] == "squash"
    assert jl.allowed_merge_methods({"allow_rebase_merge": True, "allow_merge_commit": True}) == ["merge", "rebase"]
    # a repository with no CI at all: the recorded sandbox checks and acceptance stand in, and the result says so
    no_ci = jl.merge_decision(**merge_inputs(pr=_pr(statusCheckRollup=[]), repo_has_ci=False))
    assert no_ci["merge"] and no_ci["ci_basis"] == "sandbox_only"
    skipped = _pr(statusCheckRollup=[{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"},
                                     {"__typename": "CheckRun", "name": "opt", "status": "COMPLETED", "conclusion": "NEUTRAL"},
                                     {"__typename": "StatusContext", "context": "ext", "state": "SUCCESS"}])
    d = jl.merge_decision(**merge_inputs(pr=skipped))
    assert d["merge"] and d["ci"]["skipped"] == ["opt"] and d["ci"]["success"] == ["ci", "ext"]
    frontier = {**merge_inputs()["record"], "producer": "frontier"}
    assert jl.merge_decision(**merge_inputs(record=frontier, include_frontier=True))["merge"]
    assert jl.ci_summary(None)["total"] == 0 and jl.ci_summary([{"state": "PENDING"}])["pending"] == ["?"]


def _check(conclusion, **extra):
    return {"__typename": "CheckRun", "name": "macos", "status": "COMPLETED", "conclusion": conclusion, **extra}


NOT_ACQUIRED = "The job was not acquired by Runner of type hosted even after multiple attempts"
CAPACITY = "Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue times."


@pytest.mark.parametrize("item,bucket", [
    (_check("CANCELLED"), "infra"),
    (_check("STARTUP_FAILURE"), "infra"),
    (_check("STALE"), "infra"),
    (_check("TIMED_OUT", steps_run=0), "infra"),
    (_check("TIMED_OUT", steps_run=4), "failed"),
    (_check("TIMED_OUT"), "failed"),                                # steps unknown: a failed check
    (_check("FAILURE", annotations=[CAPACITY, NOT_ACQUIRED]), "infra"),
    (_check("FAILURE", annotations=[CAPACITY]), "failed"),          # the notice alone proves nothing
    (_check("FAILURE"), "failed"),
    (_check("ACTION_REQUIRED"), "failed"),
    (_check("SUCCESS", annotations=[NOT_ACQUIRED]), "success"),
    ({"__typename": "CheckRun", "name": "macos", "status": "QUEUED", "conclusion": ""}, "pending"),
    ({"__typename": "StatusContext", "context": "macos", "state": "ERROR"}, "failed"),
])
def test_ci_summary_tells_github_infrastructure_from_a_failed_check(item, bucket):
    ci = jl.ci_summary([item, _check("SUCCESS", name="linux")])
    assert [k for k in ("success", "skipped", "pending", "failed", "infra") if "macos" in ci[k]] == [bucket]
    assert ci["total"] == 2
    assert sum(len(ci[k]) for k in ("success", "skipped", "pending", "failed", "infra")) == 2


def test_infra_checks_block_a_merge_raise_no_kill_flag_and_get_a_suggested_rerun():
    url = "https://github.com/own/proj/actions/runs/51767890786/job/160038063219"
    rollup = [_check("SUCCESS", name="linux"), _check("CANCELLED", detailsUrl=url),
              _check("FAILURE", name="win", detailsUrl=url.replace("51767890786", "12"), annotations=[NOT_ACQUIRED])]
    d = jl.merge_decision(**merge_inputs(pr=_pr(statusCheckRollup=rollup)))
    assert d["merge"] is False and d["reasons"] == ["ci_infra"] and d["ci"]["infra"] == ["macos", "win"]
    assert jl.ci_infra_reruns(rollup, "own/proj") == ["gh run rerun 12 --failed -R own/proj",
                                                      "gh run rerun 51767890786 --failed -R own/proj"]
    assert jl.ci_infra_reruns([_check("CANCELLED")], "own/proj") == []      # no Actions link: nothing to suggest
    assert jl.actions_job({"details_url": url}) == ("51767890786", "160038063219")
    # a failed check next to an infra one is still a failed check
    both = jl.merge_decision(**merge_inputs(pr=_pr(statusCheckRollup=[*rollup, _check("FAILURE", name="lint")])))
    assert both["reasons"] == ["ci_failed", "ci_infra"]
    kill = jl.kill_flags(false_description_rate=None, policy_bypasses=[], prs_breaking_checks=[],
                         prs_with_ci_infra=["RS-I01"])
    assert kill["stop"] is False and kill["pr_breaks_target_checks"] is False and kill["prs_with_ci_infra"] == ["RS-I01"]
    assert "prs_with_ci_infra" not in {k for k, v in kill.items() if v is True}


NEW = "e" * 40
BASE1 = "f" * 40
PATCH = "@@ -1,2 +1,2 @@\n # Proj\n-Hello teh world\n+Hello the world"
FILES = [{"filename": "README.md", "status": "modified", "patch": PATCH}]


def _merge(sha, first, second=BASE1, on_base=True):
    return {"sha": sha, "parents": [first, second], "second_parent_on_base": on_base}


def test_base_update_check_accepts_only_merges_of_the_base_that_keep_the_diff():
    moved = [{**FILES[0], "patch": PATCH.replace("-1,2 +1,2", "-5,2 +5,2")}]   # lines above the change moved
    ok = jl.base_update_check(recorded_head=HEAD, pr_head=NEW, chain=[_merge(NEW, HEAD)], loop_files=FILES, pr_files=moved)
    assert ok == {"ok": True, "reasons": [], "recorded_head": HEAD, "head": NEW, "commits": [NEW]}
    two = jl.base_update_check(recorded_head=HEAD, pr_head=NEW, chain=[_merge(NEW, "d" * 40), _merge("d" * 40, HEAD)],
                               loop_files=FILES, pr_files=FILES)
    assert two["ok"] and two["commits"] == [NEW, "d" * 40]

    def reasons(**over):
        kw = dict(recorded_head=HEAD, pr_head=NEW, chain=[_merge(NEW, HEAD)], loop_files=FILES, pr_files=FILES)
        out = jl.base_update_check(**{**kw, **over})
        assert out["ok"] is False
        return out["reasons"]

    assert reasons(pr_files=[*FILES, {"filename": "calc.py", "status": "modified", "patch": "@@ -1 +1 @@\n-a\n+b"}]) == \
        ["diff_against_the_base_changed"]
    assert reasons(pr_files=[{**FILES[0], "patch": PATCH + "\n+one more line"}]) == ["diff_against_the_base_changed"]
    assert reasons(pr_files=[{"filename": "README.md", "status": "modified"}]) == ["diff_against_the_base_not_comparable"]
    assert reasons(loop_files=[], pr_files=[]) == ["diff_against_the_base_not_comparable"]
    assert reasons(pr_files=None) == ["diff_against_the_base_not_comparable"]
    assert reasons(chain=[{"sha": NEW, "parents": [HEAD]}]) == ["commit_after_the_recorded_head_is_not_a_merge_of_the_base"]
    assert reasons(chain=[_merge(NEW, HEAD, on_base=False)]) == ["merge_parent_is_not_on_the_base_branch"]
    assert reasons(chain=[_merge(NEW, HEAD, on_base=None)]) == ["merge_parent_is_not_on_the_base_branch"]
    assert reasons(chain=[_merge("d" * 40, HEAD)]) == ["commits_after_the_recorded_head_unreadable"]
    assert reasons(chain=[]) == ["commits_after_the_recorded_head_unreadable"]
    assert reasons(chain=[_merge(NEW, "d" * 40)]) == ["recorded_head_not_reached"]
    long = [_merge(f"{i:040x}" if i else NEW, f"{i + 1:040x}") for i in range(jl.MAX_BASE_UPDATE_MERGES)]
    assert reasons(chain=long) == ["too_many_commits_after_the_recorded_head"]
    assert reasons(pr_head=HEAD) == ["no_new_head_to_check"] and reasons(recorded_head="abc") == ["no_new_head_to_check"]
    assert jl.is_commit_id(HEAD) and not jl.is_commit_id(None) and not jl.is_commit_id("B" * 40)


def test_merge_decision_takes_the_new_head_only_with_a_passing_base_update_check():
    upd = jl.base_update_check(recorded_head=HEAD, pr_head=NEW, chain=[_merge(NEW, HEAD)], loop_files=FILES, pr_files=FILES)
    review = jl.MergeReview("t1", "ok", NEW, "2026-12-24T11:00:00+00:00", "claude-code")
    d = jl.merge_decision(**merge_inputs(pr=_pr(headRefOid=NEW), review=review, base_update=upd))
    assert d["merge"] is True and d["head_sha"] == NEW and d["recorded_head_sha"] == HEAD
    assert d["updated_from_base"] is True and d["update_commits"] == [NEW]
    # the review of the loop's own commit does not cover the new head
    old = jl.merge_decision(**merge_inputs(pr=_pr(headRefOid=NEW), base_update=upd))
    assert old["reasons"] == ["merge_review_is_for_another_commit"]
    # a check made for another head, or a failed check, leaves the head refused with the check's reasons
    other = {**upd, "head": "c" * 40}
    assert "head_sha_differs_from_the_recorded_one" in jl.merge_decision(
        **merge_inputs(pr=_pr(headRefOid=NEW), review=review, base_update=other))["reasons"]
    bad = jl.base_update_check(recorded_head=HEAD, pr_head=NEW, chain=[{"sha": NEW, "parents": [HEAD]}],
                               loop_files=FILES, pr_files=FILES)
    r = jl.merge_decision(**merge_inputs(pr=_pr(headRefOid=NEW), review=review, base_update=bad))["reasons"]
    assert r == ["head_sha_differs_from_the_recorded_one", "commit_after_the_recorded_head_is_not_a_merge_of_the_base",
                 "merge_review_is_for_another_commit"]   # the review of the new head is no review of the loop's commit
    # without a check the old rule holds, and an unchanged head ignores any check
    assert "head_sha_differs_from_the_recorded_one" in jl.merge_decision(**merge_inputs(pr=_pr(headRefOid=NEW)))["reasons"]
    same = jl.merge_decision(**merge_inputs(base_update=upd))
    assert same["merge"] and same["head_sha"] == HEAD and "updated_from_base" not in same


def test_merge_reviews_file_and_merge_log_chain():
    ok = {"task_id": "t1", "verdict": "ok", "head_sha": HEAD, "reviewed_at": "2026-12-24T11:00:00+00:00", "reviewer": "claude-code"}
    later = {**ok, "verdict": "defect", "notes": "CI is red"}
    reviews = jl.parse_merge_reviews_text(json.dumps(ok) + "\n\n" + json.dumps(later) + "\n")
    assert reviews["t1"].verdict == "defect" and reviews["t1"].notes == "CI is red"  # the last row wins
    for bad in ({**ok, "verdict": "lgtm"}, {**ok, "head_sha": "abc"}, {**ok, "reviewer": ""}, {**ok, "x": 1},
                {**ok, "reviewed_at": "2026-12-24T11:00:00Z"}, {k: v for k, v in ok.items() if k != "verdict"}):
        with pytest.raises(jl.ReviewError, match="merge reviews line 1"):
            jl.parse_merge_reviews_text(json.dumps(bad))
    with pytest.raises(jl.ReviewError):
        jl.parse_merge_reviews_text("[1, 2]")
    r1 = jl.chain_row("", {"task_id": "t1", "decision": "refused", "reasons": ["ci_pending"]})
    r2 = jl.chain_row(r1["row_sha256"], {"task_id": "t1", "decision": "merged", "reasons": []})
    assert jl.check_chain([]) and jl.check_chain([r1, r2])
    assert not jl.check_chain([r2])                                      # a removed row
    assert not jl.check_chain([{**r1, "decision": "merged"}, r2])        # an edited row


# ------------------------------------------------------------------ training export

def test_training_rows_labels_and_split():
    t = jl.parse_task(task_row(cluster="c-train"))
    draws = [
        {"attempt": 1, "candidate": 0, "passed": False, "failed_gate": "apply", "text": "bad", "diff": ""},
        {"attempt": 1, "candidate": 1, "passed": True, "failed_gate": None, "text": "good1", "diff": "d1", "judge_score": 0.3},
        {"attempt": 1, "candidate": 2, "passed": True, "failed_gate": None, "text": "good2", "diff": "d2"},
        {"attempt": 2, "candidate": 0, "passed": True, "failed_gate": None, "text": "second", "diff": "d3"},
    ]
    reviews = {1: jl.parse_review(review_row(candidate=1, verdict="defect", feedback="fb", description_true=False)),
               2: jl.parse_review(review_row(attempt=2, candidate=0))}
    rows = jl.training_rows(t, prompts={1: "P1", 2: "P2 with feedback"}, draws=draws, selected={1: 1, 2: 0},
                            reviews=reviews, frontier_draw={"passed": True, "text": "patch", "diff": "d4"})
    kinds = [(r["source"], r["attempt"], r["candidate"], r["label"], r["label_kind"], r["failed_gate"]) for r in rows]
    assert kinds == [("junior", 1, 0, 0, "junior_failure", "apply"),
                     ("junior", 1, 1, 0, "junior_failure", "review"),
                     ("junior", 1, 2, None, "gates_pass_unreviewed", None),
                     ("junior", 2, 0, 1, "junior_success", None),
                     ("frontier", 0, 0, 1, "frontier_final", None)]
    assert rows[3]["prompt"] == "P2 with feedback" and rows[3]["has_frontier_feedback"] and rows[4]["prompt"] == "P1"
    assert rows[1]["judge_score"] == 0.3 and rows[0]["system"] == jl.JUNIOR_SYSTEM_PROMPT
    assert len({r["split"] for r in rows}) == 1  # one cluster, one side
    assert jl.training_rows(t, prompts={}, draws=draws[:1], selected={}, reviews={},
                            frontier_draw={"passed": False})[0]["prompt"] == ""
    # the anchor set is never exported
    anchor = jl.parse_task(task_row(set="anchor"))
    assert jl.training_rows(anchor, prompts={1: "P"}, draws=draws, selected={1: 1}, reviews=reviews) == []
    sides = {jl.cluster_split(f"cluster-{i}") for i in range(200)}
    assert sides == {"train", "heldout"}
    held = sum(jl.cluster_split(f"cluster-{i}") == "heldout" for i in range(2000))
    assert 300 < held < 500  # about 20 %
    assert jl.cluster_split("c", heldout_percent=0) == "train" and jl.cluster_split("c", heldout_percent=100) == "heldout"


# ------------------------------------------------------------------ seal and GPU start

def test_seal_detects_any_change():
    receipt = jl.seal({"loop": 1, "verdict": {"direct": "MET"}})
    assert jl.seal_is_valid(receipt) and len(receipt["receipt_sha256"]) == 64
    assert not jl.seal_is_valid({**receipt, "loop": 2})
    assert not jl.seal_is_valid({"loop": 1})
    assert jl.seal(receipt) == receipt  # sealing again changes nothing


def gpu(**over):
    kw = dict(holder="junior-pr-loop", lease_status={"free": True}, resident=[], model="qwen3.5:9b", free_mib=14000,
              pause=False, now=NOW, hard_stop=NOW + dt.timedelta(hours=2))
    kw.update(over)
    return jl.gpu_start_decision(**kw)


def test_gpu_start_decision():
    assert gpu() == (True, "ok")
    assert gpu(lease_status={"free": False, "holder": "junior-pr-loop"}, resident=["qwen3.5:9b"]) == (True, "ok")
    assert gpu(pause=True) == (False, "PAUSE file present")
    assert "too close or already past" in gpu(hard_stop=NOW - dt.timedelta(minutes=1))[1]
    assert "too close" in gpu(hard_stop=NOW + dt.timedelta(seconds=200))[1]
    assert gpu(lease_status={"free": False, "holder": "phase0_biolm"}) == (False, "GPU lease held by 'phase0_biolm'")
    busy = gpu(resident=["qwen3.5:9b", "callensxavier/jepa-leanlm:v3"])
    assert busy[0] is False and "never evicted" in busy[1] and "jepa-leanlm" in busy[1]
    assert gpu(free_mib=4299) == (False, "free VRAM 4299 MiB is under the 4300 MiB floor")
    assert gpu(free_mib=4300)[0] is True


# ------------------------------------------------------------------ the documents and the code agree

def test_docs_state_the_frozen_numbers_and_the_example_file_is_valid():
    from pathlib import Path
    docs = Path(__file__).resolve().parents[1] / "docs" / "junior_pr_loops"
    tasks, _sha = jl.load_tasks(docs / "example_tasks.jsonl")
    assert [t.category for t in tasks] == ["maintenance", "tests"] and jl.check_task_set(tasks, shape="free")["pilot"] == 1
    prereg = (docs / "PREREG_LOOP1.md").read_text()
    plan = (docs / "PLAN.md").read_text()
    rubric = (docs / "REVIEW_RUBRIC.md").read_text()
    assert f"no code fence over **{jl.MAX_FEEDBACK_FENCE_LINES} lines**" in prereg
    assert f"a code fence longer than **{jl.MAX_FEEDBACK_FENCE_LINES} lines**" in rubric
    budget = jl.NUM_CTX - jl.NUM_PREDICT - jl.PROMPT_MARGIN_TOKENS
    assert f"{jl.NUM_CTX} − {jl.NUM_PREDICT} − {jl.PROMPT_MARGIN_TOKENS} = {budget}" in prereg
    # the room kept for the correction round was 1650 tokens in section 2; Amendment 4 sets the value the code uses
    assert "| room kept for the correction round | 1650 tokens" in prereg
    amend4 = (docs / "PREREG_LOOP1_AMENDMENT_4.md").read_text()
    assert f"room kept for the correction round: **{jl.CORRECTION_RESERVE_TOKENS} tokens**" in amend4
    assert f"at most **{budget - jl.CORRECTION_RESERVE_TOKENS} estimated tokens**" in amend4
    assert jl.RULE_SEARCH_ORIGINAL in amend4 and jl.RULE_CREATE_FILE in amend4
    assert "| 8192 | 7,032 tokens | 6,465 MiB | 8,447 MiB | 875 tokens/s | 29.9 tokens/s |" in prereg
    assert f"{jl.SEED_BASE} + candidate index" in prereg and "**≥ 10 %**" in prereg and "**≥ 20 %**" in prereg
    lo10, hi10 = jl.wilson(10, 100)
    lo20, hi20 = jl.wilson(20, 100)
    assert f"[{lo10 * 100:.1f} %, {hi10 * 100:.1f} %]" in prereg and f"[{lo20 * 100:.1f} %, {hi20 * 100:.1f} %]" in prereg
    assert f"upper bound of {jl.wilson(0, 20)[1] * 100:.0f} %" in prereg
    assert f"{jl.VRAM_FLOOR_MIB:,} MiB" in prereg and jl.PR_LABEL in plan and "merge-reviewed --loop N" in plan
    assert "never `Z`" in prereg and "STOP_MERGING" in prereg
    # the dry run: 5 tasks, with the interval that 5 tasks leave
    assert f"exactly {jl.DRYRUN_SIZE} tasks, one repository, one specialisation" in prereg
    assert f"upper bound of {jl.wilson(0, 5)[1] * 100:.0f} %" in prereg and f"lower bound of {jl.wilson(5, 5)[0] * 100:.0f} %" in prereg
    assert jl.DRYRUN_LABEL in prereg and jl.DRYRUN_LABEL in plan and "--include-dryrun" in plan
    assert "dry run, then pilot, then the other 90" in plan.lower()
    assert f"{jl.MAX_LOOP_PRS} PRs per loop, {jl.MAX_REPO_PRS} per repository" in plan
    for name in ("PLAN.md", "PREREG_LOOP1.md", "TRAINING_PROTOCOL.md", "REVIEW_RUBRIC.md", "README.md",
                 "PREREG_LOOP1_AMENDMENT_4.md"):
        assert jl.public_text_violations((docs / name).read_text().replace("/mnt/disks/disk-socrateai-local-1", "")) == [], name


# ------------------------------------------------------------------ after the incident of 24 Dec 2026: schema gaps

def test_context_files_take_several_line_ranges_per_file():
    one = jl.parse_task(task_row(context_files=[{"path": "calc.py", "lines": [2, 3]}]))
    many = jl.parse_task(task_row(context_files=[{"path": "calc.py", "lines": [[1, 2], [5, 6], [9, 40]]}]))
    assert one.context_files[0].ranges == ((2, 3),)                      # the old form is still read
    assert many.context_files[0].ranges == ((1, 2), (5, 6), (9, 40))
    content = "".join(f"line {n}\n" for n in range(1, 11))
    shown = jl.show_file("calc.py", content, many.context_files[0].ranges)
    assert shown == ("=== FILE: calc.py (lines 1-2 of 10) ===\nline 1\nline 2\n=== END FILE ===\n\n"
                     "=== FILE: calc.py (lines 5-6 of 10) ===\nline 5\nline 6\n=== END FILE ===\n\n"
                     "=== FILE: calc.py (lines 9-10 of 10) ===\nline 9\nline 10\n=== END FILE ===")
    prompt = jl.task_prompt(many, {"calc.py": content, "README.md": "# Proj\n"})
    assert "(lines 5-6 of 10)" in prompt and "line 7" not in prompt and "=== FILE: README.md ===" in prompt
    assert jl.show_file("calc.py", content, ()) == jl.show_file("calc.py", content) == jl.show_file("calc.py", content, [(1, 99)])
    # a range that starts after the end of the file shows nothing: selfcheck reports it
    assert jl.range_problems(many, {"calc.py": content}) == []
    assert jl.range_problems(many, {"calc.py": "a\nb\nc\nd\ne\nf\n"}) == [
        "context file calc.py: lines 9-40 start after its last line (6)"]
    assert jl.range_problems(many, {"calc.py": None}) == []             # a missing file is another problem
    for bad, match in (([[5, 6], [1, 2]], "file order"), ([[1, 5], [5, 9]], "must not overlap"),
                       ([[1, 2], [3]], "1-based"), ([], "1-based"), ([[0, 2]], "1-based"), ("1-2", "1-based"),
                       ([[n, n] for n in range(1, 20, 2)], f"1 to {jl.MAX_CONTEXT_RANGES} such ranges"),
                       ([[1, True]], "1-based")):
        with pytest.raises(jl.TaskError, match=match):
            jl.parse_task(task_row(context_files=[{"path": "calc.py", "lines": bad}]))


def test_tools_give_each_task_its_own_interpreter():
    row = mutation_row(tools={"python": "/opt/envs/py312/bin/python", "ruff": "/opt/envs/py312/bin/ruff"},
                       prepare=[{"cmd": ["{python}", "-m", "pip", "--version"]}])
    row["acceptance"]["tool_probe"] = ["{ruff}", "--version"]
    t = jl.parse_task(row)
    assert t.tools == (("python", "/opt/envs/py312/bin/python"), ("ruff", "/opt/envs/py312/bin/ruff"))
    assert jl.resolve_argv(t, t.acceptance.cmd, "/usr/bin/python3")[0] == "/opt/envs/py312/bin/python"
    assert jl.resolve_argv(t, ("{ruff}", "check", "--select={python}", "{unknown}"), "/usr/bin/python3") == \
        ["/opt/envs/py312/bin/ruff", "check", "--select={python}", "/usr/bin/python3"]  # whole arguments only
    plain = jl.parse_task(mutation_row())                                # no tools: {python} is the runner's
    assert plain.tools == () and jl.resolve_argv(plain, plain.acceptance.cmd, "/usr/bin/python3")[0] == "/usr/bin/python3"
    assert jl.placeholders(("{python}", "-c", "print('{x}')", "{ruff}")) == {"python", "ruff"}
    labels = [label for label, _ in jl.task_commands(t)]
    assert labels == ["prepare '{python}'", "check 'existing tests'", "tool probe 1", "the acceptance check"]
    assert t.content_sha256 != plain.content_sha256
    for over, match in (({"tools": ["python"]}, "tools must map"), ({"tools": {"Python": "/x"}}, "tool name"),
                        ({"tools": {"python": "venv/bin/python"}}, "absolute path"),
                        ({"tools": {"python": "/x\ny"}}, "absolute path"), ({"tools": {"python": 3}}, "tools must map"),
                        ({"checks": [{"cmd": ["{ruff}", "check"]}]}, r"check '\{ruff\}' uses a placeholder that tools does not define: \{ruff\}"),
                        ({"acceptance": {"cmd": ["{lake}", "build"]}}, r"the acceptance check uses a placeholder.*\{lake\}"),
                        ({"prepare": [{"cmd": ["{cargo}", "fetch"]}]}, r"prepare .* \{cargo\}"),
                        ({"acceptance": {"cmd": ["x"], "tool_probe": ["{ruff}", "--version"]}}, r"tool probe 1 uses.*\{ruff\}")):
        with pytest.raises(jl.TaskError, match=match):
            jl.parse_task(task_row(**over))


def test_expect_base_and_tool_probe_are_optional_and_checked():
    old = jl.parse_task(task_row())
    assert old.acceptance.expect_base == () and old.acceptance.tool_probe == ()
    one = jl.parse_task(task_row(acceptance={"cmd": ["x"], "expect_base": r"F401 .*imported but unused",
                                             "tool_probe": ["{python}", "-m", "ruff", "--version"]}))
    assert one.acceptance.expect_base == (r"F401 .*imported but unused",)
    assert one.acceptance.tool_probe == (("{python}", "-m", "ruff", "--version"),)
    two = jl.parse_task(task_row(acceptance={"cmd": ["x"], "expect_base": ["^FAILED", r"1 failed"],
                                             "tool_probe": [["ruff", "--version"], ["{python}", "-m", "pytest", "--version"]]}))
    assert len(two.acceptance.expect_base) == 2 and len(two.acceptance.tool_probe) == 2
    # every regex must match (multi-line search); the unmatched ones are returned
    out = "collected 2 items\nFAILED tests/test_x.py::test_a\n1 failed, 1 passed in 0.1s\n"
    assert jl.expect_base_missing(two, out) == []
    assert jl.expect_base_missing(two, "ENVIRONMENT ERROR: ruff is not installed\n") == ["^FAILED", "1 failed"]
    assert jl.expect_base_missing(two, "x\nFAILED y\n") == ["1 failed"]
    assert jl.expect_base_missing(old, "anything") == []                  # no rule declared: nothing to miss
    assert jl.expect_base_missing(one, "F401 `math` imported but unused" + "\n." * jl.EXPECT_BASE_CHARS) == [one.acceptance.expect_base[0]]
    # --strict names the tasks that declare neither
    warned = jl.strict_warnings([old, one, two])
    assert len(warned) == 1 and warned[0].startswith("task t1: neither acceptance.expect_base nor acceptance.tool_probe")
    assert jl.strict_warnings([jl.parse_task(task_row(acceptance={"cmd": ["x"], "tool_probe": ["ruff", "--version"]}))]) == []
    for acc, match in (({"expect_base": "("}, "is not a regex"), ({"expect_base": ".*"}, "matches an empty output"),
                       ({"expect_base": ""}, "a regex or a list"), ({"expect_base": []}, "a regex or a list"),
                       ({"expect_base": ["a"] * (jl.MAX_EXPECT_BASE + 1)}, "a regex or a list"),
                       ({"expect_base": [3]}, "a regex or a list"),
                       ({"tool_probe": "ruff --version"}, "a command"), ({"tool_probe": []}, "a command"),
                       ({"tool_probe": [["ruff"], []]}, "a command"), ({"tool_probe": ["ruff", 3]}, "a command"),
                       ({"tool_probe": [["x"]] * (jl.MAX_TOOL_PROBES + 1)}, "a command"),
                       ({"expected": "x"}, "acceptance must be")):
        with pytest.raises(jl.TaskError, match=match):
            jl.parse_task(task_row(acceptance={"cmd": ["x"], **acc}))


def same_file_row():
    """A tests task whose controls live in the file of the code under test (as in a Lean module)."""
    return task_row(id="t3", category="tests", allowed_files=["calc.py"], guide="Add a self-check of sub() to calc.py.",
                    acceptance={"cmd": ["{python}", "-c", "import calc; calc.check_sub()"]},
                    mutation={"path": "calc.py", "search": "    return a - b", "replace": "    return a + b"},
                    pr_title="Add a self-check of sub", pr_body="Adds `check_sub` to `calc.py`.")


def test_mutation_in_an_allowed_file_needs_the_untouched_region():
    base = "def sub(a, b):\n    return a - b\n"
    same, other = jl.parse_task(same_file_row()), jl.parse_task(mutation_row())
    assert same.mutation.path in same.allowed_files and jl.required_gates(same)[-1] == "mutation"
    # the candidate added its controls and left the code under test alone: the mutant is made
    edited = base + "\n\ndef check_sub():\n    assert sub(5, 3) == 2\n"
    mutant, refusal = jl.apply_mutation(same, edited)
    assert refusal is None and "    return a + b\n" in mutant and "check_sub" in mutant
    # the candidate rewrote, removed or repeated the region the mutant targets: not run, which never passes
    for text in (base.replace("return a - b", "return -(b - a)"), "def check_sub():\n    pass\n", edited + base, None):
        mutant, refusal = jl.apply_mutation(same, text)
        assert mutant is None and refusal["gate"] == "mutation" and refusal["status"] == "not_run"
        assert "must still be in the file exactly once" in refusal["detail"]
        full = [(g, "passed") for g in jl.required_gates(same)[:-1] if g != "checks"] + [("checks", "not_applicable")]
        assert jl.draw_verdict(same, [*_gates(*full), refusal]) == (False, "mutation")
    # the junior may not edit the file: a mutant that does not apply is a defect of the task, as before
    mutant, refusal = jl.apply_mutation(other, "def sub(a, b):\n    return b - a\n")
    assert mutant is None and refusal["status"] == "failed" and "does not apply" in refusal["detail"]
    assert jl.apply_mutation(other, base)[0] == "def sub(a, b):\n    return a + b\n"
    with pytest.raises(ValueError, match="has no mutation"):
        jl.apply_mutation(jl.parse_task(task_row()), base)
    # what the junior is told for its second try: no word about the mutant itself
    told = jl.mechanical_summary(same, {"failed_gate": "mutation", "gates": [jl.apply_mutation(same, None)[1]]})
    assert "Leave that code exactly as it is" in told and "mutant" not in told and "return a" not in told
    assert "deliberately broken" in jl.mechanical_summary(same, {"failed_gate": "mutation", "gates": [jl.gate("mutation", "failed")]})


def test_dryrun_task_ids_stay_out_of_a_loop():
    receipt = {"kind": "junior_loop_dryrun_receipt", "tasks": [{"task_id": "ONC-M01"}, {"task_id": "ONC-T04"}]}
    assert jl.dryrun_overlap(receipt, ["ONC-M02", "ONC-I01"]) == []
    assert jl.dryrun_overlap(receipt, ["ONC-T04", "ONC-M03", "ONC-M01"]) == ["ONC-M01", "ONC-T04"]
    assert jl.dryrun_overlap({"kind": "junior_loop_dryrun_receipt"}, ["a"]) == []
    with pytest.raises(ValueError, match="not the receipt of a dry run"):
        jl.dryrun_overlap({"kind": "junior_loop_receipt", "tasks": [{"task_id": "a"}]}, ["a"])


# ------------------------------------------------------------------ after the incident: resource caps of a run

def _cgroup(tmp_path, pids, memory, line="0::/user.slice/app.slice/run-r1.scope\n"):
    d = tmp_path / "sys" / "user.slice" / "app.slice" / "run-r1.scope"
    d.mkdir(parents=True, exist_ok=True)
    proc = tmp_path / "proc_cgroup"
    proc.write_text(line)
    for name, value in (("pids.max", pids), ("memory.max", memory)):
        if value is not None:
            (d / name).write_text(f"{value}\n")
    return {"proc_cgroup": proc, "cgroup_root": tmp_path / "sys"}


def test_resource_caps_are_read_from_the_cgroup_of_the_process(tmp_path):
    capped = jl.resource_caps(**_cgroup(tmp_path / "a", 400, 8589934592), launcher="systemd-scope", rlimit_nproc=120058)
    assert capped == {"capped": True, "cgroup": "/user.slice/app.slice/run-r1.scope", "pids_max": 400,
                      "memory_max_bytes": 8589934592, "launcher": "systemd-scope", "rlimit_nproc": 120058}
    # "max" is no cap; one of the two is not enough; the launcher's word decides nothing
    assert jl.resource_caps(**_cgroup(tmp_path / "b", "max", "max"), launcher="systemd-scope")["capped"] is False
    half = jl.resource_caps(**_cgroup(tmp_path / "c", 400, "max"))
    assert half["capped"] is False and half["pids_max"] == 400 and half["memory_max_bytes"] is None
    assert jl.resource_caps(**_cgroup(tmp_path / "d", None, None))["capped"] is False          # files missing
    v1 = jl.resource_caps(**_cgroup(tmp_path / "e", 400, 1 << 30, line="12:pids:/user.slice\n1:name=systemd:/x\n"))
    assert v1["capped"] is False and v1["cgroup"] is None                                      # no cgroup v2 line
    gone = jl.resource_caps(proc_cgroup=tmp_path / "nope", cgroup_root=tmp_path)
    assert gone == {"capped": False, "cgroup": None, "pids_max": None, "memory_max_bytes": None,
                    "launcher": None, "rlimit_nproc": None}
    assert set(jl.resource_caps()) == set(gone)                                                # the real files, whatever they say
    # the receipt: this command, and every command that worked on the cache
    rows = [{"at": "t1", "command": "selfcheck", "resource_caps": capped},
            {"at": "t2", "command": "attempt", "resource_caps": half}, {"at": "t3", "command": "prs"}]
    block = jl.caps_block(capped, rows)
    assert block["invocations"] == 3 and block["every_invocation_capped"] is False and block["this_command"] == capped
    assert block["uncapped_invocations"] == [{"at": "t2", "command": "attempt"}, {"at": "t3", "command": "prs"}]
    assert jl.caps_block(capped, rows[:1])["every_invocation_capped"] is True
    assert jl.caps_block(capped, [])["every_invocation_capped"] is False                       # nothing recorded: not a yes
    # what a run left behind in its own scope
    assert jl.scope_leftovers("101\n202\n303\n", 202) == [101, 303]
    assert jl.scope_leftovers("202\n", 202) == [] and jl.scope_leftovers("101\n303\n", 202) == []   # not our scope
    assert jl.EXIT_TIMEOUT not in (jl.EXIT_OK, jl.EXIT_REFUSED, jl.EXIT_PARTIAL, jl.EXIT_NEVER_STARTED)

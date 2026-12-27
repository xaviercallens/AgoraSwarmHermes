"""Guided junior PR loop: the agreement control (owner decision of 25 Dec 2026) and the review source.

In GWAYA a candidate is VERIFIED only when a second candidate agrees with it.  In the dry run the
runner's "first passing draw" picked the worst of three passing draws for one task: draw 1 differed,
draws 2 and 3 were the same and better.  The control groups the passing draws by their normalised
result; the selected candidate is the earliest draw of the largest group and carries ``AGREED`` or
``SINGLE``.  It is a control: these tests also check that it accepts and rejects nothing.

Fakes only: a scripted model, a fake ``gh``, a tiny complete bare repository in the pytest temp
directory.  No GPU, no network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agora_control import junior_loop as jl
from agora_control import ow_autonomy as ow
from test_junior_loop import mutation_row, review_row, task_row
from test_junior_pr_loop_runner import (  # noqa: F401 - 'runner' is a fixture
    NO_ANSWER, OK, PY, README_GOOD, README_MISS, SUBDOC_GOOD, Toy, _future, ans, runner)

ROOT = Path(__file__).resolve().parents[1]


def draw(i, passed=True, **classes):
    return {"candidate": i, "passed": passed, "result_classes": classes or None, "diff": f"diff {i}\n"}


# ------------------------------------------------------------------ normalised result of one file

def test_python_files_are_compared_by_their_syntax_tree():
    a = 'def add(a, b):\n    """Sum."""\n    return a + b\n'
    b = "def add(a,b):   # same thing, other layout\n    '''Sum.'''\n\n    return (a + b)\n"
    assert jl.result_class("calc.py", a) == jl.result_class("calc.py", b)       # formatting and comments do not matter
    assert jl.result_class("calc.py", a).startswith("py-ast:")
    assert jl.result_class("calc.py", a) != jl.result_class("calc.py", a.replace("Sum.", "Total."))  # a docstring does
    assert jl.result_class("calc.py", a) != jl.result_class("calc.py", a.replace("a + b", "b + a"))
    assert jl.result_class("stub.pyi", "x: int\n") == jl.result_class("stub.pyi", "x:int\n")
    # a Python file that does not parse falls back to text: it is still compared, never an error
    broken, same_broken = "def add(a, b)\n    return a + b\n", "def add(a, b)   \n    return a + b\n\n\n"
    assert jl.result_class("calc.py", broken).startswith("text:")
    assert jl.result_class("calc.py", broken) == jl.result_class("calc.py", same_broken)
    assert jl.result_class("calc.py", "x = '\\x00'\n".replace("\\x00", "\x00")).startswith("text:")  # null byte: ValueError
    assert jl.result_class("calc.py", None) == "absent"


def test_other_files_are_compared_as_normalised_text():
    a = "# Title\n\nHello the world\n"
    assert jl.normalise_text("a  \r\nb\t\n\n\n\nc\n\n") == "a\nb\n\nc"
    assert jl.normalise_text("\n\n") == ""
    assert jl.result_class("README.md", a) == jl.result_class("README.md", "# Title   \r\n\r\n\r\nHello the world")
    assert jl.result_class("README.md", a) != jl.result_class("README.md", a.replace("the", "teh"))
    assert jl.result_class("src/lib.rs", "fn a() {}\n").startswith("text:")
    # leading spaces are content (indentation), only trailing ones are dropped
    assert jl.result_class("Main.lean", "  exact h\n") != jl.result_class("Main.lean", "exact h\n")
    classes = jl.result_classes({"b.md": "x\n", "a.py": "x = 1\n", "new.py": None})
    assert list(classes) == ["a.py", "b.md", "new.py"] and classes["new.py"] == "absent"


# ------------------------------------------------------------------ groups and the selection rule

def test_the_dry_run_case_two_identical_draws_beat_the_first_passing_one():
    # ONC-M10 of the dry run: draw 0 passed but differs, draws 1 and 2 give the same result
    draws = [draw(0, f="py-ast:x"), draw(1, f="py-ast:y"), draw(2, f="py-ast:y")]
    assert jl.agreement_groups(draws) == [[0], [1, 2]]
    sel = jl.select_candidate(draws, rule=jl.AGREEMENT_RULE)
    assert sel["selected"] == 1 and sel["rule"] == "agreement_then_first" and sel["passing"] == [0, 1, 2]
    assert sel["groups"] == [[0], [1, 2]]
    assert sel["agreement"] == {"status": "AGREED", "group": [1, 2], "group_size": 2, "passing": 3}
    # a run started before the control keeps the old rule, with the old record, byte for byte
    assert jl.select_candidate(draws) == {"selected": 0, "rule": "first_passing", "passing": [0, 1, 2]}
    assert jl.select_candidate(draws, rule=jl.FIRST_PASSING_RULE)["selected"] == 0
    with pytest.raises(ValueError, match="unknown selection rule"):
        jl.select_candidate(draws, rule="majority")


def test_ties_go_to_the_group_whose_earliest_draw_comes_first_and_single_is_said():
    every_one_differs = [draw(0, f="a"), draw(1, f="b"), draw(2, f="c")]
    sel = jl.select_candidate(every_one_differs, rule=jl.AGREEMENT_RULE)
    assert sel["selected"] == 0 and sel["agreement"]["status"] == "SINGLE" and sel["agreement"]["passing"] == 3
    two_pairs = [draw(0, f="a"), draw(1, f="b"), draw(2, f="b"), draw(3, f="a")]
    sel = jl.select_candidate(two_pairs, rule=jl.AGREEMENT_RULE)
    assert sel["groups"] == [[0, 3], [1, 2]] and sel["selected"] == 0 and sel["agreement"]["status"] == "AGREED"
    alone = [draw(0, passed=False), draw(1, f="a"), draw(2, passed=False)]
    sel = jl.select_candidate(alone, rule=jl.AGREEMENT_RULE)
    assert sel["selected"] == 1 and sel["agreement"] == {"status": "SINGLE", "group": [1], "group_size": 1, "passing": 1}
    # a failed draw never joins a group, whatever its result looks like
    with_failed = [draw(0, passed=False, f="a"), draw(1, f="a"), draw(2, f="b")]
    assert jl.agreement_groups(with_failed) == [[1], [2]]
    assert jl.agreement_status([[1], [2]], 0) is None
    none = jl.select_candidate([draw(0, passed=False)], rule=jl.AGREEMENT_RULE)
    assert none == {"selected": None, "rule": "none_passed", "passing": [], "groups": [], "agreement": None}
    # two draws that change different files are different results
    assert jl.agreement_groups([draw(0, a="x", b="base"), draw(1, a="x", b="other")]) == [[0], [1]]
    # draws written before the control carry no classes: they are compared by their diff
    old = [{"candidate": 0, "passed": True, "diff": "d1\n"}, {"candidate": 1, "passed": True, "diff": "d1  \n\n"},
           {"candidate": 2, "passed": True, "diff": "d2\n"}]
    assert jl.agreement_groups(old) == [[0, 1], [2]]


def test_behavioural_pairs_join_groups_and_only_passing_draws():
    draws = [draw(0, f="a"), draw(1, f="b"), draw(2, f="c"), draw(3, passed=False, f="d")]
    assert jl.agreement_pairs_due(draws) == [(0, 1), (0, 2), (1, 2)]
    assert jl.agreement_pairs_due([draw(0, f="a"), draw(1, f="a")]) == []  # one class: nothing to run
    pairs = [{"a": 0, "b": 1, "agree": False}, {"a": 0, "b": 2, "agree": False}, {"a": 1, "b": 2, "agree": True},
             {"a": 0, "b": 3, "agree": True},      # names a draw that did not pass: ignored
             {"a": 0, "b": 1, "agree": "yes"}]     # only a real True joins
    assert jl.agreement_groups(draws, pairs) == [[0], [1, 2]]
    sel = jl.select_candidate(draws, rule=jl.AGREEMENT_RULE, pairs=pairs)
    assert sel["selected"] == 1 and sel["agreement"]["status"] == "AGREED"
    chain = [{"a": 0, "b": 1, "agree": True}, {"a": 1, "b": 2, "agree": True}, {"a": 0, "b": 2, "agree": False}]
    assert jl.agreement_groups(draws, chain) == [[0, 1, 2]]  # connected components, every pair result is kept apart


def test_a_judge_score_still_only_orders_passing_draws_and_the_status_is_recorded():
    draws = [draw(0, f="a"), draw(1, f="b"), draw(2, f="b")]
    sel = jl.select_candidate(draws, {0: 5.0, 1: 1.0}, rule=jl.AGREEMENT_RULE)
    assert sel["selected"] == 0 and sel["rule"] == "judge_ranked" and sel["groups"] == [[0], [1, 2]]
    assert sel["agreement"]["status"] == "SINGLE"       # the judge chose a draw nobody agrees with: it is said
    assert "groups" not in jl.select_candidate(draws, {0: 5.0})  # old rule with scores: the old record


# ------------------------------------------------------------------ the task key

def agreement_row(**over):
    agreement = {"cmd": ["{python}", "agree.py"], "timeout_s": 60,
                 "files": {"agree.py": "AGREEMENT_SECRET_LINE = 'only the runner sees this differential check'\n"}}
    return task_row(allowed_files=["calc.py"], agreement={**agreement, **over.pop("agreement", {})}, **over)


def test_agreement_key_is_parsed_hidden_and_optional():
    t = jl.parse_task(agreement_row())
    assert t.agreement.cmd == ("{python}", "agree.py") and t.agreement.timeout_s == 60.0
    assert t.agreement.files[0][0] == "agree.py"
    assert jl.task_commands(t)[-1] == ("the agreement check", ("{python}", "agree.py"))
    assert jl.parse_task(task_row()).agreement is None and jl.task_commands(jl.parse_task(task_row()))[-1][0] == "the acceptance check"
    # hidden like the acceptance check: never in the prompt, and feedback may not quote it
    prompt = jl.task_prompt(t, {"calc.py": "def add(a, b):\n    return a + b\n"})
    assert "AGREEMENT_SECRET_LINE" not in prompt and "agree.py" not in prompt
    assert [(k, p) for k, p, _ in jl.hidden_files(t)] == [("agreement", "agree.py")]
    with pytest.raises(jl.FeedbackRefused, match="hidden agreement file agree.py"):
        jl.check_feedback(t, "Compare with AGREEMENT_SECRET_LINE = 'only the runner sees this differential check' please.")
    jl.check_feedback(t, "Your function returns the wrong value for negative numbers.")
    both = jl.parse_task(mutation_row(agreement={"cmd": ["true"]}))
    assert [k for k, _, _ in jl.hidden_files(both)] == ["acceptance"] and both.agreement.files == ()
    assert jl.hidden_line_quoted(both, "nothing of the kind") is None
    visible = task_row()
    visible["acceptance"] = {**visible["acceptance"], "visible": True, "files": {"t.py": "A_LONG_VISIBLE_ACCEPTANCE_LINE = 12345\n"}}
    assert jl.hidden_files(jl.parse_task(visible)) == []


@pytest.mark.parametrize("agreement,match", [
    ("agree.py", "agreement must be"),
    ({"files": {}}, "agreement must be"),
    ({"cmd": ["x"], "extra": 1}, "agreement must be"),
    ({"cmd": "python agree.py"}, "non-empty list of strings"),
    ({"cmd": ["x"], "timeout_s": 0}, "timeout_s must be"),
    ({"cmd": ["x"], "files": ["agree.py"]}, "agreement.files must map"),
    ({"cmd": ["x"], "files": {"../agree.py": "x"}}, "escapes"),
    ({"cmd": ["x"], "files": {"calc.py": "x"}}, "agreement file is also an allowed file"),
    ({"cmd": ["x"], "files": {".agreement_other/calc.py": "x"}}, "second candidate's tree"),
    ({"cmd": ["{lean}", "x"]}, "placeholder that tools does not define"),
])
def test_agreement_key_refusals(agreement, match):
    with pytest.raises(jl.TaskError, match=match):
        jl.parse_task(task_row(allowed_files=["calc.py"], agreement=agreement))


def test_allowed_file_inside_the_other_tree_is_refused_with_an_agreement():
    with pytest.raises(jl.TaskError, match="second candidate's tree"):
        jl.parse_task(task_row(allowed_files=[".agreement_other/x.md"], agreement={"cmd": ["true"]}))


# ------------------------------------------------------------------ review file, PR body, receipt block, export

def test_review_file_shows_the_groups_table():
    t = jl.parse_task(task_row(allowed_files=["calc.py"]))
    draws = [{"candidate": i, "passed": True, "failed_gate": None, "gates": [], "title": "T", "rationale": "R", "diff": "d\n"}
             for i in range(3)]
    sel = jl.select_candidate([draw(0, f="a"), draw(1, f="b"), draw(2, f="b")], rule=jl.AGREEMENT_RULE)
    md = jl.review_markdown(t, 1, draws, sel)
    assert "## Agreement control (reported; it accepts and rejects nothing)" in md
    assert "| 1 | 0 | 1 | SINGLE |" in md and "| 2 | 1, 2 | 2 | AGREED (selected: 1) |" in md
    assert "Selected candidate 1: **AGREED** (2 of 3 passing draw(s) in its group)" in md
    assert "behavioural agreement check" not in md
    assert md.index("## Agreement control") < md.index("## Selected candidate: diff")
    none = jl.review_markdown(t, 1, [{"candidate": 0, "passed": False, "failed_gate": "parse", "gates": []}],
                              jl.select_candidate([draw(0, passed=False)], rule=jl.AGREEMENT_RULE))
    assert "No draw passed the gates: there is nothing to compare." in none
    # the old record has no groups: the review file of an old run is unchanged
    assert "Agreement control" not in jl.review_markdown(t, 1, draws, {"selected": 0, "rule": "first_passing"})
    # with a behavioural check: the pairs are named, never the hidden command or its output
    tb = jl.parse_task(agreement_row())
    pairs = [{"a": 0, "b": 1, "agree": True, "rc": 0}, {"a": 0, "b": 2, "agree": False, "rc": 1}]
    sel = jl.select_candidate([draw(0, f="a"), draw(1, f="b"), draw(2, f="c")], rule=jl.AGREEMENT_RULE, pairs=pairs)
    md = jl.review_markdown(tb, 1, draws, {**sel, "agreement_pairs": pairs})
    assert "draws 0 and 1: same behaviour; draws 0 and 2: different or not run" in md
    assert "AGREEMENT_SECRET_LINE" not in md and "agree.py" not in md
    assert "no pair of different results to compare" in jl.review_markdown(tb, 1, draws, {**sel, "agreement_pairs": []})


def _body(producer="direct", **over):
    kw = dict(producer=producer, model="qwen3.5:9b", model_digest="0123456789ab", k=3, candidate=1, junior_title="T",
              junior_rationale="R", stats=ow.DiffStats(["README.md"], 1, 1), commands=[])
    kw.update(over)
    return jl.pr_body(jl.parse_task(task_row()), **kw)


def test_pr_body_says_the_agreement_status_and_that_it_is_a_control():
    agreed = _body(agreement={"status": "AGREED", "group": [1, 2], "group_size": 2, "passing": 3})
    assert "- Agreement: **AGREED**, 2 of 3 passing draws gave the same result." in agreed
    assert "it is reported and it accepted nothing" in agreed
    single = _body(agreement={"status": "SINGLE", "group": [0], "group_size": 1, "passing": 2})
    assert "- Agreement: **SINGLE**, no other passing draw gave the same result (2 passing draw(s))." in single
    assert "Agreement:" not in _body()                      # an old run has no record: nothing is said
    assert "Agreement:" not in _body("frontier", agreement={"status": "AGREED", "group_size": 2, "passing": 2})
    assert jl.public_text_violations(agreed + single) == []


def test_receipt_block_reports_ok_rates_by_status_and_decides_nothing():
    def row(a1, review1, a2=None, review2=None, selected1=0):
        sel = {"1": {"selected": selected1, "rule": "agreement_then_first", "agreement": a1, "review": review1}}
        if a2 is not None:
            sel["2"] = {"selected": 0, "rule": "agreement_then_first", "agreement": a2, "review": review2}
        return {"selection": sel}

    rows = [row("AGREED", "ok"), row("AGREED", "ok"), row("AGREED", "defect", "SINGLE", "ok"), row("SINGLE", "defect"),
            row("SINGLE", None), row(None, "defect", selected1=None), {"task_id": "from an old receipt"}]
    block = jl.agreement_block(rows)
    assert block["reported_only"] is True and block["rules"] == ["agreement_then_first"]
    agreed, single = block["by_status"]["AGREED"], block["by_status"]["SINGLE"]
    assert (agreed["selected"], agreed["reviewed"], agreed["review_ok"]["k"], agreed["review_ok"]["n"]) == (3, 3, 2, 3)
    assert (single["selected"], single["reviewed"], single["review_ok"]["k"], single["review_ok"]["n"]) == (3, 2, 1, 2)
    assert agreed["review_ok"]["wilson95"] == [round(x, 4) for x in jl.wilson(2, 3)]
    assert block["by_attempt"]["2"]["SINGLE"]["review_ok"]["k"] == 1 and block["by_attempt"]["2"]["AGREED"]["selected"] == 0
    assert block["none_passed"] == 1 and block["status_not_recorded"] == 0
    old = jl.agreement_block([{"selection": {"1": {"selected": 0, "rule": "first_passing", "agreement": None, "review": "ok"}}}])
    assert old["status_not_recorded"] == 1 and old["by_status"]["AGREED"]["review_ok"]["rate"] is None
    assert jl.agreement_block([])["by_status"]["SINGLE"] == {"selected": 0, "reviewed": 0, "review_ok": jl.rate(0, 0)}


def test_old_dry_run_receipt_stays_readable():
    """The receipt sealed before the control (25 Dec 2026, harness 37f2340) still verifies and still serves."""
    old = json.loads((ROOT / "docs" / "junior_pr_loops" / "receipts" / "receipt_loop1_dryrun_2026-12-25.json").read_text())
    assert jl.seal_is_valid(old) and old["kind"] == "junior_loop_dryrun_receipt"
    assert jl.dryrun_overlap(old, ["some-loop-task"]) == [] and jl.dryrun_overlap(old, ["ONC-M10"]) == ["ONC-M10"]
    block = jl.agreement_block(old["tasks"])   # its task rows carry no selection: nothing is counted, nothing breaks
    assert block["none_passed"] == 0 and block["status_not_recorded"] == 0 and block["rules"] == []
    now = {"harness_files": {**old["harness_files"], "junior_loop.py": "changed"},
           "run_config": {**old["run_config"], "selection_rule": jl.AGREEMENT_RULE}}
    changes = jl.harness_changes(old, now)
    assert changes["harness_changed"] and changes["files_changed"] == ["junior_loop.py"]
    assert changes["settings_changed"] == ["selection_rule"]


def test_training_rows_carry_the_agreement_status_and_the_review_source():
    t = jl.parse_task(task_row())
    draws = [{"attempt": 1, "candidate": 0, "passed": True, "text": "a", "diff": "d",
              "agreement": {"status": "AGREED", "group": [0, 1], "group_size": 2, "passing": 2}},
             {"attempt": 1, "candidate": 1, "passed": True, "text": "b", "diff": "d",
              "agreement": {"status": "AGREED", "group": [0, 1], "group_size": 2, "passing": 2}},
             {"attempt": 1, "candidate": 2, "passed": False, "failed_gate": "parse", "text": "", "agreement": None}]
    remote = jl.parse_review(review_row(source="remote", reviewer="remote:agy"))
    rows = jl.training_rows(t, prompts={1: "P"}, draws=draws, selected={1: 0}, reviews={1: remote},
                            frontier_draw={"passed": True, "text": "f", "diff": "fd"})
    assert [(r["agreement_status"], r["agreement_group_size"]) for r in rows] == [("AGREED", 2), ("AGREED", 2), (None, None),
                                                                                (None, None)]
    assert [r["review_source"] for r in rows] == ["remote", "remote", "remote", None]
    assert rows[0]["label"] == 1 and rows[1]["label"] is None  # the status changes no label


# ------------------------------------------------------------------ review source (control center or remote)

def test_review_source_defaults_to_the_control_center_and_remote_is_always_said():
    assert jl.parse_review(review_row()).source == "control-center"
    remote = jl.parse_review(review_row(source="remote", reviewer="remote:agy"))
    assert remote.source == "remote" and jl.remote_reviewers([None, remote, remote]) == ["remote:agy"]
    assert jl.remote_reviewers([jl.parse_review(review_row()), None]) == []
    with pytest.raises(jl.ReviewError, match="source must be one of"):
        jl.parse_review(review_row(source="amcp"))
    plain = _body()
    assert "A frontier model (Claude Code) wrote the task and reviewed the result. It did not edit the change." in plain
    assert "Review source" not in plain
    said = _body(remote_reviewers=["remote:agy"])
    assert "**Review source: remote.**" in said and "`remote:agy`" in said and "signed AMCP event" in said
    assert "Another AI coding agent reviewed the result. Nobody edited the change." in said
    assert "wrote the task and reviewed the result" not in said   # the control-center sentence would be false here
    corrected = _body("corrected", remote_reviewers=["remote:agy", "remote:claude-code"])
    assert "A reviewer then gave written feedback once, with no code" in corrected and "`remote:claude-code`" in corrected
    assert "The frontier reviewer (Claude Code) then gave written feedback" in _body("corrected")
    frontier = _body("frontier", remote_reviewers=["remote:agy"])
    assert "**Frontier.**" in frontier and "**Review source: remote.**" in frontier
    for text in (said, corrected, frontier):
        assert jl.public_text_violations(text) == []
    assert "@\u200bsomeone" in _body(remote_reviewers=["remote:@someone"])  # a sender name pings nobody


# ------------------------------------------------------------------ the runner, end to end with fakes

SUBDOC_OTHER = ans("Document sub", "Adds a docstring to sub().", "calc.py", "def sub(a, b):",
                   'def sub(a, b):\n    """Subtract b from a."""')
SUBDOC_SAME = ans("Document sub", "Adds a docstring to sub().", "calc.py", "def sub(a, b):",
                  "def sub(a, b):  # documented\n    '''Return a minus b.'''")
SUBDOC_BEHAVES_OTHERWISE = ans("Document sub", "Adds a docstring to sub().", "calc.py", "def sub(a, b):",
                               'def sub(a, b):\n    """Return a minus b."""\n    if a == 7:\n        return 0')
AGREE_SCRIPT = """import importlib.util
import sys

import calc

HIDDEN_AGREEMENT_MARKER_ONLY_FOR_THE_RUNNER = 1
spec = importlib.util.spec_from_file_location("other_calc", ".agreement_other/calc.py")
other = importlib.util.module_from_spec(spec)
spec.loader.exec_module(other)
same = all(calc.sub(a, b) == other.sub(a, b) for a in range(10) for b in range(3))
sys.exit(0 if same else 1)
"""


def test_runner_selects_the_agreed_draw_and_reports_the_control_everywhere(tmp_path, runner, monkeypatch, capsys):
    toy = Toy(tmp_path, runner, ["subdoc", "readme"], monkeypatch)
    toy.setup()
    # subdoc: draw 0 passes but differs; draws 1 and 2 are the same once normalised (quotes, comment).
    # readme: one passing draw only.
    assert toy.attempt(1, [SUBDOC_OTHER, SUBDOC_GOOD, SUBDOC_SAME, README_MISS, README_GOOD, NO_ANSWER]) == 0
    assert json.loads((toy.run_dir / "run_config.json").read_text())["selection_rule"] == "agreement_then_first"
    assert [toy.draw("subdoc", 1, i)["passed"] for i in range(3)] == [True, True, True]  # the control rejected nothing
    sel = json.loads((toy.run_dir / "selection" / "a1" / "subdoc.json").read_text())
    assert sel["selected"] == 1 and sel["rule"] == "agreement_then_first" and sel["groups"] == [[0], [1, 2]]
    assert sel["agreement"] == {"status": "AGREED", "group": [1, 2], "group_size": 2, "passing": 3}
    assert sel["agreement_pairs"] == []           # no behavioural check on this task
    # every draw record says where it stands
    assert [toy.draw("subdoc", 1, i)["agreement"]["status"] for i in range(3)] == ["SINGLE", "AGREED", "AGREED"]
    assert toy.draw("subdoc", 1, 1)["result_classes"]["calc.py"].startswith("py-ast:")
    assert toy.draw("subdoc", 1, 1)["result_classes"] == toy.draw("subdoc", 1, 2)["result_classes"]
    assert toy.draw("subdoc", 1, 1)["diff"] != toy.draw("subdoc", 1, 2)["diff"]
    assert toy.draw("readme", 1, 0)["agreement"] is None and toy.draw("readme", 1, 0)["result_classes"] is None
    assert toy.draw("readme", 1, 1)["agreement"]["status"] == "SINGLE"
    assert toy.draw("readme", 1, 1)["result_classes"]["README.md"].startswith("text:")
    md = (toy.run_dir / "reviews" / "attempt1" / "subdoc.md").read_text()
    assert "| 2 | 1, 2 | 2 | AGREED (selected: 1) |" in md and "selected candidate: 1 (rule: agreement_then_first)" in md
    template = [json.loads(x) for x in (toy.run_dir / "reviews_attempt1.template.jsonl").read_text().splitlines()]
    assert [(r["task_id"], r["candidate"]) for r in template] == [("subdoc", 1), ("readme", 1)]

    # the review still decides: a reviewer may refuse an AGREED candidate and accept a SINGLE one
    toy.review(1, [{"task_id": "subdoc", "candidate": 1, **OK}, {"task_id": "readme", "candidate": 1, **OK}])
    assert toy.cli("prs", "--open-prs", "--private-names-file", str(toy.names_file)) == 0
    bodies = {p["branch"].split("-", 1)[1]: p["body"] for p in toy.gh.prs.values()}
    assert "- Agreement: **AGREED**, 2 of 3 passing draws gave the same result." in bodies["subdoc"]
    assert "- Agreement: **SINGLE**, no other passing draw gave the same result (1 passing draw(s))." in bodies["readme"]
    assert json.loads((toy.run_dir / "prs" / "subdoc.json").read_text())["agreement"] == "AGREED"
    assert json.loads((toy.run_dir / "prs" / "readme.json").read_text())["review_source"] == "control-center"
    # the PR is built from the selected draw, byte for byte
    assert "Return a minus b." in toy.draw("subdoc", 1, 1)["diff"] and "candidate 2 of 3" in bodies["subdoc"]

    assert toy.cli("seal", "--export-training") == 0
    receipt = json.loads((toy.run_dir / "receipt_loop1.json").read_text())
    assert receipt["verdict"]["direct"]["k"] == 2                      # targets: gates plus review, unchanged
    block = receipt["agreement"]
    assert block["selection_rule"] == "agreement_then_first" and block["scored"]["reported_only"] is True
    assert block["scored"]["by_status"]["AGREED"]["review_ok"]["k"] == 1
    assert block["scored"]["by_status"]["SINGLE"] == {"selected": 1, "reviewed": 1, "review_ok": jl.rate(1, 1)}
    assert block["anchor"]["by_status"]["AGREED"]["selected"] == 0
    rows = {r["task_id"]: r for r in receipt["tasks"]}
    assert rows["subdoc"]["selection"]["1"] == {"selected": 1, "rule": "agreement_then_first", "agreement": "AGREED",
                                                "group_size": 2, "review": "ok"}
    assert rows["readme"]["review_sources"] == {"1": "control-center"} and receipt["remote_reviews"] == {}
    assert [d["agreement"] for d in receipt["draws"] if d["task_id"] == "subdoc"] == ["SINGLE", "AGREED", "AGREED"]
    export = toy.run_dir / "training_export"
    out = [json.loads(x) for name in ("train.jsonl", "heldout.jsonl") for x in (export / name).read_text().splitlines()]
    got = sorted((r["task_id"], r["candidate"], r["agreement_status"], r["label"]) for r in out)
    assert got == [("readme", 0, None, 0), ("readme", 1, "SINGLE", 1), ("readme", 2, None, 0),
                   ("subdoc", 0, "SINGLE", None), ("subdoc", 1, "AGREED", 1), ("subdoc", 2, "AGREED", None)]
    capsys.readouterr()
    assert toy.cli("attempt", "--attempt", "1", "--hard-stop", _future(), "--dry-run", *PY) == 0
    assert "then: the agreement control" in capsys.readouterr().out


def test_a_run_started_before_the_control_keeps_first_passing(tmp_path, runner, monkeypatch):
    toy = Toy(tmp_path, runner, ["subdoc"], monkeypatch)
    toy.setup()
    old_cfg = {"model": "qwen3.5:9b", "model_digest": "fake", "k": 3, "num_ctx": 8192, "num_predict": 2048,
               "temperatures": [0.2, 0.7, 0.7], "seed_base": jl.SEED_BASE, "think": "off", "num_gpu": None,
               "system_prompt_sha256": jl.sha256_bytes(jl.JUNIOR_SYSTEM_PROMPT.encode())}  # as written on 25 Dec, no rule
    (toy.run_dir / "run_config.json").write_text(json.dumps(old_cfg))
    assert toy.attempt(1, [SUBDOC_OTHER, SUBDOC_GOOD, SUBDOC_SAME]) == 0
    sel = json.loads((toy.run_dir / "selection" / "a1" / "subdoc.json").read_text())
    assert sel == {"task_id": "subdoc", "attempt": 1, "selected": 0, "rule": "first_passing", "passing": [0, 1, 2]}
    assert "agreement" not in toy.draw("subdoc", 1, 0)
    assert "Agreement control" not in (toy.run_dir / "reviews" / "attempt1" / "subdoc.md").read_text()
    assert json.loads((toy.run_dir / "run_config.json").read_text()) == old_cfg     # the frozen settings are not rewritten
    phase = json.loads(sorted((toy.run_dir / "phases").glob("*.json"))[-1].read_text())
    assert phase["run_config_changed"] is True                                      # and the difference is recorded
    toy.review(1, [{"task_id": "subdoc", "candidate": 0, **OK}])
    assert toy.cli("report") == 0
    report = json.loads((toy.run_dir / "report.json").read_text())
    assert report["agreement"]["selection_rule"] == "first_passing"
    assert report["agreement"]["scored"]["status_not_recorded"] == 1 and report["metrics"]["all"]["direct"] == 1


def behavioural_toy(tmp_path, runner, monkeypatch, **agreement):
    toy = Toy(tmp_path, runner, ["subdoc"], monkeypatch)
    row = {"agreement": {"cmd": ["{python}", "agree_sub.py"], "timeout_s": 120, "files": {"agree_sub.py": AGREE_SCRIPT},
                         **agreement}}
    toy.write_tasks(["subdoc"], subdoc=row)
    return toy


def test_behavioural_agreement_joins_draws_that_differ_as_text_only(tmp_path, runner, monkeypatch, capsys):
    toy = behavioural_toy(tmp_path, runner, monkeypatch)
    toy.setup()
    record = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]["subdoc"]
    assert [c["kind"] for c in record["commands"]] == ["acceptance", "agreement"]       # base against base: exit 0
    assert record["commands"][-1]["rc"] == 0 and record["ok"]
    runs = []
    real = runner.Loop.agreement_run
    monkeypatch.setattr(runner.Loop, "agreement_run", lambda self, task, a, b: runs.append((a["candidate"], b["candidate"]))
                        or real(self, task, a, b))
    # three results that differ as text: 0 and 1 behave the same, 2 returns another value for a == 7
    assert toy.attempt(1, [SUBDOC_OTHER, SUBDOC_GOOD, SUBDOC_BEHAVES_OTHERWISE]) == 0
    assert [toy.draw("subdoc", 1, i)["passed"] for i in range(3)] == [True, True, True]
    assert runs == [(0, 1), (0, 2), (1, 2)]
    sel = json.loads((toy.run_dir / "selection" / "a1" / "subdoc.json").read_text())
    assert [(r["a"], r["b"], r["agree"], r["rc"]) for r in sel["agreement_pairs"]] == [(0, 1, True, 0), (0, 2, False, 1),
                                                                                    (1, 2, False, 1)]
    assert sel["groups"] == [[0, 1], [2]] and sel["selected"] == 0 and sel["agreement"]["status"] == "AGREED"
    assert [toy.draw("subdoc", 1, i)["agreement"]["status"] for i in range(3)] == ["AGREED", "AGREED", "SINGLE"]
    md = (toy.run_dir / "reviews" / "attempt1" / "subdoc.md").read_text()
    assert "draws 0 and 1: same behaviour; draws 0 and 2: different or not run; draws 1 and 2: different or not run" in md
    # the differential check stays hidden: not in a prompt, a review file or a draw record
    marker = "HIDDEN_AGREEMENT_MARKER"
    for path in [*(toy.run_dir / "prompts").rglob("*.txt"), *(toy.run_dir / "reviews").rglob("*.md"),
                 *(toy.run_dir / "draws").rglob("*.json")]:
        assert marker not in path.read_text() and "agree_sub.py" not in path.read_text(), path
    # the worktree of the cache is left clean, and nothing of the pair runs stays in the sandbox directory
    assert not list((toy.cache / "sandbox").iterdir())
    # the same command again (a resume): the pairs already run on these results are not run again
    assert toy.attempt(1, [NO_ANSWER]) == 0 and runs == [(0, 1), (0, 2), (1, 2)]
    # feedback that quotes the hidden differential script is refused, like the acceptance file
    toy.review(1, [{"task_id": "subdoc", "candidate": 0, "verdict": "defect", "description_true": True,
                    "feedback": "It must equal HIDDEN_AGREEMENT_MARKER_ONLY_FOR_THE_RUNNER = 1 in the check."}])
    assert toy.attempt(2, [NO_ANSWER]) == 2 and "hidden agreement file" in capsys.readouterr().err
    toy.review(1, [{"task_id": "subdoc", "candidate": 0, **OK}])
    assert toy.cli("prs", "--open-prs", "--private-names-file", str(toy.names_file)) == 0
    body = next(iter(toy.gh.prs.values()))["body"]
    assert "- Agreement: **AGREED**, 2 of 3 passing draws gave the same result." in body and marker not in body


def test_a_candidate_that_does_not_rebuild_to_its_stored_diff_stops_the_pair_run(tmp_path, runner, monkeypatch, capsys):
    toy = behavioural_toy(tmp_path, runner, monkeypatch)
    toy.setup()
    assert toy.attempt(1, [SUBDOC_OTHER, SUBDOC_GOOD, NO_ANSWER]) == 0
    path = toy.run_dir / "draws" / "subdoc" / "a1-c1.json"
    edited = json.loads(path.read_text())
    edited["diff"] = edited["diff"].replace("Return a minus b.", "Return b minus a.")   # a draw record edited by hand
    edited["result_classes"] = {"calc.py": "py-ast:edited"}
    path.write_text(json.dumps(edited))
    assert toy.attempt(1, [NO_ANSWER]) == 2
    assert "does not rebuild to its stored diff" in capsys.readouterr().err


def test_selfcheck_refuses_an_agreement_check_that_cannot_work(tmp_path, runner, monkeypatch, capsys):
    toy = behavioural_toy(tmp_path, runner, monkeypatch, cmd=["{python}", "-c", "import sys; sys.exit(3)"])
    assert toy.freeze() == 0 and toy.cli("selfcheck", *PY) == 2
    problems = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]["subdoc"]["problems"]
    assert len(problems) == 1 and "does not exit 0 on the base tree against itself (rc=3)" in problems[0]
    toy.write_tasks(["subdoc"], subdoc={"agreement": {"cmd": ["no-such-differential-tool", "x"]}})
    assert toy.freeze("--refreeze") == 0 and toy.cli("selfcheck", *PY) == 2
    record = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]["subdoc"]
    assert "the agreement check: no-such-differential-tool is not an executable" in record["problems"][0]
    assert record["commands"] == []          # nothing was run for this task
    capsys.readouterr()


def test_remote_review_is_said_in_the_pr_body_the_record_and_the_receipt(tmp_path, runner, monkeypatch):
    toy = Toy(tmp_path, runner, ["readme"], monkeypatch)
    toy.setup()
    assert toy.attempt(1, [README_GOOD, README_GOOD, README_GOOD]) == 0
    toy.review(1, [{"task_id": "readme", "candidate": 0, "source": "remote", "reviewer": "remote:agy",
                    "notes": "AMCP event amcp-0123456789abcdef", **OK}])
    assert toy.cli("prs", "--open-prs", "--private-names-file", str(toy.names_file)) == 0
    body = next(iter(toy.gh.prs.values()))["body"]
    assert "**Review source: remote.**" in body and "`remote:agy`" in body
    assert "- Agreement: **AGREED**, 3 of 3 passing draws gave the same result." in body
    rec = json.loads((toy.run_dir / "prs" / "readme.json").read_text())
    assert rec["review_source"] == "remote" and rec["remote_reviewers"] == ["remote:agy"]
    assert toy.cli("seal") == 0
    receipt = json.loads((toy.run_dir / "receipt_loop1.json").read_text())
    assert receipt["remote_reviews"] == {"readme": {"1": "remote"}}

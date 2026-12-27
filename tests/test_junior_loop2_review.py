"""Loop 2: fixes asked by the independent review of PR #50 (26 Dec 2026), with the review's probes as regression
tests: tools that must exist, tool errors, strict parsing of markdown FILE lines, exit 3 after progress, judge keys
and dry-run seeds across repair rounds, the frontier's tools in a PR body."""

from __future__ import annotations

import json
import sys

import pytest

import junior_loop_fakes as fk
from agora_control import junior_loop as jl
from agora_control import junior_loop_supervisor as sup
from agora_control import ow_autonomy as ow
from test_junior_loop2_repair import SR, repair_toy
from test_junior_loop2_tools import DOC_TOOLS, FAKE_RUFF, commit_files, fake
from test_junior_pr_loop_runner import OK, PY, README_GOOD, README_MISS, SUB_GOOD, Toy, _future, ans, runner  # noqa: F401

S, D, E = "<<<<<<< SEARCH", "=======", ">>>>>>> REPLACE"
MISS2 = ans("Fix typo", "Fixes it.", "README.md", "Hello tehhh world", "Hello the world")


# ------------------------------------------------------------------ 1. a switched-on tool must exist

def test_which_cargo_and_which_tools_a_task_needs():
    assert jl.cargo_program(jl.parse_task(fk.task("a", tools={"cargo": "/opt/cargo"}))) == "/opt/cargo"
    assert jl.cargo_program(jl.parse_task(fk.task("b", env={"CARGO_TARGET_DIR": "t"}))) == "cargo"
    assert jl.cargo_program(jl.parse_task(fk.task("c"))) is None
    assert jl.tool_probe_argv("cargo_fmt", jl.parse_task(fk.task("b", env={"CARGO_NET_OFFLINE": "true"})), "/p") == [
        "cargo", "fmt", "--version"]
    s = jl.parse_switches({"post_edit_tools": ["ruff_fix", "ruff_format", "cargo_fmt"]})
    assert jl.tools_needed(jl.parse_task(fk.task("r", allowed_files=["src/a.rs", "x.py"])), s) == [
        "ruff_fix", "ruff_format", "cargo_fmt"]
    assert jl.tools_needed(jl.parse_task(fk.task("m")), s) == []  # README.md: no tool runs, none is needed


ONCE = """#!{python}
import os, sys
marker = {marker!r}
if sys.argv[1:] == ["--version"] and os.path.exists(marker):
    os.unlink(marker)
    sys.exit(1)
os.execv({ruff!r}, [{ruff!r}, *sys.argv[1:]])
"""


def test_selfcheck_refuses_a_missing_tool_and_a_failed_probe_is_not_remembered(tmp_path, runner, monkeypatch, capsys):  # noqa: F811
    toy = Toy(tmp_path, runner, ["docstring"], monkeypatch)
    broken = fake(tmp_path, "broken_ruff", "#!{python}\nimport sys\nsys.exit(2)\n")
    toy.rows["docstring"]["tools"] = {"ruff": broken}
    toy.write_tasks(["docstring"])
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"post_edit_tools": ["ruff_fix"]}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 2
    assert "post-edit tool ruff_fix" in capsys.readouterr().out
    # a tool that fails its probe once, during a draw: the next draw probes again
    real = fake(tmp_path, "fake_ruff", FAKE_RUFF)
    marker = tmp_path / "fail_once"
    once = tmp_path / "once_ruff"
    once.write_text(ONCE.format(python=sys.executable, marker=str(marker), ruff=real))
    once.chmod(0o755)
    toy.rows["docstring"]["tools"] = {"ruff": str(once)}
    toy.write_tasks(["docstring"])
    assert toy.freeze("--switches", str(switches), "--refreeze") == 0 and toy.cli("selfcheck", *PY) == 0
    marker.write_text("x")
    assert toy.attempt(1, [DOC_TOOLS, DOC_TOOLS], "--k", "2") == 0
    first, second = toy.draw("docstring", 1, 0), toy.draw("docstring", 1, 1)
    assert first["post_edit_tools"][0]["status"] == "not_available" and first["raw"] == {"same_as_fixed": True}
    assert second["post_edit_tools"][0]["status"] == "ran" and second["post_edit_tools"][0]["changed"]


# ------------------------------------------------------------------ 2. a tool error is an error

FORMAT_FAILS = FAKE_RUFF.replace('cmd, rest = args[0], args[1:]', 'cmd, rest = args[0], args[1:]\n'
                                 'target = [a for a in rest if a.endswith(".py")]\n'
                                 'if cmd == "format" and target and chr(34) * 3 in open(target[0]).read():\n'
                                 '    open(target[0], "a").write("half written\\n")\n'
                                 '    print("error: Failed to parse pyproject.toml", file=sys.stderr)\n    sys.exit(2)')


def test_a_tool_that_fails_is_an_error_and_its_changes_are_dropped(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = Toy(tmp_path, runner, ["docstring"], monkeypatch)
    toy.rows["docstring"]["tools"] = {"ruff": fake(tmp_path, "fake_ruff", FORMAT_FAILS)}
    toy.write_tasks(["docstring"])
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"post_edit_tools": ["ruff_fix", "ruff_format"]}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
    assert toy.attempt(1, [DOC_TOOLS], "--k", "1") == 0
    draw = toy.draw("docstring", 1, 0)
    fix, fmt = draw["post_edit_tools"]
    assert fix["status"] == "ran" and fix["changed"] and fix["runs"][0]["rc"] == 0
    assert (fmt["status"], fmt["rc"], fmt["changed"]) == ("error", 2, False)
    assert fmt["runs"][0]["rc"] == 2 and "Failed to parse" in fmt["runs"][0]["tail"]
    assert "half written" not in draw["diff"] and "import os" not in draw["diff"]  # the fixer kept, the formatter dropped
    line = jl.tools_line(draw["post_edit_tools"], raw_ok=jl.raw_passed(draw))
    assert "`ruff_format` (error: exit 2; its changes were dropped)" in line
    block = jl.tools_block([draw], [])
    assert block["by_tool"]["ruff_format"]["errors"] == 1 and block["by_tool"]["ruff_format"]["ran"] == 0


def test_a_tool_that_fails_on_the_base_is_an_error_not_a_file_that_is_not_clean(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = Toy(tmp_path, runner, ["docstring"], monkeypatch)
    always = FAKE_RUFF.replace('cmd, rest = args[0], args[1:]',
                               'cmd, rest = args[0], args[1:]\nif cmd == "format":\n    sys.exit(2)')
    toy.rows["docstring"]["tools"] = {"ruff": fake(tmp_path, "fake_ruff", always)}
    toy.write_tasks(["docstring"])
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"post_edit_tools": ["ruff_format"]}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
    assert toy.attempt(1, [DOC_TOOLS], "--k", "1") == 0
    rec = toy.draw("docstring", 1, 0)["post_edit_tools"][0]
    assert (rec["status"], rec["rc"]) == ("error", 2) and rec["runs"] == [{"files": ["calc.py"], "rc": 2, "seconds": 0.0,
                                                                           "base": True}]
    assert rec["skipped"] == {"calc.py": "the tool did not end normally on the base version of the file (rc=2)"}


CARGO_B_FAILS = """#!{python}
import os, re, sys
args = sys.argv[1:]
if args[:2] == ["fmt", "--version"]:
    sys.exit(0)
crate = os.path.dirname(args[args.index("--manifest-path") + 1])
for root, _, names in os.walk(crate):
    for name in names:
        if name.endswith(".rs"):
            path = os.path.join(root, name)
            text = open(path).read()
            open(path, "w").write(re.sub(r"\\)->(\\w)", r") -> \\1", text))
sys.exit(1 if crate.endswith("b") and "fn c" in open(os.path.join(crate, "src", "lib.rs")).read() else 0)
"""


def test_every_crate_keeps_its_own_result(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = Toy(tmp_path, runner, ["readme"], monkeypatch)
    sha = commit_files(toy, {"a/Cargo.toml": "[package]\nname = \"a\"\n", "a/src/lib.rs": "pub fn a() -> i32 {\n    1\n}\n",
                             "b/Cargo.toml": "[package]\nname = \"b\"\n", "b/src/lib.rs": "pub fn b() -> i32 {\n    2\n}\n"})
    row = {"id": "two", "loop": 1, "repo": "own/proj", "base_sha": sha, "category": "improvement",
           "specialisation": "rust", "allowed_files": ["a/src/lib.rs", "b/src/lib.rs"],
           "tools": {"cargo": fake(tmp_path, "fake_cargo", CARGO_B_FAILS)}, "guide": "Add c() to both crates.",
           "acceptance": {"cmd": ["{python}", "-c", "import sys; sys.exit(0 if 'fn c' in open('a/src/lib.rs').read() else 1)"]},
           "pr_title": "Add c", "pr_body": "Adds c."}
    toy.tasks_file.write_text(json.dumps(row) + "\n")
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"post_edit_tools": ["cargo_fmt"]}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
    answer = (ans("Add c", "Adds c().", "a/src/lib.rs", "pub fn a() -> i32 {", "pub fn c()->i32 {\n    3\n}\n\npub fn a() -> i32 {")
              + "\n" + ans("x", "y", "b/src/lib.rs", "pub fn b() -> i32 {", "pub fn c()->i32 {\n    3\n}\n\npub fn b() -> i32 {")
              .split("\n", 2)[2])
    assert toy.attempt(1, [answer], "--k", "1") == 0
    rec = toy.draw("two", 1, 0)["post_edit_tools"][0]
    assert [(r["files"], r["rc"]) for r in rec["runs"]] == [(["a/src/lib.rs"], 0), (["b/src/lib.rs"], 1)]
    assert rec["status"] == "error" and rec["rc"] == 1 and rec["changed_files"] == ["a/src/lib.rs"]
    diff = toy.draw("two", 1, 0)["diff"]
    assert "+pub fn c() -> i32 {" in diff and "+pub fn c()->i32 {" in diff  # crate a formatted, crate b as written
    assert "(error: exit 0, 1; its changes were dropped)" in jl.tools_line([rec], raw_ok=True)


# ------------------------------------------------------------------ 3. strict parsing of markdown FILE lines

STRICT_CASES = {
    "heading": f"TITLE: t\nRATIONALE: r\n### FILE: a.py\n{S}\nx\n{D}\ny\n{E}\n",
    "bold": f"TITLE: t\nRATIONALE: r\n**FILE:** a.py\n{S}\nx\n{D}\ny\n{E}\n",
    "numbered": f"TITLE: t\nRATIONALE: r\n1. FILE: a.py\n{S}\nx\n{D}\ny\n{E}\n",
    "bullet": f"TITLE: t\nRATIONALE: r\n- FILE: `a.py`\n{S}\nx\n{D}\ny\n{E}\n",
    "two_files_second_heading": f"TITLE: t\nRATIONALE: r\nFILE: a.py\n{S}\nx\n{D}\ny\n{E}\n\n### FILE: b.py\n{S}\nu\n{D}\nv\n{E}\n",
    "rationale_mentions_FILE": f"TITLE: t\nRATIONALE: I edit the FILE: a.py below\nFILE: a.py\n{S}\nx\n{D}\ny\n{E}\n",
    "crlf": f"TITLE: t\r\nRATIONALE: r\r\nFILE: a.py\r\n{S}\r\nx\r\n{D}\r\ny\r\n{E}\r\n",
}


@pytest.mark.parametrize("name", sorted(STRICT_CASES))
def test_strict_parsing_reads_markdown_file_lines(name):
    p = ow.parse_proposal(STRICT_CASES[name], strict=True)
    paths = [e.path for e in p.edits]
    assert paths == (["a.py", "b.py"] if name.startswith("two") else ["a.py"]) and p.attached == 0
    assert all("\r" not in e.search + e.replace for e in p.edits)
    try:
        loose = ow.parse_proposal(STRICT_CASES[name])
    except ow.PolicyViolation:
        return  # the default parser reads nothing here (CRLF): strict is the more lenient one
    assert len(loose.edits) == len(p.edits)  # strict never refuses what the default parser reads


def test_a_fence_that_names_another_file_is_not_clean():
    other = f"TITLE: t\nRATIONALE: r\nFILE: a.py\n{S}\nx\n{D}\ny\n{E}\n\n```python b.py\n{S}\nu\n{D}\nv\n{E}\n```\n"
    with pytest.raises(ow.PolicyViolation, match="edit block 2: text stands between"):
        ow.parse_proposal(other, strict=True)
    same = other.replace("```python b.py", "```python a.py")
    assert ow.parse_proposal(same, strict=True).attached == 1
    plain = other.replace("```python b.py", "```python")
    assert ow.parse_proposal(plain, strict=True).attached == 1
    named = f"TITLE: t\nRATIONALE: r\nFILE: a.py\n```python b.py\n{S}\nx\n{D}\ny\n{E}\n```\n"
    assert [e.path for e in ow.parse_proposal(named, strict=True).edits] == ["a.py"]  # its own FILE line decides
    assert ow.file_line_path("no file here") is None and ow.file_line_path("FILE:") is None
    assert ow.file_line_path("**FILE:** `src/__init__.py`") == "src/__init__.py"


def test_strict_reads_a_divider_line_whole():
    """Loop 1, LM-M10 a1-c0: the default parser took the end of a 25-character '=====' underline of a docstring for
    the divider; strict parsing takes only a line that is the divider."""
    text = (f"TITLE: t\nRATIONALE: r\nFILE: a.py\n{S}\n\"\"\"\nTitle\n=========================\n\"\"\"\n{D}\n"
            f"\"\"\"\nTitle\n=========================\nMore.\n\"\"\"\n{E}\n")
    loose, strict = ow.parse_proposal(text).edits[0], ow.parse_proposal(text, strict=True).edits[0]
    assert strict.search == '"""\nTitle\n=========================\n"""' and loose.search != strict.search


# ------------------------------------------------------------------ 4. exit 3, not 75, after progress

def test_a_later_pass_that_cannot_start_is_an_early_stop(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = repair_toy(tmp_path, runner, monkeypatch, ["readme"])
    real = toy.runner.stop_reason
    d = toy.run_dir / "draws" / "readme"

    def stop(hard_stop, margin):
        if margin > 0 and (d / "a1-c0.json").exists():
            return "hard stop is too near for a draw"
        return real(hard_stop, margin)

    monkeypatch.setattr(toy.runner, "stop_reason", stop)
    responses = {"attempt 2 of at most": README_GOOD, "Task readme": README_MISS}
    assert toy.attempt(1, responses) == jl.EXIT_PARTIAL
    decisions = json.loads((toy.run_dir / "repairs" / "readme.json").read_text())["decisions"]
    assert [(r["round"], r["due"]) for r in decisions] == [(0, True)]
    # the supervisor reads exit 3 with progress as a partial step and plans the repair step again, with no back-off
    state = {"steps": {}, "retry": {}, "needs_human": None}
    sup.apply_result(state, sup.Config(), "repair-1-main", sup.classify(jl.EXIT_PARTIAL, False, ""), rc=3,
                     now=fk.T0, progressed=True)
    assert state["needs_human"] is None and state["retry"] == {} and state["steps"]["repair-1-main"]["partials"] == 1
    p = sup.plan(sup.RunView(toy.run_dir), sup.Config(), adopted_at=fk.T0, acks={}, now=fk.T0)
    assert [s.key for s in p.steps] == ["repair-1-main"]
    monkeypatch.setattr(toy.runner, "stop_reason", real)
    assert toy.attempt(1, responses) == 0
    assert json.loads((toy.run_dir / "selection" / "a1" / "readme.json").read_text())["repair_round"] == 1


def test_resume_after_one_of_two_repair_draws_keeps_seeds_apart(tmp_path, runner, monkeypatch):  # noqa: F811
    sw = {"self_repair": {"max_mechanical": 3, "max_total": 5, "draws": 2}, "draws_by_category": {"maintenance": 1}}
    toy = repair_toy(tmp_path, runner, monkeypatch, ["readme"], sw)
    real = toy.runner.stop_reason
    d = toy.run_dir / "draws" / "readme"

    def stop(hard_stop, margin):
        if (d / "a1r1-c0.json").exists() and not (d / "a1r1-c1.json").exists():
            return "hard stop reached"
        return real(hard_stop, margin)

    monkeypatch.setattr(toy.runner, "stop_reason", stop)
    resp = {"attempt 2 of at most": MISS2, "attempt 3 of at most": README_GOOD, "Task readme": README_MISS}
    assert toy.attempt(1, resp) == jl.EXIT_PARTIAL
    monkeypatch.setattr(toy.runner, "stop_reason", real)
    assert toy.attempt(1, resp) == 0
    draws = [json.loads(p.read_text()) for p in sorted(d.glob("*.json"))]
    assert len({x["seed"] for x in draws}) == len(draws)
    assert {(x["repair_round"], x["candidate"]) for x in draws} >= {(1, 0), (1, 1)}


# ------------------------------------------------------------------ 9. dry-run seeds and judge keys across rounds

def test_dry_run_seeds_and_judge_scores_of_a_repair_round(tmp_path, runner, monkeypatch, capsys):  # noqa: F811
    toy = repair_toy(tmp_path, runner, monkeypatch, ["readme"])
    real = toy.runner.stop_reason
    d = toy.run_dir / "draws" / "readme"
    monkeypatch.setattr(toy.runner, "stop_reason",
                        lambda hs, m: "too near" if m > 0 and (d / "a1-c0.json").exists() else real(hs, m))
    assert toy.attempt(1, {"Task readme": README_MISS}) == jl.EXIT_PARTIAL
    monkeypatch.setattr(toy.runner, "stop_reason", real)
    capsys.readouterr()
    assert toy.cli("attempt", "--attempt", "1", "--hard-stop", _future(), "--dry-run", *PY) == 0
    assert f"draws [0] [({jl.SEED_BASE + 100}, 0.2)]" in capsys.readouterr().out  # attempt 2: the seed of attempt 2
    scores = tmp_path / "judge.jsonl"
    scores.write_text(json.dumps({"task_id": "readme", "attempt": 1, "candidate": 0, "score": 0.1}) + "\n"
                      + json.dumps({"task_id": "readme", "attempt": 2, "candidate": 0, "score": 0.9}) + "\n")
    assert toy.attempt(1, {"attempt 2 of at most": README_GOOD}, "--judge-scores", str(scores)) == 0
    assert json.loads((d / "a1r1-c0.json").read_text())["judge_score"] == 0.9  # its own row, not attempt 1's


# ------------------------------------------------------------------ 6. the frontier's PR body names the tools

def test_a_frontier_pr_body_states_the_tools():
    task = jl.parse_task(fk.task("m1"))
    tools = [{"tool": "ruff_fix", "status": "ran", "changed": True}]
    body = jl.pr_body(task, producer="frontier", model="m", model_digest="d", k=3, candidate=None, junior_title="",
                      junior_rationale="", stats=ow.DiffStats(["README.md"], 1, 1), commands=[], tools=tools,
                      raw_ok=True, tools_author="frontier")
    assert "Deterministic tools after the frontier's edit" in body and "the frontier's own edit, without them, also" in body
    assert SUB_GOOD and OK  # imported for the shared fixtures

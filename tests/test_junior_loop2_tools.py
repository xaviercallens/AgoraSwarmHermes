"""Loop 2, stage 5: deterministic tools after the junior's edit (switch ``post_edit_tools``; owner, 25 Dec 2026).

The tools run on the changed files only, in a throw-away copy with no network, on a file whose base version is
clean for them (a new file always), and the draw keeps both measures: the model's own edit (``raw``) and the
tool-fixed edit (success counts on it).  Fake ``ruff`` and ``cargo`` executables stand in for the real ones."""

from __future__ import annotations

import json
import sys

import pytest

import junior_loop_fakes as fk
from agora_control import junior_loop as jl
from agora_control import ow_autonomy as ow
from test_junior_pr_loop_runner import OK, PY, Toy, _git, ans, runner  # noqa: F401 - fixture

FAKE_RUFF = """#!{python}
import re, sys
args = [a for a in sys.argv[1:] if a != "--no-cache"]
if args[:1] == ["--version"]:
    print("ruff 0.0 (fake)")
    sys.exit(0)
cmd, rest = args[0], args[1:]
fix = "--fix" in rest
files = [a for a in rest if a.endswith(".py")]
bad = 0
for path in files:
    text = open(path).read()
    if cmd == "format":
        text = re.sub(r"\\((\\w+),(\\w+)\\)", r"(\\1, \\2)", text)
    else:
        for name in re.findall(r"^import (\\w+)$", text, re.M):
            if name + "." not in text:
                if fix:
                    text = re.sub(r"^import " + name + r"\\n", "", text, flags=re.M)
                else:
                    print(path + ":1:1: F401 `" + name + "` imported but unused")
                    bad += 1
        if re.search(r"^\\s+unused_var = ", text, re.M):
            print(path + ":1:1: F841 local variable `unused_var` is assigned to but never used")
            bad += 1
    open(path, "w").write(text)
sys.exit(1 if bad and cmd == "check" else 0)
"""
FAKE_CARGO = """#!{python}
import os, re, sys
args = sys.argv[1:]
if args[:2] == ["fmt", "--version"]:
    print("rustfmt 0.0 (fake)")
    sys.exit(0)
crate = os.path.dirname(args[args.index("--manifest-path") + 1])
for root, _, names in os.walk(crate):
    for name in names:
        if name.endswith(".rs"):
            path = os.path.join(root, name)
            text = open(path).read()
            open(path, "w").write(re.sub(r"\\)->(\\w)", r") -> \\1", text))
"""


def fake(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(body.format(python=sys.executable))
    path.chmod(0o755)
    return str(path)


def commit_files(toy, files):
    src = toy.tmp / "src"
    for rel, text in files.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text)
    _git(src, "add", "-A")
    _git(src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "more")
    _git(src, "push", "-q", str(toy.bare), "main")
    return _git(src, "rev-parse", "HEAD").strip()


# ------------------------------------------------------------------ the pure part

def test_tool_switch_and_commands():
    s = jl.parse_switches({"post_edit_tools": ["cargo_fmt", "ruff_fix"]})
    assert s.post_edit_tools == ("ruff_fix", "cargo_fmt")  # always run in the fixed order
    assert jl.switches_dict(s)["post_edit_tools"] == ["ruff_fix", "cargo_fmt"] and jl.parse_switches(jl.switches_dict(s)) == s
    for bad in (["black"], ["ruff_fix", "ruff_fix"], "ruff_fix"):
        with pytest.raises(jl.SwitchError, match="post_edit_tools"):
            jl.parse_switches({"post_edit_tools": bad})
    task = jl.parse_task(fk.task("t1", tools={"python": "/opt/py/bin/python"}))
    assert jl.tool_files("ruff_fix", ["a.py", "b.rs", "c.pyi", "README.md"]) == ["a.py", "c.pyi"]
    assert jl.tool_files("cargo_fmt", ["a.py", "b.rs"]) == ["b.rs"]
    assert jl.tool_argv("ruff_fix", task, ["a.py"], "/default/python") == [
        "/opt/py/bin/python", "-m", "ruff", "check", "--no-cache", "--fix", "--select", "F401,F841,I001", "a.py"]
    assert "--unsafe-fixes" not in jl.tool_argv("ruff_fix", task, ["a.py"], "/p")
    plain = jl.parse_task(fk.task("t2"))
    assert jl.tool_argv("ruff_format", plain, ["a.py"], "/default/python") == [
        "/default/python", "-m", "ruff", "format", "--no-cache", "a.py"]
    own = jl.parse_task(fk.task("t3", tools={"ruff": "/opt/ruff", "cargo": "/opt/cargo"}))
    assert jl.ruff_argv(own, "/p") == ["/opt/ruff"]
    assert jl.tool_argv("cargo_fmt", own, ["c/src/lib.rs"], "/p", manifest="c/Cargo.toml") == [
        "/opt/cargo", "fmt", "--manifest-path", "c/Cargo.toml"]
    assert jl.tool_probe_argv("cargo_fmt", plain, "/p") is None and jl.tool_probe_argv("cargo_fmt", own, "/p")[1] == "fmt"
    assert jl.tool_probe_argv("ruff_fix", plain, "/p") == ["/p", "-m", "ruff", "--version"]
    with pytest.raises(ValueError, match="unknown tool"):
        jl.tool_argv("black", plain, [], "/p")
    have = {"c/Cargo.toml", "Cargo.toml"}
    assert jl.nearest_manifest("c/src/deep/x.rs", have.__contains__) == "c/Cargo.toml"
    assert jl.nearest_manifest("d/src/x.rs", have.__contains__) == "Cargo.toml"
    assert jl.nearest_manifest("d/src/x.rs", set().__contains__) is None


def test_both_measures_and_the_report_block():
    plain = {"passed": True}
    same = {"passed": True, "post_edit_tools": [], "raw": {"same_as_fixed": True}}
    fixed = {"passed": True, "post_edit_tools": [{"tool": "ruff_fix", "status": "ran", "changed": True}],
             "raw": {"same_as_fixed": False, "passed": False}}
    worse = {"passed": False, "post_edit_tools": [{"tool": "ruff_format", "status": "not_available"},
                                                  {"tool": "ruff_fix", "status": "ran", "skipped": {"a.py": "x"}}],
             "raw": {"same_as_fixed": False, "passed": False}}
    assert [jl.raw_passed(d) for d in (plain, same, fixed, worse)] == [True, True, False, False]
    assert [jl.tools_changed(d) for d in (plain, same, fixed, worse)] == [False, False, True, True]
    rows = [{"outcome": "direct", "direct_raw_passed": False}, {"outcome": "direct", "direct_raw_passed": True},
            {"outcome": "direct"}, {"outcome": "failed"}]
    block = jl.tools_block([plain, same, fixed, worse], rows)
    assert block["draws"] == 3 and block["changed_by_tools"] == 2
    assert (block["passed_junior_alone"], block["passed_junior_plus_tools"]) == (1, 2)
    assert (block["direct_junior_alone"], block["direct_junior_plus_tools"]) == (1, 2)
    assert block["by_tool"]["ruff_fix"] == {"ran": 2, "changed": 1, "skipped_files": 1, "not_available": 0, "errors": 0}
    assert block["by_tool"]["ruff_format"]["not_available"] == 1 and block["unsafe_fixes"] is False
    line = jl.tools_line(fixed["post_edit_tools"] + [{"tool": "cargo_fmt", "status": "no_file"}], raw_ok=False)
    assert "`ruff_fix` (changed the diff), `cargo_fmt` (no file)" in line and "did not pass the gates" in line
    quiet = jl.tools_line([{"tool": "ruff_fix", "status": "no_file"}, {"tool": "cargo_fmt", "status": "no_file"}], raw_ok=True)
    assert "No tool changed the diff" in quiet and "includes their changes" not in quiet
    task = jl.parse_task(fk.task("m1"))
    body = jl.pr_body(task, producer="direct", model="m", model_digest="d", k=3, candidate=0, junior_title="t",
                      junior_rationale="r", stats=ow.DiffStats(["README.md"], 1, 1), commands=[],
                      tools=fixed["post_edit_tools"], raw_ok=False)
    assert "Deterministic tools after the model's edit" in body
    assert "Deterministic tools" not in jl.pr_body(task, producer="direct", model="m", model_digest="d", k=3,
                                                   candidate=0, junior_title="t", junior_rationale="r",
                                                   stats=ow.DiffStats(["README.md"], 1, 1), commands=[])
    rows = jl.training_rows(task, prompts={1: "p"}, draws=[{**fixed, "attempt": 1, "candidate": 0, "passed": False}],
                            selected={1: None}, reviews={})
    assert rows[0]["raw_passed"] is False and rows[0]["tools_changed"] is True


# ------------------------------------------------------------------ the runner

DOC_TOOLS = ans("Document add", "Adds a docstring to add().", "calc.py", "def add(a, b):",
                'import os\ndef add(a,b):\n    """Return the sum of a and b."""')
DOC_CLEAN = ans("Document add", "Adds a docstring to add().", "calc.py", "def add(a, b):",
                'def add(a, b):\n    """Return the sum of a and b."""')
DOC_F841 = ans("Document add", "Adds a docstring to add().", "calc.py", "def add(a, b):\n    return a + b",
               'def add(a, b):\n    """Return the sum of a and b."""\n    unused_var = 1\n    return a + b')


def tools_toy(tmp_path, runner, monkeypatch, tools=("ruff_fix", "ruff_format", "cargo_fmt"), names=("docstring",)):
    toy = Toy(tmp_path, runner, list(names), monkeypatch)
    ruff = fake(tmp_path, "fake_ruff", FAKE_RUFF)
    toy.rows["docstring"]["tools"] = {"ruff": ruff}
    toy.rows["docstring"]["checks"].append({"name": "ruff (unused imports)", "cmd": ["{ruff}", "check", "--select", "F401,F841", "calc.py"]})
    toy.write_tasks(list(names))
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"post_edit_tools": list(tools)}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
    return toy


def test_tools_fix_the_edit_and_both_measures_are_kept(tmp_path, runner, monkeypatch, capsys):  # noqa: F811
    toy = tools_toy(tmp_path, runner, monkeypatch)
    assert toy.attempt(1, [DOC_TOOLS, DOC_CLEAN, DOC_F841], "--k", "3") == 0
    fixed, clean, f841 = (toy.draw("docstring", 1, i) for i in range(3))
    # draw 0: the model's edit fails the style check; ruff removes the unused import and formats the signature
    assert fixed["passed"] and fixed["raw"]["same_as_fixed"] is False
    assert (fixed["raw"]["passed"], fixed["raw"]["failed_gate"]) == (False, "checks")
    assert "import os" in fixed["raw"]["diff"] and "import os" not in fixed["diff"] and "def add(a, b):" in fixed["diff"]
    by_tool = {r["tool"]: r for r in fixed["post_edit_tools"]}
    assert by_tool["ruff_fix"]["changed"] and by_tool["ruff_format"]["changed"] and by_tool["cargo_fmt"]["status"] == "no_file"
    assert by_tool["ruff_fix"]["files"] == ["calc.py"] and not by_tool["ruff_fix"]["skipped"]
    # draw 1: nothing to fix: one measure, the raw gates are reused
    assert clean["passed"] and clean["raw"] == {"same_as_fixed": True} and not clean["post_edit_tools"][0]["changed"]
    # draw 2: F841 is selected, but ruff marks its fix unsafe and it is not applied: the check still fails
    assert (f841["passed"], f841["failed_gate"]) == (False, "checks") and f841["raw"] == {"same_as_fixed": True}
    toy.review(1, [{"task_id": "docstring", "candidate": 0, **OK}])
    assert toy.cli("report") == 0
    report = json.loads((toy.run_dir / "report.json").read_text())
    block = report["post_edit_tools"]
    assert (block["draws"], block["changed_by_tools"]) == (3, 1)
    assert (block["passed_junior_alone"], block["passed_junior_plus_tools"]) == (1, 2)
    assert (block["direct_junior_alone"], block["direct_junior_plus_tools"]) == (0, 1)
    assert report["switches"]["post_edit_tools"] == ["ruff_fix", "ruff_format", "cargo_fmt"]
    row = next(r for r in report["tasks"] if r["task_id"] == "docstring")
    assert row["outcome"] == "direct" and row["direct_raw_passed"] is False
    # the PR is built from the tool-fixed diff and says which tools ran
    assert toy.cli("prs") == 0 and "[direct]" in capsys.readouterr().out
    # a tool-fixed candidate is rebuilt from its stored diff (the agreement control copies candidate trees)
    loop = runner.Loop(runner.build_parser().parse_args(
        ["report", "--run-dir", str(toy.run_dir), "--cache", str(toy.cache), "--remote-base", str(toy.base),
         "--allow-local-remote"]))
    task = loop.by_id["docstring"]
    loop.candidate_tree(task, fixed, tmp_path / "copy")
    assert '"""Return the sum of a and b."""' in (tmp_path / "copy" / "calc.py").read_text()
    assert "import os" not in (tmp_path / "copy" / "calc.py").read_text()


def test_without_the_switch_no_tool_runs(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = tools_toy(tmp_path, runner, monkeypatch, tools=())
    assert toy.attempt(1, [DOC_TOOLS], "--k", "1") == 0
    draw = toy.draw("docstring", 1, 0)
    assert (draw["passed"], draw["failed_gate"]) == (False, "checks")
    assert "post_edit_tools" not in draw and "raw" not in draw


def test_a_tool_skips_a_file_that_is_not_clean_at_the_base(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = Toy(tmp_path, runner, ["subdoc"], monkeypatch)
    sha = commit_files(toy, {"calc.py": "def add(a, b):\n    return max(a,b) and a + b\n\n\ndef sub(a, b):\n    return a - b\n"})
    toy.rows["subdoc"].update(base_sha=sha, tools={"ruff": fake(tmp_path, "fake_ruff", FAKE_RUFF)})
    toy.write_tasks(["subdoc"])
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"post_edit_tools": ["ruff_fix", "ruff_format"]}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
    answer = ans("Document sub", "Adds a docstring to sub().", "calc.py", "def sub(a, b):",
                 'import json\ndef sub(a, b):\n    """Return a minus b."""')
    assert toy.attempt(1, [answer], "--k", "1") == 0
    draw = toy.draw("subdoc", 1, 0)
    by_tool = {r["tool"]: r for r in draw["post_edit_tools"]}
    assert by_tool["ruff_fix"]["changed"]  # the base is clean for the fixer: it removes the unused import
    assert by_tool["ruff_format"]["status"] == "skipped" and "not clean" in by_tool["ruff_format"]["skipped"]["calc.py"]
    assert "max(a,b)" not in draw["diff"]  # the formatter never touched the junior's untouched line
    assert draw["passed"] and draw["raw"]["passed"] and draw["raw"]["same_as_fixed"] is False


def test_cargo_fmt_formats_the_changed_file_only_and_a_missing_tool_is_said(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = Toy(tmp_path, runner, ["readme"], monkeypatch)
    sha = commit_files(toy, {"crate/Cargo.toml": "[package]\nname = \"c\"\n",
                             "crate/src/lib.rs": "pub fn a() -> i32 {\n    1\n}\n",
                             "crate/src/other.rs": "pub fn b()->i32 {\n    2\n}\n",
                             "loose/x.rs": "pub fn z() {}\n"})
    row = {"id": "rs1", "loop": 1, "repo": "own/proj", "base_sha": sha, "category": "improvement",
           "specialisation": "rust", "allowed_files": ["crate/src/lib.rs", "loose/x.rs"],
           "tools": {"cargo": fake(tmp_path, "fake_cargo", FAKE_CARGO)},
           "guide": "Add a function c() that returns 3 to crate/src/lib.rs.",
           "acceptance": {"cmd": ["{python}", "-c", "import sys; sys.exit(0 if 'fn c' in open('crate/src/lib.rs').read() else 1)"]},
           "pr_title": "Add c", "pr_body": "Adds c."}
    toy.tasks_file.write_text(json.dumps(row) + "\n")
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"post_edit_tools": ["ruff_fix", "cargo_fmt"]}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
    answer = (ans("Add c", "Adds c().", "crate/src/lib.rs", "pub fn a() -> i32 {", "pub fn c()->i32 {\n    3\n}\n\npub fn a() -> i32 {")
              + "\n" + ans("x", "y", "loose/x.rs", "pub fn z() {}", "pub fn z()->u8 { 0 }").split("\n", 2)[2])
    assert toy.attempt(1, [answer], "--k", "1") == 0
    draw = toy.draw("rs1", 1, 0)
    cargo = next(r for r in draw["post_edit_tools"] if r["tool"] == "cargo_fmt")
    assert cargo["changed_files"] == ["crate/src/lib.rs"] and cargo["skipped"] == {"loose/x.rs": "no Cargo.toml above the file"}
    assert "+pub fn c() -> i32 {" in draw["diff"] and "other.rs" not in draw["diff"]  # other files are not copied back
    assert "+pub fn z()->u8 { 0 }" in draw["diff"]
    assert next(r for r in draw["post_edit_tools"] if r["tool"] == "ruff_fix")["status"] == "no_file"
    assert draw["passed"] and draw["raw"]["passed"]
    # without a cargo of its own, selfcheck refuses the task: a switched-on tool must exist, never a silent no-op
    row.pop("tools")
    toy.tasks_file.write_text(json.dumps(row) + "\n")
    assert toy.freeze("--switches", str(switches), "--refreeze") == 2  # a model call was made: frozen for good
    toy.run_dir = tmp_path / "run2"
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 2
    problems = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]["rs1"]["problems"]
    assert problems == ["post-edit tool cargo_fmt: the task names no cargo (tools.cargo, or a CARGO_ variable in env)"]


def test_cargo_fmt_never_copies_back_a_skipped_file_of_the_same_crate(tmp_path, runner, monkeypatch):  # noqa: F811
    """QC-I07 shape: the edit changes an unformatted src/lib.rs and adds tests/new.rs.  cargo fmt formats the whole
    crate in the copy; only the new file (which qualifies) is copied back, lib.rs stays as the junior wrote it."""
    toy = Toy(tmp_path, runner, ["readme"], monkeypatch)
    sha = commit_files(toy, {"crate/Cargo.toml": "[package]\nname = \"c\"\n",
                             "crate/src/lib.rs": "pub fn b()->i32 {\n    2\n}\n"})
    row = {"id": "rs2", "loop": 1, "repo": "own/proj", "base_sha": sha, "category": "improvement",
           "specialisation": "rust", "allowed_files": ["crate/src/lib.rs", "crate/tests/new.rs"],
           "tools": {"cargo": fake(tmp_path, "fake_cargo", FAKE_CARGO)},
           "guide": "Add a function c() that returns 3 to crate/src/lib.rs, and a test of it in crate/tests/new.rs.",
           "acceptance": {"cmd": ["{python}", "-c", "import sys; sys.exit(0 if 'fn c' in open('crate/src/lib.rs').read() else 1)"]},
           "pr_title": "Add c", "pr_body": "Adds c."}
    toy.tasks_file.write_text(json.dumps(row) + "\n")
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"post_edit_tools": ["cargo_fmt"]}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
    answer = (ans("Add c", "Adds c() and a test.", "crate/src/lib.rs", "pub fn b()->i32 {", "pub fn c()->i32 {\n    3\n}\n\npub fn b()->i32 {")
              + "\n" + ans("x", "y", "crate/tests/new.rs", "", "#[test]\nfn t()->u8 {\n    0\n}").split("\n", 2)[2])
    assert toy.attempt(1, [answer], "--k", "1") == 0
    draw = toy.draw("rs2", 1, 0)
    cargo = draw["post_edit_tools"][0]
    assert cargo["skipped"] == {"crate/src/lib.rs": "the base version of the file is not clean for this tool"}
    assert cargo["changed_files"] == ["crate/tests/new.rs"]
    assert "+fn t() -> u8 {" in draw["diff"]                      # the new file is formatted
    assert "+pub fn c()->i32 {" in draw["diff"] and "-pub fn b()" not in draw["diff"]  # lib.rs left as written


def test_the_anchor_block_reports_junior_alone(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = tools_toy(tmp_path, runner, monkeypatch, names=("guide",))
    assert toy.attempt(1, [ans("Fix a typo", "Writes 'the' for 'teh'.", "docs/guide.md", "Use teh tool.", "Use the tool.")],
                       "--k", "1") == 0
    toy.review(1, [{"task_id": "guide", "candidate": 0, **OK}])
    assert toy.cli("report") == 0
    anchor = json.loads((toy.run_dir / "report.json").read_text())["anchor"]
    assert anchor["direct"]["k"] == 1 and anchor["direct_junior_alone"]["k"] == 1


LOGGING_RUFF = FAKE_RUFF.replace('cmd, rest = args[0], args[1:]', """cmd, rest = args[0], args[1:]
import json as _json, os as _os
if cmd == "format":
    with open({log!r}, "a") as _fh:
        _fh.write(_json.dumps(sorted(n for n in _os.listdir(".") if n.endswith(".py"))) + chr(10))
    if _os.path.exists({fail!r}):
        sys.exit(3)""")


def test_the_base_check_runs_on_the_base_tree_and_a_failing_tool_is_an_error(tmp_path, runner, monkeypatch):  # noqa: F811
    log, fail = tmp_path / "format.log", tmp_path / "FAIL_FORMAT"
    toy = Toy(tmp_path, runner, ["docstring"], monkeypatch)
    ruff = tmp_path / "logging_ruff"
    ruff.write_text(LOGGING_RUFF.replace("{log!r}", repr(str(log))).replace("{fail!r}", repr(str(fail)))
                    .format(python=sys.executable))
    ruff.chmod(0o755)
    toy.rows["docstring"].update(tools={"ruff": str(ruff)}, allowed_files=["calc.py", "extra.py"])
    toy.write_tasks(["docstring"])
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"post_edit_tools": ["ruff_format"]}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
    answer = (DOC_CLEAN + "\n" + ans("x", "y", "extra.py", "", "JUNIOR_MARK = 1").split("\n", 2)[2])
    fail.write_text("x")  # the tool fails: an error on the base of calc.py (not 'not clean'), never remembered
    assert toy.attempt(1, [answer, answer], "--k", "2") == 0
    first, second = toy.draw("docstring", 1, 0), toy.draw("docstring", 1, 1)
    for draw in (first, second):
        rec = draw["post_edit_tools"][0]
        assert rec["skipped"] == {"calc.py": "the tool did not end normally on the base version of the file (rc=3)"}
        assert rec["status"] == "error" and rec["rc"] == 3 and rec["files"] == ["calc.py", "extra.py"]
    runs = [json.loads(x) for x in log.read_text().splitlines()]
    base_checks = [r for r in runs if "extra.py" not in r]
    assert len(base_checks) == 2  # one per draw: a failing check is never memoised; extra.py is not in the base tree
    assert all("extra.py" in r for r in runs if r not in base_checks)

"""Loop 2, stage 4: the three harness defects found in loop 1 (switches ``strict_blocks``, ``lint_new_files``,
``doc_check``).

A1: an edit block without its own ``FILE:`` line was dropped silently; in strict mode it is attached to the previous
``FILE:`` line when nothing but blank lines or fences stands between, or the draw is refused with the reason.
A2: a crate-wide clippy allow-list hid findings in new files; a second pass lints the created files without it.
A3: a guide asked for a doc comment that the acceptance check did not test; selfcheck says so."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import junior_loop_fakes as fk
from agora_control import junior_loop as jl
from agora_control import ow_autonomy as ow
from test_junior_pr_loop_runner import PY, Toy, _git, ans, runner  # noqa: F401 - fixture

TWO_BLOCKS = ("TITLE: Fix the README\nRATIONALE: Two fixes.\nFILE: README.md\n<<<<<<< SEARCH\n# Proj\n=======\n# Project\n"
              ">>>>>>> REPLACE\n\n<<<<<<< SEARCH\nHello teh world\n=======\nHello the world\n>>>>>>> REPLACE\n")


# ------------------------------------------------------------------ A1: the parser

def test_strict_parser_attaches_a_block_to_the_file_line_before_it():
    loose = ow.parse_proposal(TWO_BLOCKS)
    assert [e.search for e in loose.edits] == ["# Proj"] and ow.dropped_blocks(TWO_BLOCKS) == 1
    strict = ow.parse_proposal(TWO_BLOCKS, strict=True)
    assert [(e.path, e.search, e.replace) for e in strict.edits] == [
        ("README.md", "# Proj", "# Project"), ("README.md", "Hello teh world", "Hello the world")]
    assert strict.attached == 1 and strict.title == "Fix the README"
    fenced = TWO_BLOCKS.replace("REPLACE\n\n<<<", "REPLACE\n```\n\n```text\n<<<")
    assert ow.parse_proposal(fenced, strict=True).attached == 1


def test_strict_parser_refuses_what_it_cannot_attach():
    prose = TWO_BLOCKS.replace("REPLACE\n\n<<<", "REPLACE\nNow the test file:\n<<<")
    with pytest.raises(ow.PolicyViolation, match="edit block 2: text stands between"):
        ow.parse_proposal(prose, strict=True)
    no_file = "TITLE: t\nRATIONALE: r\n<<<<<<< SEARCH\na\n=======\nb\n>>>>>>> REPLACE\n"
    with pytest.raises(ow.PolicyViolation, match="edit block 1 has no FILE: line before it"):
        ow.parse_proposal(no_file, strict=True)
    with pytest.raises(ow.PolicyViolation, match="no FILE/SEARCH/REPLACE"):
        ow.parse_proposal(no_file)  # the default parser finds nothing at all
    cut = TWO_BLOCKS + "FILE: README.md\n<<<<<<< SEARCH\nmore\n======="
    with pytest.raises(ow.PolicyViolation, match="edit block 3 has no '=======' or no '>>>>>>> REPLACE'"):
        ow.parse_proposal(cut, strict=True)
    with pytest.raises(ow.PolicyViolation, match="ends inside the block"):
        ow.parse_proposal("TITLE: t\nFILE: a.py\n<<<<<<< SEARCH\nx\n", strict=True)
    # a block that is not closed before the next one starts (seen in loop 1): the default parser reads one edit that
    # runs over both blocks; the strict one refuses
    unclosed = ("TITLE: t\nFILE: a.py\n<<<<<<< SEARCH\nx\n=======\ny\nFILE: a.py\n<<<<<<< SEARCH\nz\n=======\nw\n"
                ">>>>>>> REPLACE\n")
    assert len(ow.parse_proposal(unclosed).edits) == 1 and ow.dropped_blocks(unclosed) == 1
    with pytest.raises(ow.PolicyViolation, match="edit block 1 has no '>>>>>>> REPLACE' line before the next block"):
        ow.parse_proposal(unclosed, strict=True)
    after_file = "TITLE: t\nFILE: a.py\nHere it is:\n<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE\n"
    with pytest.raises(ow.PolicyViolation, match="text stands between the FILE: line of a.py"):
        ow.parse_proposal(after_file, strict=True)


@pytest.mark.parametrize("answer", [
    ans("T", "R", "a.py", "x = 1", "x = 2"),
    ans("T", "R", "tests/new.py", "", "def test_x():\n    assert 1"),
    ans("T", "R", "a.py", "x = 1", "x = 2") + "\n" + ans("T2", "R2", "b.py", "y", "z").split("\n", 2)[2],
    "TITLE: t\nRATIONALE: r\nFILE: `a.py`\n```python\n<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE\n```\n",
])
def test_strict_and_default_parsers_agree_when_every_block_has_its_file_line(answer):
    loose, strict = ow.parse_proposal(answer), ow.parse_proposal(answer, strict=True)
    assert [(e.path, e.search, e.replace) for e in loose.edits] == [(e.path, e.search, e.replace) for e in strict.edits]
    assert strict.attached == 0 and ow.dropped_blocks(answer) == 0


def test_stage_4_switches():
    s = jl.parse_switches({"strict_blocks": True, "lint_new_files": True, "doc_check": "refuse"})
    assert (s.strict_blocks, s.lint_new_files, s.doc_check) == (True, True, "refuse")
    assert jl.LOOP1_SWITCHES.doc_check == "off" and jl.parse_switches(jl.switches_dict(s)) == s
    with pytest.raises(jl.SwitchError, match="doc_check"):
        jl.parse_switches({"doc_check": "maybe"})


# ------------------------------------------------------------------ A2: lint of the new files

CLIPPY = ["{cargo}", "clippy", "-q", "--manifest-path", "c/Cargo.toml", "--all-targets", "--", "-D", "warnings",
          "-A", "clippy::needless_range_loop", "--allow", "clippy::new_without_default", "-Aclippy::too_many_arguments"]


def test_second_pass_command_and_created_files():
    assert jl.lint_new_files_cmd(CLIPPY) == [
        "{cargo}", "clippy", "-q", "--manifest-path", "c/Cargo.toml", "--all-targets", "--message-format=json", "--",
        "-W", "clippy::needless_range_loop", "-W", "clippy::new_without_default", "-Wclippy::too_many_arguments",
        "--cap-lints", "warn"]
    assert jl.lint_new_files_cmd(["{cargo}", "clippy", "--", "-Dwarnings", "-A", "x"]) == [
        "{cargo}", "clippy", "--message-format=json", "--", "-W", "x", "--cap-lints", "warn"]
    assert jl.lint_new_files_cmd(["{cargo}", "clippy", "--", "-D", "warnings"]) is None  # no allow-list
    assert jl.lint_new_files_cmd(["{cargo}", "clippy", "-q"]) is None
    assert jl.lint_new_files_cmd(["{python}", "-m", "ruff", "check", "--ignore", "E501", "x.py"]) is None
    diff = ("diff --git a/src/lib.rs b/src/lib.rs\nindex 1..2 100644\n--- a/src/lib.rs\n+++ b/src/lib.rs\n@@ -1 +1 @@\n-a\n+b\n"
            "diff --git a/tests/new.rs b/tests/new.rs\nnew file mode 100644\n--- /dev/null\n+++ b/tests/new.rs\n@@ -0,0 +1 @@\n+x\n")
    assert jl.created_files(diff) == ["tests/new.rs"]


def diag(path, text, primary=True, reason="compiler-message", level="warning", code="clippy::needless_range_loop"):
    return json.dumps({"reason": reason, "message": {"rendered": text, "message": text, "level": level,
                                                      "code": None if code is None else {"code": code},
                                                      "spans": [{"file_name": path, "is_primary": primary}]}})


def test_only_diagnostics_in_created_files_count():
    out = "\n".join([diag("c/src/lib.rs", "warning: the loop variable `i` is only used to index"),
                     diag("c/tests/new_units.rs", "warning: the loop variable `j`"),
                     diag("tests/new_units.rs", "warning: secondary span only", primary=False),
                     diag("c/tests/new_units.rs", "build finished", reason="build-finished"),
                     "{not json", "Compiling c v0.1.0", json.dumps(["list"])])
    assert jl.new_file_diagnostics(out, ["c/tests/new_units.rs"]) == ["warning: the loop variable `j`"]
    assert jl.new_file_diagnostics(diag("tests/new_units.rs", "w"), ["c/tests/new_units.rs"]) == ["w"]  # crate-relative
    assert jl.new_file_diagnostics(out, ["other.rs"]) == []


# ------------------------------------------------------------------ A3: doc comments asked and not tested

def test_doc_check_gap_heuristic():
    asks = fk.task("d1", guide="calc.add has no docstring. Add a one-line docstring that says what it returns.")
    assert "asks for a doc comment" in jl.doc_check_gap(jl.parse_task(asks))
    tested = {**asks, "acceptance": {"cmd": ["{python}", "-c", "import calc; assert calc.add.__doc__"]}}
    assert jl.doc_check_gap(jl.parse_task(tested)) is None
    lean = fk.task("d2", guide="Give `foo` a doc comment.", acceptance={
        "cmd": ["grep", "-q", "x", "README.md"], "files": {"acc/check.py": "assert '/--' in open('Foo.lean').read()\n"}})
    assert jl.doc_check_gap(jl.parse_task(lean)) is None
    assert jl.doc_check_gap(jl.parse_task(fk.task("d3"))) is None  # the guide asks for no doc comment


# ------------------------------------------------------------------ the runner

def test_runner_strict_blocks_apply_both_blocks_where_loop_1_dropped_one(tmp_path, runner, monkeypatch):  # noqa: F811
    for strict, expect in ((False, (False, "acceptance")), (True, (True, None))):
        base = tmp_path / ("strict" if strict else "loose")
        base.mkdir()
        toy = Toy(base, runner, ["readme"], monkeypatch)
        switches = base / "switches.json"
        switches.write_text(json.dumps({"strict_blocks": strict}))
        assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
        assert toy.attempt(1, [TWO_BLOCKS], "--k", "1") == 0
        draw = toy.draw("readme", 1, 0)
        assert (draw["passed"], draw["failed_gate"]) == expect
        parse = draw["gates"][0]
        assert parse["gate"] == "parse" and (parse.get("attached_blocks") == 1) is strict
        assert ("attached_blocks" in parse) is strict


FAKE_CARGO = """#!{python}
import json, os, sys
argv = sys.argv[1:]
if "--message-format=json" not in argv:
    sys.exit(0)  # the allow-list of the check: everything allowed
for root, _, names in os.walk("."):
    for name in sorted(names):
        path = os.path.join(root, name)[2:]
        if path.endswith(".rs") and "for i in 0.." in open(path).read():
            msg = "warning: the loop variable `i` is only used to index `v` (" + path + ")"
            print(json.dumps({{"reason": "compiler-message", "message": {{"rendered": msg, "message": msg,
                  "level": "warning", "code": {{"code": "clippy::needless_range_loop"}},
                  "spans": [{{"file_name": path, "is_primary": True}}]}}}}))
print(json.dumps({{"reason": "build-finished", "success": True}}))
"""
NEW_TEST = "#[test]\nfn sums() {\n    let v = [1, 2, 3];\n    for i in 0..3 {\n        assert!(v[i] > 0);\n    }\n}"
NEW_TEST_OK = "#[test]\nfn sums() {\n    let v = [1, 2, 3];\n    for x in v {\n        assert!(x > 0);\n    }\n}"


def test_runner_lints_a_new_file_without_the_allow_list_of_the_base(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = Toy(tmp_path, runner, ["readme"], monkeypatch)
    src = tmp_path / "src"
    (src / "src").mkdir()
    (src / "src" / "lib.rs").write_text("pub fn total(v: &[u32]) -> u32 {\n    let mut s = 0;\n    for i in 0..v.len() {\n"
                                         "        s += v[i];\n    }\n    s\n}\n")
    _git(src, "add", "-A")
    _git(src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "rust")
    _git(src, "push", "-q", str(toy.bare), "main")
    sha = _git(src, "rev-parse", "HEAD").strip()
    cargo = tmp_path / "fake_cargo"
    cargo.write_text(FAKE_CARGO.format(python=sys.executable))
    cargo.chmod(0o755)
    row = {"id": "rs1", "loop": 1, "repo": "own/proj", "base_sha": sha, "category": "improvement",
           "specialisation": "rust", "allowed_files": ["tests/units.rs"], "tools": {"cargo": str(cargo)},
           "guide": "src/lib.rs has no integration test. Add tests/units.rs with one test.",
           "checks": [{"name": "clippy (known lints aside)", "cmd": ["{cargo}", "clippy", "-q", "--", "-D", "warnings",
                                                                    "-A", "clippy::needless_range_loop"]}],
           "acceptance": {"cmd": ["{python}", "-c", "import os, sys; sys.exit(0 if os.path.exists('tests/units.rs') else 1)"]},
           "pr_title": "Add an integration test", "pr_body": "Adds a test."}
    toy.tasks_file.write_text(json.dumps(row) + "\n")
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"lint_new_files": True}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0  # the base passes
    answers = [ans("Add a test", "Adds tests/units.rs.", "tests/units.rs", "", NEW_TEST),
               ans("Add a test", "Adds tests/units.rs.", "tests/units.rs", "", NEW_TEST_OK)]
    assert toy.attempt(1, answers, "--k", "2") == 0
    bad, good = toy.draw("rs1", 1, 0), toy.draw("rs1", 1, 1)
    assert (bad["passed"], bad["failed_gate"]) == (False, "checks")
    checks = next(g for g in bad["gates"] if g["gate"] == "checks")
    assert "on the new file(s) tests/units.rs: 1 finding(s)" in checks["detail"]
    assert "tests/units.rs" in checks["tail"] and "src/lib.rs" not in checks["tail"]  # the base file stays allowed
    assert [c["status"] for c in bad["commands"]] == ["passed", "failed"]
    assert good["passed"] and [c["status"] for c in good["commands"]] == ["passed", "passed", "passed"]


def test_selfcheck_warns_or_refuses_a_doc_comment_that_is_not_tested(tmp_path, runner, monkeypatch, capsys):  # noqa: F811
    toy = Toy(tmp_path, runner, ["docstring", "subdoc", "guide"], monkeypatch)
    toy.rows["guide"]["guide"] = "Fix the typo 'teh' in docs/guide.md, and give the page a doc comment."
    toy.write_tasks(["docstring", "subdoc", "guide"])
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"doc_check": "warn"}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
    results = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]
    assert "warnings" not in results["docstring"] and "warnings" not in results["subdoc"]  # __doc__ is tested
    assert "asks for a doc comment" in results["guide"]["warnings"][0]
    switches.write_text(json.dumps({"doc_check": "refuse"}))
    toy.rows["subdoc"]["acceptance"] = {"cmd": ["{python}", "-c", "import sys, calc; sys.exit(0 if 'b' in "
                                                                  "calc.sub.__code__.co_varnames and False else 1)"]}
    toy.write_tasks(["docstring", "subdoc", "guide"])
    assert toy.freeze("--switches", str(switches), "--refreeze") == 0
    capsys.readouterr()
    assert toy.cli("selfcheck", *PY) == 2 and "selfcheck failed for 1 task(s): ['subdoc']" in capsys.readouterr().err
    results = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]
    assert "asks for a doc comment" in results["subdoc"]["problems"][0]
    assert results["guide"]["ok"] and results["guide"]["warnings"]  # an anchor task is never refused


def test_loop_1_draw_texts_with_a_dropped_block_are_counted_read_only():
    """The count reported in the PR body comes from this function, run read-only on the stored draws."""
    texts = [TWO_BLOCKS, ans("T", "R", "a.py", "x", "y"), TWO_BLOCKS.replace("Hello teh world\n=======", "cut")]
    assert [ow.dropped_blocks(t) for t in texts] == [1, 0, 1]
    assert subprocess.run([sys.executable, "-c", "print(1)"], capture_output=True).returncode == 0


FAILING_JSON_CARGO = """#!{python}
import sys
sys.exit(101 if "--message-format=json" in sys.argv else 0)
"""


def test_a_second_pass_that_does_not_end_normally_fails_the_check(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = Toy(tmp_path, runner, ["readme"], monkeypatch)
    cargo = tmp_path / "failing_cargo"
    cargo.write_text(FAILING_JSON_CARGO.format(python=sys.executable))
    cargo.chmod(0o755)
    row = {"id": "rs1", "loop": 1, "repo": "own/proj", "base_sha": toy.sha, "category": "improvement",
           "specialisation": "rust", "allowed_files": ["tests/units.rs"], "tools": {"cargo": str(cargo)},
           "guide": "Add tests/units.rs with one test.",
           "checks": [{"name": "clippy", "cmd": ["{cargo}", "clippy", "-q", "--", "-D", "warnings", "-A", "clippy::x"]}],
           "acceptance": {"cmd": ["{python}", "-c", "import os, sys; sys.exit(0 if os.path.exists('tests/units.rs') else 1)"]},
           "pr_title": "Add a test", "pr_body": "Adds a test."}
    toy.tasks_file.write_text(json.dumps(row) + "\n")
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"lint_new_files": True}))
    assert toy.freeze("--switches", str(switches)) == 0 and toy.cli("selfcheck", *PY) == 0
    assert toy.attempt(1, [ans("Add a test", "Adds it.", "tests/units.rs", "", NEW_TEST_OK)], "--k", "1") == 0
    draw = toy.draw("rs1", 1, 0)
    checks = next(g for g in draw["gates"] if g["gate"] == "checks")
    assert (draw["passed"], draw["failed_gate"]) == (False, "checks")
    assert "did not end normally (it ended with rc=101 and no diagnostic)" in checks["detail"]


def test_the_second_pass_is_decided_on_its_diagnostics():
    """A crate that denies warnings (#![deny(warnings)]) turns the allowed lints of its base files into errors: a
    non-zero exit caused only by them is no failure of the new file.  The command caps the lint levels anyway."""
    created = ["tests/new.rs"]
    base_lint = diag("src/lib.rs", "error: the loop variable `i`", level="error")
    assert jl.second_pass_verdict(101, base_lint, created) == (False, [], "")
    assert jl.second_pass_verdict(0, base_lint, created) == (False, [], "")
    new_lint = diag("tests/new.rs", "warning: the loop variable `j`")
    assert jl.second_pass_verdict(0, new_lint, created)[:2] == (True, ["warning: the loop variable `j`"])
    new_error = diag("tests/new.rs", "error[E0425]: cannot find function", level="error", code="E0425")
    assert jl.second_pass_verdict(101, new_error, created)[0]
    note = diag("tests/new.rs", "note: here", level="note")
    assert jl.second_pass_verdict(0, note, created) == (False, [], "")
    assert jl.second_pass_verdict(None, "", created) == (True, [], "it timed out")
    assert jl.second_pass_verdict(101, "", created) == (True, [], "it ended with rc=101 and no diagnostic")
    base_error = diag("src/lib.rs", "error[E0308]: mismatched types", level="error", code="E0308")
    assert jl.second_pass_verdict(101, base_error, created) == (True, [], "it ended with rc=101 and a compile error")
    no_code = diag("src/lib.rs", "error: could not compile", level="error", code=None)
    assert jl.second_pass_verdict(101, no_code, created)[0]


DENY_LIB = ("#![deny(warnings)]\npub fn sum(v: &[i32]) -> i32 {\n    let mut s = 0;\n    for i in 0..v.len() {\n"
            "        s += v[i];\n    }\n    s\n}\n")


@pytest.mark.skipif(shutil.which("cargo", path=os.environ.get("PATH", "") + ":" + str(Path.home() / ".cargo" / "bin"))
                    is None, reason="no cargo on this machine")
def test_real_clippy_on_a_crate_that_denies_warnings(tmp_path):
    """The review's case (a2crate): with #![deny(warnings)] in lib.rs, the second pass without the cap ends with 101
    on lib.rs alone and never lints the new file; capped, it ends with 0 and a new file's finding is reported."""
    cargo = shutil.which("cargo", path=os.environ.get("PATH", "") + ":" + str(Path.home() / ".cargo" / "bin"))
    crate = tmp_path / "crate"
    (crate / "src").mkdir(parents=True)
    (crate / "tests").mkdir()
    (crate / "Cargo.toml").write_text('[package]\nname = "a2crate"\nversion = "0.1.0"\nedition = "2021"\n')
    (crate / "src" / "lib.rs").write_text(DENY_LIB)
    (crate / "tests" / "new_test.rs").write_text("#[test]\nfn adds() {\n    let v = [1, 2];\n    let mut n = 0;\n"
                                                 "    for i in 0..2 {\n        n += v[i];\n    }\n"
                                                 "    assert_eq!(a2crate::sum(&v), n);\n}\n")
    check = ["{cargo}", "clippy", "-q", "--all-targets", "--", "-D", "warnings", "-A", "clippy::needless_range_loop"]
    second = [cargo if c == "{cargo}" else c for c in jl.lint_new_files_cmd(check)]
    env = {**os.environ, "CARGO_TARGET_DIR": str(tmp_path / "target"), "CARGO_NET_OFFLINE": "true"}
    cp = subprocess.run(second, cwd=crate, env=env, capture_output=True, text=True, timeout=600)
    fails, hits, _ = jl.second_pass_verdict(cp.returncode, cp.stdout, ["tests/new_test.rs"])
    assert cp.returncode == 0 and fails and len(hits) == 1 and "tests/new_test.rs" in hits[0]
    (crate / "tests" / "new_test.rs").write_text("#[test]\nfn adds() {\n    assert_eq!(a2crate::sum(&[1, 2]), 3);\n}\n")
    cp = subprocess.run(second, cwd=crate, env=env, capture_output=True, text=True, timeout=600)
    assert jl.second_pass_verdict(cp.returncode, cp.stdout, ["tests/new_test.rs"]) == (False, [], "")

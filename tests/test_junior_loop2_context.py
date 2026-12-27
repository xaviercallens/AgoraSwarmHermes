"""Loop 2, stage 2: the skeleton of a new test file and one few-shot example (switches ``test_skeleton``, ``fewshot``).

The rules under test: the skeleton is made mechanically from an existing test file of the same folder; the example
comes from the same repository and category, never from the anchor or reserve set, never from the task itself, and
never carries a line of a hidden file of the task."""

from __future__ import annotations

import json

import pytest

import junior_loop_fakes as fk
from agora_control import junior_loop as jl
from test_junior_pr_loop_runner import PY, README_GOOD, SUB_GOOD, Toy, ans, runner  # noqa: F401 - fixture

PY_TEST = ("# Licence: MIT\n# Tests of calc\n\"\"\"Docstring.\"\"\"\nfrom __future__ import annotations\n\nimport os\n"
           "import pytest\nfrom calc import add, sub as minus\nfrom helpers import *\n\n\n"
           "@pytest.mark.parametrize('a', [1])\ndef test_add(a):\n    assert add(a, 1) == a + 1\n    assert minus(2, 1) == 1\n")
RS_TEST = ("// Integration tests of the decoder.\n//! More words.\nuse decoder::{decode, encode};\nuse std::fmt::Write;\n"
           "use helpers::*;\nuse decoder::Unused;\n\n#[test]\nfn round_trip() {\n    assert_eq!(decode(encode(3)), 3);\n}\n")


def make_tests_task(tid="t1", **over):
    row = fk.task(tid, category="tests", allowed_files=["tests/test_sub.py"],
                  mutation={"path": "calc.py", "search": "    return a - b", "replace": "    return a + b"})
    row.update(over)
    return jl.parse_task(row)


# ------------------------------------------------------------------ the skeleton

def test_test_files_target_and_source():
    assert jl.is_test_file("tests/test_x.py") and jl.is_test_file("pkg/x_test.py") and not jl.is_test_file("x.py")
    assert jl.is_test_file("crate/tests/units.rs") and not jl.is_test_file("crate/src/lib.rs")
    task = make_tests_task()
    assert jl.skeleton_target(task, {"tests/test_sub.py": None}) == "tests/test_sub.py"
    assert jl.skeleton_target(task, {"tests/test_sub.py": "x = 1\n"}) is None  # the file exists: it is shown instead
    assert jl.skeleton_target(jl.parse_task(fk.task("m1")), {"README.md": None}) is None  # not a tests task
    files = ["tests/test_zeta.py", "tests/test_calc.py", "tests/conftest.py", "tests/test_sub.py", "tests/data.rs",
             "other/test_a.py"]
    assert jl.skeleton_source("tests/test_sub.py", files) == "tests/test_calc.py"
    assert jl.skeleton_source("tests/test_sub.py", ["tests/conftest.py", "tests/test_sub.py"]) is None
    assert jl.skeleton_source("crate/tests/new.rs", ["crate/tests/b.rs", "crate/tests/a.rs"]) == "crate/tests/a.rs"


def test_python_skeleton_keeps_the_header_and_the_used_imports():
    sk = jl.make_test_skeleton("tests/test_sub.py", "tests/test_calc.py", PY_TEST)
    assert sk.startswith("# Licence: MIT\n# Tests of calc\n\n\n")
    assert "import pytest\nfrom calc import add, sub as minus\n" in sk
    assert "import os" not in sk and "__future__" not in sk and "helpers" not in sk  # unused, future, star import
    assert sk.rstrip().endswith("def test_sub():\n    ...  # call the code under test, then assert on the result")
    assert "assert add" not in sk  # no test body of the source file
    assert jl.make_test_skeleton("tests/check_sub.py", "tests/test_calc.py", "x = 1\n").startswith("def test_check_sub")
    assert jl.make_test_skeleton("tests/test_sub.py", "tests/test_calc.py", "def broken(:\n") is None
    assert jl.make_test_skeleton("tests/test_sub.py", "crate/tests/a.rs", RS_TEST) is None  # another language
    assert jl.make_test_skeleton("Foo/Test.lean", "Foo/Other.lean", "theorem x : 1 = 1 := rfl\n") is None


def test_rust_skeleton_keeps_the_header_and_the_used_uses():
    sk = jl.make_test_skeleton("crate/tests/sigmas_units.rs", "crate/tests/round.rs", RS_TEST)
    assert sk.startswith("// Integration tests of the decoder.\n//! More words.\n\n")
    assert "use decoder::{decode, encode};" in sk and "use helpers::*;" in sk
    assert "std::fmt::Write" not in sk and "Unused" not in sk
    assert "#[test]\nfn sigmas_units() {\n" in sk and "assert_eq" not in sk
    block = jl.skeleton_block("crate/tests/sigmas_units.rs", "crate/tests/round.rs", sk)
    assert block.startswith("A skeleton for the new test file crate/tests/sigmas_units.rs, made from crate/tests/round.rs")
    assert jl.longest_fence(block) < 20


# ------------------------------------------------------------------ the few-shot rows

def success(tid, *, repo="own/proj", category="tests", role="main", first="tests/test_calc.py", **over):
    row = {"task_id": tid, "repo": repo, "category": category, "role": role, "guide": f"Guide of {tid}.",
           "answer": ans(f"Title {tid}", "Why.", first, "", "def test_x():\n    assert True")}
    row.update(over)
    return row


def test_few_shot_rows_are_normalised_and_checked():
    row = jl.fewshot_row(success("old1"))
    assert row["first_file"] == "tests/test_calc.py" and list(row) == sorted(row)
    export = {"label_kind": "junior_success", "source": "junior", "task_id": "old2", "repo": "own/proj",
              "category": "tests", "role": "main", "cluster": "own/proj::tests/test_calc.py", "loop": 1,
              "prompt": "Repository: x\n\nWhat to do and why (from the senior reviewer):\n-----\nAdd a test.\n-----\n\nmore",
              "candidate_text": success("old2")["answer"], "diff": "ignored", "label": 1}
    row = jl.fewshot_row(export)
    assert row["guide"] == "Add a test." and row["cluster"] == "own/proj::tests/test_calc.py" and "diff" not in row
    assert jl.fewshot_row({**export, "label_kind": "junior_failure"}) is None
    assert jl.fewshot_row({**export, "source": "frontier"}) is None
    with pytest.raises(jl.TaskError, match="guide cannot be read"):
        jl.fewshot_row({**export, "prompt": "no guide here"})
    for bad, msg in ((["x"], "not a JSON object"), ({**success("a"), "extra": 1}, "unknown keys"),
                     ({k: v for k, v in success("a").items() if k != "role"}, "role must be a non-empty"),
                     ({**success("a"), "role": "elsewhere"}, "role must be one of"),
                     ({**success("a"), "category": "docs"}, "category must be one of"),
                     ({**success("a"), "answer": "I changed nothing."}, "not a SEARCH/REPLACE answer")):
        with pytest.raises(jl.TaskError, match=msg):
            jl.fewshot_row(bad)
    text = json.dumps(success("a")) + "\n\n" + json.dumps({**export, "label_kind": "junior_failure"}) + "\n"
    assert [r["task_id"] for r in jl.parse_fewshot_text(text)] == ["a"]
    with pytest.raises(jl.TaskError, match="not JSON"):
        jl.parse_fewshot_text("{oops\n")


def test_the_example_rule_and_its_exclusions():
    task = make_tests_task(cluster="own/proj::tests/test_sub.py")
    anchor = jl.parse_task(fk.task("an1", set="anchor", cluster="own/proj::anchor-cluster"))
    reserve = jl.parse_task(fk.task("rs1", set="reserve", cluster="own/proj::reserve-cluster"))
    excluded = jl.held_out([task, anchor, reserve])
    assert excluded["ids"] == {"an1", "rs1"} and len(excluded["hashes"]) == 2
    rows = [jl.fewshot_row(r) for r in (
        success("z9", first="tests/deep/test_other.py"),
        success("b2", first="tests/test_calc.py"),
        success("a1", first="tests/test_sub.py"),                     # same folder and file name: preferred
        success("c3", first="docs/x.md"),
        success("an1"), success("anchor-row", role="anchor"), success("reserve-row", role="reserve"),
        success("same-cluster", cluster="own/proj::reserve-cluster"),
        success("same-hash", content_sha256=reserve.content_sha256),
        success("t1"),                                                # the task itself
        success("own-hash", content_sha256=task.content_sha256),
        success("other-repo", repo="own/other"), success("other-cat", category="maintenance"),
        success("own-cluster", first="tests/test_sub.py", cluster="own/proj::tests/test_sub.py"),
        success("too-long", answer=ans("T", "R", "tests/test_sub.py", "", "x = 1\n" * 500)),
        success("leaks", answer=ans("T", "R", "tests/test_sub.py", "",
                                    "HIDDEN_ACCEPTANCE_LINE = 'only the runner and the frontier see this'")),
    )]
    assert jl.choose_fewshot(task, rows, excluded)["task_id"] == "a1"
    rest = [r for r in rows if r["task_id"] != "a1"]
    assert jl.choose_fewshot(task, rest, excluded)["task_id"] == "b2"  # same folder, then the smallest id
    assert jl.choose_fewshot(task, [r for r in rest if r["task_id"] != "b2"], excluded)["task_id"] == "z9"
    only_bad = [r for r in rows if r["task_id"] not in ("a1", "b2", "z9", "c3")]
    assert jl.choose_fewshot(task, only_bad, excluded) is None
    block = jl.fewshot_block(rows[2])
    assert "Its guide:\n-----\nGuide of a1.\n-----" in block and "<<<<<<< SEARCH" in block and "diff --git" not in block


def test_a_prompt_that_does_not_fit_drops_the_example_then_the_skeleton():
    task = make_tests_task()
    files = {"tests/test_sub.py": None, "calc.py": "def sub(a, b):\n    return a - b\n"}
    extras = jl.PromptExtras(heuristics=True, skeleton=jl.skeleton_block("tests/test_sub.py", "tests/test_calc.py",
                                                                          "def test_sub():\n    ...\n"),
                             skeleton_from="tests/test_calc.py", fewshot="An example. " + "x" * 3000, fewshot_task="old1")
    roomy = jl.build_prompt(task, files, extras=extras)
    assert roomy["extras"] == {"heuristics": True, "heuristics_tokens": 280, "skeleton_from": "tests/test_calc.py",
                               "fewshot_task": "old1", "dropped": []}
    assert "An example. xxx" in roomy["prompt"] and "A skeleton for the new test file" in roomy["prompt"]
    plain = jl.build_prompt(task, files, extras=jl.PromptExtras(heuristics=True))["estimated_tokens"]
    tight = jl.build_prompt(task, files, extras=extras, num_ctx=2048 + 344 + 1800 + plain + 120, num_predict=2048)
    assert tight["extras"]["dropped"] == ["fewshot"] and tight["extras"]["fewshot_task"] is None
    assert tight["extras"]["skeleton_from"] == "tests/test_calc.py" and tight["leaves_room_for_correction"]
    tighter = jl.build_prompt(task, files, extras=extras, num_ctx=2048 + 344 + 1800 + plain, num_predict=2048)
    assert tighter["extras"]["dropped"] == ["fewshot", "skeleton"] and "A skeleton" not in tighter["prompt"]
    # a correction prompt drops the extras before the previous answer
    corr = jl.Correction(previous_answer="TITLE: t\n" + "y" * 900, mechanical="m", feedback="f")
    no_shot = jl.build_prompt(task, files, corr, extras=jl.replace(extras, fewshot="", fewshot_task=""))
    second = jl.build_prompt(task, files, corr, extras=extras, num_ctx=2048 + 344 + no_shot["estimated_tokens"] + 5,
                             num_predict=2048)
    assert second["extras"]["dropped"] == ["fewshot"] and not second["dropped_previous_answer"] and second["fits"]
    third = jl.build_prompt(task, files, corr, extras=extras, num_ctx=2048 + 344 + plain + 100, num_predict=2048)
    assert third["extras"]["dropped"] == ["fewshot", "skeleton"] and third["dropped_previous_answer"]


# ------------------------------------------------------------------ the runner

def test_runner_adds_the_skeleton_and_the_example(tmp_path, runner, monkeypatch, capsys):  # noqa: F811
    toy = Toy(tmp_path, runner, ["readme", "subtest"], monkeypatch)
    switches = tmp_path / "switches.json"
    switches.write_text(json.dumps({"test_skeleton": True, "fewshot": True}))
    shots = tmp_path / "fewshot.jsonl"
    shots.write_text("".join(json.dumps(r) + "\n" for r in (
        success("old-test", first="tests/test_calc.py"),
        success("old-maint", category="maintenance", first="README.md",
                answer=ans("Fix a typo", "Why.", "README.md", "# Proj", "# Project")))))
    assert toy.freeze("--switches", str(switches)) == 2 and "go together" in capsys.readouterr().err
    plain = tmp_path / "plain.json"
    plain.write_text("{}")
    assert toy.freeze("--switches", str(plain), "--fewshot-file", str(shots)) == 2
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps({**success("x"), "role": "nowhere"}) + "\n")
    assert toy.freeze("--switches", str(switches), "--fewshot-file", str(bad)) == 2
    assert "role must be one of" in capsys.readouterr().err

    assert toy.freeze("--switches", str(switches), "--fewshot-file", str(shots)) == 0
    lock = json.loads((toy.run_dir / "tasks.lock.json").read_text())
    assert lock["fewshot"]["rows"] == 2 and (toy.run_dir / "fewshot.frozen.jsonl").exists()
    assert toy.freeze("--switches", str(switches), "--fewshot-file", str(shots)) == 0  # the same: a no-op
    assert toy.cli("selfcheck", *PY) == 0
    extras = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]["subtest"]["prompt_extras"]
    assert extras["skeleton_from"] == "tests/test_calc.py" and extras["fewshot_task"] == "old-test"
    assert extras["heuristics"] is False and extras["heuristics_tokens"] == 0

    assert toy.attempt(1, [README_GOOD, SUB_GOOD], "--k", "1") == 0
    prompt = (toy.run_dir / "prompts" / "subtest" / "a1.txt").read_text()
    assert "A skeleton for the new test file tests/test_sub.py, made from tests/test_calc.py" in prompt
    assert "from calc import add\n\n\ndef test_sub():" in prompt and "Guide of old-test." in prompt
    readme = (toy.run_dir / "prompts" / "readme" / "a1.txt").read_text()
    assert "A skeleton" not in readme and "Its answer:\n-----\nTITLE: Fix a typo" in readme
    assert toy.draw("subtest", 1, 0)["prompt_extras"]["fewshot_task"] == "old-test"

    assert toy.cli("report") == 0
    assert json.loads((toy.run_dir / "report.json").read_text())["fewshot"] == lock["fewshot"]
    (toy.run_dir / "fewshot.frozen.jsonl").write_text("")
    assert toy.cli("report") == 2 and "changed after the freeze" in capsys.readouterr().err

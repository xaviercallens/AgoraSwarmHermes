"""Loop 2 of the guided junior PR loop: the switches, and the harness of loop 1 kept as it was.

Goldens: the prompts, the system prompt and the ``run_config.json`` dictionary of toy tasks, as computed on
``main`` before the loop-2 work (commit d0834bcc).  With every switch off they must not move: loop 1 runs on a
frozen checkout, and a run frozen without switches must keep its behaviour on this harness too.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import junior_loop_fakes as fk
from agora_control import junior_loop as jl
from test_junior_pr_loop_runner import PY, README_GOOD, SUB_GOOD, Toy, _future, runner  # noqa: F401 - fixture

ROOT = Path(__file__).resolve().parents[1]
CALC = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"
FILES = {"README.md": "# Proj\nHello teh world\n", "calc.py": CALC, "tests/test_sub.py": None, "src/lib.rs": "pub fn f() {}\n"}
CORRECTION = jl.Correction(
    previous_answer="TITLE: x\nRATIONALE: y\nFILE: README.md\n<<<<<<< SEARCH\na\n=======\nb\n>>>>>>> REPLACE\n",
    mechanical="Gate 'apply' failed: SEARCH text not found", feedback="Copy the line exactly.")

# computed on main at d0834bcc with tests/junior_loop_fakes.py: [first prompt sha, tokens, correction sha, tokens]
GOLDEN_SYSTEM = "8739d5bd6e9364e42f77e2a0d36f3223acb706375fa4e521483874375ad1d582"
GOLDEN_PROMPTS = {
    "maint": ["553503d1e559da37b126cd166aed6b9de3e1f2583f841fe93dfa2b4d2732782e", 609,
              "9c673244eff3d8bab262fd0c194df5767a6a71c80aa460e81797d32fab1eac32", 877],
    "tests": ["16c7eedb21ef37e5ff5ebc3dfa4d56f32db0f1549ab21535699b7a660b084359", 690,
              "1909fa69951e528aa06e831be2e477f682850e94d94fa6b790879367c7140656", 958],
    "visible": ["43b3fe4ea78e525c893b7a7b52d9b1382b3832452aed3cd00460391b3f0a16f3", 652,
                "a26415ad48e58933f6297510c940ed14e67d70a7b03bde17e2179aeec18c97bd", 919],
    "rust": ["e5f37097af6f54c1b233373be967330ce64ef318f767ca7626686c4b3648d0f3", 606,
             "191a81c1905c59365d310a03cd862231670f76f1de06cdd6b4745abc71b325bb", 874],
}
GOLDEN_RUN_CONFIG_SHA = "f446582c53cb576174f0af9872ff165483ae9a186f920e4a5aeb7f247fe3d414"


def toy_tasks() -> dict[str, jl.Task]:
    return {
        "maint": jl.parse_task(fk.task("m1")),
        "tests": jl.parse_task(fk.task("t1", category="tests", allowed_files=["tests/test_sub.py"],
                                       context_files=[{"path": "calc.py", "lines": [5, 6]}],
                                       mutation={"path": "calc.py", "search": "    return a - b",
                                                 "replace": "    return a + b"})),
        "visible": jl.parse_task(fk.task("v1", acceptance={"cmd": ["grep", "-q", "x", "README.md"], "visible": True,
                                                           "files": {"acc/v.py": "print('v')\n"}})),
        "rust": jl.parse_task(fk.task("r1", specialisation="rust", allowed_files=["src/lib.rs"])),
    }


def files_for(task: jl.Task) -> dict[str, str | None]:
    return {c.path: FILES.get(c.path) for c in jl.prompt_paths(task)}


def run_config_args() -> SimpleNamespace:
    return SimpleNamespace(model="qwen3.5:9b", num_ctx=8192, num_predict=2048, temperatures="0.2,0.7,0.7",
                           seed_base=20261224, think="off", num_gpu=None)


# ------------------------------------------------------------------ goldens: loop 1 does not move

@pytest.mark.parametrize("name", sorted(GOLDEN_PROMPTS))
def test_prompts_without_switches_are_the_prompts_of_loop_1(name):
    task = toy_tasks()[name]
    files = files_for(task)
    for extras in (None, jl.prompt_extras(jl.LOOP1_SWITCHES)):
        first = jl.build_prompt(task, files, extras=extras)
        second = jl.build_prompt(task, files, CORRECTION, extras=extras)
        assert [first["prompt_sha256"], first["estimated_tokens"], second["prompt_sha256"],
                second["estimated_tokens"]] == GOLDEN_PROMPTS[name]
        assert "extras" not in first and "extras" not in second  # the result of loop 1, key for key


def test_system_prompt_and_run_config_of_loop_1_are_unchanged(runner):  # noqa: F811
    assert hashlib.sha256(jl.JUNIOR_SYSTEM_PROMPT.encode()).hexdigest() == GOLDEN_SYSTEM
    for loop in (SimpleNamespace(args=run_config_args()),
                 SimpleNamespace(args=run_config_args(), lock={"tasks_sha256": "x", "summary": {}})):
        cfg = runner.run_config(loop, "56671c2ab938", 3)
        assert "switches" not in cfg
        assert hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest() == GOLDEN_RUN_CONFIG_SHA
    on = runner.run_config(SimpleNamespace(args=run_config_args(), lock={"switches": {"prompt_heuristics": True}}),
                           "56671c2ab938", 3)
    assert on["switches"] == {"prompt_heuristics": True}
    assert {k: v for k, v in on.items() if k != "switches"} == runner.run_config(
        SimpleNamespace(args=run_config_args()), "56671c2ab938", 3)


# ------------------------------------------------------------------ the switches

def test_switches_parse_refuse_unknown_keys_and_bad_values():
    assert jl.parse_switches({}) == jl.LOOP1_SWITCHES
    assert jl.parse_switches({"prompt_heuristics": True}).prompt_heuristics is True
    with pytest.raises(jl.SwitchError, match="unknown switches"):
        jl.parse_switches({"prompt_heuristic": True})
    with pytest.raises(jl.SwitchError, match="true or false"):
        jl.parse_switches({"prompt_heuristics": "yes"})
    with pytest.raises(jl.SwitchError, match="JSON object"):
        jl.parse_switches(["prompt_heuristics"])
    full = jl.switches_dict(jl.parse_switches({"prompt_heuristics": True}))
    # every switch of loop 2 written out; a switch added after loop 2 (LATE_SWITCHES) only when it is on
    assert full["prompt_heuristics"] is True and set(full) == set(jl.Switches.__dataclass_fields__) - set(jl.LATE_SWITCHES)
    assert jl.switches_sha256(full) == jl.switches_sha256(dict(reversed(list(full.items()))))


def test_switches_of_a_lock_default_to_loop_1():
    assert jl.switches_from_lock(None) == jl.LOOP1_SWITCHES
    assert jl.switches_from_lock({"tasks_sha256": "x"}) == jl.LOOP1_SWITCHES
    assert jl.switches_from_lock({"switches": {"prompt_heuristics": True}}).prompt_heuristics
    with pytest.raises(jl.SwitchError):
        jl.switches_from_lock({"switches": {"nope": 1}})
    record = jl.freeze_record("a" * 64, {}, "fp", fk.T0)
    assert "switches" not in record and "switches_sha256" not in record
    record = jl.freeze_record("a" * 64, {}, "fp", fk.T0, switches={"prompt_heuristics": True})
    assert record["switches"] == {"prompt_heuristics": True} and len(record["switches_sha256"]) == 64


def test_the_switch_file_of_loop_2_is_valid():
    switches = jl.parse_switches(json.loads((ROOT / "docs" / "junior_pr_loops" / "loop2_switches.json").read_text()))
    assert switches.prompt_heuristics and switches.test_skeleton and switches.fewshot
    assert dict(switches.draws_by_category) == {"maintenance": 3, "tests": 5, "improvement": 5}
    assert switches.strict_blocks and switches.lint_new_files and switches.doc_check == "warn"
    assert switches.post_edit_tools == ("ruff_fix", "ruff_format", "cargo_fmt")
    assert switches.self_repair == jl.SelfRepair(max_mechanical=3, max_total=5, draws=1) and not switches.think_for


# ------------------------------------------------------------------ stage 1: prompt heuristics

def test_languages_of_a_task():
    tasks = toy_tasks()
    assert jl.task_languages(tasks["maint"]) == []  # README.md: no convention, the checklist only
    assert jl.task_languages(tasks["tests"]) == ["python"]
    assert jl.task_languages(tasks["rust"]) == ["rust"]
    lean = jl.parse_task(fk.task("l1", specialisation="lean", allowed_files=["Foo/Bar.lean", "tools/x.py"]))
    assert jl.task_languages(lean) == ["lean", "python"]
    spec_only = jl.parse_task(fk.task("r2", specialisation="rust", allowed_files=["README.md"]))
    assert jl.task_languages(spec_only) == ["rust"]


@pytest.mark.parametrize("name", sorted(GOLDEN_PROMPTS))
def test_heuristics_end_every_prompt_with_the_checklist(name):
    task = toy_tasks()[name]
    files = files_for(task)
    extras = jl.prompt_extras(jl.Switches(prompt_heuristics=True))
    assert extras == jl.PromptExtras(heuristics=True)
    for correction in (None, CORRECTION):
        plain = jl.build_prompt(task, files, correction)
        built = jl.build_prompt(task, files, correction, extras=extras)
        assert built["prompt"].startswith(plain["prompt"])  # added at the end, nothing else moves
        assert built["prompt"].endswith(jl.CHECKLIST)
        assert "one FILE: line before EACH SEARCH/REPLACE block" in built["prompt"]
        assert built["extras"]["heuristics"] and built["extras"]["heuristics_tokens"] > 0
        assert built["estimated_tokens"] - plain["estimated_tokens"] in range(
            built["extras"]["heuristics_tokens"] - 1, built["extras"]["heuristics_tokens"] + 2)
        assert built["prompt_sha256"] != plain["prompt_sha256"]
    rust = jl.build_prompt(toy_tasks()["rust"], files_for(toy_tasks()["rust"]), extras=extras)["prompt"]
    for lint in ("needless_range_loop", "useless_vec", "collapsible_else_if", "redundant_clone", "approx_constant"):
        assert lint in rust
    assert "100 characters" in rust and "Lean conventions" not in rust and "E741" not in rust


def test_lean_and_python_conventions():
    task = jl.parse_task(fk.task("l1", specialisation="lean", allowed_files=["Foo/Bar.lean"]))
    text = jl.heuristics_text(task)
    assert "doc comment" in text and "`example`" in text and "native_decide" in text and "Rust" not in text
    assert "E402" in jl.heuristics_text(toy_tasks()["tests"])


def test_heuristic_tokens_per_language_are_modest():
    """The static size of the added text, per language (recorded in IMPLEMENTATION_PLAN_LOOP2.md)."""
    sizes = {lang: jl.estimate_tokens("\n" + jl.LANGUAGE_CONVENTIONS[lang] + "\n" + jl.CHECKLIST)
             for lang in jl.LANGUAGE_CONVENTIONS}
    sizes["none"] = jl.estimate_tokens("\n" + jl.CHECKLIST)
    assert sizes == {"rust": 394, "lean": 287, "python": 280, "none": 173}


# ------------------------------------------------------------------ the runner: freeze, selfcheck, attempt

def test_runner_freezes_the_switches_and_puts_the_heuristics_in_the_prompts(tmp_path, runner, monkeypatch, capsys):  # noqa: F811
    toy = Toy(tmp_path, runner, ["readme", "subtest"], monkeypatch)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"prompt_heuristics": True, "typo": 1}))
    assert toy.freeze("--switches", str(bad)) == 2 and "unknown switches" in capsys.readouterr().err
    bad.write_text("{not json")
    assert toy.freeze("--switches", str(bad)) == 2
    assert toy.runner.main(["validate", "--tasks", str(toy.tasks_file), "--shape", "free", "--switches", str(bad)]) == 2
    good = tmp_path / "switches.json"
    good.write_text(json.dumps({"prompt_heuristics": True}))
    capsys.readouterr()
    assert toy.runner.main(["validate", "--tasks", str(toy.tasks_file), "--shape", "free", "--switches", str(good)]) == 0
    assert json.loads(capsys.readouterr().out)["switches"]["prompt_heuristics"] is True

    assert toy.freeze() == 0  # frozen without switches first (loop 1)
    assert "switches" not in json.loads((toy.run_dir / "tasks.lock.json").read_text())
    assert toy.freeze("--switches", str(good)) == 2 and "other switches" in capsys.readouterr().err
    assert toy.freeze("--switches", str(good), "--refreeze") == 0
    lock = json.loads((toy.run_dir / "tasks.lock.json").read_text())
    assert lock["switches"]["prompt_heuristics"] is True and lock["switches_sha256"] == jl.switches_sha256(lock["switches"])
    assert toy.freeze("--switches", str(good)) == 0  # the same file and switches: a no-op

    assert toy.cli("selfcheck", *PY) == 0
    record = json.loads((toy.run_dir / "selfcheck.json").read_text())
    assert record["results"]["readme"]["prompt_extras"]["heuristics_tokens"] == 173
    assert record["results"]["subtest"]["prompt_extras"]["heuristics_tokens"] == 280

    assert toy.attempt(1, [README_GOOD, SUB_GOOD], "--k", "1") == 0
    prompt = (toy.run_dir / "prompts" / "subtest" / "a1.txt").read_text()
    assert prompt.endswith(jl.CHECKLIST) and "Python conventions" in prompt
    draw = toy.draw("subtest", 1, 0)
    assert draw["prompt_extras"] == {"heuristics": True, "heuristics_tokens": 280, "skeleton_from": None,
                                     "fewshot_task": None, "dropped": []} and draw["passed"]
    cfg = json.loads((toy.run_dir / "run_config.json").read_text())
    assert cfg["switches"]["prompt_heuristics"] is True
    # after a model call the switches cannot change any more
    assert toy.freeze("--refreeze") == 2 and "cannot change any more" in capsys.readouterr().err


def test_runner_without_switches_writes_what_loop_1_wrote(tmp_path, runner, monkeypatch):  # noqa: F811
    toy = Toy(tmp_path, runner, ["readme"], monkeypatch)
    toy.setup()
    assert "prompt_extras" not in json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]["readme"]
    assert toy.attempt(1, [README_GOOD], "--k", "1") == 0
    assert "prompt_extras" not in toy.draw("readme", 1, 0)
    assert "switches" not in json.loads((toy.run_dir / "run_config.json").read_text())
    assert not (toy.run_dir / "prompts" / "readme" / "a1.txt").read_text().endswith(jl.CHECKLIST)


def test_a_lock_with_a_bad_switch_is_refused(tmp_path, runner, monkeypatch, capsys):  # noqa: F811
    toy = Toy(tmp_path, runner, ["readme"], monkeypatch)
    assert toy.freeze() == 0
    lock_path = toy.run_dir / "tasks.lock.json"
    lock = json.loads(lock_path.read_text())
    lock_path.write_text(json.dumps({**lock, "switches": {"made_up": True}}))
    assert toy.cli("selfcheck", *PY) == 2 and "unknown switches" in capsys.readouterr().err
    assert _future()  # the helper stays imported for the later stages

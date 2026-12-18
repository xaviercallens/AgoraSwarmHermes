"""Oracle safety and task-bank invariants (no GPU, Lean or Qiskit needed)."""

from __future__ import annotations

from agora_control.verified.oracles import BANNED_LEAN, check_lean, extract_code, python_is_allowed
from agora_control.verified.tasks import build_tasks


def test_task_families_never_cross_the_split() -> None:
    tasks = build_tasks()
    train = {t.family for t in tasks if t.split == "train"}
    test = {t.family for t in tasks if t.split == "test"}
    assert train and test and train.isdisjoint(test)
    assert len({t.task_id for t in tasks}) == len(tasks)


def test_dangerous_model_code_is_refused() -> None:
    for code in ("import os", "from subprocess import run", "open('x')", "().__class__", "eval('1')"):
        assert python_is_allowed(code), code
    assert python_is_allowed("import math\ndef solve(x): return math.floor(x)") is None


def test_lean_cheats_are_refused_before_compilation() -> None:
    for proof in ("sorry", "#eval 1", "run_cmd pure ()", "native_decide", "exact IO.println 1"):
        assert BANNED_LEAN.search(proof), proof
    assert check_lean("sorry", ": True", lean="/nonexistent")[0] is False


def test_extract_code_takes_the_last_block() -> None:
    assert extract_code("a\n```python\nx=1\n```\nb\n```python\nx=2\n```") == "x=2"

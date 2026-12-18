"""Dispatch a model answer to the oracle of its task."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from agora_control.verified.oracles import check_lean, check_python, check_sql, extract_code
from agora_control.verified.tasks import Task


@dataclass(frozen=True)
class Toolchain:
    python: str
    sdk_path: str
    lean: str
    aurelia_db: Path


def verify(task: Task, answer: str, tools: Toolchain) -> tuple[bool, str]:
    code = extract_code(answer)
    if task.kind == "python":
        return check_python(code, task.check["reference"], task.check["cases"], python=tools.python, sdk_path=tools.sdk_path)
    if task.kind == "lean":
        return check_lean(code, task.check["statement"], lean=tools.lean)
    return check_sql(code, task.check["reference"], tools.aurelia_db)


WRONG_ANSWERS = {"python": "def solve(*a):\n    return -12345", "lean": "sorry", "sql": "select 'wrong'"}


def selfcheck(tasks: list[Task], tools: Toolchain) -> list[tuple[str, str]]:
    """Return (task_id, problem) for every oracle that cannot be trusted."""
    if not tasks:
        return [("<bank>", "no tasks: nothing was checked")]
    bad: list[tuple[str, str]] = []
    for task in tasks:
        ok, why = verify(task, reference_answer(task), tools)
        if not ok:
            bad.append((task.task_id, f"reference refused: {why}"))
        if verify(task, WRONG_ANSWERS[task.kind], tools)[0]:
            bad.append((task.task_id, "wrong answer accepted"))
    return bad


def reference_answer(task: Task) -> str:
    """The known-good answer, used to prove that each oracle accepts what it should."""
    return str(task.check["reference"])

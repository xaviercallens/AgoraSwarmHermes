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


def reference_answer(task: Task) -> str:
    """The known-good answer, used to prove that each oracle accepts what it should."""
    return str(task.check["reference"])

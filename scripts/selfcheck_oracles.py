#!/usr/bin/env python3
"""Every oracle must accept its reference answer and refuse a wrong one, or no experiment runs."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from run_verified_selftrain import default_toolchain  # noqa: E402

from agora_control.verified.tasks import build_tasks  # noqa: E402
from agora_control.verified.verify import reference_answer, verify  # noqa: E402

WRONG = {"python": "def solve(*a):\n    return -12345", "lean": "sorry", "sql": "select 'wrong'"}

tools = default_toolchain()
bad = []
tasks = build_tasks()
for task in tasks:
    ok, why = verify(task, reference_answer(task), tools)
    if not ok:
        bad.append((task.task_id, "reference refused", why))
    if verify(task, WRONG[task.kind], tools)[0]:
        bad.append((task.task_id, "wrong answer accepted", ""))
for row in bad:
    print(*row)
print(f"tasks={len(tasks)} test={sum(t.split == 'test' for t in tasks)} failures={len(bad)}")
raise SystemExit(1 if bad or not tasks else 0)

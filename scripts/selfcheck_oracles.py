#!/usr/bin/env python3
"""Every oracle must accept its reference answer and refuse a wrong one, or no experiment runs."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from run_verified_selftrain import default_toolchain  # noqa: E402

from agora_control.verified.tasks import build_tasks  # noqa: E402
from agora_control.verified.verify import selfcheck  # noqa: E402

bank = sys.argv[1] if len(sys.argv) > 1 else "v2"
tasks = build_tasks(bank)
bad = selfcheck(tasks, default_toolchain())
for row in bad:
    print(*row)
print(f"tasks={len(tasks)} test={sum(t.split == 'test' for t in tasks)} failures={len(bad)}")
raise SystemExit(1 if bad else 0)

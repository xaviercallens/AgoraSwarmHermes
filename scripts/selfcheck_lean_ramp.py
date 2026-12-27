#!/usr/bin/env python3
"""Run real Lean 4 kernel self-check on every task in the opt-in LeanLib easy ramp (`lean_ramp`)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from agora_control.verified.tasks import build_tasks
from agora_control.verified.tasks_lean_ramp import rung_summary
from agora_control.verified.verify import Toolchain, selfcheck


def _resolve_lean_bin(override: str | None = None) -> str:
    if override:
        return override
    found = shutil.which("lean")
    if found:
        return found
    elan = Path.home() / ".elan" / "bin" / "lean"
    if elan.is_file():
        return str(elan)
    return "lean"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bank", default="lean_ramp", choices=("lean_ramp", "v2_lean_ramp"))
    ap.add_argument("--lean", default=None, help="Path to lean binary (auto-detected from PATH or ~/.elan/bin/lean)")
    ap.add_argument("--max-tasks", type=int, default=0, help="Optional cap for fast smoke tests (0 = all)")
    args = ap.parse_args(argv)

    lean_bin = _resolve_lean_bin(args.lean)
    if not Path(lean_bin).is_file() and shutil.which(lean_bin) is None:
        print(json.dumps({"status": "not_run", "reason": f"lean binary not found: {lean_bin}"}))
        return 2

    tasks = [t for t in build_tasks(args.bank) if t.kind == "lean"]
    if args.max_tasks > 0:
        tasks = tasks[: args.max_tasks]
    tools = Toolchain(
        python=sys.executable,
        sdk_path="",
        lean=lean_bin,
        aurelia_db=Path(os.environ.get("AURELIA_DB", "/nonexistent")),
    )
    broken = selfcheck(tasks, tools)
    out = {
        "status": "pass" if not broken else "fail",
        "bank": args.bank,
        "lean_bin": lean_bin,
        "lean_tasks_checked": len(tasks),
        "rungs": rung_summary(),
        "broken_count": len(broken),
        "broken_sample": broken[:5],
    }
    print(json.dumps(out, indent=2))
    return 0 if not broken else 1


if __name__ == "__main__":
    raise SystemExit(main())

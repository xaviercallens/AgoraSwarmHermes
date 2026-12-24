"""Structural, hygiene, and real Lean 4 kernel tests for the opt-in LeanLib easy ramp (`lean_ramp`)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agora_control.verified import oracles
from agora_control.verified.oracles import BANNED_LEAN
from agora_control.verified.tasks import build_tasks
from agora_control.verified.tasks_lean_ramp import LEAN_RAMP, rung_summary
from agora_control.verified.verify import Toolchain, selfcheck

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_lean_ramp_disjoint_from_v1_v2_and_balanced_across_rungs() -> None:
    v1 = build_tasks("v1")
    v2 = build_tasks("v2")
    ramp = build_tasks("lean_ramp")
    combo = build_tasks("v2_lean_ramp")

    assert len(v1) == 130
    assert len(v2) == 212
    assert len(ramp) == 90
    assert len(combo) == len(v2) + len(ramp)

    v2_fams = {t.family for t in v2}
    ramp_train = {t.family for t in ramp if t.split == "train"}
    ramp_test = {t.family for t in ramp if t.split == "test"}
    assert len(ramp_train) == 15 and len(ramp_test) == 15
    assert ramp_train.isdisjoint(ramp_test)
    assert (ramp_train | ramp_test).isdisjoint(v2_fams)

    # Combined bank keeps train/test families strictly disjoint and task IDs unique
    c_train = {t.family for t in combo if t.split == "train"}
    c_test = {t.family for t in combo if t.split == "test"}
    assert c_train.isdisjoint(c_test)
    assert len({t.task_id for t in combo}) == len(combo)

    # Every reference proof is free of banned cheats (sorry, native_decide, #eval, IO)
    for task in ramp:
        assert not BANNED_LEAN.search(task.check["reference"]), task.task_id

    summary = rung_summary()
    assert set(summary) == {"rung1_core", "rung2_struct", "rung3_induct"}
    for rung_info in summary.values():
        assert rung_info["train_families"] == 5
        assert rung_info["test_families"] == 5
        assert rung_info["train_tasks"] == 15
        assert rung_info["test_tasks"] == 15

    with pytest.raises(ValueError):
        build_tasks("unknown_bank")


def test_lean_ramp_real_lean4_kernel_smoke_and_cli_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Fail-closed E5 exit code 2 when lean binary is missing
    proc_missing = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "selfcheck_lean_ramp.py"), "--lean", "/nonexistent/lean"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_missing.returncode == 2
    assert json.loads(proc_missing.stdout)["status"] == "not_run"

    # 2. Real Lean 4 kernel selfcheck on 1 task per rung (train + test = 6 real kernel compiles + 6 negative controls)
    lean_bin = shutil.which("lean") or str(Path.home() / ".elan" / "bin" / "lean")
    if not Path(lean_bin).is_file():
        pytest.skip("lean binary not available")

    monkeypatch.setattr(oracles, "_isolate", lambda cmd: cmd)
    ramp = build_tasks("lean_ramp")
    seen_buckets: set[tuple[str, str]] = set()
    sample = []
    for t in ramp:
        key = (t.check["rung"], t.split)
        if key not in seen_buckets:
            seen_buckets.add(key)
            sample.append(t)
    assert len(sample) == 6
    tools = Toolchain(python=sys.executable, sdk_path="", lean=lean_bin, aurelia_db=Path("/nonexistent"))
    assert selfcheck(sample, tools) == []
    assert len(LEAN_RAMP) == 30

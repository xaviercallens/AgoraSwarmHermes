"""Unit and fail-closed negative-control tests for GCP Tesla T4 GPU execution (`t4_gpu_execution.py` & `agora-ctl t4-exec`)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys

import pytest

from agora_control.cli import main as cli_main
from agora_control.config import AgoraPaths
from agora_control.loops.t4_gpu_execution import (
    T4_MIN_FREE_HEADROOM_MIB,
    acquire_t4_gpu_lease,
    build_free_t4_execution_plan,
    compute_t4_safe_memory_fraction,
    execute_free_t4_training,
    probe_t4_device,
)


@pytest.fixture(autouse=True)
def _hermetic_t4(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No GPU, no torch, no shared lease: nvidia-smi is a stub that fails and the lease script a stub that succeeds."""
    bin_dir = tmp_path / "stub_bin"
    bin_dir.mkdir()
    smi = bin_dir / "nvidia-smi"
    smi.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    smi.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    lease_stub = tmp_path / "gpu_lease_stub.py"
    lease_stub.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    monkeypatch.setenv("AGORA_GPU_LEASE_SCRIPT", str(lease_stub))
    monkeypatch.setenv("AGORA_GPU_LEASE_FILE", str(tmp_path / "stub_lease" / "t4.lock"))
    monkeypatch.setitem(sys.modules, "torch", None)


def _write_dream_and_quantum_fixtures(ctrl_root: Path, quantum_root: Path) -> Path:
    dream_dir = ctrl_root / "nightly" / "dream_datasets"
    dream_dir.mkdir(parents=True, exist_ok=True)

    sft_row = {
        "scenario_id": "S01",
        "domain": "lean4",
        "difficulty": "simple",
        "sub_role": "code_or_proof",
        "epistemic_tier": "A",
        "messages": [
            {"role": "user", "content": "Prove 2 + 2 = 4 in Lean 4"},
            {"role": "assistant", "content": "theorem t : 2 + 2 = 4 := rfl"},
        ],
    }
    for fam in ("jepa_x", "gwaya", "gwen"):
        (dream_dir / f"lora_sft_{fam}.jsonl").write_text(json.dumps(sft_row) + "\n", encoding="utf-8")

    grpo_row = {
        "scenario_id": "S01",
        "domain": "lean4",
        "difficulty": "simple",
        "prompt": "Prove 2 + 2 = 4",
        "rollouts": [
            {"turn": 1, "model_family": "jepa_x", "model_tag": "jepa", "completion": "theorem t : 2 + 2 = 4 := rfl", "reward": 1.0, "advantage": 1.0, "epistemic_tier": "A"},
            {"turn": 0, "model_family": "trap", "model_tag": "stub", "completion": "sorry", "reward": -1.0, "advantage": -1.0, "epistemic_tier": "X"},
        ],
    }
    (dream_dir / "rl_grpo_verifier_groups.jsonl").write_text(json.dumps(grpo_row) + "\n", encoding="utf-8")

    dpo_row = {
        "scenario_id": "S02",
        "domain": "rust",
        "difficulty": "facile",
        "sub_role": "review_dpo",
        "prompt": "Compute L1 norm",
        "chosen": "pub fn l1(v: &[f64]) -> f64 { v.iter().map(|x| x.abs()).sum() }",
        "rejected": "pub fn l1(_v: &[f64]) -> f64 { 0.0 }",
        "verifier_critique": "Failed non-zero vector test",
    }
    (dream_dir / "rl_dpo_cascade_pairs.jsonl").write_text(json.dumps(dpo_row) + "\n", encoding="utf-8")

    q_shards = quantum_root / "solvers" / "quantumlm_loop" / "shards"
    q_shards.mkdir(parents=True, exist_ok=True)
    q_row = {
        "task_id": "q_bell_state",
        "chosen_code": "from qiskit import QuantumCircuit\nqc = QuantumCircuit(2)\nqc.h(0)\nqc.cx(0, 1)",
        "rejected_turn1_code": "from qiskit import QuantumCircuit\nqc = QuantumCircuit(2)\nqc.x(0)",
    }
    (q_shards / "wave1_amendment_q1_2turn_cpu.jsonl").write_text(json.dumps(q_row) + "\n", encoding="utf-8")
    (q_shards / "wave4_qc4_frustration_2turn_cpu.jsonl").write_text(json.dumps(q_row) + "\n", encoding="utf-8")
    return dream_dir


def test_t4_safe_memory_fraction_and_device_probe() -> None:
    # Free T4 with 14,900 MiB free out of 15,360 MiB -> caps at (14900 - 4300)/15360 = 0.6901 <= 0.72
    frac = compute_t4_safe_memory_fraction(total_vram_mib=15360, free_vram_mib=14900)
    assert 0.68 <= frac <= 0.72
    assert 14900 - int(frac * 15360) >= T4_MIN_FREE_HEADROOM_MIB - 2

    # Busy T4 below 4,300 MiB guard -> 0.0 fraction & admission refused
    assert compute_t4_safe_memory_fraction(total_vram_mib=15360, free_vram_mib=3200) == 0.0
    assert compute_t4_safe_memory_fraction(total_vram_mib=0, free_vram_mib=0) == 0.0

    snap_free = probe_t4_device(
        required_free_mib=7800,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 14200, 7.5",
    )
    assert snap_free.gpu_present is True
    assert snap_free.admission_ok is True
    assert snap_free.headroom_guard_ok is True
    assert snap_free.safe_cuda_memory_fraction > 0.5

    snap_busy = probe_t4_device(
        required_free_mib=6200,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 1619, 7.5",
    )
    assert snap_busy.gpu_present is True
    assert snap_busy.admission_ok is False
    assert snap_busy.headroom_guard_ok is False

    snap_none = probe_t4_device(nvidia_smi_runner=lambda: None)
    assert snap_none.gpu_present is False
    assert snap_none.admission_ok is False


def test_gpu_lease_lock_contention_and_rule_r82_firewall(tmp_path: Path) -> None:
    # Negative Control 1: Rule R-82 protected path refusal
    bad_lock = Path("/opt/hivemind/t4/illegal.lock")
    with pytest.raises(PermissionError, match="Rule R-82"):
        with acquire_t4_gpu_lease(owner="bad-agent", lock_path=bad_lock):
            raise AssertionError("Should never enter protected lock")

    # Positive + Negative Control 2: Atomic PID lockfile blocks concurrent lease holder and cleans up on exit
    good_lock = tmp_path / "gpu_lease" / "t4.lock"
    no_script = tmp_path / "no_lease_script.py"
    with acquire_t4_gpu_lease(owner="worker-1", lock_path=good_lock, lease_script=no_script) as meta:
        assert meta["owner"] == "worker-1"
        assert good_lock.is_file()
        with pytest.raises(RuntimeError, match="already held"):
            with acquire_t4_gpu_lease(owner="worker-2", lock_path=good_lock, lease_script=no_script):
                raise AssertionError("Concurrent lease must fail closed")
    assert not good_lock.exists()

    # Positive + Negative Control 2b: Shared gpu_lease.py script acquire/release, --purpose enforcement, and existing t4.lock preservation
    good_lock.parent.mkdir(parents=True, exist_ok=True)
    good_lock.write_text("", encoding="utf-8")
    ok_script = tmp_path / "mock_lease_ok.py"
    ok_script.write_text(
        "import sys\nif sys.argv[1] == 'acquire' and '--purpose' not in sys.argv:\n    sys.exit(2)\nsys.exit(0)\n",
        encoding="utf-8",
    )
    with acquire_t4_gpu_lease(owner="worker-script", lock_path=good_lock, lease_script=ok_script) as meta2:
        assert meta2["used_lease_script"] is True
        assert meta2["lock_path"].endswith("t4.agora_pid.lock")
    assert good_lock.exists(), "Shared gpu_lease.py t4.lock must never be deleted"

    deny_script = tmp_path / "mock_lease_deny.py"
    deny_script.write_text("import sys\nsys.stderr.write('busy')\nsys.exit(1)\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="refused lease"):
        with acquire_t4_gpu_lease(owner="worker-denied", lock_path=good_lock, lease_script=deny_script):
            raise AssertionError("Denied lease must raise RuntimeError")

    # CLI check mode returns 2 on a host without a usable nvidia-smi
    assert cli_main(["--control-root", str(tmp_path / "c"), "t4-exec", "--mode", "check"]) == 2


def test_fail_closed_e5_and_full_execution_plan_plus_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctrl = tmp_path / "agora_ctrl"
    q_repo = tmp_path / "SocrateAI-Scientific-QuantumComputing"
    lock_file = ctrl / "gpu_lease" / "t4.lock"
    monkeypatch.setenv("AGORA_GPU_LEASE_FILE", str(lock_file))
    monkeypatch.setenv("AGORA_GPU_LEASE_SCRIPT", "")
    paths = AgoraPaths.resolve(control_root=ctrl)

    # Negative Control 3 (Elenchus E5): require_cuda=True when no T4 is available -> status='not_run', exit_code=2
    rep_no_gpu = execute_free_t4_training(
        paths=paths,
        require_cuda=True,
        nvidia_smi_runner=lambda: None,
    )
    assert rep_no_gpu.status == "not_run"
    assert rep_no_gpu.exit_code == 2

    # Negative Control 4 (Elenchus E5): 0 dataset records -> status='not_run', exit_code=2 even with CPU fallback
    rep_empty = execute_free_t4_training(
        paths=paths,
        require_cuda=False,
        nvidia_smi_runner=lambda: None,
    )
    assert rep_empty.status == "not_run"
    assert rep_empty.exit_code == 2

    # Populate valid Dream + JEPA-QuantumLM datasets and execute all 4 jobs
    dream_dir = _write_dream_and_quantum_fixtures(ctrl, q_repo)
    specs = build_free_t4_execution_plan(paths=paths, dream_dir=dream_dir, quantum_repo=q_repo, job_filter="all")
    assert len(specs) == 4
    assert all(s.fp16 is True and s.bf16 is False for s in specs)
    assert "wave1_amendment_q1_2turn_cpu.jsonl" in specs[3].sft_dataset_path

    # CPU fallback allowed: all 4 jobs run their CPU check, which trains nothing -> not_run (exit 2), never pass
    rep_cpu = execute_free_t4_training(
        paths=paths,
        dream_dir=dream_dir,
        quantum_repo=q_repo,
        job_filter="all",
        steps=6,
        require_cuda=False,
        nvidia_smi_runner=lambda: None,
    )
    assert rep_cpu.status == "not_run"
    assert rep_cpu.exit_code == 2
    assert rep_cpu.execution_backend == "cpu_fallback"
    assert len(rep_cpu.jobs_executed) == 4
    assert all(j["ratchet_decision"]["status"] == "not_evaluated" for j in rep_cpu.jobs_executed)
    assert all(j["model_loaded"] is None and j["trained_params"] == 0 for j in rep_cpu.jobs_executed)

    # Verify canonical SHA-256 of written receipt
    saved = json.loads(Path(rep_cpu.receipt_path).read_text(encoding="utf-8"))
    saved_sha = saved.pop("receipt_sha256")
    recomputed = hashlib.sha256(json.dumps(saved, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    assert saved_sha == recomputed == rep_cpu.receipt_sha256

    # Exercise CLI `t4-exec` modes (`plan` and `execute --allow-cpu-fallback`) and launcher script `--mode execute-t4`
    assert cli_main(["--control-root", str(ctrl), "t4-exec", "--mode", "plan", "--job", "quantumlm", "--quantum-repo", str(q_repo)]) == 0
    assert (
        cli_main(
            [
                "--control-root",
                str(ctrl),
                "t4-exec",
                "--mode",
                "execute",
                "--job",
                "jepa_x",
                "--dream-dir",
                str(dream_dir),
                "--steps",
                "4",
                "--allow-cpu-fallback",
            ]
        )
        == 2
    )

    launcher_path = Path(__file__).resolve().parents[1] / "scripts" / "launch_dream_lora_rl_training.py"
    spec_mod = importlib.util.spec_from_file_location("launch_dream_mod", launcher_path)
    assert spec_mod is not None and spec_mod.loader is not None
    mod = importlib.util.module_from_spec(spec_mod)
    spec_mod.loader.exec_module(mod)
    rc_launch = mod.main(
        [
            "--mode",
            "execute-t4",
            "--control-root",
            str(ctrl),
            "--dream-dir",
            str(dream_dir),
            "--quantum-repo",
            str(q_repo),
            "--job",
            "quantumlm",
            "--steps",
            "4",
            "--allow-cpu-fallback",
        ]
    )
    assert rc_launch == 2

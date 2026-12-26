"""Receipt-honesty rules for `agora-ctl t4-exec` (audit of 26 Dec 2026).

Hermetic: no GPU, no torch, no shared lease. `CUDA_VISIBLE_DEVICES=""`, `import torch` raises ImportError,
`nvidia-smi` on PATH is a stub that fails, the GPU lease script is a stub that exits 0 and the lease lockfile
lives in `tmp_path`. The CUDA path is replaced by fakes where a test needs one.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import re
import sys
import types
from typing import Any

import pytest

from agora_control.cli import main as cli_main
from agora_control.config import AgoraPaths
from agora_control.loops import t4_gpu_execution as t4

FREE_T4 = "Tesla T4, 15360, 14900, 7.5"
LOW_T4 = "Tesla T4, 15360, 3000, 7.5"
SIZE_WORD = re.compile(r"(?<![a-z0-9])(\d+(\.\d+)?b|\d+p\d+b)(?![a-z0-9])", re.IGNORECASE)


@pytest.fixture(autouse=True)
def _hermetic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "stub_bin"
    bin_dir.mkdir()
    smi = bin_dir / "nvidia-smi"
    smi.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    smi.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    stub = tmp_path / "gpu_lease_stub.py"
    stub.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    monkeypatch.setenv("AGORA_GPU_LEASE_SCRIPT", str(stub))
    monkeypatch.setenv("AGORA_GPU_LEASE_FILE", str(tmp_path / "lease" / "t4.lock"))
    monkeypatch.setitem(sys.modules, "torch", None)


def _dream(ctrl: Path) -> Path:
    dream = ctrl / "nightly" / "dream_datasets"
    dream.mkdir(parents=True, exist_ok=True)
    sft = {"messages": [{"role": "user", "content": "Prove 2 + 2 = 4"}, {"role": "assistant", "content": "theorem t : 2 + 2 = 4 := rfl"}]}
    for fam in ("jepa_x", "gwaya", "gwen"):
        (dream / f"lora_sft_{fam}.jsonl").write_text(json.dumps(sft) + "\n", encoding="utf-8")
    grpo = {"rollouts": [{"completion": "theorem t : 2 + 2 = 4 := rfl", "reward": 1.0}, {"completion": "sorry", "reward": -1.0}]}
    (dream / "rl_grpo_verifier_groups.jsonl").write_text(json.dumps(grpo) + "\n", encoding="utf-8")
    dpo = {"chosen": "fn l1(v: &[f64]) -> f64 { v.iter().map(|x| x.abs()).sum() }", "rejected": "fn l1(_v: &[f64]) -> f64 { 0.0 }"}
    (dream / "rl_dpo_cascade_pairs.jsonl").write_text(json.dumps(dpo) + "\n", encoding="utf-8")
    return dream


def _paths(tmp_path: Path) -> tuple[AgoraPaths, Path]:
    """Control root with dream datasets and an explicit QuantumComputing shard repo, so no host path is searched."""
    ctrl = tmp_path / "ctrl"
    shards = ctrl / "qrepo" / "solvers" / "quantumlm_loop" / "shards"
    shards.mkdir(parents=True)
    q_row = {"chosen_code": "qc = QuantumCircuit(2)\nqc.h(0)\nqc.cx(0, 1)", "rejected_turn1_code": "qc = QuantumCircuit(2)\nqc.x(0)"}
    (shards / "wave1_amendment_q1_2turn_cpu.jsonl").write_text(json.dumps(q_row) + "\n", encoding="utf-8")
    return AgoraPaths.resolve(control_root=ctrl), _dream(ctrl)


def _fake_cuda(monkeypatch: pytest.MonkeyPatch, *, peak: float = 18.5, backend: str = "pytorch_cuda_fp16_t4", leakage: float = 3e-7) -> list[dict[str, Any]]:
    """Pretend torch CUDA is usable and replace the CUDA step by a fake that reports `peak`, `backend`, `leakage`."""
    calls: list[dict[str, Any]] = []
    fake_torch = types.SimpleNamespace(__version__="2.5.1+cu121")
    env = {"python_version": "3.11", "torch_version": "2.5.1+cu121", "torch_cuda_version": "12.1", "cuda_available": True, "detail": ""}
    monkeypatch.setattr(t4, "_torch_cuda_probe", lambda: (fake_torch, dict(env)))

    def fake_step(torch: Any, spec: t4.T4TrainingJobSpec, pos: list, neg: list, *, steps: int, safe_cuda_fraction: float, run_ckpt_dir: Path, sample_vram: Any) -> dict[str, Any]:
        assert torch is fake_torch
        sample_vram()
        run_ckpt_dir.mkdir(parents=True, exist_ok=False)
        ckpt = run_ckpt_dir / "p0_nullspace_adapter.pt"
        ckpt.write_bytes(b"fake adapter")
        calls.append({"job_id": spec.job_id, "steps": steps, "ckpt": ckpt})
        return {
            "backend": backend,
            "cuda_device_name": "Tesla T4",
            "precision_applied": "fp32 parameters, fp16 autocast + GradScaler",
            "trained_params": 2048,
            "adapter_shapes": {"B": [64, 16], "A": [16, 64]},
            "checkpoint_file": str(ckpt),
            "checkpoint_sha256": hashlib.sha256(b"fake adapter").hexdigest(),
            "initial_loss": 0.9,
            "final_loss": 0.4,
            "leakage_frobenius_after_p0": leakage,
            "adapter_frobenius_norm": 0.2,
            "peak_cuda_allocated_mib": peak,
        }

    monkeypatch.setattr(t4, "_run_cuda_proxy_step", fake_step)
    return calls


# 1. Device ------------------------------------------------------------------------------------------------------


def test_20_dec_replay_admitted_t4_without_cuda_torch_is_not_run(tmp_path: Path) -> None:
    """The 20 Dec watcher run: nvidia-smi admits the T4, the interpreter has no CUDA torch, CUDA is required."""
    paths, dream = _paths(tmp_path)
    rep = t4.execute_free_t4_training(
        paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="quantumlm", steps=4, require_cuda=True, nvidia_smi_runner=lambda: FREE_T4
    )
    assert rep.status == "not_run" and rep.exit_code == 2
    assert rep.execution_backend == "none" and rep.jobs_executed == ()
    assert "CUDA preflight failed" in rep.reason and "torch is not importable" in rep.reason
    assert rep.receipt_path == "" and not (paths.nightly_root / "receipts").exists()
    assert not (tmp_path / "lease").exists(), "no lease is taken when nothing can run"


@pytest.mark.parametrize("smi", [FREE_T4, None])
def test_cpu_fallback_never_gives_cuda_t4_or_pass(tmp_path: Path, smi: str | None) -> None:
    paths, dream = _paths(tmp_path)
    rep = t4.execute_free_t4_training(
        paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="all", steps=3, require_cuda=False, nvidia_smi_runner=lambda: smi
    )
    assert rep.status == "not_run" and rep.exit_code == 2
    assert rep.execution_backend == "cpu_fallback"
    assert "CPU fallback allowed" in rep.reason
    for job in rep.jobs_executed:
        m = job["metrics"]
        assert m["backend"] == t4.CPU_FALLBACK_BACKEND and not t4.job_used_cuda(job)
        assert m["initial_loss"] is None and m["final_loss"] is None, "CPU losses are null, never constants"
        assert m["leakage_frobenius_after_p0"] is None and m["adapter_frobenius_norm"] is None
        assert m["p0_selfcheck_16x16"]["scope"].startswith("synthetic 16x16")
        assert m["peak_cuda_allocated_mib"] is None and m["checkpoint_file"] is None
        assert job["trained_params"] == 0 and job["model_loaded"] is None and job["quantization_applied"] == "none"
    saved = json.loads(Path(rep.receipt_path).read_text(encoding="utf-8"))
    assert saved["status"] == "not_run" and saved["execution_backend"] == "cpu_fallback"


def test_cuda_label_needs_backend_and_peak_even_when_cuda_was_preflighted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Backstop: the CUDA step reports no peak (or a fallback backend) -> not cuda_t4, not pass."""
    paths, dream = _paths(tmp_path)
    _fake_cuda(monkeypatch, peak=0.0)
    rep = t4.execute_free_t4_training(
        paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="jepa_x", steps=2, require_cuda=True, nvidia_smi_runner=lambda: FREE_T4
    )
    assert rep.status == "not_run" and rep.exit_code == 2 and rep.execution_backend == "cpu_fallback"
    assert "although CUDA was required" in rep.reason

    _fake_cuda(monkeypatch, backend="pytorch_cuda_cpu_fallback")
    rep2 = t4.execute_free_t4_training(
        paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="jepa_x", steps=2, require_cuda=True, nvidia_smi_runner=lambda: FREE_T4
    )
    assert rep2.status == "not_run" and rep2.execution_backend == "cpu_fallback"


def test_job_used_cuda_reads_the_jobs_own_metrics() -> None:
    assert t4.job_used_cuda({"metrics": {"backend": "pytorch_cuda_fp16_t4", "peak_cuda_allocated_mib": 16.7}})
    assert not t4.job_used_cuda({"metrics": {"backend": "pytorch_cuda_fp16_t4", "peak_cuda_allocated_mib": 0.0}})
    assert not t4.job_used_cuda({"metrics": {"backend": "pytorch_cuda_fp16_t4", "peak_cuda_allocated_mib": "n/a"}})
    assert not t4.job_used_cuda({"metrics": {"backend": "cpu_exact_p0_fallback", "peak_cuda_allocated_mib": 5.0}})
    assert not t4.job_used_cuda({})


def test_real_cuda_run_passes_with_honest_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths, dream = _paths(tmp_path)
    calls = _fake_cuda(monkeypatch)
    rep = t4.execute_free_t4_training(
        paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="all", steps=5, require_cuda=True, nvidia_smi_runner=lambda: FREE_T4,
        vram_sample_interval_s=0.01,
    )
    assert rep.status == "pass" and rep.exit_code == 0 and rep.execution_backend == "cuda_t4"
    assert len(calls) == 4 and all(c["steps"] == 5 for c in calls)
    assert "No base model loaded; ratchet not evaluated." in rep.reason
    assert "PROMOTED" not in rep.reason and "ratchet passed" not in rep.reason.lower()
    assert rep.ratchet_status == "not_evaluated" and rep.job_kind == t4.T4_JOB_KIND
    plan = {s.job_id: s for s in t4.build_free_t4_execution_plan(paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo")}
    for job in rep.jobs_executed:
        assert job["model_declared"] == plan[job["job_id"]].model_declared
        assert job["model_loaded"] is None and job["quantization_applied"] == "none"
        assert job["quantization_declared"] == plan[job["job_id"]].quantization_declared
        assert job["trained_params"] == 2048
        assert job["ratchet_decision"] == t4.T4_RATCHET_NOT_EVALUATED
        assert job["headroom_4300_mib_preserved"] is True and job["min_free_vram_mib_observed"] == 14900
        assert job["vram_samples_during_job"], "VRAM is sampled during the job"
        assert job["wall_seconds"] >= 0 and job["started_utc"] <= job["ended_utc"]
        ckpt = job["metrics"]["checkpoint_file"]
        assert not ckpt.startswith("/") and ckpt.startswith("t4_checkpoints/"), "checkpoints are recorded relative to nightly/"
        assert "grpo_advantage_max" not in job["metrics"], "no metric computed from literal rewards"
        assert job["device_label"] == "cuda_t4"
        for data in job["training_data"]:
            if data["sha256"] is not None:
                src = next(p for p in (dream / data["file"], paths.control_root / "qrepo" / "solvers" / "quantumlm_loop" / "shards" / data["file"]) if p.is_file())
                assert data["sha256"] == hashlib.sha256(src.read_bytes()).hexdigest()
                assert "/" not in data["file"], "only the basename of a training file is recorded"
    saved = json.loads(Path(rep.receipt_path).read_text(encoding="utf-8"))
    assert saved["schema"] == t4.T4_RECEIPT_SCHEMA and saved["ratchet"]["status"] == "not_evaluated"
    assert saved["environment"]["torch_version"] == "2.5.1+cu121" and saved["environment"]["torch_cuda_version"] == "12.1"
    assert saved["started_utc"] <= saved["ended_utc"] and saved["wall_seconds"] >= 0
    assert saved["job_description"] == t4.T4_JOB_DESCRIPTION and "2,048-parameter" in saved["job_description"]


@pytest.mark.parametrize(
    ("leakage", "smi", "why"),
    [(2e-3, FREE_T4, "P0 leakage < 1e-5: False"), (3e-7, LOW_T4, "measured and kept: False")],
)
def test_cuda_run_that_breaks_its_checks_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, leakage: float, smi: str, why: str) -> None:
    paths, dream = _paths(tmp_path)
    _fake_cuda(monkeypatch, leakage=leakage)
    readings = iter([FREE_T4])  # admission sees a free T4, every later sample sees `smi`
    rep = t4.execute_free_t4_training(
        paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="gwen", steps=2, require_cuda=True,
        nvidia_smi_runner=lambda: next(readings, smi), vram_sample_interval_s=0.01,
    )
    assert rep.status == "fail" and rep.exit_code == 1 and rep.execution_backend == "cuda_t4"
    assert why in rep.reason


# 2. Model ------------------------------------------------------------------------------------------------------


def test_job_ids_and_checkpoint_dirs_carry_no_model_size(tmp_path: Path) -> None:
    paths, dream = _paths(tmp_path)
    (dream / "lora_sft_biolm.jsonl").write_text("{}\n", encoding="utf-8")
    specs = t4.build_free_t4_execution_plan(paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="all")
    assert {s.target_family for s in specs} == {"jepa_x", "gwaya", "gwen", "quantumlm", "biolm"}
    for spec in specs:
        assert "p0-proxy" in spec.job_id
        assert not SIZE_WORD.search(spec.job_id), spec.job_id
        assert not SIZE_WORD.search(Path(spec.checkpoint_dir).name), spec.checkpoint_dir
    assert "nf4" not in t4.probe_t4_device(nvidia_smi_runner=lambda: FREE_T4).precision_policy


def test_cli_plan_states_what_the_job_is(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    paths, dream = _paths(tmp_path)
    assert cli_main(["--control-root", str(paths.control_root), "t4-exec", "--mode", "plan", "--job", "gwaya", "--dream-dir", str(dream),
                     "--quantum-repo", str(paths.control_root / "qrepo")]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["job_kind"] == t4.T4_JOB_KIND and "No base model is loaded" in out["job_description"]
    assert out["jobs"][0]["model_declared"] == "Qwen/Qwen2.5-Coder-3B-Instruct" and "base_model" not in out["jobs"][0]


# 3. Ratchet ----------------------------------------------------------------------------------------------------


def test_no_literal_ratchet_or_constant_loss_in_t4_exec() -> None:
    src = inspect.getsource(t4)
    assert "evaluate_5gate_ratchet" not in src and "CandidateEvalMetrics" not in src
    for literal in ("0.636", "0.818", "0.915", "rankme=86", "0.813262", "grpo_advantage_max", "-0.5]"):
        assert literal not in src, literal

    launcher = Path(__file__).resolve().parents[1] / "scripts" / "launch_dream_lora_rl_training.py"
    launcher_src = launcher.read_text(encoding="utf-8")
    assert "evaluate_5gate_ratchet" not in launcher_src and "0.636" not in launcher_src


def test_launcher_dry_verify_reports_ratchet_not_evaluated(tmp_path: Path) -> None:
    dream = tmp_path / "dream"
    dream.mkdir()
    data = dream / "lora_sft_jepa_x.jsonl"
    data.write_text('{"a": 1}\n', encoding="utf-8")
    (dream / "dream_training_manifest.json").write_text(json.dumps({"files": {"sft": str(data)}, "training_jobs": []}), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("launch_dream_honesty", Path(__file__).resolve().parents[1] / "scripts" / "launch_dream_lora_rl_training.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.wait_for_t4_or_spot_fallback = lambda **_: types.SimpleNamespace(admitted=False)  # no nvidia-smi polling
    mod.asdict = lambda obj: vars(obj)
    summary = mod.verify_dream_datasets_and_ratchet(dream)
    assert summary["ratchet_readiness"]["status"] == "not_evaluated"
    assert "promoted" not in summary["ratchet_readiness"]


# 4. Receipt files ----------------------------------------------------------------------------------------------


def test_receipts_are_new_files_and_never_overwritten(tmp_path: Path) -> None:
    paths, dream = _paths(tmp_path)
    reps = [
        t4.execute_free_t4_training(paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="jepa_x", steps=2, require_cuda=False, nvidia_smi_runner=lambda: None)
        for _ in range(2)
    ]
    first = Path(reps[0].receipt_path)
    first_bytes = first.read_bytes()
    assert reps[0].receipt_path != reps[1].receipt_path
    assert first.read_bytes() == first_bytes, "an earlier receipt is never rewritten"
    receipt_dir = paths.nightly_root / "receipts" / t4.T4_RECEIPT_SUBDIR
    names = sorted(p.name for p in receipt_dir.iterdir())
    assert len(names) == 2 and all(re.fullmatch(r"t4_exec_jepa_x_\d{8}T\d{12}Z_[0-9a-f]{8}\.json", n) for n in names)
    assert all(n.endswith(f"_{r.receipt_sha256[:8]}.json") for n, r in zip(sorted(names), sorted(reps, key=lambda r: Path(r.receipt_path).name)))
    assert not (paths.nightly_root / "receipts" / "t4_gpu_execution_receipt.json").exists(), "the legacy fixed path is never written"

    with pytest.raises(FileExistsError):
        t4._write_immutable_receipt(receipt_dir, {"x": 1}, stamp="S", job_filter="jepa_x")
        t4._write_immutable_receipt(receipt_dir, {"x": 1}, stamp="S", job_filter="jepa_x")


def test_skipped_jobs_are_listed_and_not_called_all_passed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths, dream = _paths(tmp_path)
    (dream / "lora_sft_gwen.jsonl").write_text("", encoding="utf-8")
    (dream / "rl_grpo_verifier_groups.jsonl").write_text("", encoding="utf-8")
    only_negatives = {"rollouts": [{"completion": "sorry", "reward": -1.0}]}
    (dream / "lora_sft_jepa_x.jsonl").write_text("", encoding="utf-8")
    (dream / "rl_grpo_verifier_groups.jsonl").write_text(json.dumps(only_negatives) + "\n", encoding="utf-8")
    _fake_cuda(monkeypatch)
    rep = t4.execute_free_t4_training(
        paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="all", steps=2, require_cuda=True, nvidia_smi_runner=lambda: FREE_T4,
        vram_sample_interval_s=0.01,
    )
    saved = json.loads(Path(rep.receipt_path).read_text(encoding="utf-8"))
    skipped = {s["job_id"]: s["reason"] for s in saved["jobs_skipped"]}
    assert skipped["dream-job-1-jepa-x-p0-proxy-grpo"] == "0 positive examples in the rows"
    assert "dream-job-3-gwen-p0-proxy-last-resort" in skipped
    assert "Skipped:" in rep.reason and "All requested" not in rep.reason
    # a partial `--job all` is not a pass, and the CLI report lists the skips
    assert rep.status == "fail" and rep.exit_code == 1 and rep.reason.startswith("Partial run: 2 of 4")
    assert {s["job_id"] for s in rep.jobs_skipped} == set(skipped)


# 5. Building blocks --------------------------------------------------------------------------------------------


def test_torch_probe_reports_what_this_interpreter_has(monkeypatch: pytest.MonkeyPatch) -> None:
    mod, env = t4._torch_cuda_probe()
    assert mod is None and env["cuda_available"] is False and "not importable" in env["detail"]

    class _Cuda:
        def __init__(self, ok: bool) -> None:
            self.ok = ok

        def is_available(self) -> bool:
            return self.ok

    for ok in (False, True):
        fake = types.SimpleNamespace(__version__="2.5.1", version=types.SimpleNamespace(cuda="12.1"), cuda=_Cuda(ok))
        monkeypatch.setitem(sys.modules, "torch", fake)
        mod, env = t4._torch_cuda_probe()
        assert (mod is fake) is ok and env["cuda_available"] is ok and env["torch_cuda_version"] == "12.1"
        assert ok or "is False" in env["detail"]


def test_vram_sampler_and_relative_paths(tmp_path: Path) -> None:
    readings = iter([9000, None, 8000])
    with t4._VramSampler(lambda: next(readings, None), interval_s=60.0) as sampler:
        sampler.sample()
        sampler.sample()
    assert [s["free_vram_mib"] for s in sampler.samples] == [9000, 8000] and sampler.min_free_mib == 8000
    assert t4._VramSampler(lambda: None).min_free_mib is None
    assert t4._relative_to(str(tmp_path / "a" / "b.pt"), tmp_path) == "a/b.pt"
    assert t4._relative_to("/elsewhere/c.pt", tmp_path) == "c.pt" and t4._relative_to(None, tmp_path) is None
    assert t4._file_sha256("") is None and t4._load_nonempty_jsonl("") == []


# 6. Caller: the quantum campaign's stage 3 ------------------------------------------------------------------------


def test_quantum_stage3_requiring_cuda_is_not_run_when_its_scorer_ran_on_cpu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agora_control.loops import quantum_t4_campaign as qc

    work = tmp_path / "s3_cuda_scorer_cpu"
    qc.stage_quantum_dream_v22_datasets(work_dir=work, quantum_repo_dir=tmp_path / "no_qrepo", sync_redis=False)
    cuda_job = {
        "job_id": "dream-job-4-jepa-quantumlm-p0-proxy-ker-v0",
        "metrics": {"backend": "pytorch_cuda_fp16_t4", "peak_cuda_allocated_mib": 17.0, "leakage_frobenius_after_p0": 2e-7},
    }
    fake = t4.T4ExecutionReport(
        status="pass", exit_code=0, execution_backend="cuda_t4", subjects_scanned=2, device_snapshot={},
        jobs_executed=(cuda_job,), receipt_path="r.json", receipt_sha256="0" * 64, reason="ran",
    )
    monkeypatch.setattr(qc, "execute_t4_gpu_campaign", lambda **_: fake)
    res = qc.run_quantum_t4_ker_v0_training_and_ratchet(
        work_dir=work, require_cuda=True, steps=4, nvidia_smi_runner=lambda: FREE_T4
    )
    assert res["status"] == "not_run" and res["exit_code"] == 2
    assert res["execution_backend"] == "cpu_fallback" and res["precision_policy"]["fp16_autocast"] is False
    assert res["t4_job_report"]["upstream_execution_backend"] == "cuda_t4"
    assert res["ker_v0_honest_auroc_evaluation"]["backend"] == "cpu_exact_ker_v0"


def test_quantum_stage3_cpu_pass_never_lets_a_cuda_required_run_skip_as_pass(tmp_path: Path) -> None:
    from agora_control.loops import quantum_t4_campaign as qc

    work = tmp_path / "s3_skip"
    qc.stage_quantum_dream_v22_datasets(work_dir=work, quantum_repo_dir=tmp_path / "no_qrepo", sync_redis=False)
    dry = qc.run_quantum_t4_ker_v0_training_and_ratchet(
        work_dir=work, require_cuda=False, steps=20, skip_if_unchanged=True, nvidia_smi_runner=lambda: None
    )
    assert dry["status"] == "pass" and dry["execution_backend"] == "cpu_fallback", "an explicit CPU dry run may pass, labelled CPU"
    again = qc.run_quantum_t4_ker_v0_training_and_ratchet(
        work_dir=work, require_cuda=False, steps=20, skip_if_unchanged=True, nvidia_smi_runner=lambda: None
    )
    assert again["training_skipped"] is True and again["execution_backend"] == "none"
    cuda = qc.run_quantum_t4_ker_v0_training_and_ratchet(
        work_dir=work, require_cuda=True, steps=20, skip_if_unchanged=True, nvidia_smi_runner=lambda: FREE_T4
    )
    assert cuda["status"] == "not_run" and cuda["exit_code"] == 2 and not cuda.get("training_skipped")



# 7. Review of PR #55: skips, crashes, stale locks, device names ---------------------------------------------------


def _negatives_only_jepa(dream: Path) -> None:
    (dream / "lora_sft_jepa_x.jsonl").write_text("", encoding="utf-8")
    (dream / "rl_grpo_verifier_groups.jsonl").write_text(json.dumps({"rollouts": [{"completion": "sorry", "reward": -1.0}]}) + "\n", encoding="utf-8")


def test_every_job_skipped_says_so_and_is_not_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths, dream = _paths(tmp_path)
    _negatives_only_jepa(dream)
    _fake_cuda(monkeypatch)
    rep = t4.execute_free_t4_training(
        paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="jepa_x", steps=2,
        require_cuda=True, nvidia_smi_runner=lambda: FREE_T4, vram_sample_interval_s=0.01,
    )
    assert rep.status == "not_run" and rep.exit_code == 2 and rep.execution_backend == "none"
    assert rep.reason.startswith("No job ran: every requested job was skipped.") and "0 positive examples" in rep.reason
    assert "although CUDA was required" not in rep.reason
    assert json.loads(Path(rep.receipt_path).read_text(encoding="utf-8"))["jobs_skipped"][0]["job_id"] == "dream-job-1-jepa-x-p0-proxy-grpo"


def test_a_crashing_job_still_leaves_a_receipt_and_releases_the_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths, dream = _paths(tmp_path)
    _fake_cuda(monkeypatch)
    good_step = t4._run_cuda_proxy_step

    def crash_on_gwen(torch: Any, spec: t4.T4TrainingJobSpec, *a: Any, **k: Any) -> dict[str, Any]:
        if spec.target_family == "gwen":
            raise RuntimeError(f"CUDA out of memory (simulated) in {Path.home()}/x")
        return good_step(torch, spec, *a, **k)

    monkeypatch.setattr(t4, "_run_cuda_proxy_step", crash_on_gwen)
    rep = t4.execute_free_t4_training(
        paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="all", steps=2,
        require_cuda=True, nvidia_smi_runner=lambda: FREE_T4, vram_sample_interval_s=0.01,
    )
    assert rep.status == "error" and rep.exit_code == 1 and "RuntimeError" in rep.reason
    saved = json.loads(Path(rep.receipt_path).read_text(encoding="utf-8"))
    assert saved["status"] == "error" and saved["job_error"]["error_type"] == "RuntimeError"
    assert saved["job_error"]["job_id"] == "dream-job-3-gwen-p0-proxy-last-resort"
    assert str(Path.home()) not in saved["job_error"]["error_message"]
    assert [j["job_id"] for j in saved["jobs_executed"]] == ["dream-job-1-jepa-x-p0-proxy-grpo", "dream-job-2-gwaya-p0-proxy-repair-dpo"]
    assert saved["jobs_skipped"] == [
        {"job_id": "dream-job-4-jepa-quantumlm-p0-proxy-ker-v0", "reason": "not started after an error in dream-job-3-gwen-p0-proxy-last-resort"}
    ]
    lease_dir = Path(os.environ["AGORA_GPU_LEASE_FILE"]).parent
    assert not any(p.name.endswith(".agora_pid.lock") for p in lease_dir.glob("*")), "the lease sidecar is released"

    # KeyboardInterrupt / SIGTERM-style exits are not swallowed, and the lease is still released
    monkeypatch.setattr(t4, "_run_cuda_proxy_step", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        t4.execute_free_t4_training(
            paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="jepa_x", steps=2,
            require_cuda=True, nvidia_smi_runner=lambda: FREE_T4, vram_sample_interval_s=0.01,
        )
    assert not any(p.name.endswith(".agora_pid.lock") for p in lease_dir.glob("*"))


def test_stale_lease_sidecar_is_reclaimed_and_a_held_one_is_a_clean_not_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths, dream = _paths(tmp_path)
    _fake_cuda(monkeypatch)
    sidecar = paths.gpu_lease_file.parent / f"{paths.gpu_lease_file.stem}.agora_pid.lock"
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    dead = __import__("subprocess").run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True).stdout.strip()
    sidecar.write_text(json.dumps({"owner": "agora-t4-exec-all", "pid": int(dead)}), encoding="utf-8")
    run = lambda: t4.execute_free_t4_training(  # noqa: E731
        paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="jepa_x", steps=2,
        require_cuda=True, nvidia_smi_runner=lambda: FREE_T4, vram_sample_interval_s=0.01,
    )
    rep = run()
    assert rep.status == "pass" and not sidecar.exists()
    assert json.loads(Path(rep.receipt_path).read_text())["gpu_lease"]["reclaimed_stale_lock"] == f"holder pid {dead} is dead"

    # a live holder (this process) or a fresh pid-less sidecar is respected: not_run, no exception, no receipt
    for content in (json.dumps({"owner": "agora-t4-exec-all", "pid": os.getpid()}), "{}"):
        sidecar.write_text(content, encoding="utf-8")
        held = run()
        assert held.status == "not_run" and held.exit_code == 2 and held.reason.startswith("GPU lease not acquired")
        assert sidecar.exists() and held.receipt_path == ""
    # an old pid-less sidecar (holder killed before writing it) is reclaimed
    os.utime(sidecar, (1, 1))
    assert run().status == "pass" and not sidecar.exists()


def test_lock_without_agora_json_is_never_deleted(tmp_path: Path) -> None:
    shared = tmp_path / "t4.lock"
    shared.write_text("", encoding="utf-8")
    os.utime(shared, (1, 1))
    assert t4._reclaim_stale_agora_lock(shared, sidecar=False) is None and shared.exists()
    shared.write_text(json.dumps({"owner": "someone-else", "pid": 999999999}), encoding="utf-8")
    assert t4._reclaim_stale_agora_lock(shared, sidecar=False) is None and shared.exists()
    shared.write_text("not json", encoding="utf-8")
    assert t4._reclaim_stale_agora_lock(shared, sidecar=True) is None and shared.exists()
    assert t4._reclaim_stale_agora_lock(tmp_path / "missing.lock", sidecar=True) is None
    assert t4._pid_alive(os.getpid()) is True


def test_cuda_on_another_device_is_labelled_with_its_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths, dream = _paths(tmp_path)
    _fake_cuda(monkeypatch)
    good_step = t4._run_cuda_proxy_step
    monkeypatch.setattr(t4, "_run_cuda_proxy_step", lambda *a, **k: good_step(*a, **k) | {"cuda_device_name": "NVIDIA GeForce RTX 2070"})
    rep = t4.execute_free_t4_training(
        paths=paths, dream_dir=dream, quantum_repo=paths.control_root / "qrepo", job_filter="jepa_x", steps=2,
        require_cuda=True, nvidia_smi_runner=lambda: "NVIDIA GeForce RTX 2070, 8192, 8000, 7.5", vram_sample_interval_s=0.01,
    )
    assert rep.execution_backend == "cuda:NVIDIA GeForce RTX 2070" and "cuda_t4" not in rep.reason
    assert t4.job_device_label({"metrics": {"backend": "pytorch_cuda_fp16_t4", "peak_cuda_allocated_mib": 1.0}}) == "cuda:unknown device"
    assert t4.job_device_label({"metrics": {"backend": "cpu_exact_p0_fallback"}}) == "cpu_fallback"


def test_explicit_quantum_repo_is_the_only_place_searched(tmp_path: Path) -> None:
    assert t4._discover_quantumlm_shards(tmp_path / "empty_qrepo") == ("", "")


def test_no_metric_depends_on_literal_rewards(tmp_path: Path) -> None:
    """Two datasets with different pairs give receipts without any reward-derived metric (review probe_adv)."""
    for i, pairs in enumerate([[("a b c d", "e f g h")], [("x" * 40, "y" * 5), ("long chosen text here", "short")]]):
        root = tmp_path / f"g{i}"
        d = root / "nightly" / "dream_datasets"
        d.mkdir(parents=True)
        (d / "rl_dpo_cascade_pairs.jsonl").write_text("".join(json.dumps({"chosen": c, "rejected": r}) + "\n" for c, r in pairs))
        rep = t4.execute_free_t4_training(
            paths=AgoraPaths.resolve(control_root=root), dream_dir=d, quantum_repo=tmp_path / "none", job_filter="gwaya",
            steps=2, require_cuda=False, nvidia_smi_runner=lambda: None,
        )
        m = rep.jobs_executed[0]["metrics"]
        assert "grpo_advantage_max" not in m and m["negative_examples"] == len(pairs) and m["synthetic_negative_added"] is False

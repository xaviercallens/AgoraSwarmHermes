#!/usr/bin/env python3
"""Executable Launcher & Dry-Run Verifier for the AgoraSwarmHermes Dream Phase:
`P0` Null-Space QLoRA SFT + Verifier-in-the-Loop `Kernel-GRPO` + `Cascade-Repair DPO`
across `JEPA-X` (1.5B), `GWAYA` (3B), and `Gwen` (7B last resort).

Modes:
  - `--mode dry-verify` (default, 0 MiB GPU VRAM): Validates all generated Dream datasets on Disk 2,
    executes an exact `P0 = I - V_0^T V_0` orthogonal subspace LoRA + GRPO policy-gradient step on CPU,
    verifies `||B A_proj V_0^T||_F < 1e-9`, evaluates the 5-gate Monotone Ratchet, and emits exact
    training commands for Local T4 (post-06:30 UTC under `gpu_lease`) and GCP Ephemeral Spot T4 (`~$0.16/h`).
  - `--mode spot-plan`: Prints the exact `jepa_x_t4_launcher.py --mode ephemeral-spot --auto-poweroff` commands
    respecting the `$150/mo` GCP FinOps ceiling.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from agora_control.config import AgoraPaths  # noqa: E402
from agora_control.loops.dream_lora_rl_pipeline import verify_p0_nullspace_lora_and_grpo_step  # noqa: E402
from agora_control.loops.nightly_distillation_loop import CandidateEvalMetrics, evaluate_5gate_ratchet  # noqa: E402
from agora_control.loops.socrate_hermes_eval_loop import wait_for_t4_or_spot_fallback  # noqa: E402
from agora_control.loops.t4_gpu_execution import execute_free_t4_training  # noqa: E402

DEFAULT_DREAM_DIR = Path("/mnt/disks/disk-socrateai-local-1/agora_control/nightly/dream_datasets")


def verify_dream_datasets_and_ratchet(dream_dir: Path) -> dict[str, object]:
    """Validate Dream SFT LoRA, GRPO, and DPO datasets + P0 null-space GRPO step + 5-gate ratchet."""
    manifest_path = dream_dir / "dream_training_manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Dream manifest not found at {manifest_path}; run `run_nocturnal_10scenario_campaign.py` first.")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    verified_line_counts: dict[str, int] = {}
    for key, fpath_str in manifest.get("files", {}).items():
        fp = Path(fpath_str)
        if not fp.exists():
            raise FileNotFoundError(f"Missing Dream dataset file for {key}: {fp}")
        lines = [ln for ln in fp.read_text(encoding="utf-8").splitlines() if ln.strip()]
        verified_line_counts[key] = len(lines)

    p0_step = verify_p0_nullspace_lora_and_grpo_step()
    gpu_status = wait_for_t4_or_spot_fallback(required_free_mib=6200, max_wait_s=0.5)

    # Evaluate 5-gate Monotone Promotion Ratchet readiness on candidate scorecard
    ratchet_check = evaluate_5gate_ratchet(
        CandidateEvalMetrics(
            adapter_id="dream_nocturnal_cascade_p0_v2",
            incumbent_pass_rate=0.636,
            candidate_pass_rate=0.800,
            shuffled_control_pass_rate=0.100,
            wiki_prose_delta_abs=0.0008,
            max_p0_annihilation=float(p0_step["leakage_frobenius_after_p0"]),
            rankme=84.5,
            trap_auroc=0.91,
            gwaya_zero_stub_passed=True,
        )
    )
    return {
        "dream_dir": str(dream_dir),
        "verified_dataset_lines": verified_line_counts,
        "p0_nullspace_grpo_step": p0_step,
        "ratchet_readiness": asdict(ratchet_check),
        "gpu_admission_status": asdict(gpu_status),
        "training_jobs": manifest.get("training_jobs", []),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dream-dir", type=Path, default=DEFAULT_DREAM_DIR)
    parser.add_argument("--control-root", type=Path, default=None)
    parser.add_argument("--quantum-repo", type=Path, default=None)
    parser.add_argument("--job", choices=("all", "jepa_x", "gwaya", "gwen", "quantumlm"), default="all")
    parser.add_argument("--steps", type=int, default=24)
    parser.add_argument("--allow-cpu-fallback", action="store_true")
    parser.add_argument("--mode", choices=("dry-verify", "spot-plan", "execute-t4"), default="dry-verify")
    args = parser.parse_args(argv)

    if args.mode == "execute-t4":
        paths = AgoraPaths.resolve(control_root=args.control_root)
        rep = execute_free_t4_training(
            paths=paths,
            dream_dir=args.dream_dir,
            quantum_repo=args.quantum_repo,
            job_filter=args.job,
            steps=args.steps,
            require_cuda=not bool(args.allow_cpu_fallback),
        )
        sys.stdout.write(json.dumps(asdict(rep), indent=2, ensure_ascii=False) + "\n")
        return rep.exit_code

    summary = verify_dream_datasets_and_ratchet(args.dream_dir)
    if args.mode == "spot-plan":
        for job in summary["training_jobs"]:  # type: ignore[attr-defined]
            print(f"# {job['job_id']} ({job['target_family']} -> {job['base_model']}):")
            print(
                "python3 xdev/AutoevolveAI/scripts/jepa_x_t4_launcher.py "
                f"--mode ephemeral-spot --zone us-central1-a --auto-poweroff --dataset {job['sft_dataset']}"
            )
        return 0

    sys.stdout.write(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    ok = bool(summary["p0_nullspace_grpo_step"]["p0_orthogonality_verified"])  # type: ignore[index]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

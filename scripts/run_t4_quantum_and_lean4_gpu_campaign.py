#!/usr/bin/env python3
"""CLI Entrypoint for the AgoraSwarmHermes Tesla T4 Quantum & Constructive Lean 4 GPU Campaign.

Coexistence & Safety Guarantees on the Shared GCP NVIDIA Tesla T4 (`SM 7.5`):
  - Defaults to `--require-cuda` (fails closed with `status="not_run"`, `exit_code=2` on CPU or `< 4,300 MiB` free VRAM).
  - Supports `--allow-cpu-dry-run` for zero-GPU CI and devbox verification.
  - Enforces Rule R-82 path firewall (refuses `/opt/hivemind/t4`, `.claude/settings.json`, `agora-wiki/raw`, `corpus/manifest.json`).
  - Pins execution away from CPU core 0 (`taskset -c 2-7`), sets `keep_alive: 0` on Ollama, caps VRAM `<= 4,800 MiB`
    preserving `>= 4,300 MiB` free headroom, runs fp32 parameters with FP16 autocast + GradScaler on CUDA (no quantization,
    no NF4, `bf16=False`), and acquires/releases `gpu_lease.py`.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agora_control.config import is_protected_path  # noqa: E402
from agora_control.loops.quantum_t4_campaign import (  # noqa: E402
    DEFAULT_OLLAMA_API_URL,
    DEFAULT_OLLAMA_TURN1_MODEL,
    DEFAULT_OLLAMA_TURN2_MODEL,
    DEFAULT_QUANTUM_T4_WORK_DIR,
    apply_t4_cpu_pinning,
    run_full_quantum_and_lean4_t4_campaign,
)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_t4_quantum_and_lean4_gpu_campaign.py",
        description=__doc__,
    )
    parser.add_argument(
        "--require-cuda",
        action="store_true",
        default=True,
        help="Require live NVIDIA Tesla T4 CUDA device with >= 4,300 MiB free headroom (default: True; Elenchus E5 fail-closed).",
    )
    parser.add_argument(
        "--allow-cpu-dry-run",
        action="store_true",
        default=False,
        help="Allow deterministic CPU dry-run verification when CUDA is absent (for CI and devbox validation).",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=DEFAULT_QUANTUM_T4_WORK_DIR,
        help="Disk-2 working directory for datasets, candidates, caches, and receipts.",
    )
    parser.add_argument(
        "--quantum-repo-dir",
        type=Path,
        default=None,
        help="Optional read-only path to SocrateAI-Scientific-QuantumComputing checkout for 2-turn shard ingestion.",
    )
    parser.add_argument(
        "--receipt-out",
        type=Path,
        default=None,
        help="Optional explicit path for the final SHA-256-sealed campaign JSON receipt.",
    )
    parser.add_argument(
        "--ollama-turn1-model",
        default=DEFAULT_OLLAMA_TURN1_MODEL,
        help="Preferred local Ollama open-weight model for Turn 1 generation.",
    )
    parser.add_argument(
        "--ollama-turn2-model",
        default=DEFAULT_OLLAMA_TURN2_MODEL,
        help="Preferred local Ollama open-weight model for Turn 2 verifier-guided self-repair.",
    )
    parser.add_argument(
        "--ollama-url",
        default=DEFAULT_OLLAMA_API_URL,
        help="Local Ollama chat API URL (enforces keep_alive=0).",
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=24,
        help="Number of P0 = I - V_0^T V_0 projected null-space optimization steps in Stage 3.",
    )
    parser.add_argument(
        "--no-redis-sync",
        action="store_true",
        default=False,
        help="Skip optional Redis STM stream push during Stage 2 dataset staging.",
    )
    parser.add_argument(
        "--skip-if-unchanged",
        action="store_true",
        default=False,
        help="Skip Stage-3 retraining when dataset, settings, and code SHA-256 fingerprint matches last passed run (PR #17).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    for candidate_path in (args.work_dir, args.receipt_out):
        if candidate_path is not None:
            blocked, reason = is_protected_path(candidate_path)
            if blocked:
                sys.stderr.write(f"ERROR: {reason}\n")
                return 2

    apply_t4_cpu_pinning((2, 3, 4, 5, 6, 7))
    os.environ.setdefault("HF_HOME", str(args.work_dir / "stores" / "hf_cache"))
    os.environ.setdefault("TORCH_HOME", str(args.work_dir / "stores" / "torch_cache"))
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "max_split_size_mb:128")

    report = run_full_quantum_and_lean4_t4_campaign(
        work_dir=args.work_dir,
        quantum_repo_dir=args.quantum_repo_dir,
        receipt_out=args.receipt_out,
        turn1_model=args.ollama_turn1_model,
        turn2_model=args.ollama_turn2_model,
        ollama_url=args.ollama_url,
        steps=args.steps,
        require_cuda=bool(args.require_cuda),
        allow_cpu_dry_run=bool(args.allow_cpu_dry_run),
        skip_if_unchanged=bool(args.skip_if_unchanged),
        sync_redis=not bool(args.no_redis_sync),
    )
    sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())

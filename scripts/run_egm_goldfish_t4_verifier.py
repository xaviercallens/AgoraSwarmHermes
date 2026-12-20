#!/usr/bin/env python3
"""CLI Entrypoint for AgoraSwarmHermes Google EGM Independent Verifier on GCP Tesla T4 VM.

Enforces:
  - Google Elephant-Goldfish Model (EGM) strict zero-context isolation per Goldfish stage.
  - AGENTS.md Rule 2 (`producer_family != verifier_family`).
  - Tesla T4 (`SM 7.5`) coexistence (`<= 4,800 MiB` cap, `>= 4,300 MiB` free headroom, `keep_alive=0`,
    `gpu_lease.py`, `taskset -c 2-7`, Rule `R-82` path firewall).
  - Elenchus `E5` fail-closed defaults (`--require-cuda` by default; `--allow-cpu-dry-run` for CI/devbox).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agora_control.config import is_protected_path
from agora_control.loops.egm_goldfish_verifier import (
    DEFAULT_EGM_T4_WORK_DIR,
    DEFAULT_GOLDFISH_OLLAMA_URL,
    EGM_T4_REQUIRED_FREE_MIB,
    apply_egm_cpu_pinning,
    run_egm_goldfish_t4_verification,
)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_egm_goldfish_t4_verifier.py",
        description="Run Google Elephant-Goldfish Model (EGM) independent verification on GCP Tesla T4 VM.",
    )
    parser.add_argument(
        "--target-repo",
        type=Path,
        required=True,
        help="Read-only path to the repository under independent verification (e.g. SocrateAI-Scientific-QuantumComputing).",
    )
    parser.add_argument(
        "--producer-model",
        default="gemini-2.5-pro",
        help="Model identifier that produced the artifacts under audit (must differ in family from --verifier-model).",
    )
    parser.add_argument(
        "--verifier-model",
        default="qwen2.5-coder:7b",
        help="Independent Goldfish verifier model identifier (default: qwen2.5-coder:7b on local T4 Ollama).",
    )
    parser.add_argument(
        "--prereg",
        action="append",
        type=Path,
        default=None,
        help="Optional explicit prereg/*.json path(s) relative to --target-repo (repeatable).",
    )
    parser.add_argument(
        "--target-file",
        action="append",
        type=Path,
        default=None,
        help="Optional explicit target file path(s) relative to --target-repo (repeatable).",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=DEFAULT_EGM_T4_WORK_DIR,
        help="Disk-2 working directory for timestamped EGM runs, drift reports, and SHA-256 receipts.",
    )
    parser.add_argument(
        "--receipt-out",
        type=Path,
        default=None,
        help="Optional explicit path for the final SHA-256-sealed JSON receipt.",
    )
    parser.add_argument(
        "--min-free-vram-mib",
        type=int,
        default=EGM_T4_REQUIRED_FREE_MIB,
        help="Minimum free T4 VRAM (MiB) at admission (default: 7800; preserves >= 4,300 MiB headroom).",
    )
    parser.add_argument(
        "--ollama-url",
        default=DEFAULT_GOLDFISH_OLLAMA_URL,
        help="Loopback Ollama chat API endpoint (enforces keep_alive=0).",
    )
    parser.add_argument(
        "--require-cuda",
        action="store_true",
        default=True,
        help="Require live NVIDIA Tesla T4 with >= 4,300 MiB headroom (default: True; Elenchus E5 fail-closed).",
    )
    parser.add_argument(
        "--allow-cpu-dry-run",
        action="store_true",
        default=False,
        help="Allow deterministic CPU dry-run verification when no GPU is present (still fails closed on busy GPU).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    for candidate in (args.work_dir, args.receipt_out):
        if candidate is not None:
            blocked, reason = is_protected_path(candidate)
            if blocked:
                sys.stderr.write(f"ERROR: {reason}\n")
                return 2

    apply_egm_cpu_pinning((2, 3, 4, 5, 6, 7))
    os.environ.setdefault("HF_HOME", str(args.work_dir / "stores" / "hf_cache"))
    os.environ.setdefault("TORCH_HOME", str(args.work_dir / "stores" / "torch_cache"))
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "max_split_size_mb:128")

    report = run_egm_goldfish_t4_verification(
        target_repo=args.target_repo,
        work_dir=args.work_dir,
        producer_model=args.producer_model,
        verifier_model=args.verifier_model,
        prereg_paths=args.prereg,
        target_files=args.target_file,
        receipt_out=args.receipt_out,
        require_cuda=bool(args.require_cuda),
        allow_cpu_dry_run=bool(args.allow_cpu_dry_run),
        min_free_vram_mib=int(args.min_free_vram_mib),
        ollama_url=args.ollama_url,
    )
    sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())

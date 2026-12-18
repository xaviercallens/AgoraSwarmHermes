#!/usr/bin/env python3
"""CLI runner for the Oncology NBI two-phase GCP Tesla T4 campaign.

Written 2026-12-17 by Antigravity / Gemini. Not human-checked.
Feedback read: REV-2026-12-14-07.
Research only; no clinical, diagnostic, prognostic, or therapeutic claim.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agora_control.loops.oncology_t4_campaign import (  # noqa: E402
    DEFAULT_ONCOLOGY_T4_WORK_DIR,
    run_oncology_t4_campaign,
)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run_t4_oncology_2phase_campaign.py", description=__doc__)
    parser.add_argument("--mode", choices=("check", "plan", "execute"), default="check")
    parser.add_argument("--phase", choices=("all", "phase0", "phase0_gpu", "phase0_cpu", "phase1", "phase2"), default="all")
    parser.add_argument("--allow-cpu-dry-run", action="store_true", help="Skip GPU steps as cpu_fallback when CUDA is absent.")
    parser.add_argument("--approve-phase1-waiver", action="store_true", help="Confirm owner 1,000 MiB T4 floor waiver for Phase 1 CellGemma.")
    parser.add_argument("--approve-phase2-spot", action="store_true", help="Confirm second-run owner approval for Phase 2 >= 24 GiB Spot GPU.")
    parser.add_argument("--requires-gt8b-or-finetune", action="store_true", help="Flag escalation trigger 4 for Phase 2 evaluation.")
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_ONCOLOGY_T4_WORK_DIR)
    parser.add_argument("--hivemind-repo", type=Path, default=None)
    parser.add_argument("--oncology-repo", type=Path, default=None)
    parser.add_argument("--prior-receipt", type=Path, default=None, help="Prior campaign receipt JSON for dependency resolution.")
    parser.add_argument(
        "--external-biolm-b2-receipt",
        type=Path,
        default=None,
        help="External HiveMind BioLM B2 training JSON (e.g. PR #1194); satisfies Phase 0 ordering without fabricating pass.",
    )
    parser.add_argument(
        "--external-biolm-b2-rescore",
        type=Path,
        default=None,
        help="Optional external HiveMind BioLM B2 5-seed rescore JSON paired with --external-biolm-b2-receipt.",
    )
    parser.add_argument("--receipt-out", type=Path, default=None, help="Optional extra path for the SHA-256-sealed JSON receipt.")
    parser.add_argument("--lock-path", type=Path, default=None)
    parser.add_argument("--biolm-hours", type=float, default=4.0)
    parser.add_argument("--leanlm-hours", type=float, default=2.0)
    parser.add_argument("--python-bin", default=sys.executable)
    parser.add_argument("--ml-python-bin", default=sys.executable)
    parser.add_argument("--confirm-k562-npz", type=Path, default=None)
    parser.add_argument("--cellgemma-dir", type=Path, default=None)
    parser.add_argument("--ipsc-bulk", type=Path, default=None)
    parser.add_argument("--ipsc-controls", type=Path, default=None)
    parser.add_argument("--expect-bulk-sha", default="")
    parser.add_argument("--expect-controls-sha", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    report = run_oncology_t4_campaign(
        mode=args.mode,
        phase=args.phase,
        repo_root=REPO_ROOT,
        work_dir=args.work_dir,
        hivemind_repo=args.hivemind_repo,
        oncology_repo=args.oncology_repo,
        prior_receipt=args.prior_receipt,
        external_biolm_b2_receipt=args.external_biolm_b2_receipt,
        external_biolm_b2_rescore=args.external_biolm_b2_rescore,
        receipt_out=args.receipt_out,
        lock_path=args.lock_path,
        require_cuda=not args.allow_cpu_dry_run,
        allow_cpu_dry_run=args.allow_cpu_dry_run,
        approve_phase1_waiver=args.approve_phase1_waiver,
        approve_phase2_spot=args.approve_phase2_spot,
        requires_gt8b_or_finetune=args.requires_gt8b_or_finetune,
        biolm_hours=args.biolm_hours,
        leanlm_hours=args.leanlm_hours,
        python_bin=args.python_bin,
        ml_python_bin=args.ml_python_bin,
        confirm_k562_npz=args.confirm_k562_npz,
        cellgemma_dir=args.cellgemma_dir,
        ipsc_bulk=args.ipsc_bulk,
        ipsc_controls=args.ipsc_controls,
        expect_bulk_sha=args.expect_bulk_sha,
        expect_controls_sha=args.expect_controls_sha,
    )
    sys.stdout.write(json.dumps(asdict(report), indent=2, ensure_ascii=False) + "\n")
    return int(report.exit_code)


if __name__ == "__main__":
    raise SystemExit(main())

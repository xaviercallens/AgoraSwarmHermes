#!/usr/bin/env python3
"""Standalone CLI entrypoint for the AgoraSwarmHermes Dream & Daily Post-Training cycle."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from agora_control.config import AgoraPaths  # noqa: E402
from agora_control.loops.daily_posttrain_engine import run_daily_dream_posttraining_cycle  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control-root", type=Path, default=None)
    parser.add_argument("--mode", choices=("consolidate-only", "full-posttrain"), default="full-posttrain")
    parser.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    parser.add_argument("--steps", type=int, default=14)
    parser.add_argument("--skip-7b", action="store_true")
    parser.add_argument(
        "--receipt-out",
        type=Path,
        default=REPO_ROOT / "artifacts" / "dream_daily_posttrain_receipt.json",
    )
    args = parser.parse_args(argv)

    paths = AgoraPaths.resolve(control_root=args.control_root)
    receipt = run_daily_dream_posttraining_cycle(
        paths,
        mode=args.mode,
        requested_device=args.device,
        steps=args.steps,
        include_7b=not bool(args.skip_7b),
    )
    if args.receipt_out is not None and receipt.get("status") != "paused":
        args.receipt_out.parent.mkdir(parents=True, exist_ok=True)
        args.receipt_out.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    sys.stdout.write(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n")
    return 0 if receipt.get("status") in ("ok", "paused") else 1


if __name__ == "__main__":
    raise SystemExit(main())

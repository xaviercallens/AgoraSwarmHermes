#!/usr/bin/env python3
"""Build oracle-verified held-out pairs (Qiskit statevector and Lean kernel) for the quantum scorer re-evaluation.

Every pair is (answer the oracle accepts, one-edit near-miss the oracle refuses), length-matched, and deduplicated
against the training rows and the original 16 held-out pairs. Run on the VM (needs Qiskit and Lean).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from run_verified_selftrain import default_toolchain  # noqa: E402

from agora_control.loops.quantum_t4_campaign import HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS  # noqa: E402
from agora_control.verified.pairs import build_pairs, write_jsonl  # noqa: E402
from agora_control.verified.tasks import build_tasks  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--training-dpo", type=Path, required=True, help="quantumlm_dpo.jsonl used for training")
    ap.add_argument("--out", type=Path, required=True, help="new JSONL file (must not exist)")
    args = ap.parse_args()
    if args.out.exists():
        raise SystemExit(f"{args.out} exists: pairs are never overwritten")
    corpus: list[str] = []
    for line in args.training_dpo.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            corpus += [str(row.get("chosen", "")), str(row.get("rejected", ""))]
    for pair in HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS:
        corpus += [pair["positive"], pair["negative"]]
    tasks = [t for t in build_tasks() if t.domain in ("quantum", "lean")]
    pairs, report = build_pairs(tasks, default_toolchain(), corpus)
    write_jsonl(pairs, args.out)
    report["sha256"] = hashlib.sha256(args.out.read_bytes()).hexdigest()
    args.out.with_suffix(".report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    return 0 if len(pairs) >= 32 else 1


if __name__ == "__main__":
    raise SystemExit(main())

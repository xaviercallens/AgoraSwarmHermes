#!/usr/bin/env python3
"""Re-score the quantum ker(V_0) scorer over several seeds on the original 16 and on the extended held-out pairs.

Reuses the Stage-2 datasets of an earlier campaign run (copied, never modified). The promotion bar is unchanged:
trap AUROC >= 0.80, judged here on the extended set with a 95 % CI resampling problem families. Nothing is promoted.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agora_control.loops.quantum_t4_campaign import run_quantum_t4_ker_v0_training_and_ratchet  # noqa: E402
from agora_control.verified.pairs import read_jsonl  # noqa: E402

BAR = 0.80


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work-dir", type=Path, required=True, help="new directory (must not exist)")
    ap.add_argument("--datasets", type=Path, required=True, help="Stage-2 datasets dir of an earlier run")
    ap.add_argument("--pairs", type=Path, required=True, help="JSONL from build_quantum_heldout_pairs.py")
    ap.add_argument("--quantum-repo", type=Path, default=None)
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    ap.add_argument("--steps", type=int, default=24)
    ap.add_argument("--stage", type=int, default=1, choices=(1, 2, 3, 4), help="promotion ladder stage judged (4 = original bar)")
    args = ap.parse_args()
    if args.work_dir.exists():
        raise SystemExit(f"{args.work_dir} exists: a study never reuses a directory")
    args.work_dir.mkdir(parents=True)
    shutil.copytree(args.datasets, args.work_dir / "datasets")  # the T4 job reads several Stage-2 files; the source stays untouched
    extra = read_jsonl(args.pairs)
    rows = []
    for seed in [None, *args.seeds]:  # None = the seed of the original campaign run
        rec = run_quantum_t4_ker_v0_training_and_ratchet(
            work_dir=args.work_dir, quantum_repo_dir=args.quantum_repo, steps=args.steps,
            receipt_out=args.work_dir / "receipts" / f"seed_{seed}.json", seed=seed, extra_held_out_pairs=extra, stage=args.stage,
        )
        ev = rec.get("ker_v0_honest_auroc_evaluation") or {}
        ext = ev.get("extended_held_out") or {}
        rows.append({
            "seed": seed, "status": rec.get("status"), "exit_code": rec.get("exit_code"), "reason": rec.get("reason"),
            "auroc_original16": (ev.get("held_out_honest_auroc") or {}).get("auroc_mann_whitney"),
            "incumbent_auroc_original16": ev.get("step0_incumbent_held_out_auroc"),
            "extended": ext.get("arms"), "extended_contrasts": ext.get("contrasts"),
            "n_pairs": ext.get("n_pairs"), "n_clusters": ext.get("n_clusters"),
            "gates": (rec.get("ratchet_5gate_decision") or {}).get("failed_gates"),
            "ladder_stage_reached": (rec.get("ladder") or {}).get("stage_reached"),
        })
        time.sleep(1.1)  # run directories are timestamped to the second and never reused
    cand = [r["extended"]["candidate"]["auroc"] for r in rows if r.get("extended")]
    summary = {
        "bar": BAR, "seeds": [r["seed"] for r in rows], "runs": rows,
        "extended_candidate_auroc_mean": round(statistics.fmean(cand), 4) if cand else None,
        "extended_candidate_auroc_sd": round(statistics.pstdev(cand), 4) if len(cand) > 1 else None,
        "runs_with_ci_low_at_or_above_bar": sum(1 for r in rows if r.get("extended") and r["extended"]["candidate"]["ci95"][0] >= BAR),
        "ladder_stage_requested": args.stage,
        "ladder_stage_reached_min_over_seeds": min((r["ladder_stage_reached"] or 0 for r in rows), default=0),
        "decision": "none: this study never promotes; the owner decides on the receipts",
    }
    (args.work_dir / "study_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "runs"}, indent=2))
    return 0 if cand else 1


if __name__ == "__main__":
    raise SystemExit(main())

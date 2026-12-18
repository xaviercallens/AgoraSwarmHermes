#!/usr/bin/env python3
"""Does more oracle-verified training data help the quantum scorer? Leave-families-out cross-validation.

Each verified pair is scored only while its problem family is held out. Condition A trains on the original DPO rows;
condition B adds the verified pairs of the other families. Both are scored on the same pairs, so the contrast is paired
and its 95 % CI resamples whole families. Exploratory, CPU-only, never promotes, never enters AureliaDB (F7).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agora_control.evaluation import cluster_bootstrap_auroc  # noqa: E402
from agora_control.loops.quantum_t4_campaign import (  # noqa: E402
    HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS,
    _train_and_eval_ker_v0_quantum_scorer,
)
from agora_control.verified.pairs import read_jsonl  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dpo", type=Path, required=True)
    ap.add_argument("--pairs", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True, help="new JSON file (must not exist)")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--steps", type=int, default=24)
    args = ap.parse_args()
    if args.out.exists():
        raise SystemExit(f"{args.out} exists: results are never overwritten")
    dpo = [json.loads(line) for line in args.dpo.read_text(encoding="utf-8").splitlines() if line.strip()]
    pairs = read_jsonl(args.pairs)
    families = sorted({p["cluster"] for p in pairs})
    fold_of = {f: i % args.folds for i, f in enumerate(families)}
    original = list(HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS)
    per_seed = []
    for seed in args.seeds:
        scores: dict[str, dict[str, list]] = {"baseline": {}, "more_data": {}}
        for fold in range(args.folds):
            test = [p for p in pairs if fold_of[p["cluster"]] == fold]
            train = [p for p in pairs if fold_of[p["cluster"]] != fold]
            extra_rows = [{"prompt": p["prompt"], "chosen": p["positive"], "rejected": p["negative"]} for p in train]
            for cond, rows in (("baseline", dpo), ("more_data", dpo + extra_rows)):
                out = _train_and_eval_ker_v0_quantum_scorer(
                    rows, original, use_cuda=False, safe_cuda_fraction=0.2, steps=args.steps, seed=seed, extra_pairs=test)
                for arm, sc in out["extended_held_out"]["extra_pair_scores"].items():
                    scores[cond].setdefault(arm, []).extend(sc)
        order = [p["cluster"] for fold in range(args.folds) for p in pairs if fold_of[p["cluster"]] == fold]
        res = cluster_bootstrap_auroc(
            {"baseline": scores["baseline"]["candidate"], "more_data": scores["more_data"]["candidate"],
             "control_more_data": scores["more_data"]["control"]},
            order, contrasts=(("more_data", "baseline"), ("more_data", "control_more_data")), seed=seed)
        per_seed.append({"seed": seed, **res})
        print(json.dumps({"seed": seed, "arms": res["arms"], "contrasts": res["contrasts"]}))
    args.out.write_text(json.dumps({"folds": args.folds, "n_pairs": len(pairs), "n_families": len(families),
                                    "note": "exploratory; CPU-only; not promotion evidence", "per_seed": per_seed}, indent=2) + "\n",
                        encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

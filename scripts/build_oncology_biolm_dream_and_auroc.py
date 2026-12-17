#!/usr/bin/env python3
"""Build split-isolated Lesson-I4 Dream JSONL datasets and sealed audit receipt for Oncology JEPA-BioLM."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agora_control.integrations.oncology_biolm_catalog import (  # noqa: E402
    export_oncology_lesson_i4_dream_rows,
)


def _merge_unique_jsonl(target_path: Path, rows: Sequence[dict[str, Any]]) -> int:
    existing: dict[str, dict[str, Any]] = {}
    if target_path.is_file():
        for raw in target_path.read_text(encoding="utf-8").splitlines():
            if raw.strip():
                obj = json.loads(raw)
                existing[str(obj["id"])] = obj
    for row in rows:
        existing[str(row["id"])] = row
    target_path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(json.dumps(existing[k], ensure_ascii=False) for k in sorted(existing)) + "\n"
    target_path.write_text(body, encoding="utf-8")
    return len(existing)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--b2-json", type=Path, default=None, help="Optional extra HiveMind B2 tasks JSON to ingest")
    parser.add_argument("--dream-dir", type=Path, default=None, help="Optional Disk-2 Dream JSONL dir to merge into")
    parser.add_argument(
        "--merge-shared-dream",
        action="store_true",
        help="Also merge train-only BioLM rows into shared lora_sft_jepa_x / rl_dpo_cascade_pairs / rl_grpo_verifier_groups",
    )
    parser.add_argument("--out", type=Path, default=None, help="Optional output path for sealed JSON report")
    args = parser.parse_args(argv)

    bundle = export_oncology_lesson_i4_dream_rows(external_b2_json=args.b2_json)
    merged_counts: dict[str, int] = {}
    if args.dream_dir is not None:
        merged_counts = {
            "lora_sft_biolm": _merge_unique_jsonl(args.dream_dir / "lora_sft_biolm.jsonl", bundle["sft_rows"]),
            "rl_dpo_biolm_pairs": _merge_unique_jsonl(args.dream_dir / "rl_dpo_biolm_pairs.jsonl", bundle["dpo_rows"]),
            "rl_grpo_biolm_groups": _merge_unique_jsonl(
                args.dream_dir / "rl_grpo_biolm_groups.jsonl", bundle["grpo_rows"]
            ),
        }
        if args.merge_shared_dream:
            merged_counts["lora_sft_jepa_x"] = _merge_unique_jsonl(
                args.dream_dir / "lora_sft_jepa_x.jsonl", bundle["sft_rows"]
            )
            merged_counts["rl_dpo_cascade_pairs"] = _merge_unique_jsonl(
                args.dream_dir / "rl_dpo_cascade_pairs.jsonl", bundle["dpo_rows"]
            )
            merged_counts["rl_grpo_verifier_groups"] = _merge_unique_jsonl(
                args.dream_dir / "rl_grpo_verifier_groups.jsonl", bundle["grpo_rows"]
            )

    report: dict[str, Any] = {
        "schema": "agora.oncology_biolm_36pair_dream/1.0",
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_repository": "xaviercallens/SocrateAI-Scientific-Oncology-Epigenetics",
        "hivemind_b2_tasks_sha256": bundle["hivemind_b2_tasks_sha256"],
        "contamination_cutoff_commit": bundle["contamination_cutoff_commit"],
        "catalog_audit": bundle["catalog_audit"],
        "catalog_pairs": bundle["catalog_pairs"],
        "external_tasks_added": bundle["external_tasks_added"],
        "exported_row_counts": {
            "sft_positive_only_train": len(bundle["sft_rows"]),
            "dpo_pairs_train": len(bundle["dpo_rows"]),
            "grpo_groups_train": len(bundle["grpo_rows"]),
            "heldout_eval_pairs": len(bundle["heldout_eval_pairs"]),
        },
        "merged_dream_counts": merged_counts,
    }
    report["sha256"] = hashlib.sha256(json.dumps(report, sort_keys=True).encode("utf-8")).hexdigest()
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return int(bundle["catalog_audit"]["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())

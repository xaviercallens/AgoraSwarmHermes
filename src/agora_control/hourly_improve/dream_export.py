"""Training rows for the night dream, from the hourly loop's real attempts.

* an answer that passed every gate becomes a supervised example (prompt -> answer) for the junior;
* on the same finding, a passing answer and a failing one become a preference pair (chosen, rejected).

The gates decided, not a model, and the tier written is `C` (deterministic gates, no proof). Rows are appended once (by `scenario_id`) to the dream
datasets that the night worker reads, after the overnight wave has rebuilt them.  Attempts without a saved prompt (before 28 Dec 2026) are skipped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agora_control.hourly_improve.ledger import Ledger

SFT_FILE, DPO_FILE = "lora_sft_gwaya.jsonl", "rl_dpo_cascade_pairs.jsonl"


def _existing_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    out = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.add(json.loads(line).get("scenario_id", ""))
        except json.JSONDecodeError:
            continue
    return out


def rows_from_ledger(state_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    sft: list[dict[str, Any]] = []
    dpo: list[dict[str, Any]] = []
    for rec in Ledger(state_dir).rows("attempt"):
        draws = rec.get("draws") or []
        prompt_file = state_dir / "runs" / str(rec.get("run_id")) / f"{rec.get('attempt_id')}-prompt.json"
        if rec.get("dry_run") or not draws or not prompt_file.exists():
            continue
        saved = json.loads(prompt_file.read_text(encoding="utf-8"))
        answers = saved.get("answers") or []
        ok = [answers[d["draw"]] for d in draws if d.get("ok") and d["draw"] < len(answers)]
        bad = [answers[d["draw"]] for d in draws if not d.get("ok") and d["draw"] < len(answers)]
        base = {"domain": "python", "difficulty": "simple", "epistemic_tier": "C", "source": "agora_hourly_improve", "repo": rec["repo"],
                "finding": (rec.get("finding") or {}).get("code"), "merged_pr": rec.get("pr_url")}
        for i, answer in enumerate(ok):
            sft.append({"scenario_id": f"hourly-{rec['attempt_id']}-ok{i}", **base, "sub_role": "maintenance_edit",
                        "messages": [{"role": "system", "content": saved["system"]}, {"role": "user", "content": saved["user"]}, {"role": "assistant", "content": answer}],
                        "target_adapter": "gwaya_3b_repair_p0_lora"})
        if ok and bad:
            dpo.append({"scenario_id": f"hourly-{rec['attempt_id']}-pair", **base, "sub_role": "maintenance_dpo", "rejected_family": "gwaya", "chosen_family": "gwaya",
                        "reward_margin": 1.0, "prompt": saved["user"], "chosen": ok[0], "rejected": bad[0]})
    return sft, dpo


def export(state_dir: Path, dream_dir: Path) -> dict[str, int]:
    """Append the rows not already there. Returns how many were added to each file."""
    sft, dpo = rows_from_ledger(state_dir)
    added = {}
    for name, rows in ((SFT_FILE, sft), (DPO_FILE, dpo)):
        path = dream_dir / name
        have = _existing_ids(path)
        new = [r for r in rows if r["scenario_id"] not in have]
        if new:
            with path.open("a", encoding="utf-8") as f:
                for r in new:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
        added[name] = len(new)
    return added

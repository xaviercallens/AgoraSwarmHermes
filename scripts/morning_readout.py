"""Cron 07:00 UTC (goal G6): read last night's queue and write MORNING_SUMMARY.md. Read-only except one thing:
an adapter whose receipt says promote=true gets a link verified_runs/promoted/<arm>_latest (LL-23). The dream-phase
pointers in nightly/checkpoints/promoted_latest are never touched here."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path("/mnt/disks/disk-socrateai-local-1/agora_control/verified_runs")


def summarise(q: Path, promoted_dir: Path) -> list[str]:
    lines = [f"# Night {q.name}", ""]
    log = q / "queue.log"
    lines += ["## Queue", *(f"- {x}" for x in log.read_text().splitlines()[-14:])] if log.exists() else ["- no queue.log"]
    for arm in ("gwaya", "jepa-x", "jepa-x2-gguf"):
        rep = q / arm / "report.json"
        if not rep.exists():
            lines += ["", f"## {arm}: no report"]
            continue
        r = json.loads(rep.read_text())
        lines += ["", f"## {arm}", f"- base {r.get('base')}", f"- base+repair {r.get('base_with_repair')}"]
        best = None
        for e in r.get("rounds", []):
            vb, vc = e.get("vs_base", {}), e.get("vs_control", {})
            vtm = e.get("verified_train_metrics") or {}
            reg_suffix = ""
            if vtm:
                es = vtm.get("early_stopping") or {}
                reg_suffix = (
                    f", kl_beta {vtm.get('kl_beta')}, mean_kl {vtm.get('mean_train_kl')}, "
                    f"steps {vtm.get('steps_ran')}, early_stop {es.get('stopped_early', False)}"
                )
            lines.append(
                f"- {e.get('config', e.get('round'))}: vs base {vb.get('gain')} [{vb.get('ci95_low')}, {vb.get('ci95_high')}], "
                f"vs control {vc.get('gain')}; rule {e.get('promote_rule', 'n/a')}, proven_better {e.get('proven_better')}{reg_suffix}"
            )
            if e.get("promote") and (best is None or vb.get("gain", -1) > best[1]):
                best = (e.get("config", e.get("round")), vb.get("gain", -1))
        if best is not None:
            adapter = q / arm / f"adapter_{str(best[0]).replace(':', '_')}"
            if adapter.is_dir():
                promoted_dir.mkdir(parents=True, exist_ok=True)
                link = promoted_dir / f"{arm}_latest"
                tmp = promoted_dir / f".{arm}_latest.tmp"
                if tmp.is_symlink():
                    tmp.unlink()
                tmp.symlink_to(adapter)
                tmp.replace(link)
                lines.append(f"- PROMOTED: {link} -> {adapter}")
    return lines


def main() -> int:
    nights = sorted(p for p in ROOT.glob("night_v2_2*") if p.is_dir())
    if not nights:
        print("no night directory")
        return 1
    q = Path(sys.argv[1]) if len(sys.argv) > 1 else nights[-1]
    text = "\n".join(summarise(q, ROOT / "promoted")) + "\n"
    (q / "MORNING_SUMMARY.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

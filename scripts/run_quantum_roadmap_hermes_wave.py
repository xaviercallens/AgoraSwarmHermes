#!/usr/bin/env python3
"""Standalone Agora-Hermes Quantum Roadmap 2h Wave Orchestrator CLI (`G0`, `G1`, `G2`, `G3`, `G4`, `G5`)."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from agora_control.doctor import run_doctor  # noqa: E402
from agora_control.loops.quantum_roadmap_orchestrator import (  # noqa: E402
    audit_quantum_roadmap_queue,
    build_quantum_wave_dispatch_plan,
    sync_quantum_roadmap_to_wiki,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--quantum-repo",
        type=Path,
        default=Path("/mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing"),
        help="Path to SocrateAI-Scientific-QuantumComputing checkout",
    )
    parser.add_argument("--mode", choices=("audit", "plan", "sync-wiki"), default="plan")
    parser.add_argument("--free-vram-mib", type=int, default=None, help="Override observed Tesla T4 free VRAM MiB")
    parser.add_argument("--disk2-root", type=Path, default=Path("/mnt/disks/disk-socrateai-local-1/agora_control"))
    parser.add_argument("--wiki-root", type=Path, default=None, help="Target Second Brain wiki root for --mode sync-wiki")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON receipt path")
    args = parser.parse_args(argv)

    if args.mode == "audit":
        rep = audit_quantum_roadmap_queue(args.quantum_repo)
        payload = asdict(rep)
        rc = rep.exit_code
    elif args.mode == "plan":
        free_mib = args.free_vram_mib
        if free_mib is None:
            doc = run_doctor()
            free_mib = int(doc.t4_vram_free_mib or 0)
        payload = build_quantum_wave_dispatch_plan(
            args.quantum_repo,
            free_vram_mib=free_mib,
            disk2_root=args.disk2_root,
        )
        rc = int(payload["exit_code"])
    else:
        wiki_dir = args.wiki_root or (args.disk2_root / "wiki")
        payload = sync_quantum_roadmap_to_wiki(args.quantum_repo, wiki_dir)
        rc = 0 if payload["status"] == "pass" else 1

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

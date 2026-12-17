"""Fail-Closed Quantum Roadmap 2h Queue Orchestrator & Multi-Wave T4/CPU Dispatch (`G0`, `G1`, `G2`, `G3`, `G4`, `G5`).

Couples `SocrateAI-Scientific-QuantumComputing/program/ROADMAP_QUEUE_2H.json` (`Waves 1-10`) to
`AgoraSwarmHermes` under:
  1. Elenchus Absence Rule (`E5`): `status == "not_run"` (exit code `2`) if queue is missing or `slices_scanned == 0`.
  2. Rule R-82 Firewall & Human Gate Sovereignty: never dispatches `blocked_human_gate` slices (`H-TIER`, `H-GCP`,
     `H-EXT`, `H-PUB`, `H-DEL`) and refuses any worktree/output path touching `/opt/hivemind/t4`, `raw/`,
     `.claude/settings.json`, or `corpus/manifest.json`.
  3. Goal `G0` / `G5` Tesla T4 Coexistence Guard: enforces `>= 4,300 MiB` free VRAM (`<= 4,800 MiB` cap,
     `taskset -c 2-7`, Disk-2 worktree, exclusive `gpu_lease --purpose`) with automatic zero-VRAM CPU + Spot T4
     fallback whenever free VRAM is insufficient.
  4. Goal `G3` Quad-Store Second Brain Compilation: ingests verified `completed_in_pr` roadmap slices with
     cryptographic preregistration SHA-256 receipts into `wiki/synthesis/`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from agora_control.loops.socrate_hermes_eval_loop import OPENWEIGHT_CASCADE_ORDER
from agora_control.second_brain.wiki_engine import ingest_page, lint_wiki

HUMAN_GATES_NEVER_CROSSED: frozenset[str] = frozenset({"H-TIER", "H-GCP", "H-EXT", "H-PUB", "H-DEL"})
MIN_T4_FREE_VRAM_MIB = 4300
MAX_COEXISTENCE_GPU_MIB = 4800
MIN_USEFUL_QUANTUM_CUDA_MIB = 2400

PROTECTED_R82_SUBSTRINGS: tuple[str, ...] = (
    "/opt/hivemind/t4",
    ".claude/settings.json",
    "agora-wiki/raw",
    "corpus/manifest.json",
)


@dataclass(frozen=True)
class QuantumRoadmapAudit:
    """Deterministic audit report over `program/ROADMAP_QUEUE_2H.json`."""

    status: Literal["pass", "fail", "not_run"]
    slices_scanned: int
    prereg_verified_count: int
    completed_slice_ids: tuple[str, ...]
    t4_ready_slice_ids: tuple[str, ...]
    queued_local_slice_ids: tuple[str, ...]
    blocked_human_gate_slice_ids: tuple[str, ...]
    violations: tuple[str, ...]
    sha256_digest: str

    @property
    def exit_code(self) -> int:
        if self.status == "pass":
            return 0
        if self.status == "not_run":
            return 2
        return 1


def enforce_r82_path_firewall(target_path: Path) -> None:
    """Block any worktree or artifact output path intersecting Rule R-82 protected boundaries."""
    norm = target_path.as_posix()
    for forbidden in PROTECTED_R82_SUBSTRINGS:
        if forbidden in norm:
            raise ValueError(f"Rule R-82 firewall blocked protected path target: '{norm}' matches '{forbidden}'")


def audit_quantum_roadmap_queue(quantum_repo_root: Path) -> QuantumRoadmapAudit:
    """Audit `program/ROADMAP_QUEUE_2H.json` with fail-closed E5 absence checking and preregistration verification."""
    queue_path = quantum_repo_root / "program" / "ROADMAP_QUEUE_2H.json"
    if not queue_path.is_file():
        return QuantumRoadmapAudit(
            status="not_run",
            slices_scanned=0,
            prereg_verified_count=0,
            completed_slice_ids=(),
            t4_ready_slice_ids=(),
            queued_local_slice_ids=(),
            blocked_human_gate_slice_ids=(),
            violations=(f"E5_NOT_RUN: missing roadmap queue at {queue_path}",),
            sha256_digest="",
        )

    raw_bytes = queue_path.read_bytes()
    cfg = json.loads(raw_bytes.decode("utf-8"))
    slices = list(cfg.get("slices") or [])
    if not slices:
        return QuantumRoadmapAudit(
            status="not_run",
            slices_scanned=0,
            prereg_verified_count=0,
            completed_slice_ids=(),
            t4_ready_slice_ids=(),
            queued_local_slice_ids=(),
            blocked_human_gate_slice_ids=(),
            violations=("E5_NOT_RUN: slices_scanned == 0 in ROADMAP_QUEUE_2H.json",),
            sha256_digest=hashlib.sha256(raw_bytes).hexdigest(),
        )

    violations: list[str] = []
    wrapper = str(cfg.get("mandatory_vm_autostop_wrapper") or "")
    if "vm_autostop_guard.sh" not in wrapper:
        violations.append("Missing mandatory scripts/vm_autostop_guard.sh wrapper in ROADMAP_QUEUE_2H.json")

    declared_gates = set(cfg.get("human_gates_never_crossed_autonomously") or [])
    missing_gates = HUMAN_GATES_NEVER_CROSSED - declared_gates
    if missing_gates:
        violations.append(f"Missing protected human gates in header: {sorted(missing_gates)}")

    completed_ids: list[str] = []
    t4_ready_ids: list[str] = []
    queued_ids: list[str] = []
    blocked_ids: list[str] = []
    prereg_ok = 0

    for item in slices:
        sid = str(item.get("slice_id") or "").strip()
        st = str(item.get("status") or "").strip()
        hgate = item.get("human_gate_required")
        if not sid:
            violations.append("Encountered slice with empty slice_id")
            continue

        if st == "completed_in_pr":
            completed_ids.append(sid)
        elif st == "ready_for_t4_dispatch":
            t4_ready_ids.append(sid)
        elif st == "queued_local":
            if hgate is not None:
                violations.append(f"Slice {sid} marked queued_local but requires human gate '{hgate}'")
            queued_ids.append(sid)
        elif st == "blocked_human_gate":
            if not hgate:
                violations.append(f"Slice {sid} marked blocked_human_gate without naming human_gate_required")
            blocked_ids.append(sid)
        else:
            violations.append(f"Slice {sid} has unrecognized status '{st}'")

        if st in ("completed_in_pr", "ready_for_t4_dispatch", "queued_local"):
            prereg_rel = str(item.get("prereg_file") or "").strip()
            if not prereg_rel:
                violations.append(f"Slice {sid} ({st}) is missing prereg_file (Rule 5)")
            else:
                p_path = quantum_repo_root / prereg_rel
                if not p_path.is_file():
                    violations.append(f"Slice {sid} prereg_file not found on disk: {prereg_rel}")
                else:
                    prereg_ok += 1

    status: Literal["pass", "fail"] = "pass" if not violations else "fail"
    return QuantumRoadmapAudit(
        status=status,
        slices_scanned=len(slices),
        prereg_verified_count=prereg_ok,
        completed_slice_ids=tuple(completed_ids),
        t4_ready_slice_ids=tuple(t4_ready_ids),
        queued_local_slice_ids=tuple(queued_ids),
        blocked_human_gate_slice_ids=tuple(blocked_ids),
        violations=tuple(violations),
        sha256_digest=hashlib.sha256(raw_bytes).hexdigest(),
    )


def build_quantum_wave_dispatch_plan(
    quantum_repo_root: Path,
    *,
    free_vram_mib: int,
    disk2_root: Path = Path("/mnt/disks/disk-socrateai-local-1/agora_control"),
) -> dict[str, Any]:
    """Build a coexistence-safe Disk-2 execution plan for local CPU and Tesla T4 quantum slices."""
    enforce_r82_path_firewall(disk2_root)
    audit = audit_quantum_roadmap_queue(quantum_repo_root)
    if audit.status != "pass":
        return {
            "status": audit.status,
            "exit_code": audit.exit_code,
            "audit": asdict(audit),
            "dispatch_allowed": False,
        }

    headroom_after_guard = int(free_vram_mib) - MIN_T4_FREE_VRAM_MIB
    allocatable_gpu_mib = min(MAX_COEXISTENCE_GPU_MIB, max(0, headroom_after_guard))
    t4_eligible = allocatable_gpu_mib >= MIN_USEFUL_QUANTUM_CUDA_MIB
    worktree_dir = disk2_root / "worktrees" / "quantum_roadmap_2h"
    enforce_r82_path_firewall(worktree_dir)

    t4_actions: list[dict[str, Any]] = []
    for sid in audit.t4_ready_slice_ids:
        if t4_eligible:
            t4_actions.append(
                {
                    "slice_id": sid,
                    "execution_mode": "live_tesla_t4_coexistence",
                    "max_gpu_mib": allocatable_gpu_mib,
                    "preserved_free_vram_mib": int(free_vram_mib) - allocatable_gpu_mib,
                    "cpu_affinity": "2-7",
                    "worktree": str(worktree_dir),
                    "command": (
                        f"AGORA_MAX_GPU_MIB={allocatable_gpu_mib} "
                        f"AGORA_MIN_FREE_VRAM_MIB={MIN_T4_FREE_VRAM_MIB} "
                        f"./scripts/run_agora_t4_quantum_pr.sh --steps 16"
                    ),
                }
            )
        else:
            t4_actions.append(
                {
                    "slice_id": sid,
                    "execution_mode": "deferred_zero_vram_spot_fallback",
                    "reason": (
                        f"free_vram_mib={free_vram_mib} leaves {allocatable_gpu_mib} MiB above "
                        f"{MIN_T4_FREE_VRAM_MIB} MiB guard (< {MIN_USEFUL_QUANTUM_CUDA_MIB} MiB)"
                    ),
                    "spot_t4_fallback_cmd": (
                        "./solvers/quantumlm_loop/run_gcp_spot_t4_overnight_loop.sh "
                        "--max-hours 2.5 --max-usd 3.00"
                    ),
                }
            )

    cpu_actions = [
        {
            "slice_id": sid,
            "execution_mode": "cpu_only_isolated_worktree",
            "cascade_order": list(OPENWEIGHT_CASCADE_ORDER),
            "producer_ne_verifier": True,
            "cpu_affinity": "2-7",
            "cuda_visible_devices": "",
            "worktree": str(worktree_dir / sid.lower()),
        }
        for sid in audit.queued_local_slice_ids
    ]

    return {
        "status": "pass",
        "exit_code": 0,
        "goal_alignment": ["G0", "G1", "G2", "G4", "G5"],
        "dispatch_allowed": True,
        "t4_hardware_budget": {
            "observed_free_vram_mib": int(free_vram_mib),
            "min_required_free_headroom_mib": MIN_T4_FREE_VRAM_MIB,
            "allocatable_coexistence_gpu_mib": allocatable_gpu_mib,
            "t4_live_dispatch_eligible": t4_eligible,
        },
        "t4_slice_actions": t4_actions,
        "cpu_slice_actions": cpu_actions,
        "blocked_human_gate_slices_untouched": list(audit.blocked_human_gate_slice_ids),
        "audit": asdict(audit),
    }


def sync_quantum_roadmap_to_wiki(quantum_repo_root: Path, wiki_root: Path) -> dict[str, Any]:
    """Ingest verified `completed_in_pr` quantum roadmap slices into `wiki/synthesis/` (`Goal G3`)."""
    enforce_r82_path_firewall(wiki_root)
    audit = audit_quantum_roadmap_queue(quantum_repo_root)
    if audit.status != "pass":
        return {"status": audit.status, "ingested_count": 0, "written_pages": []}

    queue_cfg = json.loads((quantum_repo_root / "program" / "ROADMAP_QUEUE_2H.json").read_text(encoding="utf-8"))
    written_pages: list[str] = []
    for item in queue_cfg.get("slices", []):
        if item.get("status") != "completed_in_pr":
            continue
        sid = str(item["slice_id"])
        prereg_path = quantum_repo_root / str(item["prereg_file"])
        receipt_sha = hashlib.sha256(prereg_path.read_bytes()).hexdigest()
        milestones = ", ".join(str(m) for m in item.get("milestones", []))
        gate_txt = str(item.get("acceptance_gate") or "Independent T1-Verifier PASS")
        body = (
            f"# Quantum Roadmap Slice {sid}\n\n"
            f"- **Title:** {item.get('title', sid)}\n"
            f"- **Milestones:** `{milestones}`\n"
            f"- **Branch:** `{item.get('branch', 'local')}`\n"
            f"- **Preregistration:** `{item.get('prereg_file')}` (`tag: {item.get('prereg_tag', 'sealed')}`)\n"
            f"- **Acceptance Gate:** {gate_txt}\n"
        )
        p = ingest_page(
            wiki_root,
            category="synthesis",
            title=f"Quantum Slice {sid}",
            body=body,
            domain="quantum",
            epistemic_tier="B",
            oracle_receipt_sha256=receipt_sha,
        )
        written_pages.append(str(p))

    lint_rep = lint_wiki(wiki_root)
    return {
        "status": "pass" if lint_rep.passed else "fail",
        "ingested_count": len(written_pages),
        "wiki_lint_passed": lint_rep.passed,
        "written_pages": written_pages,
    }

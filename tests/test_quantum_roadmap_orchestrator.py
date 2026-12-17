"""Unit & live-integration tests for `quantum_roadmap_orchestrator.py` and `run_quantum_roadmap_hermes_wave.py`."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import pytest

from agora_control.loops.quantum_roadmap_orchestrator import (
    audit_quantum_roadmap_queue,
    build_quantum_wave_dispatch_plan,
    enforce_r82_path_firewall,
    sync_quantum_roadmap_to_wiki,
)


def _write_synthetic_quantum_repo(root: Path, *, include_prereg: bool = True, bad_gate: bool = False) -> Path:
    (root / "program").mkdir(parents=True, exist_ok=True)
    (root / "prereg").mkdir(parents=True, exist_ok=True)
    if include_prereg:
        (root / "prereg" / "QC2-P7.json").write_text('{"experiment_id": "QC2-P7"}\n', encoding="utf-8")
        (root / "prereg" / "QC3-W5.json").write_text('{"experiment_id": "QC3-W5"}\n', encoding="utf-8")
        (root / "prereg" / "QC2-NEXT.json").write_text('{"experiment_id": "QC2-NEXT"}\n', encoding="utf-8")

    cfg = {
        "cadence": "every_2_hours",
        "human_gates_never_crossed_autonomously": ["H-TIER", "H-GCP", "H-EXT", "H-PUB"]
        if bad_gate
        else ["H-TIER", "H-GCP", "H-EXT", "H-PUB", "H-DEL"],
        "mandatory_vm_autostop_wrapper": "scripts/vm_autostop_guard.sh --role cpu",
        "slices": [
            {
                "slice_id": "QC2-P7",
                "milestones": ["Q2-19"],
                "title": "Complete 9/9 Official Felis Samples",
                "prereg_file": "prereg/QC2-P7.json",
                "prereg_tag": "prereg/qc2-P7",
                "branch": "wave9/felis-9of9",
                "human_gate_required": None,
                "acceptance_gate": "9/9 PASS",
                "status": "completed_in_pr",
            },
            {
                "slice_id": "QC3-T4-Q1",
                "milestones": ["Q3-03", "Q3-04"],
                "title": "Coexistence Tesla T4 ker(V_0) Run",
                "prereg_file": "prereg/QC3-W5.json",
                "prereg_tag": "prereg/qc3-W5",
                "human_gate_required": "H-GCP",
                "status": "ready_for_t4_dispatch",
            },
            {
                "slice_id": "QC2-NEXT",
                "milestones": ["Q2-21"],
                "title": "Local CPU Follow-Up Slice",
                "prereg_file": "prereg/QC2-NEXT.json",
                "human_gate_required": None,
                "status": "queued_local",
            },
            {
                "slice_id": "QC4-BOSON4-OUTREACH",
                "milestones": ["Q4-08"],
                "title": "External Boson 4 & Outreach",
                "human_gate_required": "H-EXT + H-PUB",
                "status": "blocked_human_gate",
            },
        ],
    }
    (root / "program" / "ROADMAP_QUEUE_2H.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return root


def test_e5_not_run_on_missing_or_empty_queue(tmp_path: Path) -> None:
    rep_missing = audit_quantum_roadmap_queue(tmp_path / "nonexistent")
    assert rep_missing.status == "not_run"
    assert rep_missing.exit_code == 2

    empty_repo = tmp_path / "empty_q"
    (empty_repo / "program").mkdir(parents=True)
    (empty_repo / "program" / "ROADMAP_QUEUE_2H.json").write_text('{"slices": []}\n', encoding="utf-8")
    rep_empty = audit_quantum_roadmap_queue(empty_repo)
    assert rep_empty.status == "not_run"
    assert rep_empty.exit_code == 2

    plan_empty = build_quantum_wave_dispatch_plan(empty_repo, free_vram_mib=10000, disk2_root=tmp_path / "d2")
    assert plan_empty["dispatch_allowed"] is False
    assert plan_empty["exit_code"] == 2
    assert sync_quantum_roadmap_to_wiki(empty_repo, tmp_path / "wiki")["ingested_count"] == 0


def test_fail_closed_violations_and_r82_firewall(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Rule R-82"):
        enforce_r82_path_firewall(Path("/opt/hivemind/t4/work"))
    with pytest.raises(ValueError, match="Rule R-82"):
        enforce_r82_path_firewall(Path("/tmp/agora-wiki/raw/page.md"))

    bad_repo = _write_synthetic_quantum_repo(tmp_path / "bad_q", include_prereg=False, bad_gate=True)
    cfg = json.loads((bad_repo / "program" / "ROADMAP_QUEUE_2H.json").read_text(encoding="utf-8"))
    cfg["mandatory_vm_autostop_wrapper"] = "none"
    cfg["slices"].extend(
        [
            {"slice_id": "", "status": "queued_local"},
            {"slice_id": "BAD-Q", "status": "queued_local", "human_gate_required": "H-EXT", "prereg_file": ""},
            {"slice_id": "BAD-B", "status": "blocked_human_gate", "human_gate_required": None},
            {"slice_id": "BAD-S", "status": "unknown_state", "prereg_file": "prereg/missing.json"},
        ]
    )
    (bad_repo / "program" / "ROADMAP_QUEUE_2H.json").write_text(json.dumps(cfg), encoding="utf-8")
    rep = audit_quantum_roadmap_queue(bad_repo)
    assert rep.status == "fail"
    assert rep.exit_code == 1
    assert len(rep.violations) >= 5


def test_dispatch_plan_coexistence_vram_and_wiki_sync(tmp_path: Path) -> None:
    q_repo = _write_synthetic_quantum_repo(tmp_path / "good_q")

    # 1. Live free VRAM = 10,071 MiB (matching AgoraSwarmHermes Tesla T4) -> caps at 4,800 MiB preserving >= 4,300 MiB
    plan_hi = build_quantum_wave_dispatch_plan(q_repo, free_vram_mib=10071, disk2_root=tmp_path / "disk2")
    assert plan_hi["status"] == "pass"
    assert plan_hi["t4_hardware_budget"]["allocatable_coexistence_gpu_mib"] == 4800
    assert plan_hi["t4_hardware_budget"]["t4_live_dispatch_eligible"] is True
    assert plan_hi["t4_slice_actions"][0]["execution_mode"] == "live_tesla_t4_coexistence"
    assert plan_hi["t4_slice_actions"][0]["preserved_free_vram_mib"] == 10071 - 4800 >= 4300
    assert plan_hi["cpu_slice_actions"][0]["slice_id"] == "QC2-NEXT"
    assert plan_hi["blocked_human_gate_slices_untouched"] == ["QC4-BOSON4-OUTREACH"]

    # 2. Low free VRAM = 5,200 MiB -> leaves only 900 MiB above 4,300 MiB guard -> defers to Spot T4 fallback
    plan_lo = build_quantum_wave_dispatch_plan(q_repo, free_vram_mib=5200, disk2_root=tmp_path / "disk2")
    assert plan_lo["t4_hardware_budget"]["t4_live_dispatch_eligible"] is False
    assert plan_lo["t4_slice_actions"][0]["execution_mode"] == "deferred_zero_vram_spot_fallback"

    # 3. Second Brain Wiki ingestion & /second-brain-lint clean check
    wiki_res = sync_quantum_roadmap_to_wiki(q_repo, tmp_path / "wiki")
    assert wiki_res["status"] == "pass"
    assert wiki_res["wiki_lint_passed"] is True
    assert wiki_res["ingested_count"] == 1


def test_cli_script_and_live_quantum_repo_if_present(tmp_path: Path) -> None:
    q_repo = _write_synthetic_quantum_repo(tmp_path / "cli_q")
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "run_quantum_roadmap_hermes_wave.py"
    spec = importlib.util.spec_from_file_location("run_quantum_roadmap_hermes_wave", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    out_audit = tmp_path / "audit.json"
    assert mod.main(["--quantum-repo", str(q_repo), "--mode", "audit", "--out", str(out_audit)]) == 0
    assert json.loads(out_audit.read_text(encoding="utf-8"))["status"] == "pass"

    assert (
        mod.main(
            [
                "--quantum-repo",
                str(q_repo),
                "--mode",
                "plan",
                "--free-vram-mib",
                "10071",
                "--disk2-root",
                str(tmp_path / "d2"),
            ]
        )
        == 0
    )
    assert (
        mod.main(
            [
                "--quantum-repo",
                str(q_repo),
                "--mode",
                "sync-wiki",
                "--wiki-root",
                str(tmp_path / "w_cli"),
            ]
        )
        == 0
    )

    live_repo = Path("/home/antigravity/xaviercallens/SocrateAI-Scientific-QuantumComputing")
    if (live_repo / "program" / "ROADMAP_QUEUE_2H.json").is_file():
        live_audit = audit_quantum_roadmap_queue(live_repo)
        assert live_audit.status == "pass"
        assert live_audit.slices_scanned >= 9

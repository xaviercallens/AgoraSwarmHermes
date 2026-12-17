"""Contract tests for the Oncology NBI Tesla T4 GPU & CPU/Mathlib resource demand manifest.

Written 2026-12-17 by Antigravity / Gemini. Not human-checked.
Feedback read: REV-2026-12-14-07. Research only; no clinical claim.
"""

from __future__ import annotations

from pathlib import Path
import re
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / "workflows" / "oncology_t4_gpu_demand_manifest.yaml"
DOC_PATH = REPO_ROOT / "docs" / "ONCOLOGY_T4_GPU_REQUIREMENTS_2026_12_17.md"

VALID_GOALS = {"G0", "G1", "G2", "G3", "G4", "G5"}
VALID_STATUSES = {"READY", "PAUSED_OWNER_GATED", "NOT_READY"}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

EXPECTED_DIGESTS = {
    "biolm_b2_tasks_sha256": "c3d6ea49770c994c1d6215a44e1ccf27958436c5dce22a94b5c420d0b6fcc3eb",
    "leanlm_oncology_168_sha256": "a6331eff9e1cf535cda9cb5cb60fc908346b6128dee71a6653d880614de6c0c2",
    "cellgemma_v2_probe_sha256": "f04c8de2d042b9fbfe0f41bbb73d9cd6bb156329685843134c76906c5eab250b",
    "verdict_arithmetic_lean_sha256": "0bbb53c3f1720142679702ea34b83808f976d50e106a1090d761d919111c28ff",
}


def _load_manifest() -> dict:
    assert MANIFEST_PATH.is_file(), f"missing manifest: {MANIFEST_PATH}"
    data = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _vram_admit(total_mib: int, floor_mib: int, used_mib: int, requested_mib: int) -> bool:
    """Mirror AgoraSpec.HardwareFinOpsNightly.vramAdmit."""
    return used_mib + requested_mib + floor_mib <= total_mib


def test_manifest_envelope_and_pinned_digests() -> None:
    data = _load_manifest()
    assert data["research_only"] is True
    assert data["human_checked"] is False
    assert (REPO_ROOT / data["companion_doc"]).is_file()
    assert DOC_PATH.is_file()

    env = data["hardware_envelope"]
    assert env["t4_total_vram_mib"] == 15360
    assert env["t4_min_free_headroom_mib"] == 4300
    assert env["t4_max_admitted_mib"] == 15360 - 4300
    assert env["bf16_allowed"] is False
    assert env["cloud_run_min_instances"] == 0
    assert env["finops_monthly_cap_usd"] <= 150.0
    assert env["incremental_monthly_cost_usd_p1_p2"] == 0.0
    assert "/opt/hivemind/t4/" in env["protected_read_only_prefixes"]

    digests = data["pinned_digests"]
    for key, expected in EXPECTED_DIGESTS.items():
        val = digests[key]
        assert SHA256_RE.match(val), f"malformed sha256 for {key}: {val}"
        assert val == expected


def test_workloads_vram_safety_goals_and_protected_paths() -> None:
    data = _load_manifest()
    env = data["hardware_envelope"]
    total = env["t4_total_vram_mib"]
    floor = env["t4_min_free_headroom_mib"]
    protected = tuple(env["protected_read_only_prefixes"])

    workloads = data["workloads"]
    assert len(workloads) == 8
    seen_ids: set[str] = set()
    doc_text = DOC_PATH.read_text(encoding="utf-8")

    for w in workloads:
        wid = w["workload_id"]
        assert wid not in seen_ids
        seen_ids.add(wid)
        assert wid in doc_text, f"{wid} missing from companion doc"

        assert w["status"] in VALID_STATUSES
        assert w["bf16_enabled"] is False, f"{wid} must keep BF16 disabled on T4 SM 7.5"
        assert w["goal_ids"] and set(w["goal_ids"]).issubset(VALID_GOALS)
        assert isinstance(w["kill_criterion"], str) and len(w["kill_criterion"].strip()) >= 20
        assert w["max_wall_seconds"] > 0

        for path in w["writes_to"]:
            assert not any(path.startswith(p) for p in protected), f"{wid} writes into protected prefix: {path}"

        admitted = _vram_admit(total, floor, 0, w["peak_vram_mib"])
        assert w["floor_4300_mib_compliant"] is admitted, (
            f"{wid}: floor_4300_mib_compliant={w['floor_4300_mib_compliant']} "
            f"disagrees with vramAdmit(0, {w['peak_vram_mib']})={admitted}"
        )

        if w["requires_gpu"]:
            assert w["requires_gpu_lease"] is True
        else:
            assert w["peak_vram_mib"] == 0
            assert w["start_free_vram_mib"] == 0

        if not w["floor_4300_mib_compliant"]:
            assert w["owner_approval_required"] is True
            assert w["status"] == "PAUSED_OWNER_GATED"


def test_cellgemma_vram_conflict_and_lean_targets_explicit() -> None:
    data = _load_manifest()
    by_id = {w["workload_id"]: w for w in data["workloads"]}

    for cg_id in ("onco-p3-cellgemma-16bit-v2", "onco-p3-cellgemma-latent-probe"):
        cg = by_id[cg_id]
        assert cg["floor_4300_mib_compliant"] is False
        assert cg["min_observed_free_vram_mib"] == 2973
        assert cg["peak_vram_mib"] == 15360 - 2973
        assert cg["sets_cellgemma_lock"] is True
        assert cg["four_bit_fidelity_r"] < cg["four_bit_fidelity_gate"]

    lean_job = by_id["onco-p2-lean4-gates-cpu"]
    assert lean_job["target_files"]["stale_reverify"] == ["lean/VerdictArithmetic.lean"]
    assert len(lean_job["target_files"]["uncovered_initial_gate"]) == 7

    orgacell = by_id["onco-p4-orgacell-gpu-phase2"]
    assert orgacell["status"] == "NOT_READY"

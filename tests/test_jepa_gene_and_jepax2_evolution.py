"""Contract tests for the JEPA-Gene (Plane A C2-DNA) & JEPA-X2 VICReg/LeJEPA evolution manifest.

Written 2026-12-26 by Antigravity / Gemini. Not human-checked.
Research only; zero clinical, diagnostic, prognostic, or therapeutic claim (Firewall F5).
"""

from __future__ import annotations

from pathlib import Path
import re
import yaml

from agora_control.integrations.oncology_nbi_contract import (
    BIOLM_B2_TASKS_SHA256,
    JEPA_GENE_SCAFFOLD_SHA256,
    LEANLM_ONCOLOGY_168_SHA256,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / "workflows" / "oncology_jepa_gene_and_jepax2_evolution_manifest.yaml"
DOC_PATH = REPO_ROOT / "docs" / "JEPA_GENE_AND_JEPA_X2_EVOLUTION_REQUEST_2026_12_26.md"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
VALID_GOALS = {"G0", "G1", "G2", "G3", "G4", "G5"}
VALID_STATUSES = {"READY", "PAUSED_OWNER_GATED"}


def _vram_admit(total_mib: int, floor_mib: int, used_mib: int, requested_mib: int) -> bool:
    return used_mib + requested_mib + floor_mib <= total_mib


def test_jepa_gene_and_jepax2_evolution_manifest_contract() -> None:
    assert MANIFEST_PATH.is_file()
    assert DOC_PATH.is_file()
    data = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))
    doc_text = DOC_PATH.read_text(encoding="utf-8")

    assert data["research_only"] is True
    assert data["human_checked"] is False
    assert (REPO_ROOT / data["companion_doc"]).is_file()

    digests = data["pinned_digests"]
    assert digests["jepa_gene_scaffold_sha256"] == JEPA_GENE_SCAFFOLD_SHA256
    assert digests["biolm_b2_tasks_sha256"] == BIOLM_B2_TASKS_SHA256
    assert digests["leanlm_oncology_168_sha256"] == LEANLM_ONCOLOGY_168_SHA256
    for val in digests.values():
        assert SHA256_RE.match(val)

    env = data["hardware_envelope"]
    total = env["t4_total_vram_mib"]
    floor = env["t4_min_free_headroom_mib"]
    wddm_cap = env["wddm_8gb_ceiling_mib"]
    assert total == 15360 and floor == 4300 and wddm_cap == 6656
    assert env["bf16_allowed"] is False
    assert env["incremental_monthly_cost_usd"] == 0.0
    assert env["infeasible_on_t4"][0]["decision"] == "REFUSED_ON_T4_DEFER_TO_G3"

    fw = data["nbi_firewall_invariants"]
    assert all(fw.values())

    workloads = data["workloads"]
    assert len(workloads) == 4
    by_id = {w["workload_id"]: w for w in workloads}
    protected = tuple(env["protected_read_only_prefixes"])

    for wid, w in by_id.items():
        assert wid in doc_text, f"{wid} missing from companion doc"
        assert w["status"] in VALID_STATUSES
        assert w["bf16_enabled"] is False
        assert set(w["goal_ids"]).issubset(VALID_GOALS)
        assert len(w["kill_criterion"].strip()) >= 20
        for path in w["writes_to"]:
            assert not any(path.startswith(p) for p in protected)
        admitted = _vram_admit(total, floor, 0, w["peak_vram_mib"])
        assert admitted is True and w["floor_4300_mib_compliant"] is True
        if w["requires_gpu"]:
            assert w["requires_gpu_lease"] is True
        else:
            assert w["peak_vram_mib"] == 0

    # Plane separation: JEPA-Gene is Plane A (C2-DNA); JEPA-X2 Axe 1 is Plane C (agent_tool).
    g1 = by_id["onco-p1b-jepa-gene-g1-frozen-probe"]
    assert g1["nbi_plane"] == "A" and g1["nbi_layer"] == "C2-DNA"
    assert g1["peak_vram_mib"] <= 500
    assert g1["clinical_variant_scoring_excluded"] is True
    assert set(g1["heldout_chromosomes"]) == {"chr20", "chr21", "chr22"}

    axe1 = by_id["hivemind-p1b-jepax2-vicreg-e17-t4"]
    assert axe1["nbi_plane"] == "C" and axe1["nbi_layer"] == "agent_tool"
    assert axe1["peak_vram_mib"] <= wddm_cap
    assert "E17_good_views" in axe1["target_gates"]

    g2 = by_id["onco-p2b-jepa-gene-g2-ntv3-8m-lora"]
    assert g2["status"] == "PAUSED_OWNER_GATED" and g2["owner_approval_required"] is True
    assert g2["peak_vram_mib"] <= wddm_cap

    lean_cpu = by_id["onco-p2c-lean4-dec2026-modules-cpu"]
    assert lean_cpu["requires_gpu"] is False
    assert "lean/JepaGeneInvariants.lean" in lean_cpu["target_files"]

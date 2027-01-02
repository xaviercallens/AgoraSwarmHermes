"""Tests for Module 7 (`AgoraSpec.MemoryContextVersionC`) end-to-end Lean 4 Tier A certification."""

from __future__ import annotations

import json
from pathlib import Path

from agora_control.elenchus_gate import CONSTRUCTIVE_LEAN_AXIOMS, qualify_epistemic_tier, run_gate_on_files
from agora_control.integrations.lean4_certificate import verify_lean4_certificate


EXPECTED_VERSION_C_THEOREMS = (
    "AgoraSpec.MemoryContextVersionC.runux_single_writer_step",
    "AgoraSpec.MemoryContextVersionC.runux_single_writer_trace_invariant",
    "AgoraSpec.MemoryContextVersionC.runux_capability_blocks_replay_and_forgery",
    "AgoraSpec.MemoryContextVersionC.leveldb_writebatch_crc_fail_closed",
    "AgoraSpec.MemoryContextVersionC.leveldb_snapshot_mvcc_isolation",
    "AgoraSpec.MemoryContextVersionC.leveldb_snapshot_mvcc_batch_isolation",
    "AgoraSpec.MemoryContextVersionC.durable_planes_zero_decay",
    "AgoraSpec.MemoryContextVersionC.bitemporal_invalid_or_unsafe_excluded",
    "AgoraSpec.MemoryContextVersionC.xsurvival_ltm_hygiene_and_forget_sound",
    "AgoraSpec.MemoryContextVersionC.multiresolution_degradation_sound",
    "AgoraSpec.MemoryContextVersionC.lane0_governance_never_evicted",
    "AgoraSpec.MemoryContextVersionC.prefix_cache_stable_under_stm_update",
    "AgoraSpec.MemoryContextVersionC.context_assembly_respects_num_ctx",
    "AgoraSpec.MemoryContextVersionC.stm_reassembly_always_chronological",
    "AgoraSpec.MemoryContextVersionC.feedback_learner_anti_wireheading",
    "AgoraSpec.MemoryContextVersionC.cross_agent_handoff_security_and_isolation",
    "AgoraSpec.MemoryContextVersionC.ip_core_encapsulation_and_scientific_license_sound",
    "AgoraSpec.MemoryContextVersionC.version_c_end_to_end_certification",
)


def test_version_c_certificate_76_theorems_and_constructive_module7_axioms() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    lean4_dir = repo_root / "lean4"
    cert_path = lean4_dir / "AGORA_SPEC_CERTIFICATE.json"

    cert = json.loads(cert_path.read_text(encoding="utf-8"))
    assert cert["schema"] == "agora.lean4.certificate/1.0"
    assert cert["epistemic_tier"] == "A"
    assert cert["theorem_count"] == 76
    assert cert["all_zero_sorry"] is True
    assert cert["all_standard_axioms_only"] is True
    assert cert["elenchus_gate_passed"] is True
    assert "AgoraSpec/MemoryContextVersionC.lean" in cert["source_sha256"]
    assert ".lake/build/lib/lean/AgoraSpec/MemoryContextVersionC.olean" in cert["olean_sha256"]

    theorems_map: dict[str, list[str]] = cert["theorems"]
    vc_theorems = sorted(k for k in theorems_map if k.startswith("AgoraSpec.MemoryContextVersionC."))
    assert vc_theorems == sorted(EXPECTED_VERSION_C_THEOREMS)
    assert len(vc_theorems) == 18

    for thm in EXPECTED_VERSION_C_THEOREMS:
        axs = frozenset(theorems_map[thm])
        assert "sorryAx" not in axs
        assert axs.issubset(CONSTRUCTIVE_LEAN_AXIOMS), f"{thm} used non-constructive axioms: {axs}"
        tier = qualify_epistemic_tier(
            evidence_kind="lean4_kernel",
            gate_passed=True,
            axioms=axs,
            constructive_only=True,
        )
        assert tier == "A"

    vres = verify_lean4_certificate(cert_path, lean4_dir)
    assert vres.valid is True
    assert vres.errors == ()
    assert vres.theorems_verified == 76
    assert vres.olean_files_verified == 8
    assert vres.source_files_verified == 11


def test_version_c_elenchus_gate_and_ip_charter_present() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    vc_file = repo_root / "lean4" / "AgoraSpec" / "MemoryContextVersionC.lean"
    umbrella_file = repo_root / "lean4" / "AgoraSpec.lean"

    gate_res = run_gate_on_files([vc_file, umbrella_file])
    assert gate_res.status == "pass"
    assert gate_res.subjects_scanned == 2
    assert gate_res.findings == ()
    assert gate_res.penalty_energy == 0.0

    assert (repo_root / "CLA.md").exists()
    assert (repo_root / "LICENSE_ATTENTION_MATTER_SCIENTIFIC.md").exists()

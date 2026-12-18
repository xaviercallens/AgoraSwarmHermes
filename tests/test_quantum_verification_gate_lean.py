"""Tests for AgoraSpec.QuantumVerificationGate (Module 6, 12 constructive theorems -> 56 total Tier A theorems)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import pytest

from agora_control.elenchus_gate import (
    CONSTRUCTIVE_LEAN_AXIOMS,
    check_lean_source,
    qualify_epistemic_tier,
    run_gate_on_files,
    verify_lean_statement_lock,
)
from agora_control.integrations.lean4_certificate import verify_lean4_certificate


EXPECTED_QUANTUM_THEOREMS: tuple[str, ...] = (
    "AgoraSpec.QuantumVerificationGate.quantum_gate_accepts_implies_full_hygiene",
    "AgoraSpec.QuantumVerificationGate.quantum_gate_e5_rejects_empty_benchmark",
    "AgoraSpec.QuantumVerificationGate.quantum_gate_rejects_length_confounded",
    "AgoraSpec.QuantumVerificationGate.quantum_gate_rejects_escaped_negative_control",
    "AgoraSpec.QuantumVerificationGate.transpiler_folding_gate_blocks_opt2_on_noise_bench",
    "AgoraSpec.QuantumVerificationGate.cat_1d_saturation_monotone_in_distance",
    "AgoraSpec.QuantumVerificationGate.cat_1d_saturation_obstruction_forces_2d_code",
    "AgoraSpec.QuantumVerificationGate.dual_scale_minimax_dominates_single_regime",
    "AgoraSpec.QuantumVerificationGate.certified_quantum_pruning_zero_false_rejection",
    "AgoraSpec.QuantumVerificationGate.underestimated_eps_permits_false_rejection",
    "AgoraSpec.QuantumVerificationGate.quantum_swarm_wave_soundness",
    "AgoraSpec.QuantumVerificationGate.lesson_i4_quantum_sft_excludes_turn1_failures",
)


def _find_lean_tool(name: str) -> str | None:
    found = shutil.which(name)
    if found is not None:
        return found
    elan_candidate = Path.home() / ".elan" / "bin" / name
    if elan_candidate.exists():
        return str(elan_candidate)
    return None


def test_quantum_verification_gate_certificate_56_theorems_and_constructive_axioms() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    lean4_dir = repo_root / "lean4"
    cert_path = lean4_dir / "AGORA_SPEC_CERTIFICATE.json"

    cert = json.loads(cert_path.read_text(encoding="utf-8"))
    assert cert["schema"] == "agora.lean4.certificate/1.0"
    assert cert["epistemic_tier"] == "A"
    assert cert["theorem_count"] == 56
    assert cert["all_zero_sorry"] is True
    assert cert["all_standard_axioms_only"] is True
    assert cert["elenchus_gate_passed"] is True
    assert "AgoraSpec/QuantumVerificationGate.lean" in cert["source_sha256"]
    assert ".lake/build/lib/lean/AgoraSpec/QuantumVerificationGate.olean" in cert["olean_sha256"]
    assert len(cert["olean_sha256"]) == 7

    theorems_map: dict[str, list[str]] = cert["theorems"]
    qvg_theorems = sorted(k for k in theorems_map if k.startswith("AgoraSpec.QuantumVerificationGate."))
    assert qvg_theorems == sorted(EXPECTED_QUANTUM_THEOREMS)
    assert len(qvg_theorems) == 12

    for thm in EXPECTED_QUANTUM_THEOREMS:
        axs = frozenset(theorems_map[thm])
        assert "sorryAx" not in axs
        assert axs.issubset(CONSTRUCTIVE_LEAN_AXIOMS), f"{thm} unexpectedly used non-constructive axioms: {axs}"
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
    assert vres.theorems_verified == 56
    assert vres.olean_files_verified == 7
    assert vres.source_files_verified == 10


def test_quantum_verification_gate_elenchus_static_gate_and_statement_locks() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    qvg_file = repo_root / "lean4" / "AgoraSpec" / "QuantumVerificationGate.lean"
    umbrella_file = repo_root / "lean4" / "AgoraSpec.lean"

    gate_res = run_gate_on_files([qvg_file, umbrella_file])
    assert gate_res.status == "pass"
    assert gate_res.subjects_scanned == 2
    assert gate_res.findings == ()
    assert gate_res.penalty_energy == 0.0

    qvg_src = qvg_file.read_text(encoding="utf-8")
    public_thm_headers = re.findall(r"^theorem\s+(\w+)\b", qvg_src, flags=re.MULTILINE)
    assert len(public_thm_headers) == 12
    assert [f"AgoraSpec.QuantumVerificationGate.{name}" for name in public_thm_headers] == list(
        EXPECTED_QUANTUM_THEOREMS
    )

    expected_thm1_sig = (
        "theorem quantum_gate_accepts_implies_full_hygiene (s : QuantumAuditState) "
        "(h : acceptQuantumArtifact s = true) : "
        "s.leanZeroSorry = true ∧ s.standardAxiomsOnly = true ∧ s.oraclePassed = true ∧ "
        "s.negControlRejected = true ∧ s.nPos > 0 ∧ s.nNeg > 0 :="
    )
    assert verify_lean_statement_lock(expected_thm1_sig, qvg_src, filename=str(qvg_file)) == []

    # Negative Control 1: Statement-substitution smuggling (weakening nPos > 0 to nPos >= 0)
    weakened_sig = expected_thm1_sig.replace("s.nPos > 0", "s.nPos ≥ 0")
    sub_findings = verify_lean_statement_lock(weakened_sig, qvg_src, filename=str(qvg_file))
    assert any(f.code == "ELENCHUS_STATEMENT_SUBSTITUTION" for f in sub_findings)

    # Negative Control 2: Injected sorry, native_decide, and wind-egg Prop := True are caught immediately
    poisoned = (
        qvg_src
        + "\ndef fakeProp : Prop := True\n"
        + "theorem fake_vacuous : True := trivial\n"
        + "theorem fake_sorry : 1 = 1 := by sorry\n"
        + "theorem fake_bypass : 1 = 1 := by native_decide\n"
    )
    codes = {f.code for f in check_lean_source(poisoned, filename="poisoned.lean")}
    assert "ELENCHUS_WIND_EGG_PROP_TRUE" in codes
    assert "ELENCHUS_SORRY_OR_ADMIT" in codes
    assert "ELENCHUS_UNSAFE_OR_CUSTOM_AXIOM" in codes


def test_quantum_verification_gate_tamper_detection_fails_closed(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    lean4_dir = repo_root / "lean4"
    sandbox = tmp_path / "lean4_sandbox"
    shutil.copytree(lean4_dir, sandbox)

    qvg_copy = sandbox / "AgoraSpec" / "QuantumVerificationGate.lean"
    qvg_copy.write_text(qvg_copy.read_text(encoding="utf-8") + "\n-- unauthorized 1-line edit\n", encoding="utf-8")
    olean_copy = sandbox / ".lake" / "build" / "lib" / "lean" / "AgoraSpec" / "QuantumVerificationGate.olean"
    olean_copy.write_bytes(b"corrupted-quantum-olean")

    res = verify_lean4_certificate(sandbox / "AGORA_SPEC_CERTIFICATE.json", sandbox)
    assert res.valid is False
    assert any("Source SHA-256 mismatch" in err for err in res.errors)
    assert any("Compiled .olean SHA-256 mismatch" in err for err in res.errors)


def test_quantum_verification_gate_live_lean_kernel_guards_and_negative_probe(tmp_path: Path) -> None:
    lake_bin = _find_lean_tool("lake")
    lean_bin = _find_lean_tool("lean")
    if lake_bin is None or lean_bin is None:
        pytest.skip("lake/lean binary not available")

    repo_root = Path(__file__).resolve().parents[1]
    lean4_dir = repo_root / "lean4"
    env = dict(os.environ)
    elan_dir = str(Path(lake_bin).parent)
    env["PATH"] = f"{elan_dir}:{env.get('PATH', '')}"

    positive_probe = tmp_path / "QuantumGateKernelProbe.lean"
    positive_probe.write_text(
        """import AgoraSpec.QuantumVerificationGate
open AgoraSpec.QuantumVerificationGate

def cleanState : QuantumAuditState :=
  { leanZeroSorry := true
    standardAxiomsOnly := true
    oraclePassed := true
    negControlRejected := true
    nPos := 16
    nNeg := 16
    twiceMannWhitneyU := 260
    maxLengthBiasScaled := 32 }

-- 1. Quantum audit gate positive + E5/confounding/negative-control rejections
#guard acceptQuantumArtifact cleanState == true
#guard acceptQuantumArtifact { cleanState with nPos := 0 } == false
#guard acceptQuantumArtifact { cleanState with nNeg := 0 } == false
#guard acceptQuantumArtifact { cleanState with twiceMannWhitneyU := 400 } == false
#guard acceptQuantumArtifact { cleanState with negControlRejected := false } == false

-- 2. Noise-aware transpiler folding guard & 1D cat saturation floor
#guard admissibleTranspilerOpt true 0 == true
#guard admissibleTranspilerOpt true 1 == false
#guard admissibleTranspilerOpt true 2 == false
#guard admissibleTranspilerOpt false 2 == true
#guard admissibleTranspilerOpt false 4 == false
#guard rep1dBitFlipFloor 23 200 == 101200
#guard rep1dBitFlipFloor 19 10 == 3420
#guard requiresHigherDimCode 23 200 97084 == true
#guard requiresHigherDimCode 19 10 97084 == false

-- 3. Dual-Scale Minimax vs single-regime greedy, ball pruning, swarm sovereignty, Lesson I4 SFT
#guard selectDualScaleMinimax 8 8 4 100 == (8, 8)
#guard selectSingleRegimeGreedy 8 8 4 100 == (4, 100)
#guard pruneQuantumBranch 10 10 2 == false
#guard pruneQuantumBranch 10 0 5 == true
#guard admissibleQuantumSwarmWave
  { producerModel := "claude-opus-4-6"
    verifierModel := "gemini-3.1-pro"
    preregSealedBeforeCode := true
    crossesHumanGate := true
    humanApproved := true } == true
#guard admissibleQuantumSwarmWave
  { producerModel := "claude-opus-4-6"
    verifierModel := "claude-opus-4-6"
    preregSealedBeforeCode := true
    crossesHumanGate := false
    humanApproved := false } == false
#guard admissibleQuantumSwarmWave
  { producerModel := "claude-opus-4-6"
    verifierModel := "gemini-3.1-pro"
    preregSealedBeforeCode := true
    crossesHumanGate := true
    humanApproved := false } == false
#guard admitQuantumSftRecord true false == true
#guard admitQuantumSftRecord true true == false
#guard admitQuantumSftRecord false false == false
""",
        encoding="utf-8",
    )

    pos_proc = subprocess.run(
        [lake_bin, "env", "lean", str(positive_probe)],
        cwd=str(lean4_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert pos_proc.returncode == 0, f"Positive Lean kernel probe failed: {pos_proc.stderr or pos_proc.stdout}"

    # Negative Control: False claim that Boson-4 optLevel=2 is admissible on noise characterization MUST fail in kernel
    negative_probe = tmp_path / "QuantumGateNegativeProbe.lean"
    negative_probe.write_text(
        """import AgoraSpec.QuantumVerificationGate
open AgoraSpec.QuantumVerificationGate

theorem false_opt2_allowed_on_noise : admissibleTranspilerOpt true 2 = true := by
  decide
""",
        encoding="utf-8",
    )
    neg_proc = subprocess.run(
        [lake_bin, "env", "lean", str(negative_probe)],
        cwd=str(lean4_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert neg_proc.returncode != 0, "Negative control failed: Lean kernel unexpectedly accepted a false claim"

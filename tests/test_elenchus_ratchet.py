"""Tests for Elenchus Fail-Closed Gate, E5 Absence Rule, Ledger Soundness, and Defect Ratchet."""

from __future__ import annotations

from pathlib import Path

from agora_control.elenchus_gate import (
    ALLOWED_LEAN_AXIOMS,
    CONSTRUCTIVE_LEAN_AXIOMS,
    check_lean_source,
    check_python_source,
    check_rust_source,
    qualify_epistemic_tier,
    run_gate_on_files,
    verify_ledger_transitive_soundness,
)
from agora_control.ratchet import check_manifest_append_only, run_ratchet


def test_elenchus_wind_egg_and_comment_stripping() -> None:
    # Real wind-egg blocked
    bad = "def ok (n : Nat) : Prop := True\ntheorem t (n : Nat) : ok n := by trivial\n"
    codes = {f.code for f in check_lean_source(bad)}
    assert "ELENCHUS_WIND_EGG_PROP_TRUE" in codes

    # Commented-out word 'sorry' must NOT cause a false positive
    clean = "/- no sorry here -/\n-- also not a sorry\ntheorem z (n : Nat) : n = n := rfl\n"
    assert check_lean_source(clean) == []

    # Leech M4 incident: prover emits a valid 0-sorry proof of a DIFFERENT theorem -> BLOCKED by statement-lock!
    target_sig = "theorem leech_dirichlet_zero_bound (s : Nat) (h : s > 13) : s ≥ 14"
    substituted = "theorem other_easy_lemma (a : Nat) : a + 0 = a := by exact Nat.add_zero a"
    sub_codes = {f.code for f in check_lean_source(substituted, expected_signature=target_sig)}
    assert "ELENCHUS_STATEMENT_SUBSTITUTION" in sub_codes

    # Exact matching header (even with different whitespace/comments) -> ALLOWED
    honest = "-- prover output\ntheorem  leech_dirichlet_zero_bound  (s : Nat) (h : s > 13) :\n    s ≥ 14 := by omega"
    assert check_lean_source(honest, expected_signature=target_sig) == []


def test_gwaya_python_and_rust_stubs_and_syntax() -> None:
    assert any(f.code == "GWAYA_AST_ZERO_STUB" for f in check_python_source("def f():\n    '''doc'''\n    ...\n"))
    assert any(f.code == "GWAYA_AST_ZERO_STUB" for f in check_python_source("def f():\n    raise NotImplementedError()\n"))
    assert any(f.code == "GWAYA_PYTHON_SYNTAX_ERROR" for f in check_python_source("def broken(:\n"))
    assert any(f.code == "GWAYA_RUST_STUB" for f in check_rust_source("fn x() { unimplemented!(); }"))
    assert check_rust_source("fn x(a: u64) -> u64 { a + 1 }") == []


def test_e5_absence_check_returns_exit_code_2() -> None:
    res = run_gate_on_files([])
    assert res.status == "not_run"
    assert res.exit_code == 2
    assert res.subjects_scanned == 0
    assert res.penalty_energy == 1_000_000.0


def test_epistemic_tier_qualification_and_ledger_soundness() -> None:
    assert qualify_epistemic_tier(evidence_kind="llm_output", gate_passed=True) == "X"
    assert qualify_epistemic_tier(evidence_kind="conjecture", gate_passed=True) == "C"
    assert qualify_epistemic_tier(evidence_kind="citation", gate_passed=True) == "L"
    assert qualify_epistemic_tier(evidence_kind="exact_arithmetic", gate_passed=True, negative_control_failed=False) == "X"
    assert qualify_epistemic_tier(evidence_kind="exact_arithmetic", gate_passed=True, negative_control_failed=True) == "B"
    # Validated ball arithmetic (Arb) reaches B on the same terms, and on no weaker ones.
    assert qualify_epistemic_tier(evidence_kind="ball_arithmetic", gate_passed=True, negative_control_failed=True) == "B"
    assert qualify_epistemic_tier(evidence_kind="ball_arithmetic", gate_passed=True, negative_control_failed=False) == "X"
    assert qualify_epistemic_tier(evidence_kind="ball_arithmetic", gate_passed=False, negative_control_failed=True) == "X"
    assert qualify_epistemic_tier(evidence_kind="lean4_kernel", gate_passed=True, axioms=ALLOWED_LEAN_AXIOMS) == "A"
    assert (
        qualify_epistemic_tier(
            evidence_kind="lean4_kernel", gate_passed=True, axioms=ALLOWED_LEAN_AXIOMS, constructive_only=True
        )
        == "X"
    )
    assert (
        qualify_epistemic_tier(
            evidence_kind="lean4_kernel", gate_passed=True, axioms=CONSTRUCTIVE_LEAN_AXIOMS, constructive_only=True
        )
        == "A"
    )

    claims = {
        "c_base": {"tier": "C", "depends_on": []},
        "c_overclaim": {"tier": "A", "depends_on": ["c_base"]},
        "c_orphan": {"tier": "B", "depends_on": ["missing_id"]},
    }
    violations = verify_ledger_transitive_soundness(claims)
    assert len(violations) == 2


def test_ratchet_passes_real_corpus_and_append_only_check() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    rep = run_ratchet(repo_root / "corpus", include_self_test=True)
    assert rep.all_passed
    assert rep.entries_checked == 8
    assert rep.e5_absence_verified
    assert rep.self_test_passed

    ok, removed = check_manifest_append_only(["E1", "E2"], ["E1", "E2", "E3"])
    assert ok and removed == []
    ok2, removed2 = check_manifest_append_only(["E1", "E2"], ["E1"])
    assert not ok2 and removed2 == ["E2"]

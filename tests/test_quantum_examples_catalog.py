"""Tests for the 15-Pair Quantum Examples Catalog, Dual-Path Honest AUROC & Lesson-I4 Dream Harvester."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from agora_control.integrations.quantum_examples_catalog import (
    QUANTUM_EXAMPLES_15PAIR_CATALOG,
    audit_catalog_length_deconfounding,
    compute_dual_path_auroc,
    export_quantum_lesson_i4_dream_rows,
    verify_quantum_examples_catalog,
)


def test_15pair_catalog_passes_oracles_and_is_length_deconfounded() -> None:
    report = verify_quantum_examples_catalog()
    assert report.status == "pass"
    assert report.exit_code == 0
    assert report.pairs_scanned == 15
    assert report.positives_passed == 15
    assert report.negatives_rejected == 15
    assert report.failures == []
    assert report.length_deconfounding["length_deconfounded"] is True
    assert abs(report.length_deconfounding["auroc_char_length"] - 0.50) <= 0.08
    assert abs(report.length_deconfounding["auroc_line_count"] - 0.50) <= 0.08
    assert len(report.sha256_digest) == 64


def test_elenchus_e5_zero_pairs_and_defect_detection() -> None:
    empty = verify_quantum_examples_catalog([])
    assert empty.status == "not_run"
    assert empty.exit_code == 2
    assert empty.pairs_scanned == 0
    assert "ELENCHUS_E5_ZERO_PAIRS_SCANNED" in empty.failures
    assert audit_catalog_length_deconfounding([])["length_deconfounded"] is False

    # Inject duplicate ID, broken positive, escaping negative, and severe length bias
    base = dict(QUANTUM_EXAMPLES_15PAIR_CATALOG[0])
    bad_a = {
        **base,
        "positive": "def apply_felis_mx(ops_log, n_qubits):\n    return 0\n",
        "negative": base["positive"] + ("\n# padding line" * 40),
    }
    bad_b = dict(bad_a)
    broken = verify_quantum_examples_catalog([bad_a, bad_b], max_length_deviation=0.05)
    assert broken.status == "fail"
    assert broken.exit_code == 1
    joined = "|".join(broken.failures)
    assert "DUPLICATE_PAIR_ID" in joined
    assert "POSITIVE_ORACLE_FAILED" in joined
    assert "NEGATIVE_CONTROL_ESCAPED_ORACLE" in joined
    assert "LENGTH_CONFOUNDING_DETECTED" in joined


def test_dual_path_auroc_ties_extremes_and_validation() -> None:
    # Exact tie + separation test
    res = compute_dual_path_auroc([1, 1, 0, 0], [0.9, 0.5, 0.5, 0.1], n_boot=50)
    # Pairwise wins: (0.9>0.5, 0.9>0.1 -> 2.0) + (0.5==0.5 -> 0.5, 0.5>0.1 -> 1.0) = 3.5 / 4 = 0.875
    assert res.auroc_mann_whitney == 0.875
    assert res.auroc_roc_trapezoid == 0.875
    assert res.dual_path_discrepancy <= 1e-12
    assert 0.25 <= res.shuffled_label_auroc_control <= 0.75

    with pytest.raises(ValueError):
        compute_dual_path_auroc([], [])
    with pytest.raises(ValueError):
        compute_dual_path_auroc([1, 1], [0.2, 0.8])


def test_lesson_i4_dream_export_and_live_quantum_shards(tmp_path: Path) -> None:
    shard_dir = tmp_path / "shards"
    shard_dir.mkdir()
    dummy_pat = "gh" + "p_" + ("9" * 38)
    sample_record = {
        "task_id": "w10_demo_01",
        "family": "dynamiqs_cat",
        "prompt": f"Stabilize 2-photon cat with token {dummy_pat}",
        "turn1_failed_code": "alpha = eps_d / g2",
        "turn1_diagnostic": "AssertionError: missing sqrt and conjugate",
        "turn2_repaired_code": "alpha = cmath.sqrt(eps_d / g2.conjugate())",
    }
    (shard_dir / "synthetic_wave10.jsonl").write_text(
        "\n" + json.dumps(sample_record) + "\n" + json.dumps({"task_id": "empty_skip"}) + "\n",
        encoding="utf-8",
    )

    exported = export_quantum_lesson_i4_dream_rows(shard_dir)
    assert exported["catalog_pairs"] == 15
    assert exported["shard_records_ingested"] == 1
    assert len(exported["sft_rows"]) == 16
    assert len(exported["dpo_rows"]) == 16
    assert len(exported["grpo_rows"]) == 16
    # Lesson I4: every SFT row is oracle_passed=True and never contains the failed Turn-1 snippet
    assert all(r["oracle_passed"] is True for r in exported["sft_rows"])
    assert all("eps_d / g2" != r["completion"] for r in exported["sft_rows"])
    # Scrubber removed synthetic GitHub PAT
    assert all(dummy_pat not in json.dumps(r) for r in exported["sft_rows"])

    # Live integration check against attached SocrateAI-Scientific-QuantumComputing shards if present
    live_shards = Path("/home/antigravity/xaviercallens/SocrateAI-Scientific-QuantumComputing/solvers/quantumlm_loop/shards")
    if live_shards.is_dir():
        live_bundle = export_quantum_lesson_i4_dream_rows(live_shards)
        assert live_bundle["shard_records_ingested"] >= 60
        assert len(live_bundle["sft_rows"]) >= 75

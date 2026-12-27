"""100%-coverage unit tests for the Oncology NBI contract bridge & JEPA-LeanLM exporter."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import yaml

from agora_control.integrations.oncology_nbi_contract import (
    BIOLM_B2_TASKS_SHA256,
    JEPA_GENE_SCAFFOLD_SHA256,
    LEANLM_ONCOLOGY_168_SHA256,
    audit_jepa_gene_receipt,
    audit_nbi_receipt,
    build_nbi_status_summary,
    evaluate_nbi_edge,
    export_leanlm_train_prompts,
    verify_leanlm_tasks_jsonl,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_task(tid: str, split: str, stmt: str, *, proof_stripped: bool = True, raw: bool = True, num_gpu: int = 0) -> dict:
    return {
        "task_id": tid,
        "file": "lean/OncoDSL/Core.lean",
        "module_family": "oncodsl",
        "split": split,
        "statement": stmt,
        "statement_sha256": hashlib.sha256(stmt.encode("utf-8")).hexdigest(),
        "proof_stripped": proof_stripped,
        "ollama_payload": {"raw": raw, "options": {"num_gpu": num_gpu}, "prompt": f"```lean4\n{stmt} := by\n  "},
    }


def test_firewall_rules_f0_to_f7() -> None:
    assert evaluate_nbi_edge("orgagemma", "clinical_output", "prognosis").rule_id == "F5"
    assert evaluate_nbi_edge("oncograph", "bench_c1", "treatment").rule_id == "F5"
    assert evaluate_nbi_edge("hivemind_t4", "aureliadb", "receipt", is_cpu_fallback=True).rule_id == "F7"
    assert evaluate_nbi_edge("bench_c1", "agoraswarm_dream", "task", split="test_ext").rule_id == "F6"
    assert evaluate_nbi_edge("bench_c1", "agoraswarm_dream", "task", is_contaminated=True).rule_id == "F6"
    assert evaluate_nbi_edge("jepa_biolm", "cellgemma", "bio_prediction").rule_id == "F1"
    assert evaluate_nbi_edge("jepa_biolm", "jepa_gene", "bio_prediction").rule_id == "F1"
    assert evaluate_nbi_edge("jepa_leanlm", "orgagemma", "bio_verdict").rule_id == "F2"
    assert evaluate_nbi_edge("jepa_biolm", "bench_c1", "code", oracle_verified=False).rule_id == "F1"
    assert evaluate_nbi_edge("jepa_leanlm", "lean_kernel", "proof", oracle_verified=False).rule_id == "F2"
    assert evaluate_nbi_edge("jepa_leanlm", "lean_kernel", "proof", oracle_verified=True).allowed is True
    assert evaluate_nbi_edge("cellgemma", "orgacell", "sig", guard_verified=False).rule_id == "F3"
    assert evaluate_nbi_edge("cellgemma", "orgacell", "sig", guard_verified=True).allowed is True
    assert evaluate_nbi_edge("jepa_gene", "cellgemma", "dna_embedding", guard_verified=False).rule_id == "F3b"
    assert evaluate_nbi_edge("jepa_gene", "cellgemma", "dna_embedding", guard_verified=True).rule_id == "F3b_OK"
    assert evaluate_nbi_edge("bench_c1", "jepa_gene", "dna_loci").allowed is True
    assert evaluate_nbi_edge("jepa_gene", "lean_kernel", "vicreg_invariant").allowed is True
    assert evaluate_nbi_edge("orgacell", "oncograph", "claim", oracle_verified=False).rule_id == "F4"
    assert evaluate_nbi_edge("orgacell", "oncograph", "silent_rollup", oracle_verified=True).rule_id == "F4"
    assert evaluate_nbi_edge("orgacell", "oncograph", "claim", oracle_verified=True).allowed is True
    assert evaluate_nbi_edge("bench_c1", "agoraswarm_dream", "task", split="train").allowed is True
    assert evaluate_nbi_edge("hivemind_t4", "aureliadb", "receipt", oracle_verified=False).rule_id == "C6"
    assert evaluate_nbi_edge("hivemind_t4", "aureliadb", "receipt", oracle_verified=True).allowed is True
    assert evaluate_nbi_edge("jepa_biolm", "jepa_leanlm", "weights").rule_id == "F0"


def test_verify_and_export_leanlm_tasks(tmp_path: Path) -> None:
    missing = tmp_path / "nope.jsonl"
    assert verify_leanlm_tasks_jsonl(missing)["status"] == "not_run"

    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    assert verify_leanlm_tasks_jsonl(empty, expected_sha256="")["status"] == "not_run"

    t_rows = [
        _make_task("t1", "train", "theorem a_eq (n : Nat) : n = n"),
        _make_task("t2", "validation", "theorem b_eq (n : Nat) : n = n + 0"),
        _make_task("t3", "test_ext", "theorem c_eq (n : Nat) : 0 + n = n"),
    ]
    jsonl = tmp_path / "tasks.jsonl"
    jsonl.write_text("".join(json.dumps(r) + "\n" for r in t_rows), encoding="utf-8")
    sha = hashlib.sha256(jsonl.read_bytes()).hexdigest()
    splits = {"test_ext": 1, "train": 1, "validation": 1}

    assert verify_leanlm_tasks_jsonl(jsonl, expected_sha256="deadbeef", expected_splits=splits)["ok"] is False
    assert verify_leanlm_tasks_jsonl(jsonl, expected_sha256=sha, expected_splits={"train": 3})["ok"] is False
    assert verify_leanlm_tasks_jsonl(jsonl, expected_sha256=sha, expected_splits=splits)["ok"] is True

    # Strict train-only export.
    out_train = tmp_path / "train_only.jsonl"
    exp = export_leanlm_train_prompts(jsonl, out_train, expected_sha256=sha, expected_splits=splits)
    assert exp["exported_train_count"] == 1
    out_rows = [json.loads(ln) for ln in out_train.read_text(encoding="utf-8").splitlines()]
    assert [r["task_id"] for r in out_rows] == ["t1"]

    with pytest.raises(ValueError, match="Refused export"):
        export_leanlm_train_prompts(missing, out_train)

    # Duplicate statement_sha256, proof leak, and non-CPU payload rejections.
    dup = tmp_path / "dup.jsonl"
    dup.write_text(json.dumps(t_rows[0]) + "\n" + json.dumps(t_rows[0]) + "\n", encoding="utf-8")
    assert verify_leanlm_tasks_jsonl(dup, expected_sha256="", expected_splits={"train": 2})["ok"] is False

    leak = tmp_path / "leak.jsonl"
    leak.write_text(json.dumps(_make_task("l1", "train", "theorem x : 1 = 1", proof_stripped=False)) + "\n", encoding="utf-8")
    assert verify_leanlm_tasks_jsonl(leak, expected_sha256="", expected_splits={"train": 1})["ok"] is False

    gpu = tmp_path / "gpu.jsonl"
    gpu.write_text(json.dumps(_make_task("g1", "train", "theorem y : 2 = 2", num_gpu=1)) + "\n", encoding="utf-8")
    assert verify_leanlm_tasks_jsonl(gpu, expected_sha256="", expected_splits={"train": 1})["ok"] is False

    # Elenchus rejects a train statement carrying `sorry` in header.
    bad_stmt = tmp_path / "bad.jsonl"
    bad_stmt.write_text(json.dumps(_make_task("s1", "train", "theorem z : 1 = 1 := sorry")) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Elenchus rejected"):
        export_leanlm_train_prompts(bad_stmt, out_train, expected_sha256="", expected_splits={"train": 1})


def test_audit_nbi_receipt_and_summary_and_workflow(tmp_path: Path) -> None:
    assert audit_nbi_receipt(tmp_path / "missing.json")["status"] == "not_run"

    rec = tmp_path / "r.json"
    body = {"model_tag": "jepa-leanlm-7b:v3", "verdict": "NOT_MET", "tasks_total": 41, "tasks_compiled": 4, "sorry_count": 0, "is_cpu_fallback": False}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    rec.write_text(json.dumps({**body, "receipt_sha256": digest}), encoding="utf-8")
    assert audit_nbi_receipt(rec)["ok"] is True

    rec.write_text(json.dumps({**body, "receipt_sha256": "bad"}), encoding="utf-8")
    assert audit_nbi_receipt(rec)["ok"] is False

    rec.write_text(json.dumps({"model_tag": "x", "verdict": "PASS", "sorry_count": 1, "is_cpu_fallback": True}), encoding="utf-8")
    bad = audit_nbi_receipt(rec)
    assert bad["ok"] is False and len(bad["errors"]) >= 4

    # JEPA-Gene NBI-DNA-1 receipt checks (F3b / F5 / F7 / SHA-256).
    assert audit_jepa_gene_receipt(tmp_path / "missing_jg.json")["status"] == "not_run"
    jg_rec = tmp_path / "jg.json"
    jg_body = {
        "checkpoint_id": "nvidia/NV-JEPA-DNA-NTv3",
        "verdict": "FAIL",
        "delta_auroc_vs_plain": -0.005,
        "guard_f3b_weight": 0.0,
        "rankme": 31.4,
        "clinical_variant_scoring_excluded": True,
        "is_cpu_fallback": False,
    }
    jg_sha = hashlib.sha256(json.dumps(jg_body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    jg_rec.write_text(json.dumps({**jg_body, "receipt_sha256": jg_sha}), encoding="utf-8")
    assert audit_jepa_gene_receipt(jg_rec)["ok"] is True

    jg_rec.write_text(json.dumps({**jg_body, "receipt_sha256": "tampered"}), encoding="utf-8")
    assert audit_jepa_gene_receipt(jg_rec)["ok"] is False

    jg_rec.write_text(
        json.dumps(
            {
                "checkpoint_id": "x",
                "delta_auroc_vs_plain": -0.01,
                "guard_f3b_weight": 0.2,
                "clinical_variant_scoring_excluded": False,
                "is_cpu_fallback": True,
            }
        ),
        encoding="utf-8",
    )
    jg_bad = audit_jepa_gene_receipt(jg_rec)
    assert jg_bad["ok"] is False and len(jg_bad["errors"]) >= 5

    summary = build_nbi_status_summary()
    assert len(summary["core_components"]) == 7
    assert summary["core_components"]["jepa_gene"] == "A"
    assert summary["biolm_b2_tasks_sha256"] == BIOLM_B2_TASKS_SHA256
    assert summary["leanlm_oncology_168_sha256"] == LEANLM_ONCOLOGY_168_SHA256
    assert summary["jepa_gene_scaffold_sha256"] == JEPA_GENE_SCAFFOLD_SHA256
    assert summary["jepa_gene_phase_g1_vram_mib"] == 500

    wf = yaml.safe_load((REPO_ROOT / "workflows" / "oncology_nbi_cpu_bench_workflow.yaml").read_text(encoding="utf-8"))
    assert wf["nbi_contract"]["leanlm_oncology_168_sha256"] == LEANLM_ONCOLOGY_168_SHA256
    assert wf["hardware_contract"]["gpu_vram_required_mib"] == 0
    assert len(wf["jobs"]) == 4

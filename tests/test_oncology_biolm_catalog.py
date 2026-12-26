"""Tests for the 36-pair Oncology JEPA-BioLM catalog, Lesson-I4 Dream export, and T4 `biolm` job hook."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

from agora_control.cli import main as cli_main
from agora_control.config import AgoraPaths
from agora_control.integrations import oncology_biolm_catalog as cat
from agora_control.loops.t4_gpu_execution import (
    build_free_t4_execution_plan,
    execute_free_t4_training,
)


def test_dual_path_auroc_exact_and_edge_cases() -> None:
    ys = [0, 0, 1, 1, 0, 1]
    ss = [0.1, 0.4, 0.4, 0.9, 0.2, 0.7]
    rep = cat.compute_dual_path_auroc(ys, ss, n_boot=50, seed=7)
    assert rep.dual_path_discrepancy <= 1e-12
    assert 0.8 <= rep.auroc_mann_whitney <= 1.0
    assert rep.n_samples == 6 and rep.n_pos == 3 and rep.n_neg == 3
    assert rep.ci95_low <= rep.auroc_mann_whitney <= rep.ci95_high

    single = cat.compute_dual_path_auroc([1, 1], [0.2, 0.9], n_boot=10, seed=1)
    assert single.auroc_mann_whitney == 0.5 and single.auroc_roc_trapezoid == 0.5


def test_oncology_catalog_full_audit_and_e5_refusal(monkeypatch) -> None:
    empty = cat.audit_oncology_biolm_catalog([])
    assert empty.status == "not_run" and empty.exit_code == 2 and empty.pairs_scanned == 0

    full = cat.audit_oncology_biolm_catalog()
    assert full.status == "pass", full.failures
    assert full.exit_code == 0
    assert full.pairs_scanned == 36
    assert full.positives_passed == 36
    assert full.negatives_rejected == 36
    assert full.split_counts == {"train": 12, "validation": 12, "test_ext": 12}
    assert full.length_deconfounding["ok"] is True
    assert len(full.sha256_digest) == 64

    bad_item = {
        "id": "bad_pair",
        "split": "train",
        "family": "test",
        "source_loop": "L",
        "source_ref": "r",
        "prompt": "p",
        "positive": "def f(x):\n    return x + 1\n",
        "negative": "def f(x):\n    return x\n" + "# pad\n" * 8,
        "critique": "wrong",
        "oracle_harness": "assert f(1) == 1\n",
    }
    bad_rep = cat.audit_oncology_biolm_catalog([bad_item])
    assert bad_rep.status == "fail" and bad_rep.exit_code == 1
    assert any("POSITIVE_FAILED" in f for f in bad_rep.failures)
    assert any("NEGATIVE_PASSED" in f for f in bad_rep.failures)
    assert any("LENGTH_CONFOUNDED" in f for f in bad_rep.failures)

    def _boom(*_a, **_kw):
        raise subprocess.TimeoutExpired(cmd="python", timeout=1.0)

    monkeypatch.setattr(subprocess, "run", _boom)
    assert cat._run_isolated_oracle("x = 1", "assert x == 1") is False


def test_lesson_i4_split_isolation_and_external_b2_ingest(tmp_path: Path) -> None:
    ext_json = tmp_path / "ext_b2.json"
    ext_json.write_text(
        json.dumps(
            {
                "tasks": [
                    {
                        "task_id": "biob2_ext_extra",
                        "split": "train",
                        "category": "extra",
                        "prompt": "Write double(x)",
                        "reference_code": "def double(x):\n    return x * 2\n",
                        "wrong_code": "def double(x):\n    return x + 2\n",
                        "test_harness": "assert double(3) == 6\n",
                        "source_ref": "extra::double",
                        "critique": "Adds instead of multiplying",
                    },
                    {
                        "task_id": cat.ONCOLOGY_BIOLM_36PAIR_CATALOG[0]["id"],
                        "split": "train",
                        "prompt": "dup",
                        "reference_code": "x=1",
                        "wrong_code": "x=2",
                        "test_harness": "assert True",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    bundle = cat.export_oncology_lesson_i4_dream_rows(external_b2_json=ext_json)
    assert bundle["external_tasks_added"] == 1
    assert bundle["catalog_pairs"] == 37
    assert len(bundle["sft_rows"]) == 13
    assert len(bundle["dpo_rows"]) == 13
    assert len(bundle["grpo_rows"]) == 13
    assert len(bundle["heldout_eval_pairs"]) == 24
    # Strict zero-leakage: no validation or test_ext ID may enter training rows
    held_ids = {p["id"] for p in bundle["heldout_eval_pairs"]}
    assert all(r["id"].removeprefix("sft_") not in held_ids for r in bundle["sft_rows"])
    assert all(r["cluster"] not in held_ids for r in bundle["dpo_rows"])
    assert all(r["id"].removeprefix("grpo_") not in held_ids for r in bundle["grpo_rows"])


def test_t4_biolm_job_discovery_cli_and_builder(tmp_path: Path, monkeypatch) -> None:
    ctrl = tmp_path / "ctrl"
    monkeypatch.setenv("AGORA_GPU_LEASE_FILE", str(ctrl / "gpu_lease" / "t4.lock"))
    monkeypatch.setenv("AGORA_GPU_LEASE_SCRIPT", "")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    monkeypatch.setitem(sys.modules, "torch", None)
    dream_dir = ctrl / "nightly" / "dream_datasets"
    onc_repo = tmp_path / "onc"
    onc_shards = onc_repo / "results" / "jepa_biolm"
    onc_shards.mkdir(parents=True)
    paths = AgoraPaths.resolve(control_root=ctrl)

    # Run builder CLI twice (covers idempotent merge + --merge-shared-dream)
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "build_oncology_biolm_dream_and_auroc.py"
    spec_mod = importlib.util.spec_from_file_location("build_bio_mod", script_path)
    assert spec_mod is not None and spec_mod.loader is not None
    mod = importlib.util.module_from_spec(spec_mod)
    spec_mod.loader.exec_module(mod)
    rep_out = tmp_path / "rep.json"
    assert mod.main(["--dream-dir", str(dream_dir), "--merge-shared-dream", "--out", str(rep_out)]) == 0
    assert mod.main(["--dream-dir", str(dream_dir)]) == 0
    rep = json.loads(rep_out.read_text(encoding="utf-8"))
    assert rep["exported_row_counts"]["sft_positive_only_train"] == 12
    assert rep["exported_row_counts"]["heldout_eval_pairs"] == 24
    assert rep["merged_dream_counts"]["lora_sft_biolm"] == 12

    # Plan via dream_dir (auto-discovered) and via oncology_repo override
    specs_dream = build_free_t4_execution_plan(paths=paths, dream_dir=dream_dir, job_filter="biolm")
    assert len(specs_dream) == 1 and specs_dream[0].job_id == "dream-job-5-jepa-biolm-p0-proxy-ker-v0"
    assert specs_dream[0].rl_objective == "ker_v0_biolm_dpo"

    (onc_shards / "lora_sft_biolm.jsonl").write_text((dream_dir / "lora_sft_biolm.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
    specs_onc = build_free_t4_execution_plan(paths=paths, dream_dir=tmp_path / "empty_dream", oncology_repo=onc_repo, job_filter="biolm")
    assert str(onc_shards / "lora_sft_biolm.jsonl") == specs_onc[0].sft_dataset_path

    # Execute CPU fallback via CLI and direct API
    assert cli_main(["--control-root", str(ctrl), "t4-exec", "--mode", "plan", "--job", "biolm", "--oncology-repo", str(onc_repo)]) == 0
    exec_rep = execute_free_t4_training(
        paths=paths,
        dream_dir=dream_dir,
        job_filter="biolm",
        steps=4,
        require_cuda=False,
        nvidia_smi_runner=lambda: None,
    )
    # CPU fallback trains nothing: not_run (exit 2), labelled cpu_fallback, never pass
    assert exec_rep.status == "not_run" and exec_rep.exit_code == 2 and len(exec_rep.jobs_executed) == 1
    assert exec_rep.execution_backend == "cpu_fallback"

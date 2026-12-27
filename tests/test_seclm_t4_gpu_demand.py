"""Contract & execution tests for the JEPA-SecLM Tesla T4 GPU & Zero-GPU CPU demand manifest + seclm target."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
from pathlib import Path
import os
import re
import subprocess
import sys

import pytest
import yaml

from agora_control.cli import main as cli_main
from agora_control.config import AgoraPaths
from agora_control.loops.t4_gpu_execution import (
    T4_JOB_REQUIRED_FREE_MIB,
    build_free_t4_execution_plan,
    execute_free_t4_training,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / "workflows" / "seclm_t4_gpu_demand_manifest.yaml"
DOC_PATH = REPO_ROOT / "docs" / "SECLM_T4_GPU_REQUIREMENTS_2026_12_26.md"

VALID_GOALS = {"G0", "G1", "G2", "G3", "G4", "G5"}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

EXPECTED_DIGESTS = {
    "candidate_set_sha256": "29e32aa555a0c1d4ae04eb536376fe8a834c24c7ff45c2e8487e0259fcd012a1",
    "jepa_seclm_unified_v4_sha256": "55030a6227401531a5b453c795c55bf9a3eed2a1f6d7c184c1fa26ac64153703",
    "lora_sft_seclm_sha256": "bec8d7fe6f2802da9e4ea35ec557931ee57c98385008d771a313bc9de7fc86b9",
    "rl_dpo_seclm_pairs_sha256": "101eec03b291262d5b3669b3a22d11073fdbcdbecc152f1febc6965297195f53",
    "heldout_seclm_eval_sha256": "8fae92c726b24ab2357c1c184d3fdcd3ce3c4cede7292c63e711742089576f96",
    "jepa_seclm_cpu_model_v1_sha256": "43c30a907ef2708eb29dcedfcd17cecc9205303bfa5060a7f653fbc022e370e1",
    "prereg_jepa_seclm_t4_01_sha256": "641943538f9430a9a56e27595d746db3cfd46c0d6f1d8aa993381f080ea05ca5",
}


@pytest.fixture(autouse=True)
def _hermetic_t4(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No GPU, no torch, no shared lease: nvidia-smi is a stub that fails and the lease script a stub that succeeds."""
    bin_dir = tmp_path / "stub_bin"
    bin_dir.mkdir()
    smi = bin_dir / "nvidia-smi"
    smi.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    smi.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    lease_stub = tmp_path / "gpu_lease_stub.py"
    lease_stub.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    monkeypatch.setenv("AGORA_GPU_LEASE_SCRIPT", str(lease_stub))
    monkeypatch.setenv("AGORA_GPU_LEASE_FILE", str(tmp_path / "stub_lease" / "t4.lock"))
    monkeypatch.setitem(sys.modules, "torch", None)


def _vram_admit(total_mib: int, floor_mib: int, used_mib: int, requested_mib: int) -> bool:
    return used_mib + requested_mib + floor_mib <= total_mib


def test_seclm_manifest_envelope_digests_and_workloads() -> None:
    assert MANIFEST_PATH.is_file()
    assert DOC_PATH.is_file()
    data = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))
    doc_text = DOC_PATH.read_text(encoding="utf-8")

    assert data["research_only"] is True
    assert data["human_checked"] is False
    assert data["prereg_id"] == "JEPA-SECLM-T4-01"
    assert (REPO_ROOT / data["companion_doc"]).is_file()

    env = data["hardware_envelope"]
    assert env["t4_total_vram_mib"] == 15360
    assert env["t4_min_free_headroom_mib"] == 4300
    assert env["t4_max_admitted_mib"] == 11060
    assert env["bf16_allowed"] is False
    assert env["require_gpu_fail_closed"] is True
    assert env["finops_monthly_cap_usd"] <= 150.0
    assert "/opt/hivemind/t4/" in env["protected_read_only_prefixes"]

    for key, expected in EXPECTED_DIGESTS.items():
        val = data["pinned_digests"][key]
        assert SHA256_RE.match(val)
        assert val == expected

    protected = tuple(env["protected_read_only_prefixes"])
    workloads = data["workloads"]
    assert len(workloads) == 3
    for w in workloads:
        assert w["workload_id"] in doc_text
        assert w["bf16_enabled"] is False
        assert set(w["goal_ids"]).issubset(VALID_GOALS)
        assert len(w["kill_criterion"].strip()) >= 20
        for target in w["writes_to"]:
            assert not any(target.startswith(p) for p in protected)
        admitted = _vram_admit(env["t4_total_vram_mib"], env["t4_min_free_headroom_mib"], 0, w["peak_vram_mib"])
        assert w["floor_4300_mib_compliant"] is admitted
        if w["requires_gpu"]:
            assert w["requires_gpu_lease"] is True
        else:
            assert w["peak_vram_mib"] == 0

    # The T4 workload is the proxy step: the manifest and the doc must not describe it as a 7B training
    t4 = next(w for w in workloads if w["requires_gpu"])
    assert t4["workload_id"] == "seclm-p1-p0-proxy-ker-v0-t4"
    assert t4["start_free_vram_mib"] == T4_JOB_REQUIRED_FREE_MIB["seclm"]
    assert "No base model is loaded" in t4["entrypoint_note"]
    assert "dream-job-6-jepa-seclm-p0-proxy-ker-v0" in t4["entrypoint_note"] and "dream-job-6-jepa-seclm-p0-proxy-ker-v0" in doc_text
    assert "AUROC <" not in t4["kill_criterion"]


def test_seclm_t4_execution_plan_and_no_pass_without_cuda(tmp_path: Path) -> None:
    ctrl = tmp_path / "agora_ctrl"
    crypto_repo = tmp_path / "SocrateAI-Scientific-CryptoShield"
    shards_dir = crypto_repo / "artifacts" / "jepa_seclm"
    shards_dir.mkdir(parents=True, exist_ok=True)

    sft_row = {
        "task_id": "v4_fips203_pair_mod_train",
        "messages": [
            {"role": "user", "content": "Validate 12-bit coeff < 3329"},
            {"role": "assistant", "content": "pub fn ok(c: u16) -> bool { c < 3329 }"},
        ],
    }
    dpo_row = {
        "pair_id": "v4_fips203_pair_mod_train__reference_vs_mutant",
        "chosen": "pub fn ok(c: u16) -> bool { c < 3329 }",
        "rejected": "pub fn ok(c: u16) -> bool { c <= 4095 }",
    }
    (shards_dir / "lora_sft_seclm.jsonl").write_text(json.dumps(sft_row) + "\n", encoding="utf-8")
    (shards_dir / "rl_dpo_seclm_pairs.jsonl").write_text(json.dumps(dpo_row) + "\n", encoding="utf-8")

    paths = AgoraPaths.resolve(control_root=ctrl)

    specs = build_free_t4_execution_plan(paths=paths, crypto_repo=crypto_repo, job_filter="seclm")
    assert len(specs) == 1
    assert specs[0].job_id == "dream-job-6-jepa-seclm-p0-proxy-ker-v0"
    assert specs[0].required_free_vram_mib == T4_JOB_REQUIRED_FREE_MIB["seclm"] == 7800
    assert specs[0].target_family == "seclm"
    assert specs[0].rl_objective == "ker_v0_seclm_dpo"
    assert specs[0].fp16 is True and specs[0].bf16 is False
    assert "lora_sft_seclm.jsonl" in specs[0].sft_dataset_path

    # CPU fallback allowed: the job runs its CPU check, which trains nothing -> not_run (exit 2), never pass
    rep_cpu = execute_free_t4_training(
        paths=paths,
        crypto_repo=crypto_repo,
        job_filter="seclm",
        steps=4,
        require_cuda=False,
        nvidia_smi_runner=lambda: None,
    )
    assert rep_cpu.status == "not_run"
    assert rep_cpu.exit_code == 2
    assert rep_cpu.execution_backend == "cpu_fallback"
    assert rep_cpu.subjects_scanned == 2
    assert [j["model_loaded"] for j in rep_cpu.jobs_executed] == [None]
    assert rep_cpu.jobs_executed[0]["ratchet_decision"]["status"] == "not_evaluated"

    # LL-42-e: nvidia-smi reports a free T4 but torch is absent (see the fixture) -> no job runs and no lease is taken
    rep_no_torch = execute_free_t4_training(
        paths=paths,
        crypto_repo=crypto_repo,
        job_filter="seclm",
        steps=4,
        require_cuda=True,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 14900, 7.5",
    )
    assert rep_no_torch.status == "not_run"
    assert rep_no_torch.exit_code == 2
    assert rep_no_torch.execution_backend == "none"
    assert not rep_no_torch.jobs_executed
    assert "CUDA preflight failed" in rep_no_torch.reason

    # CLI plan, and execute --allow-cpu-fallback (exit 2: not a T4 result)
    assert cli_main(["--control-root", str(ctrl), "t4-exec", "--mode", "plan", "--job", "seclm", "--crypto-repo", str(crypto_repo)]) == 0
    assert (
        cli_main(
            [
                "--control-root",
                str(ctrl),
                "t4-exec",
                "--mode",
                "execute",
                "--job",
                "seclm",
                "--crypto-repo",
                str(crypto_repo),
                "--steps",
                "4",
                "--allow-cpu-fallback",
            ]
        )
        == 2
    )


def test_t4_pr_watcher_accepts_seclm_and_watches_cryptoshield(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("t4_pr_watcher_seclm", REPO_ROOT / "scripts" / "t4_pr_watcher.py")
    assert spec is not None and spec.loader is not None
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)

    assert "seclm" in w.JOBS
    assert "xaviercallens/SocrateAI-Scientific-CryptoShield" in w.REPOS

    body = """```yaml
agora_task:
  id: T4-20261226-seclm
  goal_id: G5
  repo: xaviercallens/SocrateAI-Scientific-CryptoShield
  t4_job: seclm
  touched_paths: ["src/socrate_crypto/jepa_seclm_infer.py"]
```"""
    assert w.t4_job_of(body) == "seclm"

    calls: list[list[str]] = []

    def _runner(cmd: list[str], timeout: int = 0) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        out = json.dumps([{"number": 58, "headRefOid": "deadbeef", "body": body}]) if cmd[1:3] == ["pr", "list"] else "{}"
        return subprocess.CompletedProcess(cmd, 0, out, "")

    import argparse

    args = argparse.Namespace(
        repo=["xaviercallens/SocrateAI-Scientific-CryptoShield"],
        author="xaviercallens",
        state_dir=tmp_path,
        timeout=5,
        dry_run=False,
    )
    asked: list[int] = []

    def _gpu(required_mib: int) -> tuple[bool, str]:
        asked.append(required_mib)
        return True, "free"

    now = dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc)
    ev = w.one_pass(args, runner=_runner, gpu=_gpu, now=now, preflight=lambda: (True, "ok"))
    assert asked == [T4_JOB_REQUIRED_FREE_MIB["seclm"]]
    assert ev[0]["status"] == "ran" and ev[0]["job"] == "seclm" and ev[0]["commented"]
    assert ev[0]["verdict"] == "unverified"  # the stub job prints no report, so no result is claimed
    exec_cmds = [c for c in calls if "t4-exec" in c]
    assert len(exec_cmds) == 1 and exec_cmds[0][-2:] == ["--job", "seclm"]

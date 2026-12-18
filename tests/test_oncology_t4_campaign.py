"""Unit and contract tests for `agora_control.loops.oncology_t4_campaign`.

Written 2026-12-17 by Antigravity / Gemini. Not human-checked.
Feedback read: REV-2026-12-14-07. Research only; no clinical claim.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from agora_control.integrations.oncology_nbi_contract import (
    BIOLM_B2_TASKS_SHA256,
    LEANLM_ONCOLOGY_168_SHA256,
)
from agora_control.loops import oncology_t4_campaign as otc

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = REPO_ROOT / "workflows" / "oncology_t4_2phase_campaign_workflow.yaml"
RUNBOOK_PATH = REPO_ROOT / "docs" / "T4_ONCOLOGY_2PHASE_CAMPAIGN.md"
CLI_SCRIPT = REPO_ROOT / "scripts" / "run_t4_oncology_2phase_campaign.py"
SHELL_SCRIPT = REPO_ROOT / "scripts" / "run_t4_oncology_2phase_campaign.sh"


def _make_fake_repos(tmp_path: Path, *, with_k562: bool = True, with_latent_inputs: bool = True) -> dict[str, Path]:
    hm = tmp_path / "HiveMind"
    onco = tmp_path / "Oncology"
    wd = tmp_path / "work"
    (hm / "scripts").mkdir(parents=True)
    (hm / "artifacts" / "experiments").mkdir(parents=True)
    (hm / "scripts" / "run_t4_benchmark_queue.py").write_text("print('ok')\n", encoding="utf-8")
    (hm / "artifacts" / "experiments" / "T4_biolm_b2_oncology_queue.json").write_text("{}\n", encoding="utf-8")
    (hm / "artifacts" / "experiments" / "CPU_jepa_leanlm_oncology_bench_queue.json").write_text("{}\n", encoding="utf-8")
    (hm / "artifacts" / "experiments" / "oncology_leanlm_bench_tasks_168.jsonl").write_text("{}\n", encoding="utf-8")

    (onco / "sim").mkdir(parents=True)
    (onco / "orgacell" / "t4_handoff").mkdir(parents=True)
    (onco / "sim" / "nbi_architecture.py").write_text("print('ok')\n", encoding="utf-8")
    (onco / "sim" / "cellgemma_latent_probe.py").write_text("print('ok')\n", encoding="utf-8")
    (onco / "orgacell" / "t4_handoff" / "cellgemma_v2_t4_blend_gating_probe.py").write_text("print('ok')\n", encoding="utf-8")

    k562 = tmp_path / "confirm_k562_v1.npz"
    if with_k562:
        k562.write_bytes(b"npz")
    cg_dir = tmp_path / "cg_model"
    bulk = tmp_path / "bulk.npz"
    ctrl = tmp_path / "ctrl.npz"
    if with_latent_inputs:
        cg_dir.mkdir()
        bulk.write_bytes(b"bulk")
        ctrl.write_bytes(b"ctrl")

    return {
        "hm": hm,
        "onco": onco,
        "wd": wd,
        "lock": tmp_path / "locks" / "t4.lock",
        "k562": k562,
        "cg_dir": cg_dir,
        "bulk": bulk,
        "ctrl": ctrl,
    }


def _load_cli_module():
    spec = importlib.util.spec_from_file_location("run_t4_oncology_2phase_campaign", CLI_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_workflow_yaml_and_runbook_links() -> None:
    wf = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert wf["research_only"] is True
    assert wf["hardware_contract"]["bf16_enabled"] is False
    assert wf["hardware_contract"]["phase1_waiver_floor_mib"] == 1000
    assert wf["pinned_digests"]["biolm_b2_tasks_sha256"] == BIOLM_B2_TASKS_SHA256
    assert wf["pinned_digests"]["leanlm_oncology_168_sha256"] == LEANLM_ONCOLOGY_168_SHA256
    assert len(wf["stages"]) == 4
    assert SHELL_SCRIPT.is_file()
    for rel in wf["references"].values():
        assert (REPO_ROOT / rel).is_file(), f"missing workflow reference: {rel}"
    assert RUNBOOK_PATH.is_file()


def test_manifest_validation_and_protected_paths(tmp_path: Path) -> None:
    real = otc.load_demand_manifest(REPO_ROOT / otc.DEFAULT_MANIFEST_REL)
    assert real["schema_version"] == "agora.resource_demand.v1"

    with pytest.raises(FileNotFoundError):
        otc.load_demand_manifest(tmp_path / "missing.yaml")

    bad = tmp_path / "bad.yaml"
    bad.write_text("schema_version: wrong\n", encoding="utf-8")
    with pytest.raises(ValueError, match="schema"):
        otc.load_demand_manifest(bad)

    for mutate, match in (
        (lambda d: d["hardware_envelope"].__setitem__("t4_total_vram_mib", 8192), "t4_total_vram_mib"),
        (lambda d: d["hardware_envelope"].__setitem__("t4_min_free_headroom_mib", 1000), "t4_min_free_headroom_mib"),
        (lambda d: d["hardware_envelope"].__setitem__("bf16_allowed", True), "BF16"),
        (lambda d: d["pinned_digests"].__setitem__("biolm_b2_tasks_sha256", "0" * 64), "digest mismatch"),
    ):
        copy = yaml.safe_load((REPO_ROOT / otc.DEFAULT_MANIFEST_REL).read_text(encoding="utf-8"))
        mutate(copy)
        bad.write_text(yaml.safe_dump(copy), encoding="utf-8")
        with pytest.raises(ValueError, match=match):
            otc.load_demand_manifest(bad)

    with pytest.raises(ValueError, match="protected"):
        otc.assert_safe_writable("/opt/hivemind/t4/evil.pt")
    otc.assert_safe_writable(tmp_path / "safe.json")


def test_acquire_campaign_lease_script_and_contention(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = tmp_path / "t4.lock"
    script = tmp_path / "gpu_lease.py"
    script.write_text("# stub\n", encoding="utf-8")
    calls: list[list[str]] = []

    def ok_runner(argv, cwd, env, timeout_s):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "ok", "")

    with pytest.raises(ValueError, match="positive"):
        with otc.acquire_campaign_lease(owner="x", lock_path=lock, ttl_s=0):
            raise AssertionError("unreachable")

    with otc.acquire_campaign_lease(
        owner="cg_p1",
        lock_path=lock,
        ttl_s=2400,
        sets_cellgemma_lock=True,
        lease_script=script,
        runner=ok_runner,
    ) as meta:
        assert meta["used_lease_script"] is True
        assert Path(meta["pid_lock_path"]).is_file()
        assert Path(meta["cellgemma_lock_path"]).is_file()
        # Contention while held must fail and release its own script acquire call.
        with pytest.raises(RuntimeError, match="already held"):
            with otc.acquire_campaign_lease(owner="other", lock_path=lock, ttl_s=60, lease_script=script, runner=ok_runner):
                raise AssertionError("unreachable")
    assert not Path(meta["pid_lock_path"]).exists()
    assert not Path(meta["cellgemma_lock_path"]).exists()
    assert any("acquire" in c and "2400" in c for c in calls)
    assert any("release" in c for c in calls)

    def fail_runner(argv, cwd, env, timeout_s):
        return subprocess.CompletedProcess(argv, 1, "", "busy")

    with pytest.raises(RuntimeError, match="refused lease"):
        with otc.acquire_campaign_lease(owner="x", lock_path=lock, ttl_s=60, lease_script=script, runner=fail_runner):
            raise AssertionError("unreachable")

    # Env resolution branches.
    monkeypatch.setenv("AGORA_GPU_LEASE_SCRIPT", "")
    assert otc._resolve_lease_script(None) is None
    monkeypatch.setenv("AGORA_GPU_LEASE_SCRIPT", str(script))
    assert otc._resolve_lease_script(None) == script
    monkeypatch.delenv("AGORA_GPU_LEASE_SCRIPT", raising=False)
    assert otc._resolve_lease_script(None) == otc.DEFAULT_LEASE_SCRIPT

    # No-script fallback lockfile.
    with otc.acquire_campaign_lease(owner="noscr", lock_path=lock, ttl_s=60, lease_script=tmp_path / "absent.py") as m2:
        assert m2["used_lease_script"] is False
        assert lock.is_file()
    assert not lock.exists()


def test_escalation_evaluator_all_four_triggers() -> None:
    none = otc.evaluate_phase2_escalation(
        phase1_min_free_mib=2973,
        phase1_oom=False,
        phase1_timeout=False,
        latent_rho_beats_text=False,
        requires_gt8b_or_finetune=False,
    )
    assert none["should_escalate"] is False
    assert none["triggers_fired"] == []
    assert none["expected_free_vram_mib"] == 12189

    all4 = otc.evaluate_phase2_escalation(
        phase1_min_free_mib=900,
        phase1_oom=False,
        phase1_timeout=True,
        latent_rho_beats_text=True,
        requires_gt8b_or_finetune=True,
    )
    assert all4["should_escalate"] is True
    assert len(all4["triggers_fired"]) == 4


def test_plan_check_and_receipt_seal(tmp_path: Path) -> None:
    fx = _make_fake_repos(tmp_path)
    extra = tmp_path / "extra_receipt.json"
    plan = otc.run_oncology_t4_campaign(
        mode="plan",
        phase="all",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        receipt_out=extra,
        confirm_k562_npz=fx["k562"],
        cellgemma_dir=fx["cg_dir"],
        ipsc_bulk=fx["bulk"],
        ipsc_controls=fx["ctrl"],
        expect_bulk_sha="abc",
        expect_controls_sha="def",
        nvidia_smi_runner=lambda: None,
    )
    assert plan.status == "pass"
    assert plan.exit_code == 0
    assert len(plan.steps) == 7
    assert all(s["bf16_enabled"] is False for s in plan.steps)
    assert extra.is_file()
    raw = json.loads(Path(plan.receipt_path).read_text(encoding="utf-8"))
    sig = raw.pop("receipt_sha256")
    assert sig == hashlib.sha256(json.dumps(raw, sort_keys=True, ensure_ascii=False, indent=2).encode("utf-8")).hexdigest()

    # Check mode fail-closed without GPU -> exit 2.
    chk_nogpu = otc.run_oncology_t4_campaign(
        mode="check",
        phase="phase0",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        nvidia_smi_runner=lambda: None,
    )
    assert chk_nogpu.status == "not_run"
    assert chk_nogpu.exit_code == 2

    # Check mode CPU-only without GPU -> exit 0.
    chk_cpu = otc.run_oncology_t4_campaign(
        mode="check",
        phase="phase0_cpu",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        nvidia_smi_runner=lambda: None,
    )
    assert chk_cpu.status == "pass"
    assert chk_cpu.exit_code == 0

    # Check mode with live mocked T4 -> exit 0.
    chk_t4 = otc.run_oncology_t4_campaign(
        mode="check",
        phase="phase0_gpu",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 14900, 7.5",
    )
    assert chk_t4.status == "pass"
    assert chk_t4.exit_code == 0


def test_execute_full_dependency_waiver_and_vram_guards(tmp_path: Path) -> None:
    fx = _make_fake_repos(tmp_path)
    no_script = tmp_path / "no_lease.py"

    # 1. Missing prior receipt file raises.
    with pytest.raises(FileNotFoundError):
        otc.run_oncology_t4_campaign(
            mode="execute",
            phase="phase1",
            repo_root=REPO_ROOT,
            work_dir=fx["wd"],
            hivemind_repo=fx["hm"],
            oncology_repo=fx["onco"],
            prior_receipt=tmp_path / "nope.json",
            lock_path=fx["lock"],
            lease_script=no_script,
            nvidia_smi_runner=lambda: "Tesla T4, 15360, 15000, 7.5",
        )

    # 2. Phase 1 blocked when Phase 0 has not passed.
    p1_blocked = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase1",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        lock_path=fx["lock"],
        lease_script=no_script,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 15000, 7.5",
    )
    assert p1_blocked.exit_code == 2
    assert all(s["status"] == "blocked_dependency" for s in p1_blocked.steps)

    # 3. Execute Phase 0 GPU without GPU: fail-closed vs dry-run.
    p0_nogpu = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase0_gpu",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        lock_path=fx["lock"],
        lease_script=no_script,
        nvidia_smi_runner=lambda: None,
    )
    assert p0_nogpu.exit_code == 2
    assert p0_nogpu.steps[0]["status"] == "not_run"

    p0_dry = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase0_gpu",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        lock_path=fx["lock"],
        lease_script=no_script,
        allow_cpu_dry_run=True,
        nvidia_smi_runner=lambda: None,
    )
    assert p0_dry.status == "pass"
    assert p0_dry.is_cpu_fallback is True
    assert p0_dry.steps[0]["status"] == "dry_run_skipped_no_cuda"

    # 4. Execute Phase 0 GPU with low free VRAM -> blocked_vram_guard.
    p0_low = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase0_gpu",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        lock_path=fx["lock"],
        lease_script=no_script,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 8000, 7.5",
    )
    assert p0_low.exit_code == 2
    assert p0_low.steps[0]["status"] == "blocked_vram_guard"

    # 5. Execute full Phase 0 -> Phase 1 (with waiver) -> Phase 2 (deferred) using mocked T4 & runner.
    def fake_runner(argv, cwd, env, timeout_s):
        if "--embed" in argv:
            out_dir = Path(argv[argv.index("--out-dir") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "latent_embeddings.npz").write_bytes(b"emb")
        if "--analyse" in argv:
            out_dir = Path(argv[argv.index("--out-dir") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "latent_probe_result.json").write_text(
                json.dumps({"baselines": {"text_char_3gram": {"rho": 0.094}}, "layers": {"last": {"rho": 0.12}}}),
                encoding="utf-8",
            )
        return subprocess.CompletedProcess(argv, 0, "ok", "")

    # Pre-check returns 15000, post-check during CellGemma returns 2973 (>= 1000 waiver, < 4300 default).
    readings = iter(
        [
            "Tesla T4, 15360, 15000, 7.5",  # initial snap
            "Tesla T4, 15360, 15000, 7.5",  # phase0 pre
            "Tesla T4, 15360, 12000, 7.5",  # phase0 post
            "Tesla T4, 15360, 15000, 7.5",  # phase1 pre
            "Tesla T4, 15360, 2973, 7.5",   # phase1 post (empirical floor!)
        ]
    )
    full = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="all",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        lock_path=fx["lock"],
        lease_script=no_script,
        approve_phase1_waiver=True,
        confirm_k562_npz=fx["k562"],
        cellgemma_dir=fx["cg_dir"],
        ipsc_bulk=fx["bulk"],
        ipsc_controls=fx["ctrl"],
        nvidia_smi_runner=lambda: next(readings, "Tesla T4, 15360, 15000, 7.5"),
        command_runner=fake_runner,
    )
    assert full.status == "pass"
    assert full.exit_code == 0
    by_id = {s["step_id"]: s for s in full.steps}
    assert by_id["phase0_biolm_b2_t4"]["status"] == "pass"
    assert by_id["phase1_cellgemma_latent_probe_t4"]["status"] == "pass"
    assert by_id["phase1_cellgemma_latent_probe_t4"]["min_free_vram_mib_observed"] == 2973
    assert by_id["phase1_cellgemma_latent_probe_t4"]["floor_4300_mib_compliant"] is False
    assert by_id["phase1_cellgemma_latent_probe_t4"]["lease"]["cellgemma_lock_path"] != ""
    assert by_id["phase1_cellgemma_latent_analyse_cpu"]["status"] == "pass"
    assert by_id["phase2_cellgemma_option_b_spot"]["status"] == "deferred_owner_gated"
    assert full.escalation["should_escalate"] is True

    # 6. Phase 1 without waiver flag, with prior receipt from `full`.
    p1_nowaiver = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase1",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        prior_receipt=Path(full.receipt_path),
        lock_path=fx["lock"],
        lease_script=no_script,
        approve_phase1_waiver=False,
        confirm_k562_npz=fx["k562"],
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 15000, 7.5",
        command_runner=fake_runner,
    )
    b_nw = {s["step_id"]: s for s in p1_nowaiver.steps}
    assert b_nw["phase1_cellgemma_latent_probe_t4"]["status"] == "blocked_waiver_required"
    assert p1_nowaiver.exit_code == 2

    # 7. Phase 2 alone deferred -> status="deferred", exit_code=0.
    p2_def = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase2",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        prior_receipt=Path(full.receipt_path),
        lock_path=fx["lock"],
        lease_script=no_script,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 15000, 7.5",
    )
    assert p2_def.status == "deferred"
    assert p2_def.exit_code == 0

    # 8. Phase 2 approved + trigger on a T4 (15,360 < 24,576) -> blocked_vram_guard.
    p2_t4 = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase2",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        prior_receipt=Path(full.receipt_path),
        lock_path=fx["lock"],
        lease_script=no_script,
        approve_phase2_spot=True,
        requires_gt8b_or_finetune=True,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 15000, 7.5",
    )
    assert p2_t4.steps[0]["status"] == "blocked_vram_guard"

    # 9. Phase 2 approved + trigger on an L4 (24,576 MiB) -> pass!
    p2_l4 = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase2",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        prior_receipt=Path(full.receipt_path),
        lock_path=fx["lock"],
        lease_script=no_script,
        approve_phase2_spot=True,
        requires_gt8b_or_finetune=True,
        nvidia_smi_runner=lambda: "NVIDIA L4, 24576, 23000, 8.9",
        command_runner=fake_runner,
    )
    assert p2_l4.status == "pass"


def test_execute_missing_paths_timeout_and_cpu_failures(tmp_path: Path) -> None:
    fx = _make_fake_repos(tmp_path, with_k562=False)
    no_script = tmp_path / "no_lease.py"
    prior = tmp_path / "prior.json"
    prior.write_text(json.dumps({"steps": [{"step_id": "phase0_biolm_b2_t4", "status": "pass"}]}), encoding="utf-8")

    # Missing k562 npz + low VRAM for Phase 1 probe.
    r_miss = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase1",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        prior_receipt=prior,
        lock_path=fx["lock"],
        lease_script=no_script,
        approve_phase1_waiver=True,
        confirm_k562_npz=fx["k562"],
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 12000, 7.5",
    )
    bm = {s["step_id"]: s for s in r_miss.steps}
    assert bm["phase1_cellgemma_exp12_cpu"]["status"] == "not_run"
    assert bm["phase1_cellgemma_latent_probe_t4"]["status"] == "blocked_vram_guard"

    # Timeout on GPU step -> fail (exit 1) and escalation timeout trigger.
    def timeout_runner(argv, cwd, env, timeout_s):
        raise subprocess.TimeoutExpired(argv, timeout_s)

    r_to = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase1",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        prior_receipt=prior,
        lock_path=fx["lock"],
        lease_script=no_script,
        approve_phase1_waiver=True,
        confirm_k562_npz=fx["k562"],
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 15000, 7.5",
        command_runner=timeout_runner,
    )
    assert r_to.status == "fail"
    assert r_to.exit_code == 1
    assert "phase1_wall_time_exceeds_t4_lease_window" in r_to.escalation["triggers_fired"]

    # CPU rc=2 -> not_run; CPU rc=1 -> fail.
    r_c2 = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase0_cpu",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        command_runner=lambda a, c, e, t: subprocess.CompletedProcess(a, 2, "", "no lake"),
    )
    assert r_c2.status == "not_run"
    assert r_c2.exit_code == 2

    r_c1 = otc.run_oncology_t4_campaign(
        mode="execute",
        phase="phase0_cpu",
        repo_root=REPO_ROOT,
        work_dir=fx["wd"],
        hivemind_repo=fx["hm"],
        oncology_repo=fx["onco"],
        command_runner=lambda a, c, e, t: subprocess.CompletedProcess(a, 1, "", "boom"),
    )
    assert r_c1.status == "fail"
    assert r_c1.exit_code == 1

    # Default command runner smoke check.
    proc = otc._default_command_runner([sys.executable, "-c", "print('hi')"], tmp_path, {}, 10)
    assert proc.returncode == 0 and "hi" in proc.stdout


def test_cli_entrypoint_plan_mode(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fx = _make_fake_repos(tmp_path)
    mod = _load_cli_module()
    rc = mod.main(
        [
            "--mode",
            "plan",
            "--phase",
            "phase0",
            "--work-dir",
            str(fx["wd"]),
            "--hivemind-repo",
            str(fx["hm"]),
            "--oncology-repo",
            str(fx["onco"]),
            "--allow-cpu-dry-run",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "plan"
    assert len(payload["steps"]) == 3


def test_firewall_sanity_failure_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fx = _make_fake_repos(tmp_path)
    monkeypatch.setattr(otc, "evaluate_nbi_edge", lambda *a, **kw: type("D", (), {"allowed": True})())
    with pytest.raises(RuntimeError, match="firewall sanity"):
        otc.run_oncology_t4_campaign(
            mode="plan",
            repo_root=REPO_ROOT,
            work_dir=fx["wd"],
            hivemind_repo=fx["hm"],
            oncology_repo=fx["onco"],
        )


def _write_ext_b2(tmp_path: Path, *, selected_iter: int = 0, verdict: str = "NOT_MET") -> tuple[Path, Path]:
    tr = tmp_path / "b2_train.json"
    rs = tmp_path / "b2_rescore.json"
    tr.write_text(
        json.dumps(
            {
                "tasks_sha256": BIOLM_B2_TASKS_SHA256,
                "n_validation": 12,
                "n_test_ext": 12,
                "selected_iteration": selected_iter,
                "history": [{"iteration": 0, "val_composite": 65.56}],
                "gpu_seconds": 14682.0,
                "stop_reason": "gpu budget reached before iteration 2",
            }
        ),
        encoding="utf-8",
    )
    rs.write_text(
        json.dumps(
            {
                "schema": "hivemind.jepa_x.rescore.v1",
                "domain": "bio",
                "verdict": verdict,
                "composite_published_mean": 85.73,
                "composite_published_range": [80.98, 89.73],
                "rankme": 54.619,
                "target_mean_ge": 94.0,
            }
        ),
        encoding="utf-8",
    )
    return tr, rs


def test_external_biolm_b2_receipt_validation_and_unlock(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fx = _make_fake_repos(tmp_path)
    no_script = tmp_path / "no_lease.py"
    tr, rs = _write_ext_b2(tmp_path, selected_iter=0, verdict="NOT_MET")

    # Validation error branches.
    with pytest.raises(FileNotFoundError):
        otc.load_external_biolm_b2_receipt(tmp_path / "missing.json")
    with pytest.raises(FileNotFoundError):
        otc.load_external_biolm_b2_receipt(tr, tmp_path / "missing_rs.json")
    with pytest.raises(ValueError, match="requires --external-biolm-b2-receipt"):
        otc.run_oncology_t4_campaign(mode="plan", repo_root=REPO_ROOT, work_dir=fx["wd"], external_biolm_b2_rescore=rs)

    bad_sha = tmp_path / "bad_sha.json"
    bad_sha.write_text(json.dumps({"tasks_sha256": "0" * 64}), encoding="utf-8")
    with pytest.raises(ValueError, match="tasks_sha256 mismatch"):
        otc.load_external_biolm_b2_receipt(bad_sha)

    bad_split = tmp_path / "bad_split.json"
    bad_split.write_text(json.dumps({"tasks_sha256": BIOLM_B2_TASKS_SHA256, "n_validation": 3, "n_test_ext": 2}), encoding="utf-8")
    with pytest.raises(ValueError, match="amendment floor"):
        otc.load_external_biolm_b2_receipt(bad_split)

    bad_hist = tmp_path / "bad_hist.json"
    bad_hist.write_text(json.dumps({"tasks_sha256": BIOLM_B2_TASKS_SHA256, "n_validation": 12, "n_test_ext": 12}), encoding="utf-8")
    with pytest.raises(ValueError, match="selected_iteration"):
        otc.load_external_biolm_b2_receipt(bad_hist)

    tr_it1, rs_met = _write_ext_b2(tmp_path / "met", selected_iter=1, verdict="MET") if (tmp_path / "met").mkdir() or True else (tr, rs)
    with pytest.raises(ValueError, match="selected iteration > 0"):
        otc.load_external_biolm_b2_receipt(tr_it1)
    met_info = otc.load_external_biolm_b2_receipt(tr_it1, rs_met)
    assert met_info["status"] == "completed_met_external" and met_info["gate_met"] is True and met_info["promoted"] is True

    bad_rs = tmp_path / "bad_rs.json"
    bad_rs.write_text(json.dumps({"schema": "wrong", "domain": "bio"}), encoding="utf-8")
    with pytest.raises(ValueError, match="schema/domain"):
        otc.load_external_biolm_b2_receipt(tr, bad_rs)
    bad_rs.write_text(json.dumps({"schema": "hivemind.jepa_x.rescore.v1", "domain": "bio", "verdict": "MAYBE"}), encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported"):
        otc.load_external_biolm_b2_receipt(tr, bad_rs)

    # Without rescore, selected_iteration == 0 resolves honestly to NOT_MET.
    no_rs = otc.load_external_biolm_b2_receipt(tr)
    assert no_rs["status"] == "completed_not_met_external" and no_rs["rescore"] is None

    # Check mode: phase0 with external B2 needs 0 GPU; phase1 needs 14,360 MiB (12,000 fails, 15,000 passes).
    chk_p0 = otc.run_oncology_t4_campaign(
        mode="check", phase="phase0", repo_root=REPO_ROOT, work_dir=fx["wd"],
        hivemind_repo=fx["hm"], oncology_repo=fx["onco"],
        external_biolm_b2_receipt=tr, external_biolm_b2_rescore=rs,
        nvidia_smi_runner=lambda: None,
    )
    assert chk_p0.exit_code == 0 and chk_p0.satisfied_external_step_ids == ("phase0_biolm_b2_t4",)
    chk_p1_low = otc.run_oncology_t4_campaign(
        mode="check", phase="phase1", repo_root=REPO_ROOT, work_dir=fx["wd"],
        hivemind_repo=fx["hm"], oncology_repo=fx["onco"],
        external_biolm_b2_receipt=tr,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 12000, 7.5",
    )
    assert chk_p1_low.exit_code == 2

    # Execute phase0 skips re-running BioLM B2, records completed_not_met_external, keeps passed_step_ids honest.
    ran_cmds: list[list[str]] = []

    def fake_runner(argv, cwd, env, timeout_s):
        ran_cmds.append(argv)
        if "--embed" in argv:
            od = Path(argv[argv.index("--out-dir") + 1])
            od.mkdir(parents=True, exist_ok=True)
            (od / "latent_embeddings.npz").write_bytes(b"emb")
        if "--analyse" in argv:
            od = Path(argv[argv.index("--out-dir") + 1])
            od.mkdir(parents=True, exist_ok=True)
            (od / "latent_probe_result.json").write_text(json.dumps({"baselines": {"text_char_3gram": {"rho": 0.094}}, "layers": {"last": {"rho": 0.05}}}), encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, "ok", "")

    p0 = otc.run_oncology_t4_campaign(
        mode="execute", phase="phase0", repo_root=REPO_ROOT, work_dir=fx["wd"],
        hivemind_repo=fx["hm"], oncology_repo=fx["onco"],
        external_biolm_b2_receipt=tr, external_biolm_b2_rescore=rs,
        lock_path=fx["lock"], lease_script=no_script,
        nvidia_smi_runner=lambda: None, command_runner=fake_runner,
    )
    assert p0.exit_code == 0
    assert "phase0_biolm_b2_t4" not in p0.passed_step_ids
    assert "phase0_biolm_b2_t4" in p0.satisfied_external_step_ids
    assert p0.steps[0]["status"] == "completed_not_met_external"
    assert p0.steps[0]["gate_met"] is False and p0.steps[0]["promoted"] is False
    assert not any("T4_biolm_b2_oncology_queue.json" in " ".join(c) for c in ran_cmds)

    # Prior receipt from p0 carries satisfied_external_step_ids and unlocks Phase 1 without re-passing --external-*.
    p1 = otc.run_oncology_t4_campaign(
        mode="execute", phase="phase1", repo_root=REPO_ROOT, work_dir=fx["wd"],
        hivemind_repo=fx["hm"], oncology_repo=fx["onco"],
        prior_receipt=Path(p0.receipt_path),
        lock_path=fx["lock"], lease_script=no_script,
        approve_phase1_waiver=True,
        confirm_k562_npz=fx["k562"], cellgemma_dir=fx["cg_dir"],
        ipsc_bulk=fx["bulk"], ipsc_controls=fx["ctrl"],
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 15000, 7.5",
        command_runner=fake_runner,
    )
    assert p1.exit_code == 0 and p1.status == "pass"
    assert "phase0_biolm_b2_t4" not in p1.passed_step_ids
    assert "phase1_cellgemma_latent_probe_t4" in p1.passed_step_ids
    assert "phase0_biolm_b2_t4" in p1.satisfied_external_step_ids

    # CLI flags in plan mode.
    mod = _load_cli_module()
    rc = mod.main(["--mode", "plan", "--phase", "phase1", "--work-dir", str(fx["wd"]), "--hivemind-repo", str(fx["hm"]), "--oncology-repo", str(fx["onco"]), "--external-biolm-b2-receipt", str(tr), "--external-biolm-b2-rescore", str(rs)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["satisfied_external_step_ids"] == ["phase0_biolm_b2_t4"]


def test_waiter_shell_script_guards(tmp_path: Path) -> None:
    waiter = REPO_ROOT / "scripts" / "run_t4_oncology_when_free.sh"
    assert waiter.is_file()
    syn = subprocess.run(["bash", "-n", str(waiter)], capture_output=True, text=True, check=False)
    assert syn.returncode == 0, syn.stderr

    hlp = subprocess.run(["bash", str(waiter), "--help"], capture_output=True, text=True, check=False)
    assert hlp.returncode == 0 and "--wait-hours" in hlp.stdout

    wd = tmp_path / "work" / "oncology_t4_campaign"
    pause = tmp_path / "PAUSE"
    pause.write_text("paused\n", encoding="utf-8")
    p_res = subprocess.run(
        ["bash", str(waiter), "--skip-phase0-cpu", "--once", "--work-dir", str(wd), "--pause-file", str(pause)],
        capture_output=True, text=True, check=False,
    )
    assert p_res.returncode == 0 and "pause file exists" in p_res.stdout
    pause.unlink()

    # Fake busy nvidia-smi -> exit 75 (EX_TEMPFAIL).
    fake_smi = tmp_path / "fake_smi.sh"
    fake_smi.write_text("#!/usr/bin/env bash\necho '8000, 7360, 65'\n", encoding="utf-8")
    fake_smi.chmod(0o755)
    busy = subprocess.run(
        ["bash", str(waiter), "--skip-phase0-cpu", "--once", "--no-auto-external-b2", "--work-dir", str(wd), "--pause-file", str(pause)],
        env={**{"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tmp_path)}, "NVIDIA_SMI_BIN": str(fake_smi), "AGORA_GPU_LEASE_SCRIPT": ""},
        capture_output=True, text=True, check=False,
    )
    assert busy.returncode == 75 and "EX_TEMPFAIL" in busy.stdout

    # Idempotent skip when prior receipt already passed phase1 probe.
    wd.mkdir(parents=True, exist_ok=True)
    (wd / "oncology_t4_campaign_receipt.json").write_text(json.dumps({"passed_step_ids": ["phase1_cellgemma_latent_probe_t4"]}), encoding="utf-8")
    done = subprocess.run(
        ["bash", str(waiter), "--skip-phase0-cpu", "--once", "--no-auto-external-b2", "--work-dir", str(wd), "--pause-file", str(pause)],
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tmp_path)},
        capture_output=True, text=True, check=False,
    )
    assert done.returncode == 0 and "already passed" in done.stdout

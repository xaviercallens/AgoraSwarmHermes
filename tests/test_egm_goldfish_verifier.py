"""Unit, adversarial negative-control, and integration tests for Google EGM Independent T4 Verifier."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import urllib.error
from pathlib import Path
from typing import Any

import pytest
import yaml

from agora_control.cli import main as agora_cli_main
from agora_control.loops.egm_goldfish_verifier import (
    GOLDFISH_STAGES,
    apply_egm_cpu_pinning,
    build_elephant_spec_manifest,
    canonical_model_family,
    enforce_distinct_verifier_family,
    query_goldfish_ollama_stateless,
    run_deterministic_second_path_checks,
    run_egm_drift_report,
    run_egm_goldfish_t4_verification,
    validate_goldfish_context_isolation,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_clean_target_repo(base: Path) -> Path:
    repo = base / "mock_quantum_repo"
    (repo / "prereg").mkdir(parents=True)
    (repo / "scripts").mkdir(parents=True)
    (repo / "solvers").mkdir(parents=True)
    (repo / "verification").mkdir(parents=True)

    prereg = {
        "id": "QC-EGM-TEST-1",
        "hypotheses": {"H-1": "Exact E8 LUT and coverage >= 95%."},
        "negative_controls": {"NC-1": "Planted stub rejected."},
        "stop_criterion": "Halt if coverage < 95%.",
        "target_metric_honest": {
            "statement_coverage_min_pct": 95.0,
            "combined_line_branch_coverage_min_pct": 90.0,
            "ruff_errors_max": 0,
            "mypy_errors_max": 0,
        },
    }
    (repo / "prereg" / "QC-EGM-TEST-1.json").write_text(json.dumps(prereg, indent=2), encoding="utf-8")

    (repo / "solvers" / "clean_solver.py").write_text(
        '"""Clean deterministic solver."""\n\n\ndef add_exact(a: int, b: int) -> int:\n    return a + b\n',
        encoding="utf-8",
    )
    (repo / "scripts" / "lint_forbidden_wording.py").write_text(
        "import sys\nprint('OK: 0 forbidden hits')\nsys.exit(0)\n",
        encoding="utf-8",
    )

    receipt_data = {
        "coverage": {"statement_pct": 99.1, "combined_pct": 98.2},
        "ruff": {"errors": 0},
        "mypy": {"errors": 0},
    }
    rpath = repo / "verification" / "out_w25_audit_coverage_receipt.json"
    rpath.write_text(json.dumps(receipt_data, indent=2), encoding="utf-8")
    rhash = hashlib.sha256(rpath.read_bytes()).hexdigest()
    (repo / "verification" / "out_w25_audit_coverage_receipt.sha256").write_text(
        f"{rhash}  {rpath.name}\n",
        encoding="utf-8",
    )
    return repo


def test_canonical_model_family_and_distinct_rule() -> None:
    assert canonical_model_family("gemini-2.5-pro") == "gemini"
    assert canonical_model_family("claude-3-7-sonnet") == "claude"
    assert canonical_model_family("qwen2.5-coder:7b") == "qwen"
    assert canonical_model_family("gemma2:9b") == "gemma"
    assert canonical_model_family("custom-local:v1") == "custom"
    assert canonical_model_family("   ") == ""

    ok, msg = enforce_distinct_verifier_family("gemini-2.5-pro", "qwen2.5-coder:7b")
    assert ok and "gemini!=qwen" in msg

    # Negative control: same model family MUST be rejected
    bad_ok, bad_msg = enforce_distinct_verifier_family("gemini-2.5-pro", "gemini-2.5-flash")
    assert not bad_ok
    assert "EGM_PRODUCER_VERIFIER_COLLISION" in bad_msg

    empty_ok, _ = enforce_distinct_verifier_family("", "qwen2.5-coder:7b")
    assert not empty_ok


def test_goldfish_context_isolation_firewall_and_negative_controls() -> None:
    clean = {
        "goldfish_session_id": "gf-1-abcdef123456",
        "fresh_context_isolated": True,
        "files_included": ["prereg/QC-W25.json", "solvers/clean.py"],
    }
    assert validate_goldfish_context_isolation(clean) == []

    # Negative controls: missing isolation flag, empty session id, producer chat key, forbidden file
    contaminated = {
        "goldfish_session_id": "",
        "fresh_context_isolated": False,
        "nested": [{"chat_history": ["producer secret reasoning"]}],
        "files_included": ["LL.md", "verification/QC_W25_audit.md", "logs/transcript.jsonl"],
    }
    violations = validate_goldfish_context_isolation(contaminated)
    assert len(violations) >= 5
    assert all("EGM_CONTEXT_CONTAMINATION" in v for v in violations)


def test_egm_cpu_dry_run_pass_and_artifacts(tmp_path: Path) -> None:
    repo = _make_clean_target_repo(tmp_path)
    work = tmp_path / "work"
    receipt_out = tmp_path / "final_receipt.json"

    rep = run_egm_goldfish_t4_verification(
        target_repo=repo,
        work_dir=work,
        producer_model="gemini-2.5-pro",
        verifier_model="qwen2.5-coder:7b",
        receipt_out=receipt_out,
        require_cuda=False,
        allow_cpu_dry_run=True,
        nvidia_smi_runner=lambda: None,
    )
    assert rep["status"] == "pass"
    assert rep["exit_code"] == 0
    assert rep["execution_backend"] == "cpu_dry_run"
    assert rep["subjects_scanned"] >= 3
    assert len(rep["goldfish_stages"]) == len(GOLDFISH_STAGES)
    assert all(st["fresh_context_isolated"] for st in rep["goldfish_stages"])
    assert rep["drift_report"]["target_repo_immutable"] is True
    assert rep["drift_report"]["sidecars_checked"] == 1
    assert rep["drift_report"]["receipt_metric_checks"] == 1
    assert rep["drift_report"]["drift_clean"] is True
    assert "awaiting H-TIER" in rep["verdict"]
    assert Path(rep["artifacts"]["drift_report_md"]).is_file()
    assert Path(rep["artifacts"]["verification_report_md"]).is_file()
    assert receipt_out.is_file()
    assert receipt_out.with_suffix(".sha256").is_file()


def test_egm_live_t4_gpu_mode_with_stateless_ollama_and_lease(tmp_path: Path) -> None:
    repo = _make_clean_target_repo(tmp_path)
    work = tmp_path / "t4_work"
    seen_payloads: list[dict[str, Any]] = []

    def fake_http_post(url: str, body: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        seen_payloads.append(body)
        if body["model"] == "qwen2.5-coder:7b":
            raise urllib.error.HTTPError(url, 404, "not found", hdrs=None, fp=None)  # type: ignore[arg-type]
        return {"message": {"content": f"Cold Goldfish critique OK for {body['model']}."}}

    rep = run_egm_goldfish_t4_verification(
        target_repo=repo,
        work_dir=work,
        producer_model="claude-3-7-sonnet",
        verifier_model="qwen2.5-coder:7b",
        require_cuda=True,
        allow_cpu_dry_run=False,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 12400, 7.5",
        http_post=fake_http_post,
        lease_script=tmp_path / "nonexistent_lease.py",
    )
    assert rep["status"] == "pass"
    assert rep["exit_code"] == 0
    assert rep["execution_backend"] == "ollama_device_unverified"
    assert rep["gpu_lease"]["acquired"] is True
    assert not (work / "locks" / "egm_goldfish_t4.lock").exists()
    # Every stateless Ollama call MUST enforce keep_alive=0 and exactly 2 messages (no chat history)
    assert len(seen_payloads) >= len(GOLDFISH_STAGES)
    assert all(p["keep_alive"] == 0 for p in seen_payloads)
    assert all(len(p["messages"]) == 2 for p in seen_payloads)
    assert all(st["llm_model_used"] == "gemma2:9b" for st in rep["goldfish_stages"])


def test_egm_negative_controls_fail_closed(tmp_path: Path) -> None:
    repo = _make_clean_target_repo(tmp_path)
    work = tmp_path / "neg_work"

    # NC-1: Producer == Verifier family collision -> FAIL (exit 1)
    rep_coll = run_egm_goldfish_t4_verification(
        target_repo=repo,
        work_dir=work,
        producer_model="gemini-2.5-pro",
        verifier_model="gemini-2.5-flash",
        allow_cpu_dry_run=True,
        nvidia_smi_runner=lambda: None,
    )
    assert rep_coll["status"] == "fail"
    assert rep_coll["exit_code"] == 1

    # NC-2: Busy live GPU (< 4,300 MiB free VRAM) MUST fail closed even with allow_cpu_dry_run=True!
    rep_busy = run_egm_goldfish_t4_verification(
        target_repo=repo,
        work_dir=work,
        producer_model="gemini-2.5-pro",
        verifier_model="qwen2.5-coder:7b",
        allow_cpu_dry_run=True,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 2900, 7.5",
    )
    assert rep_busy["status"] == "not_run"
    assert rep_busy["exit_code"] == 2

    # NC-3: Missing GPU with require_cuda=True and allow_cpu_dry_run=False -> E5 not_run (exit 2)
    rep_nocuda = run_egm_goldfish_t4_verification(
        target_repo=repo,
        work_dir=work,
        producer_model="gemini-2.5-pro",
        verifier_model="qwen2.5-coder:7b",
        require_cuda=True,
        allow_cpu_dry_run=False,
        nvidia_smi_runner=lambda: None,
    )
    assert rep_nocuda["status"] == "not_run"
    assert rep_nocuda["exit_code"] == 2

    # NC-4: Context contamination injected into Goldfish input -> halted immediately (exit 1)
    rep_contam = run_egm_goldfish_t4_verification(
        target_repo=repo,
        work_dir=work,
        producer_model="gemini-2.5-pro",
        verifier_model="qwen2.5-coder:7b",
        allow_cpu_dry_run=True,
        nvidia_smi_runner=lambda: None,
        extra_goldfish_context={"producer_reasoning": "trust me, this is fine"},
    )
    assert rep_contam["status"] == "fail"
    assert rep_contam["exit_code"] == 1
    assert len(rep_contam["goldfish_stages"]) == 1
    assert rep_contam["goldfish_stages"][0]["fresh_context_isolated"] is False

    # NC-5: Protected Rule R-82 output path refused
    with pytest.raises(PermissionError, match="Rule R-82"):
        run_egm_goldfish_t4_verification(
            target_repo=repo,
            work_dir=Path("/opt/hivemind/t4/bad_egm"),
            allow_cpu_dry_run=True,
            nvidia_smi_runner=lambda: None,
        )

    # NC-6: Empty repository -> E5 not_run (exit 2)
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    rep_empty = run_egm_goldfish_t4_verification(
        target_repo=empty_repo,
        work_dir=work,
        allow_cpu_dry_run=True,
        nvidia_smi_runner=lambda: None,
    )
    assert rep_empty["status"] == "not_run"
    assert rep_empty["exit_code"] == 2

    # NC-7: Missing target repository -> not_run (exit 2)
    rep_missing = run_egm_goldfish_t4_verification(
        target_repo=tmp_path / "does_not_exist",
        work_dir=work,
        allow_cpu_dry_run=True,
        nvidia_smi_runner=lambda: None,
    )
    assert rep_missing["status"] == "not_run"
    assert rep_missing["exit_code"] == 2


def test_egm_catches_drift_sidecar_tamper_forbidden_wording_and_stubs(tmp_path: Path) -> None:
    repo = _make_clean_target_repo(tmp_path)
    # Plant: (a) forbidden wording in prereg, (b) stub pass in solver, (c) tampered SHA-256 sidecar, (d) low coverage
    (repo / "solvers" / "bad_stub.py").write_text("def broken(x):\n    pass\n", encoding="utf-8")
    (repo / "solvers" / "bad_lean.lean").write_text("theorem bad : True := by sorry\n", encoding="utf-8")
    (repo / "solvers" / "bad_rust.rs").write_text("fn f() { todo!(); }\n", encoding="utf-8")
    (repo / "prereg" / "QC-BAD.json").write_text(
        json.dumps(
            {
                "id": "QC-BAD",
                "claim": "This proves quantum advantage with zero axioms and is fully verified.",
                "target_metric_honest": {
                    "statement_coverage_min_pct": 95.0,
                    "combined_line_branch_coverage_min_pct": 90.0,
                    "ruff_errors_max": 0,
                    "mypy_errors_max": 0,
                },
            }
        ),
        encoding="utf-8",
    )
    (repo / "verification" / "out_w25_audit_coverage_receipt.json").write_text(
        json.dumps(
            {
                "coverage": {"statement_pct": 80.0, "combined_pct": 75.0},
                "ruff": {"errors": 3},
                "mypy": {"errors": 1},
            }
        ),
        encoding="utf-8",
    )
    # Sidecar still has old hash -> mismatch!

    rep = run_egm_goldfish_t4_verification(
        target_repo=repo,
        work_dir=tmp_path / "drift_work",
        allow_cpu_dry_run=True,
        nvidia_smi_runner=lambda: None,
    )
    assert rep["status"] == "fail"
    assert rep["exit_code"] == 1
    drift_codes = {f["code"] for f in rep["drift_report"]["drift_findings"]}
    assert "EGM_SHA256_SIDECAR_MISMATCH" in drift_codes
    assert "EGM_PREREG_METRIC_DRIFT" in drift_codes

    all_stage_codes = {f["code"] for st in rep["goldfish_stages"] for f in st["findings"]}
    assert "GWAYA_AST_ZERO_STUB" in all_stage_codes
    assert "ELENCHUS_SORRY_OR_ADMIT" in all_stage_codes
    assert "GWAYA_RUST_STUB" in all_stage_codes
    assert "FORBIDDEN_ZERO_AXIOMS" in all_stage_codes
    assert "FORBIDDEN_FULLY_VERIFIED" in all_stage_codes
    assert "FORBIDDEN_QUANTUM_ADVANTAGE" in all_stage_codes
    assert "EGM_READINESS_NO_GO" in all_stage_codes


def test_drift_report_detects_target_repo_mutation(tmp_path: Path) -> None:
    repo = _make_clean_target_repo(tmp_path)
    manifest, pre_hashes = build_elephant_spec_manifest(
        repo,
        producer_model="gemini-2.5-pro",
        verifier_model="qwen2.5-coder:7b",
    )
    # Simulate an unauthorized mutation during audit
    (repo / "solvers" / "clean_solver.py").write_text("# tampered\n", encoding="utf-8")
    drift = run_egm_drift_report(repo, manifest=manifest, pre_hashes=pre_hashes)
    assert drift["target_repo_immutable"] is False
    assert "solvers/clean_solver.py" in drift["mutated_files"]
    assert any(f["code"] == "EGM_TARGET_REPO_MUTATED" for f in drift["drift_findings"])


def test_ollama_ssrf_guard_and_all_models_unavailable() -> None:
    with pytest.raises(ValueError, match="SSRF guard"):
        query_goldfish_ollama_stateless(
            stage_name="stage1_zoom_out_architecture",
            persona_prompt="test",
            cold_bundle_text="{}",
            ollama_url="https://evil.example.com/api/chat",
        )

    def always_fail(url: str, body: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        raise ConnectionRefusedError("down")

    res = query_goldfish_ollama_stateless(
        stage_name="stage1_zoom_out_architecture",
        persona_prompt="test",
        cold_bundle_text="{}",
        model_chain=("qwen2.5-coder:7b",),
        http_post=always_fail,
    )
    assert res["ok"] is False
    assert res["model_used"] is None
    assert res["errors"]


def test_deterministic_second_path_and_cpu_pinning_helper(tmp_path: Path) -> None:
    repo = _make_clean_target_repo(tmp_path)
    ok_res = run_deterministic_second_path_checks(repo)
    assert ok_res["all_passed"] is True
    assert ok_res["math_spotcheck"]["all_ok"] is True

    fail_res = run_deterministic_second_path_checks(
        repo,
        oracle_commands=[[sys.executable, "-c", "import sys; sys.exit(1)"]],
    )
    assert fail_res["all_passed"] is False

    pin = apply_egm_cpu_pinning()
    assert "cpu_count" in pin


def test_cli_script_and_agora_ctl_and_waiter_wrapper(tmp_path: Path) -> None:
    repo = _make_clean_target_repo(tmp_path)
    work = tmp_path / "cli_work"

    # 1. agora-ctl egm-verify CPU dry-run
    rc = agora_cli_main(
        [
            "egm-verify",
            "--allow-cpu-dry-run",
            "--target-repo",
            str(repo),
            "--producer-model",
            "gemini-2.5-pro",
            "--verifier-model",
            "qwen2.5-coder:7b",
            "--work-dir",
            str(work / "ctl"),
        ]
    )
    assert rc == 0

    # 2. Standalone python script CPU dry-run
    env = dict(os.environ)
    env["CUDA_VISIBLE_DEVICES"] = ""
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "run_egm_goldfish_t4_verifier.py"),
            "--allow-cpu-dry-run",
            "--target-repo",
            str(repo),
            "--work-dir",
            str(work / "script"),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    parsed = json.loads(proc.stdout)
    assert parsed["status"] == "pass"

    # 3. Waiter shell script: --once without nvidia-smi exits 75 (EX_TEMPFAIL)
    env_no_gpu = dict(env)
    env_no_gpu["NVIDIA_SMI_BIN"] = "nonexistent-nvidia-smi-bin"
    env_no_gpu["AGORA_CONTROL_ROOT"] = str(work / "waiter")
    wait_busy = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "run_egm_goldfish_t4_when_free.sh"),
            "--once",
            "--target-repo",
            str(repo),
            "--work-dir",
            str(work / "waiter_busy"),
        ],
        env=env_no_gpu,
        capture_output=True,
        text=True,
        check=False,
    )
    assert wait_busy.returncode == 75

    # 4. Waiter shell script: --allow-cpu-dry-run runs end-to-end cleanly
    wait_dry = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "run_egm_goldfish_t4_when_free.sh"),
            "--allow-cpu-dry-run",
            "--target-repo",
            str(repo),
            "--work-dir",
            str(work / "waiter_dry"),
        ],
        env=env_no_gpu,
        capture_output=True,
        text=True,
        check=False,
    )
    assert wait_dry.returncode == 0, wait_dry.stderr

    # 5. Waiter shell script: PAUSE kill-switch skips cleanly (exit 0)
    pause_file = tmp_path / "PAUSE"
    pause_file.write_text("paused\n", encoding="utf-8")
    wait_pause = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "run_egm_goldfish_t4_when_free.sh"),
            "--pause-file",
            str(pause_file),
            "--target-repo",
            str(repo),
            "--work-dir",
            str(work / "waiter_pause"),
        ],
        env=env_no_gpu,
        capture_output=True,
        text=True,
        check=False,
    )
    assert wait_pause.returncode == 0
    assert "SKIPPED: pause file exists" in wait_pause.stdout


def test_egm_workflow_yaml_schema() -> None:
    wf_path = REPO_ROOT / "workflows" / "egm_goldfish_t4_verifier_workflow.yaml"
    data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    assert data["schema"] == "agora.hermes.egm_goldfish_t4_verifier/1.0"
    assert set(data["served_goals"]) >= {"G0", "G2", "G4"}
    assert data["hardware_and_finops_guards"]["min_free_vram_mib"] == 4300
    assert data["hardware_and_finops_guards"]["coexistence_cap_mib"] == 4800
    assert data["egm_isolation_invariants"]["goldfish_zero_context_required"] is True
    assert "H-TIER" in data["human_gates_never_crossed_autonomously"]
    assert "H-GCP" in data["human_gates_never_crossed_autonomously"]


def test_egm_edge_cases_parse_errors_missing_files_and_ollama_warn(tmp_path: Path) -> None:
    repo = _make_clean_target_repo(tmp_path)
    (repo / "prereg" / "BAD_SYNTAX.json").write_text("{not valid json", encoding="utf-8")
    (repo / "prereg" / "NO_NC.json").write_text(json.dumps({"id": "NO_NC", "hypotheses": {"H1": "x"}}), encoding="utf-8")
    fake_tok = "ghp_" + ("1234567890" * 3) + "123456\n"
    (repo / "solvers" / "notes.txt").write_text(fake_tok, encoding="utf-8")
    (repo / "verification" / "out_w25_audit_coverage_receipt.json").write_text("{broken", encoding="utf-8")

    # Explicit prereg_paths & target_files + failing oracle + unreachable Ollama in T4 mode
    def fail_post(url: str, body: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        raise ConnectionRefusedError("ollama offline")

    rep = run_egm_goldfish_t4_verification(
        target_repo=repo,
        work_dir=tmp_path / "edge_work",
        producer_model="claude-3-7-sonnet",
        verifier_model="qwen2.5-coder:7b",
        prereg_paths=[Path("prereg/BAD_SYNTAX.json"), Path("prereg/NO_NC.json")],
        target_files=[Path("solvers/notes.txt"), Path("solvers/clean_solver.py")],
        oracle_commands=[[sys.executable, "-c", "import sys; sys.exit(1)"]],
        require_cuda=True,
        allow_cpu_dry_run=False,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 12000, 7.5",
        http_post=fail_post,
        lease_script=tmp_path / "no_lease.py",
    )
    assert rep["status"] == "fail"
    codes = {f["code"] for st in rep["goldfish_stages"] for f in st["findings"]}
    assert "EGM_PREREG_PARSE_FAIL" in codes
    assert "EGM_MISSING_NEGATIVE_CONTROLS" in codes
    assert "SECRET_TOKEN_LEAK" in codes
    assert "EGM_ORACLE_COMMAND_FAIL" in codes
    assert "EGM_T4_OLLAMA_UNAVAILABLE" in codes
    drift_codes = {f["code"] for f in rep["drift_report"]["drift_findings"]}
    assert "EGM_RECEIPT_PARSE_ERROR" in drift_codes

    # Disappeared file detection in drift report
    manifest, pre_hashes = build_elephant_spec_manifest(
        repo,
        prereg_paths=[Path("prereg/NO_NC.json")],
        target_files=[Path("solvers/clean_solver.py")],
        producer_model="gemini-2.5-pro",
        verifier_model="qwen2.5-coder:7b",
    )
    (repo / "solvers" / "clean_solver.py").unlink()
    drift = run_egm_drift_report(repo, manifest=manifest, pre_hashes=pre_hashes)
    assert drift["target_repo_immutable"] is False
    assert any("disappeared" in f["message"] for f in drift["drift_findings"])


def test_waiter_pr27_lease_free_false_and_utc_window_and_skill_installer(tmp_path: Path) -> None:
    repo = _make_clean_target_repo(tmp_path)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_smi = fake_bin / "fake-nvidia-smi"
    fake_smi.write_text("#!/usr/bin/env bash\necho '12000, 1000, 5'\n", encoding="utf-8")
    fake_smi.chmod(0o755)

    fake_lease = tmp_path / "fake_gpu_lease.py"
    fake_lease.write_text('print(\'{"free": false, "holder": "other_job"}\')\n', encoding="utf-8")

    env_base = dict(os.environ)
    env_base["CUDA_VISIBLE_DEVICES"] = ""
    env_base["NVIDIA_SMI_BIN"] = str(fake_smi)
    env_base["AGORA_GPU_LEASE_SCRIPT"] = str(fake_lease)
    env_base["AGORA_CONTROL_ROOT"] = str(tmp_path / "ctl")

    # 1. Held lease printing `"free": false` (PR #27 format) MUST block with exit 75
    env_day = dict(env_base, EGM_TEST_UTC_HOUR="12")
    res_lease = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "run_egm_goldfish_t4_when_free.sh"),
            "--once",
            "--target-repo",
            str(repo),
            "--work-dir",
            str(tmp_path / "w_lease"),
        ],
        env=env_day,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_lease.returncode == 75
    assert "gpu_lease_held" in res_lease.stdout

    # 2. Outside 07-16 UTC window MUST block with exit 75
    env_night = dict(env_base, EGM_TEST_UTC_HOUR="21")
    res_night = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "run_egm_goldfish_t4_when_free.sh"),
            "--once",
            "--target-repo",
            str(repo),
            "--work-dir",
            str(tmp_path / "w_night"),
        ],
        env=env_night,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_night.returncode == 75
    assert "outside_daytime_utc_window" in res_night.stdout

    # 3. Cross-harness skill installer copies all Agora skills cleanly & frontmatter is valid
    fake_home = tmp_path / "user_home"
    fake_hermes = tmp_path / "hermes_home"
    inst = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "install_agora_swarm_skills.sh"),
            "--home",
            str(fake_home),
            "--hermes-home",
            str(fake_hermes),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert inst.returncode == 0, inst.stderr
    for skill_name in ("agora-hermes-control-center", "agora-egm-verify"):
        assert (REPO_ROOT / ".agents" / "skills" / skill_name / "SKILL.md").is_file()
        for root in (
            fake_home / ".claude" / "skills",
            fake_home / ".gemini" / "config" / "skills",
            fake_home / ".agents" / "skills",
            fake_hermes / "skills",
        ):
            skill_md = root / skill_name / "SKILL.md"
            assert skill_md.is_file()
            text = skill_md.read_text(encoding="utf-8")
            assert text.startswith("---\n")
            fm = yaml.safe_load(text.split("---", 2)[1])
            assert fm["name"] == skill_name
            assert len(str(fm["description"])) >= 20



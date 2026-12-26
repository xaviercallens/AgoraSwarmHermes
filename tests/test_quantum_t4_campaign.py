"""Comprehensive unit, Lean 4 constructive kernel, and fail-closed negative-control tests for PR #11 (`quantum_t4_campaign.py`)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
from pathlib import Path
import urllib.error
import urllib.request

import pytest

from agora_control.integrations.redis_stm_collector import NormalizedTurn, RedisCliClient
from agora_control.loops.quantum_t4_campaign import (
    DEFAULT_OLLAMA_TURN1_MODEL,
    DEFAULT_OLLAMA_TURN2_MODEL,
    HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS,
    QUANTUM_FAILURE_BUCKETS,
    QUANTUM_LEAN4_BENCHMARK_TASKS,
    T4_MIN_FREE_HEADROOM_MIB,
    T4_QUANTUM_MAX_VRAM_MIB,
    apply_t4_cpu_pinning,
    audit_pair_length_deconfounding,
    auroc_mann_whitney_exact,
    auroc_roc_trapezoid_exact,
    classify_quantum_failure,
    compute_dual_path_honest_auroc,
    compute_quantum_t4_memory_fraction,
    extract_fenced_code,
    query_ollama_with_fallback,
    resolve_lean_binary,
    run_full_quantum_and_lean4_t4_campaign,
    run_quantum_openweight_cascade,
    run_quantum_t4_ker_v0_training_and_ratchet,
    stage_quantum_dream_v22_datasets,
    verify_quantum_subtask_candidate,
)


class _MockRedisClient(RedisCliClient):
    """Deterministic in-memory Redis STM double without stub bodies."""

    def __init__(self) -> None:
        super().__init__()
        self.logged: list[tuple[str, NormalizedTurn]] = []

    def ping(self) -> bool:
        return True

    def xadd_turn(self, stream: str, turn: NormalizedTurn, *, maxlen: int = 50000) -> str:
        self.logged.append((stream, turn))
        return f"{len(self.logged)}-0"



@pytest.fixture(autouse=True)
def _private_gpu_lease(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Stage 3 takes the GPU lease: keep its lockfile in tmp_path and never call the shared lease script."""
    monkeypatch.setenv("AGORA_GPU_LEASE_FILE", str(tmp_path / "private_lease" / "t4.lock"))
    monkeypatch.setenv("AGORA_GPU_LEASE_SCRIPT", "")

def test_16_subtask_reference_solutions_and_negative_controls(tmp_path: Path) -> None:
    assert len(QUANTUM_LEAN4_BENCHMARK_TASKS) == 16
    py_tasks = [t for t in QUANTUM_LEAN4_BENCHMARK_TASKS if t.lang == "python"]
    lean_tasks = [t for t in QUANTUM_LEAN4_BENCHMARK_TASKS if t.lang == "lean"]
    assert len(py_tasks) == 8
    assert len(lean_tasks) == 8

    lean_exe = resolve_lean_binary()

    for task in py_tasks:
        pos_res = verify_quantum_subtask_candidate(task, task.reference_solution, tmp_root=tmp_path / "py_tmp")
        assert pos_res["passed"] is True, f"Python reference failed on {task.task_id}: {pos_res}"
        assert pos_res["epistemic_tier"] == "B"

        neg_res = verify_quantum_subtask_candidate(task, task.broken_turn1_candidate, tmp_root=tmp_path / "py_tmp")
        assert neg_res["passed"] is False, f"Python negative control escaped on {task.task_id}"
        assert neg_res["failure_bucket"] in QUANTUM_FAILURE_BUCKETS

    if lean_exe is not None:
        for task in lean_tasks:
            pos_lean = verify_quantum_subtask_candidate(
                task,
                task.reference_solution,
                tmp_root=tmp_path / "lean_tmp",
                lean_bin=lean_exe,
            )
            assert pos_lean["passed"] is True, f"Lean constructive reference failed on {task.task_id}: {pos_lean}"
            assert pos_lean["epistemic_tier"] == "A"
            assert "Classical.choice" not in pos_lean["axioms_used"]
            assert "sorryAx" not in pos_lean["axioms_used"]

            neg_lean = verify_quantum_subtask_candidate(
                task,
                task.broken_turn1_candidate,
                tmp_root=tmp_path / "lean_tmp",
                lean_bin=lean_exe,
            )
            assert neg_lean["passed"] is False, f"Lean negative control escaped on {task.task_id}"
            assert neg_lean["failure_bucket"] in QUANTUM_FAILURE_BUCKETS

        # Explicit negative controls on QLN_03: Classical.choice leak, sorry cheat, native_decide cheat, and statement substitution
        qln3 = next(t for t in lean_tasks if t.task_id == "QLN_03_cat_1d_saturation_monotone_obstruction")
        res_classical = verify_quantum_subtask_candidate(qln3, qln3.broken_turn1_candidate, lean_bin=lean_exe)
        assert res_classical["passed"] is False
        assert res_classical["failure_bucket"] == "classical_choice_leak"

        sorry_cheat = qln3.reference_solution.replace("exact Nat.mul_le_mul hdd (Nat.le_refl pSat)", "sorry")
        res_sorry = verify_quantum_subtask_candidate(qln3, sorry_cheat, lean_bin=lean_exe)
        assert res_sorry["passed"] is False
        assert res_sorry["failure_bucket"] == "stub_or_sorry_violation"

        native_cheat = qln3.reference_solution.replace("  decide\n", "  native_decide\n")
        res_native = verify_quantum_subtask_candidate(qln3, native_cheat, lean_bin=lean_exe)
        assert res_native["passed"] is False
        assert res_native["failure_bucket"] == "stub_or_sorry_violation"

        smuggled = "theorem cat1d_floor_monotone (d : Nat) : d = d := rfl\n"
        res_smuggled = verify_quantum_subtask_candidate(qln3, smuggled, lean_bin=lean_exe)
        assert res_smuggled["passed"] is False
        assert res_smuggled["failure_bucket"] == "stub_or_sorry_violation"

    # Elenchus E5: missing Lean binary fails closed with status='not_run', never 'pass'
    res_no_lean = verify_quantum_subtask_candidate(
        lean_tasks[0],
        lean_tasks[0].reference_solution,
        lean_bin="" if lean_exe is None else "/nonexistent/lean_missing_bin",
    )
    if shutil_lean := resolve_lean_binary("/nonexistent/lean_missing_bin"):
        assert shutil_lean != "/nonexistent/lean_missing_bin"
    else:
        assert res_no_lean["status"] == "not_run"
        assert res_no_lean["passed"] is False


def test_8_bucket_failure_taxonomy_and_fenced_extraction(tmp_path: Path) -> None:
    assert len(QUANTUM_FAILURE_BUCKETS) == 8
    code_extracted = extract_fenced_code("Here is code:\n```python\nx = 1\n```\n", "python")
    assert code_extracted == "x = 1"
    assert extract_fenced_code("```\ny = 2\n```", "lean") == "y = 2"
    assert extract_fenced_code("z = 3", "python") == "z = 3"

    assert classify_quantum_failure("python", "", "", (), timed_out=True) == "timeout_or_truncation"
    assert classify_quantum_failure("lean", "x", "ax", (), classical_leak=True) == "classical_choice_leak"
    assert classify_quantum_failure("lean", "x", "Classical.choice found", ()) == "classical_choice_leak"
    assert classify_quantum_failure("python", "\n".join(["a = 1"] * 7), "", ()) == "chatml_degeneration"
    assert classify_quantum_failure("python", "\n".join(["import os"] * 9), "", ()) == "chatml_degeneration"
    assert classify_quantum_failure("python", "x = 1", "", ("GWAYA_AST_ZERO_STUB",)) == "stub_or_sorry_violation"
    assert classify_quantum_failure("lean", "theorem t", "unknown identifier 'foo'", ()) == "import_or_api_hallucination"
    assert classify_quantum_failure("lean", "theorem t", "expected token ':='", ()) == "syntax_or_parse_error"
    assert classify_quantum_failure("lean", "theorem t", "type mismatch", ()) == "lean_tactic_or_type_fail"
    assert classify_quantum_failure("python", "x =", "SyntaxError: invalid syntax", ()) == "syntax_or_parse_error"
    assert classify_quantum_failure("python", "x = y", "NameError: name 'y' is not defined", ()) == "import_or_api_hallucination"
    assert classify_quantum_failure("python", "assert False", "AssertionError", ()) == "math_or_assertion_fail"

    py_task = QUANTUM_LEAN4_BENCHMARK_TASKS[0]
    empty_ver = verify_quantum_subtask_candidate(py_task, "   ", tmp_root=tmp_path)
    assert empty_ver["passed"] is False and empty_ver["failure_bucket"] == "timeout_or_truncation"

    syntax_ver = verify_quantum_subtask_candidate(py_task, "def broken(:\n    return 1\n", tmp_root=tmp_path)
    assert syntax_ver["passed"] is False and syntax_ver["failure_bucket"] == "stub_or_sorry_violation"


def test_2turn_cascade_metrics_and_ollama_keepalive_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Empty tasks -> Elenchus E5 status='not_run', exit_code=2
    empty_rep = run_quantum_openweight_cascade(work_dir=tmp_path / "empty_w", tasks=())
    assert empty_rep["status"] == "not_run"
    assert empty_rep["exit_code"] == 2

    # Busy GPU (< 4,300 MiB free) -> refused before Stage 1
    busy_rep = run_quantum_openweight_cascade(
        work_dir=tmp_path / "busy_w",
        tasks=QUANTUM_LEAN4_BENCHMARK_TASKS[:2],
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 3100, 7.5",
    )
    assert busy_rep["status"] == "not_run"
    assert busy_rep["exit_code"] == 2

    # Custom deterministic 3-task cascade: 1 Turn-1 pass, 1 Turn-1 fail -> Turn-2 repair, 1 Frontier escalation
    subset = (
        QUANTUM_LEAN4_BENCHMARK_TASKS[0],
        QUANTUM_LEAN4_BENCHMARK_TASKS[1],
        QUANTUM_LEAN4_BENCHMARK_TASKS[2],
    )

    def _custom_runner(task: object, turn_idx: int, _prompt: str, prev_err: str) -> tuple[str, float, str]:
        spec = task  # type: ignore[assignment]
        if spec.task_id == subset[0].task_id:
            return spec.reference_solution, 0.01, DEFAULT_OLLAMA_TURN1_MODEL
        if spec.task_id == subset[1].task_id:
            if turn_idx == 1:
                return spec.broken_turn1_candidate, 0.01, DEFAULT_OLLAMA_TURN1_MODEL
            assert "AssertionError" in prev_err
            return spec.reference_solution, 0.02, DEFAULT_OLLAMA_TURN2_MODEL
        return spec.broken_turn1_candidate, 0.01, DEFAULT_OLLAMA_TURN2_MODEL

    casc = run_quantum_openweight_cascade(
        work_dir=tmp_path / "casc3",
        tasks=subset,
        model_runner=_custom_runner,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 11200, 7.5",
    )
    assert casc["status"] == "pass"
    assert casc["overall_split"]["open_weight_turn1_passed"] == 1
    assert casc["overall_split"]["open_weight_turn2_repaired"] == 1
    assert casc["overall_split"]["frontier_escalated"] == 1
    assert casc["vram_telemetry"]["headroom_4300_mib_preserved"] is True
    assert casc["failure_taxonomy_histogram"]["math_or_assertion_fail"] == 3

    # Test query_ollama_with_fallback: enforces keep_alive == 0 and falls back on HTTP 404
    seen_payloads: list[dict[str, object]] = []

    def _fake_urlopen(req: urllib.request.Request, timeout: float = 10.0) -> io.BytesIO:
        assert timeout > 0
        body = json.loads((req.data or b"{}").decode("utf-8"))
        seen_payloads.append(body)
        if body["model"] == "hivemind-jepa-quantumlm:v2":
            raise urllib.error.HTTPError(req.full_url, 404, "model not found", hdrs=None, fp=None)  # type: ignore[arg-type]
        resp_bytes = json.dumps({"message": {"content": "```python\nx = 42\n```"}}).encode("utf-8")
        buf = io.BytesIO(resp_bytes)
        buf. __enter__ = lambda: buf  # type: ignore[attr-defined]
        buf.__exit__ = lambda *a: False  # type: ignore[attr-defined]
        return buf

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    content, _lat, free_after, timed_out, tag_used = query_ollama_with_fallback(
        "Return x = 42",
        preferred_model="hivemind-jepa-quantumlm:v2",
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 10500, 7.5",
    )
    assert timed_out is False
    assert tag_used == "qwen2.5-coder:7b"
    assert "x = 42" in content
    assert free_after == 10500
    assert len(seen_payloads) == 2
    assert all(p["keep_alive"] == 0 for p in seen_payloads)

    # Low VRAM (< 4,300 MiB) aborts query_ollama_with_fallback immediately without network call
    c_low, _, free_low, to_low, _ = query_ollama_with_fallback(
        "Blocked query",
        preferred_model="qwen2.5-coder:7b",
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 3900, 7.5",
    )
    assert c_low == "" and to_low is True and free_low == 3900


def test_rule_r82_firewall_vram_cap_and_fail_closed_e5(tmp_path: Path) -> None:
    # 1. Rule R-82 protected path refusals
    for forbidden in (
        Path("/opt/hivemind/t4/illegal_quantum"),
        tmp_path / ".claude" / "settings.json",
        tmp_path / "agora-wiki" / "raw" / "mutated",
        tmp_path / "corpus" / "manifest.json",
    ):
        with pytest.raises(PermissionError, match="Rule R-82"):
            run_quantum_openweight_cascade(work_dir=forbidden)
        with pytest.raises(PermissionError, match="Rule R-82"):
            stage_quantum_dream_v22_datasets(work_dir=forbidden, sync_redis=False)
        with pytest.raises(PermissionError, match="Rule R-82"):
            run_quantum_t4_ker_v0_training_and_ratchet(work_dir=forbidden)
        with pytest.raises(PermissionError, match="Rule R-82"):
            run_full_quantum_and_lean4_t4_campaign(work_dir=forbidden)

    # 2. <= 4,800 MiB VRAM cap and >= 4,300 MiB headroom calculation
    frac_free = compute_quantum_t4_memory_fraction(total_vram_mib=15360, free_vram_mib=14800)
    assert frac_free == round(T4_QUANTUM_MAX_VRAM_MIB / 15360.0, 4)
    assert int(frac_free * 15360) <= T4_QUANTUM_MAX_VRAM_MIB
    assert 14800 - int(frac_free * 15360) >= T4_MIN_FREE_HEADROOM_MIB

    frac_tight = compute_quantum_t4_memory_fraction(total_vram_mib=15360, free_vram_mib=6300)
    assert int(frac_tight * 15360) <= 2001
    assert compute_quantum_t4_memory_fraction(total_vram_mib=15360, free_vram_mib=4299) == 0.0
    assert compute_quantum_t4_memory_fraction(total_vram_mib=0, free_vram_mib=0) == 0.0

    # 3. CPU pinning helper runs safely
    pin_rep = apply_t4_cpu_pinning((2, 3, 4, 5, 6, 7))
    assert pin_rep["logical_cpus"] >= 1
    assert pin_rep["requested_cores"] == [2, 3, 4, 5, 6, 7]

    # 4. Elenchus E5: --require-cuda on CPU host -> status='not_run', exit_code=2
    rep_cpu_refused = run_full_quantum_and_lean4_t4_campaign(
        work_dir=tmp_path / "e5_cpu",
        require_cuda=True,
        allow_cpu_dry_run=False,
        nvidia_smi_runner=lambda: None,
    )
    assert rep_cpu_refused["status"] == "not_run"
    assert rep_cpu_refused["exit_code"] == 2

    # 5. Low VRAM (< 4,300 MiB) refused even when allow_cpu_dry_run=True if a live GPU is busy!
    rep_low_vram = run_full_quantum_and_lean4_t4_campaign(
        work_dir=tmp_path / "low_vram",
        require_cuda=False,
        allow_cpu_dry_run=True,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 3800, 7.5",
    )
    assert rep_low_vram["status"] == "not_run"
    assert rep_low_vram["exit_code"] == 2

    # 6. Stage 3 fails closed (E5) when Stage-2 datasets are missing
    rep_no_ds = run_quantum_t4_ker_v0_training_and_ratchet(
        work_dir=tmp_path / "missing_ds",
        require_cuda=False,
        nvidia_smi_runner=lambda: None,
    )
    assert rep_no_ds["status"] == "not_run"
    assert rep_no_ds["exit_code"] == 2


def test_dual_path_auroc_length_audit_and_end_to_end_cli_campaign(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGORA_GPU_LEASE_SCRIPT", "")

    # Dual-path AUROC with ties
    y = [1, 1, 0, 0]
    s = [0.9, 0.5, 0.5, 0.1]
    assert auroc_mann_whitney_exact(y, s) == auroc_roc_trapezoid_exact(y, s) == 0.875
    auroc_rep = compute_dual_path_honest_auroc(y, s)
    assert auroc_rep["dual_path_discrepancy"] == 0.0

    with pytest.raises(ValueError):
        auroc_mann_whitney_exact([1, 1], [0.2, 0.8])
    with pytest.raises(ValueError):
        audit_pair_length_deconfounding([], [])

    # Confirm held-out 12-pair suite is strictly length-deconfounded
    ho_audit = audit_pair_length_deconfounding(
        [p["positive"] for p in HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS],
        [p["negative"] for p in HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS],
    )
    assert ho_audit["length_deconfounded"] is True

    # Stage mock external Quantum Python + Constructive Lean 4 shards + a length-confounded shard (filtered!) + held-out clone (deduped!)
    fake_qrepo = tmp_path / "MockQuantumRepo"
    sdir = fake_qrepo / "solvers" / "quantumlm_loop" / "shards"
    sdir.mkdir(parents=True, exist_ok=True)
    py_shard_rows = [
        {
            "prompt": "Compute 2-qubit Bell parity check sign.",
            "chosen_code": "def bell_sign(b0: int, b1: int) -> int:\n    return -1 if ((b0 ^ b1) & 1) else 1\n",
            "rejected_turn1_code": "def bell_sign(b0: int, b1: int) -> int:\n    return -1 if ((b0 | b1) & 1) else 1\n",
        },
        {
            "prompt": "Length-confounded row that must be filtered out.",
            "chosen_code": "def ok(x: int) -> int:\n    return x + 1\n",
            "rejected_turn1_code": "x = 1",
        },
        {
            "prompt": "Duplicate of held-out eval pair that must be blocked by < 0.85 dedup firewall.",
            "chosen_code": HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS[0]["positive"],
            "rejected_turn1_code": HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS[0]["negative"],
        },
    ]
    (sdir / "wave1_mock_py.jsonl").write_text("\n".join(json.dumps(r) for r in py_shard_rows) + "\n", encoding="utf-8")

    lean_shard_row = {
        "prompt": "Prove Bool double-negation involution constructively.",
        "chosen_code": "theorem bnot_invol (b : Bool) : (!(!b)) = b := by\n  cases b <;> rfl\n",
        "rejected_turn1_code": "theorem bnot_invol (b : Bool) : (!(!b)) = !b := by\n  cases b <;> rfl\n",
    }
    (sdir / "wave12_mock_lean4.jsonl").write_text(json.dumps(lean_shard_row) + "\n", encoding="utf-8")

    mock_redis = _MockRedisClient()
    ds_stage = stage_quantum_dream_v22_datasets(
        work_dir=tmp_path / "stage2_only",
        quantum_repo_dir=fake_qrepo,
        sync_redis=True,
        redis_client=mock_redis,
    )
    assert len(HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS) == 16
    assert ds_stage["status"] == "pass"
    assert ds_stage["external_quantum_shard_total_records_seen"] == 4
    assert ds_stage["external_quantum_shard_verified_sft_count"] == 3
    assert ds_stage["external_quantum_shard_pairs_ingested"] == 2
    assert ds_stage["held_out_dedup_skipped"] == 1
    assert ds_stage["redis_stm_sync"]["entries_pushed"] == 18

    # Full CLI end-to-end execution via scripts/run_t4_quantum_and_lean4_gpu_campaign.py
    cli_path = Path(__file__).resolve().parents[1] / "scripts" / "run_t4_quantum_and_lean4_gpu_campaign.py"
    spec_cli = importlib.util.spec_from_file_location("run_t4_quantum_cli", cli_path)
    assert spec_cli is not None and spec_cli.loader is not None
    cli_mod = importlib.util.module_from_spec(spec_cli)
    spec_cli.loader.exec_module(cli_mod)

    # CLI Rule R-82 refusal returns exit_code == 2
    assert cli_mod.main(["--allow-cpu-dry-run", "--work-dir", "/opt/hivemind/t4/forbidden"]) == 2
    # CLI --require-cuda on CPU host fails closed with exit_code == 2
    if resolve_lean_binary() is not None:
        work_ok = tmp_path / "full_cli_run"
        receipt_file = work_ok / "custom_receipt.json"
        rc = cli_mod.main(
            [
                "--allow-cpu-dry-run",
                "--no-redis-sync",
                "--work-dir",
                str(work_ok),
                "--quantum-repo-dir",
                str(fake_qrepo),
                "--receipt-out",
                str(receipt_file),
                "--steps",
                "16",
            ]
        )
        assert rc == 0
        assert receipt_file.is_file()
        saved = json.loads(receipt_file.read_text(encoding="utf-8"))
        saved_sha = saved.pop("receipt_sha256")
        recomputed_sha = hashlib.sha256(
            json.dumps(saved, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        assert saved_sha == recomputed_sha
        s3 = saved["stage3_training_and_ratchet"]
        assert s3["p0_orthogonality"]["max_bav0t_fro"] < 1e-5
        # CPU dry run: no quantization, no fp16 autocast, and the backend says what ran
        assert s3["precision_policy"]["quantization"] == "none" and s3["precision_policy"]["bf16"] is False
        assert s3["execution_backend"] == "cpu_fallback" and s3["model_loaded"] is None
        assert "nf4" not in json.dumps(s3).lower() and "-7b-" not in s3["ratchet_5gate_decision"]["summary"]
        assert s3["ratchet_5gate_decision"]["promoted"] is True
        auroc_eval = s3["ker_v0_honest_auroc_evaluation"]["held_out_honest_auroc"]
        assert auroc_eval["auroc_mann_whitney"] >= 0.80
        assert auroc_eval["auroc_mann_whitney"] > auroc_eval["shuffled_label_auroc_control"] + 0.20


def test_live_ollama_cascade_path_and_fail_closed_edge_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    import shutil

    monkeypatch.setenv("AGORA_GPU_LEASE_SCRIPT", "")

    # 1. Unclosed markdown fence extraction & AUROC input validation edges
    assert extract_fenced_code("```python\nx = 99", "python") == "x = 99"
    with pytest.raises(ValueError):
        auroc_mann_whitney_exact([], [])
    with pytest.raises(ValueError):
        auroc_roc_trapezoid_exact([], [])
    with pytest.raises(ValueError):
        auroc_roc_trapezoid_exact([1, 1], [0.1, 0.2])

    # 2. Simulated 8-core T4 CPU pinning (cores 2-7 excluding core 0) + OSError fallback
    affinity_state: dict[str, set[int]] = {"cores": set(range(8))}
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    if hasattr(os, "sched_getaffinity") and hasattr(os, "sched_setaffinity"):
        monkeypatch.setattr(os, "sched_getaffinity", lambda _pid: set(affinity_state["cores"]))

        def _mock_setaffinity(_pid: int, mask: set[int]) -> None:
            affinity_state["cores"] = set(mask)

        monkeypatch.setattr(os, "sched_setaffinity", _mock_setaffinity)
        pin_ok = apply_t4_cpu_pinning((2, 3, 4, 5, 6, 7))
        assert pin_ok["affinity_applied"] is True
        assert pin_ok["core_0_excluded"] is True

        def _err_setaffinity(_pid: int, _mask: set[int]) -> None:
            raise OSError("container cpuset restricted")

        monkeypatch.setattr(os, "sched_setaffinity", _err_setaffinity)
        pin_err = apply_t4_cpu_pinning((2, 3, 4, 5, 6, 7))
        assert pin_err["affinity_applied"] is False

    # 3. HTTP 500 error & fallback exhaustion in query_ollama_with_fallback + live Ollama branch in Stage 1
    call_counter = {"n": 0}
    t_py = QUANTUM_LEAN4_BENCHMARK_TASKS[2]

    def _turn1_fail_turn2_pass_urlopen(req: urllib.request.Request, timeout: float = 10.0) -> io.BytesIO:
        assert timeout > 0
        call_counter["n"] += 1
        src = t_py.broken_turn1_candidate if call_counter["n"] == 1 else t_py.reference_solution
        payload = json.dumps({"message": {"content": f"```python\n{src}\n```"}}).encode("utf-8")
        buf = io.BytesIO(payload)
        buf.__enter__ = lambda: buf  # type: ignore[attr-defined]
        buf.__exit__ = lambda *a: False  # type: ignore[attr-defined]
        return buf

    monkeypatch.setattr(urllib.request, "urlopen", _turn1_fail_turn2_pass_urlopen)
    live_casc = run_quantum_openweight_cascade(
        work_dir=tmp_path / "live_ollama_casc",
        tasks=(t_py,),
        model_runner=None,
        dry_run=False,
        nvidia_smi_runner=lambda: "Tesla T4, 15360, 10800, 7.5",
    )
    assert live_casc["status"] == "pass"
    assert live_casc["overall_split"]["open_weight_turn2_repaired"] == 1

    def _http_500_urlopen(req: urllib.request.Request, timeout: float = 10.0) -> io.BytesIO:
        assert timeout > 0
        raise urllib.error.HTTPError(req.full_url, 500, "internal error", hdrs=None, fp=None)  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request, "urlopen", _http_500_urlopen)
    raw_500, _, _, to_500, _ = query_ollama_with_fallback("prompt", preferred_model="qwen2.5-coder:7b")
    assert raw_500 == "" and to_500 is True

    def _conn_err_urlopen(_req: urllib.request.Request, timeout: float = 10.0) -> io.BytesIO:
        assert timeout > 0
        raise ConnectionError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", _conn_err_urlopen)
    raw_exh, _, _, to_exh, _ = query_ollama_with_fallback("prompt", preferred_model="qwen2.5-coder:7b")
    assert raw_exh == "" and to_exh is True

    # 4. Missing Lean binary -> Elenchus E5 `not_run` propagation in Stage 1 and full campaign
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "no_elan_home")
    assert resolve_lean_binary() is None
    lean_task = next(t for t in QUANTUM_LEAN4_BENCHMARK_TASKS if t.lang == "lean")
    no_lean_casc = run_quantum_openweight_cascade(
        work_dir=tmp_path / "no_lean_w",
        tasks=(lean_task,),
        dry_run=True,
        nvidia_smi_runner=lambda: None,
    )
    assert no_lean_casc["status"] == "not_run" and no_lean_casc["exit_code"] == 2

    full_no_lean = run_full_quantum_and_lean4_t4_campaign(
        work_dir=tmp_path / "full_no_lean",
        allow_cpu_dry_run=True,
        sync_redis=False,
        nvidia_smi_runner=lambda: None,
    )
    assert full_no_lean["status"] == "not_run" and full_no_lean["exit_code"] == 2

    # 5. Stage 3 direct fail-closed checks: busy GPU, require_cuda on CPU, empty JSONL, and Gate-5 stub rejection
    assert (
        run_quantum_t4_ker_v0_training_and_ratchet(
            work_dir=tmp_path / "s3_busy",
            require_cuda=False,
            nvidia_smi_runner=lambda: "Tesla T4, 15360, 2500, 7.5",
        )["exit_code"]
        == 2
    )
    assert (
        run_quantum_t4_ker_v0_training_and_ratchet(
            work_dir=tmp_path / "s3_req_cuda",
            require_cuda=True,
            nvidia_smi_runner=lambda: None,
        )["exit_code"]
        == 2
    )

    empty_ds_work = tmp_path / "s3_empty_jsonl"
    (empty_ds_work / "datasets").mkdir(parents=True, exist_ok=True)
    (empty_ds_work / "datasets" / "quantumlm_sft.jsonl").write_text("", encoding="utf-8")
    (empty_ds_work / "datasets" / "quantumlm_dpo.jsonl").write_text("", encoding="utf-8")
    assert (
        run_quantum_t4_ker_v0_training_and_ratchet(
            work_dir=empty_ds_work,
            require_cuda=False,
            nvidia_smi_runner=lambda: None,
        )["exit_code"]
        == 2
    )

    # Poisoned SFT record containing a stub fails Gate 5 (`status == 'fail'`, `exit_code == 1`)
    poison_work = tmp_path / "s3_poison"
    stage_quantum_dream_v22_datasets(
        work_dir=poison_work,
        quantum_repo_dir=tmp_path / "empty_qrepo",
        sync_redis=False,
    )
    sft_p = poison_work / "datasets" / "quantumlm_sft.jsonl"
    bad_sft = json.dumps(
        {
            "scenario_id": "POISON_STUB",
            "domain": "quantum",
            "messages": [{"role": "user", "content": "stub"}, {"role": "assistant", "content": "def bad():\n    ...\n"}],
        }
    )
    sft_p.write_text(sft_p.read_text(encoding="utf-8") + bad_sft + "\n", encoding="utf-8")
    poison_res = run_quantum_t4_ker_v0_training_and_ratchet(
        work_dir=poison_work,
        quantum_repo_dir=tmp_path / "empty_qrepo",
        require_cuda=False,
        nvidia_smi_runner=lambda: None,
    )
    assert poison_res["status"] == "fail"
    assert poison_res["exit_code"] == 1
    assert "gate5_gwaya_zero_stub: failed" in poison_res["ratchet_5gate_decision"]["failed_gates"]


def test_pr17_honest_ratchet_immutable_runs_124triples_and_waiter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    monkeypatch.setenv("AGORA_GPU_LEASE_SCRIPT", "")
    work = tmp_path / "pr17_quantum_ratchet"
    real_qrepo = Path("/home/antigravity/xaviercallens/SocrateAI-Scientific-QuantumComputing")
    qrepo_arg = real_qrepo if (real_qrepo / "solvers" / "quantumlm_loop" / "shards").is_dir() else None

    ds = stage_quantum_dream_v22_datasets(
        work_dir=work,
        quantum_repo_dir=qrepo_arg,
        sync_redis=False,
    )
    assert ds["status"] == "pass"
    if qrepo_arg is not None:
        assert len(ds["external_quantum_shards_discovered"]) >= 9
        assert ds["external_quantum_shard_total_records_seen"] >= 124
        assert ds["external_quantum_shard_verified_sft_count"] >= 120
        assert ds["external_quantum_shard_jepa_views_ingested"] >= 100

    # First Stage-3 run: trains, measures step-0 incumbent & equal-compute shuffled control, writes immutable run_dir
    run1 = run_quantum_t4_ker_v0_training_and_ratchet(
        work_dir=work,
        quantum_repo_dir=qrepo_arg,
        steps=20,
        require_cuda=False,
        skip_if_unchanged=True,
        nvidia_smi_runner=lambda: None,
    )
    assert run1["status"] == "pass" and run1["exit_code"] == 0
    assert run1["training_skipped"] is False
    ev1 = run1["ker_v0_honest_auroc_evaluation"]
    assert ev1["prompt_midpoint_centering"] is True
    assert ev1["held_out_within_pair_accuracy"] > ev1["step0_incumbent_held_out_preference_rate"]
    assert ev1["held_out_within_pair_accuracy"] >= ev1["equal_compute_shuffled_control_preference_rate"] + 0.08
    assert Path(run1["run_dir"]).is_dir()
    assert (Path(run1["run_dir"]) / "stage3_receipt.json").is_file()

    # Second Stage-3 run with identical data/settings/code and skip_if_unchanged=True: skips retraining in a NEW run_dir
    run2 = run_quantum_t4_ker_v0_training_and_ratchet(
        work_dir=work,
        quantum_repo_dir=qrepo_arg,
        steps=20,
        require_cuda=False,
        skip_if_unchanged=True,
        nvidia_smi_runner=lambda: None,
    )
    assert run2["status"] == "pass" and run2["exit_code"] == 0
    assert run2["training_skipped"] is True
    assert run2["run_dir"] != run1["run_dir"]
    assert (Path(run1["run_dir"]) / "stage3_receipt.json").is_file()

    # Waiter script checks: --help exits 0, PAUSE file exits 0, missing nvidia-smi with --once exits 75 (EX_TEMPFAIL)
    waiter = Path(__file__).resolve().parents[1] / "scripts" / "run_t4_quantum_when_free.sh"
    assert waiter.is_file()
    res_help = subprocess.run(["bash", str(waiter), "--help"], capture_output=True, text=True, check=False)
    assert res_help.returncode == 0 and "run_t4_quantum_when_free.sh" in res_help.stdout

    pause_f = tmp_path / "PAUSE"
    pause_f.write_text("paused\n", encoding="utf-8")
    res_pause = subprocess.run(
        ["bash", str(waiter), "--work-dir", str(tmp_path / "w_pause"), "--pause-file", str(pause_f)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_pause.returncode == 0 and "SKIPPED: pause file exists" in res_pause.stdout

    env_busy = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "NVIDIA_SMI_BIN": "/nonexistent/nvidia-smi"}
    res_once = subprocess.run(
        ["bash", str(waiter), "--once", "--work-dir", str(tmp_path / "w_once"), "--pause-file", str(tmp_path / "NO_PAUSE")],
        capture_output=True,
        text=True,
        env=env_busy,
        check=False,
    )
    assert res_once.returncode == 75



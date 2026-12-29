"""Daily Dream Consolidation & Guarded Multi-Objective Post-Training Engine (`P0-LoRA` + `GRPO` + `DPO`).

Orchestrates the unattended nocturnal / daily continual-learning cycle:
  1. **Redis STM Harvest & Dream Refresh (`0 MiB VRAM`)**:
     Reads live scrubbed conversations (`agora:stm:conversations`) and verifier RL traces
     (`agora:stm:cascade_traces`), writes an immutable timestamped snapshot on Disk 2,
     refreshes Lesson-I4 splits (`sft_code_proof_lesson_i4.jsonl`, `dpo_review_lesson_i4.jsonl`,
     `shuffled_negative_control.jsonl`), lints `agora-wiki`, and enforces Elenchus Rule E5
     (refuses zero-sample training).
  2. **Non-Intrusive Hardware Guard (`Leech M4` & `>= 4,300 MiB` T4 Floor)**:
     Checks `~/ops/PAUSE`, `ollama ps`, `gpu_lease`, and `nvidia-smi`. If Ollama holds any loaded
     model or free VRAM `< min_cuda_free_mib` (`8,200 MiB`), never evicts Ollama — seamlessly falls
     back to `device="cpu"` pinned to cores `2-7` (preserving CPU core `0` for Lean builds).
  3. **Multi-Family Post-Training & 5-Gate Monotone Ratchet Promotion**:
     Invokes the PyTorch `ThinProjectedLoRALinear` worker (`scripts/pytorch_p0_posttrain_worker.py`)
     across `JEPA-X` (`P0-SFT + Kernel-GRPO`), `GWAYA` (`P0-SFT + Cascade-Repair DPO`), and
     `Gwen` (`P0-SFT + Hard-Medium GRPO`), plus a real `Shuffled-Label Negative Control` adapter,
     then promotes ONLY checkpoints passing all 5 Elenchus/HiveMind Monotone Ratchet gates.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Callable, Literal

from agora_control.config import AgoraPaths, is_protected_path
from agora_control.elenchus_gate import run_gate_on_files
from agora_control.evaluation import MIN_EVAL_ROWS, dataset_fingerprint
from agora_control.integrations.redis_stm_collector import NormalizedTurn, RedisCliClient
from agora_control.loops.dream_lora_rl_pipeline import (
    REDIS_CONV_STREAM,
    REDIS_TRACE_STREAM,
    verify_p0_nullspace_lora_and_grpo_step,
)
from agora_control.loops.nightly_distillation_loop import (
    CandidateEvalMetrics,
    evaluate_5gate_ratchet,
    split_lesson_i4_corpus,
)
from agora_control.loops.socrate_hermes_eval_loop import check_gpu_lease_free, query_t4_free_vram_mib
from agora_control.scrubber import scrub_text
from agora_control.second_brain.wiki_engine import append_log, lint_wiki


PostTrainMode = Literal["consolidate-only", "full-posttrain"]
REDIS_RECEIPT_STREAM = "agora:stm:posttrain_receipts"
DEFAULT_ML_PYTHON = Path("/mnt/disks/disk-socrateai-local-1/offload_from_boot/autoevolve-venv/bin/python3.11")
TESLA_T4_VRAM_GUARD_MIB = 4300
MIN_CUDA_FREE_MIB_DEFAULT = 8200


@dataclass(frozen=True)
class HardwareExecutionPlan:
    """Selected training backend honoring `ops/PAUSE`, `ollama ps`, `gpu_lease`, and `>= 4,300 MiB` VRAM floor."""

    paused: bool
    selected_device: Literal["cuda", "cpu", "none"]
    free_vram_mib: int
    lease_free: bool
    ollama_loaded_models: tuple[str, ...]
    cpu_affinity: str
    spot_fallback_cmd: str
    reason: str


def list_loaded_ollama_models() -> list[str]:
    """Return names of models currently resident in local Ollama VRAM (`ollama ps`), or `[]` if none."""
    exe = shutil.which("ollama")
    if not exe:
        return []
    try:
        proc = subprocess.run([exe, "ps"], capture_output=True, text=True, timeout=5, check=False)
        if proc.returncode != 0:
            return []
        lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        if len(lines) <= 1:
            return []
        return [ln.split()[0] for ln in lines[1:] if ln.split()]
    except Exception:
        return []


def select_safe_training_device(
    *,
    requested_device: Literal["auto", "cuda", "cpu"] = "auto",
    min_cuda_free_mib: int = MIN_CUDA_FREE_MIB_DEFAULT,
    pause_file: Path | None = None,
    vram_probe_fn: Callable[[], int] | None = None,
    lease_probe_fn: Callable[[], bool] | None = None,
    ollama_ps_fn: Callable[[], list[str]] | None = None,
) -> HardwareExecutionPlan:
    """Determine safe execution device without ever starving Tesla T4 (`>= 4,300 MiB`) or evicting Ollama."""
    eff_pause = pause_file if pause_file is not None else (Path.home() / "ops" / "PAUSE")
    spot_cmd = (
        "python3 xdev/AutoevolveAI/scripts/jepa_x_t4_launcher.py "
        "--mode ephemeral-spot --zone us-central1-a --auto-poweroff"
    )
    if eff_pause.exists():
        return HardwareExecutionPlan(
            paused=True,
            selected_device="none",
            free_vram_mib=0,
            lease_free=False,
            ollama_loaded_models=(),
            cpu_affinity="2-7",
            spot_fallback_cmd=spot_cmd,
            reason=f"Paused because kill-switch file exists at {eff_pause}",
        )

    free_mib = int((vram_probe_fn or query_t4_free_vram_mib)())
    lease_ok = bool((lease_probe_fn or check_gpu_lease_free)())
    loaded_ollama = tuple((ollama_ps_fn or list_loaded_ollama_models)())

    if requested_device == "cpu":
        return HardwareExecutionPlan(
            paused=False,
            selected_device="cpu",
            free_vram_mib=free_mib,
            lease_free=lease_ok,
            ollama_loaded_models=loaded_ollama,
            cpu_affinity="2-7",
            spot_fallback_cmd=spot_cmd,
            reason="Explicit CPU execution requested (0 MiB GPU VRAM, pinned to cores 2-7).",
        )

    if loaded_ollama:
        return HardwareExecutionPlan(
            paused=False,
            selected_device="cpu",
            free_vram_mib=free_mib,
            lease_free=lease_ok,
            ollama_loaded_models=loaded_ollama,
            cpu_affinity="2-7",
            spot_fallback_cmd=spot_cmd,
            reason=(
                f"Ollama currently holds {list(loaded_ollama)} in VRAM; preserving active prover/agent session "
                "and falling back to CPU cores 2-7 (0 MiB VRAM)."
            ),
        )

    if not lease_ok or free_mib < max(TESLA_T4_VRAM_GUARD_MIB + 2200, min_cuda_free_mib):
        return HardwareExecutionPlan(
            paused=False,
            selected_device="cpu",
            free_vram_mib=free_mib,
            lease_free=lease_ok,
            ollama_loaded_models=loaded_ollama,
            cpu_affinity="2-7",
            spot_fallback_cmd=spot_cmd,
            reason=(
                f"T4 guard deferred CUDA (free_vram={free_mib} MiB < {min_cuda_free_mib} MiB or lease_free={lease_ok}); "
                "running safe CPU post-training on cores 2-7."
            ),
        )

    return HardwareExecutionPlan(
        paused=False,
        selected_device="cuda",
        free_vram_mib=free_mib,
        lease_free=True,
        ollama_loaded_models=(),
        cpu_affinity="2-7",
        spot_fallback_cmd=spot_cmd,
        reason=(
            f"Local T4 admitted under gpu_lease ({free_mib} MiB free >= {min_cuda_free_mib} MiB; "
            f">= {TESLA_T4_VRAM_GUARD_MIB} MiB floor strictly enforced)."
        ),
    )


def _count_jsonl_rows(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip())


# Owner, 29 December 2026: modest promotion gates for the night dream (were: strict improvement, margin 0.08, trap AUROC 0.80).
# The shuffled-control margin stays positive: an adapter no better than the same training on shuffled labels has learned nothing to promote.
DREAM_PROMOTION_POLICY: dict[str, Any] = {"min_control_margin": 0.02, "min_trap_auroc": 0.60, "allow_tie": True}


def harvest_live_redis_and_refresh_dream(
    paths: AgoraPaths,
    *,
    redis_client: RedisCliClient | None = None,
    conv_stream: str = REDIS_CONV_STREAM,
    trace_stream: str = REDIS_TRACE_STREAM,
) -> dict[str, Any]:
    """Harvest live Redis STM conversations & RL traces onto Disk 2 and validate all Dream datasets (Rule E5)."""
    rc = redis_client or RedisCliClient()
    snapshots_dir = paths.nightly_root / "snapshots"
    dream_dir = paths.nightly_root / "dream_datasets"
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    dream_dir.mkdir(parents=True, exist_ok=True)

    redis_reachable = rc.ping()
    conv_entries: list[dict[str, Any]] = []
    trace_entries: list[dict[str, Any]] = []
    if redis_reachable and hasattr(rc, "xrange_payloads"):
        conv_entries = rc.xrange_payloads(conv_stream, count=1000)
        trace_entries = rc.xrange_payloads(trace_stream, count=500)

    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    harvest_file = snapshots_dir / f"redis_stm_harvest_{ts}.jsonl"
    scrubbed_harvest_lines: list[str] = []
    for row in conv_entries + trace_entries:
        clean_content = scrub_text(str(row.get("content", ""))).scrubbed_text
        scrubbed_harvest_lines.append(
            json.dumps(
                {
                    "entry_id": row.get("entry_id", ""),
                    "harness": row.get("harness", "unknown"),
                    "session_id": row.get("session_id", ""),
                    "role": row.get("role", "user"),
                    "content": clean_content,
                },
                ensure_ascii=False,
            )
        )
    harvest_file.write_text(
        "\n".join(scrubbed_harvest_lines) + ("\n" if scrubbed_harvest_lines else ""),
        encoding="utf-8",
    )

    # Refresh Lesson-I4 split from dream_combined_stream.jsonl if present
    combined_dream = dream_dir / "dream_combined_stream.jsonl"
    latest_distill = snapshots_dir / "stm_distill_latest.jsonl"
    if combined_dream.exists():
        shutil.copy2(combined_dream, latest_distill)
    i4_split = split_lesson_i4_corpus(latest_distill, output_dir=dream_dir / "lesson_i4_split")

    dataset_files = {
        "lora_sft_jepa_x": dream_dir / "lora_sft_jepa_x.jsonl",
        "lora_sft_gwaya": dream_dir / "lora_sft_gwaya.jsonl",
        "lora_sft_gwen": dream_dir / "lora_sft_gwen.jsonl",
        "rl_grpo_groups": dream_dir / "rl_grpo_verifier_groups.jsonl",
        "rl_dpo_pairs": dream_dir / "rl_dpo_cascade_pairs.jsonl",
        "shuffled_negative_control": Path(str(i4_split["control_path"])),
    }
    counts = {k: _count_jsonl_rows(p) for k, p in dataset_files.items()}
    lint_rep = lint_wiki(paths.wiki_root)

    # Elenchus Rule E5: Refuse hollow training runs when core datasets are empty
    e5_ok = (
        counts["lora_sft_jepa_x"] > 0
        and counts["rl_grpo_groups"] > 0
        and counts["rl_dpo_pairs"] > 0
        and counts["shuffled_negative_control"] > 0
    )
    if not e5_ok:
        raise ValueError(
            f"Refused by Elenchus Rule E5 (Empty-Eval / Hollow Training Guard): dataset_counts={counts}"
        )

    return {
        "timestamp_utc": ts,
        "redis_reachable": redis_reachable,
        "redis_conversations_harvested": len(conv_entries),
        "redis_cascade_traces_harvested": len(trace_entries),
        "harvest_snapshot_path": str(harvest_file),
        "wiki_lint_passed": lint_rep.passed,
        "wiki_pages_checked": lint_rep.pages_checked,
        "dataset_counts": counts,
        "dataset_paths": {k: str(p) for k, p in dataset_files.items()},
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def default_pytorch_worker_runner(
    *,
    repo_root: Path,
    dream_dir: Path,
    checkpoint_dir: Path,
    device: str,
    steps: int,
    include_7b: bool,
    ml_python: Path = DEFAULT_ML_PYTHON,
) -> dict[str, Any]:
    """Invoke `scripts/pytorch_p0_posttrain_worker.py` inside the PyTorch/NF4 virtualenv pinned to cores 2-7."""
    worker_script = repo_root / "scripts" / "pytorch_p0_posttrain_worker.py"
    python_exe = str(ml_python) if ml_python.exists() else "python3"
    out_json = checkpoint_dir / "worker_metrics.json"
    checkpoint_dir.mkdir(parents=True, exist_ok=True)

    cmd: list[str] = []
    if shutil.which("taskset"):
        cmd.extend(["taskset", "-c", "2-7"])
    cmd.extend(
        [
            python_exe,
            str(worker_script),
            "--dream-dir",
            str(dream_dir),
            "--out-dir",
            str(checkpoint_dir),
            "--metrics-out",
            str(out_json),
            "--device",
            device,
            "--steps",
            str(steps),
        ]
    )
    if include_7b:
        cmd.append("--include-7b")

    tmp_dir = checkpoint_dir.parent / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    env["TOKENIZERS_PARALLELISM"] = "false"
    env["TMPDIR"] = str(tmp_dir)
    env["TORCH_HOME"] = str(tmp_dir / "torch_cache")

    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=1800, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"PyTorch P0 post-training worker exited with code {proc.returncode}:\n"
            f"STDOUT:\n{proc.stdout[-1500:]}\nSTDERR:\n{proc.stderr[-1500:]}"
        )
    if not out_json.exists():
        raise FileNotFoundError(f"Worker completed without writing metrics JSON at {out_json}")
    return json.loads(out_json.read_text(encoding="utf-8"))


TRAINING_DATASETS = (
    "lora_sft_jepa_x.jsonl",
    "lora_sft_gwaya.jsonl",
    "lora_sft_gwen.jsonl",
    "rl_grpo_verifier_groups.jsonl",
    "rl_dpo_cascade_pairs.jsonl",
)
LAST_TRAINED_FILE = "last_trained_fingerprint.txt"


def create_run_dir(checkpoints_root: Path, stamp: str) -> Path:
    """Create a fresh directory for this run; an existing one is never reused or overwritten."""
    checkpoints_root.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, 1000):
        run_dir = checkpoints_root / (stamp if attempt == 1 else f"{stamp}-{attempt}")
        try:
            run_dir.mkdir()
        except FileExistsError:
            continue
        return run_dir
    raise FileExistsError(f"No free run directory for {stamp} under {checkpoints_root}")


def run_daily_dream_posttraining_cycle(
    paths: AgoraPaths,
    *,
    mode: PostTrainMode = "full-posttrain",
    requested_device: Literal["auto", "cuda", "cpu"] = "auto",
    steps: int = 12,
    include_7b: bool = True,
    min_cuda_free_mib: int = MIN_CUDA_FREE_MIB_DEFAULT,
    pause_file: Path | None = None,
    redis_client: RedisCliClient | None = None,
    vram_probe_fn: Callable[[], int] | None = None,
    lease_probe_fn: Callable[[], bool] | None = None,
    ollama_ps_fn: Callable[[], list[str]] | None = None,
    worker_runner_fn: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute the complete Dream Consolidation + Daily Post-Training + 5-Gate Promotion cycle."""
    blocked, reason = is_protected_path(paths.nightly_root)
    if blocked:
        raise PermissionError(reason)

    hw_plan = select_safe_training_device(
        requested_device=requested_device,
        min_cuda_free_mib=min_cuda_free_mib,
        pause_file=pause_file,
        vram_probe_fn=vram_probe_fn,
        lease_probe_fn=lease_probe_fn,
        ollama_ps_fn=ollama_ps_fn,
    )
    if hw_plan.paused:
        return {
            "schema": "agora.dream.daily_posttrain_receipt/1.0",
            "status": "paused",
            "mode": mode,
            "hardware_plan": asdict(hw_plan),
        }

    rc = redis_client or RedisCliClient()
    harvest_rep = harvest_live_redis_and_refresh_dream(paths, redis_client=rc)
    p0_math_check = verify_p0_nullspace_lora_and_grpo_step()

    date_slug = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    run_stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = create_run_dir(paths.nightly_root / "checkpoints", run_stamp)
    promoted_dir = paths.nightly_root / "checkpoints" / "promoted_latest"
    promoted_dir.mkdir(parents=True, exist_ok=True)

    adapter_decisions: list[dict[str, Any]] = []
    promoted_symlinks: dict[str, str] = {}
    worker_report: dict[str, Any] = {}

    fingerprint_file = paths.nightly_root / LAST_TRAINED_FILE
    fingerprint = dataset_fingerprint(
        [paths.nightly_root / "dream_datasets" / name for name in TRAINING_DATASETS],
        settings={"steps": steps, "include_7b": include_7b, "device": hw_plan.selected_device},
        code=[
            paths.repo_root / "scripts" / "pytorch_p0_posttrain_worker.py",
            Path(__file__).resolve().parents[1] / "evaluation.py",
        ],
    )
    unchanged = fingerprint_file.exists() and fingerprint_file.read_text(encoding="utf-8").strip() == fingerprint
    training_skipped = mode == "full-posttrain" and unchanged

    if mode == "full-posttrain" and not training_skipped:
        runner = worker_runner_fn or default_pytorch_worker_runner
        worker_report = runner(
            repo_root=paths.repo_root,
            dream_dir=paths.nightly_root / "dream_datasets",
            checkpoint_dir=run_dir,
            device=hw_plan.selected_device,
            steps=steps,
            include_7b=include_7b,
        )

        # Evaluate every trained candidate adapter through the 5-Gate Monotone Ratchet!
        for cand in worker_report.get("adapters", []):
            sample_code_file = run_dir / f"{cand['adapter_id']}_sample.py"
            sample_text = str(cand.get("decoded_sample", ""))
            sample_code_file.write_text(sample_text, encoding="utf-8")
            gate_res = run_gate_on_files([sample_code_file])
            zero_stub_ok = bool(cand.get("gwaya_zero_stub_passed", True)) and bool(sample_text.strip()) and (gate_res.exit_code == 0)

            eval_metrics = CandidateEvalMetrics(
                adapter_id=str(cand["adapter_id"]),
                incumbent_pass_rate=float(cand["incumbent_score"]),
                candidate_pass_rate=float(cand["candidate_score"]),
                shuffled_control_pass_rate=float(cand["shuffled_control_score"]),
                wiki_prose_delta_abs=float(cand["prose_nll_delta_abs"]),
                max_p0_annihilation=float(cand["max_p0_leakage_frobenius"]),
                rankme=float(cand["rankme"]),
                trap_auroc=float(cand["trap_auroc"]),
                gwaya_zero_stub_passed=zero_stub_ok,
            )
            verdict = evaluate_5gate_ratchet(eval_metrics, **DREAM_PROMOTION_POLICY)
            eval_rows = cand.get("eval_rows") or {}
            if not eval_rows or min(eval_rows.values()) < MIN_EVAL_ROWS:
                verdict = replace(
                    verdict,
                    promoted=False,
                    failed_gates=(*verdict.failed_gates, f"held_out_evidence: eval_rows={eval_rows}"),
                    summary=f"REJECTED {cand['adapter_id']}: no held-out evidence",
                )
            ckpt_path = Path(str(cand["checkpoint_path"]))
            ckpt_sha = _sha256_file(ckpt_path) if ckpt_path.exists() else ""

            if verdict.promoted and ckpt_path.exists():
                link_path = promoted_dir / f"{cand['family']}_latest.pt"
                tmp_link = promoted_dir / f".{cand['family']}_latest.pt.tmp"
                if tmp_link.exists() or tmp_link.is_symlink():
                    tmp_link.unlink()
                tmp_link.symlink_to(ckpt_path)
                tmp_link.replace(link_path)
                promoted_symlinks[str(cand["family"])] = str(link_path)

            adapter_decisions.append(
                {
                    "adapter_id": cand["adapter_id"],
                    "family": cand["family"],
                    "base_model": cand["base_model"],
                    "objective": cand["objective"],
                    "checkpoint_path": str(ckpt_path),
                    "checkpoint_sha256": ckpt_sha,
                    "raw_training_telemetry": {
                        k: v
                        for k, v in cand.items()
                        if k not in ("adapter_id", "family", "base_model", "objective", "checkpoint_path", "decoded_sample")
                    },
                    "ratchet_metrics": asdict(eval_metrics),
                    "ratchet_verdict": asdict(verdict),
                }
            )

    # Remember what was trained only once every candidate was evaluated, so a crashed night is retried.
    if mode == "full-posttrain" and not training_skipped and adapter_decisions:
        fingerprint_file.write_text(fingerprint + "\n", encoding="utf-8")

    post_vram_mib = int((vram_probe_fn or query_t4_free_vram_mib)())
    vram_guard_ok = (post_vram_mib >= TESLA_T4_VRAM_GUARD_MIB) or (hw_plan.selected_device == "cpu" and post_vram_mib == 0)

    n_promoted = sum(1 for d in adapter_decisions if d["ratchet_verdict"]["promoted"])
    trained = mode == "full-posttrain" and not training_skipped
    # A night whose adapters were trained and judged is a successful night, promoted or not: refusing an adapter is the gates working.
    # It is degraded only when training was due and produced nothing to judge.
    all_promoted = (not trained) or len(adapter_decisions) > 0
    promotion = "not_trained" if not trained else ("all" if adapter_decisions and n_promoted == len(adapter_decisions) else ("some" if n_promoted else "none"))

    receipt: dict[str, Any] = {
        "schema": "agora.dream.daily_posttrain_receipt/1.0",
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "mode": mode,
        "status": "ok" if (harvest_rep["wiki_lint_passed"] and all_promoted and vram_guard_ok) else "degraded",
        "promotion": promotion,
        "promotion_policy": DREAM_PROMOTION_POLICY,
        "hardware_plan": asdict(hw_plan),
        "post_run_free_vram_mib": post_vram_mib,
        "vram_headroom_guard_4300_mib_respected": vram_guard_ok,
        "dream_harvest": harvest_rep,
        "p0_algebraic_check": p0_math_check,
        "run_dir": str(run_dir),
        "dataset_fingerprint": fingerprint,
        "training_skipped": "no new training data since the last evaluated run" if training_skipped else None,
        "worker_summary": {
            "device_used": worker_report.get("device_used", "none"),
            "min_free_vram_observed_mib": worker_report.get("min_free_vram_observed_mib", post_vram_mib),
            "elapsed_sec": worker_report.get("elapsed_sec", 0.0),
            "deferred_7b_spot_plan": worker_report.get("deferred_7b_spot_plan"),
        },
        "adapter_promotions": adapter_decisions,
        "promoted_symlinks": promoted_symlinks,
    }
    receipt_json_bytes = json.dumps(receipt, sort_keys=True, ensure_ascii=False).encode("utf-8")
    receipt["receipt_sha256"] = hashlib.sha256(receipt_json_bytes).hexdigest()

    disk2_receipt = run_dir / f"DREAM_POSTTRAIN_RECEIPT_{mode.replace('-', '_')}.json"
    disk2_receipt.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    append_log(
        paths.wiki_root,
        operation=f"dream-{mode}",
        title=f"device={hw_plan.selected_device} promoted={len(promoted_symlinks)}",
        detail=f"receipt_sha256={receipt['receipt_sha256'][:16]} post_vram={post_vram_mib}MiB",
    )

    if rc.ping():
        rc.xadd_turn(
            REDIS_RECEIPT_STREAM,
            NormalizedTurn(
                harness="agora_daily_posttrainer",
                session_id=f"posttrain-{date_slug}",
                role="system",
                content=json.dumps(
                    {
                        "mode": mode,
                        "status": receipt["status"],
                        "device": hw_plan.selected_device,
                        "promoted_families": sorted(promoted_symlinks.keys()),
                        "post_free_vram_mib": post_vram_mib,
                        "receipt_sha256": receipt["receipt_sha256"],
                    },
                    ensure_ascii=False,
                ),
                secret_hits=(),
            ),
        )

    return receipt

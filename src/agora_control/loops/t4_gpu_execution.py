"""`agora-ctl t4-exec`: the P0 null-space proxy step, run on the Tesla T4 when it is free.

What the job is: a P0 null-space proxy step. For each job family it trains a 2,048-parameter adapter
(`B` 64x16 and `A` 16x64, projected by `P0 = I - V_0^T V_0`) on 64-dim hashed character-trigram features of
the job's SFT/RL rows. No base model is loaded, no quantization is applied, and no promotion ratchet is
evaluated. The model names in the plan (`model_declared`) say which family the data was prepared for; the
receipt records `model_loaded: null`.

Honesty and fail-closed rules (audit of 26 Dec 2026):
  1. The device label comes from what ran: `cuda_t4` only when every job ran the torch CUDA backend with a
     peak CUDA allocation above 0 on a device whose CUDA name is a Tesla T4 (`cuda:<name>` otherwise). When
     CUDA is required and torch CUDA is not usable, nothing runs and the status is `not_run` (exit 2). A CPU
     fallback (`--allow-cpu-fallback`) is never a `pass`; nor is a run with skipped jobs (`fail`, or `not_run`
     when every job was skipped).
  2. Declared model and quantization are kept apart from `model_loaded`, `trained_params` and
     `quantization_applied`.
  3. The ratchet is `not_evaluated`: this job measures no held-out pass rate, RankMe or AUROC. Every metric
     is measured in the run or `null`; none is a literal or derived from literal rewards.
  4. Each run that takes the lease writes a new receipt file (opened with `"x"`, never overwritten) with
     start/end UTC, duration, torch/CUDA versions, VRAM sampled during each job and the sha256 of every
     training file, also when a job raises (status `error`). A lockfile left by a dead holder is reclaimed.
  5. Rule R-82 path firewall, `>= 4,300 MiB` free-VRAM headroom (`T4_MIN_FREE_HEADROOM_MIB`), FP16 autocast
     with BF16 forbidden on SM 7.5, and the exclusive GPU lease released in `finally`.
"""

from __future__ import annotations

import contextlib
from dataclasses import asdict, dataclass
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Iterator, Literal

from agora_control.config import AgoraPaths, is_protected_path
from agora_control.loops.dream_lora_rl_pipeline import verify_p0_nullspace_lora_and_grpo_step

T4_MIN_FREE_HEADROOM_MIB = 4300
T4_DEFAULT_REQUIRED_FREE_MIB = 6200
T4_NOMINAL_TOTAL_MIB = 15360

T4_RECEIPT_SCHEMA = "agora.t4_gpu_execution_receipt/2.0"
T4_RECEIPT_SUBDIR = "t4_exec"
T4_PROXY_D_MODEL = 64
T4_PROXY_MAX_RANK = 16
T4_JOB_KIND = "p0_nullspace_proxy_step"
T4_JOB_DESCRIPTION = (
    "P0 null-space proxy step: on CUDA it trains a 2,048-parameter adapter (B 64x16, A 16x64) on 64-dim "
    "hashed character-trigram features of the job's rows; without CUDA it trains nothing. No base model is "
    "loaded, no quantization is applied, and no ratchet is evaluated."
)
T4_RATCHET_NOT_EVALUATED = {
    "status": "not_evaluated",
    "reason": "t4-exec runs no held-out evaluation: no pass rate, shuffled control, RankMe or AUROC is measured.",
}
# Admission threshold per job family (free MiB before the job starts); the plan and the PR watcher both use it
T4_JOB_REQUIRED_FREE_MIB: dict[str, int] = {"jepa_x": 5800, "gwaya": 6200, "gwen": 7800, "quantumlm": 7800, "biolm": 7800, "seclm": 7800}
T4_DEVICE_NAME_MARKER = "Tesla T4"
CUDA_BACKEND_PREFIX = "pytorch_cuda"
CPU_FALLBACK_BACKEND = "cpu_exact_p0_fallback"

GpuJobTarget = Literal["all", "jepa_x", "gwaya", "gwen", "quantumlm", "biolm", "seclm"]


@dataclass(frozen=True)
class T4DeviceSnapshot:
    """Point-in-time hardware probe of the GCP NVIDIA Tesla T4 GPU."""

    gpu_present: bool
    gpu_name: str
    total_vram_mib: int
    free_vram_mib: int
    compute_capability: str
    headroom_guard_ok: bool
    admission_ok: bool
    safe_cuda_memory_fraction: float
    precision_policy: str
    note: str


@dataclass(frozen=True)
class T4TrainingJobSpec:
    """Plan of one `P0` null-space proxy step on the Tesla T4.

    `model_declared` and `quantization_declared` name the model family the job's data was prepared for. This
    job does not load that model: see `T4_JOB_DESCRIPTION`.
    """

    job_id: str
    target_family: Literal["jepa_x", "gwaya", "gwen", "quantumlm", "biolm", "seclm"]
    model_declared: str
    lora_rank: int
    lora_alpha: int
    quantization_declared: Literal["fp16_lora", "nf4_fp16_qlora"]
    rl_objective: Literal["kernel_grpo", "cascade_dpo", "ker_v0_quantum_dpo", "ker_v0_biolm_dpo", "ker_v0_seclm_dpo"]
    sft_dataset_path: str
    rl_dataset_path: str
    checkpoint_dir: str
    required_free_vram_mib: int
    fp16: bool
    bf16: bool


@dataclass(frozen=True)
class T4ExecutionReport:
    """Fail-closed outcome of one `t4-exec` run and the path and sha256 of its immutable receipt.

    `execution_backend` is `cuda_t4` only when every job ran on torch CUDA with a peak allocation above 0 on a
    device whose CUDA name is a Tesla T4; `cuda:<device name>` when CUDA ran on another device; `cpu_fallback`
    when a job ran without CUDA; and `none` when no job ran. `status` is `error` when a job raised.
    """

    status: Literal["pass", "fail", "not_run", "error"]
    exit_code: int
    execution_backend: str
    subjects_scanned: int
    device_snapshot: dict[str, Any]
    jobs_executed: tuple[dict[str, Any], ...]
    receipt_path: str
    receipt_sha256: str
    reason: str
    job_kind: str = T4_JOB_KIND
    job_description: str = T4_JOB_DESCRIPTION
    ratchet_status: str = "not_evaluated"
    jobs_skipped: tuple[dict[str, str], ...] = ()


def compute_t4_safe_memory_fraction(
    *,
    total_vram_mib: int,
    free_vram_mib: int,
    min_headroom_mib: int = T4_MIN_FREE_HEADROOM_MIB,
) -> float:
    """Compute the maximum PyTorch per-process CUDA memory fraction preserving `>= 4,300 MiB` free VRAM."""
    if total_vram_mib <= 0 or free_vram_mib <= min_headroom_mib:
        return 0.0
    usable_mib = free_vram_mib - min_headroom_mib
    raw_fraction = usable_mib / float(total_vram_mib)
    return round(min(0.72, max(0.05, raw_fraction)), 4)


def probe_t4_device(
    *,
    required_free_mib: int = T4_DEFAULT_REQUIRED_FREE_MIB,
    min_headroom_mib: int = T4_MIN_FREE_HEADROOM_MIB,
    nvidia_smi_runner: Callable[[], str | None] | None = None,
) -> T4DeviceSnapshot:
    """Inspect live NVIDIA GPU telemetry via `nvidia-smi` without allocating CUDA context memory."""
    raw_line: str | None = None
    if nvidia_smi_runner is not None:
        raw_line = nvidia_smi_runner()
    elif shutil.which("nvidia-smi") is not None:
        try:
            out = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,memory.free,compute_cap",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                timeout=5,
            ).strip()
            raw_line = out.splitlines()[0].strip() if out else None
        except Exception:
            raw_line = None

    if not raw_line:
        return T4DeviceSnapshot(
            gpu_present=False,
            gpu_name="none",
            total_vram_mib=0,
            free_vram_mib=0,
            compute_capability="0.0",
            headroom_guard_ok=False,
            admission_ok=False,
            safe_cuda_memory_fraction=0.0,
            precision_policy="fp16_gradscaler_no_bf16",
            note="No NVIDIA GPU detected via nvidia-smi.",
        )

    parts = [p.strip() for p in raw_line.split(",")]
    name = parts[0] if len(parts) >= 1 else "NVIDIA GPU"
    total_mib = int(float(parts[1])) if len(parts) >= 2 else T4_NOMINAL_TOTAL_MIB
    free_mib = int(float(parts[2])) if len(parts) >= 3 else 0
    cc = parts[3] if len(parts) >= 4 else "7.5"

    headroom_ok = free_mib >= min_headroom_mib
    admission_ok = headroom_ok and (free_mib >= required_free_mib)
    mem_frac = compute_t4_safe_memory_fraction(
        total_vram_mib=total_mib,
        free_vram_mib=free_mib,
        min_headroom_mib=min_headroom_mib,
    )
    note = (
        f"{name} FREE ({free_mib}/{total_mib} MiB free >= {required_free_mib} MiB; "
        f"PyTorch fraction capped at {mem_frac:.4f} to preserve >= {min_headroom_mib} MiB headroom)."
        if admission_ok
        else (
            f"{name} insufficient free VRAM ({free_mib}/{total_mib} MiB < {required_free_mib} MiB required "
            f"for >= {min_headroom_mib} MiB headroom guard)."
        )
    )
    return T4DeviceSnapshot(
        gpu_present=True,
        gpu_name=name,
        total_vram_mib=total_mib,
        free_vram_mib=free_mib,
        compute_capability=cc,
        headroom_guard_ok=headroom_ok,
        admission_ok=admission_ok,
        safe_cuda_memory_fraction=mem_frac,
        # A policy for what may run on SM 7.5, not a record of what ran (see the job receipt for that)
        precision_policy="fp16_gradscaler_bf16_forbidden",
        note=note,
    )


def _assert_safe_writable_path(target: Path) -> None:
    blocked, reason = is_protected_path(target)
    if blocked:
        raise PermissionError(reason)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # alive, owned by another user
        return True
    return True


def _reclaim_stale_agora_lock(path: Path, *, sidecar: bool, min_age_s: float = 60.0) -> str | None:
    """Delete an Agora lockfile whose holder is provably gone and return why; return None when it may be held.

    Reclaimed: our own lock JSON whose `pid` is dead, or an Agora sidecar with no pid that is older than
    `min_age_s` (a holder killed between creating and writing it). Never touched: a file without our JSON (such
    as the shared `t4.lock` managed by `gpu_lease.py`), a live pid, or a fresh pid-less sidecar.
    """
    try:
        raw = path.read_text(encoding="utf-8").strip()
        age_s = time.time() - path.stat().st_mtime
    except OSError:
        return None
    try:
        meta = json.loads(raw) if raw else {}
    except ValueError:
        meta = None
    pid = meta.get("pid") if isinstance(meta, dict) else None
    if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
        ours = sidecar or str(meta.get("owner", "")).startswith("agora-")  # type: ignore[union-attr]
        if not ours or _pid_alive(pid):
            return None
        why = f"holder pid {pid} is dead"
    elif sidecar and meta is not None and age_s >= min_age_s:
        why = f"sidecar without a holder pid, {int(age_s)} s old"
    else:
        return None
    path.unlink(missing_ok=True)
    return why


@contextlib.contextmanager
def acquire_t4_gpu_lease(
    *,
    owner: str,
    lock_path: Path,
    lease_script: Path | None = None,
) -> Iterator[dict[str, Any]]:
    """Acquire exclusive T4 lease via shared `gpu_lease.py` (if installed) + atomic Disk-2 PID lockfile."""
    _assert_safe_writable_path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    if lease_script is None:
        env_script = os.environ.get("AGORA_GPU_LEASE_SCRIPT")
        if env_script is None:
            resolved_script: Path | None = Path("/mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py")
        elif env_script.strip():
            resolved_script = Path(env_script.strip())
        else:
            resolved_script = None
    else:
        resolved_script = lease_script

    used_script = False
    if resolved_script is not None and resolved_script.is_file():
        proc = subprocess.run(
            [
                "python3",
                str(resolved_script),
                "acquire",
                "--holder",
                owner,
                "--purpose",
                f"agora-t4-exec:{owner}",
                "--ttl",
                "1800",
                "--pid",
                str(os.getpid()),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"gpu_lease.py refused lease for '{owner}': {proc.stderr.strip() or proc.stdout.strip()}")
        used_script = True

    # Preserve shared `t4.lock` managed by `gpu_lease.py` (fcntl.flock) by using an Agora sidecar PID lockfile
    pid_lock_path = lock_path.parent / f"{lock_path.stem}.agora_pid.lock" if used_script else lock_path
    reclaimed: str | None = None
    try:
        fd = os.open(str(pid_lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError as exc:
        # A holder killed on timeout (SIGKILL skips `finally`) leaves its lockfile: reclaim it once if provably stale
        reclaimed = _reclaim_stale_agora_lock(pid_lock_path, sidecar=used_script)
        try:
            if reclaimed is None:
                raise FileExistsError(str(pid_lock_path)) from exc
            fd = os.open(str(pid_lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError as exc2:
            if used_script and resolved_script is not None:
                subprocess.run(["python3", str(resolved_script), "release", "--holder", owner], check=False, timeout=5)
            raise RuntimeError(f"GPU lease lockfile already held at {pid_lock_path}") from exc2

    meta = {
        "owner": owner,
        "pid": os.getpid(),
        "acquired_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "used_lease_script": used_script,
        "lock_path": str(pid_lock_path),
        "reclaimed_stale_lock": reclaimed,
    }
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(meta) + "\n")
        yield meta
    finally:
        try:
            if pid_lock_path.exists():
                pid_lock_path.unlink()
        finally:
            if used_script and resolved_script is not None:
                subprocess.run(
                    ["python3", str(resolved_script), "release", "--holder", owner],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )


def _discover_quantumlm_shards(quantum_repo: Path | None) -> tuple[str, str]:
    """Locate oracle-verified 2-turn `JEPA-QuantumLM` JSONL shards.

    An explicit `quantum_repo` is the only place searched; the default host checkouts are searched only when
    none is given.
    """
    candidates: list[Path] = (
        [quantum_repo]
        if quantum_repo is not None
        else [
            Path("/mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing"),
            Path.home() / "xdev" / "SocrateAI-Scientific-QuantumComputing",
            Path.home() / "SocrateAI-Scientific-QuantumComputing",
        ]
    )
    for root in candidates:
        shard_dir = root / "solvers" / "quantumlm_loop" / "shards"
        w1 = shard_dir / "wave1_amendment_q1_2turn_cpu.jsonl"
        w4 = shard_dir / "wave4_qc4_frustration_2turn_cpu.jsonl"
        if w1.is_file():
            rl_path = str(w4 if w4.is_file() else w1)
            return str(w1), rl_path
    return "", ""


def _discover_biolm_shards(oncology_repo: Path | None, dream_dir: Path) -> tuple[str, str]:
    """Locate split-isolated Oncology `JEPA-BioLM` SFT/DPO JSONL shards when present."""
    if oncology_repo is not None:
        s_dir = oncology_repo / "results" / "jepa_biolm"
        sft = s_dir / "lora_sft_biolm.jsonl"
        dpo = s_dir / "rl_dpo_biolm_pairs.jsonl"
        if sft.is_file():
            return str(sft), str(dpo if dpo.is_file() else sft)
    d_sft = dream_dir / "lora_sft_biolm.jsonl"
    d_dpo = dream_dir / "rl_dpo_biolm_pairs.jsonl"
    if d_sft.is_file():
        return str(d_sft), str(d_dpo if d_dpo.is_file() else d_sft)
    return "", ""


def _discover_seclm_shards(
    crypto_repo: Path | None,
    dream_dir: Path,
    *,
    search_default_hosts: bool = False,
) -> tuple[str, str]:
    """Locate split-isolated CryptoShield `JEPA-SecLM` train-only SFT/DPO shards when present."""
    candidates: list[Path] = []
    if crypto_repo is not None:
        candidates.append(crypto_repo)
    elif search_default_hosts:
        candidates.extend(
            [
                Path("/mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-CryptoShield"),
                Path.home() / "xdev" / "SocrateAI-Scientific-CryptoShield",
                Path.home() / "SocrateAI-Scientific-CryptoShield",
            ]
        )
    for root in candidates:
        s_dir = root / "artifacts" / "jepa_seclm"
        sft = s_dir / "lora_sft_seclm.jsonl"
        dpo = s_dir / "rl_dpo_seclm_pairs.jsonl"
        if sft.is_file():
            return str(sft), str(dpo if dpo.is_file() else sft)
    d_sft = dream_dir / "lora_sft_seclm.jsonl"
    d_dpo = dream_dir / "rl_dpo_seclm_pairs.jsonl"
    if d_sft.is_file():
        return str(d_sft), str(d_dpo if d_dpo.is_file() else d_sft)
    return "", ""


def build_free_t4_execution_plan(
    *,
    paths: AgoraPaths,
    dream_dir: Path | None = None,
    quantum_repo: Path | None = None,
    oncology_repo: Path | None = None,
    crypto_repo: Path | None = None,
    job_filter: GpuJobTarget = "all",
) -> list[T4TrainingJobSpec]:
    """Plan the P0 null-space proxy steps (one per job family); `model_declared` is not loaded by the job."""
    resolved_dream = dream_dir or (paths.nightly_root / "dream_datasets")
    ckpt_root = paths.nightly_root / "t4_checkpoints"
    _assert_safe_writable_path(resolved_dream)
    _assert_safe_writable_path(ckpt_root)

    q_sft, q_rl = _discover_quantumlm_shards(quantum_repo)
    if not q_sft:
        q_sft = str(resolved_dream / "lora_sft_jepa_x.jsonl")
        q_rl = str(resolved_dream / "rl_grpo_verifier_groups.jsonl")

    all_specs = [
        T4TrainingJobSpec(
            job_id="dream-job-1-jepa-x-p0-proxy-grpo",
            target_family="jepa_x",
            model_declared="Qwen/Qwen2.5-Coder-1.5B-Instruct",
            lora_rank=32,
            lora_alpha=64,
            quantization_declared="fp16_lora",
            rl_objective="kernel_grpo",
            sft_dataset_path=str(resolved_dream / "lora_sft_jepa_x.jsonl"),
            rl_dataset_path=str(resolved_dream / "rl_grpo_verifier_groups.jsonl"),
            checkpoint_dir=str(ckpt_root / "jepa_x_p0_proxy_grpo"),
            required_free_vram_mib=T4_JOB_REQUIRED_FREE_MIB["jepa_x"],
            fp16=True,
            bf16=False,
        ),
        T4TrainingJobSpec(
            job_id="dream-job-2-gwaya-p0-proxy-repair-dpo",
            target_family="gwaya",
            model_declared="Qwen/Qwen2.5-Coder-3B-Instruct",
            lora_rank=16,
            lora_alpha=32,
            quantization_declared="nf4_fp16_qlora",
            rl_objective="cascade_dpo",
            sft_dataset_path=str(resolved_dream / "lora_sft_gwaya.jsonl"),
            rl_dataset_path=str(resolved_dream / "rl_dpo_cascade_pairs.jsonl"),
            checkpoint_dir=str(ckpt_root / "gwaya_p0_proxy_repair_dpo"),
            required_free_vram_mib=T4_JOB_REQUIRED_FREE_MIB["gwaya"],
            fp16=True,
            bf16=False,
        ),
        T4TrainingJobSpec(
            job_id="dream-job-3-gwen-p0-proxy-last-resort",
            target_family="gwen",
            model_declared="Qwen/Qwen2.5-Coder-7B-Instruct",
            lora_rank=16,
            lora_alpha=32,
            quantization_declared="nf4_fp16_qlora",
            rl_objective="kernel_grpo",
            sft_dataset_path=str(resolved_dream / "lora_sft_gwen.jsonl"),
            rl_dataset_path=str(resolved_dream / "rl_grpo_verifier_groups.jsonl"),
            checkpoint_dir=str(ckpt_root / "gwen_p0_proxy_last_resort"),
            required_free_vram_mib=T4_JOB_REQUIRED_FREE_MIB["gwen"],
            fp16=True,
            bf16=False,
        ),
        T4TrainingJobSpec(
            job_id="dream-job-4-jepa-quantumlm-p0-proxy-ker-v0",
            target_family="quantumlm",
            model_declared="Qwen/Qwen2.5-Coder-7B-Instruct",
            lora_rank=16,
            lora_alpha=32,
            quantization_declared="nf4_fp16_qlora",
            rl_objective="ker_v0_quantum_dpo",
            sft_dataset_path=q_sft,
            rl_dataset_path=q_rl,
            checkpoint_dir=str(ckpt_root / "jepa_quantumlm_p0_proxy_ker_v0"),
            required_free_vram_mib=T4_JOB_REQUIRED_FREE_MIB["quantumlm"],
            fp16=True,
            bf16=False,
        ),
    ]
    b_sft, b_rl = _discover_biolm_shards(oncology_repo, resolved_dream)
    if job_filter == "biolm" or oncology_repo is not None or bool(b_sft):
        all_specs.append(
            T4TrainingJobSpec(
                job_id="dream-job-5-jepa-biolm-p0-proxy-ker-v0",
                target_family="biolm",
                model_declared="Qwen/Qwen2.5-Coder-7B-Instruct",
                lora_rank=16,
                lora_alpha=32,
                quantization_declared="nf4_fp16_qlora",
                rl_objective="ker_v0_biolm_dpo",
                sft_dataset_path=b_sft or str(resolved_dream / "lora_sft_biolm.jsonl"),
                rl_dataset_path=b_rl or str(resolved_dream / "rl_dpo_biolm_pairs.jsonl"),
                checkpoint_dir=str(ckpt_root / "jepa_biolm_p0_proxy_ker_v0"),
                required_free_vram_mib=T4_JOB_REQUIRED_FREE_MIB["biolm"],
                fp16=True,
                bf16=False,
            )
        )
    s_sft, s_rl = _discover_seclm_shards(
        crypto_repo,
        resolved_dream,
        search_default_hosts=(job_filter == "seclm"),
    )
    if job_filter == "seclm" or crypto_repo is not None or bool(s_sft):
        all_specs.append(
            T4TrainingJobSpec(
                job_id="dream-job-6-jepa-seclm-p0-proxy-ker-v0",
                target_family="seclm",
                model_declared="Qwen/Qwen2.5-Coder-7B-Instruct",
                lora_rank=16,
                lora_alpha=32,
                quantization_declared="nf4_fp16_qlora",
                rl_objective="ker_v0_seclm_dpo",
                sft_dataset_path=s_sft or str(resolved_dream / "lora_sft_seclm.jsonl"),
                rl_dataset_path=s_rl or str(resolved_dream / "rl_dpo_seclm_pairs.jsonl"),
                checkpoint_dir=str(ckpt_root / "jepa_seclm_p0_proxy_ker_v0"),
                required_free_vram_mib=T4_JOB_REQUIRED_FREE_MIB["seclm"],
                fp16=True,
                bf16=False,
            )
        )
    if job_filter == "all":
        return all_specs
    return [spec for spec in all_specs if spec.target_family == job_filter]


def _load_nonempty_jsonl(path_str: str) -> list[dict[str, Any]]:
    path = Path(path_str)
    if not path_str or not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _file_sha256(path_str: str) -> str | None:
    path = Path(path_str)
    if not path_str or not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _encode_text_feature_vec(text: str, dim: int) -> list[float]:
    """Deterministic unit-norm hashed n-gram embedding for fast `P0 = I - V_0^T V_0` subspace training steps."""
    vec = [0.0] * dim
    clean = text.strip()
    if not clean:
        vec[0] = 1.0
        return vec
    for idx in range(len(clean) - 2):
        gram = clean[idx : idx + 3].encode("utf-8")
        digest = hashlib.blake2b(gram, digest_size=4).digest()
        h_val = int.from_bytes(digest, "little")
        slot = h_val % dim
        sign = 1.0 if ((h_val >> 16) & 1) == 0 else -1.0
        vec[slot] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _extract_training_pairs(
    sft_rows: list[dict[str, Any]],
    rl_rows: list[dict[str, Any]],
) -> tuple[list[str], list[str], bool]:
    """Positive texts, negative texts, and whether a synthetic negative had to be added (rollout rewards only split rows)."""
    pos_texts: list[str] = []
    neg_texts: list[str] = []

    for row in sft_rows:
        msgs = row.get("messages")
        if isinstance(msgs, list) and len(msgs) >= 2:
            pos_texts.append(str(msgs[-1].get("content", "")))
        elif "chosen_code" in row:
            pos_texts.append(str(row["chosen_code"]))
            if "rejected_turn1_code" in row:
                neg_texts.append(str(row["rejected_turn1_code"]))

    for r_row in rl_rows:
        if "rollouts" in r_row and isinstance(r_row["rollouts"], list):
            for ro in r_row["rollouts"]:
                rew = float(ro.get("reward", 0.0))
                comp = str(ro.get("completion", ""))
                if rew > 0:
                    pos_texts.append(comp)
                else:
                    neg_texts.append(comp)
        elif "chosen" in r_row and "rejected" in r_row:
            pos_texts.append(str(r_row["chosen"]))
            neg_texts.append(str(r_row["rejected"]))
        elif "chosen_code" in r_row:
            pos_texts.append(str(r_row["chosen_code"]))
            neg_texts.append(str(r_row.get("rejected_turn1_code") or r_row.get("rejected_hard_negative") or "pass"))

    synthetic_negative = not neg_texts
    if synthetic_negative:
        neg_texts.append("# elenchus_rejected_counterfactual\npass")
    return pos_texts, neg_texts, synthetic_negative


def _torch_cuda_probe() -> tuple[Any, dict[str, Any]]:
    """Return (torch module or None, environment) for this interpreter, without creating a CUDA context."""
    env: dict[str, Any] = {
        "python_version": platform.python_version(),
        "torch_version": None,
        "torch_cuda_version": None,
        "cuda_available": False,
        "detail": "",
    }
    try:
        import torch  # type: ignore[import-not-found]  # noqa: PLC0415
    except Exception as exc:  # ImportError, or a broken CUDA build raising at import time
        env["detail"] = f"torch is not importable in this interpreter ({type(exc).__name__})"
        return None, env
    env["torch_version"] = str(getattr(torch, "__version__", "unknown"))
    env["torch_cuda_version"] = getattr(getattr(torch, "version", None), "cuda", None)
    try:
        available = bool(torch.cuda.is_available())
    except Exception as exc:  # pragma: no cover - depends on the local driver
        available = False
        env["detail"] = f"torch.cuda.is_available() raised {type(exc).__name__}"
    env["cuda_available"] = available
    if not available and not env["detail"]:
        env["detail"] = "torch.cuda.is_available() is False in this interpreter"
    return (torch if available else None), env


class _VramSampler:
    """Sample free VRAM (nvidia-smi) in a background thread while one job runs; `sample()` adds one sample now."""

    def __init__(self, read_free_mib: Callable[[], int | None], *, interval_s: float = 1.0) -> None:
        self._read = read_free_mib
        self._interval = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.samples: list[dict[str, Any]] = []

    def sample(self) -> None:
        free = self._read()
        if free is not None:
            self.samples.append({"utc": _utc_now().isoformat(timespec="milliseconds"), "free_vram_mib": int(free)})

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.sample()
            self._stop.wait(self._interval)

    def __enter__(self) -> _VramSampler:
        self._thread = threading.Thread(target=self._loop, name="t4-vram-sampler", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10.0)

    @property
    def min_free_mib(self) -> int | None:
        return min((s["free_vram_mib"] for s in self.samples), default=None)


def _run_cuda_proxy_step(  # pragma: no cover - requires torch with CUDA on the Tesla T4
    torch: Any,
    spec: T4TrainingJobSpec,
    pos_vecs: list[list[float]],
    neg_vecs: list[list[float]],
    *,
    steps: int,
    safe_cuda_fraction: float,
    run_ckpt_dir: Path,
    sample_vram: Callable[[], None],
) -> dict[str, Any]:
    """Train the 2,048-parameter `P0`-projected adapter on CUDA; every number returned is measured here."""
    d_model = T4_PROXY_D_MODEL
    k_prot = 8
    rank = min(spec.lora_rank, T4_PROXY_MAX_RANK)
    device = torch.device("cuda:0")
    if safe_cuda_fraction > 0.0:
        torch.cuda.set_per_process_memory_fraction(safe_cuda_fraction, device=0)
    # The peak is per process: reset it so this job's peak is not inherited from the previous job
    torch.cuda.reset_peak_memory_stats(0)
    torch.manual_seed(20261216)
    q_orth, _ = torch.linalg.qr(torch.randn((d_model, k_prot), device=device, dtype=torch.float32))
    v0 = q_orth.T.contiguous()
    p0 = torch.eye(d_model, device=device, dtype=torch.float32) - (v0.T @ v0)
    b_param = torch.nn.Parameter(0.05 * torch.randn((d_model, rank), device=device, dtype=torch.float32))
    a_param = torch.nn.Parameter((0.05 * torch.randn((rank, d_model), device=device, dtype=torch.float32)) @ p0)
    trained_params = int(b_param.numel() + a_param.numel())
    opt = torch.optim.AdamW([b_param, a_param], lr=2e-2, weight_decay=1e-4)
    scaler = torch.amp.GradScaler("cuda", enabled=spec.fp16)
    x_pos = torch.tensor(pos_vecs, device=device, dtype=torch.float32)
    x_neg = torch.tensor(neg_vecs, device=device, dtype=torch.float32)
    initial_loss: float | None = None
    final_loss: float | None = None
    for step_i in range(max(1, steps)):
        opt.zero_grad(set_to_none=True)
        with torch.amp.autocast("cuda", dtype=torch.float16, enabled=spec.fp16):
            delta_w = b_param @ (a_param @ p0)
            loss = torch.nn.functional.softplus((x_neg @ delta_w.T).pow(2).mean() - (x_pos @ delta_w.T).pow(2).mean() + 0.25)
        if step_i == 0:
            initial_loss = float(loss.detach().cpu().item())
        scaler.scale(loss).backward()
        scaler.step(opt)
        scaler.update()
        with torch.no_grad():
            a_param.copy_(a_param @ p0)
        final_loss = float(loss.detach().cpu().item())
    torch.cuda.synchronize(0)
    sample_vram()  # tensors are still allocated: one sample inside the job, however short it is
    with torch.no_grad():
        delta_final = b_param @ (a_param @ p0)
        leakage = float(torch.linalg.matrix_norm(delta_final @ v0.T, ord="fro").cpu().item())
        adapter_norm = float(torch.linalg.matrix_norm(delta_final, ord="fro").cpu().item())
        peak_alloc_mib = round(torch.cuda.max_memory_allocated(0) / (1024.0 * 1024.0), 3)
        run_ckpt_dir.mkdir(parents=True, exist_ok=False)
        ckpt_file = run_ckpt_dir / "p0_nullspace_adapter.pt"
        torch.save({"job_id": spec.job_id, "B": b_param.cpu(), "A_proj": (a_param @ p0).cpu(), "V0": v0.cpu()}, ckpt_file)
    return {
        "backend": "pytorch_cuda_fp16_t4" if spec.fp16 else "pytorch_cuda_fp32_t4",
        "cuda_device_name": str(torch.cuda.get_device_name(0)),
        "precision_applied": "fp32 parameters, fp16 autocast + GradScaler" if spec.fp16 else "fp32",
        "trained_params": trained_params,
        "adapter_shapes": {"B": [d_model, rank], "A": [rank, d_model]},
        "checkpoint_file": str(ckpt_file),
        "checkpoint_sha256": _file_sha256(str(ckpt_file)),
        "initial_loss": None if initial_loss is None else round(initial_loss, 6),
        "final_loss": None if final_loss is None else round(final_loss, 6),
        "leakage_frobenius_after_p0": leakage,
        "adapter_frobenius_norm": round(adapter_norm, 6),
        "peak_cuda_allocated_mib": peak_alloc_mib,
    }


def _run_cpu_fallback_check(
    pos_vecs: list[list[float]],
    neg_vecs: list[list[float]],
    *,
    rank: int,
) -> dict[str, Any]:
    """CPU fallback: trains nothing. Reports the measured feature margin and a separate 16x16 P0 self-check."""
    d_model = T4_PROXY_D_MODEL
    mean_pos = [sum(v[j] for v in pos_vecs) / len(pos_vecs) for j in range(d_model)]
    mean_neg = [sum(v[j] for v in neg_vecs) / len(neg_vecs) for j in range(d_model)]
    margin_l2 = math.sqrt(sum((mean_pos[j] - mean_neg[j]) ** 2 for j in range(d_model)))
    p0_cpu = verify_p0_nullspace_lora_and_grpo_step(
        d_in=16,
        d_out=16,
        rank=min(rank, 4),
        k_protected=4,
    )
    return {
        "backend": CPU_FALLBACK_BACKEND,
        "cuda_device_name": None,
        "precision_applied": "none (nothing trained)",
        "trained_params": 0,
        "adapter_shapes": None,
        "checkpoint_file": None,
        "checkpoint_sha256": None,
        "initial_loss": None,
        "final_loss": None,
        "leakage_frobenius_after_p0": None,
        "adapter_frobenius_norm": None,
        "peak_cuda_allocated_mib": None,  # no CUDA was used, so none was measured
        "feature_margin_l2": round(margin_l2, 6),
        "p0_selfcheck_16x16": {
            "scope": "synthetic 16x16 projector self-check, not the job's adapter",
            "leakage_frobenius_after_p0": float(p0_cpu["leakage_frobenius_after_p0"]),
            "projected_adapter_frobenius_norm": float(p0_cpu["projected_adapter_frobenius_norm"]),
        },
    }


def job_device_label(job: dict[str, Any]) -> str:
    """`cuda_t4` for a CUDA job on a Tesla T4, `cuda:<name>` for CUDA on another device, else `cpu_fallback`."""
    if not job_used_cuda(job):
        return "cpu_fallback"
    name = str((job.get("metrics") or {}).get("cuda_device_name") or "unknown device")
    return "cuda_t4" if T4_DEVICE_NAME_MARKER in name else f"cuda:{name}"


def job_used_cuda(job: dict[str, Any]) -> bool:
    """True only if the job's own metrics show the torch CUDA backend and a peak CUDA allocation above 0."""
    metrics = job.get("metrics") or {}
    backend = str(metrics.get("backend") or "")
    try:
        peak = float(metrics.get("peak_cuda_allocated_mib") or 0.0)
    except (TypeError, ValueError):
        peak = 0.0
    return backend.startswith(CUDA_BACKEND_PREFIX) and "fallback" not in backend and peak > 0.0


def _not_run(reason: str, *, snap: T4DeviceSnapshot | None) -> T4ExecutionReport:
    """Nothing ran: no lease kept, no receipt written."""
    return T4ExecutionReport(
        status="not_run",
        exit_code=2,
        execution_backend="none",
        subjects_scanned=0,
        device_snapshot=asdict(snap) if snap is not None else {},
        jobs_executed=(),
        receipt_path="",
        receipt_sha256="",
        reason=reason,
    )


def _write_immutable_receipt(receipt_dir: Path, payload: dict[str, Any], *, stamp: str, job_filter: str) -> tuple[Path, str]:
    """Seal `payload` (sha256 over its canonical JSON) and write it to a new file that is never overwritten."""
    canonical_bytes = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(canonical_bytes).hexdigest()
    sealed = {**payload, "receipt_sha256": digest}
    receipt_dir.mkdir(parents=True, exist_ok=True)
    receipt_file = receipt_dir / f"t4_exec_{job_filter}_{stamp}_{digest[:8]}.json"
    _assert_safe_writable_path(receipt_file)
    with open(receipt_file, "x", encoding="utf-8") as handle:
        handle.write(json.dumps(sealed, indent=2, ensure_ascii=False) + "\n")
    return receipt_file, digest


def _relative_to(path_str: str | None, root: Path) -> str | None:
    if not path_str:
        return None
    try:
        return str(Path(path_str).relative_to(root))
    except ValueError:
        return Path(path_str).name


def execute_free_t4_training(
    *,
    paths: AgoraPaths,
    dream_dir: Path | None = None,
    quantum_repo: Path | None = None,
    oncology_repo: Path | None = None,
    crypto_repo: Path | None = None,
    job_filter: GpuJobTarget = "all",
    steps: int = 24,
    require_cuda: bool = True,
    nvidia_smi_runner: Callable[[], str | None] | None = None,
    vram_sample_interval_s: float = 1.0,
) -> T4ExecutionReport:
    """Run the P0 null-space proxy step of each planned job and seal an immutable receipt.

    Order: plan -> nvidia-smi admission -> dataset scan (E5) -> torch CUDA preflight -> lease -> jobs -> receipt.
    With `require_cuda=True` nothing runs unless torch CUDA is usable in this interpreter. Without it the
    jobs fall back to a CPU check that trains nothing, and the run is `not_run`, never `pass`.
    """
    _assert_safe_writable_path(paths.nightly_root)
    specs = build_free_t4_execution_plan(
        paths=paths,
        dream_dir=dream_dir,
        quantum_repo=quantum_repo,
        oncology_repo=oncology_repo,
        crypto_repo=crypto_repo,
        job_filter=job_filter,
    )
    if not specs:
        return _not_run(f"E5 absence refusal: 0 job specs matched filter '{job_filter}'.", snap=None)

    max_req_mib = max(s.required_free_vram_mib for s in specs)
    snap = probe_t4_device(required_free_mib=max_req_mib, nvidia_smi_runner=nvidia_smi_runner)
    if require_cuda and not snap.admission_ok:
        return _not_run(f"Fail-closed GPU admission refusal: {snap.note}", snap=snap)

    # Pre-scan datasets (Elenchus E5: refuse 0 training subjects)
    loaded_by_job: list[tuple[T4TrainingJobSpec, list[dict[str, Any]], list[dict[str, Any]]]] = []
    total_subjects = 0
    for spec in specs:
        sft_rows = _load_nonempty_jsonl(spec.sft_dataset_path)
        rl_rows = _load_nonempty_jsonl(spec.rl_dataset_path)
        total_subjects += len(sft_rows) + len(rl_rows)
        loaded_by_job.append((spec, sft_rows, rl_rows))
    if total_subjects == 0:
        return _not_run("E5 absence refusal: 0 non-empty SFT/RL dataset records found across requested jobs.", snap=snap)

    # CUDA preflight: the label must come from what can run here, not from nvidia-smi
    torch_mod, torch_env = _torch_cuda_probe()
    cuda_ready = snap.admission_ok and torch_mod is not None
    if require_cuda and not cuda_ready:
        return _not_run(
            f"CUDA preflight failed: {torch_env['detail']}. No job ran and no lease was taken; "
            "nvidia-smi admission alone does not make a CUDA run.",
            snap=snap,
        )

    def _read_free_mib() -> int | None:
        cur = probe_t4_device(required_free_mib=T4_MIN_FREE_HEADROOM_MIB, nvidia_smi_runner=nvidia_smi_runner)
        return cur.free_vram_mib if cur.gpu_present else None

    started = _utc_now()
    stamp = started.strftime("%Y%m%dT%H%M%S%fZ")
    job_results: list[dict[str, Any]] = []
    jobs_skipped: list[dict[str, str]] = []
    job_error: dict[str, Any] | None = None
    with contextlib.ExitStack() as stack:
        try:
            lease_meta = stack.enter_context(
                acquire_t4_gpu_lease(owner=f"agora-t4-exec-{job_filter}", lock_path=paths.gpu_lease_file)
            )
        except RuntimeError as exc:  # lease held or refused: nothing ran
            return _not_run(f"GPU lease not acquired: {exc}", snap=snap)
        for spec, sft_rows, rl_rows in loaded_by_job:
            if job_error is not None:
                jobs_skipped.append({"job_id": spec.job_id, "reason": f"not started after an error in {job_error['job_id']}"})
                continue
            if not sft_rows and not rl_rows:
                jobs_skipped.append({"job_id": spec.job_id, "reason": "0 SFT/RL records"})
                continue
            pos_texts, neg_texts, synthetic_negative = _extract_training_pairs(sft_rows, rl_rows)
            if not pos_texts:
                jobs_skipped.append({"job_id": spec.job_id, "reason": "0 positive examples in the rows"})
                continue
            pos_vecs = [_encode_text_feature_vec(t, T4_PROXY_D_MODEL) for t in pos_texts]
            neg_vecs = [_encode_text_feature_vec(t, T4_PROXY_D_MODEL) for t in neg_texts]
            job_start = _utc_now()
            t0 = time.monotonic()
            sampler: _VramSampler | None = None
            try:
                with _VramSampler(_read_free_mib, interval_s=vram_sample_interval_s) as sampler:
                    if cuda_ready:
                        metrics = _run_cuda_proxy_step(
                            torch_mod,
                            spec,
                            pos_vecs,
                            neg_vecs,
                            steps=steps,
                            safe_cuda_fraction=snap.safe_cuda_memory_fraction,
                            run_ckpt_dir=Path(spec.checkpoint_dir) / stamp,
                            sample_vram=sampler.sample,
                        )
                    else:
                        metrics = _run_cpu_fallback_check(pos_vecs, neg_vecs, rank=min(spec.lora_rank, T4_PROXY_MAX_RANK))
            except Exception as exc:  # a crashing job still leaves a receipt; the lease is released by the ExitStack
                job_error = {
                    "job_id": spec.job_id,
                    "error_type": type(exc).__name__,
                    "error_message": str(exc)[:300].replace(str(Path.home()), "~"),
                    "started_utc": job_start.isoformat(timespec="milliseconds"),
                    "wall_seconds": round(time.monotonic() - t0, 3),
                    "vram_samples_during_job": sampler.samples if sampler is not None else [],
                }
                continue
            wall = round(time.monotonic() - t0, 3)
            metrics["checkpoint_file"] = _relative_to(metrics.get("checkpoint_file"), paths.nightly_root)
            metrics["positive_examples"] = len(pos_texts)
            metrics["negative_examples"] = len(neg_texts)
            metrics["synthetic_negative_added"] = synthetic_negative
            post_snap = probe_t4_device(required_free_mib=T4_MIN_FREE_HEADROOM_MIB, nvidia_smi_runner=nvidia_smi_runner)
            assert sampler is not None
            observed = [s["free_vram_mib"] for s in sampler.samples]
            if post_snap.gpu_present:
                observed.append(post_snap.free_vram_mib)
            min_free = min(observed) if observed else None
            job_results.append(
                {
                    "job_id": spec.job_id,
                    "target_family": spec.target_family,
                    "job_kind": T4_JOB_KIND,
                    "model_declared": spec.model_declared,
                    "model_loaded": None,
                    "quantization_declared": spec.quantization_declared,
                    "quantization_applied": "none",
                    "trained_params": int(metrics.get("trained_params") or 0),
                    "declared_plan": {
                        "lora_rank": spec.lora_rank,
                        "lora_alpha": spec.lora_alpha,
                        "rl_objective": spec.rl_objective,
                        "required_free_vram_mib": spec.required_free_vram_mib,
                    },
                    "training_data": [
                        {
                            "role": role,
                            "file": Path(path_str).name if path_str else None,
                            "sha256": _file_sha256(path_str),
                            "records": n_rows,
                        }
                        for role, path_str, n_rows in (
                            ("sft", spec.sft_dataset_path, len(sft_rows)),
                            ("rl", spec.rl_dataset_path, len(rl_rows)),
                        )
                    ],
                    "sft_records": len(sft_rows),
                    "rl_records": len(rl_rows),
                    "started_utc": job_start.isoformat(timespec="milliseconds"),
                    "ended_utc": _utc_now().isoformat(timespec="milliseconds"),
                    "wall_seconds": wall,
                    "lease_owner": lease_meta["owner"],
                    "metrics": metrics,
                    "device_label": job_device_label({"metrics": metrics}),
                    "vram_samples_during_job": sampler.samples,
                    "post_job_free_vram_mib": post_snap.free_vram_mib if post_snap.gpu_present else None,
                    "min_free_vram_mib_observed": min_free,
                    "headroom_4300_mib_preserved": None if min_free is None else (min_free >= T4_MIN_FREE_HEADROOM_MIB),
                    "ratchet_decision": dict(T4_RATCHET_NOT_EVALUATED),
                }
            )
    ended = _utc_now()

    labels = sorted({j["device_label"] for j in job_results})
    all_cuda = bool(job_results) and all(job_used_cuda(j) for j in job_results)
    if not job_results:
        backend_tag = "none"
    elif not all_cuda:
        backend_tag = "cpu_fallback"
    else:
        backend_tag = labels[0] if len(labels) == 1 else "+".join(labels)
    skipped_note = f" Skipped: {'; '.join(s['job_id'] + ' (' + s['reason'] + ')' for s in jobs_skipped)}." if jobs_skipped else ""
    status: Literal["pass", "fail", "not_run", "error"]
    if job_error is not None:
        status, exit_code = "error", 1
        reason = (
            f"Job {job_error['job_id']} raised {job_error['error_type']}; {len(job_results)} job(s) finished before it. "
            "Not a pass."
        )
    elif not job_results:
        status, exit_code = "not_run", 2
        reason = "No job ran: every requested job was skipped."
    elif not all_cuda:
        status, exit_code = "not_run", 2
        no_cuda = ", ".join(j["job_id"] for j in job_results if not job_used_cuda(j))
        reason = (
            f"Not a T4 result: job(s) {no_cuda} ran without CUDA "
            + ("although CUDA was required." if require_cuda else "(CPU fallback allowed; it trains nothing and is never a pass).")
        )
    else:
        p0_ok = all(
            j["metrics"]["leakage_frobenius_after_p0"] is not None and float(j["metrics"]["leakage_frobenius_after_p0"]) < 1e-5
            for j in job_results
        )
        headroom_ok = all(j["headroom_4300_mib_preserved"] is True for j in job_results)
        if not (p0_ok and headroom_ok):
            status, exit_code = "fail", 1
            reason = (
                f"P0 null-space proxy step ran on CUDA ({backend_tag}) but failed its checks (P0 leakage < 1e-5: {p0_ok}; "
                f">= {T4_MIN_FREE_HEADROOM_MIB} MiB free VRAM measured and kept: {headroom_ok})."
            )
        elif jobs_skipped:
            status, exit_code = "fail", 1
            reason = (
                f"Partial run: {len(job_results)} of {len(job_results) + len(jobs_skipped)} requested job(s) ran on CUDA "
                f"({backend_tag}) and passed their checks; a partial run is not a pass."
            )
        else:
            status, exit_code = "pass", 0
            reason = (
                f"P0 null-space proxy step ran on CUDA ({backend_tag}) for {len(job_results)} job(s): P0 leakage < 1e-5 "
                f"and >= {T4_MIN_FREE_HEADROOM_MIB} MiB free VRAM kept. No base model loaded; ratchet not evaluated."
            )
    reason += skipped_note

    receipt_payload = {
        "schema": T4_RECEIPT_SCHEMA,
        "generated_utc": ended.isoformat(timespec="seconds"),
        "job_kind": T4_JOB_KIND,
        "job_description": T4_JOB_DESCRIPTION,
        "job_filter": job_filter,
        "status": status,
        "exit_code": exit_code,
        "reason": reason,
        "execution_backend": backend_tag,
        "require_cuda": bool(require_cuda),
        "started_utc": started.isoformat(timespec="milliseconds"),
        "ended_utc": ended.isoformat(timespec="milliseconds"),
        "wall_seconds": round((ended - started).total_seconds(), 3),
        "environment": torch_env,
        "subjects_scanned": total_subjects,
        "device_snapshot": asdict(snap),
        "gpu_lease": {k: lease_meta.get(k) for k in ("owner", "used_lease_script", "reclaimed_stale_lock")},
        "jobs_executed": job_results,
        "jobs_skipped": jobs_skipped,
        "job_error": job_error,
        "ratchet": dict(T4_RATCHET_NOT_EVALUATED),
    }
    receipt_file, digest = _write_immutable_receipt(
        paths.nightly_root / "receipts" / T4_RECEIPT_SUBDIR, receipt_payload, stamp=stamp, job_filter=job_filter
    )

    return T4ExecutionReport(
        status=status,
        exit_code=exit_code,
        execution_backend=backend_tag,
        subjects_scanned=total_subjects,
        device_snapshot=asdict(snap),
        jobs_executed=tuple(job_results),
        receipt_path=str(receipt_file),
        receipt_sha256=digest,
        reason=reason,
        jobs_skipped=tuple(jobs_skipped),
    )

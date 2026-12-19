"""Turnkey two-phase GCP Tesla T4 execution loop for Oncology NBI.

Written 2026-12-17 by Antigravity / Gemini. Not human-checked.
Feedback read: REV-2026-12-14-07.
Research only; no clinical, diagnostic, prognostic, or therapeutic claim.

Orchestrates the owner-approved 2026-12-17 sequence declared in
`workflows/oncology_t4_gpu_demand_manifest.yaml`:
  - Phase 0 (prerequisite): `JEPA-BioLM` B2 T4 queue (`>= 11,800 MiB` free at
    start, `>= 4,300 MiB` headroom floor preserved, NF4 + FP16 AMP, no BF16),
    paired with CPU-only (`0 MiB` VRAM) `JEPA-LeanLM` 41-task `test_ext` bench
    and the Oncology NBI `--audit --with-all` check.
  - Phase 1 (Option A, `$0` incremental, gated on Phase 0 `pass`):
    `T4-Exp 1` & `T4-Exp 2` in pure `numpy` CPU (`0 MiB` VRAM), then
    `CellGemma` 16-bit (`google/cellgemma-e4b`) `latent_probe` under exclusive
    `gpu_lease.py`, `cellgemma.lock` (`Theorem 5.2`), `batch_size = 1`, and
    explicit owner waiver lowering the T4 free-VRAM floor from `4,300` to
    `1,000 MiB` (honestly tagged `floor_4300_mib_compliant = False`).
  - Phase 2 (Option B, deferred separate run): `>= 24 GiB` Spot GPU (e.g., L4),
    kept `deferred_owner_gated` unless explicitly approved, at least one of the
    four escalation triggers fires, and a `>= 24 GiB` GPU is attached.
"""

from __future__ import annotations

import contextlib
from dataclasses import asdict, dataclass, field
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
from typing import Any, Callable, Iterator, Literal, Sequence

import yaml

from agora_control.config import AgoraPaths, is_protected_path
from agora_control.integrations.oncology_nbi_contract import (
    BIOLM_B2_TASKS_SHA256,
    LEANLM_ONCOLOGY_168_SHA256,
    evaluate_nbi_edge,
    verify_leanlm_tasks_jsonl,
)
from agora_control.loops.t4_gpu_execution import (
    T4_MIN_FREE_HEADROOM_MIB,
    T4_NOMINAL_TOTAL_MIB,
    T4DeviceSnapshot,
    probe_t4_device,
)

CampaignMode = Literal["check", "plan", "execute"]
CampaignPhase = Literal["all", "phase0", "phase0_gpu", "phase0_cpu", "phase1", "phase2"]

SCHEMA_VERSION = "agora.oncology_t4_campaign.v1"
DEFAULT_ONCOLOGY_T4_WORK_DIR = Path("/mnt/disks/disk-socrateai-local-1/agora_control/oncology_t4_campaign")
DEFAULT_MANIFEST_REL = Path("workflows/oncology_t4_gpu_demand_manifest.yaml")
DEFAULT_LEASE_SCRIPT = Path("/mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py")

BIOLM_B2_MIN_START_FREE_MIB = 11800
CELLGEMMA_MIN_START_FREE_MIB = 14360
CELLGEMMA_WAIVER_FLOOR_MIB = 1000
CELLGEMMA_PEAK_MIB = 12387
CELLGEMMA_EMPIRICAL_MIN_FREE_MIB = 2973
SPOT_24GIB_TOTAL_MIB = 24576
SPOT_24GIB_MIN_START_FREE_MIB = 20000
CELLGEMMA_V2_PROBE_SHA256 = "f04c8de2d042b9fbfe0f41bbb73d9cd6bb156329685843134c76906c5eab250b"

REQUIRED_MANIFEST_DIGESTS: dict[str, str] = {
    "biolm_b2_tasks_sha256": BIOLM_B2_TASKS_SHA256,
    "leanlm_oncology_168_sha256": LEANLM_ONCOLOGY_168_SHA256,
    "cellgemma_v2_probe_sha256": CELLGEMMA_V2_PROBE_SHA256,
}

CommandRunner = Callable[[list[str], Path, dict[str, str], int], subprocess.CompletedProcess[str]]
NvidiaSmiRunner = Callable[[], str | None]


def queue_failed_jobs(argv: Sequence[str], cwd: Path) -> list[str]:
    """Names of jobs a `run_t4_benchmark_queue.py` run recorded as not ok.

    The queue runner exits 0 even when its jobs fail (the 2026-12-18 night: training and rescoring exited 1, the step still
    read "pass"), so the step must also read the queue log. A missing or unreadable log gives no evidence either way.
    """
    args = list(argv)
    if not any(a.endswith("run_t4_benchmark_queue.py") for a in args) or "--log" not in args:
        return []
    log = Path(args[args.index("--log") + 1])
    log = log if log.is_absolute() else cwd / log
    try:
        jobs = json.loads(log.read_text(encoding="utf-8")).get("jobs", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [str(j.get("name", "?")) for j in jobs if str(j.get("status")) != "ok"]


@dataclass(frozen=True)
class CampaignStep:
    """One executable (or gated) step in the Oncology 2-phase T4 campaign."""

    step_id: str
    phase: str
    title: str
    argv: tuple[str, ...]
    cwd: str
    env_overrides: dict[str, str]
    requires_gpu: bool
    t4_eligible: bool
    min_start_free_mib: int
    min_headroom_mib: int
    floor_4300_mib_compliant: bool
    waiver_required: bool
    sets_cellgemma_lock: bool
    bf16_enabled: bool
    lease_ttl_s: int
    timeout_s: int
    depends_on: tuple[str, ...]
    required_paths: tuple[str, ...]
    output_path: str
    goal_ids: tuple[str, ...]
    note: str = ""


@dataclass(frozen=True)
class CampaignReport:
    """Fail-closed execution report and SHA-256-sealed receipt."""

    schema_version: str
    mode: CampaignMode
    phase: CampaignPhase
    status: Literal["pass", "fail", "not_run", "deferred"]
    exit_code: int
    research_only: bool
    human_checked: bool
    bf16_enabled: bool
    is_cpu_fallback: bool
    subjects_scanned: int
    generated_utc: str
    device_snapshot: dict[str, Any]
    preflight: dict[str, Any]
    steps: tuple[dict[str, Any], ...]
    passed_step_ids: tuple[str, ...]
    escalation: dict[str, Any]
    receipt_path: str
    receipt_sha256: str = field(default="")
    satisfied_external_step_ids: tuple[str, ...] = field(default=())


EXTERNAL_COMPLETED_STATUSES = frozenset({"completed_not_met_external", "completed_met_external"})


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _default_command_runner(
    argv: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout_s: int,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout_s, check=False)


def assert_safe_writable(target: str | Path) -> None:
    """Raise ValueError if `target` falls inside any Elenchus Rule R-82 protected prefix."""
    blocked, reason = is_protected_path(target)
    if blocked:
        raise ValueError(reason)


def load_demand_manifest(manifest_path: Path) -> dict[str, Any]:
    """Load and mechanically verify `workflows/oncology_t4_gpu_demand_manifest.yaml`."""
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Demand manifest not found: {manifest_path}")
    data = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != "agora.resource_demand.v1":
        raise ValueError(f"Invalid demand manifest schema in {manifest_path}")
    env = data.get("hardware_envelope", {})
    if env.get("t4_total_vram_mib") != T4_NOMINAL_TOTAL_MIB:
        raise ValueError("Manifest t4_total_vram_mib mismatch")
    if env.get("t4_min_free_headroom_mib") != T4_MIN_FREE_HEADROOM_MIB:
        raise ValueError("Manifest t4_min_free_headroom_mib mismatch")
    if env.get("bf16_allowed") is not False:
        raise ValueError("Manifest must forbid BF16 on Tesla T4 SM 7.5")
    digests = data.get("pinned_digests", {})
    for key, expected in REQUIRED_MANIFEST_DIGESTS.items():
        if digests.get(key) != expected:
            raise ValueError(f"Manifest digest mismatch for {key}: got {digests.get(key)!r}")
    return data


def _resolve_lease_script(lease_script: Path | None) -> Path | None:
    if lease_script is not None:
        return lease_script
    env_val = os.environ.get("AGORA_GPU_LEASE_SCRIPT")
    if env_val is None:
        return DEFAULT_LEASE_SCRIPT
    stripped = env_val.strip()
    return Path(stripped) if stripped else None


@contextlib.contextmanager
def acquire_campaign_lease(
    *,
    owner: str,
    lock_path: Path,
    ttl_s: int,
    sets_cellgemma_lock: bool = False,
    lease_script: Path | None = None,
    runner: CommandRunner | None = None,
) -> Iterator[dict[str, Any]]:
    """Acquire exclusive T4 lease with configurable TTL, sidecar PID lock, and optional `cellgemma.lock`."""
    if ttl_s <= 0:
        raise ValueError("lease ttl_s must be positive")
    assert_safe_writable(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    exec_fn = runner or _default_command_runner
    resolved_script = _resolve_lease_script(lease_script)
    used_script = False

    if resolved_script is not None and resolved_script.is_file():
        proc = exec_fn(
            [
                "python3",
                str(resolved_script),
                "acquire",
                "--holder",
                owner,
                "--purpose",
                f"agora-oncology-t4:{owner}",
                "--ttl",
                str(ttl_s),
                "--pid",
                str(os.getpid()),
            ],
            lock_path.parent,
            dict(os.environ),
            15,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"gpu_lease.py refused lease for '{owner}': {detail}")
        used_script = True

    pid_lock = lock_path.parent / f"{lock_path.stem}.agora_onco_pid.lock" if used_script else lock_path
    cg_lock = lock_path.parent / "cellgemma.lock"
    created_paths: list[Path] = []
    try:
        fd = os.open(str(pid_lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        created_paths.append(pid_lock)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"owner={owner}\npid={os.getpid()}\nttl_s={ttl_s}\n")
        if sets_cellgemma_lock:
            cg_fd = os.open(str(cg_lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            created_paths.append(cg_lock)
            with os.fdopen(cg_fd, "w", encoding="utf-8") as handle:
                handle.write(f"owner={owner}\npid={os.getpid()}\nwaiver_floor_mib={CELLGEMMA_WAIVER_FLOOR_MIB}\n")
    except FileExistsError as exc:
        for created in reversed(created_paths):
            created.unlink(missing_ok=True)
        if used_script and resolved_script is not None:
            exec_fn(["python3", str(resolved_script), "release", "--holder", owner], lock_path.parent, dict(os.environ), 10)
        raise RuntimeError(f"GPU lockfile already held: {exc.filename}") from exc

    meta = {
        "owner": owner,
        "pid": os.getpid(),
        "ttl_s": ttl_s,
        "acquired_utc": _utc_now(),
        "used_lease_script": used_script,
        "pid_lock_path": str(pid_lock),
        "cellgemma_lock_path": str(cg_lock) if sets_cellgemma_lock else "",
    }
    try:
        yield meta
    finally:
        for created in reversed(created_paths):
            created.unlink(missing_ok=True)
        if used_script and resolved_script is not None:
            exec_fn(["python3", str(resolved_script), "release", "--holder", owner], lock_path.parent, dict(os.environ), 10)


def evaluate_phase2_escalation(
    *,
    phase1_min_free_mib: int | None,
    phase1_oom: bool,
    phase1_timeout: bool,
    latent_rho_beats_text: bool,
    requires_gt8b_or_finetune: bool,
    prior_triggers: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Evaluate the four pre-registered triggers for unlocking deferred Phase 2 (Option B, >= 24 GiB Spot)."""
    triggers: list[str] = list(dict.fromkeys(prior_triggers))
    if phase1_oom or (phase1_min_free_mib is not None and phase1_min_free_mib < CELLGEMMA_WAIVER_FLOOR_MIB):
        triggers.append("phase1_oom_or_free_vram_below_1000_mib")
    if phase1_timeout:
        triggers.append("phase1_wall_time_exceeds_t4_lease_window")
    if latent_rho_beats_text:
        triggers.append("phase1_signal_beats_rival_requiring_batch_or_all_layers")
    if requires_gt8b_or_finetune:
        triggers.append("model_above_8b_nbi3_or_fp16_finetuning_requested")
    dedup = list(dict.fromkeys(triggers))
    return {
        "should_escalate": len(dedup) > 0,
        "triggers_fired": dedup,
        "target_spot_gpu_mib": SPOT_24GIB_TOTAL_MIB,
        "expected_free_vram_mib": SPOT_24GIB_TOTAL_MIB - CELLGEMMA_PEAK_MIB,
    }


def _phase_selected(step_phase: str, requested: CampaignPhase) -> bool:
    if requested == "all":
        return True
    if requested == "phase0":
        return step_phase in {"phase0_gpu", "phase0_cpu"}
    return step_phase == requested


def build_campaign_plan(
    *,
    phase: CampaignPhase,
    work_dir: Path,
    hivemind_repo: Path,
    oncology_repo: Path,
    biolm_hours: float = 4.0,
    leanlm_hours: float = 2.0,
    python_bin: str = "python3",
    ml_python_bin: str = "python3",
    confirm_k562_npz: Path | None = None,
    cellgemma_dir: Path | None = None,
    ipsc_bulk: Path | None = None,
    ipsc_controls: Path | None = None,
    expect_bulk_sha: str = "",
    expect_controls_sha: str = "",
) -> list[CampaignStep]:
    """Construct the ordered, phase-filtered list of campaign steps."""
    wd = work_dir.expanduser().resolve()
    hm = hivemind_repo.expanduser().resolve()
    onco = oncology_repo.expanduser().resolve()
    assert_safe_writable(wd)

    latent_dir = wd / "cellgemma_latent"
    latent_env: dict[str, str] = {
        "AGORA_T4_WAIVER_FLOOR_MIB": str(CELLGEMMA_WAIVER_FLOOR_MIB),
        "AGORA_BF16_DISABLED": "1",
    }
    latent_req: list[str] = [str(onco / "sim" / "cellgemma_latent_probe.py")]
    if cellgemma_dir is not None:
        latent_env["CELLGEMMA_DIR"] = str(cellgemma_dir.expanduser().resolve())
        latent_req.append(latent_env["CELLGEMMA_DIR"])
    if ipsc_bulk is not None:
        latent_env["IPSC_BULK"] = str(ipsc_bulk.expanduser().resolve())
        latent_req.append(latent_env["IPSC_BULK"])
    if ipsc_controls is not None:
        latent_env["IPSC_CONTROLS"] = str(ipsc_controls.expanduser().resolve())
        latent_req.append(latent_env["IPSC_CONTROLS"])

    latent_embed_argv = [
        ml_python_bin,
        "-I",
        "-B",
        "sim/cellgemma_latent_probe.py",
        "--embed",
        "--out-dir",
        str(latent_dir),
    ]
    latent_analyse_argv = [
        python_bin,
        "-I",
        "-B",
        "sim/cellgemma_latent_probe.py",
        "--analyse",
        "--out-dir",
        str(latent_dir),
    ]
    if expect_bulk_sha:
        latent_embed_argv.extend(["--expect-bulk-sha", expect_bulk_sha])
        latent_analyse_argv.extend(["--expect-bulk-sha", expect_bulk_sha])
    if expect_controls_sha:
        latent_embed_argv.extend(["--expect-controls-sha", expect_controls_sha])
        latent_analyse_argv.extend(["--expect-controls-sha", expect_controls_sha])

    exp12_npz = str(confirm_k562_npz.expanduser().resolve()) if confirm_k562_npz is not None else str(wd / "confirm_k562_v1.npz")
    all_steps = [
        CampaignStep(
            step_id="phase0_biolm_b2_t4",
            phase="phase0_gpu",
            title="Phase 0 GPU: JEPA-BioLM Amendment B2 36-task T4 queue",
            argv=(
                ml_python_bin,
                "scripts/run_t4_benchmark_queue.py",
                "--queue",
                "artifacts/experiments/T4_biolm_b2_oncology_queue.json",
                "--log",
                "artifacts/experiments/T4_biolm_b2_oncology_queue_log.json",
                "--hours",
                f"{biolm_hours:.2f}",
            ),
            cwd=str(hm),
            env_overrides={"AGORA_BF16_DISABLED": "1"},
            requires_gpu=True,
            t4_eligible=True,
            min_start_free_mib=BIOLM_B2_MIN_START_FREE_MIB,
            min_headroom_mib=T4_MIN_FREE_HEADROOM_MIB,
            floor_4300_mib_compliant=True,
            waiver_required=False,
            sets_cellgemma_lock=False,
            bf16_enabled=False,
            lease_ttl_s=max(3600, int(biolm_hours * 3600) + 600),
            timeout_s=max(3600, int(biolm_hours * 3600) + 300),
            depends_on=(),
            required_paths=(
                str(hm / "scripts" / "run_t4_benchmark_queue.py"),
                str(hm / "artifacts" / "experiments" / "T4_biolm_b2_oncology_queue.json"),
            ),
            output_path=str(hm / "artifacts" / "experiments" / "E_JEPAX_BQ_B2_ONCOLOGY_RESCORE_2026-12-17.json"),
            goal_ids=("G0", "G1", "G4", "G5"),
            note="Code model (Plane C); must finish before Phase 1 CellGemma runs.",
        ),
        CampaignStep(
            step_id="phase0_leanlm_bench_cpu",
            phase="phase0_cpu",
            title="Phase 0 CPU: JEPA-LeanLM 41-task test_ext benchmark (0 MiB VRAM)",
            argv=(
                python_bin,
                "scripts/run_t4_benchmark_queue.py",
                "--queue",
                "artifacts/experiments/CPU_jepa_leanlm_oncology_bench_queue.json",
                "--log",
                "artifacts/experiments/CPU_jepa_leanlm_oncology_bench_queue_log.json",
                "--hours",
                f"{leanlm_hours:.2f}",
            ),
            cwd=str(hm),
            env_overrides={"CUDA_VISIBLE_DEVICES": ""},
            requires_gpu=False,
            t4_eligible=True,
            min_start_free_mib=0,
            min_headroom_mib=0,
            floor_4300_mib_compliant=True,
            waiver_required=False,
            sets_cellgemma_lock=False,
            bf16_enabled=False,
            lease_ttl_s=0,
            timeout_s=max(1800, int(leanlm_hours * 3600) + 300),
            depends_on=(),
            required_paths=(
                str(hm / "scripts" / "run_t4_benchmark_queue.py"),
                str(hm / "artifacts" / "experiments" / "CPU_jepa_leanlm_oncology_bench_queue.json"),
                str(hm / "artifacts" / "experiments" / "oncology_leanlm_bench_tasks_168.jsonl"),
            ),
            output_path=str(hm / "artifacts" / "experiments" / "CPU_jepa_leanlm_oncology_bench_queue_log.json"),
            goal_ids=("G0", "G2", "G4"),
            note="Requires Ollama CPU :11434 + Lake/Mathlib on Disk 2; emits INCONCLUSIVE if absent.",
        ),
        CampaignStep(
            step_id="phase0_nbi_audit_cpu",
            phase="phase0_cpu",
            title="Phase 0 CPU: Oncology NBI architecture & 16-control audit",
            argv=(
                python_bin,
                "-I",
                "-B",
                "sim/nbi_architecture.py",
                "--audit",
                "--with-all",
                "--out-json",
                str(wd / "oncology_nbi_audit.json"),
            ),
            cwd=str(onco),
            env_overrides={"CUDA_VISIBLE_DEVICES": ""},
            requires_gpu=False,
            t4_eligible=True,
            min_start_free_mib=0,
            min_headroom_mib=0,
            floor_4300_mib_compliant=True,
            waiver_required=False,
            sets_cellgemma_lock=False,
            bf16_enabled=False,
            lease_ttl_s=0,
            timeout_s=300,
            depends_on=(),
            required_paths=(str(onco / "sim" / "nbi_architecture.py"),),
            output_path=str(wd / "oncology_nbi_audit.json"),
            goal_ids=("G0", "G2"),
            note="Verifies NBI bench registry slots/SHA-256 digests, Lean gate logs, and 16 fast controls.",
        ),
        CampaignStep(
            step_id="phase1_cellgemma_exp12_cpu",
            phase="phase1",
            title="Phase 1 CPU: CellGemma v2 T4-Exp 1 (blend) & T4-Exp 2 (gating) on K562 npz",
            argv=(
                ml_python_bin,
                "-B",
                "orgacell/t4_handoff/cellgemma_v2_t4_blend_gating_probe.py",
                "--npz",
                exp12_npz,
                "--out",
                str(wd / "cellgemma_exp12_k562.json"),
            ),
            cwd=str(onco),
            env_overrides={"CUDA_VISIBLE_DEVICES": ""},
            requires_gpu=False,
            t4_eligible=True,
            min_start_free_mib=0,
            min_headroom_mib=0,
            floor_4300_mib_compliant=True,
            waiver_required=False,
            sets_cellgemma_lock=False,
            bf16_enabled=False,
            lease_ttl_s=0,
            timeout_s=300,
            depends_on=("phase0_biolm_b2_t4",),
            required_paths=(
                str(onco / "orgacell" / "t4_handoff" / "cellgemma_v2_t4_blend_gating_probe.py"),
                exp12_npz,
            ),
            output_path=str(wd / "cellgemma_exp12_k562.json"),
            goal_ids=("G0", "G4"),
            note="Pure numpy CPU (0 MiB VRAM); requires confirm_k562_v1.npz on Disk 2.",
        ),
        CampaignStep(
            step_id="phase1_cellgemma_latent_probe_t4",
            phase="phase1",
            title="Phase 1 Option A GPU: CellGemma 16-bit 1-pass latent embed (1,000 MiB waiver)",
            argv=tuple(latent_embed_argv),
            cwd=str(onco),
            env_overrides=latent_env,
            requires_gpu=True,
            t4_eligible=True,
            min_start_free_mib=CELLGEMMA_MIN_START_FREE_MIB,
            min_headroom_mib=CELLGEMMA_WAIVER_FLOOR_MIB,
            floor_4300_mib_compliant=False,
            waiver_required=True,
            sets_cellgemma_lock=True,
            bf16_enabled=False,
            lease_ttl_s=2400,
            timeout_s=1800,
            depends_on=("phase0_biolm_b2_t4",),
            required_paths=tuple(latent_req),
            output_path=str(latent_dir / "latent_embeddings.npz"),
            goal_ids=("G0", "G4"),
            note="Empirical T4 min free = 2,973 MiB across 3 runs (15 min / 392 genes); requires --approve-phase1-waiver.",
        ),
        CampaignStep(
            step_id="phase1_cellgemma_latent_analyse_cpu",
            phase="phase1",
            title="Phase 1 CPU: CellGemma latent probe Spearman analysis vs 0.094 text rival",
            argv=tuple(latent_analyse_argv),
            cwd=str(onco),
            env_overrides={"CUDA_VISIBLE_DEVICES": "", **{k: v for k, v in latent_env.items() if k.startswith(("IPSC_", "CELLGEMMA_"))}},
            requires_gpu=False,
            t4_eligible=True,
            min_start_free_mib=0,
            min_headroom_mib=0,
            floor_4300_mib_compliant=True,
            waiver_required=False,
            sets_cellgemma_lock=False,
            bf16_enabled=False,
            lease_ttl_s=0,
            timeout_s=600,
            depends_on=("phase1_cellgemma_latent_probe_t4",),
            required_paths=(str(latent_dir / "latent_embeddings.npz"),),
            output_path=str(latent_dir / "latent_probe_result.json"),
            goal_ids=("G0", "G4"),
            note="Compares against hashed char 3-gram text baseline (rho = 0.094) and random null.",
        ),
        CampaignStep(
            step_id="phase2_cellgemma_option_b_spot",
            phase="phase2",
            title="Phase 2 Option B (deferred): CellGemma on >= 24 GiB Spot GPU (e.g., L4)",
            argv=tuple(latent_embed_argv),
            cwd=str(onco),
            env_overrides={"AGORA_BF16_DISABLED": "1", "AGORA_OPTION_B_SPOT": "1"},
            requires_gpu=True,
            t4_eligible=False,
            min_start_free_mib=SPOT_24GIB_MIN_START_FREE_MIB,
            min_headroom_mib=T4_MIN_FREE_HEADROOM_MIB,
            floor_4300_mib_compliant=False,
            waiver_required=False,
            sets_cellgemma_lock=True,
            bf16_enabled=False,
            lease_ttl_s=7200,
            timeout_s=7200,
            depends_on=("phase0_biolm_b2_t4", "phase1_cellgemma_latent_probe_t4"),
            required_paths=(str(onco / "sim" / "cellgemma_latent_probe.py"),),
            output_path=str(wd / "cellgemma_phase2" / "latent_embeddings.npz"),
            goal_ids=("G0", "G4"),
            note="Deferred separate run; requires --approve-phase2-spot, >= 1 escalation trigger, d1_cost_estimate.py, and >= 24 GiB GPU.",
        ),
    ]
    return [step for step in all_steps if _phase_selected(step.phase, phase)]


def load_external_biolm_b2_receipt(
    training_receipt: Path,
    rescore_receipt: Path | None = None,
) -> dict[str, Any]:
    """Validate an external HiveMind JEPA-BioLM B2 receipt without fabricating a `pass`."""
    tpath = training_receipt.expanduser().resolve()
    if not tpath.is_file():
        raise FileNotFoundError(f"External BioLM B2 training receipt not found: {tpath}")
    tbytes = tpath.read_bytes()
    tdata = json.loads(tbytes.decode("utf-8"))
    if tdata.get("tasks_sha256") != BIOLM_B2_TASKS_SHA256:
        raise ValueError(
            f"External BioLM B2 tasks_sha256 mismatch: expected {BIOLM_B2_TASKS_SHA256}, "
            f"got {tdata.get('tasks_sha256')!r}"
        )
    n_val = int(tdata.get("n_validation", 0))
    n_ext = int(tdata.get("n_test_ext", 0))
    if n_val < 12 or n_ext < 8:
        raise ValueError(
            f"External BioLM B2 split below amendment floor: n_validation={n_val} (<12) or n_test_ext={n_ext} (<8)"
        )
    if "selected_iteration" not in tdata or not isinstance(tdata.get("history"), list) or not tdata["history"]:
        raise ValueError("External BioLM B2 training receipt missing selected_iteration or non-empty history")
    selected_iter = int(tdata["selected_iteration"])

    rescore_info: dict[str, Any] | None = None
    if rescore_receipt is not None:
        rpath = rescore_receipt.expanduser().resolve()
        if not rpath.is_file():
            raise FileNotFoundError(f"External BioLM B2 rescore receipt not found: {rpath}")
        rbytes = rpath.read_bytes()
        rdata = json.loads(rbytes.decode("utf-8"))
        if rdata.get("schema") != "hivemind.jepa_x.rescore.v1" or rdata.get("domain") != "bio":
            raise ValueError(
                f"Unexpected external BioLM B2 rescore schema/domain: {rdata.get('schema')!r}/{rdata.get('domain')!r}"
            )
        verdict = str(rdata.get("verdict", ""))
        if verdict not in {"MET", "NOT_MET"}:
            raise ValueError(f"Unsupported external BioLM B2 rescore verdict: {verdict!r}")
        rescore_info = {
            "path": str(rpath),
            "sha256": _sha256_bytes(rbytes),
            "verdict": verdict,
            "composite_published_mean": rdata.get("composite_published_mean"),
            "composite_published_range": rdata.get("composite_published_range"),
            "rankme": rdata.get("rankme"),
            "target_mean_ge": rdata.get("target_mean_ge"),
        }
    elif selected_iter == 0:
        verdict = "NOT_MET"
    else:
        raise ValueError(
            "External BioLM B2 training selected iteration > 0; pass --external-biolm-b2-rescore to verify verdict"
        )

    gate_met = verdict == "MET" and selected_iter > 0
    return {
        "step_id": "phase0_biolm_b2_t4",
        "source": "external_hivemind_receipt",
        "training_receipt_path": str(tpath),
        "training_receipt_sha256": _sha256_bytes(tbytes),
        "tasks_sha256": BIOLM_B2_TASKS_SHA256,
        "n_validation": n_val,
        "n_test_ext": n_ext,
        "selected_iteration": selected_iter,
        "gpu_seconds": tdata.get("gpu_seconds"),
        "stop_reason": tdata.get("stop_reason", ""),
        "external_verdict": verdict,
        "gate_met": gate_met,
        "promoted": gate_met,
        "status": "completed_met_external" if gate_met else "completed_not_met_external",
        "rescore": rescore_info,
    }


def _load_prior_passed_steps(prior_receipt: Path | None) -> tuple[set[str], set[str], tuple[str, ...]]:
    if prior_receipt is None:
        return set(), set(), ()
    if not prior_receipt.is_file():
        raise FileNotFoundError(f"Prior receipt not found: {prior_receipt}")
    data = json.loads(prior_receipt.read_text(encoding="utf-8"))
    passed = {str(sid) for sid in data.get("passed_step_ids", [])}
    passed.update(str(s["step_id"]) for s in data.get("steps", []) if s.get("status") == "pass")
    satisfied_ext = {str(sid) for sid in data.get("satisfied_external_step_ids", [])}
    satisfied_ext.update(
        str(s["step_id"]) for s in data.get("steps", []) if s.get("status") in EXTERNAL_COMPLETED_STATUSES
    )
    triggers = tuple(str(t) for t in data.get("escalation", {}).get("triggers_fired", []))
    return passed, satisfied_ext, triggers


def _seal_and_write_receipt(report: CampaignReport, primary_path: Path, extra_path: Path | None) -> CampaignReport:
    assert_safe_writable(primary_path)
    body = asdict(report)
    body.pop("receipt_sha256", None)
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, indent=2).encode("utf-8")
    digest = _sha256_bytes(canonical)
    sealed = CampaignReport(
        **{
            **body,
            "steps": report.steps,
            "passed_step_ids": report.passed_step_ids,
            "satisfied_external_step_ids": report.satisfied_external_step_ids,
            "receipt_sha256": digest,
        }
    )
    serialized = json.dumps(asdict(sealed), ensure_ascii=False, indent=2) + "\n"
    primary_path.parent.mkdir(parents=True, exist_ok=True)
    primary_path.write_text(serialized, encoding="utf-8")
    if extra_path is not None and extra_path.resolve() != primary_path.resolve():
        assert_safe_writable(extra_path)
        extra_path.parent.mkdir(parents=True, exist_ok=True)
        extra_path.write_text(serialized, encoding="utf-8")
    return sealed


def _run_preflight(manifest_path: Path, hivemind_repo: Path, oncology_repo: Path) -> dict[str, Any]:
    manifest = load_demand_manifest(manifest_path)
    f1 = evaluate_nbi_edge("jepa_biolm", "cellgemma", "bio_prediction", oracle_verified=True)
    f5 = evaluate_nbi_edge("orgagemma", "clinical_output", "prognosis", guard_verified=True)
    f7 = evaluate_nbi_edge("hivemind_t4", "aureliadb", "receipt", oracle_verified=True, is_cpu_fallback=True)
    firewall_ok = (not f1.allowed) and (not f5.allowed) and (not f7.allowed)

    tasks_jsonl = hivemind_repo / "artifacts" / "experiments" / "oncology_leanlm_bench_tasks_168.jsonl"
    tasks_check: dict[str, Any] = {"present": False, "ok": False}
    if tasks_jsonl.is_file():
        tasks_check = {"present": True, **verify_leanlm_tasks_jsonl(tasks_jsonl)}

    return {
        "manifest_path": str(manifest_path),
        "manifest_ok": True,
        "manifest_workloads": len(manifest.get("workloads", [])),
        "firewall_sanity_ok": firewall_ok,
        "hivemind_repo_present": hivemind_repo.is_dir(),
        "oncology_repo_present": oncology_repo.is_dir(),
        "leanlm_tasks_check": tasks_check,
    }


def _snapshot_dict(snap: T4DeviceSnapshot) -> dict[str, Any]:
    return asdict(snap)


def run_oncology_t4_campaign(
    *,
    mode: CampaignMode = "check",
    phase: CampaignPhase = "all",
    repo_root: Path | None = None,
    work_dir: Path | None = None,
    hivemind_repo: Path | None = None,
    oncology_repo: Path | None = None,
    prior_receipt: Path | None = None,
    external_biolm_b2_receipt: Path | None = None,
    external_biolm_b2_rescore: Path | None = None,
    receipt_out: Path | None = None,
    manifest_path: Path | None = None,
    lock_path: Path | None = None,
    lease_script: Path | None = None,
    require_cuda: bool = True,
    allow_cpu_dry_run: bool = False,
    approve_phase1_waiver: bool = False,
    approve_phase2_spot: bool = False,
    requires_gt8b_or_finetune: bool = False,
    biolm_hours: float = 4.0,
    leanlm_hours: float = 2.0,
    python_bin: str = "python3",
    ml_python_bin: str = "python3",
    confirm_k562_npz: Path | None = None,
    cellgemma_dir: Path | None = None,
    ipsc_bulk: Path | None = None,
    ipsc_controls: Path | None = None,
    expect_bulk_sha: str = "",
    expect_controls_sha: str = "",
    nvidia_smi_runner: NvidiaSmiRunner | None = None,
    command_runner: CommandRunner | None = None,
) -> CampaignReport:
    """Run check, plan, or fail-closed execute for the Oncology NBI 2-phase T4 campaign."""
    root = (repo_root or Path(__file__).resolve().parents[3]).expanduser().resolve()
    paths = AgoraPaths.resolve()
    wd = (work_dir or DEFAULT_ONCOLOGY_T4_WORK_DIR).expanduser().resolve()
    hm = (hivemind_repo or root.parent / "HiveMind").expanduser().resolve()
    onco = (oncology_repo or root.parent / "SocrateAI-Scientific-Oncology-Epigenetics").expanduser().resolve()
    mpath = (manifest_path or root / DEFAULT_MANIFEST_REL).expanduser().resolve()
    lpath = (lock_path or paths.gpu_lease_file).expanduser().resolve()

    if external_biolm_b2_rescore is not None and external_biolm_b2_receipt is None:
        raise ValueError("--external-biolm-b2-rescore requires --external-biolm-b2-receipt")
    external_b2_info: dict[str, Any] | None = None
    if external_biolm_b2_receipt is not None:
        external_b2_info = load_external_biolm_b2_receipt(external_biolm_b2_receipt, external_biolm_b2_rescore)

    assert_safe_writable(wd)
    preflight = _run_preflight(mpath, hm, onco)
    if not preflight["firewall_sanity_ok"]:
        raise RuntimeError("NBI firewall sanity check failed (F1/F5/F7)")
    if external_b2_info is not None:
        preflight["external_biolm_b2"] = external_b2_info

    steps = build_campaign_plan(
        phase=phase,
        work_dir=wd,
        hivemind_repo=hm,
        oncology_repo=onco,
        biolm_hours=biolm_hours,
        leanlm_hours=leanlm_hours,
        python_bin=python_bin,
        ml_python_bin=ml_python_bin,
        confirm_k562_npz=confirm_k562_npz,
        cellgemma_dir=cellgemma_dir,
        ipsc_bulk=ipsc_bulk,
        ipsc_controls=ipsc_controls,
        expect_bulk_sha=expect_bulk_sha,
        expect_controls_sha=expect_controls_sha,
    )
    for step in steps:
        assert_safe_writable(step.output_path)

    active_gpu_steps = [
        s
        for s in steps
        if s.requires_gpu and s.phase != "phase2" and not (s.step_id == "phase0_biolm_b2_t4" and external_b2_info is not None)
    ]
    needs_gpu = bool(active_gpu_steps)
    req_free_mib = max((s.min_start_free_mib for s in active_gpu_steps), default=0)
    req_headroom_mib = min((s.min_headroom_mib for s in active_gpu_steps), default=T4_MIN_FREE_HEADROOM_MIB)
    snap = probe_t4_device(
        required_free_mib=req_free_mib,
        min_headroom_mib=req_headroom_mib,
        nvidia_smi_runner=nvidia_smi_runner,
    )
    escalation = evaluate_phase2_escalation(
        phase1_min_free_mib=None,
        phase1_oom=False,
        phase1_timeout=False,
        latent_rho_beats_text=False,
        requires_gt8b_or_finetune=requires_gt8b_or_finetune,
    )
    ext_seed = ("phase0_biolm_b2_t4",) if external_b2_info is not None else ()

    if mode == "plan":
        plan_path = wd / "oncology_t4_campaign_plan.json"
        rep = CampaignReport(
            schema_version=SCHEMA_VERSION,
            mode=mode,
            phase=phase,
            status="pass",
            exit_code=0,
            research_only=True,
            human_checked=False,
            bf16_enabled=False,
            is_cpu_fallback=False,
            subjects_scanned=len(steps),
            generated_utc=_utc_now(),
            device_snapshot=_snapshot_dict(snap),
            preflight=preflight,
            steps=tuple(asdict(s) for s in steps),
            passed_step_ids=(),
            escalation=escalation,
            receipt_path=str(plan_path),
            satisfied_external_step_ids=ext_seed,
        )
        return _seal_and_write_receipt(rep, plan_path, receipt_out)

    receipt_path = wd / "oncology_t4_campaign_receipt.json"
    if mode == "check":
        check_path = wd / "oncology_t4_campaign_check.json"
        ready = (
            (not needs_gpu)
            or (not require_cuda)
            or (snap.gpu_present and snap.headroom_guard_ok and snap.free_vram_mib >= req_free_mib)
        )
        status: Literal["pass", "not_run"] = "pass" if ready else "not_run"
        rep = CampaignReport(
            schema_version=SCHEMA_VERSION,
            mode=mode,
            phase=phase,
            status=status,
            exit_code=0 if ready else 2,
            research_only=True,
            human_checked=False,
            bf16_enabled=False,
            is_cpu_fallback=False,
            subjects_scanned=len(steps),
            generated_utc=_utc_now(),
            device_snapshot=_snapshot_dict(snap),
            preflight=preflight,
            steps=tuple({"step_id": s.step_id, "phase": s.phase, "requires_gpu": s.requires_gpu} for s in steps),
            passed_step_ids=(),
            escalation=escalation,
            receipt_path=str(check_path),
            satisfied_external_step_ids=ext_seed,
        )
        return _seal_and_write_receipt(rep, check_path, receipt_out)

    # Execute mode (fail-closed per Elenchus E5).
    passed_ids, satisfied_ext_ids, prior_triggers = _load_prior_passed_steps(prior_receipt)
    if external_b2_info is not None:
        satisfied_ext_ids.add("phase0_biolm_b2_t4")
    exec_fn = command_runner or _default_command_runner
    records: list[dict[str, Any]] = []
    any_fail = False
    any_not_run = False
    used_dry_run = False
    p1_min_free: int | None = None
    p1_oom = False
    p1_timeout = False
    p1_beats_text = False

    for step in steps:
        if step.step_id == "phase0_biolm_b2_t4" and external_b2_info is not None:
            records.append(
                {
                    "step_id": step.step_id,
                    "phase": step.phase,
                    "status": external_b2_info["status"],
                    "gate_met": external_b2_info["gate_met"],
                    "promoted": external_b2_info["promoted"],
                    "external_verdict": external_b2_info["external_verdict"],
                    "bf16_enabled": False,
                    "is_cpu_fallback": False,
                    "external_receipt": external_b2_info,
                    "note": "Completed externally on T4 (not re-run; preserved honestly outside passed_step_ids when NOT_MET).",
                }
            )
            continue

        satisfied_ids = passed_ids | satisfied_ext_ids
        missing_deps = [d for d in step.depends_on if d not in satisfied_ids]
        if missing_deps:
            records.append(
                {
                    "step_id": step.step_id,
                    "phase": step.phase,
                    "status": "blocked_dependency",
                    "missing_dependencies": missing_deps,
                    "bf16_enabled": False,
                    "is_cpu_fallback": False,
                }
            )
            any_not_run = True
            continue

        if step.phase == "phase2":
            escalation = evaluate_phase2_escalation(
                phase1_min_free_mib=p1_min_free,
                phase1_oom=p1_oom,
                phase1_timeout=p1_timeout,
                latent_rho_beats_text=p1_beats_text,
                requires_gt8b_or_finetune=requires_gt8b_or_finetune,
                prior_triggers=prior_triggers,
            )
            if not approve_phase2_spot or not escalation["should_escalate"]:
                records.append(
                    {
                        "step_id": step.step_id,
                        "phase": step.phase,
                        "status": "deferred_owner_gated",
                        "reason": "Requires --approve-phase2-spot, d1_cost_estimate.py check, and >= 1 escalation trigger.",
                        "escalation": escalation,
                        "bf16_enabled": False,
                        "is_cpu_fallback": False,
                    }
                )
                continue

        if step.waiver_required and not approve_phase1_waiver:
            records.append(
                {
                    "step_id": step.step_id,
                    "phase": step.phase,
                    "status": "blocked_waiver_required",
                    "reason": f"Pass --approve-phase1-waiver to confirm owner {CELLGEMMA_WAIVER_FLOOR_MIB} MiB T4 floor.",
                    "bf16_enabled": False,
                    "is_cpu_fallback": False,
                }
            )
            any_not_run = True
            continue

        missing_paths = [p for p in step.required_paths if not Path(p).exists()]
        if missing_paths:
            records.append(
                {
                    "step_id": step.step_id,
                    "phase": step.phase,
                    "status": "not_run",
                    "reason": "missing_required_paths",
                    "missing_paths": missing_paths,
                    "bf16_enabled": False,
                    "is_cpu_fallback": False,
                }
            )
            any_not_run = True
            continue

        if step.requires_gpu:
            cur = probe_t4_device(
                required_free_mib=step.min_start_free_mib,
                min_headroom_mib=step.min_headroom_mib,
                nvidia_smi_runner=nvidia_smi_runner,
            )
            if not cur.gpu_present:
                if allow_cpu_dry_run:
                    used_dry_run = True
                    records.append(
                        {
                            "step_id": step.step_id,
                            "phase": step.phase,
                            "status": "dry_run_skipped_no_cuda",
                            "bf16_enabled": False,
                            "is_cpu_fallback": True,
                            "note": "Synthetic dry-run (no GPU); firewall F7 blocks entry into AureliaDB as real result.",
                        }
                    )
                    continue
                records.append(
                    {
                        "step_id": step.step_id,
                        "phase": step.phase,
                        "status": "not_run",
                        "reason": "no_cuda_device_detected",
                        "bf16_enabled": False,
                        "is_cpu_fallback": False,
                    }
                )
                any_not_run = True
                continue

            if not step.t4_eligible and cur.total_vram_mib < SPOT_24GIB_TOTAL_MIB:
                records.append(
                    {
                        "step_id": step.step_id,
                        "phase": step.phase,
                        "status": "blocked_vram_guard",
                        "reason": f"Phase 2 requires >= {SPOT_24GIB_TOTAL_MIB} MiB GPU (detected {cur.total_vram_mib} MiB).",
                        "bf16_enabled": False,
                        "is_cpu_fallback": False,
                    }
                )
                any_not_run = True
                continue

            if cur.free_vram_mib < step.min_start_free_mib:
                records.append(
                    {
                        "step_id": step.step_id,
                        "phase": step.phase,
                        "status": "blocked_vram_guard",
                        "reason": f"free_vram_mib={cur.free_vram_mib} < required {step.min_start_free_mib} MiB",
                        "bf16_enabled": False,
                        "is_cpu_fallback": False,
                    }
                )
                if step.step_id == "phase1_cellgemma_latent_probe_t4":
                    p1_min_free = cur.free_vram_mib
                any_not_run = True
                continue

            run_env = {**os.environ, **step.env_overrides}
            t0 = time.monotonic()
            with acquire_campaign_lease(
                owner=step.step_id,
                lock_path=lpath,
                ttl_s=step.lease_ttl_s,
                sets_cellgemma_lock=step.sets_cellgemma_lock,
                lease_script=lease_script,
                runner=exec_fn,
            ) as lease_meta:
                try:
                    proc = exec_fn(list(step.argv), Path(step.cwd), run_env, step.timeout_s)
                    timed_out = False
                except subprocess.TimeoutExpired:
                    proc = subprocess.CompletedProcess(list(step.argv), 124, "", "timeout")
                    timed_out = True
            wall_s = round(time.monotonic() - t0, 3)
            post = probe_t4_device(
                required_free_mib=0,
                min_headroom_mib=step.min_headroom_mib,
                nvidia_smi_runner=nvidia_smi_runner,
            )
            min_obs = min(cur.free_vram_mib, post.free_vram_mib) if post.gpu_present else cur.free_vram_mib
            if step.step_id == "phase1_cellgemma_latent_probe_t4":
                p1_min_free = min_obs
                p1_timeout = timed_out
                p1_oom = "out of memory" in (proc.stderr or "").lower()
            failed_jobs = queue_failed_jobs(step.argv, Path(step.cwd))
            step_ok = (proc.returncode == 0) and (not timed_out) and (min_obs >= step.min_headroom_mib) and not failed_jobs
            if step_ok:
                passed_ids.add(step.step_id)
            else:
                any_fail = True
            records.append(
                {
                    "step_id": step.step_id,
                    "phase": step.phase,
                    "status": "pass" if step_ok else "fail",
                    "returncode": proc.returncode,
                    "timed_out": timed_out,
                    "wall_seconds": wall_s,
                    "min_free_vram_mib_observed": min_obs,
                    "floor_4300_mib_compliant": step.floor_4300_mib_compliant,
                    "waiver_floor_mib": step.min_headroom_mib if step.waiver_required else None,
                    "bf16_enabled": False,
                    "is_cpu_fallback": False,
                    "lease": lease_meta,
                    **({"queue_failed_jobs": failed_jobs} if failed_jobs else {}),
                }
            )
            continue

        # CPU-only step (0 MiB VRAM, no GPU lease).
        run_env = {**os.environ, **step.env_overrides}
        t0 = time.monotonic()
        proc = exec_fn(list(step.argv), Path(step.cwd), run_env, step.timeout_s)
        wall_s = round(time.monotonic() - t0, 3)
        failed_jobs = queue_failed_jobs(step.argv, Path(step.cwd))
        step_ok = proc.returncode == 0 and not failed_jobs
        if step_ok:
            passed_ids.add(step.step_id)
            if step.step_id == "phase1_cellgemma_latent_analyse_cpu":
                res_file = Path(step.output_path)
                if res_file.is_file():
                    rdata = json.loads(res_file.read_text(encoding="utf-8"))
                    text_rho = float(rdata.get("baselines", {}).get("text_char_3gram", {}).get("rho", 0.094))
                    best_layer = max(
                        (float(v.get("rho", -1.0)) for v in rdata.get("layers", {}).values()),
                        default=-1.0,
                    )
                    p1_beats_text = best_layer > text_rho
        elif proc.returncode == 2:
            any_not_run = True
        else:
            any_fail = True
        records.append(
            {
                "step_id": step.step_id,
                "phase": step.phase,
                "status": "pass" if step_ok else ("not_run" if proc.returncode == 2 else "fail"),
                "returncode": proc.returncode,
                "wall_seconds": wall_s,
                "min_free_vram_mib_observed": None,
                "bf16_enabled": False,
                "is_cpu_fallback": False,
                **({"queue_failed_jobs": failed_jobs} if failed_jobs else {}),
            }
        )

    escalation = evaluate_phase2_escalation(
        phase1_min_free_mib=p1_min_free,
        phase1_oom=p1_oom,
        phase1_timeout=p1_timeout,
        latent_rho_beats_text=p1_beats_text,
        requires_gt8b_or_finetune=requires_gt8b_or_finetune,
        prior_triggers=prior_triggers,
    )
    if any_fail:
        final_status: Literal["pass", "fail", "not_run", "deferred"] = "fail"
        exit_code = 1
    elif any_not_run:
        final_status = "not_run"
        exit_code = 2
    elif records and all(r["status"] == "deferred_owner_gated" for r in records):
        final_status = "deferred"
        exit_code = 0
    else:
        final_status = "pass"
        exit_code = 0

    rep = CampaignReport(
        schema_version=SCHEMA_VERSION,
        mode=mode,
        phase=phase,
        status=final_status,
        exit_code=exit_code,
        research_only=True,
        human_checked=False,
        bf16_enabled=False,
        is_cpu_fallback=used_dry_run,
        subjects_scanned=len(records),
        generated_utc=_utc_now(),
        device_snapshot=_snapshot_dict(snap),
        preflight=preflight,
        steps=tuple(records),
        passed_step_ids=tuple(sorted(passed_ids)),
        escalation=escalation,
        receipt_path=str(receipt_path),
        satisfied_external_step_ids=tuple(sorted(satisfied_ext_ids)),
    )
    return _seal_and_write_receipt(rep, receipt_path, receipt_out)

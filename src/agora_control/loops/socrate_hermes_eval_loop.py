"""SocrateHermes 10% -> 40% Progressive Open-Weight Ramp Loop, T4 Wait/Spot Fallback & Live Ollama Evaluator."""

from __future__ import annotations

from dataclasses import dataclass
import json
import shutil
import subprocess
import time
from typing import Any, Literal
import urllib.request

from agora_control.integrations.jepa_leanlm_client import validate_endpoint_url


RampStage = Literal[
    "stage1_10pct",
    "stage2_20pct",
    "stage3_30pct",
    "stage4_40pct",
    "stage2_25pct",
    "stage3_40pct",
]
CurriculumDifficulty = Literal["simple", "facile", "moyen"]

STAGE_TARGET_PCT: dict[RampStage, int] = {
    "stage1_10pct": 10,
    "stage2_20pct": 20,
    "stage3_30pct": 30,
    "stage4_40pct": 40,
    "stage2_25pct": 25,
    "stage3_40pct": 40,
}

FOUR_STAGE_LADDER: tuple[RampStage, ...] = (
    "stage1_10pct",
    "stage2_20pct",
    "stage3_30pct",
    "stage4_40pct",
)

OPENWEIGHT_CASCADE_ORDER: tuple[str, ...] = ("jepa_x", "gwaya", "gwen")


def select_openweight_cascade_chain(domain: str) -> list[dict[str, str]]:
    """Return the strict open-weight cascade: Turn 1 JEPA-X specialist -> Turn 2 GWAYA -> Turn 3 Gwen (last resort)."""
    dom = domain.strip().lower()
    jepa_specialist_by_domain = {
        "lean4": "jepa-leanlm-v2-1.5b-q8_0",
        "math": "jepa-leanlm-v2-1.5b-q8_0",
        "rust": "hivemind-jepa-rustlm:v2",
        "security": "hivemind-jepa-seclm:v2",
        "biology": "hivemind-jepa-biolm:v2",
        "physics": "hivemind-jepa-physlm:v2",
        "quantum": "hivemind-jepa-quantumlm:v2",
    }
    jepa_model = jepa_specialist_by_domain.get(dom, "hivemind-jepa-x-swarm:v2")
    return [
        {"turn": "1", "family": "jepa_x", "role": "primary_specialist", "model": jepa_model},
        {"turn": "2", "family": "gwaya", "role": "secondary_neurosymbolic_repair", "model": "gwaya-qwen2.5-coder-3b-q4_k_m"},
        {"turn": "3", "family": "gwen", "role": "openweight_last_resort", "model": "qwen2.5-coder-7b-warm-8294"},
    ]


@dataclass(frozen=True)
class GpuAvailabilityStatus:
    """Result of waiting for local Tesla T4 headroom or selecting Spot inference VM fallback."""

    backend: Literal["local_t4", "spot_vm_fallback"]
    free_vram_mib: int
    lease_free: bool
    waited_seconds: float
    spot_fallback_cmd: str
    note: str


@dataclass(frozen=True)
class ModelEvalRecord:
    """Empirical evaluation record comparing an open-weight model on T4 against Frontier (Carbon)."""

    scenario_id: str
    repo_name: str
    model_tag: str
    model_family: Literal["gwen", "gwaya", "jepa_x", "jepa_x2", "frontier_carbon"]
    latency_sec: float
    output_chars: int
    elenchus_gate_passed: bool
    domain_oracle_passed: bool
    post_call_free_vram_mib: int
    notes: str


class SocrateHermesRampScheduler:
    """Deterministic 10% -> 25% -> 40% open-weight generation scheduler with automatic Elenchus promotion/freeze."""

    def __init__(self, *, stage: RampStage = "stage1_10pct", four_stage_mode: bool = False) -> None:
        self.stage: RampStage = stage
        self.four_stage_mode: bool = four_stage_mode or stage in ("stage2_20pct", "stage3_30pct", "stage4_40pct")
        self.local_generated: int = 0
        self.frontier_generated: int = 0

    @property
    def target_pct(self) -> int:
        return STAGE_TARGET_PCT[self.stage]

    @property
    def total(self) -> int:
        return self.local_generated + self.frontier_generated

    @property
    def current_local_pct(self) -> float:
        if self.total == 0:
            return 0.0
        return (self.local_generated * 100.0) / self.total

    def select_generator_tier(self, step_index: int) -> Literal["local_t4_openweight", "frontier_carbon"]:
        """Deterministically allocate >= target_pct (10%, 20%, 25%, 30%, 40%) to open-weight models."""
        if step_index < 0:
            return "frontier_carbon"
        pct = self.target_pct
        if pct == 10:
            return "local_t4_openweight" if (step_index % 10 == 0) else "frontier_carbon"
        if pct == 20:
            return "local_t4_openweight" if (step_index % 5 == 0) else "frontier_carbon"
        if pct == 25:
            return "local_t4_openweight" if (step_index % 4 == 0) else "frontier_carbon"
        if pct == 30:
            return "local_t4_openweight" if ((step_index % 10) in (0, 3, 6)) else "frontier_carbon"
        slot = step_index % 100
        if slot < pct:
            return "local_t4_openweight"
        return "frontier_carbon"

    def record_outcome(self, tier: Literal["local_t4_openweight", "frontier_carbon"]) -> None:
        if tier == "local_t4_openweight":
            self.local_generated += 1
        else:
            self.frontier_generated += 1

    def evaluate_stage_transition(self, *, verified_pass_rate: float, sample_size: int) -> RampStage:
        """Promote 10%->20%->30%->40% (or legacy 10%->25%->40%) if oracle pass rate >= 0.70; revert one step if < 0.50."""
        if sample_size < 3:
            return self.stage
        if self.four_stage_mode:
            idx = FOUR_STAGE_LADDER.index(self.stage) if self.stage in FOUR_STAGE_LADDER else 0
            if verified_pass_rate < 0.50:
                self.stage = FOUR_STAGE_LADDER[max(0, idx - 1)]
                return self.stage
            if verified_pass_rate >= 0.70 and idx + 1 < len(FOUR_STAGE_LADDER):
                self.stage = FOUR_STAGE_LADDER[idx + 1]
            return self.stage

        if sample_size < 5:
            return self.stage
        if verified_pass_rate < 0.50:
            self.stage = "stage1_10pct"
            return self.stage
        if verified_pass_rate >= 0.70:
            if self.stage == "stage1_10pct":
                self.stage = "stage2_25pct"
            elif self.stage == "stage2_25pct":
                self.stage = "stage3_40pct"
        return self.stage


def query_t4_free_vram_mib() -> int:
    """Return current free VRAM in MiB on local GPU, or 0 if nvidia-smi is unavailable."""
    if not shutil.which("nvidia-smi"):
        return 0
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            text=True,
            timeout=5,
        ).strip()
        return int(float(out.splitlines()[0].strip()))
    except Exception:
        return 0


def check_gpu_lease_free(lease_script: str = "/mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py") -> bool:
    """Inspect shared `gpu_lease.py status` JSON without blocking."""
    try:
        proc = subprocess.run(
            ["python3", lease_script, "status"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            return bool(data.get("free", True))
    except Exception:
        return True
    return True


def wait_for_t4_or_spot_fallback(
    *,
    required_free_mib: int = 6200,
    max_wait_s: float = 30.0,
    poll_interval_s: float = 2.0,
    vram_probe_fn: Any = None,
    lease_probe_fn: Any = None,
) -> GpuAvailabilityStatus:
    """Wait until local T4 has sufficient VRAM headroom (>= 4,300 MiB guard + model budget) & free lease, else return Spot VM fallback."""
    probe_vram = vram_probe_fn or query_t4_free_vram_mib
    probe_lease = lease_probe_fn or check_gpu_lease_free
    spot_cmd = (
        "python3 xdev/AutoevolveAI/scripts/jepa_x_t4_launcher.py "
        "--mode ephemeral-spot --zone us-central1-a --auto-poweroff"
    )

    start = time.monotonic()
    while True:
        free_mib = int(probe_vram())
        lease_ok = bool(probe_lease())
        elapsed = round(time.monotonic() - start, 2)
        if lease_ok and free_mib >= required_free_mib:
            return GpuAvailabilityStatus(
                backend="local_t4",
                free_vram_mib=free_mib,
                lease_free=True,
                waited_seconds=elapsed,
                spot_fallback_cmd="",
                note=f"Local T4 available ({free_mib} MiB free >= {required_free_mib} MiB required; >= 4,300 MiB guard respected).",
            )
        if elapsed >= max_wait_s:
            return GpuAvailabilityStatus(
                backend="spot_vm_fallback",
                free_vram_mib=free_mib,
                lease_free=lease_ok,
                waited_seconds=elapsed,
                spot_fallback_cmd=spot_cmd,
                note=(
                    f"Local T4 busy after {elapsed}s (free={free_mib} MiB, lease_free={lease_ok}); "
                    "routing to low-cost Spot T4 inference VM (~$0.16/h with auto-poweroff)."
                ),
            )
        time.sleep(min(poll_interval_s, max(0.05, max_wait_s - elapsed)))


def ollama_generate_guarded(
    *,
    model: str,
    prompt: str,
    ollama_base_url: str = "http://127.0.0.1:11434",
    raw: bool = False,
    num_gpu: int = 24,
    num_ctx: int = 2048,
    num_predict: int = 220,
    temperature: float = 0.05,
    stop: list[str] | None = None,
    timeout_s: float = 120.0,
    unload_after: bool = True,
) -> dict[str, Any]:
    """Run guarded Ollama inference on T4 and immediately unload (`keep_alive: 0`) to preserve >= 4,300 MiB free VRAM."""
    url = validate_endpoint_url(f"{ollama_base_url}/api/generate")
    options: dict[str, Any] = {
        "temperature": temperature,
        "num_ctx": num_ctx,
        "num_gpu": num_gpu,
        "num_predict": num_predict,
    }
    if stop:
        options["stop"] = stop

    payload = {
        "model": model,
        "prompt": prompt,
        "raw": raw,
        "stream": False,
        "keep_alive": "2m",
        "options": options,
    }
    t0 = time.monotonic()
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    finally:
        if unload_after:
            unload_ollama_model(model, ollama_base_url=ollama_base_url)

    latency = round(time.monotonic() - t0, 2)
    post_free = query_t4_free_vram_mib()
    return {
        "model": model,
        "response": str(result.get("response", "")),
        "latency_sec": latency,
        "eval_count": int(result.get("eval_count", 0)),
        "post_free_vram_mib": post_free,
    }


def unload_ollama_model(model: str, *, ollama_base_url: str = "http://127.0.0.1:11434") -> None:
    """Release Ollama model VRAM immediately (`keep_alive: 0`)."""
    url = validate_endpoint_url(f"{ollama_base_url}/api/generate")
    req = urllib.request.Request(
        url,
        data=json.dumps({"model": model, "keep_alive": 0}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            resp.read()
    except Exception:
        return

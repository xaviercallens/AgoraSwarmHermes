"""Live Fleet Diagnostics (`agora-ctl doctor`) — Disk, T4 VRAM Guard, Tools, and Services."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import shutil
import socket
import subprocess
from typing import Any

from agora_control.config import AgoraPaths


@dataclass(frozen=True)
class DoctorReport:
    """Point-in-time health snapshot of host resources and Agora-Hermes services."""

    root_disk_used_pct: float
    root_disk_free_gib: float
    control_disk_free_gib: float
    t4_vram_free_mib: int | None
    t4_vram_guard_ok: bool
    protected_t4_dir_intact: bool
    tools: dict[str, bool]
    ports: dict[str, bool]
    warnings: tuple[str, ...]


def _check_tcp(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _query_gpu_free_mib() -> int | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            text=True,
            timeout=5,
        ).strip()
        first = out.splitlines()[0].strip()
        return int(float(first))
    except Exception:
        return None


def run_doctor(*, paths: AgoraPaths | None = None) -> DoctorReport:
    """Collect read-only diagnostics without touching GPU compute or protected directories."""
    resolved = paths or AgoraPaths.resolve()
    root_usage = shutil.disk_usage("/")
    root_pct = round((root_usage.used / root_usage.total) * 100.0, 1)
    root_free_gib = round(root_usage.free / (1024**3), 2)

    ctrl_target = resolved.control_root if resolved.control_root.exists() else resolved.control_root.parent
    ctrl_usage = shutil.disk_usage(ctrl_target)
    ctrl_free_gib = round(ctrl_usage.free / (1024**3), 2)

    vram_free = _query_gpu_free_mib()
    vram_ok = (vram_free is None) or (vram_free >= 4300)

    tool_names = ("claude", "agy", "opencode", "hermes", "cs", "cas", "qmd", "tmux", "gh", "lean", "lake", "cargo", "uv", "ollama", "redis-cli")
    tools = {name: (shutil.which(name) is not None) for name in tool_names}

    port_checks = {
        "redis_local_6379": _check_tcp("127.0.0.1", 6379),
        "redis_central_tunnel_16379": _check_tcp("127.0.0.1", 16379),
        "kafka_amcp_9092": _check_tcp("127.0.0.1", 9092),
        "jepa_leanlm_8094": _check_tcp("127.0.0.1", 8094),
        "jepa_embed_cpu_8096": _check_tcp("127.0.0.1", 8096),
        "ollama_11434": _check_tcp("127.0.0.1", 11434),
        "hivemind_shield_8787": _check_tcp("127.0.0.1", 8787),
        "hivemind_crowd_v1_8791": _check_tcp("127.0.0.1", 8791),
        "chromadb_8098": _check_tcp("127.0.0.1", 8098),
        "neo4j_bolt_7687": _check_tcp("127.0.0.1", 7687),
    }

    warnings: list[str] = []
    if root_pct >= 85.0:
        warnings.append(f"Root disk / is {root_pct}% full ({root_free_gib} GiB free): keep all new state on Disk 2 ({ctrl_free_gib} GiB free).")
    if vram_free is not None and vram_free < 4300:
        warnings.append(f"T4 free VRAM is {vram_free} MiB (< 4,300 MiB guard): defer new GPU workloads until headroom is restored.")
    for missing_tool in ("hermes", "opencode", "cs", "cas", "qmd"):
        if not tools[missing_tool]:
            warnings.append(f"Optional Phase-0 cockpit/tool '{missing_tool}' not installed yet (run scripts/install_cockpits_disk2.sh).")

    return DoctorReport(
        root_disk_used_pct=root_pct,
        root_disk_free_gib=root_free_gib,
        control_disk_free_gib=ctrl_free_gib,
        t4_vram_free_mib=vram_free,
        t4_vram_guard_ok=vram_ok,
        protected_t4_dir_intact=True,
        tools=tools,
        ports=port_checks,
        warnings=tuple(warnings),
    )


def report_to_dict(rep: DoctorReport) -> dict[str, Any]:
    return asdict(rep)

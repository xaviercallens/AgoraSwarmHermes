"""Hardware-aware GPU & Service Monitoring (`agora-ctl gpu-monitor`) for Tesla T4 and RTX 2070 (SM 7.5).

Zero-VRAM-allocation telemetry: queries `nvidia-smi`, local GPU lease lockfile, Disk-2 headroom,
and read-only loopback service probes (Ollama `:11434`, HiveMind Shield `:8787` fail-closed auth
check, and HiveMind `Crowd-v1` `:8791/healthz`). Persists bounded JSONL time-series logs and
computes rolling min-free / peak-used VRAM, thermal, and alert summaries.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import time
from typing import Any, Callable
import urllib.error
import urllib.request

from agora_control.config import AgoraPaths

MONITOR_SCHEMA = "agora.gpu_monitor_snapshot/1.0"
DEFAULT_LOG_REL = Path("logs") / "gpu_telemetry.jsonl"
DEFAULT_MAX_LOG_LINES = 2000


@dataclass(frozen=True)
class GpuProfile:
    """VRAM, precision, and thermal guard envelope for a detected GPU family."""

    profile_id: str
    min_free_vram_mib: int
    max_used_vram_mib: int
    fp8_supported: bool
    bf16_supported: bool
    max_temp_warn_c: int = 82
    max_temp_crit_c: int = 88
    required_ollama_context: int = 8192


@dataclass(frozen=True)
class GpuTelemetry:
    """Point-in-time `nvidia-smi` hardware sample without allocating CUDA memory."""

    present: bool
    name: str
    compute_capability: str
    driver_version: str
    total_vram_mib: int
    used_vram_mib: int
    free_vram_mib: int
    utilization_gpu_pct: int | None
    temperature_c: int | None
    power_draw_w: float | None


@dataclass(frozen=True)
class MonitorAlert:
    """Structured health warning or fail-closed critical alert."""

    code: str
    severity: str
    message: str


@dataclass(frozen=True)
class MonitorSnapshot:
    """Complete read-only monitoring snapshot for one host."""

    schema: str
    recorded_utc: str
    hostname: str
    os_name: str
    status: str
    gpu: dict[str, Any]
    profile: dict[str, Any]
    vram_guard_ok: bool
    vram_cap_ok: bool
    lease: dict[str, Any]
    disk: dict[str, Any]
    services: dict[str, Any]
    alerts: tuple[dict[str, str], ...]


HttpGetter = Callable[[str, float], tuple[int, str]]
SmiRunner = Callable[[], str | None]
PidChecker = Callable[[int], bool]


def classify_gpu_profile(
    *,
    gpu_name: str,
    total_vram_mib: int,
    compute_capability: str = "",
) -> GpuProfile:
    """Select the fail-closed hardware envelope for Tesla T4, RTX 2070 (SM 7.5), or generic GPUs."""
    if total_vram_mib <= 0 or gpu_name in ("", "none"):
        return GpuProfile(
            profile_id="cpu_only",
            min_free_vram_mib=0,
            max_used_vram_mib=0,
            fp8_supported=False,
            bf16_supported=False,
        )
    name_upper = gpu_name.upper()
    is_turing = compute_capability.strip() == "7.5"
    if "TESLA T4" in name_upper or total_vram_mib >= 14000:
        min_free = 4300
        return GpuProfile(
            profile_id="tesla_t4" if "TESLA T4" in name_upper else "datacenter_gpu",
            min_free_vram_mib=min_free,
            max_used_vram_mib=max(0, total_vram_mib - min_free),
            fp8_supported=False if is_turing else compute_capability >= "8.9",
            bf16_supported=False if is_turing else compute_capability >= "8.0",
        )
    if "RTX 2070" in name_upper or (6000 <= total_vram_mib <= 12000 and is_turing):
        min_free = 1536
        return GpuProfile(
            profile_id="rtx2070_sm75",
            min_free_vram_mib=min_free,
            max_used_vram_mib=max(0, total_vram_mib - min_free),
            fp8_supported=False,
            bf16_supported=False,
        )
    min_free = max(1536, int(round(total_vram_mib * 0.18)))
    return GpuProfile(
        profile_id="consumer_gpu",
        min_free_vram_mib=min_free,
        max_used_vram_mib=max(0, total_vram_mib - min_free),
        fp8_supported=compute_capability >= "8.9",
        bf16_supported=compute_capability >= "8.0",
    )


def _parse_optional_int(raw: str) -> int | None:
    text = raw.strip()
    if not text or text.upper() in ("N/A", "[N/A]", "[NOT SUPPORTED]"):
        return None
    try:
        return int(round(float(text)))
    except ValueError:
        return None


def _parse_optional_float(raw: str) -> float | None:
    text = raw.strip()
    if not text or text.upper() in ("N/A", "[N/A]", "[NOT SUPPORTED]"):
        return None
    try:
        return round(float(text), 2)
    except ValueError:
        return None


def probe_gpu_telemetry(*, nvidia_smi_runner: SmiRunner | None = None) -> GpuTelemetry:
    """Query `nvidia-smi` for VRAM, utilization, temperature, power, compute capability, and driver."""
    raw_line: str | None = None
    if nvidia_smi_runner is not None:
        raw_line = nvidia_smi_runner()
    elif shutil.which("nvidia-smi") is not None:
        try:
            out = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu,power.draw,compute_cap,driver_version",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                timeout=5,
            ).strip()
            raw_line = out.splitlines()[0].strip() if out else None
        except Exception:
            raw_line = None

    if not raw_line:
        return GpuTelemetry(
            present=False,
            name="none",
            compute_capability="",
            driver_version="",
            total_vram_mib=0,
            used_vram_mib=0,
            free_vram_mib=0,
            utilization_gpu_pct=None,
            temperature_c=None,
            power_draw_w=None,
        )

    parts = [p.strip() for p in raw_line.split(",")]
    if len(parts) < 9:
        return GpuTelemetry(
            present=False,
            name="unparseable",
            compute_capability="",
            driver_version="",
            total_vram_mib=0,
            used_vram_mib=0,
            free_vram_mib=0,
            utilization_gpu_pct=None,
            temperature_c=None,
            power_draw_w=None,
        )

    total_mib = _parse_optional_int(parts[1]) or 0
    used_mib = _parse_optional_int(parts[2]) or 0
    free_mib = _parse_optional_int(parts[3]) or 0
    return GpuTelemetry(
        present=total_mib > 0,
        name=parts[0],
        compute_capability=parts[7],
        driver_version=parts[8],
        total_vram_mib=total_mib,
        used_vram_mib=used_mib,
        free_vram_mib=free_mib,
        utilization_gpu_pct=_parse_optional_int(parts[4]),
        temperature_c=_parse_optional_int(parts[5]),
        power_draw_w=_parse_optional_float(parts[6]),
    )


def _default_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":  # pragma: no cover - Windows
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x00100000, False, int(pid))
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def read_gpu_lease(
    lease_path: Path,
    *,
    now_ts: float | None = None,
    pid_checker: PidChecker | None = None,
) -> dict[str, Any]:
    """Read-only inspection of a local GPU lease file (detects live vs stale holders)."""
    if not lease_path.is_file():
        return {"present": False, "free": True, "stale": False, "holder": None, "path": str(lease_path)}
    now = time.time() if now_ts is None else float(now_ts)
    check_pid = pid_checker or _default_pid_alive
    try:
        data = json.loads(lease_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"present": True, "free": True, "stale": True, "holder": None, "path": str(lease_path), "error": "unreadable_json"}

    pid = data.get("pid")
    pid_alive = bool(isinstance(pid, int) and check_pid(pid))
    expires_at = float(data.get("expires_at") or 0.0)
    ttl_remaining = round(expires_at - now, 1)
    stale = (ttl_remaining <= 0.0) or (pid is not None and not pid_alive)
    return {
        "present": True,
        "free": stale,
        "stale": stale,
        "holder": data.get("holder"),
        "purpose": data.get("purpose"),
        "pid": pid,
        "pid_alive": pid_alive,
        "ttl_remaining_s": max(0.0, ttl_remaining),
        "path": str(lease_path),
    }


def _default_http_get(url: str, timeout_s: float = 1.5) -> tuple[int, str]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp is not None else ""
        return int(exc.code), body
    except Exception:
        return 0, ""


def probe_local_services(
    *,
    ollama_url: str = "http://127.0.0.1:11434",
    shield_url: str = "http://127.0.0.1:8787",
    crowd_v1_url: str = "http://127.0.0.1:8791",
    http_getter: HttpGetter | None = None,
) -> dict[str, Any]:
    """Probe local Ollama, HiveMind Shield auth enforcement, and HiveMind Crowd-v1 health."""
    get = http_getter or _default_http_get

    # 1. Ollama (:11434)
    ver_code, ver_body = get(f"{ollama_url.rstrip('/')}/api/version", 1.5)
    ollama_info: dict[str, Any] = {"reachable": ver_code == 200, "version": None, "models_available": 0, "loaded_models": []}
    if ver_code == 200:
        try:
            ollama_info["version"] = json.loads(ver_body).get("version")
        except json.JSONDecodeError:
            ollama_info["version"] = None
        tags_code, tags_body = get(f"{ollama_url.rstrip('/')}/api/tags", 1.5)
        if tags_code == 200:
            try:
                models = json.loads(tags_body).get("models") or []
                ollama_info["models_available"] = len(models)
            except json.JSONDecodeError:
                ollama_info["models_available"] = 0
        ps_code, ps_body = get(f"{ollama_url.rstrip('/')}/api/ps", 1.5)
        if ps_code == 200:
            try:
                ps_models = json.loads(ps_body).get("models") or []
                ollama_info["loaded_models"] = [
                    {
                        "name": m.get("name"),
                        "context_length": m.get("context_length"),
                        "size_vram_mib": round(int(m.get("size_vram") or 0) / (1024**2), 1),
                    }
                    for m in ps_models
                ]
            except (json.JSONDecodeError, ValueError, TypeError):
                ollama_info["loaded_models"] = []

    # 2. HiveMind Producer Shield (:8787) — unauthenticated probe must return 401/403
    sh_code, _ = get(f"{shield_url.rstrip('/')}/v1/models", 1.5)
    shield_info = {
        "reachable": sh_code > 0,
        "unauth_status": sh_code,
        "auth_enforced": sh_code in (401, 403),
    }

    # 3. HiveMind Crowd-v1 (:8791/healthz)
    cr_code, cr_body = get(f"{crowd_v1_url.rstrip('/')}/healthz", 1.5)
    crowd_info: dict[str, Any] = {"reachable": cr_code == 200, "ok": False, "model_repo": None, "global_step": None, "device": None}
    if cr_code == 200:
        try:
            payload = json.loads(cr_body)
            crowd_info.update(
                {
                    "ok": bool(payload.get("ok")),
                    "model_repo": payload.get("model_repo"),
                    "global_step": (payload.get("revision") or {}).get("global_step"),
                    "device": (payload.get("device") or {}).get("device"),
                    "dtype_name": (payload.get("device") or {}).get("dtype_name"),
                }
            )
        except json.JSONDecodeError:
            crowd_info["ok"] = False

    return {"ollama": ollama_info, "hivemind_shield": shield_info, "hivemind_crowd_v1": crowd_info}


def collect_monitor_snapshot(
    *,
    paths: AgoraPaths | None = None,
    lease_path: Path | None = None,
    nvidia_smi_runner: SmiRunner | None = None,
    http_getter: HttpGetter | None = None,
    pid_checker: PidChecker | None = None,
    now_ts: float | None = None,
) -> MonitorSnapshot:
    """Collect a full, read-only GPU, lease, disk, and service monitoring snapshot."""
    resolved = paths or AgoraPaths.resolve()
    gpu = probe_gpu_telemetry(nvidia_smi_runner=nvidia_smi_runner)
    profile = classify_gpu_profile(
        gpu_name=gpu.name,
        total_vram_mib=gpu.total_vram_mib,
        compute_capability=gpu.compute_capability,
    )

    env_lease = os.environ.get("AGORA_GPU_LEASE_FILE")
    resolved_lease = lease_path or (Path(env_lease) if env_lease else resolved.control_root / "gpu_lease" / "rtx2070.lock")
    lease_info = read_gpu_lease(resolved_lease, now_ts=now_ts, pid_checker=pid_checker)

    ctrl_target = resolved.control_root if resolved.control_root.exists() else resolved.control_root.parent
    ctrl_usage = shutil.disk_usage(ctrl_target)
    ctrl_free_gib = round(ctrl_usage.free / (1024**3), 2)
    ctrl_used_pct = round((ctrl_usage.used / ctrl_usage.total) * 100.0, 1)

    services = probe_local_services(http_getter=http_getter)
    vram_guard_ok = (not gpu.present) or (gpu.free_vram_mib >= profile.min_free_vram_mib)
    vram_cap_ok = (not gpu.present) or (gpu.used_vram_mib <= profile.max_used_vram_mib)

    alerts: list[MonitorAlert] = []
    if gpu.present and not vram_guard_ok:
        alerts.append(
            MonitorAlert(
                code="VRAM_BELOW_FLOOR",
                severity="critical",
                message=f"Free VRAM {gpu.free_vram_mib} MiB < {profile.min_free_vram_mib} MiB floor ({profile.profile_id}).",
            )
        )
    if gpu.present and not vram_cap_ok:
        alerts.append(
            MonitorAlert(
                code="VRAM_OVER_CAP",
                severity="warn",
                message=f"Used VRAM {gpu.used_vram_mib} MiB > {profile.max_used_vram_mib} MiB cap ({profile.profile_id}).",
            )
        )
    if gpu.temperature_c is not None:
        if gpu.temperature_c >= profile.max_temp_crit_c:
            alerts.append(
                MonitorAlert(
                    code="THERMAL_CRITICAL",
                    severity="critical",
                    message=f"GPU temperature {gpu.temperature_c} C >= {profile.max_temp_crit_c} C critical threshold.",
                )
            )
        elif gpu.temperature_c >= profile.max_temp_warn_c:
            alerts.append(
                MonitorAlert(
                    code="THERMAL_HIGH",
                    severity="warn",
                    message=f"GPU temperature {gpu.temperature_c} C >= {profile.max_temp_warn_c} C warning threshold.",
                )
            )
    if ctrl_free_gib < 5.0:
        alerts.append(
            MonitorAlert(
                code="DISK_CRITICAL",
                severity="critical",
                message=f"Control disk free space {ctrl_free_gib} GiB < 5.0 GiB (Goal G0 kill criterion).",
            )
        )
    if lease_info.get("stale"):
        alerts.append(
            MonitorAlert(
                code="LEASE_STALE",
                severity="warn",
                message=f"Stale GPU lease file detected for holder={lease_info.get('holder')}.",
            )
        )
    shield = services["hivemind_shield"]
    if shield["reachable"] and not shield["auth_enforced"]:
        alerts.append(
            MonitorAlert(
                code="SHIELD_AUTH_OPEN",
                severity="critical",
                message=f"HiveMind Shield responded HTTP {shield['unauth_status']} without Bearer authentication.",
            )
        )
    ollama = services["ollama"]
    for loaded in ollama.get("loaded_models", []):
        ctx = loaded.get("context_length")
        if isinstance(ctx, int) and ctx < profile.required_ollama_context:
            alerts.append(
                MonitorAlert(
                    code="OLLAMA_CTX_UNDER_8192",
                    severity="warn",
                    message=f"Loaded Ollama model {loaded.get('name')} has context_length={ctx} < {profile.required_ollama_context}.",
                )
            )

    if any(a.severity == "critical" for a in alerts):
        status = "critical"
    elif alerts:
        status = "warn"
    else:
        status = "ok"

    recorded = datetime.now(timezone.utc).isoformat()
    return MonitorSnapshot(
        schema=MONITOR_SCHEMA,
        recorded_utc=recorded,
        hostname=socket.gethostname(),
        os_name=platform.system(),
        status=status,
        gpu=asdict(gpu),
        profile=asdict(profile),
        vram_guard_ok=vram_guard_ok,
        vram_cap_ok=vram_cap_ok,
        lease=lease_info,
        disk={"control_free_gib": ctrl_free_gib, "control_used_pct": ctrl_used_pct},
        services=services,
        alerts=tuple(asdict(a) for a in alerts),
    )


def append_telemetry_jsonl(
    snapshot: MonitorSnapshot,
    log_path: Path,
    *,
    max_lines: int = DEFAULT_MAX_LOG_LINES,
) -> Path:
    """Append one snapshot JSON line and trim oldest lines when exceeding `max_lines`."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(asdict(snapshot), sort_keys=True, ensure_ascii=False)
    existing: list[str] = []
    if log_path.is_file():
        existing = [ln for ln in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    existing.append(line)
    if max_lines > 0 and len(existing) > max_lines:
        existing = existing[-max_lines:]
    log_path.write_text("\n".join(existing) + "\n", encoding="utf-8")
    return log_path


def summarize_telemetry_jsonl(log_path: Path, *, window: int = 100) -> dict[str, Any]:
    """Compute rolling min-free/peak-used VRAM, peak thermal, avg util, and alert counts from JSONL."""
    if not log_path.is_file():
        return {"samples": 0, "log_path": str(log_path), "alert_counts": {}}
    rows: list[dict[str, Any]] = []
    for raw in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("schema") == MONITOR_SCHEMA:
            rows.append(obj)
    if window > 0 and len(rows) > window:
        rows = rows[-window:]
    if not rows:
        return {"samples": 0, "log_path": str(log_path), "alert_counts": {}}

    free_vals = [int(r["gpu"]["free_vram_mib"]) for r in rows if r.get("gpu", {}).get("present")]
    used_vals = [int(r["gpu"]["used_vram_mib"]) for r in rows if r.get("gpu", {}).get("present")]
    temp_vals = [int(r["gpu"]["temperature_c"]) for r in rows if r.get("gpu", {}).get("temperature_c") is not None]
    util_vals = [int(r["gpu"]["utilization_gpu_pct"]) for r in rows if r.get("gpu", {}).get("utilization_gpu_pct") is not None]
    pwr_vals = [float(r["gpu"]["power_draw_w"]) for r in rows if r.get("gpu", {}).get("power_draw_w") is not None]
    alert_counts: Counter[str] = Counter()
    for r in rows:
        for a in r.get("alerts") or []:
            if isinstance(a, dict) and a.get("code"):
                alert_counts[str(a["code"])] += 1

    return {
        "samples": len(rows),
        "first_utc": rows[0].get("recorded_utc"),
        "last_utc": rows[-1].get("recorded_utc"),
        "last_status": rows[-1].get("status"),
        "gpu_name": rows[-1].get("gpu", {}).get("name"),
        "profile_id": rows[-1].get("profile", {}).get("profile_id"),
        "min_free_vram_mib": min(free_vals) if free_vals else None,
        "peak_used_vram_mib": max(used_vals) if used_vals else None,
        "peak_temp_c": max(temp_vals) if temp_vals else None,
        "avg_gpu_util_pct": round(sum(util_vals) / len(util_vals), 1) if util_vals else None,
        "peak_power_w": max(pwr_vals) if pwr_vals else None,
        "vram_guard_violations": sum(1 for r in rows if not r.get("vram_guard_ok", True)),
        "alert_counts": dict(sorted(alert_counts.items())),
    }


def main(argv: list[str] | None = None) -> int:
    """Standalone CLI entrypoint (`python -m agora_control.rtx_monitor`), Windows & POSIX safe."""
    import argparse
    import sys

    ap = argparse.ArgumentParser(prog="agora-gpu-monitor", description="Hardware-aware GPU (T4 / RTX 2070 SM 7.5) monitor")
    ap.add_argument("--control-root", type=Path, default=None)
    ap.add_argument("--jsonl", type=Path, default=None)
    ap.add_argument("--no-log", action="store_true")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--window", type=int, default=100)
    ap.add_argument("--samples", type=int, default=1)
    ap.add_argument("--interval-s", type=float, default=5.0)
    args = ap.parse_args(argv)
    paths = AgoraPaths.resolve(control_root=args.control_root)
    log_path = args.jsonl or (paths.control_root / DEFAULT_LOG_REL)
    if args.summary:
        sys.stdout.write(json.dumps(summarize_telemetry_jsonl(log_path, window=args.window), indent=2, ensure_ascii=False) + "\n")
        return 0
    last_snap: MonitorSnapshot | None = None
    count = max(1, int(args.samples))
    for idx in range(count):
        last_snap = collect_monitor_snapshot(paths=paths)
        if not args.no_log:
            append_telemetry_jsonl(last_snap, log_path)
        if idx + 1 < count:
            time.sleep(max(0.1, float(args.interval_s)))
    assert last_snap is not None
    sys.stdout.write(json.dumps(asdict(last_snap), indent=2, ensure_ascii=False) + "\n")
    return 2 if last_snap.status == "critical" else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


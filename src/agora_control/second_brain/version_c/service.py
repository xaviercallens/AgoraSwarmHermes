"""Version C Disk-2 Service Inspector & Operational Health Probe for ASH Control Center."""

from __future__ import annotations

import os
from pathlib import Path
import stat
from typing import Any, Callable

from agora_control.config import AgoraPaths, is_protected_path
from agora_control.integrations.lean4_certificate import verify_lean4_certificate
from agora_control.second_brain.version_c.attention_adapter import probe_protected_core
from agora_control.second_brain.version_c.runux_kv_client import (
    RunuxCapabilityError,
    RunuxKvClient,
    resolve_active_spec_sha256,
)

DEFAULT_RUNUX_KV_SOCKET_REL = Path("stores") / "runux_leveldb" / "runux-brain-kv.sock"
DEFAULT_RUNUX_KV_DB_REL = Path("stores") / "runux_leveldb" / "db"
DEFAULT_RUNUX_KV_KEY_REL = Path("stores") / "runux_leveldb" / "cap.key"


def _resolve_socket_path(paths: AgoraPaths, override: Path | None) -> Path:
    if override is not None:
        return override.expanduser()
    env_sock = os.environ.get("AGORA_RUNUX_KV_SOCKET", "").strip()
    if env_sock:
        return Path(env_sock).expanduser()
    return paths.control_root / DEFAULT_RUNUX_KV_SOCKET_REL


def _resolve_key_file(paths: AgoraPaths, override: Path | None) -> Path:
    if override is not None:
        return override.expanduser()
    env_key = os.environ.get("RUNUX_KV_CAP_KEY_FILE", "").strip()
    if env_key:
        return Path(env_key).expanduser()
    return paths.control_root / DEFAULT_RUNUX_KV_KEY_REL


def inspect_version_c_service(
    paths: AgoraPaths,
    *,
    socket_path: Path | None = None,
    cap_key_file: Path | None = None,
    core_lib_path: str | Path | None = None,
    cdll_loader: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Inspect Version C 4-plane runtime readiness on local Linux or GCP T4 Disk-2 without touching VRAM."""
    lean_dir = paths.repo_root / "lean4"
    spec_sha256 = resolve_active_spec_sha256(lean_dir)
    cert_path = lean_dir / "AGORA_SPEC_CERTIFICATE.json"
    cert_valid: bool | None = None
    cert_theorem_count = 0
    if cert_path.is_file():
        vres = verify_lean4_certificate(cert_path, lean_dir)
        cert_valid = bool(vres.valid)
        cert_theorem_count = int(vres.theorems_verified)

    sock = _resolve_socket_path(paths, socket_path)
    key_file = _resolve_key_file(paths, cap_key_file)
    db_dir = paths.control_root / DEFAULT_RUNUX_KV_DB_REL

    sock_blocked, sock_reason = is_protected_path(sock)
    db_blocked, db_reason = is_protected_path(db_dir)
    protected_paths_ok = not sock_blocked and not db_blocked

    kv_info: dict[str, Any] = {
        "socket_path": str(sock),
        "socket_exists": sock.exists(),
        "socket_mode_ok": False,
        "key_file_present": key_file.is_file(),
        "online": False,
        "spec_sha256_match": False,
        "last_nonce": None,
        "backend": "in_process_fallback",
        "error": "",
    }

    if sock.exists():
        try:
            mode = stat.S_IMODE(sock.stat().st_mode)
            kv_info["socket_mode_octal"] = oct(mode)
            kv_info["socket_mode_ok"] = (mode & 0o077) == 0
        except OSError as exc:
            kv_info["error"] = str(exc)

        if key_file.is_file():
            try:
                cap_key = key_file.read_bytes().strip()
                client = RunuxKvClient(sock, cap_key, spec_sha256)
                srv_spec, last_nonce = client.ping()
                kv_info["online"] = True
                kv_info["backend"] = "runux_brain_kv_uds"
                kv_info["server_spec_sha256"] = srv_spec
                kv_info["spec_sha256_match"] = srv_spec == spec_sha256
                kv_info["last_nonce"] = last_nonce
            except (OSError, ValueError, RunuxCapabilityError) as exc:
                kv_info["error"] = str(exc)
        else:
            kv_info["error"] = "RUNUX_KV_CAP_KEY_FILE_MISSING"

    core_info = probe_protected_core(core_lib_path, cdll_loader=cdll_loader)

    return {
        "schema": "agora.version_c.service_status.v1",
        "control_root": str(paths.control_root),
        "db_path": str(db_dir),
        "protected_paths_ok": protected_paths_ok,
        "protected_path_errors": [r for r in (sock_reason, db_reason) if r],
        "lean_spec": {
            "active_spec_sha256": spec_sha256,
            "certificate_present": cert_path.is_file(),
            "certificate_valid": cert_valid,
            "theorem_count": cert_theorem_count,
        },
        "kv_broker": kv_info,
        "attention_core": core_info,
        "vram_budget": {
            "cpu_only_service": True,
            "vram_mib_allocated": 0,
            "cuda_visible_devices": "",
        },
        "ready_for_t4_coexistence": bool(protected_paths_ok and (cert_valid is not False)),
    }

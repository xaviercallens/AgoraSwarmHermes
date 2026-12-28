#!/usr/bin/env bash
# User systemd service for the Version C `runux-brain-kv` single-writer rusty-leveldb UDS broker on GCP T4 Disk-2.
#
#   install_runux_brain_kv_service.sh [--print] [--checkout DIR] [--control-root DIR] [--binary PATH]
#       Print the unit (the default; changes nothing).
#   install_runux_brain_kv_service.sh --install [--checkout DIR] [--control-root DIR] [--binary PATH]
#       Create Disk-2 store dir + 0600 capability key (if absent), write unit, reload, enable, and start.
#
# Coexistence invariants on `socreateai-agora-hermes-node1`:
# - 100% CPU-only (`CUDA_VISIBLE_DEVICES=` empty -> 0 MiB Tesla T4 VRAM).
# - Cgroup-capped (`MemoryMax=256M`, `TasksMax=64`) with strict `UMask=0077` (0600 socket & key).
# - Bound to the active Lean 4 certificate SHA-256 (`lean4/AGORA_SPEC_CERTIFICATE.json`).
# - Refuses any path touching `/opt/hivemind/t4` (Rule R-82).
# - Checks `loginctl show-user "$USER" -p Linger` (`Linger=yes` already enabled on node1).
#
# Environment overrides (useful for tests & ops tuning):
#   RUNUX_BRAIN_KV_MEM / RUNUX_BRAIN_KV_TASKS : cgroup caps (defaults 256M / 64).
#   AGORA_ATTENTION_CORE_LIB                  : optional private `libattention_matter_core.so` path.
#   SYSTEMCTL / LOGINCTL                      : programs to invoke (tests point them at fakes).
set -euo pipefail

MODE="print"
WT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONTROL_ROOT="${AGORA_CONTROL_ROOT:-/mnt/disks/disk-socrateai-local-1/agora_control}"
BINARY="${RUNUX_BRAIN_KV_BIN:-/mnt/disks/disk-socrateai-local-1/bin/runux-brain-kv}"
SPEC_SHA_OVERRIDE="${RUNUX_BRAIN_KV_SPEC_SHA256:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --print) MODE="print"; shift ;;
    --install) MODE="install"; shift ;;
    --checkout) WT="$(cd "$2" && pwd)"; shift 2 ;;
    --control-root) CONTROL_ROOT="$2"; shift 2 ;;
    --binary) BINARY="$2"; shift 2 ;;
    --spec-sha256) SPEC_SHA_OVERRIDE="$2"; shift 2 ;;
    -h|--help) sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "install_runux_brain_kv_service.sh: unknown argument: $1 (--print, --install, --checkout DIR, --control-root DIR, --binary PATH)" >&2; exit 2 ;;
  esac
done

MEM="${RUNUX_BRAIN_KV_MEM:-256M}"
TASKS="${RUNUX_BRAIN_KV_TASKS:-64}"
if ! [[ "${TASKS}" =~ ^[1-9][0-9]*$ && "${MEM}" =~ ^[1-9][0-9]*[KMGT]?$ ]]; then
  echo "install_runux_brain_kv_service.sh: RUNUX_BRAIN_KV_TASKS must be a positive integer and RUNUX_BRAIN_KV_MEM a size like 256M" >&2
  exit 2
fi

for candidate_path in "${CONTROL_ROOT}" "${BINARY}"; do
  if [[ "${candidate_path}" == *"/opt/hivemind/t4"* ]]; then
    echo "install_runux_brain_kv_service.sh: refused protected path matching /opt/hivemind/t4 (Rule R-82)" >&2
    exit 2
  fi
done

STORE_ROOT="${CONTROL_ROOT}/stores/runux_leveldb"
DB_DIR="${STORE_ROOT}/db"
SOCK_PATH="${STORE_ROOT}/runux-brain-kv.sock"
KEY_FILE="${STORE_ROOT}/cap.key"
CERT_FILE="${WT}/lean4/AGORA_SPEC_CERTIFICATE.json"

resolve_spec_sha256() {
  if [[ -n "${SPEC_SHA_OVERRIDE}" ]]; then
    printf '%s' "${SPEC_SHA_OVERRIDE}"
    return 0
  fi
  if [[ -f "${CERT_FILE}" ]]; then
    python3 -c 'import json, sys; d = json.load(open(sys.argv[1], encoding="utf-8")); print(d.get("certificate_sha256", ""))' "${CERT_FILE}"
    return 0
  fi
  echo "install_runux_brain_kv_service.sh: missing ${CERT_FILE} and no --spec-sha256 provided" >&2
  exit 2
}

SPEC_SHA256="$(resolve_spec_sha256)"
if ! [[ "${SPEC_SHA256}" =~ ^[0-9a-fA-F]{64}$ ]]; then
  echo "install_runux_brain_kv_service.sh: resolved spec_sha256 is not 64 hex chars" >&2
  exit 2
fi

SERVICE_NAME="runux-brain-kv.service"

service_unit() {
  cat <<UNIT
[Unit]
Description=Agora Version C RunuX Single-Writer rusty-leveldb UDS Broker (0 MiB VRAM)
Documentation=file://${WT}/docs/VERSION_C_LIGHT_SOVEREIGN_MEMORY_SPEC.md
After=local-fs.target

[Service]
Type=simple
UMask=0077
# Strict 0 MiB GPU footprint so Tesla T4 VRAM stays >= 4,300 MiB free for training/verification.
Environment=CUDA_VISIBLE_DEVICES=
Environment=RUNUX_KV_CAP_KEY_FILE=${KEY_FILE}
ExecStart=${BINARY} --db ${DB_DIR} --socket ${SOCK_PATH} --spec-sha256 ${SPEC_SHA256} --cap-key-file ${KEY_FILE}
MemoryMax=${MEM}
TasksMax=${TASKS}
Nice=5
Restart=on-failure
RestartSec=3
TimeoutStopSec=30

[Install]
WantedBy=default.target
UNIT
}

if [[ "${MODE}" == "print" ]]; then
  echo "# ~/.config/systemd/user/${SERVICE_NAME}"
  service_unit
  echo
  echo "# Client environment exports for agora-ctl / agora-brain-mcp:"
  echo "#   export AGORA_RUNUX_KV_SOCKET=${SOCK_PATH}"
  echo "#   export RUNUX_KV_CAP_KEY_FILE=${KEY_FILE}"
  if [[ -n "${AGORA_ATTENTION_CORE_LIB:-}" ]]; then
    echo "#   export AGORA_ATTENTION_CORE_LIB=${AGORA_ATTENTION_CORE_LIB}"
  fi
  echo "# Nothing was installed. To install: $0 --install"
  exit 0
fi

if [[ ! -x "${BINARY}" ]]; then
  echo "install_runux_brain_kv_service.sh: ${BINARY} is not an executable file" >&2
  exit 2
fi

SYSTEMCTL="${SYSTEMCTL:-systemctl}"
LOGINCTL="${LOGINCTL:-loginctl}"
UNIT_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/systemd/user"
mkdir -p "${UNIT_DIR}" "${DB_DIR}"
chmod 0700 "${STORE_ROOT}" "${DB_DIR}"

if [[ ! -f "${KEY_FILE}" ]]; then
  umask 0077
  python3 -c 'import secrets, sys; open(sys.argv[1], "wb").write(secrets.token_hex(32).encode("ascii"))' "${KEY_FILE}"
  chmod 0600 "${KEY_FILE}"
  echo "generated 0600 capability key at ${KEY_FILE}"
fi

service_unit > "${UNIT_DIR}/${SERVICE_NAME}"
"${SYSTEMCTL}" --user daemon-reload
"${SYSTEMCTL}" --user enable --now "${SERVICE_NAME}"
echo "installed ${UNIT_DIR}/${SERVICE_NAME}; service enabled and started (0 MiB VRAM, MemoryMax=${MEM}, TasksMax=${TASKS})"

LINGER="$("${LOGINCTL}" show-user "$(id -un)" -p Linger 2>/dev/null || true)"
if [[ "${LINGER}" == "Linger=yes" ]]; then
  echo "lingering is enabled (${LINGER}): ${SERVICE_NAME} survives reboot without an active login"
else
  echo "WARNING: lingering is not enabled (${LINGER:-unknown}); enable with: loginctl enable-linger \"\$USER\"" >&2
fi
echo "verify: AGORA_RUNUX_KV_SOCKET=${SOCK_PATH} RUNUX_KV_CAP_KEY_FILE=${KEY_FILE} agora-ctl brain status"

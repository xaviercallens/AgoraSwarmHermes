#!/usr/bin/env bash
# Deferred tmux/cron-safe T4-when-free launcher for the Quantum v2.3.0 & Constructive Lean 4 GPU Campaign.
#
# Coexistence & Safety Guarantees (aligned with PR #17 Honest Ratchet & PR #18 Oncology T4 Waiter):
#   1. Single-instance non-blocking `flock` on Disk 2 (never stacks overlapping runs).
#   2. Respects `~/ops/PAUSE` kill-switch at startup and on every poll iteration.
#   3. Auto-discovers `SocrateAI-Scientific-QuantumComputing` (9 sealed shards = 124 triples in v2.3.0).
#   4. Polls `nvidia-smi`, `gpu_lease.py status` (if present), and `t4_gpu.lock` until
#      `--consecutive-free` consecutive probes show free VRAM >= `--min-free-mib` (default 7800 MiB,
#      preserving >= 4300 MiB free headroom under <= 4800 MiB cap) and GPU utilization <= 15%.
#   5. Exits 75 (EX_TEMPFAIL) if the T4 stays busy until `--wait-hours` (or `--once`).
#   6. Delegates execution to `scripts/run_t4_quantum_and_lean4_gpu_campaign.py` pinned to CPU cores 2-7.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WAIT_HOURS="12"
POLL_SECONDS="60"
CONSECUTIVE_FREE="2"
MIN_FREE_MIB="7800"
ONCE="0"
SKIP_IF_UNCHANGED="1"
STEPS="24"
QUANTUM_REPO=""
WORK_DIR=""
LOCK_FILE=""
LOG_FILE=""
PAUSE_FILE="${HOME}/ops/PAUSE"
EXTRA_ARGS=()

usage() {
  cat <<'EOF'
Usage: run_t4_quantum_when_free.sh [options] [-- extra args for run_t4_quantum_and_lean4_gpu_campaign.py]

Options:
  --wait-hours N          Max hours to poll before exiting 75 (default: 12)
  --poll-seconds N        Seconds between GPU availability probes (default: 60)
  --consecutive-free N    Consecutive free probes required before launch (default: 2)
  --min-free-mib N        Free VRAM floor at admission (default: 7800; preserves >= 4300 MiB headroom)
  --once                  Probe once; exit 75 immediately if busy (cron-friendly)
  --force                 Re-train even if dataset/settings/code fingerprint is unchanged
  --steps N               Number of P0 = I - V_0^T V_0 null-space steps (default: 24)
  --quantum-repo PATH     SocrateAI-Scientific-QuantumComputing checkout path
  --work-dir PATH         Campaign work dir (default: $AGORA_CONTROL_ROOT/quantum_w17_t4)
  --lock-file PATH        Waiter flock path
  --log-file PATH         Optional log file (appended, also echoed to stdout)
  --pause-file PATH       Kill-switch path (default: $HOME/ops/PAUSE)
  -h, --help              Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --wait-hours) WAIT_HOURS="$2"; shift 2 ;;
    --poll-seconds) POLL_SECONDS="$2"; shift 2 ;;
    --consecutive-free) CONSECUTIVE_FREE="$2"; shift 2 ;;
    --min-free-mib) MIN_FREE_MIB="$2"; shift 2 ;;
    --once) ONCE="1"; CONSECUTIVE_FREE="1"; shift ;;
    --force) SKIP_IF_UNCHANGED="0"; shift ;;
    --steps) STEPS="$2"; shift 2 ;;
    --quantum-repo) QUANTUM_REPO="$2"; shift 2 ;;
    --work-dir) WORK_DIR="$2"; shift 2 ;;
    --lock-file) LOCK_FILE="$2"; shift 2 ;;
    --log-file) LOG_FILE="$2"; shift 2 ;;
    --pause-file) PAUSE_FILE="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    --) shift; EXTRA_ARGS+=("$@"); break ;;
    *) EXTRA_ARGS+=("$1"); shift ;;
  esac
done

export AGORA_CONTROL_ROOT="${AGORA_CONTROL_ROOT:-/mnt/disks/disk-socrateai-local-1/agora_control}"
WORK_DIR="${WORK_DIR:-${AGORA_CONTROL_ROOT}/quantum_w17_t4}"
LOCK_FILE="${LOCK_FILE:-${WORK_DIR}/quantum_t4_waiter.lock}"
mkdir -p "${WORK_DIR}" "$(dirname "${LOCK_FILE}")"
if [[ -n "${LOG_FILE}" ]]; then
  mkdir -p "$(dirname "${LOG_FILE}")"
fi

log() {
  local line
  line="$(printf '[%s] [quantum-t4-waiter] %s' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*")"
  printf '%s\n' "${line}"
  if [[ -n "${LOG_FILE}" ]]; then
    printf '%s\n' "${line}" >> "${LOG_FILE}"
  fi
}

if [[ -f "${PAUSE_FILE}" ]]; then
  log "SKIPPED: pause file exists (${PAUSE_FILE})."
  exit 0
fi

exec 9>"${LOCK_FILE}"
if ! flock -n 9; then
  log "SKIPPED: another quantum T4 waiter holds ${LOCK_FILE}."
  exit 0
fi

if [[ -z "${QUANTUM_REPO}" ]]; then
  for cand in \
    "/mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing" \
    "${REPO_ROOT}/../SocrateAI-Scientific-QuantumComputing" \
    "${HOME}/xdev/SocrateAI-Scientific-QuantumComputing" \
    "${HOME}/SocrateAI-Scientific-QuantumComputing"; do
    if [[ -d "${cand}/solvers/quantumlm_loop/shards" ]]; then
      QUANTUM_REPO="${cand}"
      break
    fi
  done
fi

NVIDIA_SMI_BIN="${NVIDIA_SMI_BIN:-nvidia-smi}"
LEASE_SCRIPT="${AGORA_GPU_LEASE_SCRIPT-/mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py}"
T4_LOCK_PATH="${AGORA_T4_LOCK_PATH:-/mnt/disks/disk-socrateai-local-1/hivemind_telemetry/t4_gpu.lock}"
PROBE_REASON=""

probe_t4_free() {
  PROBE_REASON=""
  if ! command -v "${NVIDIA_SMI_BIN}" >/dev/null 2>&1; then
    PROBE_REASON="nvidia-smi_missing"
    return 1
  fi
  local line free_mib used_mib util_pct
  if ! line="$("${NVIDIA_SMI_BIN}" --query-gpu=memory.free,memory.used,utilization.gpu --format=csv,noheader,nounits 2>/dev/null | head -n 1)"; then
    PROBE_REASON="nvidia-smi_failed"
    return 1
  fi
  if [[ -z "${line}" ]]; then
    PROBE_REASON="nvidia-smi_empty"
    return 1
  fi
  IFS=',' read -r free_mib used_mib util_pct <<<"${line}"
  free_mib="$(printf '%s' "${free_mib}" | tr -dc '0-9')"
  util_pct="$(printf '%s' "${util_pct}" | tr -dc '0-9')"
  if [[ -z "${free_mib}" || -z "${util_pct}" ]]; then
    PROBE_REASON="nvidia-smi_unparseable"
    return 1
  fi
  if (( free_mib < MIN_FREE_MIB )); then
    PROBE_REASON="free_mib=${free_mib}<${MIN_FREE_MIB}"
    return 1
  fi
  if (( util_pct > 15 )); then
    PROBE_REASON="util_pct=${util_pct}>15"
    return 1
  fi
  if [[ -n "${LEASE_SCRIPT}" && -f "${LEASE_SCRIPT}" ]]; then
    local st
    st="$(python3 "${LEASE_SCRIPT}" status 2>/dev/null || true)"
    if printf '%s' "${st}" | grep -qiE '"free"[[:space:]]*:[[:space:]]*false|status=held'; then
      PROBE_REASON="gpu_lease_held"
      return 1
    fi
  fi
  if [[ -f "${T4_LOCK_PATH}" ]]; then
    if ! flock -n "${T4_LOCK_PATH}" true 2>/dev/null; then
      PROBE_REASON="t4_gpu_lock_held"
      return 1
    fi
  fi
  PROBE_REASON="free_mib=${free_mib},util_pct=${util_pct}"
  return 0
}

DEADLINE="$(python3 -c "import sys,time; print(int(time.time() + max(0.0, float(sys.argv[1])) * 3600.0))" "${WAIT_HOURS}")"
streak=0
log "Waiting for T4 (min_free_mib=${MIN_FREE_MIB}, streak=${CONSECUTIVE_FREE}, wait_hours=${WAIT_HOURS}, poll_s=${POLL_SECONDS})."

while true; do
  if [[ -f "${PAUSE_FILE}" ]]; then
    log "STOPPED: pause file appeared (${PAUSE_FILE})."
    exit 0
  fi
  if probe_t4_free; then
    streak=$((streak + 1))
    log "T4 probe FREE (${PROBE_REASON}, streak ${streak}/${CONSECUTIVE_FREE})."
    if (( streak >= CONSECUTIVE_FREE )); then
      break
    fi
  else
    streak=0
    log "T4 probe BUSY (${PROBE_REASON})."
  fi
  if [[ "${ONCE}" == "1" ]] || (( $(date +%s) >= DEADLINE )); then
    log "TIMEOUT/ONCE: T4 not free (${PROBE_REASON}); exiting 75 (EX_TEMPFAIL)."
    exit 75
  fi
  sleep "${POLL_SECONDS}"
done

LAUNCH_ARGS=(
  --require-cuda
  --work-dir "${WORK_DIR}"
  --steps "${STEPS}"
  --receipt-out "${WORK_DIR}/receipts/t4_quantum_and_lean4_campaign_receipt.json"
)
if [[ -n "${QUANTUM_REPO}" ]]; then
  LAUNCH_ARGS+=(--quantum-repo-dir "${QUANTUM_REPO}")
fi
if [[ "${SKIP_IF_UNCHANGED}" == "1" ]]; then
  LAUNCH_ARGS+=(--skip-if-unchanged)
fi
if [[ "${#EXTRA_ARGS[@]}" -gt 0 ]]; then
  LAUNCH_ARGS+=("${EXTRA_ARGS[@]}")
fi

export PATH="${HOME}/.elan/bin:${PATH}"
export HF_HOME="${WORK_DIR}/stores/hf_cache"
export TORCH_HOME="${WORK_DIR}/stores/torch_cache"
export PYTORCH_CUDA_ALLOC_CONF="max_split_size_mb:128"
export CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-0}"

CMD=(python3 "${REPO_ROOT}/scripts/run_t4_quantum_and_lean4_gpu_campaign.py" "${LAUNCH_ARGS[@]}")
if command -v taskset >/dev/null 2>&1; then
  CMD=(taskset -c 2-7 "${CMD[@]}")
fi

log "Launching Quantum v2.3.0 T4 campaign (${QUANTUM_REPO:-no_external_quantum_repo})..."
if [[ -n "${LOG_FILE}" ]]; then
  exec bash -c 'exec "$@" >> "$0" 2>&1' "${LOG_FILE}" "${CMD[@]}"
else
  exec "${CMD[@]}"
fi

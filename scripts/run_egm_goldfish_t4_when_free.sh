#!/usr/bin/env bash
# Deferred tmux/cron-safe GCP Tesla T4 waiter for Google Elephant-Goldfish Model (EGM) Independent Verification.
#
# Coexistence & Safety Invariants (aligned with G0, G2, G4, R-82, and run_t4_quantum_when_free.sh):
#   1. Single-instance non-blocking `flock` on Disk 2 (never stacks overlapping verifier runs).
#   2. Respects `~/ops/PAUSE` kill-switch at startup and on every poll cycle.
#   3. Auto-discovers `SocrateAI-Scientific-QuantumComputing` if `--target-repo` is omitted.
#   4. Polls `nvidia-smi`, `gpu_lease.py status`, and `t4_gpu.lock` until `--consecutive-free`
#      probes show free VRAM >= `--min-free-mib` (default 7800 MiB, preserving >= 4300 MiB headroom)
#      and GPU utilization <= 15% (skipped only when `--allow-cpu-dry-run` is explicitly passed).
#   5. Exits 75 (EX_TEMPFAIL) if the T4 stays busy until `--wait-hours` (or `--once`).
#   6. Pins execution to CPU cores 2-7 (`taskset -c 2-7`, leaving core 0 untouched for AutoevolveAI).
#   7. Optional `--autostop-vm` wraps execution with `vm_autostop_guard.sh` on ephemeral Spot VMs (OFF by default).

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WAIT_HOURS="12"
POLL_SECONDS="60"
CONSECUTIVE_FREE="2"
MIN_FREE_MIB="7800"
ONCE="0"
CPU_DRY_RUN="0"
AUTOSTOP_VM="0"
ANY_HOUR="0"
TARGET_REPO=""
PRODUCER_MODEL="gemini-2.5-pro"
VERIFIER_MODEL="qwen2.5-coder:7b"
WORK_DIR=""
LOCK_FILE=""
LOG_FILE=""
PAUSE_FILE="${HOME}/ops/PAUSE"
EXTRA_ARGS=()

usage() {
  cat <<'EOF'
Usage: run_egm_goldfish_t4_when_free.sh [options] [-- extra args for run_egm_goldfish_t4_verifier.py]

Options:
  --target-repo PATH       Read-only target repo to audit (auto-discovers SocrateAI-Scientific-QuantumComputing)
  --producer-model NAME    Producer model to separate from verifier (default: gemini-2.5-pro)
  --verifier-model NAME    Independent Goldfish T4 verifier model (default: qwen2.5-coder:7b)
  --wait-hours N           Max hours to poll before exiting 75 (default: 12)
  --poll-seconds N         Seconds between GPU probes (default: 60)
  --consecutive-free N     Consecutive free probes required before launch (default: 2)
  --min-free-mib N         Free VRAM floor at admission (default: 7800; preserves >= 4300 MiB headroom)
  --once                   Probe once; exit 75 immediately if busy or outside 07-16 UTC window (cron-friendly)
  --any-hour               Override the default 07:00-16:59 UTC daytime T4 window (use only with owner consent)
  --allow-cpu-dry-run      Run deterministic CPU dry-run without waiting for a GPU
  --autostop-vm            Opt-in: invoke vm_autostop_guard.sh on ephemeral Spot VMs ONLY (never on shared node1)
  --work-dir PATH          Disk-2 work dir (default: $AGORA_CONTROL_ROOT/egm_goldfish_verifier)
  --lock-file PATH         Waiter flock path
  --log-file PATH          Optional log file (appended, also echoed to stdout)
  --pause-file PATH        Kill-switch path (default: $HOME/ops/PAUSE)
  -h, --help               Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target-repo) TARGET_REPO="$2"; shift 2 ;;
    --producer-model) PRODUCER_MODEL="$2"; shift 2 ;;
    --verifier-model) VERIFIER_MODEL="$2"; shift 2 ;;
    --wait-hours) WAIT_HOURS="$2"; shift 2 ;;
    --poll-seconds) POLL_SECONDS="$2"; shift 2 ;;
    --consecutive-free) CONSECUTIVE_FREE="$2"; shift 2 ;;
    --min-free-mib) MIN_FREE_MIB="$2"; shift 2 ;;
    --once) ONCE="1"; CONSECUTIVE_FREE="1"; shift ;;
    --any-hour) ANY_HOUR="1"; shift ;;
    --allow-cpu-dry-run) CPU_DRY_RUN="1"; shift ;;
    --autostop-vm) AUTOSTOP_VM="1"; shift ;;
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
export HERMES_HOME="${HERMES_HOME:-${AGORA_CONTROL_ROOT}/hermes_home}"
WORK_DIR="${WORK_DIR:-${AGORA_CONTROL_ROOT}/egm_goldfish_verifier}"
LOCK_FILE="${LOCK_FILE:-${WORK_DIR}/egm_goldfish_t4_waiter.lock}"
mkdir -p "${WORK_DIR}" "$(dirname "${LOCK_FILE}")"
if [[ -n "${LOG_FILE}" ]]; then
  mkdir -p "$(dirname "${LOG_FILE}")"
fi

log() {
  local line
  line="$(printf '[%s] [egm-goldfish-t4] %s' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*")"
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
  log "SKIPPED: another EGM Goldfish T4 waiter holds ${LOCK_FILE}."
  exit 0
fi

if [[ -z "${TARGET_REPO}" ]]; then
  for cand in \
    "/mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing" \
    "${REPO_ROOT}/../SocrateAI-Scientific-QuantumComputing" \
    "${HOME}/xdev/SocrateAI-Scientific-QuantumComputing" \
    "${HOME}/SocrateAI-Scientific-QuantumComputing"; do
    if [[ -d "${cand}/prereg" ]]; then
      TARGET_REPO="${cand}"
      break
    fi
  done
fi

if [[ -z "${TARGET_REPO}" || ! -d "${TARGET_REPO}" ]]; then
  log "ERROR: target repository not found (--target-repo required)."
  exit 2
fi

NVIDIA_SMI_BIN="${NVIDIA_SMI_BIN:-nvidia-smi}"
LEASE_SCRIPT="${AGORA_GPU_LEASE_SCRIPT-/mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py}"
T4_LOCK_PATH="${AGORA_T4_LOCK_PATH:-/mnt/disks/disk-socrateai-local-1/hivemind_telemetry/t4_gpu.lock}"
PROBE_REASON=""

in_daytime_utc_window() {
  if [[ "${ANY_HOUR}" == "1" ]]; then
    return 0
  fi
  local utc_hour
  utc_hour="${EGM_TEST_UTC_HOUR:-$(date -u +%H)}"
  utc_hour="$((10#${utc_hour}))"
  if (( utc_hour < 7 || utc_hour >= 17 )); then
    PROBE_REASON="outside_daytime_utc_window(hour=${utc_hour},allowed=07-16)"
    return 1
  fi
  return 0
}

probe_t4_free() {
  PROBE_REASON=""
  if ! in_daytime_utc_window; then
    return 1
  fi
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
    # PR #27 fix: gpu_lease.py status prints `"free": false` when held.
    if printf '%s' "${st}" | grep -qiE '"free"[[:space:]]*:[[:space:]]*false|"held"[[:space:]]*:[[:space:]]*true|status=held'; then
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

if [[ "${CPU_DRY_RUN}" == "0" ]]; then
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
fi

LAUNCH_ARGS=(
  --target-repo "${TARGET_REPO}"
  --producer-model "${PRODUCER_MODEL}"
  --verifier-model "${VERIFIER_MODEL}"
  --work-dir "${WORK_DIR}"
  --min-free-vram-mib "${MIN_FREE_MIB}"
  --receipt-out "${WORK_DIR}/receipts/egm_goldfish_latest_receipt.json"
)
if [[ "${CPU_DRY_RUN}" == "1" ]]; then
  LAUNCH_ARGS+=(--allow-cpu-dry-run)
  export CUDA_VISIBLE_DEVICES=""
else
  LAUNCH_ARGS+=(--require-cuda)
  export CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-0}"
fi
if [[ "${#EXTRA_ARGS[@]}" -gt 0 ]]; then
  LAUNCH_ARGS+=("${EXTRA_ARGS[@]}")
fi

export HF_HOME="${WORK_DIR}/stores/hf_cache"
export TORCH_HOME="${WORK_DIR}/stores/torch_cache"
export PYTORCH_CUDA_ALLOC_CONF="max_split_size_mb:128"

CMD=(python3 "${REPO_ROOT}/scripts/run_egm_goldfish_t4_verifier.py" "${LAUNCH_ARGS[@]}")
CPU_COUNT="$(nproc 2>/dev/null || echo 1)"
if command -v taskset >/dev/null 2>&1 && (( CPU_COUNT >= 8 )); then
  CMD=(taskset -c 2-7 "${CMD[@]}")
fi

if [[ "${AUTOSTOP_VM}" == "1" && -f "${TARGET_REPO}/scripts/vm_autostop_guard.sh" ]]; then
  log "Wrapping ephemeral Spot T4 run with ${TARGET_REPO}/scripts/vm_autostop_guard.sh (--role gpu)."
  CMD=(bash "${TARGET_REPO}/scripts/vm_autostop_guard.sh" --role gpu -- "${CMD[@]}")
fi

log "Launching Google EGM Goldfish Verifier (target=${TARGET_REPO}, producer=${PRODUCER_MODEL}, verifier=${VERIFIER_MODEL})..."
if [[ -n "${LOG_FILE}" ]]; then
  exec bash -c 'exec "$@" >> "$0" 2>&1' "${LOG_FILE}" "${CMD[@]}"
else
  exec "${CMD[@]}"
fi

#!/usr/bin/env bash
# Deferred tmux/cron-safe launcher for the Oncology NBI T4 campaign.
#
# Written 2026-12-18 by Antigravity / Gemini. Not human-checked.
# Feedback read: REV-2026-12-14-07. Research only; no clinical claim.
#
# Guarantees:
#   1. Single-instance non-blocking `flock` on Disk 2 (never stacks overlapping runs).
#   2. Respects `~/ops/PAUSE` kill-switch at startup and on every poll iteration.
#   3. Optionally executes `phase0_cpu` (0 MiB VRAM) immediately before waiting on T4.
#   4. Polls `nvidia-smi`, `gpu_lease.py status` (if present), and `t4_gpu.lock` until
#      `--consecutive-free` consecutive probes show free VRAM >= `--min-free-mib`
#      and GPU utilization <= 15%.
#   5. Exits 75 (EX_TEMPFAIL) if the T4 stays busy until `--wait-hours` (or `--once`).
#   6. Delegates execution to `scripts/run_t4_oncology_2phase_campaign.sh` so all
#      Elenchus E5, Rule R-82, `gpu_lease.py`, `cellgemma.lock`, BF16-disabled, and
#      SHA-256-sealed receipt guarantees remain enforced.
#   7. Automatically attaches `HiveMind`'s `E_JEPAX_BQ_B2_TRAINING_2026-12-17.json`
#      (PR #1194, `tasks_sha256=c3d6ea49...`, NOT_MET) when present unless
#      `--no-auto-external-b2` is passed, preventing duplicate 4.7 h BioLM B2 runs.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PHASE="phase1"
WITH_PHASE0_CPU="1"
WAIT_HOURS="12"
POLL_SECONDS="60"
CONSECUTIVE_FREE="2"
MIN_FREE_MIB=""
ONCE="0"
FORCE="0"
AUTO_EXTERNAL_B2="1"
LEANLM_HOURS="2.0"
BIOLM_HOURS="4.0"
HIVEMIND_REPO=""
ONCOLOGY_REPO=""
WORK_DIR=""
LOCK_FILE=""
LOG_FILE=""
PAUSE_FILE="${HOME}/ops/PAUSE"
EXTERNAL_B2_RECEIPT=""
EXTERNAL_B2_RESCORE=""
EXTRA_ARGS=()

usage() {
  cat <<'EOF'
Usage: run_t4_oncology_when_free.sh [options] [-- extra args for run_t4_oncology_2phase_campaign.sh]

Options:
  --phase PHASE                phase1 (default), phase0_gpu, phase0, all
  --with-phase0-cpu            Run phase0_cpu (0 MiB VRAM) immediately before waiting (default)
  --skip-phase0-cpu            Skip phase0_cpu and go straight to waiting for T4
  --wait-hours N               Max hours to poll before exiting 75 (default: 12)
  --poll-seconds N             Seconds between GPU availability probes (default: 60)
  --consecutive-free N         Consecutive free probes required before launch (default: 2)
  --min-free-mib N             Free VRAM floor at admission (default: 14360 for phase1/all, 11800 for phase0*)
  --once                       Probe once; exit 75 immediately if busy (cron-friendly)
  --force                      Run even if prior receipt already records phase1 probe as passed
  --external-biolm-b2-receipt  Explicit path to HiveMind BioLM B2 training receipt JSON
  --external-biolm-b2-rescore  Explicit path to HiveMind BioLM B2 rescore JSON
  --no-auto-external-b2        Do not auto-discover HiveMind PR #1194 B2 receipt
  --leanlm-hours N             Hours budget for phase0_cpu (default: 2.0)
  --biolm-hours N              Hours budget for phase0_gpu (default: 4.0)
  --hivemind-repo PATH         HiveMind checkout path
  --oncology-repo PATH         Oncology checkout path
  --work-dir PATH              Campaign work dir (default: $AGORA_CONTROL_ROOT/oncology_t4_campaign)
  --lock-file PATH             Waiter flock path
  --log-file PATH              Optional log file (appended, also echoed to stdout)
  --pause-file PATH            Kill-switch path (default: $HOME/ops/PAUSE)
  -h, --help                   Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --phase) PHASE="$2"; shift 2 ;;
    --with-phase0-cpu) WITH_PHASE0_CPU="1"; shift ;;
    --skip-phase0-cpu) WITH_PHASE0_CPU="0"; shift ;;
    --wait-hours) WAIT_HOURS="$2"; shift 2 ;;
    --poll-seconds) POLL_SECONDS="$2"; shift 2 ;;
    --consecutive-free) CONSECUTIVE_FREE="$2"; shift 2 ;;
    --min-free-mib) MIN_FREE_MIB="$2"; shift 2 ;;
    --once) ONCE="1"; CONSECUTIVE_FREE="1"; shift ;;
    --force) FORCE="1"; shift ;;
    --external-biolm-b2-receipt) EXTERNAL_B2_RECEIPT="$2"; shift 2 ;;
    --external-biolm-b2-rescore) EXTERNAL_B2_RESCORE="$2"; shift 2 ;;
    --no-auto-external-b2) AUTO_EXTERNAL_B2="0"; shift ;;
    --leanlm-hours) LEANLM_HOURS="$2"; shift 2 ;;
    --biolm-hours) BIOLM_HOURS="$2"; shift 2 ;;
    --hivemind-repo) HIVEMIND_REPO="$2"; shift 2 ;;
    --oncology-repo) ONCOLOGY_REPO="$2"; shift 2 ;;
    --work-dir) WORK_DIR="$2"; shift 2 ;;
    --lock-file) LOCK_FILE="$2"; shift 2 ;;
    --log-file) LOG_FILE="$2"; shift 2 ;;
    --pause-file) PAUSE_FILE="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    --) shift; EXTRA_ARGS+=("$@"); break ;;
    *) EXTRA_ARGS+=("$1"); shift ;;
  esac
done

case "${PHASE}" in
  phase1|phase0_gpu|phase0|all) ;;
  *) echo "ERROR: unsupported --phase '${PHASE}' (expected phase1|phase0_gpu|phase0|all)" >&2; exit 2 ;;
esac

if [[ -z "${MIN_FREE_MIB}" ]]; then
  if [[ "${PHASE}" == "phase1" || "${PHASE}" == "all" ]]; then
    MIN_FREE_MIB="14360"
  else
    MIN_FREE_MIB="11800"
  fi
fi

export AGORA_CONTROL_ROOT="${AGORA_CONTROL_ROOT:-/mnt/disks/disk-socrateai-local-1/agora_control}"
WORK_DIR="${WORK_DIR:-${AGORA_CONTROL_ROOT}/oncology_t4_campaign}"
LOCK_FILE="${LOCK_FILE:-${WORK_DIR}/oncology_t4_waiter.lock}"
mkdir -p "${WORK_DIR}" "$(dirname "${LOCK_FILE}")"
if [[ -n "${LOG_FILE}" ]]; then
  mkdir -p "$(dirname "${LOG_FILE}")"
fi

log() {
  local line
  line="$(printf '[%s] [onco-t4-waiter] %s' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*")"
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
  log "SKIPPED: another oncology T4 waiter holds ${LOCK_FILE}."
  exit 0
fi

if [[ -z "${HIVEMIND_REPO}" ]]; then
  for cand in \
    "/mnt/disks/disk-socrateai-local-1/HiveMind" \
    "${REPO_ROOT}/../HiveMind" \
    "${HOME}/xdev/HiveMind" \
    "${HOME}/HiveMind"; do
    if [[ -f "${cand}/scripts/run_t4_benchmark_queue.py" ]]; then
      HIVEMIND_REPO="${cand}"
      break
    fi
  done
fi

if [[ "${AUTO_EXTERNAL_B2}" == "1" && -z "${EXTERNAL_B2_RECEIPT}" && -n "${HIVEMIND_REPO}" ]]; then
  cand_tr="${HIVEMIND_REPO}/artifacts/experiments/E_JEPAX_BQ_B2_TRAINING_2026-12-17.json"
  cand_rs="${HIVEMIND_REPO}/artifacts/experiments/E_JEPAX_BQ_B2_RESCORE_BIO_2026-12-17.json"
  if [[ -f "${cand_tr}" ]]; then
    EXTERNAL_B2_RECEIPT="${cand_tr}"
    log "Auto-detected external HiveMind BioLM B2 training receipt: ${EXTERNAL_B2_RECEIPT}"
    if [[ -z "${EXTERNAL_B2_RESCORE}" && -f "${cand_rs}" ]]; then
      EXTERNAL_B2_RESCORE="${cand_rs}"
    fi
  fi
fi

RECEIPT_PATH="${WORK_DIR}/oncology_t4_campaign_receipt.json"
if [[ "${FORCE}" != "1" && "${PHASE}" == "phase1" && -f "${RECEIPT_PATH}" ]]; then
  if python3 -c "import json,sys; d=json.load(open(sys.argv[1],encoding='utf-8')); sys.exit(0 if 'phase1_cellgemma_latent_probe_t4' in d.get('passed_step_ids',[]) else 1)" "${RECEIPT_PATH}" 2>/dev/null; then
    log "DONE: phase1_cellgemma_latent_probe_t4 already passed in ${RECEIPT_PATH} (pass --force to re-run)."
    exit 0
  fi
fi

COMMON_ARGS=(--work-dir "${WORK_DIR}")
if [[ -n "${HIVEMIND_REPO}" ]]; then
  COMMON_ARGS+=(--hivemind-repo "${HIVEMIND_REPO}")
fi
if [[ -n "${ONCOLOGY_REPO}" ]]; then
  COMMON_ARGS+=(--oncology-repo "${ONCOLOGY_REPO}")
fi
if [[ -n "${EXTERNAL_B2_RECEIPT}" ]]; then
  COMMON_ARGS+=(--external-biolm-b2-receipt "${EXTERNAL_B2_RECEIPT}")
fi
if [[ -n "${EXTERNAL_B2_RESCORE}" ]]; then
  COMMON_ARGS+=(--external-biolm-b2-rescore "${EXTERNAL_B2_RESCORE}")
fi

LAUNCHER="${REPO_ROOT}/scripts/run_t4_oncology_2phase_campaign.sh"

if [[ "${WITH_PHASE0_CPU}" == "1" ]]; then
  log "Running phase0_cpu immediately (0 MiB VRAM, budget=${LEANLM_HOURS}h)..."
  set +e
  if [[ -n "${LOG_FILE}" ]]; then
    CUDA_VISIBLE_DEVICES="" AGORA_CONTROL_ROOT="$(dirname "${WORK_DIR}")" \
      bash "${LAUNCHER}" --mode execute --phase phase0_cpu --leanlm-hours "${LEANLM_HOURS}" "${COMMON_ARGS[@]}" \
      >> "${LOG_FILE}" 2>&1
    cpu_rc=$?
  else
    CUDA_VISIBLE_DEVICES="" AGORA_CONTROL_ROOT="$(dirname "${WORK_DIR}")" \
      bash "${LAUNCHER}" --mode execute --phase phase0_cpu --leanlm-hours "${LEANLM_HOURS}" "${COMMON_ARGS[@]}"
    cpu_rc=$?
  fi
  set -e
  log "phase0_cpu finished with rc=${cpu_rc} (continuing to wait for T4)."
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
log "Waiting for T4 (phase=${PHASE}, min_free_mib=${MIN_FREE_MIB}, streak=${CONSECUTIVE_FREE}, wait_hours=${WAIT_HOURS}, poll_s=${POLL_SECONDS})."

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
    if (( streak > 0 )); then
      log "T4 probe BUSY (${PROBE_REASON}); resetting streak."
    else
      log "T4 probe BUSY (${PROBE_REASON})."
    fi
    streak=0
  fi
  if [[ "${ONCE}" == "1" ]] || (( $(date +%s) >= DEADLINE )); then
    log "TIMEOUT/ONCE: T4 not free (${PROBE_REASON}); exiting 75 (EX_TEMPFAIL)."
    exit 75
  fi
  sleep "${POLL_SECONDS}"
done

LAUNCH_ARGS=(
  --mode execute
  --phase "${PHASE}"
  --biolm-hours "${BIOLM_HOURS}"
  --leanlm-hours "${LEANLM_HOURS}"
  "${COMMON_ARGS[@]}"
)
if [[ -f "${RECEIPT_PATH}" ]]; then
  LAUNCH_ARGS+=(--prior-receipt "${RECEIPT_PATH}")
fi
if [[ "${#EXTRA_ARGS[@]}" -gt 0 ]]; then
  LAUNCH_ARGS+=("${EXTRA_ARGS[@]}")
fi

log "Launching ${LAUNCHER} (phase=${PHASE})..."
if [[ -n "${LOG_FILE}" ]]; then
  exec bash -c 'exec "$@" >> "$0" 2>&1' "${LOG_FILE}" \
    env AGORA_CONTROL_ROOT="$(dirname "${WORK_DIR}")" bash "${LAUNCHER}" "${LAUNCH_ARGS[@]}"
else
  exec env AGORA_CONTROL_ROOT="$(dirname "${WORK_DIR}")" bash "${LAUNCHER}" "${LAUNCH_ARGS[@]}"
fi

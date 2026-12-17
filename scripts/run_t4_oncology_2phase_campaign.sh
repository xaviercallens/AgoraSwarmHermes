#!/usr/bin/env bash
# Turnkey GCP Tesla T4 launcher for the Oncology NBI two-phase campaign.
#
# Written 2026-12-17 by Antigravity / Gemini. Not human-checked.
# Feedback read: REV-2026-12-14-07. Research only; no clinical claim.
#
# Sequence (owner decision 2026-12-17, workflows/oncology_t4_gpu_demand_manifest.yaml):
#   Phase 0: JEPA-BioLM B2 T4 queue (>= 11,800 MiB free start, >= 4,300 MiB headroom)
#            + CPU-only JEPA-LeanLM 41-task test_ext bench + Oncology NBI audit
#   Phase 1: Option A CellGemma 16-bit under exclusive gpu_lease.py + cellgemma.lock
#            (Theorem 5.2) + 1,000 MiB waiver (--approve-phase1-waiver), AFTER Phase 0
#   Phase 2: Option B >= 24 GiB Spot GPU (deferred; never auto-provisioned here)

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="check"
PHASE="phase0"
AUTO_POWEROFF_EPHEMERAL="0"
HIVEMIND_REPO=""
ONCOLOGY_REPO=""
EXTRA_ARGS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode) MODE="$2"; shift 2 ;;
    --phase) PHASE="$2"; shift 2 ;;
    --hivemind-repo) HIVEMIND_REPO="$2"; shift 2 ;;
    --oncology-repo) ONCOLOGY_REPO="$2"; shift 2 ;;
    --auto-poweroff-ephemeral) AUTO_POWEROFF_EPHEMERAL="1"; shift ;;
    *) EXTRA_ARGS+=("$1"); shift ;;
  esac
done

export AGORA_CONTROL_ROOT="${AGORA_CONTROL_ROOT:-/mnt/disks/disk-socrateai-local-1/agora_control}"
export HF_HOME="${HF_HOME:-${AGORA_CONTROL_ROOT}/cache/huggingface}"
export TORCH_HOME="${TORCH_HOME:-${AGORA_CONTROL_ROOT}/cache/torch}"
export TMPDIR="${TMPDIR:-${AGORA_CONTROL_ROOT}/tmp}"
mkdir -p "${HF_HOME}" "${TORCH_HOME}" "${TMPDIR}"

cleanup_on_exit() {
  local rc=$?
  if [[ "${AUTO_POWEROFF_EPHEMERAL}" == "1" ]]; then
    echo "INFO: --auto-poweroff-ephemeral enabled; scheduling shutdown in 1 minute (rc=${rc})."
    sudo shutdown -P +1 "AgoraSwarmHermes Oncology T4 campaign complete" || true
  fi
  exit "${rc}"
}
trap cleanup_on_exit EXIT INT TERM

TASKSET_PREFIX=()
if command -v taskset >/dev/null 2>&1 && [[ "$(nproc)" -ge 8 ]]; then
  TASKSET_PREFIX=(taskset -c 2-7)
fi

PY_BIN="python3"
if [[ -x "${REPO_ROOT}/.venv/bin/python" ]]; then
  PY_BIN="${REPO_ROOT}/.venv/bin/python"
fi

ML_PY_BIN="${PY_BIN}"
if [[ -x "/mnt/disks/disk-socrateai-local-1/offload_from_boot/autoevolve-venv/bin/python3.11" ]]; then
  ML_PY_BIN="/mnt/disks/disk-socrateai-local-1/offload_from_boot/autoevolve-venv/bin/python3.11"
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

if [[ -z "${ONCOLOGY_REPO}" ]]; then
  for cand in \
    "/mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-Oncology-Epigenetics" \
    "${REPO_ROOT}/../SocrateAI-Scientific-Oncology-Epigenetics" \
    "${HOME}/xdev/SocrateAI-Scientific-Oncology-Epigenetics" \
    "${HOME}/SocrateAI-Scientific-Oncology-Epigenetics"; do
    if [[ -f "${cand}/sim/nbi_architecture.py" ]]; then
      ONCOLOGY_REPO="${cand}"
      break
    fi
  done
fi

echo "=== [1/2] AgoraSwarmHermes Elenchus Ratchet & Lean 4 Certificate Preflight ==="
PYTHONPATH="${REPO_ROOT}/src" CUDA_VISIBLE_DEVICES="" "${TASKSET_PREFIX[@]}" "${PY_BIN}" -m agora_control.cli ratchet --all >/dev/null
PYTHONPATH="${REPO_ROOT}/src" CUDA_VISIBLE_DEVICES="" "${TASKSET_PREFIX[@]}" "${PY_BIN}" -m agora_control.cli lean-cert-verify >/dev/null

echo "=== [2/2] Running Oncology NBI T4 Campaign (mode=${MODE}, phase=${PHASE}) ==="
CMD_ARGS=(
  --mode "${MODE}"
  --phase "${PHASE}"
  --work-dir "${AGORA_CONTROL_ROOT}/oncology_t4_campaign"
  --python-bin "${PY_BIN}"
  --ml-python-bin "${ML_PY_BIN}"
)
if [[ -n "${HIVEMIND_REPO}" ]]; then
  CMD_ARGS+=(--hivemind-repo "${HIVEMIND_REPO}")
fi
if [[ -n "${ONCOLOGY_REPO}" ]]; then
  CMD_ARGS+=(--oncology-repo "${ONCOLOGY_REPO}")
fi
if [[ "${#EXTRA_ARGS[@]}" -gt 0 ]]; then
  CMD_ARGS+=("${EXTRA_ARGS[@]}")
fi

PYTHONPATH="${REPO_ROOT}/src" "${TASKSET_PREFIX[@]}" "${PY_BIN}" \
  "${REPO_ROOT}/scripts/run_t4_oncology_2phase_campaign.py" "${CMD_ARGS[@]}"

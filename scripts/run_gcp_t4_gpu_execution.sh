#!/usr/bin/env bash
# Runner for `agora-ctl t4-exec` on a free Tesla T4: the P0 null-space proxy step.
#
# What runs: per job family, a 2,048-parameter adapter (B 64x16, A 16x64) trained on 64-dim hashed
# character-trigram features. No base model is loaded, no quantization is applied, no ratchet is evaluated.
#
# Guards (AgoraSwarmHermes AGENTS.md & AgoraSpec/HardwareFinOpsNightly.lean):
#   - Disk-2 storage offload (`/mnt/disks/disk-socrateai-local-1/agora_control/`) for caches & checkpoints
#   - Live Tesla T4 VRAM headroom check (admission threshold per job; `>= 4,300 MiB` free preserved)
#   - Exclusive `gpu_lease.py` / Disk-2 lockfile acquisition & `EXIT / INT / TERM` release
#   - CUDA required: without torch CUDA in the ML interpreter the job is `not_run` (exit 2), never a CPU `pass`
#   - FP16 autocast + GradScaler on Turing `SM 7.5` (`BF16` disabled)
#   - Each run writes a new receipt under `nightly/receipts/t4_exec/` (never overwritten)
#   - Optional `--auto-poweroff-ephemeral` ONLY for disposable Spot T4 VMs (never shuts down persistent host by default)
#
# `--with-full-quantumlm-7b` was removed (26 Dec 2026): it ran the QuantumComputing GPU suite without
# `--with-hf-nf4`, so it trained no LLM at all. Run that repository's script directly when an LLM run is wanted.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
JOB_TARGET="all"
STEPS="32"
AUTO_POWEROFF_EPHEMERAL="0"
QUANTUM_REPO=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --job)
      JOB_TARGET="$2"
      shift 2
      ;;
    --steps)
      STEPS="$2"
      shift 2
      ;;
    --quantum-repo)
      QUANTUM_REPO="$2"
      shift 2
      ;;
    --with-full-quantumlm-7b)
      echo "ERROR: --with-full-quantumlm-7b was removed: it never trained a 7B model (the chained script ran without --with-hf-nf4)." >&2
      echo "       Run SocrateAI-Scientific-QuantumComputing/scripts/run_agora_t4_quantum_pr.sh --with-hf-nf4 directly for an LLM run." >&2
      exit 2
      ;;
    --auto-poweroff-ephemeral)
      AUTO_POWEROFF_EPHEMERAL="1"
      shift
      ;;
    *)
      echo "Usage: $0 [--job all|jepa_x|gwaya|gwen|quantumlm|biolm] [--steps 32] [--quantum-repo PATH] [--auto-poweroff-ephemeral]" >&2
      exit 2
      ;;
  esac
done

if [[ -d "/mnt/disks/disk-socrateai-local-1" ]]; then
  export AGORA_CONTROL_ROOT="${AGORA_CONTROL_ROOT:-/mnt/disks/disk-socrateai-local-1/agora_control}"
elif [[ -d "/mnt/data" ]]; then
  export AGORA_CONTROL_ROOT="${AGORA_CONTROL_ROOT:-/mnt/data/agora_control}"
else
  export AGORA_CONTROL_ROOT="${AGORA_CONTROL_ROOT:-$HOME/.local/share/agora_control}"
fi

mkdir -p "${AGORA_CONTROL_ROOT}/stores/hf_cache" \
         "${AGORA_CONTROL_ROOT}/stores/torch_cache" \
         "${AGORA_CONTROL_ROOT}/nightly/receipts" \
         "${AGORA_CONTROL_ROOT}/logs"

export HF_HOME="${AGORA_CONTROL_ROOT}/stores/hf_cache"
export TORCH_HOME="${AGORA_CONTROL_ROOT}/stores/torch_cache"
export CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-0}"
export PYTORCH_CUDA_ALLOC_CONF="max_split_size_mb:128"

cleanup_on_exit() {
  local rc=$?
  echo "[Agora T4 Runner] Finalizing GPU session (rc=${rc})..."
  if command -v nvidia-smi >/dev/null 2>&1; then
    nvidia-smi --query-gpu=name,memory.used,memory.free --format=csv || true
  fi
  if [[ "${AUTO_POWEROFF_EPHEMERAL}" == "1" ]]; then
    echo "[Agora T4 Runner] --auto-poweroff-ephemeral active: powering off ephemeral Spot T4 VM..."
    sudo shutdown -P +1 "AgoraSwarmHermes ephemeral Spot T4 training complete" || true
  fi
  exit "${rc}"
}
trap cleanup_on_exit EXIT INT TERM

# Pin away from CPU core 0 when >= 8 logical cores are present (AgoraSwarmHermes coexistence rule)
TASKSET_PREFIX=()
if command -v taskset >/dev/null 2>&1 && [[ "$(nproc)" -ge 8 ]]; then
  TASKSET_PREFIX=(taskset -c 2-7)
fi

echo "=== [1/4] AgoraSwarmHermes Pre-Flight Elenchus Ratchet & T4 Headroom Probe ==="
if [[ -x "${REPO_ROOT}/.venv/bin/python" ]]; then
  PY_BIN="${REPO_ROOT}/.venv/bin/python"
else
  PY_BIN="python3"
fi

# Prefer CUDA-enabled PyTorch virtualenv for live GPU execution step [3/4] when present on Disk 2
ML_PY_BIN="${PY_BIN}"
if [[ -x "/mnt/disks/disk-socrateai-local-1/offload_from_boot/autoevolve-venv/bin/python3.11" ]]; then
  ML_PY_BIN="/mnt/disks/disk-socrateai-local-1/offload_from_boot/autoevolve-venv/bin/python3.11"
fi

PYTHONPATH="${REPO_ROOT}/src" CUDA_VISIBLE_DEVICES="" "${TASKSET_PREFIX[@]}" "${PY_BIN}" -m agora_control.cli ratchet --all >/dev/null
PYTHONPATH="${REPO_ROOT}/src" CUDA_VISIBLE_DEVICES="" "${TASKSET_PREFIX[@]}" "${PY_BIN}" -m agora_control.cli lean-cert-verify >/dev/null
PYTHONPATH="${REPO_ROOT}/src" "${TASKSET_PREFIX[@]}" "${PY_BIN}" -m agora_control.cli t4-exec --mode check

# Auto-locate SocrateAI-Scientific-QuantumComputing if not explicitly passed
if [[ -z "${QUANTUM_REPO}" ]]; then
  for cand in \
    "/mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing" \
    "${HOME}/xdev/SocrateAI-Scientific-QuantumComputing" \
    "${HOME}/SocrateAI-Scientific-QuantumComputing"; do
    if [[ -d "${cand}/solvers/quantumlm_loop" ]]; then
      QUANTUM_REPO="${cand}"
      break
    fi
  done
fi

echo "=== [2/4] Emitting Disk-2 T4 Execution Plan (job=${JOB_TARGET}) ==="
PLAN_ARGS=(--mode plan --job "${JOB_TARGET}")
if [[ -n "${QUANTUM_REPO}" ]]; then
  PLAN_ARGS+=(--quantum-repo "${QUANTUM_REPO}")
fi
PYTHONPATH="${REPO_ROOT}/src" "${TASKSET_PREFIX[@]}" "${PY_BIN}" -m agora_control.cli t4-exec "${PLAN_ARGS[@]}"

echo "=== [3/4] Executing the P0 null-space proxy step on the free Tesla T4 (CUDA required) ==="
EXEC_ARGS=(--mode execute --job "${JOB_TARGET}" --steps "${STEPS}")
if [[ -n "${QUANTUM_REPO}" ]]; then
  EXEC_ARGS+=(--quantum-repo "${QUANTUM_REPO}")
fi
PYTHONPATH="${REPO_ROOT}/src" "${TASKSET_PREFIX[@]}" "${ML_PY_BIN}" -m agora_control.cli t4-exec "${EXEC_ARGS[@]}"

echo "=== [4/4] Done: this run's receipt is the newest file in ${AGORA_CONTROL_ROOT}/nightly/receipts/t4_exec/ (path also in the JSON above) ==="

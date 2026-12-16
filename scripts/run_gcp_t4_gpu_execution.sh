#!/usr/bin/env bash
# Turnkey GPU Execution Runner for AgoraSwarmHermes When the GCP Tesla T4 Is Free.
#
# Enforces all AgoraSwarmHermes AGENTS.md & AgoraSpec/HardwareFinOpsNightly.lean guards:
#   - Disk-2 storage offload (`/mnt/disks/disk-socrateai-local-1/agora_control/`) for HF/Torch caches & checkpoints
#   - Live Tesla T4 VRAM headroom check (`>= 6,200 MiB` free at admission; `>= 4,300 MiB` free preserved)
#   - Exclusive `gpu_lease.py` / Disk-2 lockfile acquisition & `EXIT / INT / TERM` release
#   - Turing `SM 7.5` `NF4 + FP16 GradScaler` precision discipline (`BF16` disabled)
#   - Optional chaining of full 7B `JEPA-QuantumLM` `ker(V_0)` NF4+FP16 overnight training
#     from `SocrateAI-Scientific-QuantumComputing` (`--with-full-quantumlm-7b`)
#   - Optional `--auto-poweroff-ephemeral` ONLY for disposable Spot T4 VMs (never shuts down persistent host by default)

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
JOB_TARGET="all"
STEPS="32"
WITH_FULL_QUANTUMLM_7B="0"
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
      WITH_FULL_QUANTUMLM_7B="1"
      shift
      ;;
    --auto-poweroff-ephemeral)
      AUTO_POWEROFF_EPHEMERAL="1"
      shift
      ;;
    *)
      echo "Usage: $0 [--job all|jepa_x|gwaya|gwen|quantumlm] [--steps 32] [--quantum-repo PATH] [--with-full-quantumlm-7b] [--auto-poweroff-ephemeral]" >&2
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

echo "=== [3/4] Executing P0 Null-Space LoRA + Verifier-Reward RL on Free GCP Tesla T4 ==="
EXEC_ARGS=(--mode execute --job "${JOB_TARGET}" --steps "${STEPS}")
if [[ -n "${QUANTUM_REPO}" ]]; then
  EXEC_ARGS+=(--quantum-repo "${QUANTUM_REPO}")
fi
PYTHONPATH="${REPO_ROOT}/src" "${TASKSET_PREFIX[@]}" "${ML_PY_BIN}" -m agora_control.cli t4-exec "${EXEC_ARGS[@]}"

if [[ "${WITH_FULL_QUANTUMLM_7B}" == "1" ]]; then
  echo "=== [4/4] Chaining Coexistence-Safe NF4+FP16 ker(V_0) JEPA-QuantumLM Training & Honest AUROC Gate ==="
  if [[ -z "${QUANTUM_REPO}" || ! -f "${QUANTUM_REPO}/scripts/run_agora_t4_quantum_pr.sh" ]]; then
    echo "ERROR: SocrateAI-Scientific-QuantumComputing (Wave 8 PR #11) not found; clone it to Disk 2 or pass --quantum-repo." >&2
    exit 2
  fi
  "${TASKSET_PREFIX[@]}" "${QUANTUM_REPO}/scripts/run_agora_t4_quantum_pr.sh" \
    --out-dir "${AGORA_CONTROL_ROOT}/nightly/t4_checkpoints/jepa_quantumlm_t4"
else
  echo "=== [4/4] GPU Execution Complete — Sealed Receipt at ${AGORA_CONTROL_ROOT}/nightly/receipts/t4_gpu_execution_receipt.json ==="
fi

#!/usr/bin/env bash
# Unattended Nocturnal Dream REM & Daily P0-NullSpace LoRA / GRPO / DPO Post-Training Runner.
#
# Guarantees:
#   1. Single-instance non-blocking `flock` on Disk 2 (never stacks overlapping cron jobs).
#   2. Respects `~/ops/PAUSE` kill-switch.
#   3. Pins CPU affinity to cores `2-7` (`taskset -c 2-7`) so CPU core `0` (Lean builds) is untouched.
#   4. Enforces Disk-2 `TMPDIR`, `TORCH_HOME`, and `HF_HUB_OFFLINE=1` (`0` bytes written to `/dev/root`).
#   5. Preserves active Ollama sessions (e.g. Leech M4 until 06:30 UTC) and `>= 4,300 MiB` free VRAM on T4,
#      automatically falling back to CPU when Ollama is loaded or T4 VRAM headroom is busy.
set -euo pipefail

MODE="${1:-full-posttrain}"
DEVICE="${2:-auto}"
STEPS="${3:-14}"

DISK2_ROOT="/mnt/disks/disk-socrateai-local-1/agora_control"
REPO_ROOT="${DISK2_ROOT}/repo"
VENV_PYTHON="${REPO_ROOT}/.venv/bin/python"
LOG_DIR="${DISK2_ROOT}/logs"
TMP_DIR="${DISK2_ROOT}/tmp"
LOCK_FILE="${DISK2_ROOT}/nightly/agora_dream_posttrain.lock"

mkdir -p "${LOG_DIR}" "${TMP_DIR}" "${DISK2_ROOT}/nightly"

if [[ -f "${HOME}/ops/PAUSE" ]]; then
  printf '[%s] SKIPPED: %s/ops/PAUSE exists.\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${HOME}" >> "${LOG_DIR}/daily_dream_posttrain.log"
  exit 0
fi

export PATH="/usr/local/bin:/usr/bin:/bin:${HOME}/.elan/bin:${PATH}"
export TMPDIR="${TMP_DIR}"
export TORCH_HOME="${TMP_DIR}/torch_cache"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export TOKENIZERS_PARALLELISM=false

exec 9>"${LOCK_FILE}"
if ! flock -n 9; then
  printf '[%s] SKIPPED: another agora_dream_posttrain instance holds %s.\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${LOCK_FILE}" >> "${LOG_DIR}/daily_dream_posttrain.log"
  exit 0
fi

printf '[%s] START mode=%s device=%s steps=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${MODE}" "${DEVICE}" "${STEPS}" >> "${LOG_DIR}/daily_dream_posttrain.log"

taskset -c 2-7 "${VENV_PYTHON}" "${REPO_ROOT}/scripts/run_daily_dream_posttraining.py" \
  --mode "${MODE}" \
  --device "${DEVICE}" \
  --steps "${STEPS}" \
  >> "${LOG_DIR}/daily_dream_posttrain.log" 2>&1

RC=$?
printf '[%s] DONE mode=%s rc=%d\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${MODE}" "${RC}" >> "${LOG_DIR}/daily_dream_posttrain.log"
exit "${RC}"

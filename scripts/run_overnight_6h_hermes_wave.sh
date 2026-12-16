#!/usr/bin/env bash
# Periodic Zero-VRAM Overnight Hermes 10-Repo Campaign Auditor & Dream Corpus Refresher.
#
# Scheduled inside the 6-hour nocturnal window (00:30, 02:00, 03:30 UTC) ahead of the
# 04:45 UTC REM Consolidation and 05:00 UTC Night Dream P0-LoRA / GRPO / DPO Post-Training:
#   - Respects ~/ops/PAUSE, flock single-instance lock, and taskset -c 2-7 (core 0 untouched).
#   - Refreshes Redis STM & Disk-2 Dream expansion datasets (`--skip-gpu-eval` -> 0 MiB VRAM).
#   - Checks open PR health across all 10 older repos + Quantum PR #11 and logs status on Disk 2.
set -euo pipefail

DISK2_ROOT="/mnt/disks/disk-socrateai-local-1/agora_control"
REPO_ROOT="${DISK2_ROOT}/repo"
LOG_FILE="${DISK2_ROOT}/logs/overnight_6h_hermes_waves.log"
LOCK_FILE="${DISK2_ROOT}/nightly/overnight_6h_hermes.lock"

mkdir -p "${DISK2_ROOT}/logs" "${DISK2_ROOT}/nightly"
if [[ -f "${HOME}/ops/PAUSE" ]]; then
  exit 0
fi

exec 9>"${LOCK_FILE}"
if ! flock -n 9; then
  exit 0
fi

export PATH="/usr/local/bin:/usr/bin:/bin:${HOME}/.elan/bin:${PATH}"
export TMPDIR="${DISK2_ROOT}/tmp"
mkdir -p "${TMPDIR}"

{
  printf '[%s] === HERMES 6H WAVE START ===\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  taskset -c 2-7 "${REPO_ROOT}/.venv/bin/python" \
    "${REPO_ROOT}/scripts/build_10repo_dream_corpus_and_honest_auroc.py" \
    --skip-gpu-eval \
    --out "${DISK2_ROOT}/nightly/overnight_wave_harvest_latest.json" >/dev/null
  printf '[%s] Dream harvest refreshed cleanly (0 MiB VRAM).\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  for repo in \
    xaviercallens/rusty-SUNDIALS \
    xaviercallens/rust-linux-mini-kernel \
    xaviercallens/rusty-Fenris-CMRR \
    xaviercallens/SocrateAI-Lean-Lib \
    xaviercallens/SocrateAI-Scientific-DualScaleSimulator \
    xaviercallens/SocrateAI-Scientific-Agora-LeanMaster \
    xaviercallens/SocrateAI-Scientific-Genetic \
    xaviercallens/SocrateAI-Scientific-MechanicaFluidorum \
    xaviercallens/SocrateAI-Scientific-CondensedMatterTheory \
    xaviercallens/SocrateAI-Scientific-QuantumFluids \
    xaviercallens/SocrateAI-Scientific-QuantumComputing; do
    cnt="$(gh pr list -R "${repo}" --state open --json number --jq 'length' 2>/dev/null || echo '?')"
    printf '  - %s: open_prs=%s\n' "${repo}" "${cnt}"
  done
  printf '[%s] === HERMES 6H WAVE DONE ===\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
} >> "${LOG_FILE}" 2>&1

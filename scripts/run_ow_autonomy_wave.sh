#!/usr/bin/env bash
# Launch one open-weight autonomy wave with an ALLOWLISTED environment (env -i):
# no ANTHROPIC/OPENAI/GEMINI/OPENROUTER/... variable can reach the job.
# Usage: run_ow_autonomy_wave.sh <wave 1|2|3> [NIGHT=YYYYMMDD] [extra args for the wave subcommand]
# Stop everything: touch ~/ops/PAUSE  (checked here, at wave start and before every attempt)
set -euo pipefail
WAVE="$1"; shift
NIGHT="${1:-$(date -u +%Y%m%d)}"; [[ $# -gt 0 ]] && shift
WT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AC="/mnt/disks/disk-socrateai-local-1/agora_control"
RUN_DIR="${AC}/verified_runs/ow_autonomy_${NIGHT}"
PY="${AC}/repo/.venv/bin/python"
mkdir -p "${RUN_DIR}/logs" "${AC}/tmp"
if [[ -f "${HOME}/ops/PAUSE" ]]; then
  echo "[$(date -u +%FT%TZ)] ~/ops/PAUSE present: wave ${WAVE} not started" >> "${RUN_DIR}/logs/wave${WAVE}.log"
  exit 0
fi
exec env -i HOME="${HOME}" USER="$(id -un)" LANG=C.UTF-8 TZ=UTC \
  PATH="/usr/local/bin:/usr/bin:/bin:${HOME}/.cargo/bin" TMPDIR="${AC}/tmp" \
  XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" \
  taskset -c 2-7 "${PY}" -I "${WT}/scripts/run_ow_autonomy_wave.py" wave \
    --wave "${WAVE}" --night "${NIGHT}" --run-dir "${RUN_DIR}" "$@" \
  >> "${RUN_DIR}/logs/wave${WAVE}.log" 2>&1

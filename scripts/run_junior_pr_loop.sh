#!/usr/bin/env bash
# Launch one step of the guided junior PR loop with an ALLOWLISTED environment (env -i):
# no ANTHROPIC/OPENAI/GEMINI/OPENROUTER/... variable can reach the job.
# Usage: run_junior_pr_loop.sh <subcommand> [arguments of scripts/run_junior_pr_loop.py]
#   JUNIOR_LOOP_CPUS (default 2-7) and JUNIOR_LOOP_PYTHON are read before the environment is cleared.
# Stop everything: touch ~/ops/PAUSE  (checked before every model call, every gate, every PR, every merge)
set -euo pipefail
WT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AC="/mnt/disks/disk-socrateai-local-1/agora_control"
PY="${JUNIOR_LOOP_PYTHON:-${AC}/repo/.venv/bin/python}"
CPUS="${JUNIOR_LOOP_CPUS:-2-7}"
mkdir -p "${AC}/tmp"
exec env -i HOME="${HOME}" USER="$(id -un)" LANG=C.UTF-8 TZ=UTC \
  PATH="/usr/local/bin:/usr/bin:/bin:${HOME}/.cargo/bin:${HOME}/.elan/bin" TMPDIR="${AC}/tmp" \
  XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" \
  taskset -c "${CPUS}" "${PY}" -I "${WT}/scripts/run_junior_pr_loop.py" "$@"

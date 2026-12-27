#!/usr/bin/env bash
# Launch one step of the guided junior PR loop
#   - inside a capped cgroup: systemd-run --user --scope with MemoryMax and TasksMax, so that a runaway
#     command (incident of 24 Dec 2026: about 1,050 git processes and 11 GB) hits the cap of this run and
#     not the memory of the VM;
#   - with an ALLOWLISTED environment (env -i): no ANTHROPIC/OPENAI/GEMINI/OPENROUTER/... variable can
#     reach the job.
# Usage: run_junior_pr_loop.sh <subcommand> [arguments of scripts/run_junior_pr_loop.py]
#   Read before the environment is cleared:
#     JUNIOR_LOOP_MEM     memory cap of the run (default 8G)
#     JUNIOR_LOOP_TASKS   cap on the processes and threads of the run (default 400)
#     JUNIOR_LOOP_CPUS    cores for taskset (default 2-7)
#     JUNIOR_LOOP_PYTHON  interpreter of the runner; JUNIOR_LOOP_AC: the agora_control directory
#   Without a working `systemd-run --user`: a warning, then prlimit --nproc (the user's processes now plus
#   JUNIOR_LOOP_TASKS, because RLIMIT_NPROC counts every process of the user) and NO memory cap.
#   The runner reads its own cgroup and writes into every record whether it really ran capped.
# Stop everything: touch ~/ops/PAUSE  (checked before every model call, every gate, every PR, every merge)
set -euo pipefail
WT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AC="${JUNIOR_LOOP_AC:-/mnt/disks/disk-socrateai-local-1/agora_control}"
PY="${JUNIOR_LOOP_PYTHON:-${AC}/repo/.venv/bin/python}"
CPUS="${JUNIOR_LOOP_CPUS:-2-7}"
MEM="${JUNIOR_LOOP_MEM:-8G}"
TASKS="${JUNIOR_LOOP_TASKS:-400}"
if ! [[ "${TASKS}" =~ ^[1-9][0-9]*$ && "${MEM}" =~ ^[1-9][0-9]*[KMGT]?$ ]]; then
  echo "run_junior_pr_loop.sh: JUNIOR_LOOP_TASKS must be a number and JUNIOR_LOOP_MEM a size such as 8G" >&2
  exit 2
fi
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
mkdir -p "${AC}/tmp"

if systemd-run --user --scope --quiet -p MemoryMax=64M -p TasksMax=16 -- true 2>/dev/null; then
  CAP_MODE="systemd-scope"
  CAP=(systemd-run --user --scope --quiet -p "MemoryMax=${MEM}" -p "TasksMax=${TASKS}" --)
elif command -v prlimit >/dev/null 2>&1; then
  CAP_MODE="prlimit-nproc"
  NPROC=$(( $(ps -L -u "$(id -u)" --no-headers 2>/dev/null | wc -l) + TASKS ))
  CAP=(prlimit "--nproc=${NPROC}" --)
  echo "run_junior_pr_loop.sh: WARNING: systemd-run --user is not available: NO memory cap; the processes of" \
       "this user are capped at ${NPROC} by prlimit --nproc (those running now plus ${TASKS})" >&2
else
  CAP_MODE="none"
  CAP=()
  echo "run_junior_pr_loop.sh: WARNING: neither systemd-run --user nor prlimit is available: this run has NO cap" >&2
fi

exec ${CAP[@]+"${CAP[@]}"} env -i HOME="${HOME}" USER="$(id -un)" LANG=C.UTF-8 TZ=UTC \
  PATH="/usr/local/bin:/usr/bin:/bin:${HOME}/.cargo/bin:${HOME}/.elan/bin" TMPDIR="${AC}/tmp" \
  XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR}" JUNIOR_LOOP_CAP="${CAP_MODE}" \
  GIT_TERMINAL_PROMPT=0 GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=gc.autoDetach GIT_CONFIG_VALUE_0=false \
  taskset -c "${CPUS}" "${PY}" -I "${WT}/scripts/run_junior_pr_loop.py" "$@"

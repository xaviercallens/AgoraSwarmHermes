#!/usr/bin/env bash
# Run the loop supervisor of the guided junior PR loop
#   - inside a capped cgroup: run by hand, `systemd-run --user --scope` with MemoryMax and TasksMax (same line
#     as scripts/run_junior_pr_loop.sh); run by its timer, the service unit itself carries MemoryMax and
#     TasksMax (JUNIOR_SUPERVISOR_IN_UNIT=1 says so, and no second scope is made);
#   - with an ALLOWLISTED environment (env -i): no ANTHROPIC/OPENAI/GEMINI/OPENROUTER/... variable can reach
#     the supervisor or, through it, the runner.
# Each step of the runner gets its own capped scope from the runner's launcher (8G, 400 by default).
# Usage: junior_loop_supervisor.sh <command> [arguments of scripts/junior_loop_supervisor.py]
#   Read before the environment is cleared:
#     JUNIOR_SUPERVISOR_MEM     memory cap of the supervisor itself (default 2G)
#     JUNIOR_SUPERVISOR_TASKS   cap on its processes and threads (default 256)
#     JUNIOR_LOOP_PYTHON        interpreter; JUNIOR_LOOP_AC: the agora_control directory
#   Passed on when set, and nothing else: AGORA_CONTROL_ROOT, AGORA_SHARE_KEY_FILE, AGORA_SHARE_TRANSPORT,
#     AGORA_SHARE_BUCKET, AGORA_KAFKA_HOME, AGORA_KAFKA_BOOTSTRAP, JUNIOR_SUPERVISOR_REGISTRY, and the
#     runner launcher's own settings JUNIOR_LOOP_MEM, JUNIOR_LOOP_TASKS, JUNIOR_LOOP_CPUS, JUNIOR_LOOP_PYTHON,
#     JUNIOR_LOOP_AC.
# Stop everything: touch ~/ops/PAUSE  (the supervisor then starts no step; the runner checks it too)
set -euo pipefail
WT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AC="${JUNIOR_LOOP_AC:-/mnt/disks/disk-socrateai-local-1/agora_control}"
PY="${JUNIOR_LOOP_PYTHON:-${AC}/repo/.venv/bin/python}"
MEM="${JUNIOR_SUPERVISOR_MEM:-2G}"
TASKS="${JUNIOR_SUPERVISOR_TASKS:-256}"
if ! [[ "${TASKS}" =~ ^[1-9][0-9]*$ && "${MEM}" =~ ^[1-9][0-9]*[KMGT]?$ ]]; then
  echo "junior_loop_supervisor.sh: JUNIOR_SUPERVISOR_TASKS must be a number and JUNIOR_SUPERVISOR_MEM a size such as 2G" >&2
  exit 2
fi
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

if [[ -n "${JUNIOR_SUPERVISOR_IN_UNIT:-}" ]]; then
  CAP_MODE="systemd-unit"
  CAP=()
elif systemd-run --user --scope --quiet -p MemoryMax=64M -p TasksMax=16 -- true 2>/dev/null; then
  CAP_MODE="systemd-scope"
  CAP=(systemd-run --user --scope --quiet -p "MemoryMax=${MEM}" -p "TasksMax=${TASKS}" --)
else
  CAP_MODE="none"
  CAP=()
  echo "junior_loop_supervisor.sh: WARNING: systemd-run --user is not available: the supervisor itself has NO cap" \
       "(each step of the runner is still capped by the runner's launcher when it can be)" >&2
fi

PASS=()
for name in AGORA_CONTROL_ROOT AGORA_SHARE_KEY_FILE AGORA_SHARE_TRANSPORT AGORA_SHARE_BUCKET AGORA_KAFKA_HOME \
            AGORA_KAFKA_BOOTSTRAP JUNIOR_SUPERVISOR_REGISTRY JUNIOR_LOOP_MEM JUNIOR_LOOP_TASKS JUNIOR_LOOP_CPUS \
            JUNIOR_LOOP_PYTHON JUNIOR_LOOP_AC; do
  if [[ -n "${!name:-}" ]]; then PASS+=("${name}=${!name}"); fi
done

exec ${CAP[@]+"${CAP[@]}"} env -i HOME="${HOME}" USER="$(id -un)" LANG=C.UTF-8 TZ=UTC \
  PATH="/usr/local/bin:/usr/bin:/bin:/snap/bin" XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR}" \
  JUNIOR_SUPERVISOR_CAP="${CAP_MODE}" ${PASS[@]+"${PASS[@]}"} \
  "${PY}" -I "${WT}/scripts/junior_loop_supervisor.py" "$@"

#!/usr/bin/env bash
# Units of the loop supervisor of the guided junior PR loop: a user service and its timer.
#
#   install_junior_loop_supervisor.sh [--print] [--checkout DIR]     print the two units (the default; changes nothing)
#   install_junior_loop_supervisor.sh --install [--checkout DIR]     write them, reload, enable and start the timer
#
# The timer runs `scripts/junior_loop_supervisor.sh tick --all` 2 minutes after a boot and then every 5 minutes:
# one tick for every active run directory of the registry. The service unit is itself a capped cgroup (MemoryMax,
# TasksMax); the wrapper clears the environment (env -i with an allow-list); each step of the runner gets its own
# capped scope from the runner's launcher.
#
# After a restart of the VM nobody is logged in. A user timer fires then only if lingering is enabled for the user:
#   loginctl show-user "$USER" -p Linger        ->  Linger=yes
# It is enabled on the control-center VM (checked on 25 Dec 2026). --install checks it and says how to enable it;
# it does not change it.
#
# --checkout DIR: the checkout whose supervisor the timer runs (default: the one this script is in). Use a checkout
# that is not edited while loops run. The runner's launcher is set per run (`register --launcher`), so the harness
# of a frozen run does not depend on this choice.
#   JUNIOR_SUPERVISOR_MEM / JUNIOR_SUPERVISOR_TASKS: caps written into the service (defaults 2G / 256).
#   SYSTEMCTL / LOGINCTL: the programs to call (tests point them at fakes).
set -euo pipefail
MODE="print"
WT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --print) MODE="print"; shift ;;
    --install) MODE="install"; shift ;;
    --checkout) WT="$(cd "$2" && pwd)"; shift 2 ;;
    -h|--help) sed -n '2,22p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "install_junior_loop_supervisor.sh: unknown argument: $1 (--print, --install, --checkout DIR)" >&2; exit 2 ;;
  esac
done
MEM="${JUNIOR_SUPERVISOR_MEM:-2G}"
TASKS="${JUNIOR_SUPERVISOR_TASKS:-256}"
if ! [[ "${TASKS}" =~ ^[1-9][0-9]*$ && "${MEM}" =~ ^[1-9][0-9]*[KMGT]?$ ]]; then
  echo "install_junior_loop_supervisor.sh: JUNIOR_SUPERVISOR_TASKS must be a number and JUNIOR_SUPERVISOR_MEM a size such as 2G" >&2
  exit 2
fi
WRAPPER="${WT}/scripts/junior_loop_supervisor.sh"
if [[ ! -x "${WRAPPER}" ]]; then
  echo "install_junior_loop_supervisor.sh: ${WRAPPER} is not an executable file" >&2
  exit 2
fi
SERVICE_NAME="junior-loop-supervisor.service"
TIMER_NAME="junior-loop-supervisor.timer"

service_unit() {
  cat <<UNIT
[Unit]
Description=Guided junior PR loop supervisor: one tick for every active run directory
Documentation=file://${WT}/docs/junior_pr_loops/OPERATIONS.md

[Service]
Type=oneshot
# The unit is the capped cgroup of the supervisor; the wrapper makes no second scope and clears the environment.
Environment=JUNIOR_SUPERVISOR_IN_UNIT=1
ExecStart=${WRAPPER} tick --all
MemoryMax=${MEM}
TasksMax=${TASKS}
Nice=10
# A tick may run one attempt of the junior, bounded by its own hard stop: no start timeout here.
TimeoutStartSec=infinity
# On a stop or a shutdown: SIGTERM to the supervisor only. It passes it to the runner, which unloads the model,
# releases the GPU lease and kills what it started; the supervisor records that end. SIGKILL after 120 s.
KillMode=mixed
TimeoutStopSec=120
UNIT
}

timer_unit() {
  cat <<UNIT
[Unit]
Description=Tick the guided junior PR loop supervisor: 2 minutes after a boot, then every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
AccuracySec=30s

[Install]
WantedBy=timers.target
UNIT
}

if [[ "${MODE}" == "print" ]]; then
  echo "# ~/.config/systemd/user/${SERVICE_NAME}"
  service_unit
  echo
  echo "# ~/.config/systemd/user/${TIMER_NAME}"
  timer_unit
  echo
  echo "# Nothing was installed. To install: $0 --install"
  exit 0
fi

SYSTEMCTL="${SYSTEMCTL:-systemctl}"
LOGINCTL="${LOGINCTL:-loginctl}"
UNIT_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/systemd/user"
mkdir -p "${UNIT_DIR}"
service_unit > "${UNIT_DIR}/${SERVICE_NAME}"
timer_unit > "${UNIT_DIR}/${TIMER_NAME}"
"${SYSTEMCTL}" --user daemon-reload
"${SYSTEMCTL}" --user enable --now "${TIMER_NAME}"
echo "installed ${UNIT_DIR}/${SERVICE_NAME} and ${TIMER_NAME}; the timer is enabled and started"
LINGER="$("${LOGINCTL}" show-user "$(id -un)" -p Linger 2>/dev/null || true)"
if [[ "${LINGER}" == "Linger=yes" ]]; then
  echo "lingering is enabled (${LINGER}): the timer fires after a restart of the VM with nobody logged in"
else
  echo "WARNING: lingering is not enabled (${LINGER:-unknown}): after a restart of the VM the timer fires only once" \
       "this user logs in. Enable it with: loginctl enable-linger \"\$USER\"" >&2
fi
echo "next: ${WRAPPER} register --run-dir <run directory> ...   then: ${SYSTEMCTL} --user list-timers ${TIMER_NAME}"

#!/usr/bin/env bash
# Cron 16:55 UTC (goal G6): refresh a detached worktree of origin/main, then start tonight's queue v2 in a new dated dir.
# Never touches the live repo branch; does nothing if tonight's dir already exists or ~/ops/PAUSE is present.
set -uo pipefail
D=/mnt/disks/disk-socrateai-local-1/agora_control
WT="$D/worktrees/agora-night"
Q="$D/verified_runs/night_v2_$(date -u +%Y%m%d)"
[ -f "$HOME/ops/PAUSE" ] && { echo "PAUSE present"; exit 0; }
[ -e "$Q" ] && { echo "$Q exists, already scheduled"; exit 0; }
git -C "$D/repo" fetch -q origin main || exit 1
if [ -d "$WT" ]; then git -C "$WT" checkout -q --detach origin/main || exit 1
else git -C "$D/repo" worktree add -q --detach "$WT" origin/main || exit 1; fi
[ -e "$WT/lean4/.lake" ] || ln -s "$D/repo/lean4/.lake" "$WT/lean4/.lake"
mkdir -p "$Q"
echo "$(date -u +%FT%TZ) code $(git -C "$WT" rev-parse --short HEAD)" >> "$Q/queue.log"
START="$(date -u +%Y-%m-%d)T17:00:00Z"; END="$(date -u -d tomorrow +%Y-%m-%d)T04:30:00Z"
setsid nohup bash "$WT/scripts/run_night_queue_v2.sh" "$Q" --start-after "$START" --deadline "$END" > "$Q.out" 2>&1 < /dev/null &
setsid nohup bash "$WT/scripts/hivemind_pause_window.sh" "$Q" 12 > "$Q.pause.out" 2>&1 < /dev/null &
echo "scheduled $Q"

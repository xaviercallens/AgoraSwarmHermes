#!/usr/bin/env bash
# Pause the HiveMind GPU services so the JEPA-BioLM phase 0 (>= 11,800 MiB free) can run, then ALWAYS restore them.
# Run by the owner on the VM:  bash scripts/hivemind_pause_window.sh <night-queue-dir> [max-hours]
# Ends when <night-queue-dir>/queue.log contains ALLDONE or the cap is reached (default 8 h). Needs `sudo -n systemctl`.
set -u
Q="${1:?night queue directory}"; MAXH="${2:-8}"
UNITS="hivemind-t4-monitor hivemind-t4-governor hivemind-t4-workgen hivemind-live-shield-bee hivemind-live-bee-llama hivemind-live-agent-user"
say() { echo "$(date -u +%FT%TZ) [hivemind-pause] $*" | tee -a "$Q/queue.log"; }
STOPPED=""   # only units that were active when the window opened: a service stopped by someone else stays theirs
trap '[ -n "$STOPPED" ] || exit 0; sudo -n systemctl start $STOPPED; for u in $STOPPED; do say "restored $u: $(systemctl is-active $u)"; done' EXIT
for _ in $(seq $((MAXH * 60))); do   # wait for GWAYA to finish: it needs the room the services leave
  grep -qE "SMOKE FAILED|BioLM plan FAILED|PAUSE file present|ALLDONE|gave up" "$Q/queue.log" 2>/dev/null && { say "night ended or aborted before BioLM: services untouched"; exit 0; }
  grep -q "selftrain GWAYA.* rc=" "$Q/queue.log" 2>/dev/null && break; sleep 60
done
for u in $UNITS; do [ "$(systemctl is-active $u)" = active ] && STOPPED="$STOPPED $u"; done
say "stopping:${STOPPED:- (none were active)}"; [ -z "$STOPPED" ] || sudo -n systemctl stop $STOPPED
for m in $(ollama ps 2>/dev/null | awk 'NR>1{print $1}'); do ollama stop "$m"; done
for _ in $(seq $((MAXH * 60))); do grep -qE "ALLDONE|PAUSE file present" "$Q/queue.log" 2>/dev/null && break; sleep 60; done
say "window over"

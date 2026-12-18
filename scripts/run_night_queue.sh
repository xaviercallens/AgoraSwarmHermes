#!/usr/bin/env bash
# Night queue for the shared T4. Order: smoke test -> GWAYA verified self-training -> JEPA-BioLM phase 0.
# Never stops a process it did not start. Respects ~/ops/PAUSE. Phase 1/2 of the oncology campaign need the owner.
#   run_night_queue.sh <new-out-dir> [--smoke-only] [--start-after "YYYY-MM-DDTHH:MMZ"]
set -uo pipefail
D=/mnt/disks/disk-socrateai-local-1/agora_control
PY=/mnt/disks/disk-socrateai-local-1/offload_from_boot/autoevolve-venv/bin/python3.11
W="$(cd "$(dirname "$0")/.." && pwd)"
Q="${1:?new output directory}"; shift
SMOKE_ONLY=0; START_AFTER=""
while [ $# -gt 0 ]; do case "$1" in --smoke-only) SMOKE_ONLY=1; shift;; --start-after) START_AFTER="$2"; shift 2;; *) echo "unknown $1"; exit 2;; esac; done
ONCO="$D/worktrees/oncology-main"; HM="$D/worktrees/hivemind-main"
GWAYA_BASE="${GWAYA_BASE:-Qwen3-4B-Instruct-2507}"   # the 7B does not coexist with the HiveMind services (LL-9)
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$D/sdk/quantum" TMPDIR="$D/tmp" HF_HUB_OFFLINE=1
export AURELIA_DB="$ONCO/aureliadb/data/aurelia.lia.duckdb"; [ -f "$AURELIA_DB" ] || unset AURELIA_DB
mkdir -p "$Q"
say() { echo "$(date -u +%FT%TZ) $*" >> "$Q/queue.log"; }
free_mib() { nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1; }
paused() { [ -f "$HOME/ops/PAUSE" ] && { say "PAUSE file present, stopping"; exit 0; }; return 1; }
wait_free() { for _ in $(seq 720); do paused; [ "$(free_mib)" -ge "$1" ] && return 0; sleep 30; done; say "gave up waiting for $1 MiB free (now $(free_mib))"; return 1; }
snap() { ls -d "$HOME/.cache/huggingface/hub/models--Qwen--$1/snapshots/"*/ | head -1; }
run() { local n="$1"; shift; say "start $n"; taskset -c 2-7 "$@"; local rc=$?; say "$n rc=$rc"; return $rc; }

if [ -n "$START_AFTER" ]; then
  say "waiting until $START_AFTER"
  while [ "$(date -u +%s)" -lt "$(date -u -d "$START_AFTER" +%s)" ]; do paused; sleep 60; done
fi

# 1. Smoke test: same code path as the real run, tiny sizes. If it fails the night is not started.
if wait_free 6500; then
  run "smoke GWAYA ($GWAYA_BASE)" timeout 1500 "$PY" "$W/scripts/run_verified_selftrain.py" --model "$(snap "$GWAYA_BASE")" \
    --out "$Q/smoke" --rounds 1 --samples 1 --eval-samples 1 --epochs 1 --max-tasks 6 --eval-split test > "$Q/smoke.log" 2>&1 \
    || { say "SMOKE FAILED: night aborted"; exit 1; }
else exit 1; fi
if ! env -u PYTHONPATH PATH="$HOME/.elan/bin:$PATH" bash "$D/repo/scripts/run_t4_oncology_2phase_campaign.sh" --mode plan --phase phase0 \
     --oncology-repo "$ONCO" --hivemind-repo "$HM" > "$Q/biolm-plan.log" 2>&1; then say "BioLM plan FAILED"; exit 1; fi
say "smoke ok; BioLM plan ok"
[ "$SMOKE_ONLY" = 1 ] && { say "DRYRUN-DONE"; exit 0; }

# 2. GWAYA verified self-training (JEPA-X was measured on 2026-12-18: no gain, not repeated).
wait_free 7500 && run "selftrain GWAYA on $GWAYA_BASE" timeout 10800 "$PY" "$W/scripts/run_verified_selftrain.py" \
  --model "$(snap "$GWAYA_BASE")" --out "$Q/selftrain-gwaya" --rounds 2 > "$Q/selftrain-gwaya.log" 2>&1
# 3. JEPA-BioLM phase 0 (needs >= 11,800 MiB free: waits up to 6 h for the HiveMind services to leave room, otherwise skipped).
if wait_free 11800; then
  env -u PYTHONPATH PATH="$HOME/.elan/bin:$PATH" CUDA_VISIBLE_DEVICES=0 bash "$D/repo/scripts/run_t4_oncology_2phase_campaign.sh" \
    --mode execute --phase phase0 --oncology-repo "$ONCO" --hivemind-repo "$HM" > "$Q/biolm-phase0.log" 2>&1
  say "biolm rc=$?"
fi

say ALLDONE

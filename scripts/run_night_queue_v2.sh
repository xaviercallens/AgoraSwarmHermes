#!/usr/bin/env bash
# Night queue v2 for the shared T4 (plan of 2026-12-19). Hard stop at the deadline so the dream phase (04:45) has the GPU.
#   smoke -> GWAYA gentle sweep (Qwen3-4B-Instruct) -> JEPA-X gentle sweep (Coder-1.5B) -> JEPA-X2 GGUF baseline -> BioLM if still missing
#   run_night_queue_v2.sh <new-out-dir> --deadline "YYYY-MM-DDTHH:MMZ" [--start-after "..."] [--smoke-only]
set -uo pipefail
D=/mnt/disks/disk-socrateai-local-1/agora_control
PY=/mnt/disks/disk-socrateai-local-1/offload_from_boot/autoevolve-venv/bin/python3.11
W="$(cd "$(dirname "$0")/.." && pwd)"
Q="${1:?new output directory}"; shift
DEADLINE=""; START_AFTER=""; SMOKE_ONLY=0
while [ $# -gt 0 ]; do case "$1" in --deadline) DEADLINE="$2"; shift 2;; --start-after) START_AFTER="$2"; shift 2;; --smoke-only) SMOKE_ONLY=1; shift;; *) echo "unknown $1"; exit 2;; esac; done
[ -n "$DEADLINE" ] || { echo "--deadline is required"; exit 2; }
DL=$(date -u -d "$DEADLINE" +%s)
ONCO="$D/worktrees/oncology-main"; HM="$D/worktrees/hivemind-main"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$D/sdk/quantum" TMPDIR="$D/tmp" HF_HUB_OFFLINE=1
export AURELIA_DB="$ONCO/aureliadb/data/aurelia.lia.duckdb"; [ -f "$AURELIA_DB" ] || unset AURELIA_DB
mkdir -p "$Q"
say() { echo "$(date -u +%FT%TZ) $*" >> "$Q/queue.log"; }
left() { echo $(( DL - $(date -u +%s) )); }
free_mib() { nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1; }
paused() { [ -f "$HOME/ops/PAUSE" ] && { say "PAUSE file present, stopping"; say ALLDONE; exit 0; }; return 1; }
wait_free() { while [ "$(left)" -gt 900 ]; do paused; [ "$(free_mib)" -ge "$1" ] && return 0; sleep 30; done; say "deadline reached while waiting for $1 MiB"; return 1; }
snap() { ls -d "$HOME/.cache/huggingface/hub/models--Qwen--$1/snapshots/"*/ | head -1; }
run() { local n="$1" cap="$2"; shift 2; local t=$(left); [ "$t" -gt "$cap" ] && t=$cap
        [ "$t" -gt 600 ] || { say "skip $n: only ${t}s left before the deadline"; return 1; }
        say "start $n (cap ${t}s)"; taskset -c 2-7 timeout "$t" "$@"; local rc=$?; say "$n rc=$rc"; return $rc; }
SWEEP=(2e-5:1:8 5e-5:2:8 1e-4:2:8)

if [ -n "$START_AFTER" ]; then
  say "waiting until $START_AFTER (deadline $DEADLINE)"
  while [ "$(date -u +%s)" -lt "$(date -u -d "$START_AFTER" +%s)" ]; do paused; sleep 60; done
fi

# 1. smoke test of the real code path (sweep + repair), tiny sizes; abort the night if it fails
wait_free 6500 || exit 1
run "smoke (bank v2, sweep, repair)" 1500 "$PY" "$W/scripts/run_verified_selftrain.py" --model "$(snap Qwen3-4B-Instruct-2507)" --out "$Q/smoke" \
  --bank v2 --max-tasks 6 --eval-split test --eval-samples 1 --samples 1 --measure-repair --configs 5e-5:1:8 > "$Q/smoke.log" 2>&1 \
  || { say "SMOKE FAILED: night aborted"; exit 1; }
say "smoke ok"
[ "$SMOKE_ONLY" = 1 ] && { say DRYRUN-DONE; exit 0; }

# 2. GWAYA gentle sweep, then JEPA-X gentle sweep, each against base, base+repair and its own shuffled control
wait_free 7500 && run "selftrain GWAYA on Qwen3-4B-Instruct-2507" 12600 "$PY" "$W/scripts/run_verified_selftrain.py" \
  --model "$(snap Qwen3-4B-Instruct-2507)" --out "$Q/gwaya" --bank v2 --eval-split test --eval-samples 4 --samples 6 --measure-repair --configs "${SWEEP[@]}" > "$Q/gwaya.log" 2>&1
wait_free 6500 && run "selftrain JEPA-X on Qwen2.5-Coder-1.5B-Instruct" 9000 "$PY" "$W/scripts/run_verified_selftrain.py" \
  --model "$(snap Qwen2.5-Coder-1.5B-Instruct)" --out "$Q/jepa-x" --bank v2 --eval-split test --eval-samples 4 --samples 6 --measure-repair --configs "${SWEEP[@]}" > "$Q/jepa-x.log" 2>&1

# 3. JEPA-X2 (6-way fused GGUF): baseline and repair on the same bank
GGUF=/mnt/disks/disk-socrateai-local-1/hivemind_lean4_jepa/gguf_jepa_x_v2/jepa_x_federated_swarm_6way_fused_7b_p0-q4_K_M.gguf
if wait_free 7500; then
  "$HOME/gwaya-lite/llama.cpp/build/bin/llama-server" -m "$GGUF" --host 127.0.0.1 --port 8299 -ngl 99 -c 4096 > "$Q/llama.log" 2>&1 &
  srv=$!
  for _ in $(seq 90); do curl -sf http://127.0.0.1:8299/health >/dev/null && break; sleep 5; done
  run "baseline JEPA-X2 GGUF" 3000 "$PY" "$W/scripts/run_verified_selftrain.py" --model http://127.0.0.1:8299 --out "$Q/jepa-x2-gguf" \
    --bank v2 --eval-split test --eval-samples 4 --measure-repair > "$Q/jepa-x2.log" 2>&1
  kill "$srv" 2>/dev/null; wait "$srv" 2>/dev/null
fi

# 4. BioLM phase 0 only if the standalone launcher has not completed it
if ! grep -qs "campaign rc=0" "$D/verified_runs/biolm_20261219/biolm.log" && wait_free 11800 && [ "$(left)" -gt 3600 ]; then
  say "start BioLM phase0_gpu"
  env -u PYTHONPATH -u HF_HUB_OFFLINE PATH="$HOME/.elan/bin:$PATH" CUDA_VISIBLE_DEVICES=0 timeout "$(left)" bash "${AGORA_REPO:-$D/repo}/scripts/run_t4_oncology_2phase_campaign.sh" \
    --mode execute --phase phase0_gpu --oncology-repo "$ONCO" --hivemind-repo "$HM" > "$Q/biolm.log" 2>&1
  say "biolm rc=$?"
fi
say ALLDONE

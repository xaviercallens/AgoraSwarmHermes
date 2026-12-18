#!/usr/bin/env bash
# Sequential T4 queue, behind the pre-registered JEPA-X^2 AUROC-DPO run:
#   1. finish the base-model comparison, 2. verified self-training (JEPA-X line, then GWAYA line),
#   3. JEPA-BioLM Phase 0 of the oncology campaign (never Phase 1/2: those need the owner's approval).
# Stops nothing that is already running. Respects ~/ops/PAUSE.
set -uo pipefail
D=/mnt/disks/disk-socrateai-local-1/agora_control
PY=/mnt/disks/disk-socrateai-local-1/offload_from_boot/autoevolve-venv/bin/python3.11
W="$(cd "$(dirname "$0")/.." && pwd)"
Q="${1:?queue output directory}"
BAKE="${2:?earlier bake-off directory}"
ONCO="$D/worktrees/oncology-main"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$D/sdk/quantum" TMPDIR="$D/tmp" HF_HUB_OFFLINE=1
export AURELIA_DB="$ONCO/aureliadb/data/aurelia.lia.duckdb"
[ -f "$AURELIA_DB" ] || unset AURELIA_DB
mkdir -p "$Q"
say() { echo "$(date -u +%FT%TZ) $*" >> "$Q/queue.log"; }
free_mib() { nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1; }
wait_free() { # $1 MiB, waits up to 6 h
  for _ in $(seq 720); do
    [ -f "$HOME/ops/PAUSE" ] && { say "PAUSE file present, stopping"; exit 0; }
    [ "$(free_mib)" -ge "$1" ] && return 0
    sleep 30
  done
  say "gave up waiting for $1 MiB free (now $(free_mib))"; return 1
}
snap() { ls -d "$HOME/.cache/huggingface/hub/models--Qwen--$1/snapshots/"*/ | head -1; }
run() { say "start $1"; shift; taskset -c 2-7 "$@"; say "rc=$?"; }

say "waiting for the JEPA-X^2 run to finish"
while pgrep -f run_x2_dpo.sh >/dev/null; do sleep 60; done

for m in Qwen3-4B-Instruct-2507 Qwen2.5-Coder-7B-Instruct; do
  wait_free 9000 && run "bakeoff $m" timeout 2400 "$PY" "$W/scripts/run_verified_selftrain.py" --model "$(snap $m)" \
    --out "$Q/bake-$m" --eval-split train --eval-samples 2 > "$Q/bake-$m.log" 2>&1
done
GGUF=/mnt/disks/disk-socrateai-local-1/hivemind_lean4_jepa/gguf_jepa_x_v2/jepa_x_federated_swarm_6way_fused_7b_p0-q4_K_M.gguf
if wait_free 7500; then
  "$HOME/gwaya-lite/llama.cpp/build/bin/llama-server" -m "$GGUF" --host 127.0.0.1 --port 8299 -ngl 99 -c 4096 > "$Q/llama.log" 2>&1 &
  srv=$!
  for _ in $(seq 90); do curl -sf http://127.0.0.1:8299/health >/dev/null && break; sleep 5; done
  run "bakeoff JEPA-X2 GGUF" timeout 2400 "$PY" "$W/scripts/run_verified_selftrain.py" --model http://127.0.0.1:8299 \
    --out "$Q/bake-JEPA-X2-GGUF" --eval-split train --eval-samples 2 > "$Q/bake-JEPA-X2.log" 2>&1
  kill "$srv" 2>/dev/null; wait "$srv" 2>/dev/null
fi

# GWAYA line: the best trainable instruct model on the TRAIN families.
best=$("$PY" -I - "$Q" "$BAKE" <<'P'
import glob, json, os, sys
scores = {}
for root in sys.argv[1:]:
    for f in glob.glob(root + "/*/report.json"):
        name = os.path.basename(os.path.dirname(f)).removeprefix("bake-")
        if name in ("Qwen3-4B-Instruct-2507", "Qwen2.5-Coder-7B-Instruct"):
            scores[name] = json.load(open(f))["base"]["all"]
print(max(scores, key=scores.get) if scores else "Qwen2.5-Coder-1.5B-Instruct")
P
)
say "GWAYA base selected: $best"
wait_free 7000 && run "selftrain JEPA-X" timeout 10000 "$PY" "$W/scripts/run_verified_selftrain.py" \
  --model "$(snap Qwen2.5-Coder-1.5B-Instruct)" --out "$Q/selftrain-jepa-x" --rounds 2 > "$Q/selftrain-jepa-x.log" 2>&1
if [ "$best" != "Qwen2.5-Coder-1.5B-Instruct" ]; then
  wait_free 9500 && run "selftrain GWAYA on $best" timeout 10800 "$PY" "$W/scripts/run_verified_selftrain.py" \
    --model "$(snap "$best")" --out "$Q/selftrain-gwaya" --rounds 2 > "$Q/selftrain-gwaya.log" 2>&1
fi

if wait_free 11800; then
  say "start JEPA-BioLM phase0"
  env -u PYTHONPATH PATH="$HOME/.elan/bin:$PATH" CUDA_VISIBLE_DEVICES=0 bash "$D/repo/scripts/run_t4_oncology_2phase_campaign.sh" \
    --mode execute --phase phase0 --oncology-repo "$ONCO" > "$Q/biolm-phase0.log" 2>&1
  say "biolm rc=$?"
fi
say ALLDONE

#!/usr/bin/env bash
# After the night queue (and the HiveMind pause window) is over, build the verified pairs and run the quantum seed study.
#   run_quantum_reeval_after_night.sh <night-queue-dir> <stage2-datasets-dir> <new-out-dir>
set -uo pipefail
NIGHT="${1:?night queue dir}"; DS="${2:?stage-2 datasets dir}"; OUT="${3:?new output dir}"
D=/mnt/disks/disk-socrateai-local-1/agora_control
PY=/mnt/disks/disk-socrateai-local-1/offload_from_boot/autoevolve-venv/bin/python3.11
W="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$D/sdk/quantum" TMPDIR="$D/tmp" HF_HUB_OFFLINE=1 PATH="$HOME/.elan/bin:$PATH"
mkdir -p "$OUT"; LOG="$OUT/reeval.log"
say() { echo "$(date -u +%FT%TZ) $*" >> "$LOG"; }
for _ in $(seq 1440); do   # up to 24 h
  [ -f "$HOME/ops/PAUSE" ] && { say "PAUSE file present, stopping"; exit 0; }
  grep -qE "ALLDONE|SMOKE FAILED|BioLM plan FAILED" "$NIGHT/queue.log" 2>/dev/null && break; sleep 60
done
for _ in $(seq 120); do   # let the pause window restore the HiveMind services first
  pgrep -f hivemind_pause_window.sh >/dev/null || break; sleep 30
done
say "night over; building pairs"
taskset -c 2-7 "$PY" "$W/scripts/build_quantum_heldout_pairs.py" --training-dpo "$DS/quantumlm_dpo.jsonl" --out "$OUT/pairs.jsonl" >> "$LOG" 2>&1 \
  || { say "pair build FAILED (fewer than 32 honest pairs or error)"; exit 1; }
for _ in $(seq 720); do
  [ -f "$HOME/ops/PAUSE" ] && { say "PAUSE file present, stopping"; exit 0; }
  [ "$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1)" -ge 7800 ] && break; sleep 30
done
say "start seed study"
taskset -c 2-7 "$PY" "$W/scripts/run_quantum_seed_study.py" --work-dir "$OUT/study" --datasets "$DS" --pairs "$OUT/pairs.jsonl" \
  --quantum-repo "$D/quantum_repo_w17" >> "$LOG" 2>&1
say "study rc=$?"
say "start more-data cross-validation (CPU, exploratory)"
CUDA_VISIBLE_DEVICES="" taskset -c 2-7 "$PY" "$W/scripts/run_quantum_more_data_cv.py" --dpo "$DS/quantumlm_dpo.jsonl" \
  --pairs "$OUT/pairs.jsonl" --out "$OUT/more_data_cv.json" >> "$LOG" 2>&1
say "cv rc=$? ALLDONE-REEVAL"

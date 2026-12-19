#!/usr/bin/env bash
# JEPA-BioLM phase 0 GPU queue (B2: train ker(V0) on the T4, then rescore 5 seeds) as soon as the T4 has room.
# Waits for >= 11,800 MiB free on 2 consecutive probes, respects ~/ops/PAUSE, never stops another job.
# Needs the HF Hub (dataset download): HF_HUB_OFFLINE must NOT be set. Previous queue logs are copied, never overwritten.
#   [AGORA_REPO=<checkout>] run_biolm_phase0_when_free.sh <new-out-dir> [wait-hours]
set -uo pipefail
OUT="${1:?new output directory}"; WAIT_H="${2:-12}"
D=/mnt/disks/disk-socrateai-local-1/agora_control
ONCO="$D/worktrees/oncology-main"; HM="$D/worktrees/hivemind-main"
mkdir -p "$OUT"; LOG="$OUT/biolm.log"
say() { echo "$(date -u +%FT%TZ) $*" >> "$LOG"; }
free_mib() { nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -1; }
streak=0
for _ in $(seq $((WAIT_H * 120))); do
  [ -f "$HOME/ops/PAUSE" ] && { say "PAUSE file present, stopping"; exit 0; }
  if [ "$(free_mib)" -ge 11800 ]; then streak=$((streak + 1)); else streak=0; fi
  [ "$streak" -ge 2 ] && break
  sleep 30
done
[ "$streak" -ge 2 ] || { say "T4 never had 11,800 MiB free for 2 probes in ${WAIT_H} h: not run"; exit 75; }
say "T4 free ($(free_mib) MiB): starting"
EXP="$HM/artifacts/experiments"
for f in "$EXP"/T4_biolm_b2_oncology_queue_log.json; do [ -f "$f" ] && cp -n "$f" "$OUT/previous_$(basename "$f")"; done
unset HF_HUB_OFFLINE
env -u PYTHONPATH PATH="$HOME/.elan/bin:$PATH" CUDA_VISIBLE_DEVICES=0 bash "${AGORA_REPO:-$D/repo}/scripts/run_t4_oncology_2phase_campaign.sh" \
  --mode execute --phase phase0_gpu --oncology-repo "$ONCO" --hivemind-repo "$HM" > "$OUT/campaign.log" 2>&1
say "campaign rc=$?"
cp -n "$EXP/T4_biolm_b2_oncology_queue_log.json" "$OUT/queue_log.json" 2>/dev/null
say DONE

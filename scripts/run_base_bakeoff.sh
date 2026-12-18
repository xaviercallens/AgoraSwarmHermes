#!/usr/bin/env bash
# Measure candidate base models (and the fused JEPA-X^2 GGUF) on the TRAIN families, one after another.
set -uo pipefail
D=/mnt/disks/disk-socrateai-local-1/agora_control
PY=/mnt/disks/disk-socrateai-local-1/offload_from_boot/autoevolve-venv/bin/python3.11
W="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:?output directory}"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$D/sdk/quantum" TMPDIR="$D/tmp" HF_HUB_OFFLINE=1
mkdir -p "$OUT"
for m in Qwen2.5-Coder-1.5B-Instruct Qwen2.5-3B Qwen3-4B-Instruct-2507 Qwen2.5-Coder-7B-Instruct; do
  snap=$(ls -d "$HOME/.cache/huggingface/hub/models--Qwen--$m/snapshots/"*/ | head -1)
  timeout 1800 taskset -c 2-7 "$PY" "$W/scripts/run_verified_selftrain.py" --model "$snap" --out "$OUT/$m" --eval-split train --eval-samples 2 > "$OUT/$m.log" 2>&1
  echo "$m rc=$?"
done
GGUF=/mnt/disks/disk-socrateai-local-1/hivemind_lean4_jepa/gguf_jepa_x_v2/jepa_x_federated_swarm_6way_fused_7b_p0-q4_K_M.gguf
"$HOME/gwaya-lite/llama.cpp/build/bin/llama-server" -m "$GGUF" --host 127.0.0.1 --port 8299 -ngl 99 -c 4096 > "$OUT/llama.log" 2>&1 &
srv=$!
for _ in $(seq 60); do curl -sf http://127.0.0.1:8299/health >/dev/null && break; sleep 5; done
timeout 1800 taskset -c 2-7 "$PY" "$W/scripts/run_verified_selftrain.py" --model http://127.0.0.1:8299 --out "$OUT/JEPA-X2-7B-GGUF" --eval-split train --eval-samples 2 > "$OUT/JEPA-X2-7B-GGUF.log" 2>&1
echo "JEPA-X2 rc=$?"
kill "$srv"
echo ALLDONE

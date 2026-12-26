# Tesla T4 Quantum v2.3.0 & Constructive Lean 4 GPU Campaign Runbook (`AgoraSwarmHermes`)

This runbook documents the coexistence-safe 3-stage **Quantum `v2.3.0` & Constructive Lean 4 Quantum GPU Campaign** (`src/agora_control/loops/quantum_t4_campaign.py`, `scripts/run_t4_quantum_and_lean4_gpu_campaign.py`, and deferred T4 waiter `scripts/run_t4_quantum_when_free.sh`) designed for execution on the `AgoraSwarmHermes` Control Center session attached to the shared **GCP NVIDIA Tesla T4 (`SM 7.5` Turing, `15,360 MiB`)**.

---

## 1. One-Command Execution on the GCP Tesla T4 (Direct or Deferred `when-free`)

### Option A — Deferred T4-When-Free Waiter (Coexists Automatically with Oncology & Dream Loops)

```bash
cd /mnt/disks/disk-socrateai-local-1/AgoraSwarmHermes && \
./scripts/run_t4_quantum_when_free.sh \
  --quantum-repo /mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing \
  --work-dir /mnt/disks/disk-socrateai-local-1/agora_control/quantum_w17_t4 \
  --min-free-mib 7800 \
  --wait-hours 12
```

### Option B — Immediate Direct Execution on the Shared GCP Tesla T4

```bash
PATH="$HOME/.elan/bin:$PATH" \
AGORA_CONTROL_ROOT="/mnt/disks/disk-socrateai-local-1/agora_control" \
HF_HOME="/mnt/disks/disk-socrateai-local-1/agora_control/quantum_w17_t4/stores/hf_cache" \
TORCH_HOME="/mnt/disks/disk-socrateai-local-1/agora_control/quantum_w17_t4/stores/torch_cache" \
CUDA_VISIBLE_DEVICES=0 \
PYTORCH_CUDA_ALLOC_CONF="max_split_size_mb:128" \
taskset -c 2-7 python3 scripts/run_t4_quantum_and_lean4_gpu_campaign.py \
  --require-cuda \
  --skip-if-unchanged \
  --work-dir /mnt/disks/disk-socrateai-local-1/agora_control/quantum_w17_t4 \
  --quantum-repo-dir /mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing \
  --ollama-turn1-model hivemind-jepa-quantumlm:v2 \
  --ollama-turn2-model qwen2.5-coder:7b \
  --receipt-out /mnt/disks/disk-socrateai-local-1/agora_control/quantum_w17_t4/receipts/t4_quantum_and_lean4_campaign_receipt.json
```

### Zero-GPU CI / Devbox Dry-Run Verification

On CPU-only CI runners or devboxes (`--require-cuda` without `--allow-cpu-dry-run` fails closed with `status="not_run"` and `exit_code=2` under Elenchus Rule `E5`):

```bash
PATH="$HOME/.elan/bin:$PATH" \
CUDA_VISIBLE_DEVICES="" \
python3 scripts/run_t4_quantum_and_lean4_gpu_campaign.py \
  --allow-cpu-dry-run \
  --no-redis-sync \
  --work-dir /tmp/agora_quantum_w17_dryrun
```

---

## 2. Tesla T4 Coexistence, Hardware Budget & PR #17 Honest-Ratchet Discipline

| Guard / Resource | Policy Enforced | Value / Limit |
|---|---|---|
| **Total Tesla T4 VRAM** | Nominal hardware capacity | `15,360 MiB` |
| **Campaign VRAM Cap** | `compute_quantum_t4_memory_fraction` (`<= 0.3125`) | **`<= 4,800 MiB` used** |
| **Mandatory Free Headroom** | `T4_MIN_FREE_HEADROOM_MIB` checked pre/mid/post run | **`>= 4,300 MiB` free preserved** |
| **Admission Free Floor** | Pre-flight `probe_t4_device` (`4,300 + 3,500 MiB`) | `>= 7,800 MiB` free at admission |
| **Turing Precision** | Native `BF16` forbidden on `SM 7.5`; fp32 parameters with `FP16` autocast on CUDA, no quantization (no `NF4` is applied: the stage-3 scorer is a 64-dim rank-8 adapter, no base model) | `fp16` autocast + `GradScaler` on CUDA, `bf16=False`; the receipt's `precision_policy` and `execution_backend` record what ran |
| **Ollama Residency** | Immediate unload between cascade turns | `"keep_alive": 0` |
| **CPU Affinity** | Coexistence pinning (never touches CPU core `0`) | `taskset -c 2-7` |
| **Exclusive GPU Lease** | Shared `gpu_lease.py` + Disk-2 atomic sidecar lockfile | Acquired & released in `finally` |
| **PR #17 Honest Ratchet** | Step-0 held-out incumbent + equal-compute `shuffle_dpo` control + immutable `runs/<stamp>` + SHA-256 fingerprint skip | `0` hard-coded `0.50` / `0` run overwrites |
| **Rule `R-82` Firewall** | Hard block on `/opt/hivemind/t4`, `.claude/settings.json`, `agora-wiki/raw`, `corpus/manifest.json` | Fail-closed `PermissionError` / `exit_code=2` |

---

## 3. Three-Stage `v2.3.0` Pipeline (`16` Subtasks + `9` Sealed Shards = `124` Triples)

1. **Stage 1 — 16-Subtask Open-Weight Verifier-in-the-Loop Cascade (`run_quantum_openweight_cascade`)**:
   - **8 Quantum Python Oracles (Tier B)**:
     `QPY_01` (`Astrolabe-E8` 0-mult), `QPY_02` (`secp256k1` Gouzien saturation cliff), `QPY_03` (`DelayedMBU` XOR kickback), `QPY_04` (2-photon cat 4-knob drift), `QPY_05` (`Boson 4` `opt_level=0` `Z^{2k}` Markov retention), `QPY_06` (Shor `N=15` continued fractions), `QPY_07` (Wave 16 `[20,10,5]` 0-mult `211`-syndrome CA-Elevator), and `QPY_08` (Wave 17 `d_t=3` space-time majority & reactive $\mathbb{Z}_8$ Clifford-$S$ magic compensator).
   - **8 Constructive Lean 4 Quantum Proofs (Tier A, real `lean` kernel, `0 sorry`, `0 admit`, `0 native_decide`, `0 Classical.choice`)**:
     `QLN_01..06` plus Wave 17 `QLN_07_spacetime_dt3_single_fault_masking` (`maj3Bool`) and `QLN_08_reactive_magic_z8_clifford_s_exact` ($\mathbb{Z}_8$ involutive teleportation recovery).

2. **Stage 2 — Zero-Trust `v2.3.0` Dataset Consolidation (`stage_quantum_dream_v22_datasets`)**:
   - Reads all **`9` sealed 2-turn shards (`124` verified triples)** from `SocrateAI-Scientific-QuantumComputing/solvers/quantumlm_loop/shards/*.jsonl` **strictly read-only**, scrubs secrets/PII, exports all verified SFT rows + JEPA wire-relabeling symmetry views (`quantumlm_jepa_symmetry_views.jsonl`), enforces `< 0.85` `difflib` deduplication against the `16` disjoint held-out evaluation pairs, and filters `quantumlm_dpo.jsonl` to `|len_ratio - 1| <= 0.35`.

3. **Stage 3 — `ker(V_0)` Prompt-Midpoint T4 Training & PR #17 Honest Ratchet (`run_quantum_t4_ker_v0_training_and_ratchet`)**:
   - Evaluates the step-0 initialization on the `16` disjoint held-out pairs (`step0_incumbent_held_out_preference_rate`), trains both the **candidate arm** and an **equal-compute `shuffle_dpo` control arm** with identical initialization, `steps`, and $P_0 = I - V_0^\top V_0$ projection (`||DeltaW V_0^T||_F < 1e-5`, Wave 17 label-neutral prompt-midpoint centering), writes immutable `runs/<stamp>/stage3_receipt.json` artifacts, skips redundant GPU runs when `--skip-if-unchanged` matches `last_trained_quantum_fingerprint.txt`, and emits a canonical SHA-256-sealed JSON receipt.

# Tesla T4 Quantum & Constructive Lean 4 GPU Campaign Runbook (`AgoraSwarmHermes`)

This runbook documents the coexistence-safe 3-stage **Quantum & Constructive Lean 4 Quantum GPU Campaign** (`src/agora_control/loops/quantum_t4_campaign.py` + `scripts/run_t4_quantum_and_lean4_gpu_campaign.py`) designed for execution on the `AgoraSwarmHermes` Control Center session attached to the shared **GCP NVIDIA Tesla T4 (`SM 7.5` Turing, `15,360 MiB`)**.

---

## 1. One-Command Copy-Paste Execution on the GCP Tesla T4

Run from `/mnt/disks/disk-socrateai-local-1/AgoraSwarmHermes` (or your `AgoraSwarmHermes` Control Center checkout on the T4 host):

```bash
PATH="$HOME/.elan/bin:$PATH" \
AGORA_CONTROL_ROOT="/mnt/disks/disk-socrateai-local-1/agora_control" \
HF_HOME="/mnt/disks/disk-socrateai-local-1/agora_control/quantum_w12_t4/stores/hf_cache" \
TORCH_HOME="/mnt/disks/disk-socrateai-local-1/agora_control/quantum_w12_t4/stores/torch_cache" \
CUDA_VISIBLE_DEVICES=0 \
PYTORCH_CUDA_ALLOC_CONF="max_split_size_mb:128" \
taskset -c 2-7 python3 scripts/run_t4_quantum_and_lean4_gpu_campaign.py \
  --require-cuda \
  --work-dir /mnt/disks/disk-socrateai-local-1/agora_control/quantum_w12_t4 \
  --quantum-repo-dir /mnt/disks/disk-socrateai-local-1/SocrateAI-Scientific-QuantumComputing \
  --ollama-turn1-model hivemind-jepa-quantumlm:v2 \
  --ollama-turn2-model qwen2.5-coder:7b \
  --receipt-out /mnt/disks/disk-socrateai-local-1/agora_control/quantum_w12_t4/receipts/t4_quantum_and_lean4_campaign_receipt.json
```

### Zero-GPU CI / Devbox Dry-Run Verification

On CPU-only CI runners or devboxes (note: `--require-cuda` without `--allow-cpu-dry-run` fails closed with `status="not_run"` and `exit_code=2` under Elenchus Rule `E5`):

```bash
PATH="$HOME/.elan/bin:$PATH" \
CUDA_VISIBLE_DEVICES="" \
python3 scripts/run_t4_quantum_and_lean4_gpu_campaign.py \
  --allow-cpu-dry-run \
  --no-redis-sync \
  --work-dir /tmp/agora_quantum_w12_dryrun
```

---

## 2. Tesla T4 Coexistence & Hardware Budget (`SM 7.5` Turing)

| Guard / Resource | Policy Enforced | Value / Limit |
|---|---|---|
| **Total Tesla T4 VRAM** | Nominal hardware capacity | `15,360 MiB` |
| **Campaign VRAM Cap** | `compute_quantum_t4_memory_fraction` (`<= 0.3125`) | **`<= 4,800 MiB` used** |
| **Mandatory Free Headroom** | `T4_MIN_FREE_HEADROOM_MIB` checked pre/mid/post run | **`>= 4,300 MiB` free preserved** |
| **Admission Free Floor** | Pre-flight `probe_t4_device` (`4,300 + 3,500 MiB`) | `>= 7,800 MiB` free at admission |
| **Turing Precision** | Native `BF16` forbidden on `SM 7.5`; `NF4` 4-bit + `FP16` | `fp16=True`, `bf16=False` (`GradScaler`) |
| **Ollama Residency** | Immediate unload between cascade turns | `"keep_alive": 0` |
| **CPU Affinity** | Coexistence pinning (never touches CPU core `0`) | `taskset -c 2-7` |
| **Exclusive GPU Lease** | Shared `gpu_lease.py` + Disk-2 atomic sidecar lockfile | Acquired & released in `finally` |
| **Rule `R-82` Firewall** | Hard block on `/opt/hivemind/t4`, `.claude/settings.json`, `agora-wiki/raw`, `corpus/manifest.json` | Fail-closed `PermissionError` / `exit_code=2` |

---

## 3. Three-Stage Pipeline & Cross-Repo Workflow with `SocrateAI-Scientific-QuantumComputing`

1. **Stage 1 — 12-Subtask Open-Weight Verifier-in-the-Loop Cascade (`run_quantum_openweight_cascade`)**:
   - **6 Quantum Python Oracles (Tier B)**:
     1. `QPY_01_astrolabe_e8_zero_mult`: `Astrolabe-E8` 0-multiplier (`S=4`, LUT `{0,1,4,9,16}`) Conway–Sloane decoder.
     2. `QPY_02_cat_minimax_secp256k1_cliff`: Gouzien `9n + w_e + 4` (`arXiv:2302.06639`) vs 1D repetition-cat saturation cliff (`arXiv:2610.37839v2`).
     3. `QPY_03_delayed_mbu_xor_phase_folding`: `schar-code` `DelayedMBU` deferred $M_X$ XOR phase-kickback cancellation.
     4. `QPY_04_two_mode_cat_half_angle_4knob_drift`: 2-photon cat $\alpha = \sqrt{\epsilon_d / g_2^*}$ half-angle lobe & 4-knob drift compensation.
     5. `QPY_05_boson4_noisy_z2k_markov_retention`: `Boson 4` `opt_level=0` `Z^{2k}` Markov bit-flip retention.
     6. `QPY_06_shor_n15_continued_fraction_extractor`: Shor `N=15` QPE continued-fraction even-order factor extractor.
   - **6 Constructive Lean 4 Quantum Proofs (Tier A, real `lean` kernel, `0 sorry`, `0 admit`, `0 native_decide`, `0 Classical.choice`)**:
     1. `QLN_01_delayed_mbu_xor_cancellation`
     2. `QLN_02_boson4_transpiler_opt0_guard`
     3. `QLN_03_cat_1d_saturation_monotone_obstruction`
     4. `QLN_04_astrolabe_d8_even_parity_projection`
     5. `QLN_05_symplectic_pauli_commutation_involution`
     6. `QLN_06_dual_scale_minimax_dominance`
   - Queries `hivemind-jepa-quantumlm:v2` (falling back cleanly to `qwen2.5-coder:7b` / `qwen2.5-coder:1.5b`) with `keep_alive=0`, feeding exact Python / Lean 4 kernel diagnostics into Turn-2 self-repair and logging the 8-bucket failure taxonomy (`classical_choice_leak`, `lean_tactic_or_type_fail`, `math_or_assertion_fail`, `stub_or_sorry_violation`, `syntax_or_parse_error`, `import_or_api_hallucination`, `chatml_degeneration`, `timeout_or_truncation`).

2. **Stage 2 — Zero-Trust Dataset Consolidation (`stage_quantum_dream_v22_datasets`)**:
   - Reads `SocrateAI-Scientific-QuantumComputing/solvers/quantumlm_loop/shards/*.jsonl` **strictly read-only** (zero writes outside Disk-2 `work_dir`), scrubs secrets/PII via `scrub_text`, enforces `< 0.85` `difflib` deduplication against the 12 disjoint held-out evaluation pairs, audits `Lesson-I4` length deconfounding (`|len_ratio - 1|`), writes `quantumlm_sft.jsonl` and `quantumlm_dpo.jsonl` under `work_dir/datasets/`, and optionally records metadata to Redis STM.

3. **Stage 3 — `ker(V_0)` Null-Space T4 Training, Dual-Path Honest AUROC & 5-Gate Ratchet (`run_quantum_t4_ker_v0_training_and_ratchet`)**:
   - Executes `execute_t4_gpu_campaign(target="quantumlm", ...)` under `gpu_lease.py`, verifies orthogonal prose protection `||B A V_0^T||_F < 1e-5`, evaluates dual-path Mann–Whitney U and ROC-trapezoid AUROC (`|gap| <= 1e-12`) + shuffled-label permutation control on 12 disjoint length-deconfounded evaluation pairs, checks all 5 Monotone Ratchet gates, and emits a canonical SHA-256-sealed JSON receipt.

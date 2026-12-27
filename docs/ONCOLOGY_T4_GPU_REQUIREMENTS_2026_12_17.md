# Oncology NBI — Tesla T4 GPU & CPU/Mathlib Resource Requirements (2026-12-17)

*Written 2026-12-17 by a language model (Antigravity / Gemini) for `xaviercallens/AgoraSwarmHermes` on behalf of `xaviercallens/SocrateAI-Scientific-Oncology-Epigenetics`. **Not human-checked.** `Feedback read: REV-2026-12-14-07`. **Research only: no clinical, diagnostic, prognostic, or therapeutic claim.** This document declares compute, VRAM, storage, and toolchain needs; it schedules no live GPU job without owner approval and modifies no existing runner, policy, or `/opt/hivemind/t4/` file.*

Machine-readable manifest: [`workflows/oncology_t4_gpu_demand_manifest.yaml`](../workflows/oncology_t4_gpu_demand_manifest.yaml)  
Contract verification test: [`tests/test_oncology_t4_gpu_demand.py`](../tests/test_oncology_t4_gpu_demand.py)

---

## 1. Résumé exécutif (FR)

Le dépôt `SocrateAI-Scientific-Oncology-Epigenetics` tourne désormais son architecture globale **Neuro-Bio-Informatique (NBI)** (6 composants + base Lean 4 + solveur CVODE Rust/vérificateurs exacts + 7 couches métier `layers/`, `44` cases figées dans `protocol/NBI-BENCH-REGISTRY.psv`). Cette PR informe `AgoraSwarmHermes` de ses **besoins exacts en GPU Tesla T4 (`15 360 MiB`, SM 7.5)** et en **CPU/Mathlib/Disk 2** :

1. **Prêt sur T4 (compatible plancher `>= 4 300 MiB`, BF16 désactivé)** : file `JEPA-BioLM` Amendement B2 (`36` tâches post-`d3e0aeb`, `HiveMind/artifacts/experiments/T4_biolm_b2_oncology_queue.json`, `<= 2,5 h` GPU) et créneau nocturne `dream-job-5-jepa-biolm-7b-ker-v0` (`>= 7 800 MiB` libres, `<= 2 h/nuit`).
2. **Prêt en CPU pur (`0 MiB` VRAM)** : premier banc `JEPA-LeanLM` sur `41` théorèmes `test_ext` (`HiveMind#1192`), re-porte Lean 4 `v7` pour **`lean/VerdictArithmetic.lean` (journal `v6` périmé)** et porte initiale pour **`7` fichiers `.lean` sans `lean_gate_*.txt`**, plus reconstruction éventuelle `numerics/cvode_*` (nécessite `rusty-sundials @ 122b6e8` sur Disk 2).
3. **Décision propriétaire en 2 phases — `CellGemma` 16 bits (`Option A → Option B`)** :
   - **Preuve empirique sur T4 (`15 360 MiB`) :** `google/cellgemma-e4b` (`6212145e`, `7.73B`, `~11,7 GiB` de poids) a laissé exactement **`2 973 MiB` libres au minimum** (pic `12 387 MiB`, **`0` OOM**) sur **3 runs complets indépendants** (`K562`, `CD4+` `450` lignes / `11 h`, `Jurkat G4` `5` décodages / `4 h`). Cela **viole** le plancher par défaut `4 300 MiB` (`12 387 + 4 300 = 16 687 > 15 360 MiB`), et le 4 bits a **échoué** la fidélité (`r = 0,359 < 0,950`), mais laisse **`1 973 MiB` de marge au-dessus du plancher dérogatoire `1 000 MiB`** en inférence `batch = 1` exclusive.
   - **Ordre validé (2026-12-17) :** **(0)** exécuter d'abord **`JEPA-BioLM` B2** (et les premiers bancs CPU) → **(1) Phase 1 — Option A** (dérogation `1 000 MiB` sur T4 sous `gpu_lease.py` exclusif + `cellGemmaLocked = true`, théorème `5.2`, `$0` incrémental) → **(2) Phase 2 — Option B** (GPU Spot `>= 24 GiB`, ex. L4) **différée et gardée** jusqu'aux résultats de Phase 0 + Phase 1 et déclenchement d'un critère d'escalade objectif + `d1_cost_estimate.py`.
   - Note : `T4-Exp 1` (mélange) et `T4-Exp 2` (gating sans label) dans `cellgemma_v2_t4_blend_gating_probe.py` tournent en **`numpy` CPU pur (`0 MiB` VRAM)** sur `confirm_k562_v1.npz` ; seuls `T4-Exp 3` (1-pass Ridge / sweep température) et `sim/cellgemma_latent_probe.py` (`15 min` mesurées sur `392` gènes) chargent le modèle sur GPU.
4. **Futur (`NOT_READY`)** : `OrgaCell` GPU Phase 2 (`orgacell/gpu_backend.py` non encore fusionné sur `main`).
5. **Impact FinOps** : **`$0/mois` incrémental** pour `P1`–`P2` **et** `Phase 1 (Option A)` (T4 + Disk 2 existants ; plafond GCP `<= $150/mois`, Cloud Run `min-instances = 0`).

---

## 2. Alignment with `AgoraSwarmHermes` Contract (`AGENTS.md`, `GOALS.md`, `HardwareFinOpsNightly.lean`)

| Contract Parameter | Value / Reference | Enforcement in This Request |
|---|---|---|
| **Target GPU** | NVIDIA Tesla T4 (`15,360 MiB`, SM 7.5 Turing) | `t4TotalVramMiB := 15360` |
| **Default free VRAM floor** | `>= 4,300 MiB` (`max admitted = 11,060 MiB`) | `AgoraSpec.HardwareFinOpsNightly.vramAdmit` |
| **Mutual exclusion** | `gpu_lease.py` + atomic Disk-2 lockfile | `Theorem 5.2` (`cellgemma_lock_prevents_t4_preemption`) |
| **Precision policy** | NF4 4-bit + FP16 GradScaler; **BF16 strictly disabled** | Every GPU workload sets `bf16_enabled: false` |
| **Protected prefix** | `/opt/hivemind/t4/` (never touched) | All outputs routed to Disk 2 (`/mnt/disks/disk-socrateai-local-1/agora_control/` or `/mnt/disks/disk-socrateai-local-1/hivemind_lean4_jepa/`) |
| **FinOps ceiling** | `<= $150.00 USD / month`; Cloud Run `min-instances = 0` | `$0` incremental for `P1`–`P2` + Phase 1 Option A; Phase 2 `>= 24 GiB` Spot option paused absent second-run approval + `d1_cost_estimate.py` |
| **Goals served** | `G0`, `G1`, `G2`, `G4`, `G5` | Every workload names `goal_ids` and an explicit `kill_criterion` |
| **Rule `E5` (fail-closed)** | Missing toolchains exit `2` (`not_run`), never `0` (`clean`) | CPU runners emit `INCONCLUSIVE` / `not_run` if `lake` or `rusty-sundials` is absent |
| **Pinned digests** | BioLM B2 `c3d6ea49770c994c1d6215a44e1ccf27958436c5dce22a94b5c420d0b6fcc3eb` · LeanLM `a6331eff9e1cf535cda9cb5cb60fc908346b6128dee71a6653d880614de6c0c2` | Verified by `tests/test_oncology_t4_gpu_demand.py` |

> **Epistemic boundary (F1/F2/F5/F7):** `JEPA-BioLM` (Python code) and `JEPA-LeanLM` (Lean 4 tactics) are engineering tools (NBI Plane C), **not** biological predictors and cannot improve `CellGemma`. Synthetic `cpu_fallback` smoke scores never enter `AureliaDB`. No clinical output is ever produced.

---

## 3. Exact Workload Demand Matrix (T4 GPU & CPU/Mathlib)

| ID | Priority | Status | Hardware | Start Free VRAM (MiB) | Peak VRAM (MiB) | `vramAdmit` `4,300 MiB` Compliant? | Wall Time Cap | Precision | Goal IDs |
|---|---|---|---|---:|---:|---|---|---|---|
| `onco-p1-biolm-b2-t4` | `P1` | `READY` | Tesla T4 (exclusive `gpu_lease`) | `>= 11,800` | `<= 11,060` | **Yes** (retains `>= 4,300 MiB` headroom) | `<= 9,000 s` (`2.5 h`; queue `4.0 h`) | NF4 + FP16 AMP (no BF16) | `G0, G1, G4, G5` |
| `onco-p1-leanlm-bench-cpu` | `P1` | `READY` | CPU-only (`CUDA_VISIBLE_DEVICES=""`) | `0` | `0` | **Yes** (`0 MiB`) | `<= 3,600 s` (`1.0 h`) | Ollama CPU (`num_gpu=0`) | `G0, G2, G4` |
| `onco-p2-biolm-dream-job-5` *(budget only: its `t4-exec` entrypoint is the P0 null-space proxy step, a 2,048-parameter adapter with no base model and no NF4; see note 26 Dec 2026 below)* | `P2` | `READY` | Tesla T4 (nightly `01:00–06:00 UTC`) | `>= 7,800` | `<= 11,060` | **Yes** (deferred if `CellGemma` locked) | `<= 7,200 s` (`2.0 h/night`) | NF4 + FP16 QLoRA (no BF16) | `G0, G4, G5` |
| `onco-p2-lean4-gates-cpu` | `P2` | `READY` | CPU-only (`lake env lean`) | `0` | `0` | **Yes** (`0 MiB`) | `<= 1,800 s` (`0.5 h`) | Lean 4 (`v4.34.1` + `v4.34.0-rc2`) | `G0, G2` |
| `onco-p2-cvode-rebuild-cpu` | `P2` | `READY` | CPU-only (`cargo` + optional `numpy`) | `0` | `0` | **Yes** (`0 MiB`) | `<= 3,600 s` (`1.0 h`, incl. `1,822 s` enclosure) | FP64 / exact rational | `G0, G2` |
| `onco-p3-cellgemma-latent-probe` | `P3` | `QUEUED_PHASE1_OPTION_A` *(after `biolm-b2`)* | Tesla T4 (`waiver 1,000 MiB`, `batch=1`) | `>= 14,360` | `~12,387` | **NO** (`2,973 MiB` min free `< 4,300`; owner waiver `1,000 MiB`) | `<= 1,200 s` (`15 min` measured / 392 genes) | FP16 1-pass (no BF16) | `G0, G4` |
| `onco-p3-cellgemma-16bit-v2` | `P3` | `QUEUED_PHASE1_OPTION_A` *(after `biolm-b2`)* | CPU (`T4-Exp 1–2`) + T4 (`T4-Exp 3`, `waiver 1,000 MiB`) | `>= 14,360` | `~12,387` | **NO** (`2,973 MiB` min free `< 4,300`; owner waiver `1,000 MiB`) | `<= 3,600 s` (`0.5–1.0 h`) | FP16 (4-bit FAILED `r=0.359`) | `G0, G4` |
| `onco-p3b-cellgemma-option-b-24gib` | `P3b` | `PAUSED_OWNER_GATED` *(Phase 2 deferred)* | Spot GPU `>= 24 GiB` (e.g., L4 `24,576 MiB`) | `>= 20,000` | `~12,387` | **N/A on T4** (`12,189 MiB` free on L4; `false` on T4) | `<= 7,200 s` (`2.0 h`) | FP16 (no BF16 unless L4 validated) | `G0, G4` |
| `onco-p4-orgacell-gpu-phase2` | `P4` | `NOT_READY` | Tesla T4 (future) | `>= 8,000` (est.) | `4,000–8,000` (est.) | **Yes (est.)** (blocked until `gpu_backend.py` merges) | `<= 1,800 s` (est.) | FP32/FP64 (no BF16) | `G0, G4` |

---

## 4. Detailed Notes & Two-Phase `CellGemma` VRAM Policy

### 4.1 `P1` — `JEPA-BioLM` B2 T4 Queue (`onco-p1-biolm-b2-t4`) — **Runs First (Phase 0)**
- **Entrypoint (merged in `HiveMind#1183`, `2295a2f5`):** `HiveMind/artifacts/experiments/T4_biolm_b2_oncology_queue.json` (3 CPU preflight steps + `train_jepa_x_biolm_b2.py` + `rescore_jepa_x_bio_quantum.py` 5-seed).
- **Start vs peak VRAM:** the HiveMind script requests `min_free_vram_mib_7b = 11,800 MiB` free *at launch* (so no concurrent heavy tenant is active) while enforcing `min_free_headroom_mib = 4,300 MiB` during training under NF4 + FP16 AMP.
- **Kill criterion:** halt and reject checkpoint if 5-seed composite fails to beat `85.48` start checkpoint (historical B1 was `78.30`, `NOT_MET`), if length-deconfounded `AUROC < 0.80` (`N >= 48`), or if free VRAM drops `< 4,300 MiB`. Publish `FAIL`/`NOT_MET` honestly in `AureliaDB`.

**Note (26 Dec 2026) on `onco-p2-biolm-dream-job-5`:** its entrypoint, `agora-ctl t4-exec --job biolm` (job id now `dream-job-5-jepa-biolm-p0-proxy-ker-v0`), is a P0 null-space proxy step: a 2,048-parameter adapter (`B` 64x16, `A` 16x64) on 64-dim hashed features. It loads no base model, applies no NF4, and evaluates no ratchet. The `7,800` / `11,060` MiB, `7,200 s` and "NF4 + FP16 QLoRA" figures in the table are budgets for a 7B job that is not implemented. BioLM model training is the separate `onco-p1-biolm-b2-t4` queue (§4.1).

### 4.2 `P1` & `P2` — CPU-Only Workloads (`0 MiB` VRAM, Toolchain & Disk 2 Dependencies)
- **`onco-p1-leanlm-bench-cpu`** (`HiveMind#1192` merged `a4aa826a` + `AgoraSwarmHermes#13` merged `967e381`): evaluates `baseline_trivial`, `jepa-leanlm:v3` (`1.54B Q8_0`), and `jepa-leanlm-7b:v3` (`7.6B Q4_K_M`) on `41` held-out deduplicated `test_ext` Oncology Lean 4 statements (`168` total; `85 train / 42 val / 41 test_ext`). Requires **Ollama CPU (`:11434`, `num_gpu=0`)** and a **Lake/Mathlib `v4.34.1` / `v4.34.0-rc2`** workspace on Disk 2. Kill criterion: mark `INCONCLUSIVE` if reference compilation `< 80%`; promote only if `b - c >= 5` and exact one-sided McNemar `p < 0.05`.
- **`onco-p2-lean4-gates-cpu`**: our 2026-12-17 SHA-256 audit of `results/lean_gate_*.txt` (`21` files) against `lean/**/*.lean` (`19` files) found **`10/19`** SHA-matched `ESTABLISHED`, **`1` stale** (`lean/VerdictArithmetic.lean`: `v6` logged `65552577bb...` vs disk `0bbb53c3f1...`, needs `v7` re-gate), **`1` superseded** (`lean/TopoStability.lean`), and **`7` uncovered** (`lean/MethylationInvariance.lean`, `lean/OncoDSL/{Core,Data,Examples}.lean`, `lean/Geometry/DiscreteRicciAndHodgePrimitives.lean`, `lean/compat_v4341/{PersistentHomologyAndPACBayes,RademacherHoeffdingAndStability}.lean`). Note: `AgoraSwarmHermes/lean4/lean-toolchain` already pins `leanprover/lean4:v4.34.0-rc2` (matching the examiner pin!).
- **`onco-p2-cvode-rebuild-cpu`**: `numerics/cvode_methylation` and `numerics/cvode_switch_dynamics` require an offline export of `rusty-sundials @ 122b6e8` (plus optional `numpy` to re-run the `1,822 s` `sim/enclosure.py` Taylor enclosure, currently verified from `results/enclosure_log.txt`).

### 4.3 `P3` / `P3b` — `CellGemma` 16-bit (`google/cellgemma-e4b`, `6212145e`) — **Two-Phase Option A → Option B**
- **Empirical T4 memory (3 independent completed runs, `0` OOM, `0` breach):**
  - `K562 blend` (`results/cellgemma_blend_prior_20261210_facts.md`): min free **`2,973 MiB`** (floor `1,000 MiB`).
  - `CD4+ primary` (`results/cellgemma_cd4_blend_20261211_facts.md`, `450` rows, `11 h 02 min`): min free **`2,973 MiB`**.
  - `Jurkat G4` (`results/cellgemma_g4_five_decodes_20261213_facts.md`, `120` rows, `4 h`, `~112 s/row`): min free **`2,973 MiB`**.
  - Peak used = `15,360 - 2,973 = 12,387 MiB` (`1,973 MiB` headroom above the `1,000 MiB` waiver floor; **`1,327 MiB` short** of the default `4,300 MiB` `AgoraSpec.HardwareFinOpsNightly.vramAdmit` guard).
- **Why 4-bit is blocked:** `results/t4_fidelity_20261204_facts.md` recorded median Pearson `r = 0.359` (range `0.166–0.562`) for 4-bit vs 16-bit residual vectors against the `0.950` gate (**FAIL**).
- **Where T4 fits vs where T4 hits a wall:**
  - **Fits comfortably under Option A (`batch = 1`, exclusive `gpu_lease.py`, `torch.no_grad()`):** single-pass latent/hidden-state probes (`cellgemma_latent_probe.py` ran 392 genes in **`15 min`**) and short `batch = 1` decodes (`T4-Exp 3`). `T4-Exp 1` & `T4-Exp 2` in `orgacell/t4_handoff/cellgemma_v2_t4_blend_gating_probe.py` (SHA-256 `f04c8de2d042b9fbfe0f41bbb73d9cd6bb156329685843134c76906c5eab250b`, CPU `--selftest` `PASS` `n = 60`) are **pure `numpy` CPU (`0 MiB` VRAM)** on `confirm_k562_v1.npz`.
  - **Does NOT fit T4:** co-tenancy (Ollama/Dream running alongside), 16-bit fine-tuning (gradients + AdamW states), `batch > 1` long contexts, naive retention of all hidden-state layers on GPU, or `> 8–10B` next-gen models (`NBI-3`). Also note autoregressive decoding is slow (`~112 s/row`: `8.6 h` for 240 rows iPSC ctx3, `11 h` for 450 rows CD4+).
- **Approved two-phase sequence (owner decision 2026-12-17):**
  1. **Phase 0 (prerequisite):** Run `onco-p1-biolm-b2-t4` (new `JEPA-BioLM` B2 run) and `onco-p1-leanlm-bench-cpu` first.
  2. **Phase 1 — Option A (`QUEUED_PHASE1_OPTION_A`, `$0` incremental):** After Phase 0 completes, acquire `gpu_lease.py` exclusively, set `cellGemmaLocked = true` (Theorem 5.2 defers/routes nightly distillation away to `rtx2070HttpsRelay`), and suspend the T4 floor to `1,000 MiB`. Run `onco-p3-cellgemma-latent-probe` (`~15 min`) and `onco-p3-cellgemma-16bit-v2` (CPU `T4-Exp 1–2` + short `batch=1` `T4-Exp 3`) in FP16 with `torch.no_grad()` and immediate `.cpu()` offload.
  3. **Phase 2 — Option B (`onco-p3b-cellgemma-option-b-24gib`, `PAUSED_OWNER_GATED`, deferred):** Separate later run on a `>= 24 GiB` Spot GPU (e.g., L4: `24,576 - 12,387 = 12,189 MiB` free), **only** unlocked after Phase 0 + Phase 1 results are reviewed, a FinOps check via `d1_cost_estimate.py` clears the `$150/mo` cap, and at least one **escalation trigger** fires: (a) Phase 1 OOM or free VRAM `< 1,000 MiB`, (b) wall-time exceeds the T4 lease window, (c) Phase 1 beats its rival (`rho > 0.094` text baseline or positive guarded blend gain) justifying larger batch/context/all-layer extraction, or (d) a `> 8B` model (`NBI-3`) or 16-bit fine-tuning is requested.
- **Kill criterion:** Keep `CellGemma` weight at `0` wherever the validation guard fails; abort Phase 1 immediately if free T4 VRAM falls `< 1,000 MiB`; do not open Phase 2 if Phase 1 runs cleanly with null/below-rival results.

### 4.4 `P4` — `OrgaCell` GPU Phase 2 (`onco-p4-orgacell-gpu-phase2`)
- **Status:** `NOT_READY` — blocked until `orgacell/gpu_backend.py` merges to `origin/main` in `SocrateAI-Scientific-Oncology-Epigenetics`.
- **Mandatory gate before any claim:** deterministic CPU/GPU parity `max_abs_diff < 1e-5` on the `7x7` reference complex (`orgacell/CPU_TO_GPU_PR_HANDOFF.md`).

---

## 5. Return-Receipt Contract Back to `AureliaDB`

Every completed job returns a SHA-256-sealed JSON receipt (never overwriting `corpus/manifest.json` or `agora-wiki/raw/`) containing:
- `job_id`, `source_commit`, `tasks_sha256`, `hardware_class`, `min_free_vram_mib_observed`, `bf16_enabled` (`false`), `precision`, `wall_seconds`, `is_cpu_fallback` (`false` for real T4 runs; `true` rejected by firewall `F7` from real 7B ledgers), `exit_code` (`2` for `not_run` per `E5`), and `verdict` (`PASS` / `FAIL` / `NOT_MET` / `INCONCLUSIVE`).

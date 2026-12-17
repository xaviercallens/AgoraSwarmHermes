# Oncology NBI — Tesla T4 GPU & CPU/Mathlib Resource Requirements (2026-12-17)

*Written 2026-12-17 by a language model (Antigravity / Gemini) for `xaviercallens/AgoraSwarmHermes` on behalf of `xaviercallens/SocrateAI-Scientific-Oncology-Epigenetics`. **Not human-checked.** `Feedback read: REV-2026-12-14-07`. **Research only: no clinical, diagnostic, prognostic, or therapeutic claim.** This document declares compute, VRAM, storage, and toolchain needs; it schedules no live GPU job without owner approval and modifies no existing runner, policy, or `/opt/hivemind/t4/` file.*

Machine-readable manifest: [`workflows/oncology_t4_gpu_demand_manifest.yaml`](../workflows/oncology_t4_gpu_demand_manifest.yaml)  
Contract verification test: [`tests/test_oncology_t4_gpu_demand.py`](../tests/test_oncology_t4_gpu_demand.py)

---

## 1. Résumé exécutif (FR)

Le dépôt `SocrateAI-Scientific-Oncology-Epigenetics` tourne désormais son architecture globale **Neuro-Bio-Informatique (NBI)** (6 composants + base Lean 4 + solveur CVODE Rust/vérificateurs exacts + 7 couches métier `layers/`, `44` cases figées dans `protocol/NBI-BENCH-REGISTRY.psv`). Cette PR informe `AgoraSwarmHermes` de ses **besoins exacts en GPU Tesla T4 (`15 360 MiB`, SM 7.5)** et en **CPU/Mathlib/Disk 2** :

1. **Prêt sur T4 (compatible plancher `>= 4 300 MiB`, BF16 désactivé)** : file `JEPA-BioLM` Amendement B2 (`36` tâches post-`d3e0aeb`, `HiveMind/artifacts/experiments/T4_biolm_b2_oncology_queue.json`, `<= 2,5 h` GPU) et créneau nocturne `dream-job-5-jepa-biolm-7b-ker-v0` (`>= 7 800 MiB` libres, `<= 2 h/nuit`).
2. **Prêt en CPU pur (`0 MiB` VRAM)** : premier banc `JEPA-LeanLM` sur `41` théorèmes `test_ext` (`HiveMind#1192`), re-porte Lean 4 `v7` pour **`lean/VerdictArithmetic.lean` (journal `v6` périmé)** et porte initiale pour **`7` fichiers `.lean` sans `lean_gate_*.txt`**, plus reconstruction éventuelle `numerics/cvode_*` (nécessite `rusty-sundials @ 122b6e8` sur Disk 2).
3. **Conflit VRAM critique — `CellGemma` 16 bits (`PAUSED / OWNER-GATED`)** : `google/cellgemma-e4b` (`6212145e`, `7.73B`) occupe `~11,7 GiB` et ne laisse que **`2 973 MiB` libres au minimum** (pic `12 387 MiB`), ce qui **viole le plancher `4 300 MiB`** de `AgoraSpec.HardwareFinOpsNightly.vramAdmit` (`12 387 + 4 300 = 16 687 > 15 360 MiB`, déficit `1 327 MiB`). La quantification 4 bits a **échoué** la porte de fidélité (`r = 0,359 < 0,950`). Donc : **soit** dérogation explicite propriétaire sous `gpu_lease.py` exclusif (`plancher 1 000 MiB`, protégé par le théorème `5.2` `cellgemma_lock_prevents_t4_preemption`), **soit** GPU Spot `>= 24 GiB` (L4) après feu vert FinOps.
4. **Futur (`NOT_READY`)** : `OrgaCell` GPU Phase 2 (`orgacell/gpu_backend.py` non encore fusionné sur `main`).
5. **Impact FinOps** : **`$0/mois` incrémental** pour tous les jobs `P1`–`P2` (T4 + Disk 2 existants ; plafond GCP `<= $150/mois`, Cloud Run `min-instances = 0`).

---

## 2. Alignment with `AgoraSwarmHermes` Contract (`AGENTS.md`, `GOALS.md`, `HardwareFinOpsNightly.lean`)

| Contract Parameter | Value / Reference | Enforcement in This Request |
|---|---|---|
| **Target GPU** | NVIDIA Tesla T4 (`15,360 MiB`, SM 7.5 Turing) | `t4TotalVramMiB := 15360` |
| **Default free VRAM floor** | `>= 4,300 MiB` (`max admitted = 11,060 MiB`) | `AgoraSpec.HardwareFinOpsNightly.vramAdmit` |
| **Mutual exclusion** | `gpu_lease.py` + atomic Disk-2 lockfile | `Theorem 5.2` (`cellgemma_lock_prevents_t4_preemption`) |
| **Precision policy** | NF4 4-bit + FP16 GradScaler; **BF16 strictly disabled** | Every GPU workload sets `bf16_enabled: false` |
| **Protected prefix** | `/opt/hivemind/t4/` (never touched) | All outputs routed to Disk 2 (`/mnt/disks/disk-socrateai-local-1/agora_control/` or `/mnt/disks/disk-socrateai-local-1/hivemind_lean4_jepa/`) |
| **FinOps ceiling** | `<= $150.00 USD / month`; Cloud Run `min-instances = 0` | `$0` incremental for `P1`–`P2`; `>= 24 GiB` Spot option paused absent owner approval + `d1_cost_estimate.py` |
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
| `onco-p2-biolm-dream-job-5` | `P2` | `READY` | Tesla T4 (nightly `01:00–06:00 UTC`) | `>= 7,800` | `<= 11,060` | **Yes** (deferred if `CellGemma` locked) | `<= 7,200 s` (`2.0 h/night`) | NF4 + FP16 QLoRA (no BF16) | `G0, G4, G5` |
| `onco-p2-lean4-gates-cpu` | `P2` | `READY` | CPU-only (`lake env lean`) | `0` | `0` | **Yes** (`0 MiB`) | `<= 1,800 s` (`0.5 h`) | Lean 4 (`v4.34.1` + `v4.34.0-rc2`) | `G0, G2` |
| `onco-p2-cvode-rebuild-cpu` | `P2` | `READY` | CPU-only (`cargo` + optional `numpy`) | `0` | `0` | **Yes** (`0 MiB`) | `<= 3,600 s` (`1.0 h`, incl. `1,822 s` enclosure) | FP64 / exact rational | `G0, G2` |
| `onco-p3-cellgemma-16bit-v2` | `P3` | `PAUSED_OWNER_GATED` | Tesla T4 (`waiver`) **or** `>= 24 GiB` Spot GPU | `>= 14,360` (T4) | `~12,387` (`11.7 GiB` weights) | **NO** (`2,973 MiB` min free `< 4,300 MiB`; deficit `1,327 MiB`) | `<= 3,600 s` (`0.5–1.0 h`) | FP16 (4-bit FAILED `r=0.359`) | `G0, G4` |
| `onco-p3-cellgemma-latent-probe` | `P3` | `PAUSED_OWNER_GATED` | Tesla T4 (`waiver`) **or** `>= 24 GiB` Spot GPU | `>= 14,360` (T4) | `~12,387` | **NO** (same 16-bit footprint) | `<= 900 s` (`~15 min`) | FP16 (no BF16) | `G0, G4` |
| `onco-p4-orgacell-gpu-phase2` | `P4` | `NOT_READY` | Tesla T4 (future) | `>= 8,000` (est.) | `4,000–8,000` (est.) | **TBD** (blocked until `gpu_backend.py` merges) | `<= 1,800 s` (est.) | FP32/FP64 (no BF16) | `G0, G4` |

---

## 4. Detailed Notes & Explicit `CellGemma` VRAM Tension

### 4.1 `P1` — `JEPA-BioLM` B2 T4 Queue (`onco-p1-biolm-b2-t4`)
- **Entrypoint (merged in `HiveMind#1183`, `2295a2f5`):** `HiveMind/artifacts/experiments/T4_biolm_b2_oncology_queue.json` (3 CPU preflight steps + `train_jepa_x_biolm_b2.py` + `rescore_jepa_x_bio_quantum.py` 5-seed).
- **Start vs peak VRAM:** the HiveMind script requests `min_free_vram_mib_7b = 11,800 MiB` free *at launch* (so no concurrent heavy tenant is active) while enforcing `min_free_headroom_mib = 4,300 MiB` during training under NF4 + FP16 AMP.
- **Kill criterion:** halt and reject checkpoint if 5-seed composite fails to beat `85.48` start checkpoint (historical B1 was `78.30`, `NOT_MET`), if length-deconfounded `AUROC < 0.80` (`N >= 48`), or if free VRAM drops `< 4,300 MiB`. Publish `FAIL`/`NOT_MET` honestly in `AureliaDB`.

### 4.2 `P1` & `P2` — CPU-Only Workloads (`0 MiB` VRAM, Toolchain & Disk 2 Dependencies)
- **`onco-p1-leanlm-bench-cpu`** (`HiveMind#1192` + `AgoraSwarmHermes#13`): evaluates `baseline_trivial`, `jepa-leanlm:v3` (`1.54B Q8_0`), and `jepa-leanlm-7b:v3` (`7.6B Q4_K_M`) on `41` held-out deduplicated `test_ext` Oncology Lean 4 statements (`168` total; `85 train / 42 val / 41 test_ext`). Requires **Ollama CPU (`:11434`, `num_gpu=0`)** and a **Lake/Mathlib `v4.34.1` / `v4.34.0-rc2`** workspace on Disk 2. Kill criterion: mark `INCONCLUSIVE` if reference compilation `< 80%`; promote only if `b - c >= 5` and exact one-sided McNemar `p < 0.05`.
- **`onco-p2-lean4-gates-cpu`**: our 2026-12-17 SHA-256 audit of `results/lean_gate_*.txt` (`21` files) against `lean/**/*.lean` (`19` files) found **`10/19`** SHA-matched `ESTABLISHED`, **`1` stale** (`lean/VerdictArithmetic.lean`: `v6` logged `65552577bb...` vs disk `0bbb53c3f1...`, needs `v7` re-gate), **`1` superseded** (`lean/TopoStability.lean`), and **`7` uncovered** (`lean/MethylationInvariance.lean`, `lean/OncoDSL/{Core,Data,Examples}.lean`, `lean/Geometry/DiscreteRicciAndHodgePrimitives.lean`, `lean/compat_v4341/{PersistentHomologyAndPACBayes,RademacherHoeffdingAndStability}.lean`). Note: `AgoraSwarmHermes/lean4/lean-toolchain` already pins `leanprover/lean4:v4.34.0-rc2` (matching the examiner pin!).
- **`onco-p2-cvode-rebuild-cpu`**: `numerics/cvode_methylation` and `numerics/cvode_switch_dynamics` require an offline export of `rusty-sundials @ 122b6e8` (plus optional `numpy` to re-run the `1,822 s` `sim/enclosure.py` Taylor enclosure, currently verified from `results/enclosure_log.txt`).

### 4.3 `P3` — `CellGemma` 16-bit (`google/cellgemma-e4b`, `6212145e`) — Explicit Floor Conflict
- **Observed T4 memory:** `~11.7 GiB` held; lowest free VRAM in G4 (`results/cellgemma_g4_five_decodes_20261213_facts.md`) = **`2,973 MiB`** → peak used `12,387 MiB`.
- **Lean contract check (`AgoraSpec.HardwareFinOpsNightly.vramAdmit`):** `12,387 + 4,300 = 16,687 > 15,360` (`false`; **`1,327 MiB` short** of the default guard).
- **Why 4-bit is blocked:** `results/t4_fidelity_20261204_facts.md` recorded median Pearson `r = 0.359` (range `0.166–0.562`) for 4-bit vs 16-bit residual vectors against the `0.950` gate (**FAIL**).
- **Requested resolution (owner decision required before running):**
  - **Option A (T4 exclusive waiver, `$0` incremental):** Acquire `gpu_lease.py` during an off-hours window, set `cellGemmaLocked = true` (Theorem 5.2 routes nightly distillation away to `rtx2070HttpsRelay` or defers it), and explicitly suspend the `4,300 MiB` floor to `1,000 MiB` (matching G4 and the 2026-12-04 fidelity run).
  - **Option B (`>= 24 GiB` Spot GPU, e.g., L4):** Keep `>= 4,300 MiB` headroom comfortably intact (`24,576 - 12,387 = 12,189 MiB` free); requires explicit owner approval + `d1_cost_estimate.py` check against the `$150/mo` cap.
- **Pinned script:** `orgacell/t4_handoff/cellgemma_v2_t4_blend_gating_probe.py` (SHA-256 `f04c8de2d042b9fbfe0f41bbb73d9cd6bb156329685843134c76906c5eab250b`, CPU `--selftest` verified `PASS` `n = 60`), covering `T4-Exp 1–3` (shrinkage residual blend, zero-label confidence gating, temperature sweep + 1-pass Ridge probe).
- **Kill criterion:** Keep `CellGemma` weight at `0` wherever the validation guard fails; abort immediately if free T4 VRAM falls `< 1,000 MiB` (under Option A waiver) or if latent probe remains `<= 0.094` text baseline.

### 4.4 `P4` — `OrgaCell` GPU Phase 2 (`onco-p4-orgacell-gpu-phase2`)
- **Status:** `NOT_READY` — blocked until `orgacell/gpu_backend.py` merges to `origin/main` in `SocrateAI-Scientific-Oncology-Epigenetics`.
- **Mandatory gate before any claim:** deterministic CPU/GPU parity `max_abs_diff < 1e-5` on the `7x7` reference complex (`orgacell/CPU_TO_GPU_PR_HANDOFF.md`).

---

## 5. Return-Receipt Contract Back to `AureliaDB`

Every completed job returns a SHA-256-sealed JSON receipt (never overwriting `corpus/manifest.json` or `agora-wiki/raw/`) containing:
- `job_id`, `source_commit`, `tasks_sha256`, `hardware_class`, `min_free_vram_mib_observed`, `bf16_enabled` (`false`), `precision`, `wall_seconds`, `is_cpu_fallback` (`false` for real T4 runs; `true` rejected by firewall `F7` from real 7B ledgers), `exit_code` (`2` for `not_run` per `E5`), and `verdict` (`PASS` / `FAIL` / `NOT_MET` / `INCONCLUSIVE`).

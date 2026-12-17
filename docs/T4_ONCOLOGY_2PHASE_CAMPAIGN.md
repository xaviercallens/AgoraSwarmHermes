# Runbook — Oncology NBI Two-Phase GCP Tesla T4 Campaign

*Written 2026-12-17 by Antigravity / Gemini for `xaviercallens/AgoraSwarmHermes`. **Not human-checked.** `Feedback read: REV-2026-12-14-07`. **Research only; no clinical, diagnostic, prognostic, or therapeutic claim.** This PR adds the executable runner and tests; no live GPU run was executed from the CPU devbox.*

- **Demand manifest (merged in `#14`/`#15`):** [`workflows/oncology_t4_gpu_demand_manifest.yaml`](../workflows/oncology_t4_gpu_demand_manifest.yaml)
- **Requirements brief:** [`docs/ONCOLOGY_T4_GPU_REQUIREMENTS_2026_12_17.md`](ONCOLOGY_T4_GPU_REQUIREMENTS_2026_12_17.md)
- **Executable workflow:** [`workflows/oncology_t4_2phase_campaign_workflow.yaml`](../workflows/oncology_t4_2phase_campaign_workflow.yaml)
- **Loop module:** [`src/agora_control/loops/oncology_t4_campaign.py`](../src/agora_control/loops/oncology_t4_campaign.py)
- **Launchers:** [`scripts/run_t4_oncology_2phase_campaign.py`](../scripts/run_t4_oncology_2phase_campaign.py) · [`scripts/run_t4_oncology_2phase_campaign.sh`](../scripts/run_t4_oncology_2phase_campaign.sh)

---

## 1. Exécution sur le nœud GCP Tesla T4 (FR)

Une fois cette PR fusionnée, le contrôleur `AgoraSwarmHermes` (attaché au GPU GCP Tesla T4 `15 360 MiB`, SM 7.5) traite la campagne d'oncologie en **3 étapes strictement séquencées** :

### Étape 0 — Pré-vol (lecture seule, `0 MiB` alloués)
```bash
bash scripts/run_t4_oncology_2phase_campaign.sh --mode check --phase all
bash scripts/run_t4_oncology_2phase_campaign.sh --mode plan --phase all
```
*(Sans GPU, `--mode check` renvoie le code `2` `not_run` conformément à Elenchus `E5`.)*

### Phase 0 — `JEPA-BioLM` B2 (T4) + bancs CPU (exécutés en premier)
```bash
# GPU T4 (>= 11 800 MiB libres au départ, plancher >= 4 300 MiB, BF16 désactivé)
bash scripts/run_t4_oncology_2phase_campaign.sh --mode execute --phase phase0_gpu --biolm-hours 4.0

# CPU pur (0 MiB VRAM : JEPA-LeanLM 41 tâches test_ext + audit NBI 44 cases / 16 contrôles)
CUDA_VISIBLE_DEVICES="" bash scripts/run_t4_oncology_2phase_campaign.sh --mode execute --phase phase0_cpu --leanlm-hours 2.0
```
*Ou les deux enchaînés via `--phase phase0`.* Le reçu scellé SHA-256 est écrit dans `/mnt/disks/disk-socrateai-local-1/agora_control/oncology_t4_campaign/oncology_t4_campaign_receipt.json`.

### Phase 1 — `CellGemma` 16 bits, **Option A** (dérogation `1 000 MiB` sur T4, `$0` incrémental)
Le script **bloque automatiquement** la Phase 1 tant que `phase0_biolm_b2_t4` n'est pas `pass` (dans le même run ou via `--prior-receipt`). Pendant la sonde GPU, il pose `gpu_lease.py` **et** `cellgemma.lock` (Théorème `5.2` `cellgemma_lock_prevents_t4_preemption`), puis les retire dans `finally`.

```bash
bash scripts/run_t4_oncology_2phase_campaign.sh \
  --mode execute \
  --phase phase1 \
  --approve-phase1-waiver \
  --prior-receipt /mnt/disks/disk-socrateai-local-1/agora_control/oncology_t4_campaign/oncology_t4_campaign_receipt.json \
  --confirm-k562-npz /mnt/disks/disk-socrateai-local-1/oncology_data/confirm_k562_v1.npz \
  --cellgemma-dir /mnt/disks/disk-socrateai-local-1/models/cellgemma-e4b \
  --ipsc-bulk /mnt/disks/disk-socrateai-local-1/oncology_data/ipsc_bulk.npz \
  --ipsc-controls /mnt/disks/disk-socrateai-local-1/oncology_data/ipsc_controls.npz
```
- `T4-Exp 1` & `T4-Exp 2` tournent en **`numpy` CPU pur (`0 MiB` VRAM)**.
- `cellgemma_latent_probe.py --embed` tourne en FP16 `batch = 1` (`~15 min` mesurées sur `392` gènes), suivi de `--analyse` sur CPU (rival texte `rho = 0,094`).
- Ajouter `--expect-bulk-sha <SHA>` et `--expect-controls-sha <SHA>` si les empreintes sont épinglées dans le pré-enregistrement.

### Phase 2 — `CellGemma`, **Option B** (GPU Spot `>= 24 GiB`, différée)
Toujours marquée **`deferred_owner_gated`** par défaut et **jamais provisionnée automatiquement**. Elle ne s'exécute que si **toutes** ces conditions sont réunies :
1. Reçus Phase 0 et Phase 1 relus (`--prior-receipt`).
2. Vérification FinOps `HiveMind/scripts/d1_cost_estimate.py` sous le plafond `<= $150/mois`.
3. Au moins un des **4 déclencheurs d'escalade** activé (OOM / `< 1 000 MiB` libre, dépassement de fenêtre T4, `rho` latent battant le rival texte `0,094`, ou `--requires-gt8b-or-finetune`).
4. GPU `>= 24 GiB` (`24 576 MiB`) réellement attaché **et** drapeau explicite `--approve-phase2-spot`.

---

## 2. Guardrails & Firewall Guarantees

| Guardrail | Enforcement |
|---|---|
| **Rule `E5` (fail-closed)** | Missing CUDA returns exit `2` (`not_run`); dry-run requires `--allow-cpu-dry-run` and sets `is_cpu_fallback: true` (blocked from `AureliaDB` 7B ledgers by `F7`). |
| **Rule `R-82` (protected paths)** | `assert_safe_writable` rejects any write inside `/opt/hivemind/t4/`, `.claude/settings.json`, `agora-wiki/raw`, or `corpus/manifest.json`. |
| **SM 7.5 precision** | `bf16_enabled: false` on every step; manifest loader rejects `bf16_allowed != false`. |
| **NBI firewall (`F1/F5/F7`)** | Preflight calls `evaluate_nbi_edge` and verifies all three forbidden edges are denied. |
| **Zero overlap with open PRs** | `6` new files, `0` tracked files modified, `0` overlap with `#7`, `#8`, `#10`, `#12`. |

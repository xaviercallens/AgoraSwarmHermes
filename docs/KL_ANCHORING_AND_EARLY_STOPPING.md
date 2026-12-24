# Ancrage KL à la base & Arrêt anticipé (`run_verified_selftrain.py` — Volet 1 / `G6`)

- **Objectif feuille de route (`ROADMAP.md` Volet 1 & `TODO.md`)** : stabiliser GWAYA (`Qwen3-4B-Instruct-2507`) et JEPA-X (`Qwen2.5-Coder-1.5B-Instruct`) sur le banc v2 en évitant la dérive par rapport au modèle de base observée dans `LL-8` (`-0,087` au tour 1) et `LL-22`.
- **Conformité stricte aux leçons (`docs/LL.md`)** :
  - **`LL-3` (bras de contrôle égal)** : le bras de contrôle non filtré reçoit **exactement le même `kl_beta` et le même nombre de pas de gradient (`max_steps = verified.steps_ran`)** que le bras vérifié ; seules les données d'entraînement diffèrent.
  - **`LL-22` (une variable par nuit)** : les valeurs par défaut (`--kl-beta 0.0 --early-stop-patience 0`) préservent à l'identique le comportement des scripts existants (`run_night_queue_v2.sh`). L'ancrage KL et l'arrêt anticipé s'activent explicitement sur la nuit suivante.
  - **`LL-5` & `LL-23`** : aucune réécriture de dossier existant ; les métriques d'entraînement (`kl_beta`, `mean_train_kl`, `steps_ran`, `best_epoch`, `stopped_early`, `val_loss_history`) sont consignées dans `report.json` sans modifier la règle de promotion.

## Mécanisme zéro VRAM supplémentaire sur Tesla T4 (`15,360 MiB`)

1. **Ancrage KL vers la base gelée (`compute_shifted_kl_torch`)** :
   - Utilise `with peft.disable_adapter(), torch.no_grad():` sur la même instance 4-bit NF4 déjà chargée (**`0 MiB` de VRAM de modèle supplémentaire**).
   - Calcule la divergence KL avant sur les jetons de réponse uniquement (`labels[:, 1:] != -100`) :
     $$\mathcal{L}(\theta) = \mathcal{L}_{\mathrm{CE}}(\theta) + \beta_{\mathrm{KL}}\,\mathrm{KL}\!\left(p_{\mathrm{base}}(\cdot \mid x)\,\|\,p_\theta(\cdot \mid x)\right).$$
2. **Découpage de validation disjoint par prompt (`split_rows_by_prompt`) & Arrêt anticipé (`EarlyStoppingController`)** :
   - Sépare les lignes récoltées par **prompt unique** (zéro fuite train/val, et le jeu `test` n'est jamais touché).
   - Sauvegarde les poids LoRA entraînables en RAM CPU dès que `val_loss < best_val_loss - min_delta`, restaure le meilleur état avant `save_pretrained`, et interrompt l'entraînement après `--early-stop-patience` époques sans amélioration.
3. **Suppression du double ré-entraînement en fin de round** :
   - Sur le dernier tour (`r + 1 == args.rounds`), `adapter_round{r}` n'est plus ré-entraîné une deuxième fois inutilement ; entre deux tours (`r + 1 < args.rounds`), il est rechargé directement depuis `adapter_round{r}` via `PeftModel.from_pretrained`.

## Exemple d'utilisation (nuit suivante, une variable à la fois — `LL-22`)

```bash
python3 scripts/run_verified_selftrain.py \
  --model /path/to/Qwen3-4B-Instruct-2507 \
  --out /mnt/disks/disk-socrateai-local-1/agora_control/verified_runs/night_kl_YYYYMMDD/gwaya \
  --bank v2 --eval-split test --eval-samples 4 --samples 6 \
  --early-stop-patience 2 --val-fraction 0.15 \
  --configs 5e-5:4:8:0.10 5e-5:4:8:0.25
```

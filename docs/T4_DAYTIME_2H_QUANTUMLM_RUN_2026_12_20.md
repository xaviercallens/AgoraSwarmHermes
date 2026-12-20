# Fenêtre GPU Tesla T4 libre (2 h) — Dispatch `quantumlm` (`2026-12-20 13:30–15:30 UTC`)

- **Autorisation propriétaire (`H-GCP`)** : fenêtre diurne libre de 2 heures accordée le `2026-12-20` à `13:30 UTC` (strictement incluse dans la plage autorisée `07:00–16:59 UTC`, avant la file nocturne de `17:00 UTC`).
- **Objectif servi (`GOALS.md`)** : `G5` (`P0` Null-Space `ker(V_0)` LoRA + ratchet honnête) & `Q3-04` (`SocrateAI-Scientific-QuantumComputing`).
- **Job allow-listé exécuté par `scripts/t4_pr_watcher.py` (v0.5.0)** :
  - `agora-ctl t4-exec --mode execute --job quantumlm`
  - **Cible** : `dream-job-4-jepa-quantumlm-7b-ker-v0` (shards vérifiés 2 tours `SocrateAI-Scientific-QuantumComputing`, `FP16 + GradScaler`, `bf16=False`, `>= 4,300 MiB` VRAM libre préservée, bail exclusif `gpu_lease.py`, sortie Disque 2 uniquement).

## Critères d'arrêt & garde-fous

- **VRAM & coexistence (`G0`, `R-82`)** : refus fail-closed (`exit 2`, `not_run`) si `free_vram < 6,200 MiB` ou si `gpu_lease.py status` renvoie `"free": false` ou si `~/ops/PAUSE` existe.
- **Orthogonalité `ker(V_0)`** : rejet automatique si `||B A V_0^T||_F >= 1e-6`.
- **Souveraineté humaine (`H-TIER`)** : aucune promotion automatique ni fusion autonome ; le watcher poste uniquement le reçu JSON `SHA-256` en commentaire de cette PR.

## Enchaînement possible dans la même fenêtre de 2 h (après fusion humaine de PR #28)

Une fois `AgoraSwarmHermes#28` fusionnée sur `main`, la PR `SocrateAI-Scientific-QuantumComputing#29` (déjà munie de son contrat `agora_task:` et du label `agora:t4`, `t4_job: egm_quantum_w25`) pourra être prise automatiquement par le même watcher 15 min dans la même fenêtre `07:00–16:59 UTC` pour exécuter la vérification indépendante **Google EGM** (`qwen2.5-coder:7b` ≠ `gemini-2.5-pro`).

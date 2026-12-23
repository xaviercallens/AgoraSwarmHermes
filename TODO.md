# TODO (2026-12-19)

## Cette nuit (automatique, VM)
- [ ] 17:00 UTC test de fumée puis file v2 : GWAYA, JEPA-X, JEPA-X² GGUF, BioLM — `verified_runs/night_v2_20261219/queue.log`
- [ ] 04:30 UTC arrêt dur ; dream phase 04:45 / 05:00

## Demain matin
- [ ] Lire les reçus : `promote_rule`, `proven_better`, gain vs base et vs contrôle
- [ ] Si un adaptateur GWAYA est promu, repointer `promoted_latest/gwaya_latest.pt` (lien actuel mis de côté : `gwaya_latest.pt.UNPROMOTED_20261219`)
- [ ] Re-vérifier `jepa_x_latest.pt` (promu par l'ancien ratchet)
- [ ] Comprendre pourquoi le lanceur BioLM d'attente s'est arrêté sans journal
- [ ] Vérifier l'état des 6 services HiveMind après la fenêtre de pause

## Ensuite
- [ ] Ancrage KL + arrêt anticipé dans le runner
- [ ] Reproduire l'AUROC-DPO JEPA-X² sur le banc v2
- [ ] Décider si la règle « stabilisation » s'applique aussi au ratchet 5 portes de la dream phase (inchangé à ce jour)
- [ ] AutoevolveAI : crons toujours commentés (« paused for CellGemma »)

## Compagnon junior (décision du 23/12)
- [ ] Essai GWAYA avec `qwen3.5:9b` décisif (`qwen3:14b` en second), pré-enregistré, garde-fou 7,5 %, après DPO v4
- [ ] Servir GWAYA + juge JEPA-X² (ou X³) ensemble sur la T4 sous le plancher de 4 300 MiB : mesurer la mémoire et la latence
- [ ] Boucle de distillation : tâches résolues par le frontier et vérifiées par GWAYA → données du junior (pré-enregistrer)
- [ ] Mesurer la part de tâches prises en charge par le junior (cible 20 % à 40 %), en bout de chaîne Hermes

## Modèle en boucle (décision du 23/12)
- [ ] Pré-enregistrer la comparaison profondeur fixe + KV terminal contre modèle ordinaire (3 graines chacun, seuils modestes)
- [ ] Si elle tient : essai à plus grande échelle, puis étude d'un cœur en boucle pour le compagnon junior

## Plus tard
- [ ] Réseaux et compression (A2, E8, Leech, E24) — voir ROADMAP.md
- [ ] Qwen 4 35B-A3B : quantification E8 / Leech Λ24 maison (OptimalEnergyAI, Optimisation frustrée), puis essai sur carte FPGA

# Roadmap AgoraSwarmHermes (mise à jour 2026-12-19)

Phase actuelle : **stabilisation et amélioration modeste**. Cibles : JEPA-X ≈ 0,70 (0,685 aujourd'hui), GWAYA ≈ 0,75 (0,72-0,73).

## Fait
- Ratchet honnête (évaluation tenue à l'écart, bras de contrôle égal, PR #17), v0.4.0.
- Auto-entraînement vérifié (Python, Qiskit, noyau Lean, AureliaDB en lecture seule) ; banc v2 : 212 tâches, 70 familles, oracles tous auto-contrôlés.
- Règle de promotion « stabilisation » (LL-21), à côté de la règle stricte.

## Volet 1 — GWAYA, tactique (nuit du 19 au 20/12, puis suivantes)
- Base instruct (Qwen3-4B-Instruct-2507) à la place du Qwen2.5-3B non instruct.
- Balayage doux (lr 2e-5 à 1e-4, 1-2 époques, rang 8) contre base, base + réparation et contrôle mélangé.
- Ensuite : ancrage KL à la base, arrêt anticipé, rampe Lean facile (LeanLib).

## Volet 2 — JEPA-X, stratégique (X² puis X³)
- Mesurer JEPA-X² (GGUF fusionné 6 voies) sur le banc v2.
- Reproduire l'AUROC-DPO de l'autre session sur plus que 8 tâches.
- JEPA comme reclasseur meilleur-de-n ; X³ = spécialistes Lean + quantique + bio validés par famille.

## Plus tard — réseaux et compression (A2, E8, Leech, E24)
- Quantification E8 / Leech (OptimalEnergyAI H1.5, LLVQ arXiv 2603.11021, QuIP#) pour libérer de la VRAM sur le T4.
- A2 comme régulariseur de géométrie latente JEPA.
- Toujours en A/B préenregistré ; pas avant que les volets 1 et 2 soient stables.

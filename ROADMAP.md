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

## Objectif (décision du propriétaire, 23/12) — compagnon junior open-weight pour Hermes
- Sur **une seule T4** : GWAYA (vérificateur) + un juge JEPA-X² ou X³, servis ensemble à Hermes comme **compagnon junior**.
- Il prend en charge **20 % à 40 %** des tâches (développement et tâches simples) ; le modèle frontier reste l'expert, en maître.
- **Auto-apprentissage et distillation** : les tâches résolues par le frontier et vérifiées par GWAYA deviennent des données d'entraînement du junior.
- **Modèles : série Qwen 3** pour l'instant. Vérificateur décisif en essai : `qwen3.5:9b` (tient entièrement sur la T4) ; `qwen3:14b` en second.
- Résultats acquis (22-23/12) : GWAYA 7B seul à 5,3 % d'erreurs validées sur HumanEval (v3) ; 3B et échelle 3B→7B rejetés (11-12 %).
  JEPA-X² DPO v4 en cours sur des données neutres en longueur ; JEPA-X³ révisé (vues « difficiles en surface ») pré-enregistré.
- Seuils modestes, fixés avant chaque essai ; contrôles honnêtes gardés.

## Boucles de 100 PR guidées (décision du propriétaire, 24/12)
- 10 boucles de 100 PR simples (maintenance, puis tests, puis améliorations) sur 5 dépôts publics récents (Lean, Rust, bio, quantique).
- Le junior (`qwen3.5:9b` + juge JEPA-X²) fait le travail ; le frontier guide, vérifie et corrige.
  Cibles : **10 %** de succès directs, **20 %** après une correction. Après chaque boucle : ré-entraînement, gain mesuré contre un seuil de **5 points**.
- Plan, pré-enregistrement de la boucle 1 et protocole d'entraînement : `docs/junior_pr_loops/` ; outil : `scripts/run_junior_pr_loop.py`.
- Essai à blanc du 25/12 (5 tâches faciles, un dépôt bio) : 4 succès directs, 1 après correction, 5 PR ; il valide l'outil,
  pas le junior (guides trop explicites). Rapport : `docs/junior_pr_loops/DRYRUN_REPORT_2026-12-25.md`.
- **Contrôle d'accord (décision du 25/12)** : l'étape d'accord de GWAYA devient un contrôle de la boucle. Les tirages qui
  passent toutes les portes sont regroupés par résultat normalisé ; le candidat retenu est le premier du plus grand groupe,
  marqué `AGREED` ou `SINGLE`. C'est un contrôle, pas une porte : les cibles 10 % / 20 % ne changent pas.
- **Superviseur de boucle (décision du 25/12)** : `scripts/junior_loop_supervisor.py` enchaîne les étapes mécaniques, une par
  tic, reprend après un redémarrage de la VM, publie son état en AMCP et ouvre une file de revue aux autres agents de code
  (avis consultatif par défaut). Guide : `docs/junior_pr_loops/OPERATIONS.md`. Unités systemd écrites, **non installées**.
- État : amendement 2 du pré-enregistrement écrit avant tout tirage du pilote ; **pilote et boucle 1 non lancés**.
- **Après la boucle 1 (décision du 25/12)** : rejouer le juge JEPA-X² sur tous les tirages gardés, le calibrer puis le
  ré-entraîner sur ces candidats réels ; distiller le générateur ; préparer la pile complète GWAYA + JEPA-X² pour la boucle 2,
  où une règle pré-enregistrée pourra alléger la revue des candidats `AGREED` au-dessus du seuil du juge, sous un garde-fou
  sur le taux de faux accepts. Chaque étape a son petit pré-enregistrement, seuils modestes.

## Évolution retenue (23/12) — modèle en boucle à profondeur fixe + cache KV terminal
- Résultat E7b-2 (100M tokens, 120M paramètres) : les deux bras en boucle ont une perplexité **7 à 12 % plus basse** que le modèle
  ordinaire de même mémoire, sur code, maths et prose ; le partage du cache KV terminal divise sa mémoire par **3** sans coût mesurable.
  Le prior de profondeur appris, lui, est rejeté (moins bon que la profondeur fixe sur les 2 graines).
- Limite : le modèle ordinaire n'a qu'une graine et la comparaison n'était pas une porte de l'essai : à confirmer.
- Suite proposée : comparaison dédiée pré-enregistrée (profondeur fixe + KV terminal contre modèle ordinaire, 3 graines chacun, seuils
  modestes), puis essai à plus grande échelle ; à terme, un tel cœur pourrait servir le compagnon junior en laissant plus de place sur la T4.

## Plus tard — réseaux et compression (A2, E8, Leech, E24)
- Quantification E8 / Leech (OptimalEnergyAI H1.5, LLVQ arXiv 2603.11021, QuIP#) pour libérer de la VRAM sur le T4.
- A2 comme régulariseur de géométrie latente JEPA.
- **Qwen 4 (35B-A3B) gardé en réserve** : 37 Go en Q4_K_M, ne tient pas sur cette VM (29 Go de RAM + T4). À reprendre avec
  notre propre quantification sur réseaux **E8 / Leech Λ24** (travaux OptimalEnergyAI et Optimisation frustrée), puis sur une **carte FPGA**.
- Toujours en A/B préenregistré ; pas avant que les volets 1 et 2 soient stables.

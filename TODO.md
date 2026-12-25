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

## Boucles de 100 PR guidées (décision du 24/12) — `docs/junior_pr_loops/`
- [ ] Propriétaire : choisir les 5 dépôts publics, le rythme (heures de GPU) et la répartition maintenance / tests / améliorations
- [ ] Frontier : inventaire d'environ 130 tâches (guide, fichiers permis, contrôles, test d'acceptation), tirage `draw-sets`, `freeze`, `selfcheck`
- [ ] Remplir la section 14 du pré-enregistrement (`PREREG_LOOP1.md`) avant tout appel au junior
- [ ] Pilote de 10 tâches (valide l'outil seulement), puis la boucle 1 et son jeu d'ancrage de 20 tâches
- [ ] Vérifier sur un vrai dépôt : build Lean / Rust préparé dans le bac à sable, commits sans adresse e-mail acceptés par GitHub
- [x] Essai à blanc de 5 tâches (25/12) : 4 directs, 1 après correction ; rapport dans `docs/junior_pr_loops/`
- [x] Amendement 2 du pré-enregistrement (25/12, avant tout tirage du pilote) : niveau des guides, style dans les `checks`,
      `expect_base` et `tool_probe` partout, contrôle d'accord, superviseur, revues distantes consultatives
- [ ] Frontier : récrire les guides de l'inventaire au niveau fixé (but, défaut et preuve, comportement attendu, règles ;
      ni lignes à copier ni texte de remplacement) et ajouter les commandes de style aux `checks`
- [ ] Propriétaire : installer les unités du superviseur (`scripts/install_junior_loop_supervisor.sh --install`), puis
      enregistrer le run (`junior_loop_supervisor.sh register`) depuis un checkout gelé
- [ ] Propriétaire : dire `--prs open` (ou `skip`) pour la boucle 1 ; laisser ou non `--accept-remote-after-hours` (éteint par défaut)
- [ ] Remplir les trois lignes que l'amendement 2 ajoute à la section 14 (commit du checkout gelé, `prs`, revues distantes)
- [ ] Première nuit sous superviseur : lire `STATUS.md` et les événements AMCP `loop` ; vérifier une reprise après redémarrage
- [ ] Après la boucle 1 : export d'entraînement, pré-enregistrements du juge et du générateur (`TRAINING_PROTOCOL.md`)
- [ ] Après la boucle 1 : rejouer le juge JEPA-X² sur les tirages gardés, le calibrer (AUROC sur les grappes tenues à l'écart,
      taux de `ok` des candidats `AGREED` contre `SINGLE`), puis le ré-entraîner ; jamais sur le jeu d'ancrage
- [ ] Boucle 2 : pré-enregistrer la règle « `AGREED` + juge au-dessus du seuil » et son garde-fou sur les faux accepts
- [ ] Règle des retours : elle refuse aussi les idiomes courants qu'un test caché partage avec le code visible
      (`with pytest.raises(ValueError):`) ; proposition d'amendement dans `docs/junior_pr_loops/OPERATIONS.md`, « Open points »
- [ ] Binaires périmés : un répertoire cible Cargo par commit de base, si un fichier hors de la tâche diffère entre deux bases

## Boucle 2 (décision du 25/12, outils de format activés) — `docs/junior_pr_loops/IMPLEMENTATION_PLAN_LOOP2.md`
- [ ] Étape 0 : feuille de route, TODO, plan d'implémentation
- [ ] Étape 1 : heuristiques de prompt (liste de contrôle, conventions Rust / Lean / Python), interrupteur `prompt_heuristics`
- [ ] Étape 2 : squelette de test et un exemple réussi (`test_skeleton`, `fewshot`, `freeze --fewshot-file`)
- [ ] Étape 3 : tirages par catégorie (`draws_by_category`), `think_for` en option
- [ ] Étape 4 : bloc sans `FILE:` (`strict_blocks`), lint des nouveaux fichiers (`lint_new_files`), commentaire de doc (`doc_check`)
- [ ] Étape 5 : outils après l'édition (`post_edit_tools`), « junior seul » et « junior + outils » dans le reçu
- [ ] Étape 6 : auto-réparation mécanique, tentatives 2 à 5 (`self_repair`), étapes du superviseur
- [ ] Étape 7 : brouillon de pré-enregistrement de la boucle 2 (`PREREG_LOOP2.md`)
- [ ] Après le scellement de la boucle 1 : mettre le checkout du superviseur sur `main` fusionné
- [ ] Vérification sur les 10 tâches de réserve de la boucle 1 (bras 0 contre bras 1, mêmes graines, revue à l'aveugle), puis décision
- [ ] Inventaire de la boucle 2 : 100 nouvelles tâches principales + les 20 mêmes ancrages + 10 réserves ; gel, puis lancement
- [ ] Plus tard : distillation LoRA du générateur après les boucles 1 et 2 (pré-enregistrée, ancrages et réserves tenus à l'écart)

## Modèle en boucle (décision du 23/12)
- [ ] Pré-enregistrer la comparaison profondeur fixe + KV terminal contre modèle ordinaire (3 graines chacun, seuils modestes)
- [ ] Si elle tient : essai à plus grande échelle, puis étude d'un cœur en boucle pour le compagnon junior

## Plus tard
- [ ] Réseaux et compression (A2, E8, Leech, E24) — voir ROADMAP.md
- [ ] Qwen 4 35B-A3B : quantification E8 / Leech Λ24 maison (OptimalEnergyAI, Optimisation frustrée), puis essai sur carte FPGA

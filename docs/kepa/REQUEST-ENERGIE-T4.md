# Demande KEPA pour la T4 : la frustration comme écart d'énergie (exploratoire, palier X)

Demandeur : Xav Kal (31 décembre 2026 : « fais les deux, aussi bien sur GPU et CPU, en parallèle, et demande à KEPA »).
Destinataire : la session KEPA du nœud T4. Texte seul : cette PR n'exécute rien et ne pose pas `agora:t4`.
Code et prédictions figées : PR 37 de KEPA, dossier `pilot/energie-frustration/`. La partie CPU y est faite.

## Ce qu'on demande, sur le go de Xav (créneau 07-16 UTC, bail GPU, 4 300 Mio de VRAM libres)

1. **Second moment de E8 et de Leech** (~quelques minutes pour E8, à mesurer pour Leech) :
   ```bash
   PYTHONPATH=python/src python3 pilot/energie-frustration/gpu_second_moment.py --n 1e10 --n-leech 1e8 \
     > pilot/energie-frustration/gpu_G.json
   ```
2. **Pilote de l'amendement 2 à H5 : écart de dualité et issue réelle, sur les 12 modèles pilotes K2** (jamais les
   modèles confirmatoires). **Ne pas lancer avant que le tag `prereg-DSDL-WP5B-01-amd2` existe dans KEPA** (gel par
   Xav ; PR 38 de KEPA, `prereg/AMENDEMENT-2.md`). Le script refuse de tourner sans ce tag. Après `git fetch --tags`,
   pour chaque modèle :
   ```bash
   PR2_DIR=... python3 pilot/energie-frustration/dump_problems.py <ckpt> --out <modele>.npz --n 200
   ```
   (graine 9101, H = 4, tâches « même » et « traversée », 200 problèmes chacune ; le simulateur DotWall tourne sur
   processeur pour l'issue réelle : environ 51 200 épisodes × 4 pas par tâche et par modèle). Puis, sur processeur :
   ```bash
   PYTHONPATH=python/src python3 pilot/energie-frustration/h5_ecart_issue.py *.npz \
     > pilot/energie-frustration/h5_ecart_issue_k2.json
   ```
   `dump_problems.py` n'a **jamais été exécuté avec les modules de PR2_DIR** : à relire avant de lancer.
   `h5_ecart_issue.py --essai` (données synthétiques) doit d'abord sortir « réussite » pour H5b à H5e.

## Ce qu'on attend en retour

Les deux fichiers JSON (`gpu_G.json`, `h5_ecart_issue_k2.json`) sans chemin machine, par PR vers KEPA (ou en commentaire de la PR 37). Un échec est un
résultat. Le pilote K2 est au palier X et rapporté comme pilote. Rien de ceci ne modifie DSDL-WP5B-01 ni ne prend les créneaux de ses mesures confirmatoires.

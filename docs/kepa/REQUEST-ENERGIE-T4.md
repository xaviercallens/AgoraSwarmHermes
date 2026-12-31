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
2. **Écart d'énergie sur les 12 modèles pilotes K2** (jamais les modèles confirmatoires) : pour chaque modèle,
   ```bash
   PR2_DIR=... python3 pilot/energie-frustration/dump_problems.py <ckpt> --out <modele>.npz --n 200
   ```
   puis, sur processeur, `gap_from_dump.py *.npz > pilot/energie-frustration/gaps_k2.json`. Le script de dump reprend
   `pilot/h4-complet/mesurer.py` et **n'a jamais été exécuté** : à relire avant de lancer.

## Ce qu'on attend en retour

Les deux fichiers JSON sans chemin machine, par PR vers KEPA (ou en commentaire de la PR 37). Un échec est un
résultat. Rien de ceci ne touche DSDL-WP5B-01 ni les créneaux de ses mesures confirmatoires.

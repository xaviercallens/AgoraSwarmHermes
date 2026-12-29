# DualScale-OptDL : demande de pilote exploratoire sur la Tesla T4 (07–16 UTC)

Source : https://github.com/xaviercallens/DualScale-OptDL (`main` @ `cf38605`, `PR #36` `WP12` @ `c5f732f`, `PR #34` tag `prereg/DSDL-WP12-GPU-HARNESS-HODGE-SCALE-01`). Demandé par le propriétaire (« Essaye la T4 si dispos la rtx 2070 est prise »).

- **Diagnostic d'horaire (17:55 UTC, 29 déc. 2026) :** la VM `socreateai-agora-hermes-node1` est `RUNNING`, mais `17:00–07:00 UTC` appartient à la file nocturne et aux tâches dream post-training qui tournent sans prendre le bail interactif. Conformément aux règles de coexistence du centre de contrôle, **aucun job GPU interactif n'est lancé entre 17:00 et 07:00 UTC**.
- **Fenêtre d'exécution autorisée :** créneaux **`07:00–16:59 UTC` uniquement**, après vérification `gpu_lease.py status` (`"free": true`), prise de bail `gpu_lease.py acquire --ttl 1800` et libération garantie dans `finally` / `trap` (`gpu_lease.py release`).
- **Coexistence VRAM & précision SM 7.5 :** profil pré-calculé `tesla_t4_16gb` (`WP12`) à **`3 470,01 MiB`** de pic VRAM sur `15 360 MiB`, laissant **`11 889,99 MiB >= 4 300 MiB`** de marge libre obligatoire ; `FP16` uniquement (`bf16=False`), `taskset -c 2-7` (cœur `0` préservé).
- **Pas de label `agora:t4` :** les `t4_job` pré-câblés (`jepa_x`, `gwaya`, `gwen`, `quantumlm`, `biolm`, `seclm`) n'exécutent que le pas proxy `P0` interne et ne couvrent pas `DualScale-OptDL`. Le propriétaire du nœud (ou `claude-code-hermes` sous contrôle `T0`) lance les commandes courtes de `REQUEST-T4.md` à l'ouverture de la fenêtre `07–16 UTC`.
- **Résultats attendus :** retour par PR dans `xaviercallens/DualScale-OptDL` sous `pilot/t4/` (palier `proposed Tier B/X`, aucune promotion automatique). Rien n'est créé ni modifié sur GCP.

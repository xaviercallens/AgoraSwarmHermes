# KEPA : demande de pilote exploratoire sur le T4

Source : https://github.com/xaviercallens/SocrateAI-Scientific-Kepa (PR 4). Autorisé par Xav (« Oui sur la T4, selon les plans, disponible, en utilisant le lock »).

- Fenêtre : créneaux 07-16 UTC uniquement, avec `gpu_lease.py acquire` avant et `release` après. Rien entre 17:00 et 07:00 UTC.
- Ne pas lancer d'entraînement long : seules les tâches T02 à T04 de `REQUEST-C-T4.md`, palier X (exploratoire).
- Le label `agora:t4` n'est pas posé : les `t4_job` connus (jepa_x, gwaya, gwen, quantumlm, biolm) ne couvrent pas KEPA. Le propriétaire du nœud décide comment lancer.
- Résultats attendus en PR dans KEPA sous `pilot/t4/`. Rien n'est créé sur GCP.
- `REQUEST-C-T4.md` est le brouillon de KEPA. L'enveloppe AMCP non signée (`amcp-t4.json`) reste dans le dépôt KEPA, `ops/amcp/`.


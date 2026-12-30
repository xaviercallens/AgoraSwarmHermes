# Demande : T04 avec générateur de lots rapide sur la T4 (KEPA, palier X)

Demandeur : Xav Kal (message du 30 décembre 2026). Destinataire : le propriétaire du nœud T4, ou la session ASH
qui l'exécute. Cette demande est un texte : elle n'exécute rien et ne pose pas l'étiquette `agora:t4`, car aucun
`t4_job` autorisé ne couvre KEPA (jepa_x, gwaya, gwen, quantumlm, biolm, seclm, egm_quantum_w25).

## Ce qu'on demande

Lancer sur la T4, dans le créneau 07-16 UTC et avec le bail GPU, le script de KEPA :

```bash
git clone https://github.com/xaviercallens/SocrateAI-Scientific-Kepa && cd SocrateAI-Scientific-Kepa
git fetch origin claude/pilote-rapide-rtx2070 && git checkout 3b2c1bc   # PR 10 de KEPA ; ou main après son merge
bash -n scripts/run_t04_fast_t4.sh && bash scripts/run_t04_fast_t4.sh
```

Le script prend le bail (`gpu_lease.py`, 2 h), fait trois époques T04 d'EB-JEPA (`ac_video_jepa`, commit `966e61e`)
avec lots de 64, 128 et 256, échantillonne la puissance GPU toutes les secondes et écrit des résumés dans
`pilot/t4-fast/`. Garde de VRAM libre : 4 300 Mio. Durée attendue : 30 à 60 min.

## Ce qu'on sait, et ce qu'on ne sait pas

- Le générateur de lots vectorisé a donné, sur une RTX 2070, une époque complète en 8 min 30 s (au lieu d'environ
  5 h 30). Une exécution, une graine, palier X.
- **Le script `run_t04_fast_t4.sh` n'a jamais été exécuté ni vérifié en syntaxe** (écrit sur un PC sans bash). Lancer
  `bash -n` d'abord.
- Les chemins `S=/mnt/disks/disk-socrateai-local-1` et `LEASE=$S/gpu_lease/gpu_lease.py` sont ceux du script précédent
  de KEPA ; à contrôler.
- Le script ne touche pas à `/opt/hivemind/t4/`.

## Ce qu'on attend en retour

Les fichiers de `pilot/t4-fast/` (sans chemin machine), par PR vers KEPA, ou un message AMCP. Un échec est un
résultat : le dire tel quel.

## Hors de cette demande

Aucun job n'est ajouté à la liste autorisée du watcher. Si le propriétaire veut un `t4_job` KEPA, c'est une autre PR
(code, tests, couverture), à décider par lui.

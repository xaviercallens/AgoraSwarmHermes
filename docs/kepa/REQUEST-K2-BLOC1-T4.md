# Demande 1 de la journée T4 : graines supplémentaires du balayage de pas K2 (KEPA, palier X)

Demandeur : Xav Kal (message du 31 décembre 2026 : plan de la journée T4, PR données en itération à la session ASH).
Destinataire : le propriétaire du nœud T4 ou la session ASH qui l'exécute. Texte seul : cette PR n'exécute rien et ne
pose pas `agora:t4` (aucun `t4_job` autorisé ne couvre KEPA).

## Ce qu'on demande

Dans le créneau 07-16 UTC, avec le bail GPU, et sur la branche `claude/k2-quantificateur` du dépôt KEPA au commit
`fa056bc` (PR 15 de KEPA, ou main après son merge) :

```bash
git clone https://github.com/xaviercallens/SocrateAI-Scientific-Kepa && cd SocrateAI-Scientific-Kepa
git fetch origin claude/k2-quantificateur && git checkout fa056bc
bash -n scripts/run_k2_t4.sh && ALPHAS="0.25 0.125" SEEDS="4 5" TAG=t4-k2b bash scripts/run_k2_t4.sh
```

14 époques (graines 4 et 5 ; sans quantificateur, puis Z, E8 et Leech à chaque pas), environ 8 min chacune sur la T4,
soit environ 2 h. Résumés dans `pilot/t4-k2b/`. Garde de VRAM libre : 4 300 Mio.

## Pourquoi

Le balayage de la RTX 2070 (3 graines) montre qu'à pas 0,125 l'ordre des réseaux s'inverse (Z meilleur que E8 et Leech
d'environ 2 %, même signe sur les 3 graines) et qu'à 0,25 il est faible. Avec 3 graines on ne peut pas dire si c'est un
effet ou du bruit. Cinq graines à ces deux pas, sur une autre carte, permettent de trancher mieux.

## Ce qu'on sait, et ce qu'on ne sait pas

- Le script est paramétrable depuis le dernier commit (`ALPHAS`, `SEEDS`, `KINDS`, `TAG`) et **cette version n'a pas été
  exécutée**. La version précédente a tourné sur la T4 sans modification (PR 16 de KEPA). `bash -n` d'abord.
- Palier X : une époque par essai, perte de prédiction d'entraînement, pas d'évaluation de planification.

## Ce qu'on attend en retour

Les fichiers de `pilot/t4-k2b/` sans chemin machine, par PR vers KEPA, ou un commentaire ici. Un échec est un résultat.
La demande suivante de la journée dépendra de ce résultat.

# Conception : un `t4_job` KEPA pour que le watcher lance les blocs sans intervention (proposition, texte seul)

Demandeur : Xav Kal (31 décembre 2026 : « PR sur AgoraSwarmHermes pour que ça parte sans moi »). Statut : **proposition de
conception, aucun code**. À implémenter par la session ASH, qui connaît le dépôt, ses tests et sa règle de couverture.

## Pourquoi

Aujourd'hui, un bloc de calcul KEPA ne part que sur le go du propriétaire, par une demande en texte (PR 82, PR 85) :
aucun `t4_job` autorisé ne couvre KEPA (`jepa_x`, `gwaya`, `gwen`, `quantumlm`, `biolm`, `seclm`, `egm_quantum_w25`).
`t4-exec` exécute en outre une étape « proxy P0 » fixe (voir `T4_JOB_DESCRIPTION`), pas une commande quelconque.

## Proposition : sur le modèle de `EGM_JOBS`

`EGM_JOBS` associe un nom de job à une commande `agora-ctl` fixe qui s'exécute depuis le dépôt du watcher. On ajoute de même
des jobs KEPA, **chacun une commande fixe** :

| `t4_job` | Ce qu'il fait | VRAM libre exigée |
|---|---|---|
| `kepa_k2_seeds` | `scripts/run_k2_t4.sh` avec `ALPHAS="0.25 0.125" SEEDS="4 5" TAG=t4-k2b` | 4 300 Mio |
| `kepa_k2_knee` | idem avec `ALPHAS="0.35 0.18" SEEDS="1 2 3" KINDS="z e8 leech" TAG=t4-k2c` | 4 300 Mio |

Les paramètres ne viennent **jamais** de la PR : ils sont dans l'énumération. Un nouveau bloc = une nouvelle ligne, par PR
du propriétaire.

## Garde-fous (à tester)

1. **Rien de la PR n'est exécuté.** Le script vient d'un clone de KEPA sur le disque du nœud, **épinglé sur un commit**
   écrit dans un fichier de l'ASH (par exemple `config/kepa_t4_pin.json` : `{"repo": "...", "commit": "<sha>", "script_sha256": "..."}`),
   modifié seulement par une PR du propriétaire. Le watcher refuse si le HEAD du clone n'est pas ce commit ou si le hash du
   script diffère.
2. **Créneau 07-16 UTC, bail GPU, 4 300 Mio de VRAM libre, `~/ops/PAUSE`** : comme les autres jobs. Aucun lancement après
   15 h 10 UTC (une époque dure environ 8 min ; le job s'arrête proprement entre deux époques s'il dépasse 16 h).
3. **Une tentative par commit de tête**, reçu en commentaire avec un résumé **dans une liste blanche** (pas la sortie brute) :
   nombre d'époques terminées, perte de prédiction par configuration, durée, VRAM max, énergie approchée.
4. **Honnêteté du verdict** (règles de l'audit du 26 décembre) : jamais `pass` si le CUDA n'a pas été utilisé, si le GPU n'est
   pas un Tesla T4 ou si une époque a échoué ; le script reste « non vérifié » tant qu'agy n'a pas relu la version épinglée.
5. **Sorties** sur le disque 2 uniquement ; résumés sans chemin machine, déposés pour une PR vers KEPA.
6. Tests (couverture ≥ 95 % de `agora_control`) : job inconnu refusé ; commit non épinglé refusé ; paramètre injecté dans
   le corps de la PR ignoré ; hors créneau ; bail pris ; VRAM insuffisante ; script absent ; reçu sans CUDA marqué `not_run`.

## Limites de cette proposition

- Le script KEPA n'a été exécuté sur la T4 que dans sa version précédente (PR 16 de KEPA) ; la version paramétrable ne l'a
  pas été.
- Les deux jobs ci-dessus ne couvrent que les blocs 1 et 2 de la journée du 31 décembre. Les blocs 3 et 4 (débit réel,
  évaluation en aval, rotation) attendent du code KEPA qui n'est pas encore écrit.
- Le merge de cette conception et du code reste au propriétaire (règle de frontière humaine).

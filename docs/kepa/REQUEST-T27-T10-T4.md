# Demande KEPA pour la journée T4 du 31 décembre 2026 : T27 (A/A d'énergie) et T10 (largeur 528), palier X

Demandeur : Xav Kal (31 décembre 2026 : « aligne-toi d'abord avec l'autre session pour la journée sur GPU T4 et les PR »).
Destinataire : le propriétaire du nœud T4 ou la session ASH qui l'exécute. Texte seul : cette PR n'exécute rien et ne
pose pas `agora:t4`. Elle s'ajoute aux demandes de la session KEPA du nœud (PR 85, bloc 1 ; PR 86, conception du job).

## Ce qu'on demande

Sur le go de Xav, dans le créneau 07-16 UTC, avec le bail GPU, depuis un clone de KEPA à jour (PR 30 de KEPA, ou main
après son merge) :

```bash
git clone https://github.com/xaviercallens/SocrateAI-Scientific-Kepa && cd SocrateAI-Scientific-Kepa
git fetch origin claude/journee-t4-31-dec && git checkout claude/journee-t4-31-dec
bash -n scripts/run_t27_t10_t4.sh && bash scripts/run_t27_t10_t4.sh          # PARTS="aa t10 budget" par défaut
```

| Partie | Durée | Contenu |
|---|---|---|
| `aa` | ~20 min | T27 : témoin A/A d'énergie NVML (NC3, écart ≤ 3 %), 10 paires de Williams |
| `t10` | ~1 h 35 | T10 : largeur 528, bras none/z/e8/leech, pas 0,5, graines 1 à 3, une époque (à comparer à `pilot/t4-k2/`, à 512) |
| `budget` | ~25 min | budget de T15 : Leech 528, graine 1, trois époques ; le modèle est jeté |

On peut lancer une partie seule : `PARTS=aa bash scripts/run_t27_t10_t4.sh`.

## Place dans la journée

- **`aa` exige un GPU sans autre processus de calcul** : NVML compte tout le GPU. Le script refuse sinon (`UNMEASURED`,
  résultat valable). Proposition : `aa` juste après la fin du bloc 1 (vers 09 h 20 UTC), avant le bloc 2, en déchargeant
  aussi les modèles Ollama si le propriétaire le veut (le script ne touche pas à Ollama).
- `t10` et `budget` : après `aa`, ou après le bloc 2 ; l'ordre est au choix de Xav. Total des trois parties : ~2 h 20.
- Mêmes règles que les blocs de la session du nœud : bail `claude-code-kepa-t4`, 4 300 Mio de VRAM libres, aucune
  époque lancée après 15 h 10 UTC.

## Points d'alignement entre les deux sessions KEPA

1. **Largeur.** Xav a fixé d = 528 le 31 décembre (décision D-T10-LARGEUR, PR 29 de KEPA). Les blocs 1 et 2 restent à 512
   pour rester comparables au balayage K2 ; ce qui doit préparer les mesures confirmatoires passe à 528.
2. **Évaluation de planification avant le gel (bloc 3).** Mesurer le taux de réussite de la planification sur les modèles
   K2 avant le gel rend H3 non aveugle, comme H4 l'est déjà. C'est permis au palier X, mais le préenregistrement doit le
   dire avant le gel. Décision à Xav.
3. **Conception du job (PR 86).** Si elle est retenue, une ligne `kepa_t27_t10` (commande fixe : ce script, épinglé) et,
   pour `aa`, un contrôle « aucun autre processus de calcul sur le GPU » dans le watcher.

## Ce qu'on attend en retour

`pilot/t4-t27-t10/` sans chemin machine, par PR vers KEPA (étapes T10 et T27 : lignes `- Étape : T10` et
`- Étape : T27` dans `RESULTS_LOG.md`), ou un commentaire ici. Un échec ou un `UNMEASURED` est un résultat.
Le script n'a jamais tourné sur la T4 : `bash -n` d'abord.

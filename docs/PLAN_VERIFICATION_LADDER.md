# Plan d'implémentation : échelle de vérification et routeur producteur / vérificateur

31 déc. 2026 · rédigé par une IA (Claude Code) à la demande de Xav · objectif `G6` · boucle `L-LADDER-01`

Ce plan met en œuvre la proposition `docs/PROPOSAL_VERIFICATION_LADDER_ROUTER.md`. Il ne pose aucun palier. Les seuils sont ceux de la proposition et restent à confirmer par Xav.

## Ce qui existe déjà

Le commit `67227c1` a ajouté au routeur (`src/agora_control/routing.py`) :

- le type de vérification d'une tâche (`verification_kind` : `exact`, `recompute`, `review`, `human`) et les niveaux exigés ;
- le drapeau de file d'attente (`queued_for_review_capacity`) quand trop de lots attendent leur relecture ;
- le compte des résultats acceptés ou refusés par un vérificateur (`RoutingTelemetry.record_outcome`).

Il manque tout ce qui applique les règles 5 à 10 de la proposition par la machine, le choix du couple producteur et vérificateur, et le tableau de bord par modèle.

## Phases

| Phase | Contenu | Matériel | Quand |
| --- | --- | --- | --- |
| A | Lots A et B : huit modules Python avec leurs tests (WP1 à WP8) | Processeur seulement | Dès la fin du travail en cours sur la T4 |
| B | Lot C : Mathlib dans l'index de prémisses, encodeur « X3R3 pour Lean », service sur la RTX 2070 (WP9 à WP11) | T4 sous bail, RTX 2070 | Après le travail KEPA sur les deux cartes, et sur le feu vert de Xav |

La phase B demande un préenregistrement gelé (`docs/E_X3R3_LEAN_EQUIV_PREREGISTRATION_DRAFT.md` est un brouillon). Rien de la phase B n'est lancé par ce plan.

Hors de ce dépôt, donc hors de ce plan : la porte Lean en une invocation (dépôt GWAYA), le serveur Lean parallèle (rama-check), l'abstention du routeur par mots-clés de HiveMind.

## Qui fait quoi

La boucle `configs/loops/verification_ladder_loop.yaml` fixe les rôles. Le producteur n'est jamais le vérificateur, et le vérificateur est d'une autre famille de modèles.

| Rôle | Qui | Modèle |
| --- | --- | --- |
| Orchestration, intégration, compte rendu | Claude Code (session du nœud) | Fable |
| Écriture des modules et des tests | Claude Code, agents du workflow | Sonnet |
| Tâches mécaniques (journal des changements, câblage) | Claude Code, agents du workflow | Haiku |
| Porte interne : relecture hostile avec mutants | Claude Code, agents du workflow | Opus |
| Vérification croisée, à l'aveugle, avec erreur témoin | agy (Gemini) | autre famille |
| Paliers, tags, publications | Xav | humain |

La porte interne (Opus) ne vaut pas vérification indépendante : c'est la même famille que le producteur. Elle sert à livrer un lot propre à agy.

## Lots

La règle 9 (pas plus de deux lots en attente de relecture par dépôt) s'applique à ce plan lui-même : deux lots, deux PR, deux relectures d'agy.

| Lot | Modules | Relecture |
| --- | --- | --- |
| A, règles par la machine | WP1 niveaux et tampon, WP2 périmètre, WP3 archive à l'aveugle, WP4 erreur témoin, WP5 capacité de relecture | agy, archive sans résultats, une erreur témoin |
| B, routeur | WP6 tableau de bord, WP7 couple producteur et vérificateur, WP8 commandes `agora-ctl ladder` | agy, archive sans résultats, une erreur témoin |

## Mesures et critères d'arrêt

| Mesure | Critère d'arrêt |
| --- | --- |
| Taux de détection des erreurs témoins par agy, sur cinq lots | Moins de 2 sur 5 : les rapports d'agy ne comptent plus seuls comme niveau 3 |
| Lots en attente de relecture par dépôt | Plus de 2 pendant plus d'une semaine : le plafond n'est pas appliqué, on corrige avant d'aller plus loin |
| Lot refusé au niveau 1 deux fois après réparation | Arrêt et compte rendu à Xav |
| Désaccord entre deux vérificateurs | Montée vers l'autre famille ou vers Xav ; on ne compte pas les votes |

## Spécifications des modules

Règles communes à tous les modules :

- Un module par fichier dans `src/agora_control/ladder/`, avec son fichier de tests `tests/test_ladder_<nom>.py`. Bibliothèque standard seulement, plus `yaml` déjà présent.
- Fonctions pures quand c'est possible : l'heure, l'aléa et les chemins sont des arguments. Aucun appel réseau dans les tests.
- Tout refus est explicite (`ValueError` ou verdict négatif). En cas de doute, le code refuse.
- Chaque contrôle a un témoin qui doit échouer : un test qui montre que le contrôle rejette bien ce qu'il doit rejeter.
- Couverture de 100 % des lignes du module par son fichier de tests. Code, noms et commentaires en anglais. Aucun chemin de machine.
- Un module ne modifie aucun fichier existant, sauf WP7 (`routing.py`) et WP8 (`cli.py`, `loops/pr_swarm_loop.py`, `CHANGELOG.md`, guide).

### WP1 : `ladder/levels.py` (règles 5 et 10)

- `LEVEL_NAMES` : 0 aucun, 1 machine exacte, 2 recalcul indépendant, 3 relecture à l'aveugle par une autre famille, 4 spécialiste humain.
- `Check` (gelé) : `level`, `verifier`, `family`, `passed`, `blind` (faux par défaut), `canary_found` (`True`, `False` ou `None` si aucune erreur témoin).
- `levels_passed(checks, producer_family, require_canary=True)` rend les niveaux passés, triés. Un contrôle compte seulement s'il est réussi et si aucun autre contrôle du même niveau n'a échoué. Niveau 3 : la famille diffère de celle du producteur, `blind` est vrai, et l'erreur témoin est trouvée (ou absente si `require_canary` est faux). Niveau 4 : famille `human` seulement. Un contrôle de niveau 2 ou 3 fait par la famille du producteur ne compte pas.
- Deux contrôles réussis du même niveau ne donnent pas un niveau plus haut : un accord n'est pas une preuve.
- `needs_escalation(checks)` est vrai dès que deux contrôles du même niveau sont en désaccord.
- `missing_levels(levels, verification_kind)` rend les niveaux exigés par `routing.VERIFICATION_LEVELS` qui manquent. Un type inconnu est refusé.
- `format_stamp(tier, levels)` rend par exemple `B proposed, levels 1 and 3` ; sans niveau : `B proposed, no level passed`. `parse_stamp` lit aussi la forme française (`B proposé, niveaux 1 et 3`). Le mot `proposed` ou `proposé` est obligatoire : un tampon sans lui est refusé, parce qu'aucune IA ne pose un palier. Paliers admis : A, B, L, C, X.

### WP2 : `ladder/scope.py` et `scripts/check_review_scope.py` (règle 6)

- `check_scope(changed_paths, allowed_dirs)` rend un verdict avec la liste des chemins hors périmètre. La comparaison se fait par composants : `reviews2/x` n'est pas sous `reviews`. Sont refusés : liste de dossiers vide, chemin absolu, composant `..`, chemin vide. Les barres obliques inverses sont normalisées.
- `parse_review_scope(text)` lit dans une demande de vérification le bloc YAML `review_scope:` avec `allowed_paths: [...]`. Bloc absent ou mal formé : refus.
- `changed_paths_from_name_status(output)` lit la sortie de `git diff --name-status -M` ; pour un renommage ou une copie, l'ancien et le nouveau chemin comptent tous deux.
- Script : `check_review_scope.py --base REF --head REF --request FICHIER [--repo DIR]`. Sortie 0 dans le périmètre, 1 hors périmètre (chemins listés), 2 demande ou dépôt invalide.

### WP3 : `ladder/blind_pack.py` (règle 7)

- `build_blind_pack(repo, commit, out_path, exclude_globs, overlay=None, forbidden_strings=())` écrit une archive tar depuis un commit, jamais depuis le dossier de travail (`git ls-tree -r` et `git cat-file`). Les chemins qui correspondent à un motif d'exclusion n'y sont pas.
- Refus : aucune exclusion donnée (l'archive ne serait pas à l'aveugle) ; un motif qui ne correspond à aucun fichier (faute de frappe) ; une chaîne interdite trouvée dans un fichier gardé (fuite d'un résultat par un autre fichier) ; un chemin de superposition absent du commit ou exclu.
- `overlay` remplace le contenu de fichiers dans l'archive seulement : c'est par là que l'erreur témoin entre, sans toucher la branche.
- Archive déterministe : entrées triées, dates et propriétaires à zéro. Deux constructions donnent la même empreinte.
- Manifeste rendu et écrit à côté : commit, empreinte de l'archive, empreinte de chaque fichier, motifs et nombre de fichiers exclus, `overlay_applied` (vrai ou faux, sans dire quel fichier).
- Option `manifest_out` (`agora-ctl ladder pack --manifest-out CHEMIN`) : écrit le manifeste ailleurs qu'à côté de l'archive. Règle : le manifeste et le registre des erreurs témoins scellées restent chez l'orchestrateur, hors du dossier de travail du relecteur et hors de tout dossier où le relecteur peut lire le dépôt. Le manifeste donne le commit et l'empreinte de chaque fichier ; avec le dépôt, ces empreintes désignent le fichier superposé. `overlay_applied` et les empreintes ne doivent donc jamais être visibles du relecteur : on ne lui remet que l'archive.
- `verify_blind_pack(tar_path, exclude_globs, forbidden_strings=())` relit l'archive et refuse tout membre exclu, absolu ou avec `..`.

### WP4 : `ladder/canary.py` (règle 8)

- `seal(description, salt)` rend l'engagement : SHA-256 de `salt`, d'un saut de ligne et de la description. `new_salt()` tire 32 octets avec `secrets`. `verify_reveal(commitment, salt, description)` compare en temps constant.
- Registre JSONL en ajout seul. `record_plant(ledger, lot_id, repo, verifier, commitment, utc)` ; `record_outcome(ledger, lot_id, found, salt, description, utc)`.
- Refus : issue pour un lot inconnu ; seconde issue pour un même lot ; révélation qui ne correspond pas à l'engagement ; second dépôt d'erreur témoin pour un même lot.
- `detection_rates(ledger)` rend, par vérificateur, le nombre d'erreurs trouvées et le nombre de lots clos. `report_counts(ledger, lot_id)` est vrai seulement si l'erreur témoin du lot a été trouvée.
- `may_review_alone(ledger, verifier, min_found=2, window=5)` : faux si, sur les `window` derniers lots clos, moins de `min_found` erreurs ont été trouvées ; vrai tant que moins de `window` lots sont clos, avec le motif `not enough lots`.

### WP5 : `ladder/review_capacity.py` (règle 9)

- `ReviewLot` (gelé) : `repo`, `lot_id`, `requested_utc`, `verdict_utc` ou `None`.
- `pending(lots, repo)` compte les lots sans verdict. `can_open_production(lots, repo, max_pending=2)`.
- `lots_from_events(events)` construit les lots depuis des événements `review_request` et `review_verdict` (dictionnaires avec `kind`, `utc` et `data.repo`, `data.lot_id`). Un verdict sans demande est ignoré et compté ; une demande mal formée est comptée à part. La fonction rend les lots et ces deux compteurs.
- `load_ledger(path)` et `append_event(path, event)` pour un registre JSONL local.
- `queue_overdue(lots, repo, now_utc, max_pending=2, max_days=7)` : vrai si plus de `max_pending` lots attendent et que le plus ancien d'entre eux, au-delà du plafond, attend depuis plus de `max_days` jours.
- `route_with_capacity(prompt, lots, repo, **kwargs)` appelle `routing.route_task` avec `pending_reviews` calculé. `verification_kind` est obligatoire ici.

### WP6 : `ladder/scoreboard.py`

- Ligne de résultat : `model`, `family`, `task_type`, `verification_kind`, `accepted` (`True`, `False` ou `None` si aucun vérificateur n'a jugé), `canary_found` (idem), `cost_usd` (positif ou nul), `utc`.
- `append_row(path, row)` valide et ajoute. `load_rows(path)`.
- `summarise(rows)` rend, par couple (modèle, type de tâche) : nombre de lignes, acceptés, refusés, taux d'acceptation (`None` si rien n'a été jugé), erreurs témoins trouvées et posées, coût total, coût par résultat accepté (`None` si aucun).
- `accepted_local_ratio(rows, local_families=("local_open_weight",))` : part locale des résultats acceptés, `None` si aucun.
- `ready_for_learned_router(rows, min_per_task_type=200)` : par type de tâche, vrai seulement si au moins 200 résultats jugés existent.
- `render_markdown(summary)` rend un tableau. On compte, on n'estime jamais.

### WP7 : `ladder/pairing.py` et abstention dans `routing.py`

- `TaskCard` (gelé) : `task_type`, `verification_kind`, `repo`, `review_dir`. Types de tâche : `recompute`, `code_with_tests`, `lean_proof`, `literature`, `specification`, `hand_proof`, `final_audit`.
- `plan_pair(card, pending_reviews, max_pending_reviews=2, producer_family_for_audit=None)` rend une `PairDecision` : cascade de producteurs, signal de montée, vérificateur, famille du vérificateur, dossier de relecture, `blind_pack_required`, `canary_required`, `queued`, motif.
- Refus : type de vérification absent ou inconnu ; type de tâche inconnu ; `final_audit` sans famille du producteur.
- File pleine : `queued` est vrai et aucun producteur n'est désigné. Exception : `final_audit` n'ouvre aucun travail de production, donc il n'est jamais mis en file (`queued` reste faux), file pleine ou non.
- `repo` suit la règle de `review_capacity` : `nom` ou `propriétaire/nom`, sans composant `.` ou `..`, sans tiret en tête, sans chemin absolu ni caractère de contrôle. Une carte qui n'est pas un `TaskCard` est refusée avec `ValueError`.
- Vérification exacte : cascade du moins cher au plus cher, montée sur le seul verdict du vérificateur exact. Lean : batterie de tactiques, modèle local, agy, Claude. Code avec tests : codeur local, agy, Claude. Le vérificateur est la machine ; aucun modèle juge n'accepte.
- Sans vérification exacte : spécification et preuve à la main vont à Claude, relues par agy puis par un humain si `human` ; recalcul et littérature vont à agy, vérifiés par Claude.
- `final_audit` : famille opposée au producteur.
- Toute relecture de niveau 3 exige l'archive à l'aveugle et l'erreur témoin. Le producteur et le vérificateur ne sont jamais de la même famille : le module le vérifie avant de rendre sa décision.
- `routing.route_task` refuse avec `ValueError` un `prefer_frontier_family` qui n'est pas exactement `"anthropic"` ou `"google"`, et un `allow_abstain` qui n'est pas un vrai booléen ; `pick_cross_family_advisor` n'accepte que `"anthropic"`, `"google"` et `"local_open_weight"`. Aucune normalisation : `"Anthropic"` ou `"claude"` sont refusés.
- `routing.route_task(..., allow_abstain=False)` : avec `allow_abstain=True`, une invite qui ne correspond à aucun spécialiste rend une décision `abstained=True`, sans appel compté, au lieu de partir vers le codeur par défaut. Le comportement par défaut ne change pas.

### WP8 : commandes et contrat de PR

- `agora-ctl ladder stamp | scope | pack | verify-pack | canary-seal | canary-reveal | capacity | scoreboard`, chacune en façade mince d'un module, avec les mêmes codes de sortie (0 accepté, 1 refusé, 2 entrée invalide).
- Code 1 seulement pour un refus de la logique de vérification : archive qui contient un membre exclu ou une chaîne interdite, révélation qui n'ouvre pas l'engagement, lot inconnu, seconde issue, sel déjà révélé. Tout argument mal formé (glob vide, identifiant de lot, sel qui n'a pas 64 caractères hexadécimaux, horodatage non canonique) et tout fichier absent, illisible ou corrompu (dont le registre) donnent 2.
- Bloc `agora_task` : champ `verification_kind` facultatif pour l'instant, validé quand il est présent. Le rendre obligatoire est une décision de Xav.
- Entrée dans `CHANGELOG.md` et paragraphe dans `docs/AI_SESSIONS_AGORA_SWARM_GUIDE.md`.

## Limites

- Ce plan est écrit par Claude et confie à Claude les tâches de rigueur ; la règle de l'erreur témoin s'applique aussi à Claude quand il vérifie.
- L'archive à l'aveugle retire des fichiers et des chaînes données ; elle ne détecte pas un résultat paraphrasé dans un autre fichier.
- Le contrôle du périmètre porte sur les noms de fichiers ; il ne voit pas un lien symbolique.
- La CI GitHub du dépôt est bloquée par la facturation : les contrôles se font en local, avant la fusion.

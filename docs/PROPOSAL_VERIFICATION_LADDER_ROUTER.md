# Vérification à plusieurs modèles et routeur pour AgoraSwarmHermes

30 déc. 2026 · rédigé par une IA (Claude) à la demande de Xav · proposition, non relue, aucun palier

## Recommandation en bref

Router chaque tâche selon la façon dont son résultat peut être vérifié, et non selon le modèle qui semble le plus fort. Une tâche dont le résultat se contrôle par machine va au modèle rapide et abondant (agy). Une tâche dont l’erreur passerait inaperçue va au modèle rigoureux (Claude), puis à une autre famille.

Quatre décisions en découlent :

1. **Une échelle de vérification à cinq niveaux**, du contrôle par machine à la relecture humaine. Un résultat porte le niveau le plus haut qu’il a passé.
2. **Un routeur qui choisit le couple producteur et vérificateur**, pas seulement le producteur, et qui plafonne la production au débit de relecture.
3. **Des règles appliquées par la machine** : périmètre des fichiers, lecture à l’aveugle par l’accès, erreur témoin dans chaque lot.
4. **Pour Lean, des outils sans LLM d’abord** : batterie de tactiques, sélection de prémisses classique, serveur de vérification avec cache. Les modèles génératifs viennent après.

Ce document est une proposition rédigée par une IA (Claude). Il ne modifie aucune règle de dépôt et ne pose aucun palier.

## Constat : ce que le projet a montré

Cinq observations des derniers jours fondent la proposition. Elles viennent des dépôts, lus le 30 décembre 2026.

| Observation | Où | Ce qu’elle apprend |
| --- | --- | --- |
| Une relecture croisée de vingt minutes a trouvé six défauts, dont deux moyens | Lot Niemeier, rapport d’agy (VR-32) | La relecture par une autre famille paie, même rapide |
| Cette relecture n’était pas à l’aveugle : les résultats étaient dans l’invite | Même rapport | Une consigne « ne lis pas » ne suffit pas |
| Treize lots scellés pour un seul verdict de relecture | DualScale-OptDL, où agy produit et Claude vérifie | Un producteur plus rapide que son vérificateur crée une file d’attente |
| JEPA-LeanLM réussit 1 énoncé sur 12 ; il recopie la preuve du voisin le plus proche dans un index de 169 théorèmes | Retest du 30 novembre, dépôt Ramanujan | Le spécialiste Lean local ne génère pas |
| La batterie de tactiques seule prouve 13 candidats sur 13, puis 0 sur 32 | rama-check, 30 décembre | Les outils sans LLM règlent les cas finis ; les cas ouverts demandent autre chose |

Le routeur actuel d’AgoraSwarmHermes (`src/agora_control/routing.py`, 263 lignes) choisit un spécialiste par mots-clés. Il impose déjà la règle « producteur différent du vérificateur » entre familles, prouvée en Lean dans `Routing4060.lean`. Il vise 40 % d’appels locaux et autorise trois tours de réparation avant de monter vers un grand modèle.

Trois choses lui manquent : le type de vérification possible pour la tâche, le débit du vérificateur, et une mesure de la fiabilité de chaque modèle.

## Revue de littérature

La littérature va dans le même sens sur un point central : plusieurs modèles ne valent pas plusieurs vérificateurs indépendants, et un contrôle d’une autre nature vaut mieux qu’un modèle de plus.

### Routage entre modèles

- Deux familles existent. Le routage choisit un modèle avant de générer, à partir de la requête. La cascade essaie le modèle bon marché, puis monte si la réponse est jugée insuffisante ([Moslem, 2026](https://arxiv.org/abs/2603.04445) ; [Varangot-Reille et al., 2025](https://arxiv.org/abs/2502.00409)).
- FrugalGPT apprend une cascade et un score d’arrêt ; RouteLLM apprend un routeur à partir de préférences humaines ([synthèse de S. Qian](https://web.stanford.edu/~shuhuiq/blog/review-routing-cascades.html)).
- Un routeur appris peut être manipulé par la requête elle-même ([« Rerouting LLM Routers », 2025](https://arxiv.org/abs/2501.01818)).

Conséquence pour nous : quand un vérificateur exact existe (noyau Lean, calcul certifié), le signal de montée est gratuit et sûr. La cascade s’impose, et il n’y a rien à prédire.

### Vérification par d’autres modèles

- Un juge favorise ses propres sorties et celles de sa famille ([« Play Favorites », 2025](https://arxiv.org/abs/2508.06709)). Cacher l’identité du modèle n’enlève qu’environ 8 % de ce biais ([étude médicale, 2026](https://arxiv.org/abs/2611.18616)).
- Les erreurs sont corrélées. Deux modèles de familles différentes échouent ensemble dans 19,2 % des cas d’une étude sur dépôts ; un panel de six descend à 8,5 %, soit cinq fois plus que l’indépendance ne le prédit ([NeurIPS 2026](https://neurips.cc/virtual/2026/171491)).
- La corrélation est plus faible entre familles (0,54) qu’au sein d’une famille (0,77) ([ICLR 2026](https://iclr.cc/virtual/2026/10012629)). Neuf juges peuvent ne valoir que deux votes effectifs ([Kohli, cité dans arXiv:2612.11523](https://arxiv.org/abs/2612.11523)).
- La règle de déploiement que ces travaux proposent : mesurer les erreurs partagées, et envoyer les cas incertains vers un contrôle d’une nature différente.

### Apprentissage classique pour Lean

- Une forêt aléatoire, écrite en Lean et entraînée sur Mathlib, suggère des prémisses sans aucun réseau de neurones ([Piotrowski, Fernández Mir et Ayers, 2023](https://arxiv.org/abs/2304.00994)).
- MePo, un filtre de pertinence symbolique de 2009, a été porté en Lean. LeanHammer combine une sélection de prémisses apprise avec Aesop, Lean-auto et Duper, et résout 21 % de buts en plus que les sélecteurs antérieurs ([Zhu, Clune et al., ICLR 2026](https://arxiv.org/abs/2506.07477)).

### Vitesse de Lean

- Un serveur qui garde des processus Lean ouverts et met en cache les imports accélère la vérification de 1,5 à 2 fois ([Kimina Lean Server, 2025](https://arxiv.org/abs/2504.21230)).
- Charger Mathlib coûte environ 60 s par branche, et ré-élaborer le contexte d’un théorème de 18 à 735 s. Un instantané de l’état de preuve évite les deux ([Snapshot-DSP, 2026](https://arxiv.org/abs/2605.25556)).
- Le système de modules de Lean arrête la recompilation à la fin du fichier quand seule une partie privée change ; 64 % des données de Mathlib sont privées ([S. Ullrich, Lean FRO, avril 2026](https://lean-lang.org/presentations/20260424_INRIA/)).
- Le comparateur officiel vérifie énoncés, axiomes et preuve, avec un second noyau indépendant en option ([Comparator](https://reservoir.lean-lang.org/@leanprover/Comparator)). Lean4Lean, un autre vérificateur, tourne 20 à 50 % plus lentement que le noyau de référence ([Carneiro, 2024](https://arxiv.org/abs/2403.14064)).

## Approche : une échelle de vérification

Chaque résultat porte le niveau de vérification le plus haut qu’il a passé. Les niveaux se cumulent : on ne saute pas le niveau 1 parce qu’on a le niveau 3.

| Niveau | Vérificateur | Ce qu’il établit | Ce qu’il n’établit pas | Coût |
| --- | --- | --- | --- | --- |
| 0 | Aucun | Rien : sortie de modèle | Tout | Nul |
| 1 | Machine exacte : noyau Lean, comparateur, calcul par intervalles, tests avec mutants | La preuve ou le calcul est correct | Que l’énoncé dit ce que son nom promet | Minutes de CPU |
| 2 | Recalcul indépendant : autre outil, autre code, autre modèle | Le nombre ne dépend pas d’un outil | Qu’il répond à la bonne question | Minutes, quota agy |
| 3 | Relecture par une autre famille de modèles, à l’aveugle | Les défauts qu’un lecteur attentif voit | Les angles morts communs aux modèles | Quota Claude ou agy |
| 4 | Relecture humaine par un spécialiste | L’adéquation de l’énoncé, la nouveauté | Rien de plus, mais c’est le seul niveau qui engage | Rare, sur décision de Xav |

L’échelle ne remplace pas les paliers A, B, L, C, X des dépôts. Elle dit par quel contrôle un palier a été proposé. Un palier B proposé au niveau 1 seul n’a pas la même force qu’un palier B passé aux niveaux 1, 2 et 3.

### Qui fait quoi

| Type de tâche | Producteur | Vérificateur | Pourquoi |
| --- | --- | --- | --- |
| Recalcul d’un nombre, témoins négatifs, mutants | agy | Machine (comparaison exacte) | Une invention ne survit pas à la comparaison |
| Code avec ses tests, en volume | agy | CI, puis Claude sur échantillon | Le test tranche ; Claude regarde ce que les tests ne voient pas |
| Preuve Lean d’un énoncé donné | Batterie de tactiques, puis modèle local, puis Claude | Noyau Lean et comparateur | Le noyau est exact ; peu importe qui a trouvé la preuve |
| Recherche de littérature | agy, deux passages indépendants | Claude : contrôle des citations sur échantillon | Risque d’invention élevé, mais chaque citation se vérifie |
| Spécification, préenregistrement, énoncé | Claude | agy, puis Xav | L’erreur ici se propage à tout le lot |
| Preuve à la main, argument mathématique | Claude | agy à l’aveugle, puis humain si le résultat compte | Aucun contrôle par machine n’existe |
| Audit final d’un lot | Famille opposée au producteur | — | Règle actuelle, inchangée |

## Règles pour étendre l’approche

Dix règles, écrites pour être appliquées par la machine et non rappelées dans une consigne. Les quatre premières existent déjà dans tes dépôts ; les six suivantes sont nouvelles.

### Déjà en vigueur

1. **Producteur différent du vérificateur**, et d’une autre famille de modèles.
2. **Aucun palier posé par une IA.** Xav décide des paliers, des tags et des publications.
3. **Prédiction figée avant le calcul**, avec son empreinte.
4. **Un échec s’écrit sous l’ancien texte**, sans l’effacer.

### Nouvelles

5. **Le niveau de vérification est écrit à côté du palier.** Format : palier proposé, puis les niveaux passés, par exemple « B proposé, niveaux 1 et 3 ».
6. **Le périmètre est imposé par la CI.** Une PR d’un vérificateur qui touche un fichier hors de son dossier est rejetée automatiquement. Le dossier autorisé est écrit dans la demande de vérification.
7. **L’aveugle est imposé par l’accès.** Le vérificateur reçoit une archive qui ne contient pas les résultats. La consigne n’a plus à dire « ne lis pas ».
8. **Chaque lot contient une erreur témoin.** Le producteur de la demande glisse un défaut connu, consigné sous scellé (empreinte publiée, contenu révélé après le rapport). Un rapport qui ne le trouve pas ne compte pas. Le taux de détection de chaque vérificateur est tenu à jour.
9. **La production est plafonnée par la relecture.** Pas plus de deux lots en attente de vérification par dépôt. Au-delà, le routeur refuse d’ouvrir un nouveau lot de production.
10. **Un accord entre modèles n’est pas une preuve.** Deux passages d’agy qui s’accordent restent au niveau 2. Un désaccord, lui, déclenche toujours une montée vers Claude ou vers un humain.

### Ce que les règles 8 et 10 doivent à la littérature

Les études citées plus haut mesurent des erreurs corrélées même entre familles. La règle 10 en tire la conséquence : on ne compte pas les votes. La règle 8 remplace une impression sur un vérificateur par un chiffre, mesuré sur ton propre travail.

## Routeur pour AgoraSwarmHermes

Le routeur doit répondre à une question de plus qu’aujourd’hui : comment ce résultat sera-t-il vérifié, et par qui. La décision se prend en cinq étapes.

1. **Lire le type de vérification** dans la fiche de la tâche : exact, recalcul, relecture, humain. Ce champ est obligatoire ; une tâche sans lui est refusée.
2. **Vérifier la capacité de relecture.** Si deux lots du dépôt attendent déjà leur vérification, la tâche de production est mise en file (règle 9).
3. **Choisir le producteur par cascade** quand la vérification est exacte : l’outil le moins cher d’abord, montée seulement sur refus du vérificateur. Pour Lean : batterie de tactiques, puis modèle local, puis agy, puis Claude.
4. **Choisir le producteur par risque** quand aucune vérification exacte n’existe : Claude pour les spécifications et les preuves à la main, agy pour le volume.
5. **Désigner le vérificateur** dans la même décision : famille opposée, dossier autorisé, archive sans résultats, erreur témoin.

### Ce qui change dans le code

| Élément | Aujourd’hui | Proposé |
| --- | --- | --- |
| Choix du spécialiste | Mots-clés dans l’invite | Champs de la fiche de tâche ; les mots-clés ne servent plus qu’en secours |
| Signal de montée | Trois tours de réparation | Verdict du vérificateur exact quand il existe |
| Vérificateur | Famille opposée, en conseiller | Famille opposée, avec périmètre, aveugle et erreur témoin |
| Cible de 40 % d’appels locaux | Comptée sur les appels | Comptée sur les résultats acceptés par un vérificateur |
| Mémoire | Télémétrie des appels | Tableau de bord par modèle et par type de tâche : taux d’acceptation, taux de détection des erreurs témoins, coût |

La cible de 40 % comptée sur les appels pousse des tâches vers des modèles locaux qui échouent. Comptée sur les résultats acceptés, elle récompense ce qui marche.

### Un routeur appris, mais plus tard

Un routeur « plus intelligent » n’a pas besoin d’un LLM. Une régression logistique ou un bandit suffit, sur des variables simples : type de tâche, longueur de l’énoncé, nombre d’imports, score de piège. Il prédit la probabilité que chaque producteur passe le vérificateur.

Il ne faut pas l’entraîner avant d’avoir environ 200 résultats journalisés par type de tâche. D’ici là, les règles ci-dessus suffisent. Les variables viennent de la fiche de tâche et non du texte libre, parce qu’un routeur appris sur le texte peut être manipulé.

### Place de JEPA et de GWAYA

GWAYA est la porte de vérification fermée par défaut (dépôt GWAYA-GwenLayaOpenModel). Dans le routeur actuel, son nom désigne aussi le codeur local `gwaya_gwen_coder`, qui est le choix par défaut du routeur actuel.

- **JEPA-LeanLM change de rôle.** Comme générateur de preuves, il réussit 1 énoncé sur 12. Comme plongement, il est déjà branché (port 8096, score de piège). C’est là qu’une architecture de type JEPA est à sa place : fournir des variables au routeur et classer des prémisses, pas écrire des preuves.
- **Une porte pour redevenir producteur.** JEPA-LeanLM revient dans la cascade Lean s’il passe un seuil fixé d’avance sur un jeu gelé de 50 énoncés. La proposition de seuil et le jeu sont à écrire avant tout nouvel essai.
- **GWAYA produit du code testé.** C’est une tâche de niveau 1 : le test tranche. Il reste le producteur local par défaut pour ce type, avec montée vers agy sur échec des tests.

## Modèles non LLM pour Lean

Oui, plusieurs tâches Lean se traitent mieux sans LLM, parce que le noyau fournit une étiquette exacte et gratuite pour chaque essai. Elles réduisent le coût et trient les cas ; elles ne prouveront pas seules les 32 candidats ouverts.

| Tâche | Outil sans LLM | Données nécessaires | Gain attendu |
| --- | --- | --- | --- |
| Fermer les buts finis ou algébriques | Batterie de tactiques : `decide`, `omega`, `ring`, `norm_num`, `simp`, `aesop`, `grind` | Aucune | Déjà 13 sur 13 sur les candidats bornés |
| Fermer un but avec des lemmes de bibliothèque | Marteau : LeanHammer (Aesop, Lean-auto, Duper) | Index des prémisses | À mesurer ; compatibilité avec ta version de Lean à vérifier |
| Choisir les prémisses | MePo (symbolique), forêt aléatoire, ou plus proches voisins sur plongements | Mathlib et tes théorèmes, avec les prémisses utilisées | L’index actuel ne contenait pas Mathlib : c’est le premier manque |
| Prédire si la batterie suffira | Arbres de décision boostés sur des variables de l’énoncé | Journal des essais passés | Évite environ 35 min de modèles par énoncé quand la réponse est prévisible |
| Ordonner les tactiques | Bandit par type de but | Journal des essais | Moins d’essais avant la bonne tactique |
| Regrouper les échecs | TF-IDF et regroupement sur les messages d’erreur | Journal des erreurs | Repère les causes répétées, par exemple un import manquant |
| Fabriquer des mutants | Règles : changer un module, un exposant, un signe | Aucune | Déjà fait à la main dans la PR 46 |

L’ordre conseillé : indexer Mathlib dans la recherche de prémisses, puis brancher un marteau, puis entraîner le classifieur de tri quand le journal contient assez d’essais.

Le plongement JEPA peut servir de représentation pour les plus proches voisins. Il faut le comparer à MePo et à la forêt aléatoire sur le même jeu, parce qu’une méthode symbolique de 2009 reste une référence sérieuse.

## Rendre Lean plus rapide

Le temps se perd à trois endroits, et chacun a son remède. Les chiffres de départ sont ceux de ton nœud T4, lus dans `rama_check/node1/RESUME.md`.

| Coût mesuré | Cause | Remède | Effort |
| --- | --- | --- | --- |
| 13 à 20 min pour une vérification à froid, environ 15 s à chaud | Chargement de Mathlib à chaque requête | Serveur à processus persistants avec cache des imports, sur le modèle de Kimina | Moyen |
| Une requête à la fois | Serveur séquentiel | Plusieurs processus Lean en parallèle, un par cœur, dans la limite de la mémoire | Faible |
| Environ 35 min par énoncé, dont jusqu’à 800 s par essai de Goedel-Prover | Neuf essais de modèles sans tri | Classifieur de tri, plafond de temps par modèle, abandon de Goedel hors des cas où il gagne | Faible |
| Ré-élaboration du contexte à chaque essai sur un même théorème | Chaque essai repart de zéro | Réutiliser l’état de preuve entre essais (environnement du REPL, ou instantané) | Moyen |
| 10 à 30 s pour un `decide +kernel` | Le noyau réduit un gros calcul | Calculer un certificat hors de Lean, puis le vérifier par `ring` ou `norm_num` | Par théorème |
| Comparateur : 169 s pour l’acceptation, environ 60 s par rejet | Export et rejeu complets | Le lancer à la fusion et à la release, pas à chaque commit ; sauter si les empreintes n’ont pas changé | Faible |

### Techniques par couche

- **Fichiers.** `lake exe cache get` pour ne jamais recompiler Mathlib. Imports étroits à la place de `import Mathlib` dans tes propres fichiers, ce qui réduit le temps de chargement et la mémoire. En-tête `module` sur tes paquets, pour que la modification d’une preuve ne recompile pas les fichiers qui en dépendent.
- **Preuves.** Découper les gros `decide` en lemmes dans des fichiers séparés, qui restent en cache. Éviter `native_decide` pour tout ce qui vise le palier A : il ajoute de la confiance dans le compilateur, hors de tes trois axiomes standard.
- **Noyaux.** Deux vitesses de CI. Rapide à chaque commit : compilation des fichiers modifiés et audit des axiomes. Lente à la fusion ou chaque nuit : comparateur, puis second noyau indépendant.
- **Matériel.** L’élaboration Lean dépend du processeur et de la mémoire, pas de la carte graphique. Garder les fichiers compilés de Mathlib en mémoire vive est ce qui sépare 15 s de 15 min ; tu le fais déjà par relecture toutes les 30 min, un verrouillage en mémoire serait plus sûr.

Le gain le plus sûr est le serveur à cache et à processus parallèles. Les autres dépendent de mesures à faire sur tes fichiers.

## GWAYA et JEPA-X : ce que tes propres mesures disent

Tes expériences de décembre confirment la littérature sur trois points et apportent un résultat positif réutilisable. Lu dans les dépôts GWAYA-GwenLayaOpenModel et HiveMind le 30 décembre 2026.

| Expérience | Résultat | Ce qu’il faut en retenir |
| --- | --- | --- |
| X3R-2 : encodeur entraîné sur des paires de circuits prouvés équivalents (28 déc.) | Atteint. Le circuit équivalent est classé premier dans 89 % des cas, contre 19,6 % pour la meilleure méthode simple, sur 822 classes jamais vues | Un encodeur apprend bien quand ses exemples positifs sont **prouvés** par un oracle |
| Même essai, ancienne perte (prédiction et SIGReg) | 19,0 %, au niveau de la méthode simple | C’est le choix des paires qui compte, pas l’architecture |
| X4, bras S2 et S3 : un modèle 7b juge les réponses des petits modèles (28 et 29 déc.) | Échec. 11,5 % puis 12,9 % de réponses fausses parmi les acceptées, pour un plafond de 7 % | Le juge approuve souvent une réponse fausse : erreurs corrélées, comme dans la littérature |
| Laya, routeur appris (ModernBERT et LoRA) | Aucun gain mesurable sur une régression logistique ; la cascade ne réduit pas le coût | Un routeur lourd ne se justifie pas aujourd’hui |
| Routeur par mots-clés de HiveMind (sonde du 24 oct.) | 5 requêtes hors domaine sur 7 partent vers Rust et Solidity | Il manque une sortie « je m’abstiens » |
| Porte Lean en une seule invocation (proposition du 27 déc.) | 8 candidats vérifiés en 10 à 14 s, contre 51 s un par un ; 97 % d’une invocation est du coût fixe | Le gain de vitesse le moins cher du projet |

GWAYA est donc déjà la bonne brique : une porte fermée par défaut, où seul un oracle déterministe (bac à sable, `rustc`, noyau Lean) peut dire « vérifié ». C’est le niveau 1 de l’échelle proposée plus haut.

### Améliorations proposées

1. **Faire de GWAYA la porte unique du niveau 1** pour AgoraSwarmHermes. Le routeur appelle GWAYA ; il ne réimplémente aucun contrôle.
2. **Appliquer la porte Lean en une invocation**, déjà spécifiée. Elle multiplie le débit par quatre environ, sans matériel.
3. **Retirer le juge LLM du chemin d’acceptation.** Il reste utile pour trier ce qui monte vers un contrôle plus fort, pas pour accepter.
4. **Transposer X3R-2 à Lean.** C’est la piste la plus prometteuse : un encodeur entraîné sur des paires d’énoncés que le noyau a prouvés équivalents, avec des énoncés voisins mais différents comme exemples négatifs. Il servirait à retrouver des prémisses et à détecter un énoncé déjà prouvé sous une autre forme.
5. **Donner une abstention au routeur par mots-clés**, et remplacer la correspondance par sous-chaîne par des mots entiers. C’est une correction de quelques lignes.

Le point 4 demande un préenregistrement, sur le modèle de celui de X3R-2 : familles de test jamais vues, méthodes simples comme référence (MePo, n-grammes), seuil de gain fixé d’avance.

## Utiliser la T4 et la RTX 2070 hors des essais KEPA

La vérification Lean elle-même ne profite pas d’une carte graphique : l’élaboration et le noyau tournent sur le processeur et la mémoire. Les cartes servent à ce qui entoure la vérification.

| Usage | Carte | Quand | Ce que ça apporte à la vérification |
| --- | --- | --- | --- |
| Calculer les plongements de Mathlib et de tes théorèmes pour l’index de prémisses | T4 | Une fois, puis à chaque mise à jour de Mathlib | Recherche de prémisses qui contient enfin Mathlib |
| Entraîner l’encodeur « X3R pour Lean » sur des paires prouvées | T4 (16 Go) | La nuit, avec points de reprise | Meilleure recherche de prémisses ; détection des doublons d’énoncés |
| Faire tourner les prouveurs locaux en lots | T4 | La nuit | Des candidats de preuve, vérifiés par lots de huit par la porte Lean |
| Servir l’encodeur entraîné et le classifieur de tri | RTX 2070 (8 Go) | En continu, charge légère | Le routeur dispose de ses variables sans appeler un grand modèle |
| Rejouer un calcul sur une seconde machine | Processeur de la machine RTX | À la demande | Un recalcul indépendant de niveau 2, sur un autre matériel et un autre système |
| Second noyau Lean et comparateur | Processeur des deux machines | À la fusion ou chaque nuit | Un contrôle de niveau 1 qui ne dépend pas d’un seul programme |

Deux usages sont à éviter, d’après tes propres résultats : un modèle juge de plus (X4, bras S3), et un routeur lourd (Laya).

### Partage avec KEPA

- KEPA garde la priorité. Le bail GPU partagé existe déjà ; les travaux de vérification y entrent comme tâches interruptibles, avec point de reprise.
- Un essai KEPA préenregistré ne partage jamais la carte : la mesure d’énergie serait faussée.
- Les travaux de nuit sont déposés dans une file, et le routeur les lance quand la carte est libre depuis un délai fixé.

### Vérificateurs classiques à brancher

Le principe commun est celui de KEPA : une recherche non fiable produit un certificat, et un contrôle fiable et court le vérifie.

| Domaine | Outil | Ce qu’il vérifie |
| --- | --- | --- |
| Arithmétique linéaire, bits | `omega`, `bv_decide` (SAT avec certificat revérifié par le noyau) | Buts entiers et booléens, avec une preuve Lean à la sortie |
| Logique du premier ordre | Solveurs SMT (z3, cvc5) par Lean-auto | Buts que la batterie de tactiques ne ferme pas |
| Identités polynomiales | Bases de Gröbner hors de Lean, puis `linear_combination` | Le certificat est court et le noyau le vérifie |
| Nombres réels | Arithmétique d’intervalles (Arb), recalcul en PARI/GP | Racines, zéros, bornes : déjà utilisé dans le lot Niemeier |
| Code Python et Rust | Tests par propriétés, tests de mutation | Que les tests détectent vraiment une erreur |
| Rust | Miri, assainisseurs, Kani ou Verus | Comportements indéfinis, propriétés bornées |
| Protocoles (AMCP, baux) | Vérification de modèles (TLA+) | Absence d’interblocage et de double attribution |

## Plan en trois étapes

Trois étapes, chacune avec une mesure et un critère d’arrêt écrits d’avance. Les seuils sont des propositions à confirmer par Xav. Ce plan est du travail de méthode : il n’ouvre aucun lot scientifique.

| Étape | Contenu | Mesure | Critère d’arrêt |
| --- | --- | --- | --- |
| 1. Règles par la machine (une semaine) | Dans un seul dépôt, FrustratedOptimality : contrôle du périmètre en CI, archive sans résultats, erreur témoin dans les cinq prochaines demandes | Taux de détection des erreurs témoins par agy, sur cinq lots | Moins de 2 sur 5 : agy ne fait plus seul une relecture de niveau 3 |
| 2. Lean plus rapide et sans LLM d’abord (deux à trois semaines) | Serveur à cache et processus parallèles ; Mathlib dans l’index de prémisses ; un marteau | Sur un jeu gelé (32 candidats ouverts, 13 bornés, 12 du retest JEPA) : débit de vérification et nombre d’énoncés fermés | Débit non multiplié par 3, ou aucun des 32 fermé : on conclut que ces candidats demandent des mathématiques, pas de l’outillage |
| 3. Routeur (deux semaines) | Champ « type de vérification », cascade, plafond de file, tableau de bord par modèle | Lots en attente de relecture par dépôt ; part locale des résultats acceptés ; coût par résultat accepté | File supérieure à 2 pendant plus d’une semaine : le plafond n’est pas appliqué, on corrige avant d’aller plus loin |

Le routeur appris vient après l’étape 3, quand le journal contient environ 200 résultats par type de tâche.

### Avant de commencer

- [ ] Rétablir la CI du dépôt KEPA, bloquée par le plafond de dépenses GitHub
- [ ] Faire relire DualScale-OptDL, où treize lots attendent
- [ ] Choisir une seule définition des paliers pour tous les dépôts, à partir du document de correspondance du 30 décembre
- [ ] Confirmer les seuils de ce plan

## Limites et sources

Cette proposition n’a été testée par aucune expérience, et son auteur est juge et partie.

- **Parti pris possible.** Le document est écrit par Claude et donne à Claude les tâches de rigueur. L’erreur témoin (règle 8) s’applique aussi à Claude quand il vérifie : son taux de détection doit être mesuré de la même façon.
- **Lecture des sources.** Les articles ont été lus par leurs résumés et par des extraits, pas en texte intégral. Les chiffres cités sont à contrôler à la source avant d’être repris.
- **Transposition.** Les mesures de corrélation d’erreurs viennent d’autres domaines (code, questions-réponses, médecine). Rien ne garantit les mêmes valeurs sur des preuves mathématiques ; la règle 8 sert à le mesurer chez toi.
- **Versions.** La compatibilité de LeanHammer, du comparateur et du serveur Kimina avec tes versions de Lean (4.26, 4.34 et 4.36 selon les dépôts) n’a pas été vérifiée.
- **GWAYA et JEPA-X.** Les résultats cités viennent des documents de résultats des dépôts. Je n’ai rejoué aucun essai.

### Sources

Dépôts lus le 30 décembre 2026 : AgoraSwarmHermes (`configs/routing_policy.yaml`, `src/agora_control/routing.py`, `lean4/AgoraSpec/Routing4060.lean`), Ramanujan (`docs/elenchus/autoresearch/JEPA_RETEST.md`, `rama_check/node1/RESUME.md`, PR 46), FrustratedOptimality (`experiments/NIEMEIER_SUP/V2_agy/REPORT.md`), DualScale-OptDL (`docs/PALIERS_CORRESPONDANCE.md`).

Aussi lus : GWAYA-GwenLayaOpenModel (`README.md`, `docs/RESULTS_VERDICT.md`, `docs/PROPOSAL_ONE_INVOCATION_LEAN_GATE.md`, `docs/PROPOSAL_OPENLAYA_HIVEMIND_ROUTING.md`, `docs/LAYA_RUNTIME.md`) et HiveMind (`docs/E_JEPAX3_X3R2_RESULTS_2026-12-28.md`, `docs/E_X4_GWAYA_E2E_TEST_S2_RESULTS_2026-12-28.md`, `docs/E_X4_GWAYA_E2E_S3_RESULTS_2026-12-29.md`, `docs/GWAYA2_JEPA_X4_INTERLOCKED_ARCHITECTURE.md`).

Littérature :

- [Dynamic Model Routing and Cascading for Efficient LLM Inference: A Survey](https://arxiv.org/abs/2603.04445)
- [Doing More with Less: A Survey on Routing Strategies](https://arxiv.org/abs/2502.00409)
- [Routing LLM calls: predict the model, or verify the answer?](https://web.stanford.edu/~shuhuiq/blog/review-routing-cascades.html)
- [Rerouting LLM Routers](https://arxiv.org/abs/2501.01818)
- [Play Favorites: A Statistical Method to Measure Self-Bias in LLM-as-a-Judge](https://arxiv.org/abs/2508.06709)
- [The Judge Is Not Impartial: Self-Preference in Medical LLM Evaluation](https://arxiv.org/abs/2611.18616)
- [Three Agents Are Not Three Verifiers](https://neurips.cc/virtual/2026/171491)
- [Beyond Self-Checking: Fragment-Level Verification Across Diverse LLMs](https://iclr.cc/virtual/2026/10012629)
- [When Majority Vote Hurts](https://arxiv.org/abs/2612.11523)
- [Machine-Learned Premise Selection for Lean](https://arxiv.org/abs/2304.00994)
- [Premise Selection for a Lean Hammer](https://arxiv.org/abs/2506.07477)
- [Kimina Lean Server](https://arxiv.org/abs/2504.21230)
- [Snapshot-DSP, arXiv:2605.25556](https://arxiv.org/abs/2605.25556)
- [A deep dive into Lean’s processing pipeline](https://lean-lang.org/presentations/20260424_INRIA/)
- [Comparator](https://reservoir.lean-lang.org/@leanprover/Comparator)
- [Lean4Lean: Verifying a Typechecker for Lean, in Lean](https://arxiv.org/abs/2403.14064)

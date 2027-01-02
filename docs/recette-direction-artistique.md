# Recette de la direction artistique par univers : deux univers de styles opposés

CDC « Direction artistique par univers » v1.1, lot 7 (YVE-257, §13 et §14). La recette joue les lots 0 à 6 sur la vraie pile de
[la recette de la préparation](recette-preparation.md) (hub, rules, characters, codex, media, table, gm-agents, chacun dans son
processus) avec un PC de calcul simulé : les jobs d'images partent vers le fournisseur factice de rpg-media, jamais vers un
vrai GPU. Le jugement visuel sur le vrai GPU est hors du lot.

Code : `recette/test_direction_artistique.py`, un test par critère, dans l'ordre (un seul parcours : ne jamais en lancer un seul
avec `-k`). Lancement : `scripts/recette-preparation.sh recette/test_direction_artistique.py` (durée d'environ 5 minutes).

## Ce qui est réel, ce qui est simulé

| Élément | Dans la recette |
|---|---|
| Services | **Réels** : hub (jetons), rules, characters, codex, media, table, gm-agents, chacun avec ses droits de production. `media` reçoit `codex:read` et son secret de service (lecture de la fiche, lot 1) ; `characters` reçoit `media:read` et `media:generate` (portraits des joueurs, lot 5), comme en production. |
| Architecte et préparation | **Réels** : `rpg-gm-agents identities --until-done` et `prepare`, un passage à la fois ; modèle de langue factice. |
| Images | Octets du fournisseur factice de rpg-media (`fake-image`, couleur tirée de la consigne finale) ; le modèle OpenRouter gratuit des portraits de joueurs est simulé sans réseau (`recette/support/media.py`). La **consigne** envoyée au modèle, elle, est celle de production (lue dans la demande du job, dans la base de rpg-media). |
| Navigateur | Vrai Chromium (téléphone 390 px de `alice`) sur la vraie table. `RECETTE_CAPTURES=<dossier>` garde les captures (`partie-gothique-390.png`, `partie-scifi-390.png`). Sans Chromium ou sans les pages du hub, le test est ignoré. |

## Un test par critère du §14

| Test | Critère | Vérifié par |
|---|---|---|
| 1 | Deux univers aux fiches opposées (gothique sombre, science-fiction cyan), mêmes PNJ | La partie « images » de la fiche est en tête de la consigne de chaque portrait ; les deux PNJ d'un univers ont la même ; la consigne d'un univers ne porte jamais la fiche de l'autre ; révision de la fiche sur le job. |
| 2 | Un nouvel univers reçoit sa fiche et sa planche de référence | Sans fiche de la créatrice : fiche `proposed` par l'architecte, planche `ready` (PNJ, lieu, objet) faite avec la révision de la fiche, fichiers lisibles. |
| 3 | Une précision de style sur un PNJ ne change que sa consigne | Écrire la précision ne lance aucun job ; regénérés, le PNJ précisé porte « Subject style » après la fiche, l'autre garde la fiche seule. |
| 4 | Après un changement de fiche, seules les images choisies repartent | Liste (style précédent, corrigé à la main) ; la case cochée seule repart, en priorité `background` avec la révision 2 ; « Tout regénérer » ne relance ni l'image corrigée à la main ni le portrait à confirmer ; cochée, l'image corrigée repart ; l'autre univers ne reçoit aucun job. |
| 5 | Le joueur qui refuse garde son portrait, celui qui accepte reçoit le nouveau | Deux joueurs, la MJ propose à tous au nouveau style de la campagne ; l'un prend le nouveau (image différente), l'autre garde l'ancien (mêmes octets). |
| 6 | Les deux parties affichent leur accent et leur police de titres | Navigateur : accent (`--da-gold`) et police de titres lus sur la table de chaque partie, ceux du thème du codex (l'accent cyan demandé, trop proche de la couleur « bonus », est corrigé) ; couleurs de sens, polices de récit et d'interface et zones tactiles identiques dans les deux parties. |
| 7 | Rien du MJ seul n'arrive à un joueur | Le balayage (jdr-revue-fuites) de ce que lisent les joueurs (fiche, thème, refus, partie, état de la table, fiche de personnage, propositions, événements de la table en WebSocket) ne contient ni note du MJ, ni style, palette ou « à éviter » de la fiche, ni précision de style ; fiche et précisions refusées (403/404) ; un compte sans rôle reçoit 404. |
| 8 | Passage de la démo de recette | Les deux étapes `direction-artistique-*` de `scripts/recette-demo.py` jouées sur la pile locale ([demo-de-recette.md](demo-de-recette.md)). |

## Constats de la recette

Aucun écart à signaler aux lots 0 à 6. Restes connus : le jugement visuel (ressemblance, lisibilité des images) se fait sur
le vrai GPU par la créatrice, jamais en CI.

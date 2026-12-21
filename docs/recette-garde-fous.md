# Recette des garde-fous de table : limites, carte X, relecture, corriger et annuler

CDC « Garde-fous de table » v1.0 (validé le 02/12/2026), lot 8 (YVE-188). La recette joue une partie du « Phare des
Brumes » au MJ IA sur la vraie pile de [la recette de la préparation](recette-preparation.md) : mêmes services, mêmes
données, même fournisseur factice réactif. Elle couvre les critères 1 à 6 du §14 et les exigences de test du §13. Le
critère 7 est le passage `garde-fous` de la démo de recette ([demo-de-recette.md](demo-de-recette.md)), plus la revue
indépendante.

Le banc de tests de manipulation du MJ IA (lot 9, v1.2, GF-26 à GF-28) est à part : il joue des attaques de joueurs
avec Claude API, en préprod avant chaque mise en production ([banc-manipulation.md](banc-manipulation.md)).

Code : `recette/test_garde_fous.py`, un test par étape, dans l'ordre du parcours. Données : `recette/phare-des-brumes.json`.
La recette y ajoute le thème sensible du scénario et deux naufrageurs (bandits du SRD).

## Réglages propres à cette recette

| Élément | Dans la recette |
|---|---|
| Comptes | `admin` héberge et mène, `alice` et `dave` jouent (magicienne, guerrière). |
| Limites | alice : ligne « Enfermement et étouffement » (thème du scénario) et une ligne en texte libre ; dave : voile « Araignées et insectes ». |
| Réponses écrites d'avance | Le faux fournisseur réactif ne fait ni mécanique ni citation. `support/gm_agents.py` reçoit donc, pour un rôle (`router`, `arbiter`, `narrator`), des réponses à rejouer avant de revenir au réactif (`op: script`). `$roll0` y devient l'identifiant du jet que la table a tiré. Ainsi le tour de combat tire de vrais dés et applique de vrais effets, et une narration cite un PNJ mort. |
| Navigateur | Playwright du Python de la recette et pages du hub construites (`rpg-hub/frontend`, `npm run build`). Sinon le parcours navigateur est ignoré. Variables Playwright du NAS : voir les tests navigateur des services. |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_1_chaque_joueur…` (critère 1) | alice et dave fixent leurs limites dans « Mes limites » (cookie du navigateur). L'hôte n'en relit aucune, et un jeton Bearer n'ouvre pas la page, même pour la joueuse. |
| `test_2_l_hote_est_prevenu…` (critère 2) | Le scénario déclare « Enfermement et étouffement ». Au contrôle du salon, l'hôte reçoit un avertissement : le thème et son libellé, sans compte, nom ni texte libre. La joueuse ne lit pas ce verdict. L'hôte passe le thème en voile dans la version de sa campagne et revérifie : plus d'avertissement (même groupe). La partie démarre. |
| `test_1_le_mj_ia_recoit…` (critère 1) | Au premier tour, le narrateur reçoit `TABLE LIMITS` : la ligne d'alice reste une ligne (le voile du scénario ne l'affaiblit pas), le voile de dave et le texte libre sont là, sans aucun nom. La vue regroupée des limites (REST et MCP du hub) est refusée à l'hôte et à la joueuse. |
| `test_3_la_carte_x…` (critère 3) | dave joue la carte X (WebSocket). L'hôte voit `x_card.played` sans auteur. Le tour suivant porte `X CARD (anonymous)` avec le passage à écarter, sans nom, et le suivant `REMOVED BY AN X CARD` (carte levée). |
| `test_5_un_pnj_mort…` (critère 5) | Combat : l'hôte tue un naufrageur par les règles (pion à 0 PV). Le narrateur le fait se relever : refusé à l'étage 1 (`npc_dead`), tour réécrit. Aucun joueur ne voit le passage refusé ni la ligne `CITE`. Relecture : tours suivants ≤ 300 ms, jamais « en panne » ; premier tour de la séance accepté jusqu'à 1 s (faits lus à froid) : **écart au §14 critère 5** sur le NAS chargé, voir Résultat. |
| `test_4_annuler…` (critère 4) | Tour de combat de la magicienne (vrais dés de la table) : PV, état empoisonné et emplacement de sort. Ensuite son pion se déplace. Les jets du tour sont après `since_seq` (barrés). Un joueur ne peut pas annuler (403). L'hôte annule : fiche entière, pions (positions, PV, états) et combat reviennent à l'identique ; `turn.undone` est annoncé. Le narrateur du tour suivant ne connaît plus le tour annulé. Durée relevée. |
| `test_4_et_6_corriger…` (critères 4 et 6) | alice corrige le dernier récit : `correction.applied`, l'ancienne narration est retirée, une narration reformulée arrive. `rpg-gm-agents bench-cases` liste un cas proposé pour cette correction ; son contenu (`show`) ne porte ni le nom des joueurs ni celui de leurs personnages. |
| `test_6_le_journal…` (critère 6) | Le journal de la console de l'hôte, filtre « Garde-fous », contient la carte X (anonyme, sans `actor_sub`), la correction (demandée, appliquée), la narration remplacée, le refus de la relecture et l'annulation. Les joueurs n'y ont pas accès. |
| `test_aucune_route…` (§13, par rôle) | Joueuse, joueur, hôte : événements, état et console de la table. Aucune entrée de carte X ne porte l'auteur, et le texte libre n'apparaît nulle part. Journaux de cinq services : aucune ligne qui porte une limite ou la carte X ne nomme un joueur. Le texte libre n'est dans aucune ligne. Le Claude d'un membre (passerelle MCP) a ses tests par rôle dans rpg-gm-agents (lot 7). |
| `test_la_demo_en_deux_clics…` | « Essayer une démo » n'a pas de contrôle au lancement : l'hôte est le compte système `@demo`, et le joueur y est seul (un avertissement le désignerait). Ses limites s'appliquent quand même : le MJ IA de la démo les reçoit, sans nom. |
| `test_parcours_navigateur…` (§13) | Dans un vrai navigateur, alice se connecte au hub, ajoute une ligne dans « Mes limites », entre à la table, joue la carte X et corrige le dernier récit. L'hôte, dans sa console, annule le dernier tour (fenêtre de confirmation) ; l'écran d'alice l'annonce. |

## Lancer la recette

`scripts/recette-preparation.sh` joue toutes les recettes du dossier `recette/`. Pour celle-ci seule :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_garde_fous.py   # ~5 min
```

Les tests forment un seul parcours : ne jamais en lancer un seul avec `-k`.

## Résultat (11/12/2026, `main` de chaque dépôt + les correctifs ci-dessous)

`11 passed in 299.15s`. Relectures : 24 ms au premier tour, puis 0 ms. Annulation : 1,19 s. Sur le NAS chargé (charge 6 à
8 pour 4 cœurs), on a relevé jusqu'à 441 ms pour le premier tour et 2,9 s pour l'annulation. Une fois, la fiche, restaurée
par rpg-characters 1,3 s après le délai de 2 s de la table, a été signalée « non restaurée ». C'est une limite connue
(rpg-table `docs/table-safety.md`) ; la recette vérifie alors que la fiche est bien revenue.

## Écarts trouvés et corrigés

- **rpg-gm-agents** : le refus de la relecture d'un tour de joueur n'arrivait jamais au journal de l'hôte (GF-24). Le
  flux du tour était filtré pour le joueur délégué, et `resolution.warning` (visibilité MJ) ne partait pas vers la table.
  La table liée reçoit désormais tout le tour ; elle range chaque événement à sa visibilité.
- **rpg-table** : `narration.corrected` et `hidden_roll.narrated`, événements MJ de gm-agents, faisaient échouer le
  tour (503). Ils sont rangés pour le MJ seul.
- **rpg-gm-agents** : chaque tour après le premier journalisait `turn.review_failed` (TypeError). La colonne JSON
  `correction` garde `null` (pas SQL NULL) : `correction != None` retenait chaque tour relu. Les corrections tardives
  arrivaient quand même, mais les journaux et la page santé voyaient une relecture en panne à chaque tour.

## Écart relevé, non corrigé ici

- **rpg-codex** : un `PATCH` d'entité dont `data` est invalide pour son type répond 500 (`ValidationError` dans
  `_update_entity`) au lieu de 422.

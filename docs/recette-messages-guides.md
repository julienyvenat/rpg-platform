# Recette des messages d'erreur guidés : pannes simulées

CDC « Messages d'erreur guidés » v1.0 (validé le 02/12/2026), lot 5 (YVE-207). La recette joue une partie du « Phare des
Brumes » au MJ IA sur la vraie pile de [la recette de la préparation](recette-preparation.md), y provoque les pannes du
§13 et vérifie ce que voient les joueurs, l'hôte et l'admin. Elle couvre les exigences de test du §13 et les critères 1
à 3 du §14.

Code : `recette/test_messages_guides.py`, un test par étape, dans l'ordre du parcours. Données : `recette/phare-des-brumes.json`.

## Réglages propres à cette recette

| Élément | Dans la recette |
|---|---|
| Comptes | `admin` héberge, `alice` et `dave` jouent. L'hôte désigne `dave` comme remplaçant au salon (ME-15). |
| Fournisseur du MJ IA | Clé Claude API de l'hôte, puis celle d'`alice` en relève, comme en production ([fournisseurs d'IA](recette-fournisseurs-ia.md), mode simulé) : clé maître jetable, `LLM_PROVIDER=none`, le faux fournisseur réactif répond à la place d'Anthropic. Réservations, relève et passage de main sont le code de production. |
| Fournisseur muet | `support/gm_agents.py`, `op: silent` : les N prochaines requêtes au modèle ne reçoivent jamais de réponse. La vigie du tour de gm-agents est raccourcie (`LLM_WAITING_S=2`, `LLM_SILENCE_S=6` ; 10 s et 25 s en production). |
| Image en échec | `support/media.py`, `RECETTE_IMAGES_EN_ECHEC` : fichier qui porte le nombre des prochaines images du fournisseur factice qui échouent (`provider_unavailable`). |
| Connexion coupée | Le WebSocket d'un joueur ou de l'hôte est fermé, puis rouvert avec `resume`. Délai de pause du tour réglé à 10 s par l'hôte (60 s par défaut). |
| Page santé | Collecteur `rpg-sante` réel (`support/sante.py`) branché sur le hub, comme en production : « journaux du moment » d'un signalement. |
| Navigateur | Playwright du Python de la recette et pages du hub construites (`rpg-hub/frontend`, `npm run build`). Sinon le parcours navigateur est ignoré. |

## Déroulé et exigences

| Test | Ce qui est vérifié |
|---|---|
| `test_0_partie…` | Clés et plafonds de l'hôte et d'alice, partie MJ IA avec la relève d'alice, accords des payeurs, remplaçant désigné, démarrage, un premier tour. |
| `test_1_fournisseur_lent…` (§13, ME-1, ME-11) | Une requête muette : `agent.provider.waiting` puis `agent.provider.retrying`, vides pour les joueurs, puis la narration. Ni relève ni erreur. |
| `test_2_fournisseur_coupe…` (§13, ME-11) | L'appel et son nouvel essai muets : relève annoncée vers la clé d'alice (`ai.provider_relief`, `outcome: key`) et le tour aboutit. |
| `test_3_l_hote_reessaie…` (§14-2, ME-5) | Pendant l'attente, « Réessayer » (`console/ai/retry`) : le tour muet est arrêté, sa copie aboutit. |
| `test_4_releve_epuisee…` (§13, ME-11) | La clé d'alice se tait aussi : plus de relève, le tour finit `ai_gm_handed_over` et l'hôte a la main (`console.taken_over`) ; aucun `agent.error` chez le joueur. L'action suivante d'un joueur reçoit le refus clair `human_gm_control`. « Reprendre le MJ IA » : le tour suivant aboutit. |
| `test_5_passer_a_la_releve…` (§14-2, ME-5) | Pendant l'attente, « Passer à la relève » (`console/ai/relieve`) : relève vers la clé d'alice et tour rejoué ; puis « Reprendre en MJ humain » et retour au MJ IA. |
| `test_6_image_en_echec…` (§13, ME-12) | Le job d'image échoue ; l'hôte la diffuse quand même : `media.pending` (visuel de remplacement), la table la fait regénérer par rpg-media, puis `media.published` avec la vraie image. |
| `test_7_joueur_deconnecte…` (§13, ME-13, ME-14) | En combat, c'est le tour d'alice et elle perd sa connexion : `turn.paused` (10 s), elle revient, `turn.resumed` (`back`). Elle repart : au bout du délai, la table passe son tour (`passed`, au tour de dave). Sa reprise (`resume` après son dernier événement) rend l'état (combat au tour de dave) et les événements manqués. |
| `test_8_hote_deconnecte…` (§13, ME-15) | L'hôte se déconnecte : tous les écrans reçoivent `stand_in` = dave. dave peut annoncer la relève et relancer la préparation de l'hôte ; alice, non (403). L'hôte revient : `stand_in` nul, il annule la relève annoncée, dave n'a plus les boutons. La partie continue. |
| `test_9_un_signalement…` (§13, §14-3, ME-8 à ME-10) | alice signale depuis la table avec l'identifiant de sa requête refusée ; la page admin du hub le montre (compte, écran, phrase, identifiant), et son filtre « journaux du moment » rend les lignes de cette requête dans le collecteur. Réservé à la session navigateur de l'admin. |
| `test_10_parcours_navigateur…` (§13) | Dans un vrai navigateur, alice et l'hôte voient « Le narrateur reprend son souffle… », le joueur voit le visuel de remplacement de l'image puis l'image, et « Le MJ IA a passé la main… » quand plus personne ne peut prendre la relève. |
| `test_11_aucune_panne…` (§13, ME-3) | Tous les événements reçus par les écrans d'alice, dave et l'hôte, écrans coupés compris : aucune trace, et chaque code d'erreur reçu est un cas du catalogue des messages guidés (rpg-table `frontend/src/guided/catalogue.json`) ; `ai_gm_handed_over` doit y être passé. Les écrans relus au test 10 n'affichent ni code (`mot_mot`), ni trace, ni « HTTP » ; sans navigateur, ce test échoue. |

## Lancer la recette

`scripts/recette-preparation.sh` joue toutes les recettes du dossier `recette/`. Pour celle-ci seule :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_messages_guides.py   # ~4,5 min
```

Les tests forment un seul parcours : ne jamais en lancer un seul avec `-k`.

## Résultat (13/12/2026, `main` de chaque dépôt + le correctif ci-dessous)

`12 passed in 255.56s`. Tour avec un appel muet (attente, puis nouvel essai) : 10,9 s avec la vigie raccourcie.
Signalement : 8 lignes de journaux retrouvées par son identifiant de requête. Après chaque panne, la recette vérifie que
toutes les requêtes muettes ont frappé le tour visé (aucune ne reste pour une autre requête).

Attention en écrivant une panne : après « Reprendre en MJ humain » puis la reprise, la partie garde la clé relevée
(rpg-gm-agents `docs/member-providers.md`) ; seule une reprise après un passage de main repart de la clé de l'hôte.

## Écart trouvé et corrigé

- **rpg-gm-agents** : « Passer à la relève » de la console de l'hôte répondait toujours 403. La table appelle
  `POST /sessions/{id}/provider-relief` avec son jeton de service, et la route manquait aux routes ouvertes à la
  table. Les tests du lot 1 l'appelaient avec l'identité d'un MJ, jamais par la table.

## Démo de recette (PRS-14)

Sans objet : la démo de recette suit le parcours normal de la préprod, sans moyen d'y provoquer une panne (fournisseur
muet, image en échec, coupure réseau) sans modifier les services. La partie de démo joue en plus avec le faux
fournisseur, sans clé de membre ni relève. Cette recette en est le pendant sur la pile réelle.

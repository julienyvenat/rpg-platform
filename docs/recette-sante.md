# Recette de la page santé : panne simulée en partie, alerte, diagnostic

CDC « Page santé de la plateforme » v1.0 (validé le 02/12/2026), lot 6. La recette joue, sur la vraie pile de
[la recette de la préparation](recette-preparation.md), une panne de rpg-gm-agents pendant une partie du « Phare des
Brumes » : voyant des membres, alerte Pushover, diagnostic depuis la page admin, puis retour à la normale. Elle couvre
les exigences de test du §13 et les critères 1 à 4 du §14. Le critère 5 (documentation de déploiement) est tenu par
les lots 4 et 5 ([`deploiement/04-secrets.md`](deploiement/04-secrets.md), [`deploiement/10-exploitation.md`](deploiement/10-exploitation.md)),
le critère 6 est la revue indépendante ; la démo de recette n'a pas de passage santé (une panne simulée casserait son
parcours nominal).

Code : `recette/test_sante_recette.py` (un test par étape, dans l'ordre du parcours), `recette/support/sante.py`
(collecteur rpg-sante réel). La recette du lot 0 (`recette/test_sante_journaux.py`) suit déjà une action de bout en
bout dans les journaux bruts des services ; celle-ci la suit depuis la page admin, à travers le collecteur.

## Ce qui est réel, ce qui est simulé

| Élément | Dans la recette |
|---|---|
| Services | les sept services réels, chacun avec `RPG_SANTE_TOKEN` ; le hub lit le collecteur (`HUB_SANTE_URL`, `HUB_SANTE_API_TOKEN`), la table relaie le voyant du hub |
| Collecteur | `sante/rpg_sante` tel quel, sur 127.0.0.1 ; mesures toutes les 5 s et journaux toutes les 3 s (30 s et 10 s en production) ; seuils de production (2 minutes, 1 minute, 1 s) |
| Pushover | un serveur local reçoit la même requête qu'api.pushover.net et répond comme lui |
| Lenteur des images | un relais entre le collecteur et rpg-media retarde ses réponses de 1,5 s |
| Panne | rpg-gm-agents tué (`SIGKILL`) pendant la partie, puis relancé sur le même port |
| Rétention | passe de rétention du collecteur jouée sur sa base, à l'horloge simulée (J+13, J+15, J+61) |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_1` (critère 1, §13 lenteur) | La joueuse règle ses plafonds d'IA. Voyant vert ; rpg-media lent : orange avec « Les images et les voix sont lentes en ce moment. » (FR + EN) ; puis vert. Aucune alerte. |
| `test_2` (critère 1, §13 message manuel) | L'admin publie « Maintenance ce soir à 21 h » : la joueuse le voit avec le voyant. |
| `test_3` (critères 2 et 3, §13 panne) | Partie lancée avec le MJ IA ; l'écran de la table de la joueuse reçoit le voyant en premier, puis le message manuel. gm-agents tombe et la joueuse agit : voyant orange (« Le MJ IA est lent en ce moment. »), rouge après 2 minutes (« Le MJ IA est indisponible pour le moment. »), relayé sur l'écran de la table. **Une** alerte Pushover urgente (priorité 1) entre 2 et 3 minutes : « URGENT — rpg-gm-agents ne répond plus », « Partie en cours : « Le Phare des Brumes ». ». Page admin : gm-agents rouge « sans réponse depuis 2 minutes » ; par l'identifiant de requête de l'action : la commande WebSocket (partie, joueuse), les appels au hub et au codex, l'échec de l'appel à gm-agents (`upstream.failed`) et l'action restée sans résultat (`agent.action_failed`, erreur), retrouvée aussi en filtrant sur la partie. gm-agents relancé : **une** notification « Retour à la normale », voyant vert ; rien d'autre n'est envoyé. |
| `test_4` (§13 non admin, SA-4) | La joueuse (session navigateur) reçoit 403 sur la vue d'ensemble, les journaux et le message manuel ; la page `/admin/sante` ne contient aucune donnée. Tout jeton `Authorization`, même de l'admin : 403 ; sans compte : 401. Le collecteur refuse tout appel sans son jeton (401), jeton de sonde compris. Aucun outil MCP du hub ne touche la santé, les journaux ou l'admin. WebSocket : la table n'envoie que le voyant (niveau, phrase, message manuel), vérifié au test 3. |
| `test_5` (§13 secrets) | Ni les journaux des sept services et du collecteur, ni la base du collecteur (journaux, mesures, alertes) ne contiennent le mot de passe des comptes, le texte de la joueuse, le jeton de sonde, le jeton de l'API, la clé Pushover, un jeton JWT ou les plafonds d'IA de la joueuse. |
| `test_6` (critère 4, §13 rétention) | J+13 : rien ne change. J+15 : plus aucune mesure ni ligne détaillée ; créneaux de 5 minutes (relevés, échecs de gm-agents, latences) ; seules les erreurs restent, compressées, et l'action en échec se retrouve encore par son identifiant ; l'alerte reste consultable. J+61 : tout est effacé. |

## Lancer la recette

`scripts/recette-preparation.sh` joue toutes les recettes du dossier `recette/` (celle-ci ajoute environ 5 min). Pour
celle-ci seule :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_sante_recette.py   # ~5 min
```

Les tests forment un seul parcours : jamais un seul avec `-k`.

## Résultat

07/12/2026, `main` de chaque dépôt + le correctif rpg-table ci-dessous : `6 passed in 315.00s`. Voyant orange dès la
panne, rouge à 118 s ; alerte Pushover urgente à 127 s, une seule ; « Retour à la normale » 65 s après la relance de
gm-agents ; à J+15, 399 mesures agrégées, une erreur gardée (l'action en échec), 706 lignes détaillées effacées.

## Écart trouvé et corrigé

- **rpg-table** : gm-agents en panne, la table passait l'action de la joueuse en `uncertain` sans écrire aucune ligne
  de journal. La page admin montrait l'action sous son identifiant, mais rien sur sa cause (SA-7, parcours admin
  étape 3). La table journalise désormais l'échec de chaque appel à gm-agents (`upstream.failed`, avertissement, type
  d'erreur seulement) et l'action en échec ou incertaine (`agent.action_failed`, erreur : gardée 60 jours, alors que
  les avertissements sont effacés à 14 jours).

## Limites

- Le Pushover de la recette est local : la vraie clé se vérifie au NAS avec `python -m rpg_sante alerte-test`
  ([`deploiement/10-exploitation.md`](deploiement/10-exploitation.md)).
- L'affichage « Page introuvable » de `/admin/sante` pour un non-admin est rendu par la page du hub (tests du hub) ;
  la recette vérifie que la page servie ne contient aucune donnée et que toutes ses routes refusent.
- La lenteur est simulée devant rpg-media pour le seul collecteur : les membres n'ont pas d'images lentes à l'écran.

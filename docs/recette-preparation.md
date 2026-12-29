# Recette de la préparation du scénario : « Le Phare des Brumes »

CDC « Préparation du scénario en amont » v1.0 (validé le 27/11/2026), lot 7. La recette écrit « Le Phare des Brumes »
dans le Studio, le laisse se préparer seul, le fait corriger par la créatrice, puis le joue depuis le hub et la table
avec le MJ IA. Elle couvre les critères 1 à 6 du §14 du CDC. Le critère 7 est la revue indépendante.

Code : `recette/test_phare_des_brumes.py` (un test par critère, dans l'ordre du parcours), `recette/support/`
(lancement des services) et `recette/phare-des-brumes.json` (contenu du Studio et catalogue de la banque de sons).

## Ce qui est réel, ce qui est simulé

Sept services réels tournent chacun dans son processus, avec son venv, sa base SQLite et un port local : hub, rules,
characters, codex, media, table et gm-agents. Les jetons viennent du vrai hub. Chaque client de service reçoit les
droits que son code demande, jamais plus que ceux de production, préparation comprise : `codex:prepare` et
`media:prepare` pour gm-agents, `codex:write` pour la table et pour gm-agents (monde partagé : nouvelles marquées vues,
événements proposés). Ils reçoivent la campagne au lancement de la partie,
comme en production (pas de `--all-campaigns`). Écart relevé : la table demande `media:generate` et `characters:state`,
absents de sa ligne dans `docs/identity.md` du hub.

| Élément | Dans la recette |
|---|---|
| Modèle de langue | fournisseur factice réactif de gm-agents (`LLM_PROVIDER=fake`) : préparation, narration, retour au scénario |
| Voix et images | fournisseurs `fake-speech` et `fake-image` de rpg-media : vrais jobs et vrais fichiers, octets factices |
| Ambiances | vraie banque de sons : le catalogue de l'opérateur (`MEDIA_SOUND_CATALOG_DIR`), deux sons CC0 |
| Agent de préparation | la vraie commande `rpg-gm-agents prepare`, un passage à la fois (ce que `--watch` répète) |
| Réflexion du MJ IA | 20 s ajoutées à la première requête au modèle du tour (`support/gm_agents.py`, CDC §13) |
| Délai de retour | réglé à 5 min au lancement dans le hub ; la recette recule ensuite de 6 min l'heure de début du hors scénario dans la base de la table, au lieu d'attendre |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_1` (critère 1) | Univers, lieux, PNJ, scénario, acte et deux scènes créés au Studio : tout part en file sans autre geste. Après les passages de l'agent, chaque scène a ses cinq éléments prêts (narration et répliques avec voix, image, ambiance de la banque avec source et licence CC0, trois textes d'attente) ; l'univers a son stock de huit textes. |
| `test_2` (critère 2) | La créatrice remplace l'image et corrige la narration du quai, puis renomme le lieu. L'agent repasse : les deux corrections sont intactes, les autres éléments du quai suivent le nouveau nom, la scène du phare n'est pas touchée. |
| `test_la_partie…` | L'hôte lance la partie depuis le hub (scénario, MJ IA, délai de 5 min), la joueuse rejoint avec un prêt-à-jouer, la partie démarre et le MJ IA est connecté. |
| `test_3` (critère 3) | Avant la diffusion, la joueuse ne lit ni les scènes ni leurs fichiers. Le MJ lance le quai : image, musique et narration corrigée arrivent en moins d'une seconde. La réplique préparée de Yann suit avec sa voix. gm-agents ne reçoit aucune requête et le modèle n'est jamais appelé. |
| `test_4` (critère 4) | Pendant une réflexion de 20 s, la musique de la scène continue. Le premier texte d'attente arrive en moins de 2 s, puis un texte suit l'autre avec moins d'une seconde d'écart. Les trois textes de la scène passent d'abord, puis le stock de l'univers, sans répétition. Tout s'arrête dès la réponse du MJ IA. |
| `test_5` (critère 5) | Le MJ déclare le hors scénario : lui seul reçoit l'alerte. Les suggestions proposent les éléments inutilisés (Maëlle, Corentin, la taverne, la scène du phare), mais pas Yann, déjà joué. Le MJ improvise Gwen : elle apparaît au Studio dans la version de la campagne, marquée « improvisée » avec sa séance et « MJ humain ». La base de l'univers reste intacte. |
| `test_6` (critère 6) | Avant le délai, le MJ IA ne ramène personne. Une fois le délai écoulé, au tour suivant, il lève lui-même le hors scénario et narre le retour au quai, la scène en cours, sans la rejouer. Enfin, rien de la scène du phare, jamais jouée, n'a atteint l'écran de la joueuse. |

## Lancer la recette

Prérequis : les dépôts des sept services, rangés dans `rpg-platform/` (disposition du NAS) ou à côté
(dossier de tâche), ou bien `RECETTE_ROOT`. Chacun a un `.venv` installé selon son README. Le Python qui lance pytest
doit avoir `pytest`, `httpx` et `websockets` ; le venv de rpg-table convient. Aucune clé, aucun réseau, aucun Docker.

```sh
scripts/recette-preparation.sh            # ~75 s, 7 tests
```

Les tests forment un seul parcours : chacun reprend l'état du précédent. On les lance donc ensemble, jamais un seul
avec `-k`.

Il manque le dépôt ou le venv d'un service ? Les tests sont **ignorés** et la raison est affichée (`-rs`) ; ils
n'échouent pas. Une recette « verte » dont tous les tests sont ignorés ne prouve donc rien. Sans venv de rpg-table et
sans `RECETTE_PYTHON`, le script s'arrête avant pytest (code 2). Chaque service écrit son journal dans le dossier temporaire de
pytest (`recette0/<service>.log`).

## Résultat (29/11/2026, `main` de chaque dépôt)

`7 passed in 79.60s`. Réflexion de 24,6 s, premier texte d’attente à 1,63 s du geste de la joueuse, neuf textes,
écarts de 0,02 à 0,15 s entre deux textes. Revue indépendante : PASS (`7 passed in 78.11s`).

## Limites

- Le hors scénario est déclaré par le MJ humain (le bouton de sa vue, même route que l'outil MCP). Le signalement par
  le MJ IA lui-même (`flag_off_scenario`, PS-18) n'est pas joué : le fournisseur factice ne l'appelle jamais. Les deux
  voies passent par la même mise à jour de la table.
- Le même compte (`admin`) crée l'univers et héberge la partie.
- Le premier texte d'attente arrive à environ 1,7 s du geste, pour un seuil à 2 s. Sur un NAS très chargé, ce test
  peut échouer : c'est alors le constat ci-dessous qui s'aggrave.

## Constats

- Le premier texte d'attente arrive à environ 1,7 s du geste de la joueuse : dans les 2 s tolérées, pas sous la
  cible d'1 s. La table ne compte les 0,8 s avant le premier texte qu'à partir du début du tour du MJ IA, et il
  faut environ 0,9 s pour en arriver là : envoi de l'action, file, lecture du hub et de la fiche. La musique de la
  scène, elle, ne s'arrête jamais, donc la table n'est jamais silencieuse. Démarrer l'attente dès l'acceptation de
  l'action ramènerait le premier texte sous la seconde (rpg-table).
- Lancer une scène note comme joués la scène et ses médias, mais pas son lieu ni ses PNJ. Un PNJ compte comme joué
  dès qu'une de ses répliques passe. Après le seul lancement du quai, le lieu du quai et Yann restent donc proposés
  parmi les éléments inutilisés.

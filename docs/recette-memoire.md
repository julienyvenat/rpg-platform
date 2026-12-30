# Recette de la mémoire de campagne : deux séances du « Phare des Brumes »

CDC « Mémoire de campagne » v1.0 (validé le 27/11/2026), lot 6. La recette joue deux séances de la même campagne avec
le MJ IA, sur la vraie pile de [la recette de la préparation](recette-preparation.md) (mêmes services, mêmes données,
même fournisseur factice réactif). Elle couvre les critères 1 à 5 du §14 et les exigences de test du §13. Le critère 6
est la revue indépendante.

Code : `recette/test_memoire_campagne.py` (un test par étape, dans l'ordre du parcours). Données :
`recette/phare-des-brumes.json`, plus le roi Gradlon, ajouté par la recette pour le critère 4.

## Réglages propres à cette recette

| Élément | Dans la recette |
|---|---|
| Rattrapage de la mémoire | `GM_AGENTS_MEMORY_SWEEP_S=10` (120 s par défaut) : la fin d'une séance active (message ou annonce de la table depuis moins de 15 min) est vue 10 s au plus après la clôture dans le hub, celle d'une séance calme 2 min au plus |
| Passages par lots | `GM_AGENTS_MEMORY_BATCH_CHARS=0` : passages en fin de séance seulement, comme une séance courte |
| Préparation | aucun passage de `prepare` avant la séance 1 : seule la mémoire choisit ce qui est préparé pour la séance 2 |
| Catalogue des scènes | la table le garde une minute par campagne ; la recette attend son expiration en début de séance 2 |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_seance_1…` | La créatrice écrit le scénario (rien n'est préparé). L'hôte lance la partie avec le MJ IA, la joueuse remercie Yann, traverse droit au Phare des Brumes, se demande qui paie Corentin et promet à Maëlle de rallumer la lanterne. Le roi Gradlon est tué : le MJ l'écrit dans la version de l'univers de la campagne et note le fait dans la mémoire. L'hôte termine la séance dans le hub, rien d'autre. |
| `test_1` (critère 1) | Sans autre geste du MJ, la mémoire contient les PNJ prévus (Yann « amical », Maëlle), le phare visité, le quai **raté** (prévu avant le phare), la piste sur Corentin, la promesse, le résumé MJ ; chaque entrée de l'IA porte sa séance. |
| `test_5` (critère 5) | Le MJ reçoit « Pistes pour la prochaine séance » : le quai raté et la piste, chacun avec une proposition de l'IA. La préparation d'avance a pris la scène du quai, et elle seule ; son contenu ne contient rien de la campagne. La file de préparation rattache ensuite ses voix et images. |
| `test_la_memoire…` (§13) | Les routes REST et outils MCP de la mémoire servent le MJ ; la joueuse reçoit 404 (REST) et `not_found` (MCP du hub) sur les mêmes. Rien de la mémoire, ni aucun secret du MJ, n'arrive sur son écran (WebSocket de la table) ; même contrôle à la fin de la séance 2. |
| `test_4` (critère 4) | Le roi est mort dans la version de la campagne, vivant dans la base. Une nouvelle campagne partie de la base le voit vivant, une partie de la version de la campagne le voit mort. La créatrice remonte la mort : la base change alors. |
| `test_3` (critère 3) | Le MJ corrige Yann : « hostile », avec son texte. |
| `test_seance_2…` | L'hôte planifie la séance 2 dans la même campagne, l'ouvre et la lance ; la joueuse est présente ; l'hôte prépare la table : le MJ IA est connecté. |
| `test_2` (critère 2) | Le résumé joueurs est lu d'office (`recap.published`) : court, sans secret du MJ, sans résumé MJ. La requête qui l'a fait écrire contient la séance 1 vue des joueurs, et rien de ce que seul le MJ sait (la mort du roi figure pourtant dans les requêtes du relevé, vue MJ). La joueuse le relit ensuite à la table. Le narrateur du MJ IA reçoit ce résumé-là au premier tour. |
| `test_la_scene_preparee…` (critères 5 et 3) | La séance 2 garde le scénario de la partie. La scène du quai, préparée d'avance, se joue sans appel au modèle. La joueuse remercie Yann : après la séance, l'entrée corrigée reste « hostile » avec son texte, et l'avis de l'IA attend le MJ (`ai_pending`). Le quai n'est plus un lieu raté. |

## Lancer la recette

`scripts/recette-preparation.sh` joue les trois recettes du dossier `recette/` (~5 min). Pour celle-ci seule, lancer
pytest sur le fichier avec le même Python :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_memoire_campagne.py   # ~110 s
```

Les tests forment un seul parcours : jamais un seul avec `-k`.

## Résultat (01/12/2026, `main` de chaque dépôt + les deux correctifs ci-dessous)

`9 passed in 109.92s` ; les trois recettes ensemble : `23 passed in 331.98s`.

## Écarts trouvés et corrigés

- **rpg-gm-agents** : les lieux et PNJ prévus du scénario étaient lus sous une forme que le vrai codex ne sert pas
  (noms `{"text", "content_lang"}`, `get_location` → `{location, relations}`). Avec le vrai codex, aucun PNJ ni lieu
  n'était relevé et aucun lieu raté n'était vu. Les tests unitaires utilisaient un faux codex à l'ancienne forme.
- **rpg-hub** : une séance planifiée dans la campagne d'une partie n'avait pas de scénario (il était porté par le
  salon de la première séance). Elle reprend désormais celui de la partie : scènes de la table, lieux prévus de la
  mémoire et préparation d'avance jouable en séance 2.
- **rpg-platform** : `compose.yaml` ne donnait pas `HUB_MCP_URL` à gm-agents ; sans elle, la mémoire reste vide en
  production. Le client de service gm-agents n'avait pas non plus `hub:append` (`docs/deployment.md`,
  `identity.md` du hub) : sans lui, toute écriture de la mémoire est refusée. La pile de recette a les deux ;
  **au NAS, mettre à jour le client gm-agents** (commande de `deployment.md`, secret conservé) et redéployer gm-agents.

## Limites

- Le fournisseur factice ne relève jamais de fait (`fact`) : la mort du roi est écrite par le MJ, dans la version de
  la campagne et dans la mémoire, comme il le ferait au Studio. La mémoire n'écrit jamais dans le codex.
- La séance 2 est lancée par la route de planification des séances de campagne : le hub n'a pas de bouton
  « séance suivante » dans le salon d'une partie.
- Que le narrateur ait bien *utilisé* le résumé ne se vérifie pas avec le fournisseur factice : la recette vérifie
  qu'il l'a reçu.

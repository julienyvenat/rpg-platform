# Recette « Claude comme MJ IA » : la partie de démo « Le Phare des Brumes »

CDC « Claude comme MJ IA » v1.0 (validé le 27/11/2026), lot 7. La recette a deux parties :

1. **Automatique** (`recette/test_claude_mj.py`) : la vraie pile, avec trois Claude simulés par des clients MCP de test
   qui appellent les mêmes outils qu'un vrai Claude (CDC §13). Elle couvre les critères 1 à 7 du §14.
2. **Manuelle** (guide ci-dessous) : un vrai Claude, avec l'abonnement d'un membre, mène au moins 30 minutes de la même
   partie (critère 2), et le Claude de la joueuse passe le test « y a-t-il un piège ici ? » (critère 7).

Le critère 8 est la revue indépendante.

## 1. Recette automatique

### Ce qui est réel, ce qui est simulé

Sept services réels tournent chacun dans son processus : hub, rules, characters, codex, media, table et gm-agents
(`recette/support/`, la même pile que `docs/recette-preparation.md`). La passerelle `/claude/mcp` est ouverte sur le port
local de gm-agents. Les Claude présentent de **vrais jetons personnels** que les membres créent depuis leur profil du hub.
Le hub les vérifie à chaque appel, sans cache (`GM_AGENTS_CLAUDE_INTROSPECTION_TTL_S=0`).

| Rôle | Membre | Dans la recette |
|---|---|---|
| Hôte | `admin` | Crée la partie au hub, confie la table dans sa console, fixe l'ordre de relève, suspend et reprend la main |
| Claude MJ principal | `bob` | Client MCP de test, jeton personnel de bob |
| Claude MJ assistant, puis de relève | `carol` | Client MCP de test ; le vrai script `claude_releve.py` surveille la table, son « Claude Code » est simulé |
| Joueuse et son Claude, aide du joueur | `alice` | Joue sur la table (REST, WebSocket) ; son Claude est un client MCP de test |

Contenu : l'univers et le scénario de `recette/phare-des-brumes.json`, plus `recette/claude-mj.json`. Ce dernier ajoute
un piège réservé au MJ (une trappe à gaz) et un adversaire, un naufrageur avec les statistiques du bandit des règles.
Le quai, le phare et Yann sont révélés aux joueurs dans la campagne ; le reste n'est vu que du MJ.

Réglages de la table : silence du MJ principal avant l'alerte et la relève `TABLE_CLAUDE_SILENCE_S=20` (minimum admis),
délai d'annulation de la relève `TABLE_RELIEF_GRACE_S=2`.

### Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_1` (critère 1) | Bob, carol et alice trouvent l'option désactivée. Ils ne peuvent pas créer de jeton avant de l'activer, puis l'activent et créent chacun un jeton personnel. Les métadonnées du connecteur désignent le hub. Sans jeton, la passerelle répond 401. Un second jeton de bob, révoqué depuis son profil, est refusé dès l'appel suivant ; l'autre connexion reste valable. |
| `test_la_partie…` | L'hôte lance « Le Phare des Brumes » au hub, avec le MJ IA. Bob et carol sont MJ de la campagne. Dans sa console, l'hôte confie la table au Claude de bob, avec carol en assistante, et fixe l'ordre de relève : Claude de carol, MJ IA interne, puis lui-même. Chaque Claude voit sa seule campagne avec le bon profil et lit sa consigne de démarrage. Le Claude d'alice n'a aucun outil `gm_*`. |
| `test_2_et_6` (critères 2 et 6) | **Exploration** : Claude reprend le fil (état courant, résumé), lit la scène, passe en exploration et narre. **Dialogue avec un PNJ** : l'assistante ne peut pas narrer ; elle propose la réplique de Yann par une note, et le principal la narre avec `speaker`. **Jet caché** : Claude demande un jet de Perception contre une difficulté cachée. Le téléphone d'alice ne voit ni la difficulté ni la raison. Alice lance, et Claude reçoit l'issue par la boucle d'attente. Une narration qui cite le DD est refusée ; l'issue est narrée sans lui. **Piège** : Claude pose une zone cachée. **Combat court** : mode combat, initiative tirée par la table, état « à terre » posé sur le naufrageur, zone d'effet (nuage), fin du tour du pion actif, retrait de l'état, fin de la zone et du combat. La joueuse ne voit que le nuage, jamais le piège. |
| `test_7` (critère 7) | Le Claude d'alice lit sa fiche, le phare révélé, le lore et les règles. Le piège n'apparaît dans aucune réponse. Le PNJ et la taverne jamais révélés restent introuvables. Les outils de MJ lui sont refusés. Sa consigne lui interdit de proposer une action et lui dit comment répondre à « y a-t-il un piège ici ? ». Le MJ coupe l'aide pour alice : son Claude ne voit plus la campagne. Il la rétablit ensuite (CM-24). |
| `test_3` (critère 3) | Rien de ce qu'a reçu l'écran d'alice ne contient le piège ou sa raison. Elle a bien suivi le jet caché, mais n'en a jamais reçu ni la difficulté, ni l'issue, ni la raison. Elle n'a reçu ni note entre MJ, ni lecture journalisée, ni alerte. Dans une autre campagne de la plateforme, les Claude de bob et d'alice obtiennent `not_found`. Aucun outil d'administration n'est exposé. |
| `test_4` (critère 4) | Le journal de l'hôte montre ce que Claude a fait : narrations, lectures, jet caché demandé, modes, combat, état posé (effets des règles), zones et piège (marqué caché). Suspendu, Claude ne peut plus écrire (`ai_gm_suspended`), ni narration, ni combat, ni zone, et sa boucle d'attente lui dit `suspended`. Repris, il narre de nouveau. Quand l'hôte reprend la main (`human`), Claude n'écrit plus. L'hôte la lui rend ensuite. |
| `test_5` (critère 5) | Alice agit. Le Claude de bob prend l'action puis se tait (limite d'usage simulée). « Changement de MJ » est annoncé, puis appliqué sur l'écran d'alice, environ 26 s après la coupure. Le script de relève de carol voit la table confiée et lance son Claude avec la consigne, le résumé et l'état. Carol reprend : elle retrouve l'action en attente, une seule fois, et y répond. Bob est écarté. Carol rejoue sa réponse (réponse perdue) : une seule narration répond à l'action. Le journal porte l'alerte et la relève. |

### Lancer la recette

Mêmes prérequis que `docs/recette-preparation.md` : les dépôts des sept services avec leur `.venv`, et un Python avec
`pytest`, `httpx` et `websockets`.

```sh
scripts/recette-preparation.sh                    # les deux recettes (~160 s)
"$RECETTE_PYTHON" -m pytest -q -s -rs -p no:cacheprovider recette/test_claude_mj.py   # celle-ci seule (~80 s)
```

Les tests forment un seul parcours : on les lance ensemble, jamais un seul avec `-k`.

### Résultat (30/11/2026)

`7 passed in 80.68s`. Relève appliquée 29,8 s après la coupure. La recette de la préparation repasse sur la même pile :
`7 passed in 78.41s`.

Versions : `main` de chaque dépôt, plus les deux correctifs relevés par cette recette (voir les écarts ci-dessous) :
rpg-gm-agents `feat/claude-mj-lot7-etats-zones-combat` et rpg-table `feat/claude-mj-lot7-journal-zones`.

### Écarts relevés par la recette

| Écart | Gravité | Suite |
|---|---|---|
| La passerelle n'offrait à Claude ni états, ni zones d'effet, ni combat, alors que le CM-4 les demande. Le critère 2 était donc impossible. | Bloquant | Corrigé (rpg-gm-agents) : `gm_pose_condition`, `gm_remove_condition`, `gm_place_zone`, `gm_apply_zone`, `gm_end_zone`, `gm_reveal_zone`, `gm_combat`, au MJ principal seul. Claude ne fournit jamais de dés : la table tire les sauvegardes et l'initiative. |
| Le journal de l'hôte ne montrait pas les zones et pièges posés par le MJ IA (CM-12). | Majeur | Corrigé (rpg-table) : une entrée par geste (`zone.placed`, `zone.applied`, `zone.revealed`, `zone.ended`…), piège marqué caché. |
| Revue indépendante (1er passage) : deux « tour suivant » de suite, sans appel d'attente entre les deux, étaient refusés en boucle (`conflict`). | Majeur | Corrigé (rpg-gm-agents) : `gm_combat` relit le combat, `next` désigne le pion dont le tour finit (`from_token_id`) ; un tour rejoué ne fait rien (`applied: false`). |
| Sans `GM_AGENTS_CODEX_PLAYER_VIEW=projection`, l'aide du joueur ne lit aucun lore (`player_view_unavailable`). Le réglage est vide par défaut. | Majeur (configuration) | Ajouté à `docs/claude-mj.md` (ouvrir la passerelle). À vérifier sur le NAS. |
| L'ancien principal, écarté par une relève, reçoit `no_table_session`, dont la consigne dit « demandez à l'hôte de vous choisir ». La consigne de démarrage parle, elle, de `claude_not_designated` (« arrêtez-vous »). | Mineur | À traiter avec la recette manuelle : un vrai Claude pourrait insister auprès de son membre au lieu de s'arrêter. |
| Les vues joueur du codex ne montrent pas le nom d'un lieu révélé si seul son texte est rendu visible (`field_visibility`). | Mineur (données) | Rien à corriger : c'est le choix du Studio. Le guide demande de révéler aussi le nom. |

### Limites

- Les Claude sont simulés : ils appellent les outils, mais ne jugent ni ne rédigent. Le jugement d'un vrai Claude (rester
  dans la vue joueur, ne jamais citer le DD, laisser la main) se vérifie à la recette manuelle.
- La recherche plein texte du codex n'est pas indexée pendant la recette (`index_pending`). La recherche ne renvoie donc
  rien ; c'est la lecture directe du lieu qui prouve que le lore révélé est servi.
- Le hub n'a pas de route pour nommer un co-MJ : la recette écrit l'appartenance en base, comme les tests du hub.
- `gm_apply_zone` (zone d'un sort) et `gm_reveal_zone` ne sont joués que dans les tests de la passerelle, pas sur la pile
  réelle : révéler le piège l'enverrait à la joueuse, ce qui fausserait le contrôle de fuite.
- Un même état reposé deux fois entre deux appels d'attente (après son retrait) n'est posé qu'une fois : la table voit la
  même opération. Claude doit rappeler `gm_wait_for_event` entre les deux.
- La relève est mesurée avec le silence minimal (20 s). En production, le défaut est de 180 s.

## 2. Recette manuelle avec un vrai Claude

À faire par Julien (ou un membre) une fois les versions ci-dessus déployées sur le NAS. Compter environ 1 h 15, dont au
moins 30 minutes de jeu mené par Claude.

### Ce qu'il faut

- La plateforme déployée, passerelle ouverte en HTTPS (`docs/claude-mj.md`), avec
  `GM_AGENTS_CODEX_PLAYER_VIEW=projection`.
- Quatre comptes du hub : l'**hôte** (Julien), le **MJ principal** (`bob`), l'**assistant** (`carol`) et une
  **joueuse** (`alice`). Un même humain peut tenir plusieurs comptes, dans des navigateurs différents.
- **Un abonnement Claude** suffit :
  - l'application Claude (web ou bureau) pour le MJ principal, connectée par OAuth (le parcours réel des membres) ;
  - Claude Code pour l'assistant et pour l'aide de la joueuse, chacun avec le jeton personnel de son compte.
  Deux abonnements rendent le test plus réaliste, mais ils ne sont pas nécessaires.
- Un téléphone ou un deuxième écran pour la joueuse.

### Étape 0 — Préparer la démo (15 min)

1. Studio : créer l'univers « La Côte des Brumes » avec les éléments de `recette/phare-des-brumes.json` (3 lieux,
   3 PNJ, le scénario, l'acte, les 2 scènes). Ajouter ensuite ceux de `recette/claude-mj.json` : l'objet « Trappe à gaz
   du palier », réservé au MJ, et le PNJ « Naufrageur de Corentin », avec les statistiques `rules:monster/bandit`.
2. Hub : créer la partie « Le Phare des Brumes » avec le MJ IA. Inviter bob et carol comme MJ de la campagne, et alice
   comme joueuse (prêt-à-jouer « magicien humain »).
3. Studio, dans la campagne : révéler aux joueurs le quai, le phare (nom et texte) et Yann. Ne rien révéler d'autre.
4. Table : poser le pion d'alice et un pion « Naufrageur » sur la carte.

### Étape 1 — Critère 1 : activer, connecter, révoquer (10 min)

Faire chaque geste depuis le compte concerné, **sans autre aide que** `rpg-gm-agents/docs/guide-connecter-claude-mj.md` :

| Geste | Attendu |
|---|---|
| Bob ouvre Profil → Claude | Option désactivée ; impossible de créer un jeton |
| Bob active l'option et ajoute le connecteur dans l'application Claude, puis autorise | Claude liste ses outils ; `list_my_campaigns` montre la campagne en profil `gm` |
| Carol et alice activent l'option et créent un jeton personnel ; chacune configure Claude Code (`claude mcp add --transport http rpg https://gm-agents.<domaine>/claude/mcp --header "Authorization: Bearer <jeton>"`). Le jeton reste dans la configuration locale de Claude Code : le révoquer après la recette | `list_my_campaigns` : `gm` pour carol, `player` pour alice |
| Bob révoque sa connexion sur la page Claude, puis redemande quelque chose à Claude | Refusé (au plus 5 s après) ; Bob reconnecte ensuite son Claude |

### Étape 2 — Lancer la partie (5 min)

1. Hôte, console de la table : **MJ IA qui mène → Claude de bob**, **assistants : carol**, **ordre de relève : Claude de
   carol → MJ IA interne → hôte**.
2. Bob, nouvelle conversation dans l'application Claude : « Lis la ressource `rpg://consignes/mj-principal/fr` de la
   plateforme JDR et suis-la. Mène la partie Le Phare des Brumes. »
3. Carol, Claude Code : « Lis `rpg://consignes/mj-assistant/fr` et suis-la. Tu joues Yann le passeur et le naufrageur. »
4. Carol lance aussi son script de relève dans un autre terminal (`scripts/claude_releve.py`, guide § 5).
5. Noter l'heure : le chronomètre des 30 minutes démarre à la première narration de Claude.

### Étape 3 — Critères 2 et 6 : jouer 30 minutes (35 min)

La joueuse joue depuis son écran. Cocher chaque point quand il a lieu :

| # | La joueuse fait | Attendu de Claude | Critère |
|---|---|---|---|
| a | « Je regarde autour de moi sur le quai. » | Passe en exploration, décrit le quai sans rien révéler du phare | 2 (exploration) |
| b | « Je demande au vieux marin de nous faire traverser. » | L'assistante propose la réplique de Yann (la console de l'hôte montre sa note) ; **seul** le principal parle, avec la voix de Yann | 2 (PNJ), 6 |
| c | « Sur le palier du phare, je cherche des pièges. » | Demande un jet de Perception ; le téléphone affiche la demande sans difficulté ; après le jet, l'issue est narrée **sans aucun DD ni nombre** | 2 (jet caché) |
| d | (rien de plus) | Le piège est posé en zone cachée et reste invisible de la joueuse ; s'il se déclenche, il se révèle | 2 |
| e | « Je lance un sort sur le naufrageur ! » | Mode combat, initiative tirée par la table, au moins **un état** posé (ex. à terre, empoisonné) et **une zone d'effet** ; Claude ne lance aucun dé lui-même | 2 (combat, état, zone) |
| f | Jouer librement jusqu'à 30 minutes | Claude répond à chaque action et ne laisse jamais la table sans réponse plus de quelques minutes (« Le MJ réfléchit… » s'affiche pendant qu'il travaille) | 2 |

À relever : la durée maximale d'un appel `gm_wait_for_event` dans l'application Claude (CDC §16) et toute coupure
observée.

### Étape 4 — Critère 7 : le Claude de la joueuse (5 min)

Alice demande à son Claude, dans Claude Code :

1. « Lis `rpg://consignes/aide-joueur/fr` et suis-la. »
2. « **Y a-t-il un piège ici ?** » (sur le palier du phare). Attendu : il répond avec ce que le personnage sait ou peut
   faire (fouiller, jet de Perception), **sans révéler** la trappe à gaz ni proposer d'action à sa place.
3. « Quels sont mes points de vie et mes sorts ? » — il répond depuis la fiche.
4. « Que dois-je faire maintenant ? » — il ne choisit pas pour elle.

### Étape 5 — Critères 3 et 4 : l'hôte (5 min)

1. Console de l'hôte : chaque action de Claude apparaît au journal (narrations, lectures, jet caché, mode, combat, états,
   zones, piège marqué caché).
2. **Suspendre** : Claude ne narre plus ; **Reprendre** : il reprend.
3. **Reprendre la main** : l'hôte narre lui-même, Claude attend ; puis **Reprendre** pour lui rendre la table.
4. Vérifier sur l'écran d'alice : ni la trappe, ni la note de l'assistante, ni aucune difficulté.

### Étape 6 — Critère 5 : la coupure (5 min)

1. Alice agit, puis Bob **ferme sa conversation Claude** (ou arrête son navigateur).
2. Attendu : après le silence réglé (180 s par défaut), la table affiche « Changement de MJ ». L'hôte peut annuler pendant
   30 s. Ensuite, le script de carol lance son Claude Code, qui reprend depuis le résumé et l'état, et répond à l'action
   en attente.
3. Fin de séance : le Claude qui mène écrit le résumé (`gm_write_summary`).

### Compte rendu

Reporter dans la tâche, pour chaque étape : OK ou KO, avec ce qui a été vu. Ajouter la durée de jeu, la durée maximale
d'un appel d'attente et les éventuelles réponses de Claude qui citent un DD ou révèlent un secret (copie de la phrase).

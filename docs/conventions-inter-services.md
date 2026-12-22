# Conventions communes inter-services — v1

Contrat proposé par la tâche plateforme 01, à appliquer aux spécifications
et aux implémentations de chaque service après revue indépendante PASS.
Base : [spec rpg-rules](../rpg-rules/docs/spec-v1.md). Les exigences ci-dessous
définissent la cible ; elles ne déclarent pas les services existants conformes.

## Identifiants et références

- Nom de dépôt : `rpg-<service>` ; nom court dans les références : `rules`,
  `media`, `characters`, `codex`, `gm-agents`, `hub`, `table`.
- Identifiant local : `<type>/<slug>`, par exemple `spell/fireball` ou
  `character/elarion`. Type et slug suivent `[a-z0-9]+(?:[_-][a-z0-9]+)*`.
  Le séparateur `_` reste autorisé pour les types existants (`magic_item`).
- Le slug initial vient du nom EN lorsque disponible. Il reste stable après
  traduction ou renommage ; une collision reçoit un suffixe stable à la
  création. Les identifiants supprimés ne sont pas réattribués.
- Référence inter-services : `<service>:<type>/<slug>`, par exemple
  `rules:spell/fireball`. Elle désigne une identité, pas une URL.
- Une référence aux règles porte aussi `edition_id`, par exemple
  `{"ref": "rules:spell/fireball", "edition_id": "dnd5e-srd-5.2.1"}`.
  Le consommateur transmet cette édition au fournisseur ; il ne choisit pas
  implicitement l'édition courante pour une référence enregistrée.
- Les URL utilisent les segments type et slug séparément. Un service résout
  ses propres identifiants ; un consommateur conserve la référence externe
  et ne déduit pas l'identité d'un nom traduit. Les identifiants techniques
  de jobs ou de sessions peuvent utiliser un UUID comme slug.
- Les identifiants de sections de rules (`spells/casting-spells`) restent
  des chemins propres à ce service, distincts des identifiants d'entités.

## Langues et données

Chaque façade accepte `lang=en|fr`, avec **`en` par défaut**. Toute autre
valeur produit une erreur de validation. Les paramètres et données neutres
(`id`, `ref`, `level`, `edition_id`, codes d'erreur) restent identiques.

Les champs traduisibles persistés utilisent les clés `en` et `fr`, par
exemple `name: {en: "Fireball", fr: "Boule de feu"}`. Les descriptions
structurées peuvent utiliser `localized: {en: {...}, fr: {...}}` comme dans
rules ; la prose ne sert pas à identifier ni à apparier les entités.

Une réponse localisée indique `lang` et expose les textes dans cette langue.
Un endpoint qui fournit les deux traductions le déclare explicitement dans
son schéma OpenAPI et conserve les objets `{en, fr}` ; l'omission de `lang`
ne change pas la forme d'une réponse. Une traduction indisponible est `null`
dans un champ bilingue. Dans une projection localisée, le texte EN peut
servir de repli à condition de signaler `content_lang: "en"` pour ce texte.
Le contenu utilisateur monolingue conserve sa langue d'origine.

## REST

Les routes métier commencent par `/api/v1`. La documentation est disponible
sur `/api/docs`, son schéma sur `/api/openapi.json`. La web UI est hors de ce
préfixe. Les modèles SQLModel de stockage ne définissent pas implicitement
les réponses : les schémas d'entrée et de sortie filtrent les champs internes.

`GET /healthz` renvoie HTTP 200 et
`{"status": "ok", "service": "rpg-media"}` lorsque le processus répond.
Cette sonde de vie ne lance pas de génération ni d'appel fournisseur ; une
sonde de disponibilité des dépendances, si nécessaire, est documentée à part.

### Listes

- `limit` : entier de 1 à 200, défaut 50 ; un endpoint de recherche peut
  documenter un défaut 20. `offset` : entier positif ou nul, défaut 0.
  Une valeur invalide produit HTTP 422, sans correction silencieuse.
- Une collection paginée renvoie `items`, `total`, `limit`, `offset`.
  `total` compte les résultats après filtres et autorisation, avant pagination.
- L'ordre est documenté et stable, avec `id` comme dernier critère pour
  départager les égalités. Un offset au-delà du total renvoie une liste vide.
  Les mutations concurrentes peuvent déplacer les pages : aucune cohérence
  de snapshot n'est garantie par la pagination offset.
- Les filtres métier sont déclarés dans OpenAPI ; les filtres inconnus sont
  refusés. Une collection bornée non paginée (ex. langues disponibles)
  doit être annoncée comme telle dans son schéma.

Exemple de page :

```json
{"items": [], "total": 0, "limit": 50, "offset": 0, "lang": "en"}
```

### Erreurs

Toutes les erreurs REST produites par l'application utilisent cette enveloppe,
y compris validation FastAPI, route absente et erreur interne :

```json
{
  "error": {
    "code": "validation_error",
    "message": "Invalid parameters",
    "details": [{"field": "query.limit", "code": "out_of_range"}]
  },
  "request_id": "7e7a571a-90fa-4e62-bf5c-daf305a7d660"
}
```

`details` est toujours une liste, vide si sans précision. `message` peut être
traduit ; les consommateurs utilisent `code`. Les erreurs ne renvoient ni
valeur d'entrée brute, ni trace, chemin système, requête SQL ou secret.

| HTTP | Code commun | Situation |
|---|---|---|
| 400 | `bad_request` | Requête métier mal formée |
| 401 | `unauthorized` | Identité requise absente ou invalide |
| 403 | `forbidden` | Action non autorisée |
| 404 | `not_found` | Ressource ou route inexistante |
| 409 | `conflict` | Conflit avec l'état courant |
| 422 | `validation_error` | Paramètre ou corps invalide |
| 429 | `rate_limited` | Limite atteinte |
| 500 | `internal_error` | Erreur interne, message générique |
| 503 | `service_unavailable` | Dépendance indisponible |

Les handlers conservent les en-têtes utiles (`WWW-Authenticate`, `Retry-After`).
L'attribution reste présente quand une erreur inclut du contenu sous licence.
Les erreurs produites par le proxy avant l'application sont hors de ce contrat.
L'identité et les règles d'autorisation sont définies par la tâche plateforme 02.

## MCP et attribution

Utiliser le SDK Python officiel `mcp`, déjà employé par les squelettes locaux.
La version compatible est déclarée dans le packaging du service ; la logique
métier est partagée entre REST, MCP et web, sans serveur protocolaire maison.

- Transport Streamable HTTP à **`/mcp`**, sans dépendre d'une redirection
  `/mcp/` ; cycle de vie du serveur intégré au lifespan FastAPI.
- Transport stdio via `rpg-<service> mcp`. stdout contient uniquement les
  messages du protocole ; les logs vont sur stderr.
- Les descriptions d'outils indiquent au MJ quand les appeler, les arguments,
  les résultats et les éventuels effets d'écriture. Les langues et limites
  suivent les règles REST, avec paramètres explicitement typés.
- Les erreurs métier sont des résultats MCP signalés comme erreurs
  (`isError=true`), avec les codes communs dans leur contenu structuré.
  Les erreurs du protocole restent celles de JSON-RPC/MCP, sans enveloppe REST.
- Chaque résultat ou ressource qui contient du contenu sous licence porte
  `license` et `attribution`. Pour plusieurs origines, fournir une liste
  `sources` avec référence, licence, attribution et mention des modifications.
  Un extrait, une traduction ou une réponse paginée conserve ces informations.
- REST transmet les mêmes métadonnées ; la web UI les affiche. Le texte
  légal fourni par la source est conservé, sans traduction inventée.
  Un résultat purement technique (`service_info`, santé) n'a pas à inventer
  une attribution.

## Logs et corrélation

Un événement par ligne, JSON UTF-8. Champs obligatoires : `timestamp`, `level`,
`service`, `event`, `message`. Les horodatages sont UTC ISO 8601 avec suffixe
`Z`, par exemple `2026-10-11T12:00:00.000Z`.

Chaque requête HTTP reçoit un UUID généré par le service, renvoyé dans
`X-Request-ID`, repris dans les logs et les enveloppes d'erreur. Un appel
inter-services transmet cet identifiant ; le destinataire peut le conserver
uniquement s'il est un UUID valide, sinon il en génère un. En stdio, chaque
invocation d'outil reçoit son propre identifiant de corrélation.

Les logs de requêtes peuvent contenir méthode, **modèle de route** (sans
identifiant utilisateur), statut et durée `duration_ms`. Employer une liste
de champs autorisés, sans journalisation automatique des headers, cookies,
chaînes de requête, corps ou objets de configuration. Ne jamais journaliser
jetons, clés privées, mots de passe, URL signées, voix ou prompts utilisateur.
Les exceptions de fournisseur sont filtrées avant toute sortie ; un message
brut ou une trace qui contient des secrets ne doit pas être journalisé.
Les logs des serveurs et bibliothèques doivent respecter la même règle.

### Contexte d'une action et propagation (page santé, lot 0, SA-7)

Pour retrouver tout le chemin d'une action d'un service à l'autre, chaque
service (les sept services applicatifs ; rpg-platform n'exécute que le collecteur
de santé, lot 1) garde le **contexte de l'action en cours** (variables de contexte
Python) et l'ajoute automatiquement à **chacune** de ses lignes de log, y
compris les événements de bibliothèque :

| Champ | Contenu | Présent |
|---|---|---|
| `request_id` | UUID de l'action | dès qu'une requête, un outil MCP ou une commande WebSocket est en cours |
| `session_id` | partie (session de jeu) concernée, telle que le service la nomme | quand le service la connaît |
| `user_id` | `sub` du jeton vérifié (joueur, MJ ou client de service), identifiant opaque | après vérification de l'identité |

`level` reprend le niveau Python (`INFO`, `WARNING`, `ERROR`…) ; le collecteur
le compare sans tenir compte de la casse. Le `message` reste une phrase fixe
par événement ; aucun nom, texte saisi, limite ou secret n'y entre.

Propagation :

- **REST et MCP (Streamable HTTP)** : à l'entrée, `X-Request-ID` est repris
  s'il est un UUID valide, sinon remplacé. Chaque appel HTTP sortant fait
  pendant l'action (client `httpx`, y compris le client MCP du SDK) porte
  `X-Request-ID` avec la valeur du contexte, sauf si l'appelant l'a déjà posé.
  Chaque service installe ce comportement une seule fois au démarrage. Un
  appel vers un fournisseur tiers (IA, import externe) s'en retire avec
  l'extension httpx `rpg_no_request_id` : l'identifiant reste interne.
- **WebSocket** : la poignée de main reprend `X-Request-ID` comme en REST.
  Le `request_id` de chaque commande (UUID imposé par le protocole) devient
  l'identifiant du contexte pendant son traitement ; l'accusé, l'erreur et
  les appels sortants le portent, et le service journalise un événement par
  commande (type, résultat, durée), sauf les battements `ping` et les aperçus
  en direct (`zone.preview`), trop fréquents pour valoir une ligne chacun.
- **Tâches de fond** : une tâche lancée par une action (tour de l'IA MJ,
  génération de média) hérite de son contexte, donc de son `request_id`.
  Une tâche périodique sans action d'origine génère son propre UUID par
  passage.

### Filtre automatique des secrets

Chaque ligne passe, juste avant l'écriture, par un filtre de motifs qui
remplace par `[redacted]` : jetons JWT, en-têtes `Bearer`, clés d'API au
format connu (`sk-…`, `sk-ant-…`, `sk-or-…`, `AIza…`), blocs de clé privée
PEM, couples `password=`, `secret=`, `token=`, `api_key=` (et `:`),
identifiants placés dans une URL (utilisateur et mot de passe avant `@`) et paramètres de
signature d'URL (`sig`, `signature`, `X-Amz-Signature`). Le filtre est un
filet de sécurité : la liste blanche de champs et les messages fixes restent
la protection principale. Les contenus privés (limites des joueurs, secrets
du MJ, notes privées) n'ont aucun champ autorisé et ne sont jamais journalisés.

Tests attendus dans chaque service : une requête qui transporte des valeurs
sentinelles (jeton, mot de passe, clé, limite de joueur ou secret du MJ selon
le service) ne laisse aucune sentinelle dans les logs capturés ; un secret
glissé dans un champ autorisé ressort filtré ; un appel sortant pendant
une requête porte le même `X-Request-ID` que la requête entrante.

Preuve de bout en bout : `recette/test_sante_journaux.py` (pile réelle) suit
une action envoyée sur le WebSocket de la table jusqu'aux outils MCP appelés
par le MJ IA. Surcoût des journaux (CDC : moins de 1 %) : `bench/journaux.py`.

### Point de santé enrichi et collecte (page santé, lot 1, SA-5, SA-8 à SA-11, SA-16)

`GET /healthz` répond HTTP 200 tant que le processus répond, sans
authentification (sonde Docker comprise) :

```json
{"status": "ok", "service": "rpg-media", "version": "3f2c…", "started_at": "2026-12-05T21:00:00.000Z",
 "dependencies": {"database": {"status": "ok", "latency_ms": 2}, "storage": {"status": "ok", "latency_ms": 0}}}
```

- `version` : variable `RPG_VERSION` de l'image (argument de construction posé
  par `scripts/platform.sh` : commit déployé du dépôt), `null` si absente.
- `started_at` : démarrage du processus (dernier redémarrage), UTC.
- `dependencies` : seulement ce que le service possède (base, stockage,
  carte graphique pour media), jamais un autre service de la plateforme.
  `status` vaut `ok`, `degraded` ou `down` ; `latency_ms` est un entier.
  Le résultat est gardé 10 s : un appel répété ne touche pas la base.
- `status` global : `ok`, ou `degraded` dès qu'une dépendance n'est pas `ok`.

Avec l'en-tête `X-Sante-Token` égal à la variable `RPG_SANTE_TOKEN` du
service (comparaison à temps constant ; variable vide = jamais), la réponse
ajoute `metrics`, propre au service. Ces mesures sont des compteurs cumulés
depuis `started_at` ou des valeurs instantanées ; **jamais une clé, un
montant, un nom ni un texte saisi** :

| Service | `metrics` |
|---|---|
| rpg-media | `storage` : `free_bytes`, `total_bytes` du volume ; `jobs` : `queued`, `running`, `failed_last_hour`, chacun `{image, speech, sound, music}` (la musique générée, lot de nuit en dernière priorité, n'entre pas dans la file « pleine » des alertes) ; `gpu` : `configured`, `reachable`, `busy`, `memory_used_bytes`, `memory_total_bytes` (`null` si inconnus) ; `ai_providers` |
| rpg-gm-agents | `ai_providers` |
| rpg-hub | `sessions` : parties en cours (état `running`), au plus 200, `[{session_id, name, last_seen}]` ; `name` = nom de la partie (français, sinon la première langue), cité dans les alertes urgentes (lot 4) ; `last_seen` = dernière présence d'un participant (ISO UTC, `null` si personne), lue aussi par rpg-media pour ne jamais générer de musique pendant une partie (`MEDIA_GAME_ACTIVITY_URL`, musique générée) |
| rpg-table | `connections` : `active_sessions`, `connections`, `latency_ms_p50`, `latency_ms_max`, `sessions` (`[{session_id, connections, latency_ms_p50}]`) ; `timings` (accès rapide aux tables, lot 1) : `window_s` (3600), puis `table_open` et `view_switch`, chacun `{target_ms, count, p50_ms, max_ms, over_target}` sur la dernière heure (`p50_ms` et `max_ms` à `null` quand `count` vaut 0), mesurés par les navigateurs (ouverture : objectif 3 000 ms ; changement de vue : 1 000 ms), sans joueur ni partie |
| autres | `{}` |

`ai_providers` est une liste d'au plus 200 lignes
`{provider, kind, session_id, calls, errors, slow, relays, last_error_at}` :
`provider` est le nom technique du fournisseur (`openrouter`, `anthropic`,
`local-gpu`…, jamais l'identité du membre qui le fournit), `kind` le rôle ou
le type de média, `slow` les appels de plus de 20 s, `relays` les relèves
(passage à un autre fournisseur ou au fournisseur de secours).

La latence d'un joueur est l'aller-retour `ping`/`pong` mesuré par le client
de la table, qui le renvoie dans le `ping` suivant (`latency_ms`).

`GET /healthz/journaux?after=<seq>&limit=<n>` (même en-tête, sinon 404) rend
les dernières lignes de log du processus, déjà filtrées, telles qu'écrites :
`{"instance": "<uuid du processus>", "next": <seq>, "lost": <n>, "lines": [{…}]}`.
Le service garde les 5 000 dernières lignes en mémoire (anneau), sans les
accès à `/healthz` ; `lost` compte les lignes sorties de l'anneau avant
d'être relevées. Le service n'envoie rien lui-même : si la collecte tombe, il
continue sans rien attendre.

**Collecteur `rpg-sante`** (`sante/`, conteneur de la pile, sans route
publique, réseau interne `sante` partagé avec les sept services) : il sonde
chaque `/healthz` toutes les 30 s (temps de réponse mesuré par lui), relève
les journaux toutes les 10 s, enregistre la sauvegarde la plus récente
(`scripts/backup.sh`) et calcule le voyant (`sante/rpg_sante/etat.py`). Il ne
garde des `metrics` que les champs ci-dessus (liste blanche). Son API (jeton
`SANTE_API_TOKEN`, réservé au hub) : `GET /api/v1/status` (voyant),
`/api/v1/services`, `/api/v1/measures`, `/api/v1/logs`, `/api/v1/backup`,
`/api/v1/alerts` (alertes Pushover, lot 4) et `/api/v1/history` (mesures
agrégées par 5 minutes au-delà de 14 jours, lot 5). `/api/v1/logs` rend aussi
les erreurs gardées compressées de 14 à 60 jours.
Un lecteur du voyant affiche « état inconnu » si le collecteur ne répond pas
ou si `computed_at` date de plus de 90 s.

### Voyant des membres et page admin (page santé, lots 2 et 3, SA-1 à SA-12)

Seul le hub lit le collecteur (`HUB_SANTE_URL=http://rpg-sante:8000`,
`HUB_SANTE_API_TOKEN=${SANTE_API_TOKEN}`). Il expose aux membres
`GET /api/v1/health/status` (compte connecté ou jeton de service `hub:read`) :
`level` (`green`, `orange`, `red`, `unknown`), `message` `{fr, en}`, `notice`
(message manuel de l'admin `{text, ends_at}` ou `null`) et `computed_at`. Rien
d'autre : ni services, ni raisons, ni journaux. La page admin
(`/api/v1/admin/health/*`, rpg-hub `docs/health.md`) n'accepte que la session
navigateur du compte admin ; aucun outil MCP ne la relaie.

La table relit ce voyant toutes les 30 s avec son jeton de service et l'envoie
en événement WebSocket `health.status` (`payload` = `level`, `message`,
`notice`) à chaque connexion (premier événement, avant `session.ready`), puis à toutes les
parties quand il change. Hub injoignable ou réponse illisible : `unknown`,
jamais un faux vert.

## Dépôts et workflow

Chaque service est un dépôt Git indépendant sous
`/home/julieny/rpg-platform/rpg-<service>`, créé avec
`scripts/new-service.sh`. Aucun remote ni push sans instruction explicite de
Julien. Le dépôt racine porte les contrats communs et l'assemblage ; les
sources des services restent dans leurs dépôts respectifs.

La factory commune relie `AGENTS.md` et `CLAUDE.md` à
`factory/SHARED_RULES.md`, et les fichiers d'exclusion à `factory/ai-ignore`.
`.ai/project_memory` pointe sur les tâches du vault Obsidian ; cette
configuration reste hors Git. Ne pas versionner secrets, bases locales ou
environnements virtuels.

Le développeur prend un ticket `todo`, le passe immédiatement en `doing`,
réalise et vérifie ses livrables, puis fait un ajout Git ciblé et un commit
`feat(NN): …` ou `fix(NN): …`. Il ne passe en `review` qu'après ce commit.
Un besoin de Julien se note en `human_decision` ; un obstacle technique en
`blocked`. Seul l'Architecte lit ou modifie l'Objectif global et passe une
tâche en `done` après revue indépendante PASS et mise à jour de l'Objectif.

## Bibliothèque partagée rpg-kit

Décision du 2026-10-16 : la vérification d'identité n'est plus copiée dans chaque
service. Le dépôt `rpg-kit` (`../rpg-kit`, pas un service : ni
API, ni MCP, ni Docker) fournit `rpg_kit.identity`, `jwks`, `secrets` et `hub`.
Chaque service en embarque la **roue** dans `vendor/`, épinglée par sha256 et
installée par son chemin exact (procédure : `rpg-kit/README.md`, contrat :
`identity-v1.md`, « Vendoring de rpg-kit »). Lire un fichier de secret ou de jeton
passe par `rpg_kit.secrets.read_private_file` (propriétaire, dossier parent, mode
`0600`, pas de lien symbolique). Les politiques métier restent dans chaque service.

## Alignement et critères de revue

La spec rules actuelle autorise une réponse bilingue sans `lang` et ses
handlers utilisent `detail` ; ces deux comportements doivent être alignés
sur le contrat ci-dessus dans une tâche du service avant de revendiquer la
conformité. Les champs neutres, ids préfixés, attribution, chemins REST et
transports MCP servent de base aux présentes conventions.

La revue indépendante vérifie les sept rubriques du ticket 01. Pour chaque
service qui implémente ce contrat, ses tests de conformité couvriront :
stabilité des ids FR/EN et édition d'une référence rules ; défaut et valeur
invalide de `lang` ; pagination filtrée, bornes et ordre ; schémas d'erreur
404/422/500 sans fuite ; sonde et OpenAPI ; appel MCP sur HTTP et stdio avec
attribution ; logs UTC, corrélation et absence d'un secret sentinelle.

La présente tâche produit le contrat documentaire. Elle ne modifie pas les
services et ne remplace ni leurs tests ni la revue indépendante.

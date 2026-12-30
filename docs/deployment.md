# Déploiement de la plateforme rpg-platform

> Point d'entrée : [`deploiement/`](deploiement/README.md) (local → préprod → checklist → production, secrets, retour
> arrière). Cette page reste le runbook technique détaillé auquel ces parties renvoient.

Un seul compose (`compose.yaml`) assemble les 7 services et Postgres. Il construit chaque image depuis le Dockerfile du
dépôt du service (contexte = `git archive HEAD`, les fichiers non commités n'entrent jamais dans une image) et ne modifie
aucun compose ni `.env` des services.

## Architecture

| Élément | Rôle |
|---|---|
| `rpg-postgres` (pgvector/pgvector:pg16) | une base ET un rôle par service (`hub`, `table`, `codex`, `media`, `characters`, `gm_agents`), scram-sha-256, `REVOKE CONNECT FROM PUBLIC` : aucun rôle ne peut ouvrir la base d'un autre. Réseau `db` uniquement (`internal: true`), aucun port publié. |
| réseau `db` | interne, Postgres + services qui l'utilisent. Aucune route vers l'extérieur. |
| réseau `proxy` | réseau **dédié** Traefik<->services (nom `proxy-rpg`, variable `TRAEFIK_NETWORK`). Les 7 services y sont, Postgres jamais. **Pas** `net-multimedia` (voir « Réseau Traefik »). |
| volumes | `postgres_data`, `hub_data` (clés privées JWT), `rules_data` (file de traduction, sessions SSO), `media_data` (assets), `characters_data`, `codex_data`, `gm_agents_data`, `table_data` |

Routage par sous-domaine (labels Traefik, HTTP redirigé vers HTTPS) : `hub`, `rules`, `media`, `characters`, `codex`,
`gm-agents`, `table` + `.${PLATFORM_DOMAIN}` (prod : `jdr.yvenat.eu`).

Ordre de démarrage (docs/identity-v1.md : le hub émet le JWKS, les autres le vérifient) :
`rpg-postgres` (healthy) -> `rpg-hub-init` (migrations + première clé de signature si absente, idempotent) -> `rpg-hub`
(healthy) -> `rpg-rules`, `rpg-media`, `rpg-characters`, `rpg-codex-migrate` -> `rpg-codex` -> `rpg-gm-agents`, `rpg-table`.
Les services vérifient les jetons via `<SERVICE>_JWKS_URL` = JWKS du hub **en HTTPS uniquement** (par le nom public).

## Variables (`.env`, hors git)

`.env.example` est versionné (valeurs vides) ; `.env` ne l'est jamais (`.gitignore`). `scripts/platform.sh env-init`
génère des mots de passe aléatoires (mode 600, rien n'est affiché).

- `PLATFORM_DOMAIN` (défaut `jdr.yvenat.eu`), `TRAEFIK_NETWORK` (défaut `proxy-rpg`), `TRAEFIK_HTTPS_ENTRYPOINT` (défaut `websecure`),
  `TRAEFIK_HTTP_ENTRYPOINT` (défaut `web`), `TRAEFIK_CERTRESOLVER`
- `LOGIN_RATE_AVERAGE` / `LOGIN_RATE_BURST` : limitation de débit des routes de connexion du hub (défaut 10 par minute, rafale 5)
- `BACKUP_AGE_RECIPIENT` : clé publique age des sauvegardes (voir « Sauvegarde et restauration »)
- `POSTGRES_ADMIN_PASSWORD` + un `<SERVICE>_DB_PASSWORD` par service (>= 24 caractères URL-safe, vérifié par l'init)
- `MEDIA_UID`/`MEDIA_GID` : propriétaire du dossier de jeton/secret du hub pour media (`MEDIA_HUB_TOKEN_DIRECTORY`) ; `TABLE_*`, `CODEX_*`,
  `CHARACTERS_*` `_UID`/`_GID` (défaut 10001) et `<SERVICE>_HUB_SECRET_DIRECTORY` : dossier du secret hub de table, codex, characters (voir le runbook)
- `GM_AGENTS_CODEX_PLAYER_VIEW` : vide = fermé ; `projection` seulement après déploiement du codex patché (runbook, section 6)
- `CODEX_GM_AGENTS_ORIGIN` (fixé dans `compose.yaml` : `https://gm-agents.<domaine>`) : l'onglet « Assistant IA » du Studio
  relaie à gm-agents le message du créateur et sa clé IA (univers par chat, lot 7 ; aucune clé de la plateforme)
- gm-agents : `LLM_PROVIDER`, `OPENROUTER_API_KEY`, `MODEL_*`, `LLM_PRICES` (obligatoires en production)
- `RPG_IMAGE_TAG`, `POSTGRES_IMAGE` (surcharges optionnelles)
- Variables d'origine des services : `CHARACTERS_UI_ORIGIN`, `CODEX_UI_ORIGIN` et `CODEX_HUB_ORIGIN` sont **actives** (lues par
  `core/sso.py` de characters et codex pour l'URL de callback SSO et l'origine du hub ; leur défaut en dur est `jdr.yvenat.eu`,
  d'où leur présence dans `compose.yaml` pour tout autre domaine). `MEDIA_OPENAI_SPEECH_MODEL` était inerte (aucun code de
  media ne la lit) : supprimée.
- **Ne jamais coller, partager ni journaliser la sortie de `docker compose config` / `scripts/platform.sh config`** : elle
  contient en clair les mots de passe Postgres et les clés d'API de `.env` (le script l'écrit avec un avertissement).

## Démarrage local (essai complet, sans toucher à la production)

Prérequis : Docker + Compose v2, accès au groupe `docker` (le script bascule sur `sg docker` seul si besoin).

```bash
scripts/platform.sh --local -p rpgplat-test env-init     # .env aléatoire, domaine jdr.test
scripts/platform.sh --local -p rpgplat-test up           # contextes git archive, build, TLS local, démarrage, attente healthy
scripts/platform.sh --local -p rpgplat-test smoke        # contrôles
scripts/platform.sh --local -p rpgplat-test down -v      # nettoyage du projet de test (volumes inclus)
```

**Garde-fous du script** (refus immédiat, code 2, avant toute action et pour toute commande, y compris `prepare`, `build`, `run`,
`backup`, `restore`) : `--local` est **refusé** quand le projet résolu est `rpgplat` (défaut, `-p rpgplat` ou `RPG_PROJECT=rpgplat`),
car il recréerait des conteneurs de production avec `compose.local.yaml` (bundle CA de test monté sur certifi) et écrirait la CA
locale dans le `.local/` de production : toujours `-p <autre nom>`. Inversement un projet `rpgplat-test*` ou `rpgplat-scratch*` est
refusé **sans** `--local` (il réutiliserait `.env`, `compose.override.yaml` et les dossiers de secrets de production). L'usage
de production (`scripts/platform.sh up`, projet `rpgplat`, sans `--local`) n'est pas affecté.

Le mode `--local` ajoute `compose.local.yaml` : un Traefik de test limité aux conteneurs de CE projet (contrainte sur le
label compose), publié sur `127.0.0.1:${LOCAL_HTTPS_PORT:-18443}` uniquement, une CA jetable (`.local/tls`, 30 jours) et
des alias réseau pour que les services résolvent `hub.jdr.test` etc. vers ce Traefik (le JWKS reste en HTTPS, comme en
prod). `prepare` génère `.local/tls/ca-bundle.pem` (certificats système + CA locale) et `build`/`up` relèvent dans chaque image
le chemin du `cacert.pem` de certifi : le bundle est monté sur ce fichier, car rpg-kit crée ses clients httpx avec `trust_env=False`
(`SSL_CERT_FILE` y est ignoré). Les sorties HTTPS publiques (OpenRouter) restent donc possibles. Les secrets hub des services
se placent comme en prod (`.local/hub-identity/<service>/hub.secret`, propriétaire = UID du service). Un réseau `<TRAEFIK_NETWORK>` propre au projet est créé : aucun conteneur existant n'est touché. Accès manuel :
`curl --cacert .local/tls/ca.pem --resolve hub.jdr.test:18443:127.0.0.1 https://hub.jdr.test:18443/healthz`.

## Mise en route de l'identité (manuel, une fois)

L'init crée migrations et première clé de signature, mais **pas de compte** : volontairement interactif, rien en clair.

1. Créer l'administrateur : `docker exec -it <projet>-rpg-hub-1 rpg-hub bootstrap-admin` (terminal interactif requis).
2. Enregistrer les clients de service (gm-agents, table, media, codex, characters) et placer leurs secrets : procédure exacte,
   grants par service, `--global-membership --all-campaigns`, lecture du secret par `docker exec … cat` et propriétaires
   dans le « Runbook production » ci-dessous (sections 4 et 5). Le jeton de media va dans `MEDIA_HUB_TOKEN_DIRECTORY` :
   `hub.secret` (recommandé) ou `hub.token` (repli ; fichier vide créé par `prepare`, les générations media restent refusées
   tant qu'il est vide).
3. **table, codex, characters, media** : leurs secrets se montent via les dossiers déclarés dans `compose.yaml`
   (`*_HUB_SECRET_DIRECTORY`, voir le runbook, section 1) ; plus besoin de `compose.override.yaml` pour cela.
4. Rotation des clés : procédure du hub (docs/identity-v1.md) ; sauvegarder avant.

## Runbook production : clients machine, secrets de service et déploiement (RIEN n'est exécuté par ce dépôt)

Contexte : chaque service obtient et renouvelle ses jetons du hub à partir d'un **secret** de client machine (fichier 600,
propriétaire = UID du service) : `MEDIA_HUB_SECRET_FILE`, `TABLE_HUB_SECRET_FILE`, `CODEX_HUB_SECRET_FILE`,
`CHARACTERS_HUB_SECRET_FILE` ; gm-agents lit `GM_AGENTS_HUB_SECRET` (variable d'environnement de `.env`). Sans secret, le
service n'obtient aucun jeton : ses appels vers le hub (appartenance, lecture) sont refusés (401/403/503 selon le service).

### 1. Dossiers et variables (`compose.yaml`)

| Service | Dossier hôte (variable, défaut) | Propriétaire | Cible dans le conteneur | Variable du service |
|---|---|---|---|---|
| media | `MEDIA_HUB_TOKEN_DIRECTORY` (`./.local/hub-identity/media`) | `MEDIA_UID` | `/run/hub-identity/hub.secret` (à côté de `hub.token`) | `MEDIA_HUB_SECRET_FILE` |
| table | `TABLE_HUB_SECRET_DIRECTORY` (`./.local/hub-identity/table`) | `TABLE_UID` | `/run/hub-identity/hub.secret` | `TABLE_HUB_SECRET_FILE` |
| codex | `CODEX_HUB_SECRET_DIRECTORY` (`./.local/hub-identity/codex`) | `CODEX_UID` | `/run/hub-identity/hub.secret` | `CODEX_HUB_SECRET_FILE` |
| characters | `CHARACTERS_HUB_SECRET_DIRECTORY` (`./.local/hub-identity/characters`) | `CHARACTERS_UID` | `/run/hub-identity/hub.secret` | `CHARACTERS_HUB_SECRET_FILE` |
| gm-agents | (aucun) | | | `GM_AGENTS_HUB_SECRET` dans `.env` (600) |

Chaque dossier est monté en **lecture seule** (`bind.create_host_path: false` : un dossier absent fait échouer `up` au lieu d'être
créé par Docker en root). Règle : dossier **700**, fichier `hub.secret` **600**, même propriétaire = UID du
service (les services vérifient propriétaire, mode et absence de lien symbolique ; un parent trop ouvert est refusé). Les
valeurs par défaut des `*_UID`/`*_GID` sont 10001 (media : l'UID de l'opérateur, 1000 en prod). `scripts/platform.sh prepare`
(lancé par `up` et `build`) crée les dossiers **manquants** en 700, n'écrase/ne déplace/ne chmod rien d'existant, ne crée
jamais `hub.secret`, et signale (stderr) un propriétaire différent de `<SERVICE>_UID`, un mode différent de 700 et un
`hub.secret` absent. Il ne change pas le propriétaire (cela demande `sudo`, à faire à la main, voir 3).

`*_ALLOWED_HOSTS` (protection anti DNS rebinding) : présent pour rules, media, codex, gm-agents, table et characters
(`CHARACTERS_ALLOWED_HOSTS` ajouté : sans lui `POST /mcp` répond 421 pour `characters.<domaine>`). Le hub n'a pas de variable : il
déduit ses hôtes de `HUB_ORIGIN`.

### 2. Sauvegardes AVANT tout (les migrations ne se défont pas)

Le hub (migration **0003**, colonne `all_campaigns` des allocations de services) et le codex (migration **7**, identifiants
d'entités et de relations uniques par univers) migrent leur base à la mise à jour : **aucune migration n'a de retour arrière
automatique**. Le retour arrière est la **restauration d'une sauvegarde faite avant**.

```bash
cd /chemin/vers/rpg-platform                 # dossier de production
export COMPOSE_ENV_FILES=.env.production     # configuration de production, sans afficher son contenu
scripts/platform.sh backup                   # chiffrée (age), contient les dumps pg_dump -Fc de hub ET codex + volumes
ls -l backups/                               # vérifier le dossier horodaté, SHA256SUMS, MANIFEST
```

Vérifier que `hub.dump.age` et `codex.dump.age` sont présents et non vides, et que `age -d` (identité privée sur votre poste)
déchiffre bien un dump. Pour l’ensemble cohérent des données, arrêter les applications pendant une fenêtre sans partie,
en conservant Postgres démarré pour les dumps. Ne pas utiliser `down`. L’identité privée age reste sur le poste externe ;
seule sa clé publique est configurée sur le NAS. Les dumps Postgres sont cohérents par base, pas une transaction globale
entre services en cours d’écriture.

### 3. Ordre de déploiement (ne recréer QUE les services concernés)

Principe : `scripts/platform.sh up --no-deps <services>` construit les images (`git archive HEAD` de chaque dépôt) mais ne
**recrée que les conteneurs nommés** (les autres gardent leur image jusqu'à leur propre recréation). Ne jamais lancer `down`.
Les services à exécution unique se lancent par `scripts/platform.sh run --rm --no-deps <service>` (`up --wait` échoue sur un
conteneur qui se termine, même avec le code 0).

0. Contrôles préalables (lecture seule) : `git status` propre dans `rpg-platform` et dans chaque `rpg-*` ; les HEAD sont les
   commits à déployer (hub >= `baa1c6f`, codex >= `c2c3cb2` avec la migration 7, characters >= `445a14b`) ;
   `scripts/platform.sh config >/dev/null` (la sortie contient des secrets : ne pas l'afficher) ; DNS/hairpin inchangés.
1. `scripts/platform.sh prepare` : crée les dossiers de secret manquants (table, codex, characters). Corriger les propriétaires :
   ```bash
   sudo chown 10001:10001 .local/hub-identity/table .local/hub-identity/codex .local/hub-identity/characters   # = <SERVICE>_UID:GID
   stat -c '%u:%g %a %n' .local/hub-identity/*                                                                  # attendu : UID service, 700
   ```
2. **Hub d'abord** (migration 0003) :
   ```bash
   scripts/platform.sh build rpg-hub-init rpg-hub
   scripts/platform.sh run --rm --no-deps rpg-hub-init     # db-upgrade (0003) ; ne crée pas de clé si une existe
   scripts/platform.sh up --no-deps rpg-hub                # recrée le hub, attend healthy
   curl -fsS https://hub.jdr.yvenat.eu/.well-known/jwks.json | head -c 200
   ```
   Pendant la recréation du hub, les routes machine et la connexion sont brièvement indisponibles : choisir un moment calme
   (non vérifié : durée de validité du cache JWKS des services pendant cette coupure).
3. **Enregistrer / mettre à jour les clients machine** (section 4 ci-dessous), placer les secrets (section 5).
4. **Codex** (migration 7) puis les autres, un par un, en vérifiant l'état entre chaque :
   ```bash
   scripts/platform.sh build rpg-codex-migrate rpg-codex rpg-media rpg-characters rpg-table rpg-gm-agents
   scripts/platform.sh run --rm --no-deps rpg-codex-migrate      # schéma 7 ; sortie attendue : version 7
   scripts/platform.sh up --no-deps rpg-codex
   scripts/platform.sh up --no-deps rpg-media rpg-characters
   scripts/platform.sh up --no-deps rpg-table
   scripts/platform.sh up --no-deps rpg-gm-agents          # seulement après avoir renseigné LLM_* / GM_AGENTS_HUB_SECRET (section 6)
   ```
   `rpg-rules` et `rpg-postgres` ne sont pas touchés. (`scripts/platform.sh build` reconstruit les images ; `compose.override.yaml`
   de production, s'il existe, est chargé automatiquement : voir section 7.)
5. Contrôle : `scripts/platform.sh smoke` (la section 12 émet un jeton de 5 min par le hub et vérifie que chaque service
   l'accepte ; elle échoue sur un 401) ; `docker logs rpgplat-rpg-<service>-1 --since 10m` sans `service_token` en erreur.
6. **Retour arrière** : restaurer la sauvegarde de l'étape 2 (`scripts/platform.sh restore <dossier> --identity <fichier>` :
   destructif, arrête les services applicatifs du projet, remplace bases et volumes) puis relancer les images **précédentes**
   (`RPG_IMAGE_TAG` ou reconstruction depuis les commits antérieurs). Recréer seulement un conteneur avec l'ancienne image
   ne suffit pas : le schéma hub 0003 / codex 7 resterait en place.

### 4. Enregistrement des clients machine (une fois, par un opérateur)

Le hub est `HUB=rpgplat-rpg-hub-1`. Les clients **table, gm-agents et media existent déjà** en production (leurs secrets sont
dans `secrets-prod/`) : les mettre à jour **sans** `--secret-file` ni `--rotate` (grants, `--global-membership` et
`--all-campaigns` sont remplacés par la commande ; **le secret n'est pas touché**, rien à redistribuer ; un flag omis repasse à
faux : toujours rejouer la définition complète). **codex et characters sont à créer** : `--secret-file` obligatoire, écrit
en 600 dans le tmpfs du conteneur. Si une commande de mise à jour répond que le client est inconnu, c'est une création :
ajouter `--secret-file /tmp/<service>.secret`. `--rotate` n'est utilisé que pour changer volontairement un secret.

`--global-membership --all-campaigns` est **indispensable** pour les cinq clients : sans `--all-campaigns`, tout contrôle
d'appartenance portant un `campaign_ref` est refusé (403) et codex, media, characters, gm-agents et table tombent en 503. Ne
pas le remplacer par `--campaigns campaign/<slug>` (renouvellement de tous les secrets à chaque campagne). Portée complète :
`rpg-hub/docs/identity.md` (commits `299b72a`, `baa1c6f`).

```bash
HUB=rpgplat-rpg-hub-1

# table, gm-agents, media : MISE À JOUR (client existant, secret conservé)
docker exec $HUB rpg-hub register-service-client table --global-membership --all-campaigns \
  --grants '{"rpg-hub":["hub:read","hub:membership","hub:append"],"rpg-media":["media:read"],"rpg-characters":["characters:read"],"rpg-codex":["codex:read"],"rpg-rules":["rules:read"],"rpg-gm-agents":["gm-agents:run"]}'
docker exec $HUB rpg-hub register-service-client gm-agents --global-membership --all-campaigns \
  --grants '{"rpg-hub":["hub:read","hub:membership","hub:append"],"rpg-rules":["rules:read","rules:write"],"rpg-characters":["characters:read","characters:state"],"rpg-codex":["codex:read","codex:write","codex:prepare"],"rpg-media":["media:read","media:generate","media:prepare"],"rpg-table":["table:read","table:state","table:write"]}'
docker exec $HUB rpg-hub register-service-client media --global-membership --all-campaigns \
  --grants '{"rpg-hub":["hub:membership"],"rpg-codex":["codex:read"]}'

# codex, characters : CRÉATION (secret écrit dans le tmpfs du conteneur hub)
docker exec $HUB rpg-hub register-service-client codex --secret-file /tmp/codex.secret --global-membership --all-campaigns \
  --grants '{"rpg-hub":["hub:membership"],"rpg-media":["media:read","media:generate","media:prepare"]}'
docker exec $HUB rpg-hub register-service-client characters --secret-file /tmp/characters.secret --global-membership --all-campaigns \
  --grants '{"rpg-hub":["hub:membership","hub:read"],"rpg-codex":["codex:read"],"rpg-media":["media:read","media:generate"]}'
```

Grants par service (exacts) :

| Client | Audience -> scopes |
|---|---|
| table | `rpg-hub`: hub:read, hub:membership, hub:append ; `rpg-media`: media:read ; `rpg-characters`: characters:read ; `rpg-codex`: codex:read, codex:write, codex:reveal (lieux entendus ou visités, carte du monde lot 4) ; `rpg-rules`: rules:read ; `rpg-gm-agents`: gm-agents:run |
| gm-agents | `rpg-hub`: hub:read, hub:membership, hub:append (mémoire de campagne) ; `rpg-rules`: rules:read, rules:write ; `rpg-characters`: characters:read, characters:state ; `rpg-codex`: codex:read, codex:write, codex:prepare ; `rpg-media`: media:read, media:generate, media:prepare ; `rpg-table`: table:read, table:state, table:write |
| media | `rpg-hub`: hub:membership ; `rpg-codex`: codex:read (fiche « direction artistique » de l'univers, lot 1) |
| codex | `rpg-hub`: hub:membership ; `rpg-media`: media:read, media:generate (cartes du créateur d'univers), media:prepare (imports des identités de PNJ et médias du Studio) |
| characters | `rpg-hub`: hub:membership, hub:read ; `rpg-codex`: codex:read ; `rpg-media`: media:read, media:generate |

Pour characters, la liste vient du rapport de `rpg-characters` (commit `445a14b`) et `rpg-hub/docs/identity.md` est aligné dessus :
sans `rpg-codex`/`rpg-media`, characters n'obtient pas de jeton vers codex et media. Un scope demandé hors grants donne 403.
**Attention : `media:generate` donne à characters la capacité de dépenser** (génération d'images facturée) dès que le budget media est
> 0 (`MEDIA_BUDGET_EUR`) ; à 0 (défaut) aucune dépense n'est possible.

### 5. Récupérer les secrets (création) et les placer

Le secret créé est dans le **tmpfs** du conteneur hub : `docker cp` ne lit pas les tmpfs (il copierait un fichier vide ou
échouerait). Le lire par `docker exec … cat` redirigé, avec un umask 077, puis supprimer l'original :

```bash
HUB=rpgplat-rpg-hub-1
(umask 077; docker exec $HUB cat /tmp/codex.secret > .local/hub-identity/codex/hub.secret) && docker exec $HUB rm /tmp/codex.secret
(umask 077; docker exec $HUB cat /tmp/characters.secret > .local/hub-identity/characters/hub.secret) && docker exec $HUB rm /tmp/characters.secret
sudo chown 10001:10001 .local/hub-identity/codex/hub.secret .local/hub-identity/characters/hub.secret   # = CODEX_UID / CHARACTERS_UID
stat -c '%u:%g %a %n' .local/hub-identity/*/hub.secret        # attendu : UID du service, 600
```

Ne jamais afficher le contenu (`cat` sans redirection), ne pas le coller dans un terminal partagé, un journal ou un chat.
Un secret de client existant (table, media, gm-agents) n'est **pas** relu : ils gardent leurs fichiers actuels (section 7 pour
table et media ; `GM_AGENTS_HUB_SECRET` dans `.env` pour gm-agents).

### 6. Variables du MJ (gm-agents) et media

- `.env` (hors git, 600) : `LLM_PROVIDER` (`openrouter`), `OPENROUTER_API_KEY` (ou `OPENAI_API_KEY`/`GEMINI_API_KEY` selon le fournisseur),
  `MODEL_ROUTER`, `MODEL_ARBITER`, `MODEL_NARRATOR`, `MODEL_DIRECTOR`, `MODEL_ARCHITECT`, `LLM_PRICES` (tarifs EUR par million de jetons de
  **chaque** modèle utilisé : un modèle sans tarif voit ses appels refusés), plafonds `MAX_COST_EUR_PER_TURN` / `MAX_COST_EUR_PER_SESSION`
  (modèle `.env.example` : 0.10 / 1.00 EUR) et `GM_AGENTS_HUB_SECRET` (secret du client `gm-agents`, voir 7 pour sa source).
- `GM_AGENTS_CODEX_PLAYER_VIEW=projection` : **à n'activer qu'APRÈS le déploiement du codex patché** (>= `289f46b`, argument
  `view="player"` ; `git -C rpg-codex merge-base --is-ancestor 289f46b HEAD`). Avant cela, le codex déployé refuserait l'argument
  inconnu et la narration des tours joueurs perdrait son lore. Activation : ajouter la variable à `.env`, puis
  `scripts/platform.sh up --no-deps rpg-gm-agents` (gm-agents seul). Retour arrière : vider la variable et recréer gm-agents
  (retour au refus fermé `player_view_unavailable`). Seule la valeur exacte `projection` active. Détail :
  `rpg-gm-agents/docs/player-view-codex.md`.
- **media** : les images gratuites viennent du PC GTX 1080 (`MEDIA_LOCAL_GPU_URL`, ci-dessous) et, pour les portraits, de
  l'offre gratuite de Cloudflare (`CLOUDFLARE_ACCOUNT_ID` et `CLOUDFLARE_API_TOKEN`, [secrets](deploiement/04-secrets.md#media)).
  Sans l'un ni l'autre, les générations d'images échouent (le modèle gratuit d'OpenRouter est indisponible) ; le reste de
  media (assets, `/healthz`) fonctionne. Budget par défaut : 0 EUR (aucune dépense).
- **media, GPU local** (identité des PNJ) : `MEDIA_LOCAL_GPU_URL=http://<IP Tailscale du PC>:8090` active les fournisseurs
  gratuits `local-speech` et `local-image` (PC GTX 1080, `rpg-media/docs/local-gpu.md`). Vérifier d'abord depuis le conteneur :
  `docker compose exec rpg-media python -c "import urllib.request;print(urllib.request.urlopen('<url>/health').read())"`
  (l'IP Tailscale évite de dépendre de MagicDNS dans le conteneur). PC éteint : repli automatique, rien à changer.
- **media, musique générée** (CDC Musique générée en local, lot 1) : la même URL active `local-music` (ACE-Step 1.5,
  `rpg-media/docs/music.md`). Sur le PC, **reconstruire** le serveur (`docker\gpu-worker\start-gpu-worker.ps1`) : l'image
  gagne un environnement Python à part (~5 Go) et les poids (~10 Go) se téléchargent au premier morceau. Côté plateforme,
  `MEDIA_GAME_ACTIVITY_URL` (posée par `compose.yaml`) et `RPG_SANTE_TOKEN` (déjà présent) permettent à media de lire les
  parties en cours du hub ; sans eux, les morceaux attendent en file (aucune autre génération n'est retardée). Rien à
  ajouter au `.env` ; `MEDIA_MUSIC_GAME_IDLE_MINUTES` (60) et `MEDIA_LOCAL_GPU_MUSIC_TIMEOUT` (1800) sont facultatives.
- **media, saisie vocale** (CDC Saisie vocale, lot 1) : la même URL active la transcription Whisper
  (`rpg-media/docs/transcription.md`). Sur le PC, **reconstruire** le serveur (`docker\gpu-worker\start-gpu-worker.ps1`).
  Whisper `large-v3-turbo` (~1,6 Go) se télécharge et se charge au démarrage du serveur. Rien à ajouter au `.env`.

### 7. Bascule de `compose.override.yaml` de production (media, table) : sans conflit, sans coupure imprévue

L'override actuel (hors git) monte `/home/julieny/secrets-prod/table-hub.secret` sur `/run/secrets/table-hub.secret` et
`.../media-hub.secret` sur `/run/secrets/media-hub.secret`, et fixe `TABLE_HUB_SECRET_FILE` / `MEDIA_HUB_SECRET_FILE` à ces
chemins. Le nouveau `compose.yaml` monte le **dossier** sur `/run/hub-identity` (cible différente) : les deux montages
coexistent, **aucun conflit de point de montage**, et l'override, plus tard dans la liste des fichiers, **l'emporte** sur
la variable : tant qu'il est présent, table et media lisent exactement les mêmes fichiers qu'aujourd'hui.

**Étape A (par défaut, aucun changement de comportement)** : déployer le nouveau `compose.yaml` en laissant l'override. Rien
d'autre à faire pour table et media (le dossier `.local/hub-identity/table` est seulement créé et monté, non lu). `config` après
déploiement : `TABLE_HUB_SECRET_FILE` et `MEDIA_HUB_SECRET_FILE` valent toujours `/run/secrets/...`.

**Étape B (facultative : supprimer l'override)**, à faire plus tard, un service à la fois, après l'étape A validée. Les fichiers de
`secrets-prod/` ne sont ni modifiés ni supprimés (ils servent de retour arrière). `install` copie : la source reste intacte.

```bash
cd /chemin/vers/rpg-platform
# 1. copier les secrets au bon endroit, bon propriétaire, bon mode
sudo install -m 600 -o 10001 -g 10001 /home/julieny/secrets-prod/table-hub.secret .local/hub-identity/table/hub.secret   # table : TABLE_UID:TABLE_GID
install -m 600 /home/julieny/secrets-prod/media-hub.secret ./.local/hub-identity/media/hub.secret                          # media : MEDIA_UID (1000 = vous)
stat -c '%u:%g %a %n' .local/hub-identity/table .local/hub-identity/table/hub.secret .local/hub-identity/media/hub.secret
cmp <(sudo cat /home/julieny/secrets-prod/table-hub.secret) <(sudo cat .local/hub-identity/table/hub.secret) && echo identique-table
# 2. mettre l'override de côté (hors du dépôt suivi ; .local/ est ignoré par git), jamais le supprimer
mv compose.override.yaml .local/compose.override.yaml.bak
# 3. valider sans rien afficher, puis recréer UNIQUEMENT table et media
scripts/platform.sh config >/dev/null && echo config-ok
scripts/platform.sh up --no-deps rpg-table rpg-media
# 4. vérifier : variable et jeton
docker exec rpgplat-rpg-table-1 printenv TABLE_HUB_SECRET_FILE        # /run/hub-identity/hub.secret
docker exec rpgplat-rpg-media-1 printenv MEDIA_HUB_SECRET_FILE        # /run/hub-identity/hub.secret
scripts/platform.sh smoke
```

Si `MEDIA_HUB_TOKEN_DIRECTORY` est surchargé dans `.env`, utiliser ce dossier à la place de `./.local/hub-identity/media`.
**Retour arrière de l'étape B** : `mv .local/compose.override.yaml.bak compose.override.yaml` puis
`scripts/platform.sh up --no-deps rpg-table rpg-media`. Garder l'override indéfiniment est aussi valide : les deux
configurations sont supportées. Les secrets de `secrets-prod/` ne doivent pas être supprimés tant que l'override sert de
retour arrière.

`GM_AGENTS_HUB_SECRET` reste une variable de `.env` (aucun fichier monté) : `secrets-prod/gm-agents-hub.secret` n'est utilisé que
si vous l'y copiez ; ne rien changer sauf rotation voulue.

### 8. Contrôles de fin

`scripts/platform.sh smoke` sans `--local` : tous les contrôles passent ; un 401 en section 12 signifie qu'un service rejette un
jeton valide du hub (secret absent ou illisible, JWKS injoignable : hairpin DNS, voir « Ce qu'il reste pour le NAS ») : lire les
logs du service. Ne rien marquer terminé avant la revue indépendante.

## DNS à créer (prod)

Enregistrements A/CNAME vers l'adresse publique du NAS (ou un wildcard `*.jdr.yvenat.eu`) :
`hub.jdr.yvenat.eu`, `rules.jdr.yvenat.eu`, `media.jdr.yvenat.eu`, `characters.jdr.yvenat.eu`, `codex.jdr.yvenat.eu`,
`gm-agents.jdr.yvenat.eu`, `table.jdr.yvenat.eu`. Rien n'a été créé ni modifié (essai local seulement).

## Sauvegarde et restauration (chiffrées)

`hub_data` contient les clés privées de signature JWT et la clé de chiffrement des secrets du hub : **aucune sauvegarde n'est
jamais écrite en clair**. Les scripts chiffrent à la volée avec [age](https://age-encryption.org) (chiffrement à clé publique) :
`pg_dump` / `tar` -> `age` -> fichier `.age`, sans fichier intermédiaire en clair. `backup` **refuse** de s'exécuter sans
destinataire valide.

Choix : **age** (et non gpg). Prérequis : binaire `age` sur le NAS (`apt install age`, ou
`go install filippo.io/age/cmd/age@latest` ; sur Go < 1.23 utiliser `@v1.1.1`, installé dans `~/go/bin`, détecté par les scripts,
ou variable `AGE_BIN`). Sur la machine de test, age v1.1.1 a été installé ainsi, sans sudo. Si age est indisponible, le repli
est gpg (`gpg --encrypt --recipient`, clé publique importée sur le NAS) : non implémenté dans les scripts.

Mise en place (une fois) :

```bash
age-keygen -o ~/rpg-backup-identity.txt     # sur VOTRE poste, PAS sur le NAS ; affiche la clé publique age1...
# NAS : ne mettre que la clé PUBLIQUE dans .env  ->  BACKUP_AGE_RECIPIENT=age1...
#   (ou BACKUP_AGE_RECIPIENTS_FILE=/chemin/recipients.txt, une clé publique par ligne : ajouter une 2e clé de secours)
```

L'identité privée ne doit jamais être dans le dépôt, dans `backups/` ni sur le NAS en dehors de l'instant de restauration ;
en garder une copie hors site (gestionnaire de mots de passe) : **sans elle, les sauvegardes sont irrécupérables**.

```bash
scripts/platform.sh backup [dossier]                                   # défaut : backups/<projet>-<horodatage> (ignoré par git)
scripts/platform.sh restore <dossier> [--yes] --identity <fichier>     # DESTRUCTIF ; ou RESTORE_AGE_IDENTITY=<fichier>
scripts/platform.sh up && scripts/platform.sh smoke      # après le restore : attendre les healthchecks (~20 s) avant le smoke
```

- Contenu : un `<base>.dump.age` (`pg_dump -Fc`, propriétaires et droits conservés) par base, un `<volume>.tar.age` par volume
  de données (hub, media, characters, codex, gm-agents, table), `SHA256SUMS` (des fichiers chiffrés), `MANIFEST`.
  `postgres_data` n'est pas copié : les dumps font foi. Dossier en 700, fichiers en 600. Une sauvegarde échouée est supprimée.
- Volumes : table = PostgreSQL **et** volume `table_data` (SQLite persistant, migrations, événements, reçus, cf.
  `rpg-table/docs/docker.md`) ; media, characters et gm-agents = SQLite sur volume (leur base Postgres est provisionnée mais
  pas encore utilisée) ; hub et codex = Postgres + volume (clés / données). `backup.sh` fige (`docker pause`) les services
  qui ont un volume monté le temps de l'archive de ce volume : copie cohérente des SQLite (media, characters, gm-agents,
  table) sans arrêt ; les dumps Postgres sont cohérents à chaud.
- Restauration : vérifie la liste blanche des noms de fichiers (regex + noms connus ; aucun nom n'est interprété par un shell,
  les noms de base sont passés en arguments positionnels) et les sommes de contrôle, déchiffre **tout** vers un espace
  temporaire en mode 700 (`RPG_RESTORE_TMPDIR`, défaut `$XDG_RUNTIME_DIR` sinon `/tmp`) supprimé en sortie quoi qu'il arrive,
  refuse toute archive contenant un chemin absolu, un `..`, un lien (symbolique ou dur), un fichier spécial, un propriétaire
  autre que les UID/GID configurés du service (`<SERVICE>_UID`/`<SERVICE>_GID`, défaut10001) ou un bit setuid/setgid/sticky, et **seulement ensuite**
  arrête les services applicatifs du projet (jamais d'autres projets), remplace bases et volumes, puis laisse tout arrêté.
  L'extraction a lieu dans un conteneur sans réseau, racine en lecture seule, `cap-drop ALL` + `CHOWN/FOWNER/DAC_OVERRIDE`.
  Écart assumé : pas de `--no-same-owner`, car les propriétaires numériques (UID 10001 des services) doivent être conservés
  pour que les services puissent réécrire dans leur volume.
- Configuration effective : environnement du processus prioritaire, puis fichiers `COMPOSE_ENV_FILES` dans l’ordre
  (dernier gagnant), sinon `.env`. Lecture littérale sans exécution ni interpolation ; utiliser des valeurs publiques
  littérales pour domaine, réseau, destinataire et UID/GID. Les mêmes fichiers doivent décrire les propriétaires au restore.
- Limite de portée : les archives de données n’incluent ni `.env.production`, ni `compose.override.yaml`, ni les secrets
  montés hors volumes. Les sauvegarder séparément, chiffrés et hors NAS, avec le manifeste Git/images pour reconstruire
  une machine perdue. Le replay isolé prouve le remplacement des données avec configuration et secrets déjà présents,
  pas une reconstruction complète du NAS.
- Éprouvée en local : marqueur écrit en base et dans un volume (propriétaire 10001), sauvegarde chiffrée, suppression des
  marqueurs, restauration, marqueurs et propriétaire retrouvés, smoke de nouveau complet.

### Planification (exemple, non installé)

Timer systemd **utilisateur** (`loginctl enable-linger <user>` pour qu'il tourne sans session ouverte) :

```ini
# ~/.config/systemd/user/rpg-backup.service
[Unit]
Description=Sauvegarde chiffrée rpg-platform
[Service]
Type=oneshot
WorkingDirectory=/chemin/vers/rpg-platform
ExecStart=/chemin/vers/rpg-platform/scripts/platform.sh backup
# rétention : 14 jours
ExecStartPost=/usr/bin/find /chemin/vers/rpg-platform/backups -mindepth 1 -maxdepth 1 -type d -mtime +14 -exec rm -rf {} +

# ~/.config/systemd/user/rpg-backup.timer
[Unit]
Description=Sauvegarde quotidienne rpg-platform
[Timer]
OnCalendar=*-*-* 03:30:00
Persistent=true
RandomizedDelaySec=10m
[Install]
WantedBy=timers.target
```

Activation : `systemctl --user daemon-reload && systemctl --user enable --now rpg-backup.timer`. Équivalent cron :
`30 3 * * * cd /chemin/vers/rpg-platform && scripts/platform.sh backup`. Copie hors site des `.age` (rclone, restic...) : à prévoir,
non fait ici. Test de restauration régulier en préprod : `preprod restore-test`
([deploiement/09](deploiement/09-sauvegardes-restauration.md#test-de-restauration-régulier)).

## Contrôles automatiques (`smoke`)

Santé de chaque conteneur et `/healthz` via Traefik par sous-domaine, JWKS du hub (RS256, aucune partie privée), refus
401 sans jeton et avec faux jeton sur les routes protégées, utilisateurs non root, Postgres sans port publié / réseau
interne / injoignable depuis `rules` (réseau proxy), isolation des rôles (accès croisés refusés), pgvector présent,
aucun service sur `net-multimedia` (réseaux = proxy dédié + `db` uniquement), en-têtes de sécurité (HSTS, nosniff,
X-Frame-Options DENY, Referrer-Policy) sur chaque service (jusqu'à 5 essais à 3 s d'écart, route Traefik encore instable après un
redémarrage ; l'échec cite la ligne de statut de la dernière réponse), et (local) récupération du JWKS du hub en HTTPS depuis chaque
service + 429 sur rafale de `POST /api/v1/auth/login` (consomme le quota de la minute : local uniquement). `rules` est public par conception (pas de contrôle 401).
Section 12 (**`--local` uniquement** ; en production : « ignorée en production », aucun jeton forgé) : le hub de la pile signe un jeton de service de 5 minutes (lecture de la clé, rien d'écrit) et le
smoke l'envoie à media, characters, codex, gm-agents et table : un **401** (jeton valide rejeté : TLS/JWKS cassé côté rpg-kit) est un
ÉCHEC ; 200/403/404/503 prouvent que la vérification est passée. La section 8 (JWKS via urllib) ne prouve pas cela. Ce jeton est un **jeton forgé de test, hors circuit d'autorisation**
(sujet `service/rules`, aucun client machine ni grants) passé en argument de `curl` donc visible dans `ps` pendant 5 minutes : c'est
la raison de la limitation à `--local` (pile jetable).

## Réseau Traefik (dédié) et en-têtes de sécurité

Les 7 services ne sont **pas** attachés à `net-multimedia` (partagé avec d'autres services : tout conteneur de ce réseau
pourrait appeler directement les services, hors Traefik). Ils rejoignent un réseau dédié `proxy-rpg` (`TRAEFIK_NETWORK`), que
le compose déclare `external` : à créer une fois, puis à rattacher au Traefik existant (qui reste sur `net-multimedia` pour
ses autres services). Option recommandée :

```bash
docker network create proxy-rpg
```

puis dans le compose du Traefik du NAS (le rattachement survit à la recréation du conteneur) :

```yaml
services:
  traefik:
    networks: [net-multimedia, proxy-rpg]
networks:
  proxy-rpg:
    external: true
```

Alternative ponctuelle (perdue si Traefik est recréé) : `docker network connect proxy-rpg traefik`. Alternative isolante :
un second Traefik réservé à rpg, uniquement sur `proxy-rpg`. Le provider docker de Traefik doit voir ces conteneurs (le label
`traefik.docker.network` désigne `proxy-rpg`). Le mode `--local` n'est pas concerné : il crée son propre réseau
`<TRAEFIK_NETWORK>` et son Traefik de test.

Middleware de chaque routeur HTTPS (défini par service en labels, pas de dépendance croisée) : HSTS 1 an avec sous-domaines
(sans `preload`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`.
Le hub a en plus un routeur prioritaire pour les routes de connexion humaines (`/api/v1/auth/login|register|reset-requests|reset`,
`/oauth/authorize/confirm`) avec limitation de débit par IP source (`LOGIN_RATE_AVERAGE`/min, rafale `LOGIN_RATE_BURST`). Les
routes machine (`service-token`, `/oauth/token`) ne sont pas limitées côté Traefik : **le NAS doit vérifier que le hub limite
lui-même les échecs de `client_secret` sur `/oauth/token`** (sinon, force brute possible). Si un autre proxy précède Traefik, l'IP source vue est
celle de ce proxy : configurer `forwardedHeaders.trustedIPs` sur l'entrypoint ou le critère de limitation.

## Écarts et choix à connaître

- Aujourd'hui `media`, `characters` et `gm-agents` fonctionnent encore sur SQLite (leur base Postgres est provisionnée
  et leur URL fournie, prête à la migration) ; `rules` n'a pas de base (contenu fichier). Seuls hub, table et codex
  utilisent Postgres effectivement.
- Image Postgres : `pgvector/pgvector:pg16` (codex exige l'extension `vector`, absente de l'image `postgres` officielle).
- Les services sont durcis (read_only, cap_drop ALL, no-new-privileges, UID 10001). Exceptions : media tourne avec
  `MEDIA_UID` (doit posséder le dossier de jeton) ; Postgres sous l'UID 999 de l'image.
- **`platform.sh run` est un passthrough compose** : `run -v /:/h <service> ...` donnerait un accès root à l'hôte. Pas d'élévation de
  privilège (l'opérateur est déjà dans le groupe `docker`, équivalent root), mais à savoir : ne jamais relayer `run` à un tiers ni
  l'exposer (CI, webhook), et toujours l'utiliser avec `--rm --no-deps` (sans `--no-deps`, `run` démarre les dépendances).
- **Limite connue : `GM_AGENTS_HUB_SECRET` est une variable d'environnement** du conteneur gm-agents, donc lisible par quiconque
  peut faire `docker inspect` (groupe `docker`/root). gm-agents ne supporte pas encore de secret par fichier
  (`HUB_SECRET_FILE` absent de `rpg-gm-agents` ; table, media, codex et characters, eux, lisent `*_HUB_SECRET_FILE`). Migration
  possible le jour où gm-agents l'implémente : monter le fichier en lecture seule (comme table) et retirer la variable de `.env`.
  Rien n'est implémenté ici.
- Le Traefik de `compose.local.yaml` monte `docker.sock` en lecture seule et garde ses capabilities (essai local
  seulement ; il n'existe pas en production).

## Ce qu'il reste pour le NAS

1. Confirmer le nom du `certresolver` Traefik réel et les entrypoints (`TRAEFIK_CERTRESOLVER`, `TRAEFIK_HTTPS_ENTRYPOINT`,
   `TRAEFIK_HTTP_ENTRYPOINT`) ; vérifier
   que les labels du Traefik existant (provider docker, réseau) correspondent.
2. **Résolution des noms publics depuis les conteneurs** (hairpin) : les services appellent
   `https://hub.jdr.yvenat.eu` pour le JWKS ; vérifier que le NAS résout et joint son propre nom public (DNS split
   ou entrée hosts/alias réseau), sinon les services démarrent mais refusent tous les jetons.
3. Créer le réseau dédié `proxy-rpg` et y rattacher Traefik (section « Réseau Traefik »).
4. Créer `.env` de production (`env-init` sans `--local`, puis renseigner clés LLM et `MODEL_*`), `MEDIA_UID`.
5. DNS (section ci-dessus), pare-feu/redirections 80/443 déjà gérés par Traefik.
6. Bootstrap admin et clients de service ; générer la clé age, planifier la sauvegarde ; renseigner `TABLE_HUB_SECRET_FILE` ; décider de la migration SQLite -> Postgres.
7. Revue sécurité avant exposition publique.

# 4. Secrets

**Jamais de valeur ici, ni dans le Vault, ni dans une issue ou un chat** : seulement le nom, l'emplacement et le
fournisseur. `python3 scripts/check-deploiement-doc.py` vérifie que chaque secret lu par `compose.yaml`, `.env.example` et
`scripts/*.sh` figure sur cette page, et qu'aucune valeur n'est écrite dans `docs/`.

Emplacements :

- **`.env`** : fichier du dossier de l'environnement, hors git, mode 600 (production : `.env.production` désigné par
  `COMPOSE_ENV_FILES`). Modèle versionné sans valeur : `.env.example`. `scripts/platform.sh env-init` génère les mots de
  passe Postgres sans les afficher.
- **Dossier de secret hub** : dossier hôte en 700 contenant `hub.secret` en 600, propriétaire = UID du service, monté en
  lecture seule sur `/run/hub-identity` (voir [`../deployment.md`](../deployment.md), runbook sections 1, 4 et 5).
- **Volume** : donnée générée par le service dans son volume, couverte par les sauvegardes chiffrées.
- **Poste de Julien** : jamais sur le NAS.

## Plateforme et Postgres

| Secret | Emplacement | Fournisseur / origine | Utilisé par |
|---|---|---|---|
| `POSTGRES_ADMIN_PASSWORD` | `.env` | généré par `env-init` | `rpg-postgres` (rôle `rpg_admin`) |
| `POSTGRES_PASSWORD` | variable interne du conteneur `rpg-postgres`, alimentée par `POSTGRES_ADMIN_PASSWORD` | — | image Postgres, `scripts/backup.sh`, `scripts/restore.sh` |
| `HUB_DB_PASSWORD` | `.env` | généré par `env-init` | rôle et base `hub` |
| `TABLE_DB_PASSWORD` | `.env` | généré par `env-init` | rôle et base `table` |
| `CODEX_DB_PASSWORD` | `.env` | généré par `env-init` | rôle et base `codex` |
| `MEDIA_DB_PASSWORD` | `.env` | généré par `env-init` | rôle et base `media` (provisionnée, inutilisée) |
| `CHARACTERS_DB_PASSWORD` | `.env` | généré par `env-init` | rôle et base `characters` (provisionnée, inutilisée) |
| `GM_AGENTS_DB_PASSWORD` | `.env` | généré par `env-init` | rôle et base `gm_agents` (provisionnée, inutilisée) |
| `BACKUP_AGE_RECIPIENT` | `.env` | clé **publique** age (non secrète, mais elle désigne qui peut lire les sauvegardes) | `scripts/backup.sh` |
| `BACKUP_AGE_RECIPIENTS_FILE` | `.env` : chemin d'un fichier de clés publiques age, une par ligne | Julien | `scripts/backup.sh` |
| `SANTE_PROBE_TOKEN` | `.env` (devient `RPG_SANTE_TOKEN` dans les sept services et `rpg-sante`) | généré par `env-init` ; à ajouter à la main dans un `.env` plus ancien : `python3 -c 'import secrets; print(secrets.token_hex(24))'` | `rpg-sante` : mesures détaillées et journaux de `GET /healthz` ; vide = le collecteur ne voit que la sonde publique |
| `SANTE_API_TOKEN` | `.env` (devient `HUB_SANTE_API_TOKEN` dans `rpg-hub`) | généré par `env-init` (même commande à la main sinon) | API du collecteur `rpg-sante`, réservée au hub (page admin, voyant) ; vide = API fermée et voyant « état inconnu » (`preprod verify` échoue alors, [05](05-mise-en-preprod.md) étape 13) |
| `PUSHOVER_APP_TOKEN` | `.env.production` seulement (vide en local et en préprod) | Julien : jeton d'une application créée sur son compte Pushover (pushover.net, « Create an Application/API Token ») | `rpg-sante` : alertes de la page santé (lot 4, SA-13 à SA-18) ; vide = alertes notées dans l'historique, rien n'est envoyé |
| `PUSHOVER_USER_KEY` | `.env.production` seulement | Julien : « Your User Key » de son compte Pushover | `rpg-sante` : destinataire des alertes |
| `RESTORE_AGE_IDENTITY` | variable d'environnement au moment de la restauration : chemin de l'identité **privée** age (ou `--identity`) | poste de Julien, copie hors site | `scripts/restore.sh` |

Les mots de passe Postgres sont aussi intégrés aux URL de connexion `HUB_DATABASE_URL`, `CODEX_DATABASE_URL`,
`TABLE_DATABASE_URL` construites par `compose.yaml` : ne jamais afficher l'environnement d'un conteneur.

## hub

| Secret | Emplacement | Fournisseur / origine |
|---|---|---|
| `HUB_DB_PASSWORD` | `.env` (voir ci-dessus) | `env-init` |
| Clés privées de signature JWT et clé de chiffrement des secrets de clients | volume `hub_data` (`/var/hub/identity-private/`) | créées par `rpg-hub-init`, rotation `rpg-hub identity-rotate` |
| Secrets des clients machine (table, media, codex, characters, gm-agents) | créés par `rpg-hub register-service-client --secret-file`, puis placés chez chaque service (ci-dessous) | hub |

## table, codex, characters, media : secret de client machine

| Secret | Emplacement | Fournisseur |
|---|---|---|
| `TABLE_HUB_SECRET_FILE` | `/run/hub-identity/hub.secret` ← dossier hôte `TABLE_HUB_SECRET_DIRECTORY` (défaut `./.local/hub-identity/table`) | hub, client `table` |
| `TABLE_HUB_SECRET_DIRECTORY` | `.env` (chemin du dossier, pas de valeur secrète) | — |
| `CODEX_HUB_SECRET_FILE` | `/run/hub-identity/hub.secret` ← `CODEX_HUB_SECRET_DIRECTORY` (défaut `./.local/hub-identity/codex`) | hub, client `codex` |
| `CODEX_HUB_SECRET_DIRECTORY` | `.env` (chemin) | — |
| `CHARACTERS_HUB_SECRET_FILE` | `/run/hub-identity/hub.secret` ← `CHARACTERS_HUB_SECRET_DIRECTORY` (défaut `./.local/hub-identity/characters`) | hub, client `characters` |
| `CHARACTERS_HUB_SECRET_DIRECTORY` | `.env` (chemin) | — |
| `MEDIA_HUB_SECRET_FILE` | `/run/hub-identity/hub.secret` ← `MEDIA_HUB_TOKEN_DIRECTORY` (défaut `./.local/hub-identity/media`) | hub, client `media` |
| `MEDIA_HUB_TOKEN_FILE` | `/run/hub-identity/hub.token` (repli : jeton fixe, fichier vide créé par `prepare`) | hub |
| `MEDIA_HUB_TOKEN_DIRECTORY` | `.env` (chemin du dossier de media, propriétaire `MEDIA_UID`) | — |

En production actuelle, table et media lisent encore leurs secrets montés par `compose.override.yaml` (hors git) depuis
`secrets-prod/` : voir [`../deployment.md`](../deployment.md), section 7.

Secrets lus par les services mais **non branchés** par `compose.yaml` (repli ou usage hors compose, à documenter ici s'ils
le deviennent) : `CODEX_HUB_MEMBERSHIP_TOKEN_FILE`, `CHARACTERS_HUB_TOKEN_FILE`, `CHARACTERS_CODEX_TOKEN_FILE`,
`CHARACTERS_MEDIA_TOKEN_FILE`, `FREESOUND_API_KEY` (media),
`RPG_TOKEN_FILE` (MCP en stdio de chaque service, usage local).

## gm-agents (MJ IA)

| Secret | Emplacement | Fournisseur |
|---|---|---|
| `GM_AGENTS_HUB_SECRET` | `.env` (variable d'environnement : lisible par `docker inspect`, limite connue) | hub, client `gm-agents` |
| `OPENROUTER_API_KEY` | `.env` | OpenRouter (compte de Julien) ; utilisée quand `LLM_PROVIDER=openrouter` ; aussi par media |
| `OPENAI_API_KEY` | `.env` | OpenAI ; quand `LLM_PROVIDER=openai` ; aussi par media |
| `GEMINI_API_KEY` | `.env` | Google ; quand `LLM_PROVIDER=gemini` |
| `ANTHROPIC_API_KEY` | **jamais dans un `.env`** : Paperclip `jdr-deploiement/claude-api-preprod`, transmise à chaque recette de préprod sur l'entrée standard ([agents](agents/acces.md#clé-claude-api)) | Claude API (crédit de Julien, 100 $ par mois, réservé aux tests et à la préprod) ; quand `LLM_PROVIDER=anthropic` |
| `LLM_ALERT_PAPERCLIP_KEY` | `.env` de la **préprod seulement**, avec `LLM_ALERT_PAPERCLIP_URL` et `LLM_ALERT_PAPERCLIP_ISSUE` (facultatives, les trois ensemble) | Paperclip : clé d'API qui pose les alertes de budget Claude API sur la tâche indiquée |

La clé Claude API est présente **uniquement en préprod**, jamais en production (CA-1, CA-2). C'est une clé dédiée à
JDR 4.0, créée par Julien dans sa console Claude et révocable seule (CA-17) ; elle est rangée dans Paperclip
(`jdr-deploiement/claude-api-preprod`, [agents](agents/acces.md#clé-claude-api)), jamais dans un dépôt, le Vault ou un `.env`.
**La production refuse de démarrer si elle la trouve** (CA-16, DOC-17), à deux niveaux, valeur jamais affichée :
- `scripts/platform.sh up` / `run` hors projet `rpgplat-preprod*` (et sans `--local`) : code 2 si `ANTHROPIC_API_KEY`
  est non vide dans le shell ou le fichier d'environnement (`.env`, ou `COMPOSE_ENV_FILES=.env.production`) ;
- gm-agents lui-même : avec `GM_AGENTS_ENV=production`, `ANTHROPIC_API_KEY` présente fait échouer le démarrage
  (`claude_test_key_in_production`, code 2) sauf si `GM_AGENTS_DEPLOYMENT=preprod`. `compose.yaml` pose
  `GM_AGENTS_DEPLOYMENT` d'après `RPG_IMAGE_TAG`, et `platform.sh` réserve `RPG_IMAGE_TAG=preprod` au projet de préprod :
  ne jamais définir `GM_AGENTS_DEPLOYMENT` à la main.

`compose.yaml` ne transmet pas `ANTHROPIC_API_KEY` à gm-agents : une clé posée dans le `.env` de la production est
arrêtée par `platform.sh` ; gm-agents arrête celle qui l'atteindrait autrement (`run -e`, `compose.override.yaml`).
Avec `--local`, `GM_AGENTS_DEPLOYMENT=local` : gm-agents refuse aussi la clé.
Seule la recette Claude API la donne à gm-agents, en préprod et le temps de la recette :
`scripts/platform.sh -p rpgplat-preprod recette-claude <modèle> <plafond>` la lit sur l'entrée standard, recrée
gm-agents avec `deploy/preprod/recette-claude.yaml`, puis le recrée sans elle ([`../recette-claude-api.md`](../recette-claude-api.md)).
Le banc de manipulation du MJ IA (`… banc-manipulation <modèle> <plafond>`, [`../banc-manipulation.md`](../banc-manipulation.md))
la reçoit et la retire de la même façon.

Pour vérifier le garde-fou sans toucher à la production : `python3 -m pytest -q tests/test_preprod.py -k claude` dans
rpg-platform, et `tests/test_production_guard.py` dans rpg-gm-agents. Coût du mois et reste du budget : `rpg-gm-agents costs` dans le conteneur (table `llm_cost`, créée
au démarrage du service). Plafonds (lot 3) : `LLM_RUN_BUDGET` par lancement (défaut 2 $, 10 $ si un rôle utilise
Sonnet), `LLM_DAILY_BUDGET` par jour (20 $), `LLM_MONTHLY_BUDGET` par mois (100 $) ; au-delà, ou si l'API tombe, le
faux fournisseur réactif répond et la bascule apparaît dans `rpg-gm-agents costs`. Alertes à 50 % et 80 % du mois :
carte Paperclip si les trois variables `LLM_ALERT_PAPERCLIP_*` sont posées, sinon « à remettre » dans
`rpg-gm-agents costs`. Tables `llm_fallback` et `llm_budget_alert`, créées au démarrage (aucune migration).
Réglages : [`rpg-gm-agents/docs/claude-api.md`](https://github.com/julienyvenat/rpg-gm-agents/blob/main/docs/claude-api.md).
« Claude comme MJ » n'utilise aucune clé : chaque membre connecte son abonnement par OAuth ([`../claude-mj.md`](../claude-mj.md)).

## Fournisseurs d'IA des membres (clé maître)

En production, la plateforme ne fournit aucune IA : chaque membre enregistre ses clés Claude API ou OpenRouter dans
« Mes fournisseurs d'IA » du hub ([`rpg-hub/docs/ai-providers.md`](https://github.com/julienyvenat/rpg-hub/blob/main/docs/ai-providers.md)).
Le hub les chiffre avec une **clé maître Fernet** hors base ; media et gm-agents reçoivent le texte chiffré et le
déchiffrent au moment de l'appel avec **la même clé maître**. Aucune route ne renvoie une clé en clair.

| Secret | Emplacement | Fournisseur |
|---|---|---|
| `HUB_PROVIDER_KEY_FILE` | `/run/provider-key/master.key` ← dossier hôte `HUB_PROVIDER_KEY_DIRECTORY` (défaut `./.local/provider-key/hub`), 700, fichier 600, propriétaire `HUB_UID` | Julien, une fois par environnement (ci-dessous) |
| `HUB_PROVIDER_KEY_DIRECTORY` | `.env` (chemin du dossier, pas de valeur secrète) | — |
| `MEDIA_CREDENTIAL_KEY_FILE` | `/run/provider-key/master.key` ← `MEDIA_PROVIDER_KEY_DIRECTORY` (défaut `./.local/provider-key/media`), même contenu que celui du hub, propriétaire `MEDIA_UID` | copie de la clé maître du hub |
| `MEDIA_PROVIDER_KEY_DIRECTORY` | `.env` (chemin) | — |
| `GM_AGENTS_PROVIDER_KEY_FILE` | `/run/provider-key/master.key` ← `GM_AGENTS_PROVIDER_KEY_DIRECTORY` (défaut `./.local/provider-key/gm-agents`), même contenu que celui du hub, propriétaire `GM_AGENTS_UID` | copie de la clé maître du hub |
| `GM_AGENTS_PROVIDER_KEY_DIRECTORY` | `.env` (chemin) | — |

Création (une fois, dans le dossier de l'environnement ; `scripts/platform.sh prepare` crée les trois dossiers vides en 700) :

```
python3 -c 'from cryptography.fernet import Fernet; import os, sys; os.umask(0o077); open(sys.argv[1], "xb").write(Fernet.generate_key())' .local/provider-key/hub/master.key
cp --preserve=mode .local/provider-key/hub/master.key .local/provider-key/media/master.key
cp --preserve=mode .local/provider-key/hub/master.key .local/provider-key/gm-agents/master.key
sudo chown -R <HUB_UID>:<HUB_GID> .local/provider-key/hub
sudo chown -R <MEDIA_UID>:<MEDIA_GID> .local/provider-key/media
sudo chown -R <GM_AGENTS_UID>:<GM_AGENTS_GID> .local/provider-key/gm-agents
```

Un environnement déjà en place (hub et media déjà dotés) n'ajoute que la copie de gm-agents (`prepare`, puis les lignes
`cp` et `chown` de gm-agents) avant de recréer gm-agents.

La valeur n'est jamais affichée ni copiée ailleurs que dans ces trois fichiers et la sauvegarde hors site de Julien (comme
l'identité age) : **sans elle, les clés enregistrées sont perdues** (les membres les ressaisissent). Clé maître absente :
le hub démarre, la page s'affiche mais refuse d'enregistrer une clé ; media refuse les modèles personnels ; gm-agents
refuse les appels des parties dont l'hôte a choisi la clé d'un membre (`provider_keys_disabled`). Fichier présent mais
illisible ou mal formé : gm-agents refuse de démarrer (`provider_key_file`). Une clé maître
différente par environnement (local, préprod, production). Rotation : non prévue en v1 (changer la clé maître oblige les
membres à ressaisir leurs clés).

Migration de la clé OpenRouter déjà enregistrée dans media : [7. Mise en production](07-migration-production.md#clés-openrouter-de-media-vers-le-hub).

La clé maître est un **secret de production** au même titre que l'identité age : elle n'est ni dans une base, ni dans
un `.env`, ni dans une sauvegarde de `scripts/platform.sh backup` (qui ne copie que les volumes). Emplacement par
environnement : tableau [Où sont les secrets](#où-sont-les-secrets-selon-lenvironnement). En préprod, une fois les accès
des agents installés, les trois dossiers sont copiés par root sous `/var/lib/rpg-preprod/binds/provider-key/` et le
`.env` pointe vers eux (`HUB_PROVIDER_KEY_DIRECTORY`, `MEDIA_PROVIDER_KEY_DIRECTORY`, `GM_AGENTS_PROVIDER_KEY_DIRECTORY`,
[5. Mise en préprod](05-mise-en-preprod.md)).

### MJ IA avec la clé d'un membre (lots 2 et 3)

Quand l'hôte choisit au hub la clé Claude API ou OpenRouter d'un membre, gm-agents demande au hub, **avant chaque appel**,
le texte chiffré de cette clé avec une réservation de l'estimation de l'appel sous les plafonds du membre (5 $ par séance
et 20 $ par mois par défaut), puis lui renvoie le coût réel ; aucune nouvelle variable secrète : jeton machine de
gm-agents (`hub:membership`, déjà enregistré) et clé maître ci-dessus. Tables du hub `providerlimit`, `provideruse`,
`provideralert` (migration Alembic `0011`, appliquée au démarrage du hub). Détail :
[`rpg-gm-agents/docs/member-providers.md`](https://github.com/julienyvenat/rpg-gm-agents/blob/main/docs/member-providers.md).

Production (FIP-3, aucun fournisseur de la plateforme) : `.env` avec **`LLM_PROVIDER=none`** (gm-agents démarre sans
aucune clé du serveur) et **`GM_AGENTS_FREE_ONLY=false`** (le mode gratuit exige OpenRouter et refuserait `none`) :
sans elles, `scripts/platform.sh up`, `run` et `deploy` refusent de démarrer (code 2), et gm-agents refuse lui-même tout
fournisseur du serveur en production hors préprod (`server_provider_in_production`). La pile locale (`--local`) tourne aussi en
mode production : `env-init --local` y écrit `LLM_PROVIDER=none` ; un `.env` local plus ancien (`LLM_PROVIDER=openrouter`
avec une clé factice) doit passer à `LLM_PROVIDER=none` avant le prochain redémarrage de gm-agents. Une
partie sans fournisseur choisi et accepté n'appelle alors aucun modèle. En préprod, une partie sans choix de l'hôte garde
le fournisseur du serveur (crédit de test), une partie avec un choix n'utilise que la clé du membre.
`scripts/check-deploiement-doc.py` refuse toute valeur au format d'une clé Fernet dans `docs/`.

### Contrôles au démarrage de la production

En production, la plateforme ne fournit aucun fournisseur d'IA (CDC Fournisseurs d'IA, FIP-3). `scripts/platform.sh up`,
`run` et `deploy` hors projet `rpgplat-preprod*` et sans `--local` refusent de démarrer (code 2, rien n'est lancé ni
sauvegardé, valeur jamais affichée ; `rollback` repasse par `up`) si le shell ou le fichier d'environnement (`.env`, ou `COMPOSE_ENV_FILES=.env.production`) contient :

| Variable | Refusée quand | Pourquoi |
|---|---|---|
| `ANTHROPIC_API_KEY` | non vide | clé Claude API de test, réservée à la préprod ([ci-dessus](#gm-agents-mj-ia), CA-16) |
| `LLM_PROVIDER` | `fake` (toute casse) | faux fournisseur réactif de gm-agents : il répondrait à la place du MJ IA, réservé aux tests |
| `GM_AGENTS_ENV` | non vide et autre que `production` | `GM_AGENTS_ENV=dev` lèverait le refus du faux fournisseur par gm-agents (`fake_in_production`) |
| `LLM_PROVIDER` | autre que `none` (vide compris : `openrouter` par défaut) | aucun fournisseur payé par la plateforme : seules les clés des membres servent (lots 2 et 3) |
| `GM_AGENTS_FREE_ONLY` | autre que `false` (vide compris : `true` par défaut) | le mode gratuit exige OpenRouter : gm-agents refuserait `LLM_PROVIDER=none` |

gm-agents garde ses propres refus (`claude_test_key_in_production` ; `fake_in_production` pour `LLM_PROVIDER=fake` avec
`GM_AGENTS_ENV=production` ; code 2), mais seul le contrôle de `platform.sh` voit `GM_AGENTS_ENV=dev` : ne jamais poser
ces variables par `run -e` ni dans `compose.override.yaml`. Vérifier sans toucher à la production :
`python3 -m pytest -q tests/test_preprod.py -k "claude or fake"` dans rpg-platform.

## table : relais audio du chat vocal

| Secret | Emplacement | Fournisseur | Utilisé par |
|---|---|---|---|
| `TURN_SECRET` | `.env` (devient `TABLE_TURN_SECRET` dans `rpg-table` et `TURN_SECRET` dans `rpg-turn`) | généré par `env-init` ; à ajouter à la main dans un `.env` plus ancien : `python3 -c 'import secrets; print(secrets.token_hex(24))'` (32 caractères au moins) | `rpg-turn` (coturn `use-auth-secret` : variable d'environnement du conteneur, écrite dans un fichier en mémoire puis retirée de l'environnement de coturn, jamais dans sa ligne de commande) et `rpg-table`, qui en signe des identifiants éphémères (8 h) ; jamais envoyé aux navigateurs. Inutilisé tant que `TURN_URLS` est vide |

Rotation : nouvelle valeur dans `.env`, puis `scripts/platform.sh up --no-deps rpg-turn rpg-table` ; les appels en cours
gardent leur connexion directe, un joueur relayé se reconnecte (les identifiants signés avec l'ancien secret sont refusés).

## codex

| Secret | Emplacement | Fournisseur |
|---|---|---|
| `CODEX_EMBEDDING_API_KEY` | `.env` (vide tant que `CODEX_EMBEDDING_PROVIDER=disabled`) | fournisseur d'embeddings choisi |

## media

Clés de fournisseurs d'images et de voix : `OPENROUTER_API_KEY`, `OPENAI_API_KEY` (mêmes variables que gm-agents, dans
`.env`). Sans budget (`MEDIA_BUDGET_EUR=0`), aucune dépense n'est possible.

| Secret | Emplacement | Fournisseur |
|---|---|---|
| `CLOUDFLARE_ACCOUNT_ID` | `.env` (facultatif, avec le jeton) | Cloudflare (compte de Julien) : identifiant du compte, 32 caractères hexadécimaux |
| `CLOUDFLARE_API_TOKEN` | `.env` (facultatif, avec l'identifiant) ; aussi Paperclip Secrets pour les bancs | Cloudflare : jeton dédié, limité à Workers AI ; le compte reste sur le plan **Workers Free** (un plan payant facturerait le dépassement au lieu de le refuser) ; portraits FLUX.2 klein des PNJ (YVE-495) |

Une valeur invalide (identifiant qui n'a pas 32 caractères hexadécimaux en minuscules, `MEDIA_CLOUDFLARE_DAILY_NEURONS`
non entier ou au-delà de 10 000) empêche rpg-media de démarrer : voir `logs rpg-media`. Les 10 000 neurons gratuits sont
par compte : un même compte en préprod et en production partage le quota, d'où des valeurs vides en préprod.

## Où sont les secrets selon l'environnement

| Secret | Local (`--local`) | Préprod | Production |
|---|---|---|---|
| Mots de passe Postgres | `.env` généré, jetable | `.env` de la préprod, générés, distincts de la production | `.env.production` |
| Secrets de clients machine | `.local/hub-identity/` du dossier de test | `.local/hub-identity/` du dossier de préprod (clients créés dans le hub de préprod) | `.local/hub-identity/` et `secrets-prod/` |
| Clés d'IA | valeurs factices (`env-init --local`) | clés de test, plafonds bas ; clé Claude API de test **hors** `.env`, fournie à chaque recette par l'agent de recette ([agents](agents/acces.md#clé-claude-api)) | clés de production |
| Clé maître des fournisseurs d'IA (`master.key`) | `.local/provider-key/{hub,media}/` du dossier de test, jetable | `/var/lib/rpg-preprod/binds/provider-key/{hub,media}/` (copie de root), propre à la préprod | `.local/provider-key/{hub,media}/` du dossier de production, plus la copie hors site de Julien |
| Clé Pushover (`PUSHOVER_APP_TOKEN`, `PUSHOVER_USER_KEY`) | vide | vide (pas d'alerte de la préprod sur le téléphone) | `.env.production` ; vérifiée après chaque mise en production par `alerte-test` ([7](07-migration-production.md)) |
| Secret du relais audio (`TURN_SECRET`) | généré, inutilisé (pas de relais) | généré, inutilisé : la préprod n'a pas de relais (aucun port publié, voir [3](03-prerequis.md#relais-audio-du-chat-vocal)) | `.env.production`, avec `COMPOSE_PROFILES=turn` |
| Cloudflare (`CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`) | vides | vides (le quota gratuit du compte reste à la production) | `.env.production` |
| Identité age privée | jetable | poste de Julien, plus la paire propre à la préprod, lisible par `root` seulement ([agents](agents/acces.md#compte-de-préprod-sur-le-nas)) | poste de Julien |

## Rotation

En production, commencer par `export COMPOSE_ENV_FILES=.env.production` dans le dossier de production ; en préprod,
ajouter `-p rpgplat-preprod` à chaque `scripts/platform.sh`.

1. **Mot de passe Postgres d'un service** : sauvegarde ([9](09-sauvegardes-restauration.md)), puis
   `docker exec -it <projet>-rpg-postgres-1 psql -U rpg_admin -d postgres -c '\password <rôle>'` (saisie masquée), même
   valeur dans `.env`, puis `scripts/platform.sh up --no-deps <service>`. Attendu : service `healthy`, `smoke` vert.
2. **Secret de client machine** : `docker exec <projet>-rpg-hub-1 rpg-hub register-service-client <client> --rotate --secret-file /tmp/<client>.secret …`
   (rejouer la définition complète des grants, [`../deployment.md`](../deployment.md) section 4), placer le fichier comme à
   la section 5, recréer le service. Attendu : aucun `service_token` en erreur dans les journaux.
3. **Clé d'IA** : la changer chez le fournisseur, mettre la nouvelle dans `.env`, `scripts/platform.sh up --no-deps rpg-gm-agents`
   (et `rpg-media` si elle sert aussi), révoquer l'ancienne chez le fournisseur.
4. **Clés de signature du hub** : procédure du hub (`rpg-hub identity-rotate`, `rpg-hub/docs/identity.md`), sauvegarde avant.
5. **Clé Pushover** : créer un nouveau jeton d'application sur pushover.net, le mettre dans `.env.production`,
   `scripts/platform.sh up --no-deps rpg-sante`, puis `docker exec rpgplat-rpg-sante-1 python -m rpg_sante alerte-test`
   (attendu : `alerte-test : notification envoyée` et la notification reçue), enfin supprimer l'ancienne application.

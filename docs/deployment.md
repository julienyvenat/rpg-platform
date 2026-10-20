# Déploiement de la plateforme rpg-platform

Un seul compose (`compose.yaml`) assemble les 7 services et Postgres. Il construit chaque image depuis le Dockerfile du
dépôt du service (contexte = `git archive HEAD`, les fichiers non commités n'entrent jamais dans une image) et ne modifie
aucun compose ni `.env` des services.

## Architecture

| Élément | Rôle |
|---|---|
| `rpg-postgres` (pgvector/pgvector:pg16) | une base ET un rôle par service (`hub`, `table`, `codex`, `media`, `characters`, `gm_agents`), scram-sha-256, `REVOKE CONNECT FROM PUBLIC` : aucun rôle ne peut ouvrir la base d'un autre. Réseau `db` uniquement (`internal: true`), aucun port publié. |
| réseau `db` | interne, Postgres + services qui l'utilisent. Aucune route vers l'extérieur. |
| réseau `proxy` | réseau **dédié** Traefik<->services (nom `proxy-rpg`, variable `TRAEFIK_NETWORK`). Les 7 services y sont, Postgres jamais. **Pas** `net-multimedia` (voir « Réseau Traefik »). |
| volumes | `postgres_data`, `hub_data` (clés privées JWT), `media_data` (assets), `characters_data`, `codex_data`, `gm_agents_data`, `table_data` |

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
- `MEDIA_UID`/`MEDIA_GID` : propriétaire du dossier de jeton du hub pour media (`MEDIA_HUB_TOKEN_DIRECTORY`)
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

Le mode `--local` ajoute `compose.local.yaml` : un Traefik de test limité aux conteneurs de CE projet (contrainte sur le
label compose), publié sur `127.0.0.1:${LOCAL_HTTPS_PORT:-18443}` uniquement, une CA jetable (`.local/tls`, 30 jours) et
des alias réseau pour que les services résolvent `hub.jdr.test` etc. vers ce Traefik (le JWKS reste en HTTPS, comme en
prod). Un réseau `<TRAEFIK_NETWORK>` propre au projet est créé : aucun conteneur existant n'est touché. Accès manuel :
`curl --cacert .local/tls/ca.pem --resolve hub.jdr.test:18443:127.0.0.1 https://hub.jdr.test:18443/healthz`.

## Mise en route de l'identité (manuel, une fois)

L'init crée migrations et première clé de signature, mais **pas de compte** : volontairement interactif, rien en clair.

1. Créer l'administrateur : `docker exec -it <projet>-rpg-hub-1 rpg-hub bootstrap-admin` (terminal interactif requis).
2. Enregistrer les clients de service (gm-agents, table, media, codex, characters) auprès du hub avec
   `rpg-hub register-service-client <service> --global-membership --all-campaigns --grants <leurs grants> --secret-file …`
   (commandes et grants exacts : `rpg-hub/docs/identity.md`, section « Clients machine »). **`--all-campaigns` est
   indispensable** : sans lui, tout contrôle d'appartenance portant un `campaign_ref` est refusé (403) et codex, media,
   characters, gm-agents et table tombent en 503 ; ne pas le remplacer par `--campaigns campaign/<slug>`, qui exigerait de
   renouveler tous les secrets à chaque nouvelle campagne. Pour modifier un client existant sans toucher à son secret,
   rejouer la commande sans `--secret-file` ni `--rotate` (seul `--rotate` renouvelle le secret). Placer ensuite les
   secrets/jetons selon `docs/identity-v1.md` ; le jeton de media va dans `MEDIA_HUB_TOKEN_DIRECTORY/hub.token` (fichier vide créé par
   `prepare` : les générations media restent refusées tant qu'il est vide).
3. **table** : `TABLE_HUB_SECRET_FILE` vaut `""` dans `compose.yaml` ; tant qu'il n'est pas renseigné, table ne peut **pas**
   s'authentifier auprès du hub (ses routes privées REST/MCP/WS restent refusées). Après avoir enregistré le client machine
   `table` au hub, mettre son secret (seul contenu du fichier) dans un fichier hôte hors dépôt, **régulier, mode 600,
   propriétaire `TABLE_UID`** (10001 par défaut), puis le monter via `compose.override.yaml` (ignoré par git, chargé
   automatiquement par `scripts/platform.sh`) :

   ```yaml
   services:
     rpg-table:
       environment:
         TABLE_HUB_SECRET_FILE: /run/secrets/table-hub.secret
       volumes:
         - /chemin/prive/table-hub.secret:/run/secrets/table-hub.secret:ro
   ```

   (même mécanique que `GM_AGENTS_HUB_SECRET` dans `.env` pour gm-agents ; cf. `rpg-table/docs/docker.md`.)
4. Rotation des clés : procédure du hub (docs/identity-v1.md) ; sauvegarder avant.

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
  pas encore utilisée) ; hub et codex = Postgres + volume (clés / données). Pour une copie strictement cohérente des SQLite
  (media, characters, gm-agents, table), arrêter les services applicatifs avant ; les dumps Postgres sont cohérents à chaud.
- Restauration : vérifie la liste blanche des noms de fichiers (regex + noms connus ; aucun nom n'est interprété par un shell,
  les noms de base sont passés en arguments positionnels) et les sommes de contrôle, déchiffre **tout** vers un espace
  temporaire en mode 700 (`RPG_RESTORE_TMPDIR`, défaut `$XDG_RUNTIME_DIR` sinon `/tmp`) supprimé en sortie quoi qu'il arrive,
  refuse toute archive contenant un chemin absolu, un `..`, un lien (symbolique ou dur), un fichier spécial, un propriétaire
  autre que l'UID du service (10001 ; 1000 pour `media_data`) ou un bit setuid/setgid/sticky, et **seulement ensuite**
  arrête les services applicatifs du projet (jamais d'autres projets), remplace bases et volumes, puis laisse tout arrêté.
  L'extraction a lieu dans un conteneur sans réseau, racine en lecture seule, `cap-drop ALL` + `CHOWN/FOWNER/DAC_OVERRIDE`.
  Écart assumé : pas de `--no-same-owner`, car les propriétaires numériques (UID 10001 des services) doivent être conservés
  pour que les services puissent réécrire dans leur volume.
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
`30 3 * * * cd /chemin/vers/rpg-platform && scripts/platform.sh backup`. Copie hors site des `.age` (rclone, restic...) et test
de restauration périodique : à prévoir, non fait ici.

## Contrôles automatiques (`smoke`)

Santé de chaque conteneur et `/healthz` via Traefik par sous-domaine, JWKS du hub (RS256, aucune partie privée), refus
401 sans jeton et avec faux jeton sur les routes protégées, utilisateurs non root, Postgres sans port publié / réseau
interne / injoignable depuis `rules` (réseau proxy), isolation des rôles (accès croisés refusés), pgvector présent,
aucun service sur `net-multimedia` (réseaux = proxy dédié + `db` uniquement), en-têtes de sécurité (HSTS, nosniff,
X-Frame-Options DENY, Referrer-Policy) sur chaque service, et (local) récupération du JWKS du hub en HTTPS depuis chaque
service + 429 sur rafale de `POST /api/v1/auth/login` (consomme le quota de la minute : local uniquement). `rules` est public par conception (pas de contrôle 401).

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

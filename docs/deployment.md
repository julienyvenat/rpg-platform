# Déploiement de la plateforme rpg-platform

Un seul compose (`compose.yaml`) assemble les 7 services et Postgres. Il construit chaque image depuis le Dockerfile du
dépôt du service (contexte = `git archive HEAD`, les fichiers non commités n'entrent jamais dans une image) et ne modifie
aucun compose ni `.env` des services.

## Architecture

| Élément | Rôle |
|---|---|
| `rpg-postgres` (pgvector/pgvector:pg16) | une base ET un rôle par service (`hub`, `table`, `codex`, `media`, `characters`, `gm_agents`), scram-sha-256, `REVOKE CONNECT FROM PUBLIC` : aucun rôle ne peut ouvrir la base d'un autre. Réseau `db` uniquement (`internal: true`), aucun port publié. |
| réseau `db` | interne, Postgres + services qui l'utilisent. Aucune route vers l'extérieur. |
| réseau `proxy` | celui de Traefik (NAS : `net-multimedia`, variable `TRAEFIK_NETWORK`). Tous les services y sont, Postgres jamais. |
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

- `PLATFORM_DOMAIN` (défaut `jdr.yvenat.eu`), `TRAEFIK_NETWORK`, `TRAEFIK_ENTRYPOINT`, `TRAEFIK_CERTRESOLVER`
- `POSTGRES_ADMIN_PASSWORD` + un `<SERVICE>_DB_PASSWORD` par service (>= 24 caractères URL-safe, vérifié par l'init)
- `MEDIA_UID`/`MEDIA_GID` : propriétaire du dossier de jeton du hub pour media (`MEDIA_HUB_TOKEN_DIRECTORY`)
- gm-agents : `LLM_PROVIDER`, `OPENROUTER_API_KEY`, `MODEL_*`, `LLM_PRICES` (obligatoires en production)
- `RPG_IMAGE_TAG`, `POSTGRES_IMAGE` (surcharges optionnelles)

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
prod). Un réseau `<projet>-proxy` propre est créé : aucun conteneur existant n'est touché. Accès manuel :
`curl --cacert .local/tls/ca.pem --resolve hub.jdr.test:18443:127.0.0.1 https://hub.jdr.test:18443/healthz`.

## Mise en route de l'identité (manuel, une fois)

L'init crée migrations et première clé de signature, mais **pas de compte** : volontairement interactif, rien en clair.

1. Créer l'administrateur : `docker exec -it <projet>-rpg-hub-1 rpg-hub bootstrap-admin` (terminal interactif requis).
2. Enregistrer les clients de service (gm-agents, table, media) auprès du hub et placer leurs secrets/jetons selon
   `docs/identity-v1.md` ; le jeton de media va dans `MEDIA_HUB_TOKEN_DIRECTORY/hub.token` (fichier vide créé par
   `prepare` : les générations media restent refusées tant qu'il est vide).
3. Rotation des clés : procédure du hub (docs/identity-v1.md) ; sauvegarder avant.

## DNS à créer (prod)

Enregistrements A/CNAME vers l'adresse publique du NAS (ou un wildcard `*.jdr.yvenat.eu`) :
`hub.jdr.yvenat.eu`, `rules.jdr.yvenat.eu`, `media.jdr.yvenat.eu`, `characters.jdr.yvenat.eu`, `codex.jdr.yvenat.eu`,
`gm-agents.jdr.yvenat.eu`, `table.jdr.yvenat.eu`. Rien n'a été créé ni modifié (essai local seulement).

## Sauvegarde et restauration

```bash
scripts/platform.sh backup [dossier]            # défaut : backups/<projet>-<horodatage> (ignoré par git)
scripts/platform.sh restore <dossier> [--yes]   # DESTRUCTIF ; sinon retaper le nom du projet
scripts/platform.sh up && scripts/platform.sh smoke
```

- Contenu : un `pg_dump -Fc` par base (propriétaires et droits conservés), une archive tar par volume de données
  (hub, media, characters, codex, gm-agents, table), `SHA256SUMS`, `MANIFEST`. `postgres_data` n'est pas copié : les dumps font foi.
- **Le dossier est secret** (clés privées de signature du hub dans `hub_data`) : modes 700/600 ; ne le sortir du NAS que chiffré.
- Cohérence : les dumps sont cohérents à chaud ; pour les volumes SQLite (media, characters, gm-agents, table), arrêter
  les services avant pour une copie strictement cohérente.
- La restauration vérifie les sommes de contrôle, arrête les services applicatifs du projet (jamais d'autres projets),
  remplace bases et volumes, puis laisse tout arrêté : relancer `up`.
- Éprouvée en local : marqueur écrit en base et dans un volume, sauvegarde, suppression, restauration, marqueurs retrouvés
  et `kid` du JWKS identique.
- À planifier sur le NAS : cron/timer quotidien + rétention + copie chiffrée hors site (non fait).

## Contrôles automatiques (`smoke`)

Santé de chaque conteneur et `/healthz` via Traefik par sous-domaine, JWKS du hub (RS256, aucune partie privée), refus
401 sans jeton et avec faux jeton sur les routes protégées, utilisateurs non root, Postgres sans port publié / réseau
interne / injoignable depuis `rules` (réseau proxy), isolation des rôles (accès croisés refusés), pgvector présent, et
(local) récupération du JWKS du hub en HTTPS depuis chaque service. `rules` est public par conception (pas de contrôle 401).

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

1. Confirmer le nom du `certresolver` Traefik réel et l'entrypoint (`TRAEFIK_CERTRESOLVER`, `TRAEFIK_ENTRYPOINT`) ; vérifier
   que les labels du Traefik existant (provider docker, réseau) correspondent.
2. **Résolution des noms publics depuis les conteneurs** (hairpin) : les services appellent
   `https://hub.jdr.yvenat.eu` pour le JWKS ; vérifier que le NAS résout et joint son propre nom public (DNS split
   ou entrée hosts/alias réseau), sinon les services démarrent mais refusent tous les jetons.
3. `net-multimedia` est partagé avec d'autres services : les 7 services y deviennent joignables par eux. Envisager
   un réseau dédié Traefik<->rpg.
4. Créer `.env` de production (`env-init` sans `--local`, puis renseigner clés LLM et `MODEL_*`), `MEDIA_UID`.
5. DNS (section ci-dessus), pare-feu/redirections 80/443 déjà gérés par Traefik.
6. Bootstrap admin et clients de service ; planifier la sauvegarde ; décider de la migration SQLite -> Postgres.
7. Revue sécurité avant exposition publique.

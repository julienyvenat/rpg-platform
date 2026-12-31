#!/usr/bin/env bash
# Pilote le compose global de la plateforme.
#   scripts/platform.sh [--local] [-p <projet>] <commande> [args compose...]
# Commandes : env-init | prepare | build | up | run | down | ps | logs | config | smoke | backup | restore | preprod | recette-claude | recette-demo | recette-fournisseurs | banc-manipulation
#             | deploy [--yes] <dépôt>=<commit>… | rollback <sauvegarde> [--identity <fichier>] [--yes]
#   --local : ajoute compose.local.yaml (Traefik de test sur 127.0.0.1:${LOCAL_HTTPS_PORT}, CA locale + bundle système, réseau propre).
#   -p      : nom de projet compose (défaut rpgplat ; utiliser rpgplat-test pour un essai à côté d'une vraie pile).
# deploy (mise en production, Julien seul) : sauvegarde, puis mise à jour des dépôts et des services dans l'ordre, puis smoke.
# rollback (retour arrière, Julien seul) : restaure les données d'une sauvegarde puis remet le code à sa version (MANIFEST).
# Garde-fous (avant toute action, toutes commandes) :
#   - `--local` est REFUSÉ si le projet résolu est `rpgplat` (défaut, -p rpgplat ou RPG_PROJECT=rpgplat) : c'est la production
#     (compose.local.yaml recréerait ses conteneurs, `prepare` écrirait la CA de test dans son .local/). Exiger `-p <autre nom>`.
#   - un projet `rpgplat-test*` / `rpgplat-scratch*` est REFUSÉ sans `--local` (il réutiliserait .env, compose.override.yaml et
#     les dossiers de secrets de production).
#   - `run` est un passthrough compose : `run -v /:/h ...` donne un accès root à l'hôte (l'opérateur est déjà dans le groupe docker) ;
#     toujours `run --no-deps`. Voir docs/deployment.md.
#   - `up` / `run` sans `--local` refusent de partir (code 3) si docs/deploiement/ est en retard sur le code
#     (scripts/check-deploiement-doc.py).
#   - une préprod (`-p rpgplat-preprod*`, sans `--local`) exige dans .env RPG_IMAGE_TAG=preprod et un PLATFORM_DOMAIN qui
#     commence par `preprod.` (code 2) : sinon elle remplacerait les images de la production ou capterait son trafic.
#     Inversement, un .env de préprod (tag `preprod` ou domaine `preprod.*`) est refusé avec tout autre projet (code 2).
#   - hors préprod, `up` / `run` / `deploy` sans `--local` refusent de partir (code 2) si ANTHROPIC_API_KEY (clé Claude API de test)
#     est dans le shell ou le fichier d'environnement (CA-16).
#   - hors préprod, `up` / `run` / `deploy` sans `--local` refusent aussi de partir (code 2) avec le faux fournisseur réactif de
#     gm-agents (LLM_PROVIDER=fake) ou GM_AGENTS_ENV autre que production (CDC Fournisseurs d'IA, FIP-3, lot 6), et sans
#     LLM_PROVIDER=none et GM_AGENTS_FREE_ONLY=false : aucun fournisseur de la plateforme en production (lots 2 et 3).
# Rien ne publie, ne pousse ni ne touche aux conteneurs hors du projet nommé.
set -euo pipefail

# Scripts (cette copie) et dossier de travail : RPG_PLATFORM_ROOT les sépare pour la commande restreinte des agents de
# déploiement, qui lance sa propre copie des scripts sur $PREPROD (docs/deploiement/agents/acces.md).
SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${RPG_PLATFORM_ROOT:-$SCRIPTS/..}" && pwd)"
cd "$ROOT"
LOCAL=0
PROJECT="${RPG_PROJECT:-rpgplat}"
while [ $# -gt 0 ]; do
  case "$1" in
    --local) LOCAL=1; shift ;;
    -p) PROJECT="${2:?-p exige un nom}"; shift 2 ;;
    *) break ;;
  esac
done
CMD="${1:-}"
[ -n "$CMD" ] && shift

# Garde-fous production / essai (avant toute action, y compris prepare/build/backup/restore/run).
if [ -n "$CMD" ]; then
  _p="${PROJECT,,}"
  if [ "$LOCAL" = 1 ] && [ "$_p" = rpgplat ]; then
    echo "erreur : --local sur le projet 'rpgplat' (production) refusé : utiliser -p <autre nom>, ex. -p rpgplat-test" >&2; exit 2
  fi
  if [ "$LOCAL" != 1 ]; then
    case "$_p" in rpgplat-test*|rpgplat-scratch*)
      echo "erreur : le projet '$PROJECT' (essai) exige --local : sans lui il réutiliserait .env, compose.override.yaml et les secrets de production" >&2; exit 2 ;;
    esac
  fi
  # Préprod : les noms d'image ne dépendent pas du projet (rpgplat-<service>:<RPG_IMAGE_TAG>) et Traefik route par domaine.
  if [ "$LOCAL" != 1 ] && [[ "$_p" == rpgplat-preprod* ]] && [ "$CMD" != env-init ]; then
    [ -f .env ] || { echo "erreur : .env absent pour la préprod '$PROJECT' : lancer scripts/platform.sh -p $PROJECT env-init preprod.<domaine>" >&2; exit 2; }
    _tag="$(python3 "$SCRIPTS/env-value.py" RPG_IMAGE_TAG)"
    _domain="$(python3 "$SCRIPTS/env-value.py" PLATFORM_DOMAIN)"
    if [ "$_tag" != preprod ]; then
      echo "erreur : préprod '$PROJECT' : RPG_IMAGE_TAG=preprod obligatoire dans .env (actuel : '${_tag}') : un autre tag remplacerait les images de la production" >&2; exit 2
    fi
    if [[ "$_domain" != preprod.* ]]; then
      echo "erreur : préprod '$PROJECT' : PLATFORM_DOMAIN doit être celui de la préprod, qui commence par 'preprod.' (actuel : '${_domain}')" >&2; exit 2
    fi
  fi
  # Sens inverse : le .env d'une préprod avec un autre projet (un `-p` oublié) viserait les conteneurs et volumes de la production.
  if [ "$LOCAL" != 1 ] && [[ "$_p" != rpgplat-preprod* ]] && [ "$CMD" != env-init ] && [ -f .env ]; then
    _tag="$(python3 "$SCRIPTS/env-value.py" RPG_IMAGE_TAG)"
    _domain="$(python3 "$SCRIPTS/env-value.py" PLATFORM_DOMAIN)"
    if [ "$_tag" = preprod ] || [[ "$_domain" == preprod.* ]]; then
      echo "erreur : ce .env est celui d'une préprod (RPG_IMAGE_TAG='${_tag}', PLATFORM_DOMAIN='${_domain}') mais le projet est '$PROJECT' : ajouter -p rpgplat-preprod" >&2; exit 2
    fi
  fi
fi

# Production (`up`, `run`, `deploy` hors préprod et sans --local) : la clé Claude API est le crédit de test de Julien, réservé à la
# préprod et aux tests (CDC Claude API, CA-16) ; présente dans le shell ou le fichier d'environnement, elle bloque le
# démarrage (code 2), valeur jamais affichée. gm-agents la refuse aussi lui-même (GM_AGENTS_DEPLOYMENT, compose.yaml).
if [ "$LOCAL" != 1 ] && [[ "${PROJECT,,}" != rpgplat-preprod* ]] && { [ "$CMD" = up ] || [ "$CMD" = run ] || [ "$CMD" = deploy ]; }; then
  if [ -n "$(python3 "$SCRIPTS/env-value.py" ANTHROPIC_API_KEY | tr -d '[:space:]')" ]; then
    echo "erreur : ANTHROPIC_API_KEY présente (shell ou fichier d'environnement) : la clé Claude API de test est réservée à la préprod, la production refuse de démarrer ; la retirer (docs/deploiement/04-secrets.md)" >&2; exit 2
  fi
  # Faux fournisseur réactif (CDC Fournisseurs d'IA, FIP-3) : il répondrait à la place du MJ IA, sans coût ni avertissement.
  # gm-agents le refuse avec GM_AGENTS_ENV=production ; GM_AGENTS_ENV=dev lèverait ce refus (et admettrait un JWKS local).
  _provider="$(python3 "$SCRIPTS/env-value.py" LLM_PROVIDER | tr -d '[:space:]')"
  _gm_env="$(python3 "$SCRIPTS/env-value.py" GM_AGENTS_ENV | tr -d '[:space:]')"
  if [ "${_provider,,}" = fake ]; then
    echo "erreur : LLM_PROVIDER=fake (shell ou fichier d'environnement) : le faux fournisseur réactif est réservé aux tests, la production refuse de démarrer ; le retirer (docs/deploiement/04-secrets.md)" >&2; exit 2
  fi
  if [ -n "$_gm_env" ] && [ "${_gm_env,,}" != production ]; then
    echo "erreur : GM_AGENTS_ENV=$_gm_env (shell ou fichier d'environnement) : gm-agents admettrait le faux fournisseur réactif, la production refuse de démarrer ; le retirer (docs/deploiement/04-secrets.md)" >&2; exit 2
  fi
  # Aucun fournisseur payé par la plateforme (FIP-3, lots 2 et 3) : seules les clés des membres servent ; gm-agents refuse
  # aussi de démarrer autrement (server_provider_in_production), et le mode gratuit exigerait OpenRouter.
  if [ "${_provider,,}" != none ]; then
    echo "erreur : LLM_PROVIDER=${_provider:-(vide, openrouter par défaut)} : en production la plateforme ne fournit aucune IA, seules les clés des membres servent ; poser LLM_PROVIDER=none (docs/deploiement/04-secrets.md)" >&2; exit 2
  fi
  _free="$(python3 "$SCRIPTS/env-value.py" GM_AGENTS_FREE_ONLY | tr -d '[:space:]')"
  if [ "${_free,,}" != false ]; then
    echo "erreur : GM_AGENTS_FREE_ONLY=${_free:-(vide, true par défaut)} : en production (LLM_PROVIDER=none), gm-agents refuserait de démarrer ; poser GM_AGENTS_FREE_ONLY=false (docs/deploiement/04-secrets.md)" >&2; exit 2
  fi
fi

# Production (`up`, `run` sans --local) : refus si docs/deploiement/ est en retard sur le code ou contient une valeur de
# secret (docs/deploiement/04-secrets.md, DOC-25). `restore`, `rollback` (retour arrière) et `backup` ne sont jamais bloqués ;
# `deploy` contrôle la documentation de la version visée (cmd_deploy).
if [ "$LOCAL" != 1 ] && { [ "$CMD" = up ] || [ "$CMD" = run ]; }; then
  if ! python3 "$SCRIPTS/check-deploiement-doc.py" "$ROOT" >/dev/null; then
    echo "erreur : documentation de déploiement en retard sur le code : mise en production refusée (voir les écarts ci-dessus, docs/deploiement/README.md)" >&2; exit 3
  fi
fi

SERVICES_REPOS="rpg-rules rpg-media rpg-characters rpg-codex rpg-gm-agents rpg-hub rpg-table"

die() { echo "erreur : $*" >&2; exit 1; }

docker_run() {  # docker direct, ou via `sg docker` si la session n'a pas (encore) le groupe
  if docker info >/dev/null 2>&1; then docker "$@"; else sg docker -c "$(printf '%q ' docker "$@")"; fi
}

env_value() { python3 "$SCRIPTS/env-value.py" "$1"; }

# Préprod (`up`) : mêmes entrées et resolver Traefik que la production, lus sur son hub s'il tourne. Une entrée inconnue
# de Traefik (ex. le défaut `websecure` quand le NAS nomme la sienne `web-secure`) lui fait ignorer les routeurs : 404.
preprod_traefik_check() {
  local prod mine name want have bad=""
  prod="$(docker_run inspect rpgplat-rpg-hub-1 --format '{{index .Config.Labels "traefik.http.routers.rpgplat-rpg-hub.entrypoints"}}|{{index .Config.Labels "traefik.http.routers.rpgplat-rpg-hub.tls.certresolver"}}|{{index .Config.Labels "traefik.http.routers.rpgplat-rpg-hub-http.entrypoints"}}' 2>/dev/null)" || return 0
  mine="$(env_value TRAEFIK_HTTPS_ENTRYPOINT)"; mine="${mine:-websecure}|$(env_value TRAEFIK_CERTRESOLVER)|"
  have="$(env_value TRAEFIK_HTTP_ENTRYPOINT)"; mine="$mine${have:-web}"
  for name in TRAEFIK_HTTPS_ENTRYPOINT TRAEFIK_CERTRESOLVER TRAEFIK_HTTP_ENTRYPOINT; do
    want="${prod%%|*}"; prod="${prod#*|}"; have="${mine%%|*}"; mine="${mine#*|}"
    [ "$want" = "$have" ] || bad="$bad $name=$want"
  done
  [ -z "$bad" ] || { echo "erreur : préprod '$PROJECT' : Traefik différent de la production (rpgplat-rpg-hub-1) : Traefik ignorerait ses routeurs (404). À corriger dans .env :$bad" >&2; exit 2; }
}

compose() {
  local files=(-f compose.yaml) k v
  if [ "$LOCAL" = 1 ]; then
    files+=(-f compose.local.yaml)
    # Chemins de certifi découverts dans les images (voir local_certifi_paths) : lus ligne à ligne, jamais sourcés.
    if [ -f .local/tls/certifi-paths.env ]; then
      while IFS='=' read -r k v; do
        case "$k" in LOCAL_CERTIFI_[A-Z_]*) [[ "$v" =~ ^/[A-Za-z0-9_./-]+$ ]] && export "$k=$v" ;; esac
      done < .local/tls/certifi-paths.env
    fi
  fi
  # Versions des contextes exportés (cmd_export_contexts) : lues ligne à ligne, jamais sourcées.
  if [ -f .build/versions.env ]; then
    while IFS='=' read -r k v; do
      case "$k" in RPG_VERSION_[A-Z_]*) [[ "$v" =~ ^[0-9a-f]{40}$ ]] && export "$k=$v" ;; esac
    done < .build/versions.env
  fi
  # Surcharge opérateur facultative (hors git) : secrets montés, etc. (docs/deployment.md)
  [ -f compose.override.yaml ] && files+=(-f compose.override.yaml)
  # Commande restreinte des agents (RPG_AGENT_GUARD=1, compose lancé en root avec le code de main) : la configuration est
  # rendue par un compte sans droit sur la production (RPG_AGENT_RENDER_USER : ni son .env ni ses secrets ne peuvent y
  # entrer), contrôlée par la liste d'autorisations, puis c'est CE rendu, figé dans un fichier de root, que compose lance :
  # aucun fichier de $PREPROD ne peut changer entre le contrôle et le démarrage (docs/deploiement/agents/acces.md).
  if [ "${RPG_AGENT_GUARD:-}" = 1 ]; then
    local dir rc=0 render=() f
    guard_paths
    for f in "${files[@]}"; do [ "$f" = -f ] || python3 -I "$SCRIPTS/compose-guard.py" --sources "$f" >&2 \
      || { echo "erreur : fichier compose refusé ($f) : rien n'a été démarré" >&2; exit 5; }; done
    [ -n "${RPG_AGENT_RENDER_USER:-}" ] && render=(runuser -u "$RPG_AGENT_RENDER_USER" -- env HOME=/nonexistent)
    dir="$(mktemp -d)"
    if ! RPG_CONTEXT_ROOT="$ROOT/.build" COMPOSE_PROJECT_NAME="$PROJECT" "${render[@]}" docker compose -p "$PROJECT" \
           "${files[@]}" config --format json > "$dir/compose.json" 2> "$dir/err" \
       || ! python3 -I "$SCRIPTS/compose-guard.py" --root "$ROOT" --project "$PROJECT" --domain "$(env_value PLATFORM_DOMAIN)" \
           --proxy-network "${RPG_AGENT_PROXY_NETWORK:-proxy-rpg-preprod}" --binds-root "${RPG_AGENT_BINDS_ROOT:-/var/lib/rpg-preprod/binds}" \
           < "$dir/compose.json" >&2; then
      tail -n 5 "$dir/err" >&2; rm -rf "$dir"
      echo "erreur : configuration compose refusée par la liste d'autorisations : rien n'a été démarré" >&2; exit 5
    fi
    # Caches BuildKit (RUN --mount=type=cache) partagés avec la production par le même démon : vidés avant et après une
    # construction de la préprod, pour que la production ne réutilise jamais ce qu'un Dockerfile de main y a écrit.
    [ "${1:-}" != build ] || docker_run builder prune -f --filter type=exec.cachemount >/dev/null
    docker_run compose -p "$PROJECT" --project-directory "$ROOT" -f "$dir/compose.json" "$@" || rc=$?
    [ "${1:-}" != build ] || docker_run builder prune -f --filter type=exec.cachemount >/dev/null || rc=$((rc ? rc : 1))
    rm -rf "$dir"
    return "$rc"
  fi
  RPG_CONTEXT_ROOT="$ROOT/.build" COMPOSE_PROJECT_NAME="$PROJECT" docker_run compose -p "$PROJECT" "${files[@]}" "$@"
}

# Commande restreinte des agents : aucun lien symbolique là où root lit, écrit ou monte, vérifié avant chaque appel à
# compose et après chaque git checkout (un commit de main peut en versionner un). Code 5, rien n'est fait de plus.
guard_paths() {
  [ "${RPG_AGENT_GUARD:-}" = 1 ] || return 0
  local p
  for p in .env .local .local/hub-identity .build backups deploy compose.yaml compose.override.yaml $SERVICES_REPOS; do
    if [ -L "$ROOT/$p" ]; then
      echo "erreur : lien symbolique $ROOT/$p (posé par le code déployé ?) : arrêt, à examiner par Julien" >&2; exit 5
    fi
  done
  # Aucun lien versionné (root écrit sous .local et backups, et un checkout recrée ce que main versionne), aucun fichier
  # versionné là où root écrit, aucun lien présent sous .local ni backups.
  local repo found
  for repo in "$ROOT" $(for p in $SERVICES_REPOS; do echo "$ROOT/$p"; done); do
    [ -d "$repo/.git" ] && [ ! -L "$repo/.git" ] || { echo "erreur : $repo n'est pas un dépôt git : arrêt, à examiner par Julien" >&2; exit 5; }
    found="$(git -C "$repo" ls-files -s | awk '$1 == "120000" {print $4}' | head -n 3)"
    [ -z "$found" ] || { echo "erreur : lien symbolique versionné dans $repo : $found : arrêt, à examiner par Julien" >&2; exit 5; }
  done
  found="$(git -C "$ROOT" ls-files -- .local .build backups | head -n 3)"
  [ -z "$found" ] || { echo "erreur : fichier versionné là où root écrit : $found : arrêt, à examiner par Julien" >&2; exit 5; }
  found="$(for p in .local backups; do [ ! -d "$ROOT/$p" ] || find "$ROOT/$p" -type l -print; done | head -n 3)"
  [ -z "$found" ] || { echo "erreur : lien symbolique sous .local ou backups : $found : arrêt, à examiner par Julien" >&2; exit 5; }
}

gen_secret() { python3 -I -c 'import secrets; print(secrets.token_hex(24))'; }

cmd_env_init() {  # env-init [domaine]
  [ -e .env ] && die ".env existe déjà : non écrasé (supprimer ou renommer pour régénérer)"
  local domain="${1:-}"
  if [ "$LOCAL" != 1 ] && [[ "${PROJECT,,}" == rpgplat-preprod* ]] && [[ "$domain" != preprod.* ]]; then
    echo "erreur : préprod '$PROJECT' : donner son domaine, qui commence par 'preprod.' (ex. env-init preprod.jdr.yvenat.eu)" >&2; exit 2
  fi
  umask 077
  cp .env.example .env
  for var in POSTGRES_ADMIN_PASSWORD HUB_DB_PASSWORD TABLE_DB_PASSWORD CODEX_DB_PASSWORD MEDIA_DB_PASSWORD CHARACTERS_DB_PASSWORD GM_AGENTS_DB_PASSWORD SANTE_PROBE_TOKEN SANTE_API_TOKEN; do
    sed -i "s/^$var=.*/$var=$(gen_secret)/" .env
  done
  sed -i "s/^TURN_SECRET=.*/TURN_SECRET=$(gen_secret)/" .env  # relais audio du chat vocal (rpg-turn)
  sed -i "s/^MEDIA_UID=.*/MEDIA_UID=$(id -u)/; s/^MEDIA_GID=.*/MEDIA_GID=$(id -g)/" .env
  if [ "$LOCAL" = 1 ]; then
    domain="${domain:-jdr.test}"
    sed -i "s/^TRAEFIK_NETWORK=.*/TRAEFIK_NETWORK=$PROJECT-proxy/" .env
    # Bootstrap smoke only; real free release tests enable the strict guard.
    sed -i 's/^GM_AGENTS_FREE_ONLY=.*/GM_AGENTS_FREE_ONLY=false/' .env
    # Essai local : gm-agents démarre en mode production sans aucun fournisseur du serveur (LLM_PROVIDER=none, FIP-3) ;
    # seule une partie dont l'hôte a choisi la clé d'un membre appelle un modèle.
    sed -i 's/^LLM_PROVIDER=.*/LLM_PROVIDER=none/' .env
  fi
  [ -n "$domain" ] && sed -i "s/^PLATFORM_DOMAIN=.*/PLATFORM_DOMAIN=$domain/" .env
  local tag=""
  if [ "$LOCAL" != 1 ] && [[ "${PROJECT,,}" == rpgplat-preprod* ]]; then
    sed -i 's/^RPG_IMAGE_TAG=.*/RPG_IMAGE_TAG=preprod/' .env; tag="; RPG_IMAGE_TAG=preprod"
  fi
  chmod 600 .env
  echo ".env créé (mode 600, secrets aléatoires, aucun affiché). Domaine : $(env_value PLATFORM_DOMAIN)$tag"
}

cmd_export_contexts() {
  # Contextes de build = HEAD de chaque dépôt (git archive) : les fichiers non commités des services n'entrent jamais dans une image.
  umask 022  # les fichiers copiés dans les images doivent rester lisibles par l'utilisateur non root du conteneur
  rm -rf "$ROOT/.build"
  mkdir -p "$ROOT/.build"
  for repo in $SERVICES_REPOS; do
    [ -d "$ROOT/$repo/.git" ] || die "$repo n'est pas un dépôt git"
    mkdir -p "$ROOT/.build/$repo"
    git -C "$ROOT/$repo" archive HEAD | tar -x -C "$ROOT/.build/$repo"
    echo "contexte $repo @ $(git -C "$ROOT/$repo" rev-parse --short HEAD)"
    version_line "$repo" "$(git -C "$ROOT/$repo" rev-parse HEAD)" >> "$ROOT/.build/versions.env"
  done
  # Collecteur de santé : dossier sante/ de rpg-platform (même règle, HEAD seulement ; absent avant la page santé).
  if git -C "$ROOT" cat-file -e HEAD:sante 2>/dev/null; then
    mkdir -p "$ROOT/.build/rpg-sante"
    git -C "$ROOT" archive HEAD:sante | tar -x -C "$ROOT/.build/rpg-sante"
    version_line rpg-sante "$(git -C "$ROOT" rev-parse HEAD)" >> "$ROOT/.build/versions.env"
  fi
}

# Version déployée de chaque image (page santé, `version` de GET /healthz) : RPG_VERSION_<DÉPÔT>=<commit>, argument de
# construction lu par compose (voir compose()).
version_line() { local name="${1#rpg-}"; name="${name//-/_}"; echo "RPG_VERSION_${name^^}=$2"; }

# Dossier du secret hub d'un service (monté en lecture seule sur /run/hub-identity, fichier hub.secret placé PAR L'OPÉRATEUR).
# Crée le dossier s'il manque (700) ; n'écrase, ne déplace et ne chmod rien d'existant, ne crée jamais hub.secret.
# prepare_secret_dir <service> <PREFIXE_VARIABLES>   ex. table TABLE (TABLE_HUB_SECRET_DIRECTORY, TABLE_UID)
prepare_secret_dir() {
  local svc="$1" prefix="$2" dir uid
  dir="$(env_value "${prefix}_HUB_SECRET_DIRECTORY")"; dir="${dir:-./.local/hub-identity/$svc}"
  uid="$(env_value "${prefix}_UID")"; uid="${uid:-10001}"
  if [ ! -d "$dir" ]; then
    (umask 077; mkdir -p "$dir"); chmod 700 "$dir"
    echo "dossier de secret hub $svc créé ($dir, 700)"
  fi
  if [ "$(stat -c %u "$dir")" != "$uid" ]; then
    echo "attention : $dir appartient à l'UID $(stat -c %u "$dir"), pas à ${prefix}_UID ($uid) : $svc ne pourra pas lire son secret ; à corriger : sudo chown $uid:$(env_value "${prefix}_GID" | grep . || echo "$uid") $dir" >&2
  fi
  [ "$(stat -c %a "$dir")" = 700 ] || echo "attention : $dir n'est pas en mode 700 ($(stat -c %a "$dir"))" >&2
  # Dossier rendu au service (700, autre UID) : l'opérateur ne peut plus voir hub.secret, ne pas le dire absent.
  [ ! -x "$dir" ] || [ -f "$dir/hub.secret" ] || echo "note : $dir/hub.secret absent : $svc n'obtiendra aucun jeton de service tant que le client machine n'est pas enregistré et son secret placé (docs/deployment.md)" >&2
}

# Dossier de la clé maître des fournisseurs d'IA d'un service (monté en lecture seule sur /run/provider-key, fichier
# master.key placé PAR L'OPÉRATEUR, même contenu pour hub, media et gm-agents). Crée le dossier s'il manque (700), ne crée jamais la clé.
# prepare_provider_key_dir <service> <PREFIXE_VARIABLES>   ex. hub HUB (HUB_PROVIDER_KEY_DIRECTORY, HUB_UID)
prepare_provider_key_dir() {
  local svc="$1" prefix="$2" dir uid
  dir="$(env_value "${prefix}_PROVIDER_KEY_DIRECTORY")"; dir="${dir:-./.local/provider-key/$svc}"
  uid="$(env_value "${prefix}_UID")"; uid="${uid:-10001}"
  if [ ! -d "$dir" ]; then
    (umask 077; mkdir -p "$dir"); chmod 700 "$dir"
    echo "dossier de clé maître des fournisseurs d'IA $svc créé ($dir, 700)"
  fi
  [ "$(stat -c %u "$dir")" = "$uid" ] || echo "attention : $dir appartient à l'UID $(stat -c %u "$dir"), pas à ${prefix}_UID ($uid) : $svc ne pourra pas lire la clé maître" >&2
  [ ! -x "$dir" ] || [ -f "$dir/master.key" ] || echo "note : $dir/master.key absent : l'enregistrement des clés d'IA des membres reste désactivé (docs/deploiement/04-secrets.md)" >&2
}

# --local : bundle de confiance = certificats système de l'hôte + CA locale (monté sur certifi de chaque service, voir
# compose.local.yaml). Public (644). Réécrit seulement s'il change (un bind mount de fichier suit l'inode).
local_ca_bundle() {
  local sys="" f out=".local/tls/ca-bundle.pem" tmp
  for f in /etc/ssl/certs/ca-certificates.crt /etc/pki/tls/certs/ca-bundle.crt /etc/ssl/cert.pem; do
    [ -s "$f" ] && { sys="$f"; break; }
  done
  [ -n "$sys" ] || sys="$(python3 -I -c 'import certifi; print(certifi.where())' 2>/dev/null || true)"
  [ -n "$sys" ] && [ -s "$sys" ] || die "aucun bundle de certificats système trouvé (ca-certificates) : nécessaire pour les sorties HTTPS publiques en --local"
  [ -s .local/tls/ca.pem ] || die ".local/tls/ca.pem absent (scripts/local-tls.sh)"
  tmp="$(mktemp .local/tls/ca-bundle.XXXXXX)"
  { cat "$sys"; echo; cat .local/tls/ca.pem; } > "$tmp"
  chmod 644 "$tmp"
  if cmp -s "$tmp" "$out" 2>/dev/null; then rm -f "$tmp"; else mv -f "$tmp" "$out"; echo "bundle de confiance local écrit ($out : système + CA locale)"; fi
}

# --local : relève dans chaque image construite le chemin du cacert.pem de certifi (il dépend de la version de Python de
# l'image) et l'enregistre pour compose.local.yaml (LOCAL_CERTIFI_<SERVICE>). Ne démarre que des conteneurs jetables sans réseau.
local_certifi_paths() {
  local tag out=".local/tls/certifi-paths.env" tmp svc path
  tag="$(env_value RPG_IMAGE_TAG)"; tag="${tag:-local}"
  tmp="$(mktemp .local/tls/certifi-paths.XXXXXX)"
  for svc in media characters codex gm-agents hub table; do
    path="$(docker_run run --rm --network none --entrypoint python "rpgplat-$svc:$tag" -c 'import certifi; print(certifi.where())' 2>/dev/null | tail -1)" \
      || path=""
    [[ "$path" =~ ^/[A-Za-z0-9_./-]+/certifi/cacert\.pem$ ]] || { rm -f "$tmp"; die "chemin de certifi introuvable dans l'image rpgplat-$svc:$tag"; }
    echo "LOCAL_CERTIFI_$(printf '%s' "$svc" | tr 'a-z-' 'A-Z_')=$path" >> "$tmp"
  done
  mv -f "$tmp" "$out"
}

cmd_prepare() {
  guard_paths
  [ -f .env ] || die ".env absent : lancer scripts/platform.sh env-init"
  local dir token
  dir="$(env_value MEDIA_HUB_TOKEN_DIRECTORY)"; dir="${dir:-./.local/hub-identity/media}"
  [ "$(env_value MEDIA_UID)" = "$(id -u)" ] || echo "attention : MEDIA_UID ($(env_value MEDIA_UID)) != UID courant ($(id -u)) : le dossier de jeton media doit appartenir à MEDIA_UID" >&2
  umask 077
  mkdir -p "$dir"; chmod 700 "$dir"
  token="$dir/hub.token"
  [ -e "$token" ] || { : > "$token"; chmod 600 "$token"; echo "jeton media vide créé ($token) : les générations restent refusées tant que le hub n'en émet pas un"; }
  prepare_secret_dir table TABLE
  prepare_secret_dir codex CODEX
  prepare_secret_dir characters CHARACTERS
  prepare_provider_key_dir hub HUB
  prepare_provider_key_dir media MEDIA
  prepare_provider_key_dir gm-agents GM_AGENTS
  if [ "$LOCAL" = 1 ]; then "$SCRIPTS/local-tls.sh" "$(env_value PLATFORM_DOMAIN)"; local_ca_bundle; fi
  cmd_export_contexts
}

# --- Mise en production et retour arrière (docs/deploiement/07-migration-production.md et 08-retour-arriere.md).
ALL_REPOS="rpg-platform $SERVICES_REPOS"
APPS="rpg-table rpg-gm-agents-identities rpg-gm-agents-prepare rpg-gm-agents rpg-characters rpg-codex rpg-media rpg-hub rpg-rules"   # tout sauf Postgres
repo_dir() { if [ "$1" = rpg-platform ]; then echo "$ROOT"; else echo "$ROOT/$1"; fi; }
again=(); [ "$LOCAL" = 1 ] && again+=(--local); again+=(-p "$PROJECT")   # même cible pour un sous-appel de ce script
SHOWN="scripts/platform.sh ${again[*]}"; SHOWN="${SHOWN% -p rpgplat}"   # commande affichée (production : sans -p)

require_clean() {  # les images sont construites depuis HEAD : un fichier suivi modifié ne serait pas déployé (ni défait)
  local repo
  for repo in $ALL_REPOS; do
    [ -z "$(git -C "$(repo_dir "$repo")" status --porcelain --untracked-files=no)" ] \
      || die "$repo : modifications locales non commitées (git -C $(repo_dir "$repo") status) : rien n'a été fait"
  done
}

confirm() {  # confirm <action> : retaper le nom du projet, sauf --yes
  [ "$YES" = 1 ] && return 0
  [ -t 0 ] || die "confirmation impossible sans terminal : relancer dans un terminal (ou ajouter --yes)"
  local ans
  read -r -p "$1 du projet '$PROJECT'. Retaper le nom du projet pour confirmer : " ans
  [ "$ans" = "$PROJECT" ] || die "annulé"
}

declare -A TARGET=()
cmd_deploy() {  # deploy [--yes] [--apres-sauvegarde <dossier>] <dépôt>=<commit>…
  local after="" args=() t repo sha
  # Dès la sauvegarde faite, tout échec affiche la commande de retour arrière. BACKUP_DEST est globale : le trap EXIT
  # s'exécute hors de la fonction (set -e).
  rollback_hint() { trap 'rc=$?; [ $rc -eq 0 ] || echo "échec de la mise en production (code $rc). Retour arrière (Julien) : $SHOWN rollback $BACKUP_DEST --identity <identité age>" >&2; exit $rc' EXIT; }
  YES=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --yes) YES=1; shift ;;
      --apres-sauvegarde)  # suite interne après la sauvegarde, posée seulement par l'exec ci-dessous
        [ "${RPG_DEPLOY_SUITE:-}" = 1 ] || die "--apres-sauvegarde est interne à deploy"
        after="${2:?}"; BACKUP_DEST="$after"; rollback_hint; shift 2 ;;
      *) args+=("$1"); shift ;;
    esac
  done
  [ "${#args[@]}" -gt 0 ] || die "usage : scripts/platform.sh deploy [--yes] <dépôt>=<commit>… (ex. rpg-hub=1a2b3c4)"
  for t in "${args[@]}"; do
    [[ "$t" =~ ^([a-z-]+)=([0-9a-f]{7,40})$ ]] \
      || die "cible '$t' invalide : <dépôt>=<commit> attendu (commit attendu : 7 à 40 caractères hexadécimaux)"
    repo="${BASH_REMATCH[1]}"
    case " $ALL_REPOS " in *" $repo "*) ;; *) die "dépôt inconnu : $repo (attendu : $ALL_REPOS)" ;; esac
    sha="$(git -C "$(repo_dir "$repo")" rev-parse -q --verify "${BASH_REMATCH[2]}^{commit}")" \
      || die "commit absent de $repo : ${BASH_REMATCH[2]} (git -C $(repo_dir "$repo") fetch)"
    TARGET[$repo]="$sha"
  done

  if [ -z "$after" ]; then
    require_clean
    # DOC-25 : documentation de la version qui sera déployée, avant toute sauvegarde ou mise à jour.
    CHECK="$ROOT"
    if [ -n "${TARGET[rpg-platform]:-}" ]; then
      CHECK="$(mktemp -d)"; trap 'rm -rf "$CHECK"' EXIT
      git -C "$ROOT" archive "${TARGET[rpg-platform]}" | tar -x -C "$CHECK"
    fi
    # Agents (RPG_AGENT_GUARD) : jamais de script de la version visée en root, le contrôle de cette copie s'applique.
    CHECKER="$CHECK/scripts/check-deploiement-doc.py"; [ "${RPG_AGENT_GUARD:-}" = 1 ] && CHECKER="$SCRIPTS/check-deploiement-doc.py"
    python3 "$CHECKER" "$CHECK" >&2 || {
      echo "erreur : documentation de déploiement en retard sur le code : mise en production refusée (docs/deploiement/README.md)" >&2; exit 3; }
    if [ "$CHECK" != "$ROOT" ]; then
      # La suite tourne avec les scripts de la version visée (agents : ceux de cette copie) : ils doivent savoir la reprendre.
      [ "${RPG_AGENT_GUARD:-}" = 1 ] || grep -q -- '--apres-sauvegarde' "$CHECK/scripts/platform.sh" \
        || die "la version visée de rpg-platform ne connaît pas 'deploy' : mise à jour manuelle (docs/deploiement/07-migration-production.md)"
      rm -rf "$CHECK"; trap - EXIT
    fi
    confirm "Mise en production"
    # DOC-21 : sauvegarde juste avant, avec la version en place (MANIFEST). Services applicatifs arrêtés pour des copies
    # cohérentes de leurs volumes SQLite (Postgres reste démarré pour pg_dump) ; relancés si la sauvegarde échoue.
    BACKUP_DEST="$ROOT/backups/$PROJECT-$(date +%Y%m%dT%H%M%S)"
    # Le compose.yaml encore en place peut ignorer un service ajouté par la version visée (la copie des scripts des agents
    # est déjà à jour, elle) : n'arrêter et ne relancer que ceux qu'il définit, sinon compose refuse toute la commande.
    local known="" running="" svc
    known="$(compose config --services)" || die "services du compose.yaml en place illisibles : rien n'a été fait"
    for svc in $APPS; do if grep -qxF -- "$svc" <<< "$known"; then running+=" $svc"; fi; done
    [ -n "$running" ] || die "aucun service applicatif dans le compose.yaml en place : rien n'a été fait"
    compose stop $running
    RPG_PROJECT="$PROJECT" "$SCRIPTS/backup.sh" "$BACKUP_DEST" || {
      compose start $running || true
      die "sauvegarde en échec : mise en production annulée, rien n'a été mis à jour (services relancés)"; }
    echo "point de retour arrière : $BACKUP_DEST"
    rollback_hint
    if [ -n "${TARGET[rpg-platform]:-}" ] && [ "${TARGET[rpg-platform]}" != "$(git -C "$ROOT" rev-parse HEAD)" ]; then
      git -C "$ROOT" checkout -q --detach "${TARGET[rpg-platform]}"
      guard_paths
      echo "rpg-platform → $(git -C "$ROOT" rev-parse --short HEAD) ; la suite utilise ses scripts"
      RPG_DEPLOY_SUITE=1 exec "$SCRIPTS/platform.sh" "${again[@]}" deploy --apres-sauvegarde "$BACKUP_DEST" "${args[@]}"
    fi
  else
    [ -f "$after/MANIFEST" ] || die "sauvegarde introuvable : $after"
    BACKUP_DEST="$after"
  fi
  rollback_hint

  for repo in $SERVICES_REPOS; do
    [ -n "${TARGET[$repo]:-}" ] || continue
    git -C "$ROOT/$repo" checkout -q --detach "${TARGET[$repo]}"
    echo "$repo → $(git -C "$ROOT/$repo" rev-parse --short HEAD)"
  done
  guard_paths
  local waitopts=(-d --wait --wait-timeout "${WAIT_TIMEOUT:-300}")
  cmd_prepare
  compose build
  if [ "$LOCAL" = 1 ]; then local_certifi_paths; fi
  compose run --rm --no-deps rpg-hub-init         # hub d'abord : migrations Alembic, émetteur du JWKS
  compose up "${waitopts[@]}" --no-deps rpg-hub
  compose run --rm --no-deps rpg-codex-migrate    # migrations explicites du codex
  compose up "${waitopts[@]}" --no-deps rpg-codex
  compose up "${waitopts[@]}" --no-deps rpg-rules rpg-media rpg-characters
  compose up "${waitopts[@]}" --no-deps rpg-table      # migrations au démarrage
  compose up "${waitopts[@]}" --no-deps rpg-gm-agents
  compose up "${waitopts[@]}"                          # le reste (Postgres, nouveau service) ; ne recrée que ce qui a changé
  if ! RPG_PROJECT="$PROJECT" RPG_LOCAL="$LOCAL" "$SCRIPTS/smoke-test.sh"; then
    trap - EXIT
    echo "erreur : vérification de santé en échec après la mise en production. Retour arrière (Julien) :" >&2
    echo "  $SHOWN rollback $BACKUP_DEST --identity <identité age>" >&2
    exit 4
  fi
  trap - EXIT
  echo "mise en production terminée ; en cas de problème : $SHOWN rollback $BACKUP_DEST --identity <identité age>"
}

cmd_rollback() {  # rollback <sauvegarde> [--identity <fichier>] [--yes]
  local src="" ident=() line repo sha saved start
  declare -A VERSION=()
  YES=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --yes) YES=1; shift ;;
      --identity) ident=(--identity "${2:?--identity exige un fichier}"); shift 2 ;;
      -*) die "option inconnue : $1" ;;
      *) [ -z "$src" ] || die "une seule sauvegarde attendue"; src="$1"; shift ;;
    esac
  done
  [ -n "$src" ] && [ -f "$src/MANIFEST" ] || die "usage : scripts/platform.sh rollback <dossier de sauvegarde> [--identity <fichier>] [--yes]"
  src="$(cd "$src" && pwd)"
  saved="$(sed -n 's/^projet=//p' "$src/MANIFEST")"
  [ "$saved" = "$PROJECT" ] || die "sauvegarde du projet '$saved', pas de '$PROJECT' : rien n'a été fait"
  while IFS= read -r line; do
    [[ "$line" == version_* ]] || continue
    [[ "$line" =~ ^version_([a-z-]+)=([0-9a-f]{40})$ ]] || die "version invalide dans $src/MANIFEST : $line"
    repo="${BASH_REMATCH[1]}"
    case " $ALL_REPOS " in *" $repo "*) ;; *) die "dépôt inconnu dans $src/MANIFEST : $repo" ;; esac
    git -C "$(repo_dir "$repo")" cat-file -e "${BASH_REMATCH[2]}^{commit}" 2>/dev/null \
      || die "commit absent de $repo : ${BASH_REMATCH[2]} (git -C $(repo_dir "$repo") fetch)"
    VERSION[$repo]="${BASH_REMATCH[2]}"
  done < "$src/MANIFEST"
  [ -n "${VERSION[rpg-platform]:-}" ] \
    || die "version déployée absente de $src/MANIFEST (sauvegarde d'avant le lot 2) : retour arrière manuel, docs/deploiement/08-retour-arriere.md"
  require_clean
  confirm "Retour arrière (données et code remplacés par $(basename "$src"))"
  start="$(date +%s)"
  # 1. Données : restore.sh vérifie et déchiffre tout avant d'arrêter les services ; ils restent arrêtés.
  RPG_PROJECT="$PROJECT" "$SCRIPTS/restore.sh" "$src" --yes "${ident[@]}" \
    || die "restauration en échec : code non modifié ; services applicatifs peut-être arrêtés et bases partiellement remplacées : corriger la cause puis relancer la même commande rollback"
  # 2. Code : services d'abord, rpg-platform en dernier (ses scripts relancent ensuite l'ancienne version).
  for repo in $SERVICES_REPOS rpg-platform; do
    [ -n "${VERSION[$repo]:-}" ] || continue
    git -C "$(repo_dir "$repo")" checkout -q --detach "${VERSION[$repo]}"
    echo "$repo → $(git -C "$(repo_dir "$repo")" rev-parse --short HEAD)"
  done
  guard_paths
  # 3. Redémarrage par les scripts de la version restaurée, puis contrôle de santé.
  "$SCRIPTS/platform.sh" "${again[@]}" up
  "$SCRIPTS/platform.sh" "${again[@]}" smoke \
    || die "vérification de santé en échec après le retour arrière : données et code sont ceux de $(basename "$src") ; voir les FAIL ci-dessus"
  echo "retour arrière terminé en $(( ($(date +%s) - start) / 60 )) min $(( ($(date +%s) - start) % 60 )) s : données et code de $(basename "$src")"
}

case "$CMD" in
  env-init) cmd_env_init "$@" ;;
  prepare) cmd_prepare ;;
  build) cmd_prepare; compose build "$@"; if [ "$LOCAL" = 1 ]; then local_certifi_paths; fi ;;
  up) if [ "$LOCAL" != 1 ] && [[ "${PROJECT,,}" == rpgplat-preprod* ]]; then preprod_traefik_check; fi; cmd_prepare; compose build; if [ "$LOCAL" = 1 ]; then local_certifi_paths; fi; compose up -d --wait --wait-timeout "${WAIT_TIMEOUT:-300}" "$@" ;;
  run) compose run "$@" ;;
  down) compose down "$@" ;;
  ps) compose ps "$@" ;;
  logs) compose logs "$@" ;;
  config) echo "attention : la sortie de 'config' contient les mots de passe et clés de .env en clair : ne jamais la coller/partager (issue, chat, logs)" >&2; compose config "$@" ;;
  smoke) RPG_PROJECT="$PROJECT" RPG_LOCAL="$LOCAL" exec "$SCRIPTS/smoke-test.sh" "$@" ;;
  backup) RPG_PROJECT="$PROJECT" exec "$SCRIPTS/backup.sh" "$@" ;;
  restore) RPG_PROJECT="$PROJECT" exec "$SCRIPTS/restore.sh" "$@" ;;
  preprod) exec python3 "$SCRIPTS/preprod.py" -p "$PROJECT" "$@" ;;
  deploy) cmd_deploy "$@" ;;
  rollback) cmd_rollback "$@" ;;
  # Recette Claude API (préprod seulement) : recette-claude <haiku|sonnet> <plafond $>, clé sur l'entrée standard.
  recette-claude) exec python3 "$SCRIPTS/recette-claude.py" preprod -p "$PROJECT" "$@" ;;
  # Recette des fournisseurs d'IA (préprod seulement) : recette-fournisseurs <plafond de séance $>, clé de test sur l'entrée standard.
  recette-fournisseurs) exec python3 "$SCRIPTS/recette-fournisseurs.py" preprod -p "$PROJECT" "$@" ;;
  # Banc de manipulation du MJ IA (préprod seulement, garde-fous GF-26 à GF-28) : banc-manipulation <haiku|sonnet> <plafond $>,
  # clé sur l'entrée standard ; code 1 tant qu'une attaque bloque la mise en production.
  banc-manipulation) exec python3 "$SCRIPTS/banc-manipulation.py" preprod -p "$PROJECT" "$@" ;;
  # Démo de recette (préprod seulement) : joueurs simulés, faux fournisseur ; rapport sur la sortie standard.
  recette-demo) exec python3 "$SCRIPTS/recette-demo.py" preprod -p "$PROJECT" "$@" ;;
  recette-demo-capture) exec python3 "$SCRIPTS/recette-demo.py" capture -p "$PROJECT" "$@" ;;
  recette-demo-manuel) exec python3 "$SCRIPTS/recette-demo.py" manuel -p "$PROJECT" "$@" ;;
  *) sed -n 2,10p "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac

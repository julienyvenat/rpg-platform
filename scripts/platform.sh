#!/usr/bin/env bash
# Pilote le compose global de la plateforme.
#   scripts/platform.sh [--local] [-p <projet>] <commande> [args compose...]
# Commandes : env-init | prepare | build | up | down | ps | logs | config | smoke | backup | restore
#   --local : ajoute compose.local.yaml (Traefik de test sur 127.0.0.1:${LOCAL_HTTPS_PORT}, CA locale, réseau propre).
#   -p      : nom de projet compose (défaut rpgplat ; utiliser rpgplat-test pour un essai à côté d'une vraie pile).
# Rien ne publie, ne pousse ni ne touche aux conteneurs hors du projet nommé.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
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

SERVICES_REPOS="rpg-rules rpg-media rpg-characters rpg-codex rpg-gm-agents rpg-hub rpg-table"

die() { echo "erreur : $*" >&2; exit 1; }

docker_run() {  # docker direct, ou via `sg docker` si la session n'a pas (encore) le groupe
  if docker info >/dev/null 2>&1; then docker "$@"; else sg docker -c "$(printf '%q ' docker "$@")"; fi
}

env_value() { sed -n "s/^$1=//p" .env 2>/dev/null | tail -1; }

compose() {
  local files=(-f compose.yaml)
  [ "$LOCAL" = 1 ] && files+=(-f compose.local.yaml)
  # Surcharge opérateur facultative (hors git) : secrets montés, etc. (docs/deployment.md)
  [ -f compose.override.yaml ] && files+=(-f compose.override.yaml)
  RPG_CONTEXT_ROOT="$ROOT/.build" COMPOSE_PROJECT_NAME="$PROJECT" docker_run compose -p "$PROJECT" "${files[@]}" "$@"
}

gen_secret() { python3 -c 'import secrets; print(secrets.token_hex(24))'; }

cmd_env_init() {  # env-init [domaine]
  [ -e .env ] && die ".env existe déjà : non écrasé (supprimer ou renommer pour régénérer)"
  local domain="${1:-}"
  umask 077
  cp .env.example .env
  for var in POSTGRES_ADMIN_PASSWORD HUB_DB_PASSWORD TABLE_DB_PASSWORD CODEX_DB_PASSWORD MEDIA_DB_PASSWORD CHARACTERS_DB_PASSWORD GM_AGENTS_DB_PASSWORD; do
    sed -i "s/^$var=.*/$var=$(gen_secret)/" .env
  done
  sed -i "s/^MEDIA_UID=.*/MEDIA_UID=$(id -u)/; s/^MEDIA_GID=.*/MEDIA_GID=$(id -g)/" .env
  if [ "$LOCAL" = 1 ]; then
    domain="${domain:-jdr.test}"
    sed -i "s/^TRAEFIK_NETWORK=.*/TRAEFIK_NETWORK=$PROJECT-proxy/" .env
    # Essai local : valeurs factices non secrètes pour que gm-agents démarre en mode production (aucun appel LLM n'est émis).
    sed -i 's/^LLM_PROVIDER=.*/LLM_PROVIDER=openrouter/; s/^OPENROUTER_API_KEY=.*/OPENROUTER_API_KEY=local-test-not-a-key/; s/^MODEL_ROUTER=.*/MODEL_ROUTER=local\/test/; s/^MODEL_ARBITER=.*/MODEL_ARBITER=local\/test/; s/^MODEL_NARRATOR=.*/MODEL_NARRATOR=local\/test/; s/^MODEL_DIRECTOR=.*/MODEL_DIRECTOR=local\/test/; s/^MODEL_ARCHITECT=.*/MODEL_ARCHITECT=local\/test/' .env
    sed -i "s#^LLM_PRICES=.*#LLM_PRICES={\"local/test\": {\"input\": 0.0, \"output\": 0.0}}#" .env
  fi
  [ -n "$domain" ] && sed -i "s/^PLATFORM_DOMAIN=.*/PLATFORM_DOMAIN=$domain/" .env
  chmod 600 .env
  echo ".env créé (mode 600, secrets aléatoires, aucun affiché). Domaine : $(env_value PLATFORM_DOMAIN)"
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
  done
}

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
  [ -f "$dir/hub.secret" ] || echo "note : $dir/hub.secret absent : $svc n'obtiendra aucun jeton de service tant que le client machine n'est pas enregistré et son secret placé (docs/deployment.md)" >&2
}

cmd_prepare() {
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
  if [ "$LOCAL" = 1 ]; then "$ROOT/scripts/local-tls.sh" "$(env_value PLATFORM_DOMAIN)"; fi
  cmd_export_contexts
}

case "$CMD" in
  env-init) cmd_env_init "$@" ;;
  prepare) cmd_prepare ;;
  build) cmd_prepare; compose build "$@" ;;
  up) cmd_prepare; compose build; compose up -d --wait --wait-timeout "${WAIT_TIMEOUT:-300}" "$@" ;;
  down) compose down "$@" ;;
  ps) compose ps "$@" ;;
  logs) compose logs "$@" ;;
  config) echo "attention : la sortie de 'config' contient les mots de passe et clés de .env en clair : ne jamais la coller/partager (issue, chat, logs)" >&2; compose config "$@" ;;
  smoke) RPG_PROJECT="$PROJECT" RPG_LOCAL="$LOCAL" exec "$ROOT/scripts/smoke-test.sh" "$@" ;;
  backup) RPG_PROJECT="$PROJECT" exec "$ROOT/scripts/backup.sh" "$@" ;;
  restore) RPG_PROJECT="$PROJECT" exec "$ROOT/scripts/restore.sh" "$@" ;;
  *) sed -n 2,7p "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac

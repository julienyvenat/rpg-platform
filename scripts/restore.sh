#!/usr/bin/env bash
# Restauration depuis une sauvegarde CHIFFRÉE de scripts/backup.sh. DESTRUCTIF : remplace le contenu des bases et des volumes.
#   scripts/platform.sh [-p projet] restore <dossier-de-sauvegarde> [--yes] [--identity <fichier-identité-age>]
# Identité privée age : option --identity ou variable RESTORE_AGE_IDENTITY. Elle doit être HORS du dépôt et HORS de la sauvegarde,
# en mode 600/400 (jamais sur le NAS en dehors du moment de la restauration).
# Déroulé : 1) somme de contrôle des fichiers chiffrés, 2) déchiffrement COMPLET vers un espace temporaire 700 (RPG_RESTORE_TMPDIR,
# défaut $XDG_RUNTIME_DIR sinon /tmp), supprimé en sortie quoi qu'il arrive, 3) validation des archives (pas de chemin absolu ni de « .. », aucun lien, propriétaire = UID du
# service, aucun bit setuid/setgid/sticky) -- tout cela AVANT toute action destructive, 4) arrêt des services applicatifs du projet (pas
# Postgres), bases supprimées puis recréées par 10-roles.sh et remplies, puis volumes remplacés. Les services restent
# arrêtés : relancer up puis smoke.
set -euo pipefail

# Scripts (cette copie) et dossier de travail : RPG_PLATFORM_ROOT les sépare pour la commande restreinte des agents de
# déploiement, qui lance sa propre copie des scripts sur $PREPROD (docs/deploiement/agents/acces.md).
SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${RPG_PLATFORM_ROOT:-$SCRIPTS/..}" && pwd)"
PROJECT="${RPG_PROJECT:-rpgplat}"
if ! docker info >/dev/null 2>&1 && [ -z "${RPG_SG:-}" ]; then
  export RPG_SG=1; exec sg docker -c "$(printf '%q ' "$0" "$@")"
fi
die() { echo "erreur : $*" >&2; exit 1; }
env_value() { python3 "$SCRIPTS/env-value.py" "$1"; }

SRC=""; YES=""; IDENT="${RESTORE_AGE_IDENTITY:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --yes) YES=--yes; shift ;;
    --identity) IDENT="${2:?--identity exige un fichier}"; shift 2 ;;
    -*) die "option inconnue : $1" ;;
    *) [ -z "$SRC" ] || die "un seul dossier de sauvegarde attendu"; SRC="$1"; shift ;;
  esac
done
[ -d "$SRC" ] && [ -f "$SRC/SHA256SUMS" ] || die "usage : restore <dossier-de-sauvegarde> [--yes] [--identity <fichier>]"
SRC="$(cd "$SRC" && pwd)"

AGE="${AGE_BIN:-$(command -v age || true)}"
[ -z "$AGE" ] && [ -x "$HOME/go/bin/age" ] && AGE="$HOME/go/bin/age"
[ -n "$AGE" ] && [ -x "$AGE" ] || die "age introuvable (voir docs/deployment.md)"

[ -n "$IDENT" ] && [ -f "$IDENT" ] || die "identité age absente : --identity <fichier> ou RESTORE_AGE_IDENTITY"
IDENT="$(readlink -f "$IDENT")"
case "$IDENT" in
  "$ROOT"/*) die "l'identité age ne doit pas se trouver dans le dépôt ($ROOT)" ;;
  "$SRC"/*) die "l'identité age ne doit pas se trouver dans la sauvegarde" ;;
esac
[ "$(stat -c %a "$IDENT")" = 600 ] || [ "$(stat -c %a "$IDENT")" = 400 ] || die "l'identité doit être en mode 600 ou 400"
grep -q 'AGE-SECRET-KEY' "$IDENT" || die "$IDENT ne contient pas d'identité age"

# --- Noms de fichiers : liste blanche stricte (aucun nom du dossier de sauvegarde n'est jamais interprété par un shell).
DB_ALLOWED="hub table codex media characters gm_agents"
VOL_ALLOWED="hub_data rules_data media_data characters_data codex_data gm_agents_data table_data"
in_list() { case " $2 " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }
DBS=(); VOLS=()
shopt -s nullglob
for f in "$SRC"/db/*; do
  n="$(basename "$f")"; [[ "$n" =~ ^([a-z_]+)\.dump\.age$ ]] || die "nom de fichier inattendu : db/$n"
  in_list "${BASH_REMATCH[1]}" "$DB_ALLOWED" || die "base inconnue : ${BASH_REMATCH[1]}"; DBS+=("${BASH_REMATCH[1]}")
done
for f in "$SRC"/volumes/*; do
  n="$(basename "$f")"; [[ "$n" =~ ^([a-z_]+)\.tar\.age$ ]] || die "nom de fichier inattendu : volumes/$n"
  in_list "${BASH_REMATCH[1]}" "$VOL_ALLOWED" || die "volume inconnu : ${BASH_REMATCH[1]}"; VOLS+=("${BASH_REMATCH[1]}")
done
shopt -u nullglob
[ "${#DBS[@]}" -gt 0 ] || die "aucune base dans la sauvegarde"
# Tout fichier présent doit figurer dans SHA256SUMS (et inversement) ; puis vérification des sommes.
while IFS= read -r rel; do
  grep -qF "  $rel" "$SRC/SHA256SUMS" || die "fichier absent de SHA256SUMS : $rel"
done < <(cd "$SRC" && find db volumes -type f | sort)
( cd "$SRC" && sha256sum -c --quiet SHA256SUMS ) || die "sommes de contrôle invalides, restauration annulée"
echo "Sommes de contrôle OK (${#DBS[@]} bases, ${#VOLS[@]} volumes)."

# --- Espace temporaire privé, nettoyé quoi qu'il arrive.
TMPBASE="${RPG_RESTORE_TMPDIR:-${XDG_RUNTIME_DIR:-/tmp}}"
[ -d "$TMPBASE" ] && [ -w "$TMPBASE" ] || die "espace temporaire inutilisable : $TMPBASE"
WORK="$(umask 077; mktemp -d "$TMPBASE/rpg-restore.XXXXXXXX")"
chmod 700 "$WORK"
trap 'rm -rf "$WORK"' EXIT
umask 077

for db in "${DBS[@]}"; do
  "$AGE" -d -i "$IDENT" -o "$WORK/$db.dump" "$SRC/db/$db.dump.age" || die "déchiffrement impossible : db/$db"
done
for vol in "${VOLS[@]}"; do
  "$AGE" -d -i "$IDENT" -o "$WORK/$vol.tar" "$SRC/volumes/$vol.tar.age" || die "déchiffrement impossible : volumes/$vol"
  # Match the operator's build UID/GID, including custom non-root owners.
  prefix="${vol%_data}"; prefix="${prefix^^}"
  owner_uid="$(env_value "${prefix}_UID")"; owner_uid="${owner_uid:-10001}"
  owner_gid="$(env_value "${prefix}_GID")"; owner_gid="${owner_gid:-10001}"
  [[ "$owner_uid" =~ ^[1-9][0-9]*$ ]] && [[ "$owner_gid" =~ ^[1-9][0-9]*$ ]] \
    || die "UID/GID non root numériques requis pour $vol"
  python3 -I - "$WORK/$vol.tar" "$owner_uid" "$owner_gid" <<'PY' || die "archive $vol refusée (contenu dangereux)"
import sys, tarfile
uid, gid = int(sys.argv[2]), int(sys.argv[3])
with tarfile.open(sys.argv[1]) as t:
    for m in t:
        n = m.name
        if n.startswith('/') or '..' in n.split('/') or '\0' in n:
            sys.exit('chemin dangereux : %r' % n)
        # Liens refusés (backup.sh n'en produit pas ; la cible d'un lien dur est relative à la racine de l'archive).
        if not (m.isfile() or m.isdir()):
            sys.exit('type de membre refusé (liens et fichiers spéciaux interdits) : %r' % n)
        if m.uid != uid or m.gid != gid:
            sys.exit('propriétaire refusé %d:%d (attendu %d:%d) : %r' % (m.uid, m.gid, uid, gid, n))
        if m.mode & 0o7000:
            sys.exit('bit setuid/setgid/sticky refusé (%o) : %r' % (m.mode, n))
PY
done
echo "Déchiffrement et validation OK (rien n'a encore été modifié)."

if [ "$YES" != "--yes" ]; then
  echo "Ceci REMPLACE toutes les bases et volumes du projet '$PROJECT' par $SRC."
  read -r -p "Retaper le nom du projet pour confirmer : " ans
  [ "$ans" = "$PROJECT" ] || { echo "annulé"; exit 1; }
fi

by_label() { docker ps -aq --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=$1" | head -1; }
PG="$(by_label rpg-postgres)"
[ -n "$PG" ] && [ "$(docker inspect -f '{{.State.Running}}' "$PG")" = true ] || die "démarrer Postgres d'abord (scripts/platform.sh up)"
IMAGE="$(docker inspect -f '{{.Config.Image}}' "$PG")"
# Chaque base est recréée par le script d'initialisation monté dans Postgres : vérifié avant toute action destructive.
docker exec "$PG" test -f /docker-entrypoint-initdb.d/10-roles.sh \
  || die "/docker-entrypoint-initdb.d/10-roles.sh absent du conteneur Postgres (POSTGRES_INIT_DIRECTORY) : rien n'a été modifié"

for s in rpg-table rpg-gm-agents-identities rpg-gm-agents-prepare rpg-gm-agents rpg-characters rpg-codex rpg-media rpg-hub rpg-rules; do
  c="$(by_label "$s")"; if [ -n "$c" ]; then docker stop "$c" >/dev/null; echo "arrêté : $s"; fi
done

for db in "${DBS[@]}"; do
  # Base supprimée puis recréée vide par 10-roles.sh (propriétaire, droits, extensions) : pg_restore --clean ne supprime que
  # les objets de la sauvegarde, et une table ajoutée depuis (migration) bloquait la suppression de ses dépendances (YVE-280).
  # Scripts constants ; le nom de base (liste blanche) est un argument positionnel.
  docker exec -i "$PG" sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -X -q -v ON_ERROR_STOP=1 -h 127.0.0.1 -U rpg_admin -d postgres -v db="$1"' sh "$db" \
    <<<"SELECT format('DROP DATABASE IF EXISTS %I WITH (FORCE)', :'db') \gexec"
  docker exec "$PG" sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" PGHOST=127.0.0.1 exec bash /docker-entrypoint-initdb.d/10-roles.sh' >/dev/null
  # Propriétaires et droits des objets viennent du dump (les rôles existent déjà via l'init).
  docker exec -i "$PG" sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" exec pg_restore -h 127.0.0.1 -U rpg_admin -d "$1" --clean --if-exists --exit-on-error' sh "$db" < "$WORK/$db.dump"
  echo "base $db restaurée"
done

for vol in "${VOLS[@]}"; do
  full="${PROJECT}_${vol}"
  docker volume inspect "$full" >/dev/null 2>&1 || docker volume create "$full" >/dev/null
  # Propriétaires numériques conservés (les services tournent en UID non root) : d'où CHOWN/FOWNER, sans --no-same-owner.
  # Capacités réduites au strict nécessaire, sans réseau, racine du conteneur en lecture seule.
  docker run --rm -i --network none --read-only --cap-drop ALL --cap-add CHOWN --cap-add FOWNER --cap-add DAC_OVERRIDE \
    --security-opt no-new-privileges --entrypoint sh -v "$full":/v "$IMAGE" \
    -c 'find /v -mindepth 1 -delete && tar -C /v --numeric-owner -p -xf -' < "$WORK/$vol.tar"
  echo "volume $vol restauré"
done
echo "Terminé. Relancer : scripts/platform.sh up && scripts/platform.sh smoke"

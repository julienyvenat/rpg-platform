#!/usr/bin/env bash
# Sauvegarde CHIFFRÉE de la plateforme : pg_dump (format custom) de chaque base + archive tar de chaque volume de données,
# chiffrés à la volée avec age (clé publique) : AUCUN fichier en clair n'est jamais écrit sur le disque.
#   scripts/platform.sh [-p projet] backup [dossier-destination]      (défaut : ./backups/<projet>-<horodatage>)
# MANIFEST : projet, date, image Postgres et version déployée (version_<dépôt>=<commit>, lue par `platform.sh rollback`).
# Destinataire(s) : BACKUP_AGE_RECIPIENT (age1...) dans l'environnement ou .env, ou BACKUP_AGE_RECIPIENTS_FILE (un par ligne).
# Sans destinataire valide, le script REFUSE de sauvegarder (hub_data contient les clés privées JWT et la clé de chiffrement des
# secrets du hub : jamais en clair). La clé privée (identité) ne doit pas se trouver sur le NAS, ni dans le dépôt, ni dans backups/.
# La pile peut tourner pendant la sauvegarde (pg_dump est cohérent par base ; les volumes sont lus en lecture seule).
# Volumes (dont les bases SQLite de media, characters, gm-agents, table) : les services démarrés qui ont le volume monté
# sont figés (docker pause) le temps de son archive, puis relancés : copie cohérente, et tar ne voit aucun fichier changer.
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

AGE="${AGE_BIN:-$(command -v age || true)}"
[ -z "$AGE" ] && [ -x "$HOME/go/bin/age" ] && AGE="$HOME/go/bin/age"
[ -n "$AGE" ] && [ -x "$AGE" ] || die "age introuvable (apt install age, ou go install filippo.io/age/cmd/age@latest ; voir docs/deployment.md)"

# --- Destinataires age (clés publiques uniquement) -> tableau d'options -r
RECIP_RE='^age1[a-z0-9]{50,}$'
RECIPS=()
rec="${BACKUP_AGE_RECIPIENT:-$(env_value BACKUP_AGE_RECIPIENT)}"
[ -n "$rec" ] && RECIPS+=("$rec")
rf="${BACKUP_AGE_RECIPIENTS_FILE:-$(env_value BACKUP_AGE_RECIPIENTS_FILE)}"
if [ -n "$rf" ]; then
  [ -f "$rf" ] || die "BACKUP_AGE_RECIPIENTS_FILE introuvable : $rf"
  grep -q 'AGE-SECRET-KEY' "$rf" && die "$rf contient une clé PRIVÉE : n'y mettre que des clés publiques (age1...)"
  while IFS= read -r line; do
    line="${line%%#*}"; line="${line//[[:space:]]/}"
    [ -n "$line" ] && RECIPS+=("$line")
  done < "$rf"
fi
[ "${#RECIPS[@]}" -gt 0 ] || die "aucun destinataire age : définir BACKUP_AGE_RECIPIENT (age1...) ou BACKUP_AGE_RECIPIENTS_FILE. Sauvegarde en clair refusée."
AGE_ARGS=()
for r in "${RECIPS[@]}"; do
  [[ "$r" =~ $RECIP_RE ]] || die "destinataire age invalide (attendu une clé publique age1...)"
  AGE_ARGS+=(-r "$r")
done

umask 077
STAMP="$(date +%Y%m%dT%H%M%S)"
DEST="${1:-$ROOT/backups/$PROJECT-$STAMP}"
[ ! -e "$DEST" ] || die "$DEST existe déjà"
mkdir -p "$DEST/db" "$DEST/volumes"; chmod 700 "$DEST"
# Page santé (SA-11) : date, succès ou échec et taille de la sauvegarde, notés dans le collecteur rpg-sante s'il tourne.
# Ne change jamais le résultat de la sauvegarde.
note_sante() {
  local c
  c="$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=rpg-sante" --filter status=running 2>/dev/null | head -1 || true)"
  [ -n "$c" ] && docker exec "$c" python -m rpg_sante backup "$@" >/dev/null 2>&1 || true
}
# Services figés pendant l'archive d'un volume : relancés aussi quand la sauvegarde échoue.
PAUSED=()
trap 'rc=$?; [ ${#PAUSED[@]} -eq 0 ] || docker unpause "${PAUSED[@]}" >/dev/null || true
      [ $rc -eq 0 ] || { echo "échec : sauvegarde partielle supprimée ($DEST)" >&2; rm -rf "$DEST"; note_sante failed; }' EXIT

PG="$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=rpg-postgres" --filter status=running | head -1)"
[ -n "$PG" ] || die "rpg-postgres n'est pas démarré (projet $PROJECT)"
IMAGE="$(docker inspect -f '{{.Config.Image}}' "$PG")"   # image déjà présente : sert aussi à lire les volumes (aucun pull)

DBS="hub table codex media characters gm_agents"
for db in $DBS; do
  # Mot de passe admin lu DANS le conteneur ; nom de base passé en argument positionnel (jamais interpolé dans le script).
  # Flux : pg_dump -> age -> fichier. pipefail : un pg_dump en échec fait échouer la sauvegarde.
  docker exec "$PG" sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" exec pg_dump -h 127.0.0.1 -U rpg_admin -Fc "$1"' sh "$db" \
    | "$AGE" "${AGE_ARGS[@]}" -o "$DEST/db/$db.dump.age"
  chmod 600 "$DEST/db/$db.dump.age"
  [ -s "$DEST/db/$db.dump.age" ] || die "sauvegarde vide pour $db"
  echo "base $db : $(stat -c %s "$DEST/db/$db.dump.age") octets (chiffré)"
done

for vol in hub_data rules_data media_data characters_data codex_data gm_agents_data table_data; do
  full="${PROJECT}_${vol}"
  docker volume inspect "$full" >/dev/null 2>&1 || { echo "volume $full absent : ignoré"; continue; }
  # Un service qui écrit pendant l'archive la ferait échouer (« file changed as we read it », YVE-493) ou incohérente.
  ids="$(docker ps -q --filter "volume=$full" --filter status=running)"   # docker ps en échec : sauvegarde en échec
  [ -z "$ids" ] || mapfile -t PAUSED <<< "$ids"
  [ ${#PAUSED[@]} -eq 0 ] || docker pause "${PAUSED[@]}" >/dev/null
  # Lecture seule, sans réseau, sans capacité sauf contournement des droits de lecture ; flux tar -> age -> fichier.
  docker run --rm --network none --read-only --cap-drop ALL --cap-add DAC_READ_SEARCH --cap-add DAC_OVERRIDE \
    --security-opt no-new-privileges --entrypoint tar -v "$full":/v:ro "$IMAGE" -C /v --numeric-owner -cf - . \
    | "$AGE" "${AGE_ARGS[@]}" -o "$DEST/volumes/$vol.tar.age"
  [ ${#PAUSED[@]} -eq 0 ] || docker unpause "${PAUSED[@]}" >/dev/null
  PAUSED=()
  chmod 600 "$DEST/volumes/$vol.tar.age"
  echo "volume $vol : $(stat -c %s "$DEST/volumes/$vol.tar.age") octets (chiffré)"
done
# (postgres_data n'est volontairement pas archivé : les dumps font foi ; copier un répertoire de données à chaud n'est pas fiable.)

# Garde-fou : aucun fichier en clair ne doit exister dans la sauvegarde.
if find "$DEST" -type f ! -name '*.age' | grep -q .; then die "fichier non chiffré détecté dans $DEST"; fi

( cd "$DEST" && find db volumes -type f | sort | xargs sha256sum > SHA256SUMS )
{ echo "projet=$PROJECT"; echo "date=$STAMP"; echo "image_postgres=$IMAGE"; echo "chiffrement=age"
  # Version déployée (commit de chaque dépôt, celui que `up` construit) : `platform.sh rollback` y ramène le code.
  for repo in rpg-platform rpg-rules rpg-media rpg-characters rpg-codex rpg-gm-agents rpg-hub rpg-table; do
    dir="$ROOT"; [ "$repo" = rpg-platform ] || dir="$ROOT/$repo"
    if [ -e "$dir/.git" ]; then echo "version_$repo=$(git -C "$dir" rev-parse HEAD)"; fi
  done; } > "$DEST/MANIFEST"
chmod 600 "$DEST/SHA256SUMS" "$DEST/MANIFEST"
note_sante ok "$(du -sb "$DEST" | cut -f1)"
echo "Sauvegarde chiffrée : $DEST ($(du -sh "$DEST" | cut -f1)). Seule l'identité age privée (hors NAS) permet de la lire."

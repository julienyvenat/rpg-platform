#!/usr/bin/env bash
# Sauvegarde de la plateforme : pg_dump (format custom) de chaque base + archive tar de chaque volume de données.
#   scripts/platform.sh [-p projet] backup [dossier-destination]      (défaut : ./backups/<horodatage>)
# La pile peut tourner pendant la sauvegarde (pg_dump est cohérent par base ; les volumes sont lus en lecture seule).
# ATTENTION : hub_data contient les clés privées de signature JWT et le chiffrement des secrets du hub : le dossier produit
# est secret (mode 700/600). Le copier hors NAS uniquement chiffré (age, gpg, restic...).
# Cohérence des volumes SQLite (media, characters, gm-agents, table) : pour une copie strictement cohérente, arrêter les
# services applicatifs avant (scripts/platform.sh down ; le volume postgres n'est pas concerné car sauvegardé via pg_dump).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT="${RPG_PROJECT:-rpgplat}"
if ! docker info >/dev/null 2>&1 && [ -z "${RPG_SG:-}" ]; then
  export RPG_SG=1; exec sg docker -c "$(printf '%q ' "$0" "$@")"
fi
umask 077
STAMP="$(date +%Y%m%dT%H%M%S)"
DEST="${1:-$ROOT/backups/$PROJECT-$STAMP}"
[ ! -e "$DEST" ] || { echo "erreur : $DEST existe déjà" >&2; exit 1; }
mkdir -p "$DEST/db" "$DEST/volumes"; chmod 700 "$DEST"

PG="$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=rpg-postgres" --filter status=running | head -1)"
[ -n "$PG" ] || { echo "erreur : rpg-postgres n'est pas démarré (projet $PROJECT)" >&2; exit 1; }
IMAGE="$(docker inspect -f '{{.Config.Image}}' "$PG")"   # image déjà présente : sert aussi à lire les volumes (aucun pull)

DBS="hub table codex media characters gm_agents"
for db in $DBS; do
  # Mot de passe admin lu DANS le conteneur : jamais sur une ligne de commande ni dans l'environnement de l'hôte.
  docker exec "$PG" bash -c "PGPASSWORD=\"\$POSTGRES_PASSWORD\" pg_dump -h 127.0.0.1 -U rpg_admin -Fc '$db'" > "$DEST/db/$db.dump"
  chmod 600 "$DEST/db/$db.dump"
  [ -s "$DEST/db/$db.dump" ] || { echo "erreur : dump vide pour $db" >&2; exit 1; }
  echo "base $db : $(stat -c %s "$DEST/db/$db.dump") octets"
done

for vol in hub_data media_data characters_data codex_data gm_agents_data table_data; do
  full="${PROJECT}_${vol}"
  docker volume inspect "$full" >/dev/null 2>&1 || { echo "volume $full absent : ignoré"; continue; }
  # Lecture seule, sans réseau, archive écrite par l'hôte (propriétaire = vous).
  docker run --rm --network none --entrypoint tar -v "$full":/v:ro "$IMAGE" -C /v --numeric-owner -cf - . > "$DEST/volumes/$vol.tar"
  chmod 600 "$DEST/volumes/$vol.tar"
  echo "volume $vol : $(stat -c %s "$DEST/volumes/$vol.tar") octets"
done
# (postgres_data n'est volontairement pas archivé : les dumps font foi ; copier un répertoire de données à chaud n'est pas fiable.)

( cd "$DEST" && find db volumes -type f | sort | xargs sha256sum > SHA256SUMS )
{ echo "projet=$PROJECT"; echo "date=$STAMP"; echo "image_postgres=$IMAGE"; } > "$DEST/MANIFEST"
chmod 600 "$DEST/SHA256SUMS" "$DEST/MANIFEST"
echo "Sauvegarde : $DEST ($(du -sh "$DEST" | cut -f1)) - contient les clés privées du hub : à protéger."

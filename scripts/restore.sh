#!/usr/bin/env bash
# Restauration depuis une sauvegarde de scripts/backup.sh. DESTRUCTIF : remplace le contenu des bases et des volumes.
#   scripts/platform.sh [-p projet] restore <dossier-de-sauvegarde> [--yes]
# Sans --yes, demande de retaper le nom du projet. Arrête les services applicatifs du projet (pas Postgres) puis les
# laisse arrêtés : relancer ensuite scripts/platform.sh up (puis smoke). Ne touche à aucun autre projet.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT="${RPG_PROJECT:-rpgplat}"
if ! docker info >/dev/null 2>&1 && [ -z "${RPG_SG:-}" ]; then
  export RPG_SG=1; exec sg docker -c "$(printf '%q ' "$0" "$@")"
fi
SRC="${1:-}"; YES="${2:-}"
[ -d "$SRC" ] && [ -f "$SRC/SHA256SUMS" ] || { echo "usage : restore <dossier-de-sauvegarde> [--yes]" >&2; exit 1; }
SRC="$(cd "$SRC" && pwd)"
( cd "$SRC" && sha256sum -c --quiet SHA256SUMS ) || { echo "erreur : sommes de contrôle invalides, restauration annulée" >&2; exit 1; }
echo "Sommes de contrôle OK."

if [ "$YES" != "--yes" ]; then
  echo "Ceci REMPLACE toutes les bases et volumes du projet '$PROJECT' par $SRC."
  read -r -p "Retaper le nom du projet pour confirmer : " ans
  [ "$ans" = "$PROJECT" ] || { echo "annulé"; exit 1; }
fi

by_label() { docker ps -aq --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=$1" | head -1; }
PG="$(by_label rpg-postgres)"
[ -n "$PG" ] && [ "$(docker inspect -f '{{.State.Running}}' "$PG")" = true ] || { echo "erreur : démarrer Postgres d'abord (scripts/platform.sh up)" >&2; exit 1; }
IMAGE="$(docker inspect -f '{{.Config.Image}}' "$PG")"

for s in rpg-table rpg-gm-agents rpg-characters rpg-codex rpg-media rpg-hub rpg-rules; do
  c="$(by_label "$s")"; [ -n "$c" ] && docker stop "$c" >/dev/null && echo "arrêté : $s"
done

for dump in "$SRC"/db/*.dump; do
  db="$(basename "$dump" .dump)"
  # --clean --if-exists : remplace les objets ; propriétaires et droits viennent du dump (les rôles existent déjà via l'init).
  docker exec -i "$PG" bash -c "PGPASSWORD=\"\$POSTGRES_PASSWORD\" pg_restore -h 127.0.0.1 -U rpg_admin -d '$db' --clean --if-exists --exit-on-error" < "$dump"
  echo "base $db restaurée"
done

for tarf in "$SRC"/volumes/*.tar; do
  vol="$(basename "$tarf" .tar)"; full="${PROJECT}_${vol}"
  docker volume inspect "$full" >/dev/null 2>&1 || docker volume create "$full" >/dev/null
  docker run --rm -i --network none --entrypoint sh -v "$full":/v "$IMAGE" -c 'find /v -mindepth 1 -delete && tar -C /v --numeric-owner -xf -' < "$tarf"
  echo "volume $vol restauré"
done
echo "Terminé. Relancer : scripts/platform.sh up && scripts/platform.sh smoke"

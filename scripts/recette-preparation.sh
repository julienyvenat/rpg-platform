#!/usr/bin/env bash
# Recette « Le Phare des Brumes » (préparation du scénario, lot 7) : vraie pile locale, sans Docker ni réseau.
# Voir docs/recette-preparation.md. Arguments supplémentaires transmis à pytest (ex. --basetemp=DOSSIER).
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
python=${RECETTE_PYTHON:-}
if [ -z "$python" ]; then
  for root in "$here" "$(dirname "$here")"; do
    if [ -x "$root/rpg-table/.venv/bin/python" ]; then python="$root/rpg-table/.venv/bin/python"; break; fi
  done
fi
if [ -z "$python" ]; then
  echo "recette : définir RECETTE_PYTHON (un Python avec pytest, httpx et websockets)" >&2
  exit 2
fi
cd "$here"
exec "$python" -m pytest -q -s -rs -p no:cacheprovider recette "$@"

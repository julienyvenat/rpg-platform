#!/usr/bin/env bash
# Parcours e2e plateforme (LLM FAKE, sans réseau externe). Usage : scripts/e2e.sh [options pytest]
# Prérequis : les dépôts rpg-* frères dans $RPG_WORKSPACE (défaut : dossier parent de rpg-platform).
# Crée/réutilise un venv ($RPG_E2E_VENV, défaut .venv-e2e) et installe les dépôts en mode éditable.
set -euo pipefail
ici="$(cd "$(dirname "$0")/.." && pwd)"
ws="${RPG_WORKSPACE:-$(dirname "$ici")}"
venv="${RPG_E2E_VENV:-$ici/.venv-e2e}"
for d in hub codex media gm-agents table; do
  [ -d "$ws/rpg-$d" ] || { echo "ECHEC : $ws/rpg-$d introuvable (cloner les dépôts rpg-* ou définir RPG_WORKSPACE)" >&2; exit 2; }
done
# codex, media et table demandent Python 3.11 au moins (le python3 du NAS est un 3.10)
if [ ! -x "$venv/bin/python" ]; then
  for py in python3.12 python3.11 python3; do
    "$py" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null && break || py=
  done
  [ -n "$py" ] || { echo "ECHEC : Python 3.11 ou plus récent introuvable" >&2; exit 2; }
  "$py" -m venv "$venv"
fi
"$venv/bin/python" -c 'import sys; sys.exit(sys.version_info < (3, 11))' ||
  { echo "ECHEC : $venv est en Python 3.10, trop ancien : le supprimer puis relancer" >&2; exit 2; }
if ! "$venv/bin/python" -c "import rpg_hub,rpg_codex,rpg_media,rpg_gm_agents,rpg_table,argon2" 2>/dev/null; then
  "$venv/bin/pip" install -q -e "$ws/rpg-hub" -e "$ws/rpg-codex" -e "$ws/rpg-media" -e "$ws/rpg-gm-agents" -e "$ws/rpg-table" pytest argon2-cffi
  # rpg-kit : roue vendorisée (sha256 vérifié), réinstallée en dernier
  roue="$ws/rpg-hub/vendor/rpg_kit-0.1.1-py3-none-any.whl"
  echo "1cba45d139ae7a4abb571dd66b20755260de1303f5260f0f0e3c799684e835b1  $roue" | sha256sum -c - >/dev/null
  "$venv/bin/pip" install -q --no-index --no-deps --force-reinstall "$roue"
fi
export GM_AGENTS_ENV=dev LLM_PROVIDER=fake
unset OPENAI_API_KEY ANTHROPIC_API_KEY LLM_API_KEY || true
cd "$ici"
exec "$venv/bin/python" -m pytest tests/test_e2e_plateforme.py -v -rxs "$@"

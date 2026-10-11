#!/usr/bin/env bash
# Crée le squelette d'un service de la plateforme (dépôt git + factory IA), ou resynchronise la factory.
#   scripts/new-service.sh <rpg-nom> [--no-venv]
#   scripts/new-service.sh --sync-rules [rpg-nom ...]   (recrée liens et modèle de tâche ; sans nom : racine + tous les rpg-*)
set -euo pipefail

ROOT="${RPG_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
VAULT="${RPG_VAULT:-/home/julieny/obsidian}"
VAULT_AIGM="$VAULT/knowledge/memory/objectives/AIGM"
FACTORY="$ROOT/factory"
NOW_DATE=$(date +%F)
NOW_TIME=$(date '+%F %H:%M')

die() { echo "erreur : $*" >&2; exit 1; }
ok() { echo "✓ $*"; }

usage() { sed -n 2,4p "$0" | sed 's/^# \{0,1\}//'; exit 1; }

check_name() {
  [[ "$1" =~ ^rpg-[a-z][a-z0-9-]*[a-z0-9]$ ]] || die "nom invalide « $1 » (attendu : rpg-xxx en minuscules)"
}

check_vault() {
  # Le montage rclone peut lister des dossiers en cache alors que les lectures échouent : on lit un vrai fichier.
  head -c 1 "$VAULT/CLAUDE.md" >/dev/null 2>&1 || die "vault illisible ($VAULT) : vérifier rclone-obsidian.service"
}

render() {  # render <modèle> <destination>
  sed -e "s/__PROJECT__/$NAME/g" -e "s/__PKG__/$PKG/g" -e "s/__ENV__/$ENVP/g" "$1" > "$2"
}

ensure_vault_project() {
  local dir="$VAULT_AIGM/$NAME"
  mkdir -p "$dir/tasks"
  if [ ! -f "$dir/00-Objectif-$NAME.md" ]; then
    cat > "$dir/00-Objectif-$NAME.md" <<EOF
---
up: "[[00 - Roadmap refactor AIGM]]"
related:
  - "[[JDR 4.0]]"
created: $NOW_DATE
updated: $NOW_TIME
tags:
  - memory/objective
type: objective
project: $NAME
status: todo
---
---
Objectif : **à définir**

> [!info] [[00 - Roadmap refactor AIGM]] | [[vault-map]]

## Objectif

## Décisions et contexte
- Dépôt : \`$ROOT/$NAME\` (git local, aucun remote ni push sans accord explicite de Julien).

## Définition de "fini"
-

## Sous-tâches

## Dernier état connu
Créé par \`scripts/new-service.sh\`.

## Historique
- $NOW_TIME — dossier projet créé
EOF
    ok "objectif créé dans le vault : $dir"
  fi
}

install_factory() {  # dans le dépôt courant ($REPO)
  # CLAUDE.md, AGENTS.md et les fichiers ignore pointent vers factory/ : une modif de factory/ vaut pour tous les projets.
  local rel="../$(basename "$FACTORY")"
  [ "$REPO" = "$ROOT" ] && rel="$(basename "$FACTORY")"
  mkdir -p "$REPO/.ai"
  if [ -f "$REPO/.ai/SHARED_RULES.md" ] && [ ! -L "$REPO/.ai/SHARED_RULES.md" ]; then
    mv "$REPO/.ai/SHARED_RULES.md" "$REPO/.ai/SHARED_RULES.md.bak"
    ok "ancienne copie locale des règles mise de côté : .ai/SHARED_RULES.md.bak"
  fi
  render "$FACTORY/task_template.md" "$REPO/.ai/task_template.md"
  ln -sfn "$VAULT_AIGM/$NAME" "$REPO/.ai/project_memory"
  ln -sfn "$rel/SHARED_RULES.md" "$REPO/CLAUDE.md"
  ln -sfn "$rel/SHARED_RULES.md" "$REPO/AGENTS.md"
  ln -sfn "$rel/ai-ignore" "$REPO/.claudeignore"
  ln -sfn "$rel/ai-ignore" "$REPO/.aideignore"
  ok "factory liée dans $REPO (CLAUDE.md, AGENTS.md, .claudeignore, .aideignore → factory/ ; mémoire → $VAULT_AIGM/$NAME)"
}

set_names() {
  NAME="$1"; check_name "$NAME"
  PKG="${NAME//-/_}"
  ENVP=$(echo "${NAME#rpg-}" | tr 'a-z-' 'A-Z_')
  REPO="$ROOT/$NAME"
  # Le dossier racine est lui-même le projet transverse (conventions, identité, compose global).
  [ "$NAME" = "$(basename "$ROOT")" ] && REPO="$ROOT"
  return 0
}

sync_rules() {
  check_vault
  local names=("$@")
  if [ ${#names[@]} -eq 0 ]; then
    [ -d "$ROOT/.git" ] && names+=("$(basename "$ROOT")")
    for d in "$ROOT"/rpg-*/; do [ -d "$d/.git" ] && names+=("$(basename "$d")"); done
  fi
  [ ${#names[@]} -gt 0 ] || die "aucun dépôt rpg-* dans $ROOT"
  for n in "${names[@]}"; do
    set_names "$n"
    [ -d "$REPO/.git" ] || die "$REPO n'est pas un dépôt git"
    ensure_vault_project
    install_factory
  done
}

write_skeleton() {
  mkdir -p "$REPO/$PKG/api" "$REPO/$PKG/mcp" "$REPO/tests" "$REPO/docs"

  cat > "$REPO/.gitignore" <<'EOF'
.venv/
__pycache__/
*.pyc
.pytest_cache/
*.sqlite
*.db
.cache/
*.egg-info/
.env
# --- Configuration IA locale (non versionnée) ---
.ai/
CLAUDE.md
AGENTS.md
setup_unified_factory.sh
.aideignore
.claudeignore
EOF

  cat > "$REPO/pyproject.toml" <<EOF
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "$NAME"
version = "0.1.0"
description = "Service $NAME de la plateforme JDR (API REST, MCP)"
readme = "README.md"
requires-python = ">=3.10"
dependencies = [
    "fastapi>=0.110",
    "uvicorn>=0.29",
    "sqlmodel>=0.0.16",
    "mcp>=2,<3",
]

[project.optional-dependencies]
dev = ["pytest>=8", "httpx>=0.27"]

[project.scripts]
$NAME = "$PKG.cli:main"

[tool.setuptools.packages.find]
include = ["$PKG*"]

[tool.pytest.ini_options]
testpaths = ["tests"]
EOF

  : > "$REPO/$PKG/__init__.py"
  : > "$REPO/$PKG/api/__init__.py"
  : > "$REPO/$PKG/mcp/__init__.py"
  : > "$REPO/tests/__init__.py"
  : > "$REPO/docs/.gitkeep"

  cat > "$REPO/$PKG/mcp/server.py" <<EOF
from __future__ import annotations

from mcp.server.mcpserver import MCPServer


def create_mcp() -> MCPServer:
    server = MCPServer("$NAME", instructions="Service $NAME de la plateforme JDR.")

    @server.tool(description="Vérifier que le service $NAME répond et connaître sa version.")
    def service_info() -> dict:
        return {"service": "$NAME", "version": "0.1.0"}

    return server
EOF

  cat > "$REPO/$PKG/api/app.py" <<EOF
from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from mcp.server.transport_security import TransportSecuritySettings
from starlette.routing import Route

from $PKG.mcp.server import create_mcp


def create_app() -> FastAPI:
    mcp = create_mcp()
    allowed_hosts = ["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "[::1]", "[::1]:*"]
    allowed_hosts.extend(h.strip() for h in os.environ.get("${ENVP}_ALLOWED_HOSTS", "").split(",") if h.strip())
    mcp_app = mcp.streamable_http_app(json_response=True, stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts,
            allowed_origins=["http://localhost:*", "http://127.0.0.1:*"]))

    @asynccontextmanager
    async def lifespan(app):
        async with mcp_app.router.lifespan_context(mcp_app):
            yield

    app = FastAPI(title="$NAME", version="0.1.0", docs_url="/api/docs", redoc_url=None,
                  openapi_url="/api/openapi.json", lifespan=lifespan)
    app.state.mcp = mcp

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"status": "ok", "service": "$NAME"}

    app.router.routes.append(Route("/mcp", endpoint=mcp_app, methods=["GET", "POST", "DELETE"]))
    return app
EOF

  cat > "$REPO/$PKG/cli.py" <<EOF
from __future__ import annotations

import argparse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="$NAME")
    sub = parser.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve", help="servir l'API REST et le MCP HTTP")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    sub.add_parser("mcp", help="servir les outils MCP en stdio")
    args = parser.parse_args(argv)

    if args.cmd == "serve":
        import uvicorn
        from $PKG.api.app import create_app
        uvicorn.run(create_app(), host=args.host, port=args.port)
    elif args.cmd == "mcp":
        from $PKG.mcp.server import create_mcp
        create_mcp().run("stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
EOF

  cat > "$REPO/tests/test_skeleton.py" <<EOF
from fastapi.testclient import TestClient

from $PKG.api.app import create_app

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def test_healthz():
    with TestClient(create_app()) as client:
        assert client.get("/healthz").json() == {"status": "ok", "service": "$NAME"}


def test_openapi():
    with TestClient(create_app()) as client:
        assert client.get("/api/openapi.json").json()["info"]["title"] == "$NAME"


def test_mcp_lists_tools():
    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "test", "version": "0"}}}
        assert client.post("/mcp", json=init, headers=MCP_HEADERS).status_code == 200
        r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=MCP_HEADERS)
        assert "service_info" in [t["name"] for t in r.json()["result"]["tools"]]
EOF

  cat > "$REPO/.env.example" <<EOF
${ENVP}_ALLOWED_HOSTS=
EOF

  cat > "$REPO/README.md" <<EOF
# $NAME

Service de la plateforme JDR (dossier racine \`$ROOT\`). Spec : \`docs/spec-v1.md\` (à écrire, tâche 01).

## Installation

\`\`\`sh
python3.10 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
.venv/bin/$NAME serve      # http://127.0.0.1:8000 : /healthz, /api/docs, /mcp
.venv/bin/$NAME mcp        # MCP en stdio
\`\`\`
EOF
}

create_service() {
  local venv=1
  [ "${2:-}" = "--no-venv" ] && venv=0
  set_names "$1"
  [ -e "$REPO" ] && die "$REPO existe déjà (pour réappliquer la factory : --sync-rules $NAME)"
  [ -f "$FACTORY/SHARED_RULES.md" ] || die "modèles factory absents dans $FACTORY"
  check_vault

  mkdir -p "$REPO"
  write_skeleton
  ok "squelette Python écrit ($PKG/, tests/, pyproject.toml)"
  ensure_vault_project
  install_factory

  git -C "$REPO" init -q -b main
  git -C "$REPO" add -A
  if git -C "$REPO" diff --cached --name-only | grep -qE '^(\.ai/|CLAUDE\.md|AGENTS\.md|\.aideignore|\.claudeignore)'; then
    die "la config IA serait commitée : vérifier .gitignore"
  fi
  git -C "$REPO" commit -q -m "Squelette du service $NAME (API REST, MCP, tests)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
  ok "dépôt git initialisé (branche main, sans remote)"

  if [ $venv -eq 1 ]; then
    python3.10 -m venv "$REPO/.venv"
    "$REPO/.venv/bin/pip" install -q -U pip
    "$REPO/.venv/bin/pip" install -q -e "$REPO[dev]"
    (cd "$REPO" && .venv/bin/pytest -q)
  fi
  echo "Prêt : $REPO"
}

case "${1:-}" in
  ""|-h|--help) usage ;;
  --sync-rules) shift; sync_rules "$@" ;;
  *) create_service "$@" ;;
esac

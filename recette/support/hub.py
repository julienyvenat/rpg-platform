"""VRAI hub de la recette, lancé avec le Python de rpg-hub. Arguments : dossier de données, dossier des jetons, port.

Les origines des autres services (`HUB_*_ORIGIN`) sont connues avant le démarrage. Le hub crée les comptes `admin`
(créatrice de l'univers et hôte de la partie) et `alice` (joueuse), puis les clients de service de la plateforme avec
les droits de production (`docs/identity.md` du hub, préparation du scénario comprise). Il écrit une ligne JSON sur
stdout puis répond à des commandes JSON, une par ligne :
  {"op": "user_token", "user": "admin"|"alice", "aud": "rpg-codex"}  -> {"token": ...}
  {"op": "membership_files"}  -> réécrit `<dir>/<service>.token` (jetons rpg-hub de 5 min)
"""
import json
import sys
import threading
import time
from pathlib import Path

import uvicorn
from rpg_hub.api.app import create_app
from rpg_hub.config import Settings

data, members, port = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
origin = f"http://127.0.0.1:{port}"
PASSWORD = "A-private-long-password"
settings = Settings(data, "sqlite:///" + str(data / "hub.sqlite"), origin=origin, development=True)
app = create_app(settings)
accounts, issuer = app.state.accounts, app.state.issuer
admin = accounts.bootstrap("admin", PASSWORD)
alice = accounts.register("alice", PASSWORD, accounts.invite(admin.id))
issuer.rotate()
cookies = {"admin": accounts.login("admin", PASSWORD, "recette")[1], "alice": accounts.login("alice", PASSWORD, "recette")[1]}

# Droits de production des clients machine ; le hub leur donne la campagne de chaque partie lancée (P-2).
CLIENTS = {
    "gm-agents": {"rpg-rules": ["rules:read"], "rpg-characters": ["characters:read", "characters:state"],
                  "rpg-codex": ["codex:read", "codex:prepare"], "rpg-media": ["media:read", "media:generate", "media:prepare"],
                  "rpg-table": ["table:read", "table:state", "table:write"], "rpg-hub": ["hub:read", "hub:membership"]},
    "table": {"rpg-hub": ["hub:read", "hub:membership", "hub:append"], "rpg-codex": ["codex:read", "codex:write"],
              "rpg-media": ["media:read", "media:generate"], "rpg-characters": ["characters:read", "characters:state"],
              "rpg-rules": ["rules:read"], "rpg-gm-agents": ["gm-agents:run"]},
}
MEMBERS = {
    "characters": {"rpg-hub": ["hub:membership", "hub:read"], "rpg-codex": ["codex:read"]},
    "codex": {"rpg-hub": ["hub:membership"], "rpg-media": ["media:read", "media:prepare"]},
    "media": {"rpg-hub": ["hub:membership"]},
}
secrets = {name: issuer.register_service(admin.id, cookies["admin"], name, grants, {}) for name, grants in CLIENTS.items()}
secrets |= {name: issuer.register_service(admin.id, cookies["admin"], name, grants, {}, True)
            for name, grants in MEMBERS.items()}


def write(path, value):
    path.unlink(missing_ok=True)
    path.touch(mode=0o600)
    path.write_text(value)


def membership_files():
    members.mkdir(mode=0o700, exist_ok=True)
    for name, grants in MEMBERS.items():
        write(members / f"{name}.token", issuer.service_token(name, secrets[name], "rpg-hub", grants["rpg-hub"])["access_token"])
    write(members / "characters-codex.token",
          issuer.service_token("characters", secrets["characters"], "rpg-codex", ["codex:read"])["access_token"])
    for name in ("table", "codex"):
        write(members / f"{name}.secret", secrets[name])


def refresh():
    """La recette dure plus que la vie d'un jeton d'appartenance : renouvelés comme le ferait l'opérateur."""
    while True:
        time.sleep(120)
        membership_files()


membership_files()
threading.Thread(target=refresh, daemon=True).start()
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
threading.Thread(target=server.run, daemon=True).start()
while not server.started:
    time.sleep(0.05)
print(json.dumps({"origin": origin, "gm_secret": secrets["gm-agents"], "admin": admin.id, "alice": alice.id}), flush=True)
for line in sys.stdin:
    cmd = json.loads(line)
    if cmd["op"] == "user_token":
        out = {"token": issuer.user_token(cookies[cmd["user"]], cmd["aud"])["access_token"]}
    elif cmd["op"] == "membership_files":
        membership_files()
        out = {"ok": True}
    else:
        out = {"error": "unknown op"}
    print(json.dumps(out), flush=True)

"""VRAI hub de la recette, lancé avec le Python de rpg-hub. Arguments : dossier de données, dossier des jetons, port.

Les origines des autres services (`HUB_*_ORIGIN`) sont connues avant le démarrage. Le hub crée les comptes `admin`
(créatrice de l'univers et hôte de la partie), `alice` (joueuse), `bob` et `carol` (membres qui font tourner leur Claude
comme MJ, recette Claude MJ), `dave` (quatrième joueur du parcours du nouvel hôte, démo de recette), puis les clients
de service de la plateforme avec les droits de production (`docs/identity.md` du hub, préparation du scénario
comprise). Il écrit une ligne JSON sur stdout puis répond à des commandes JSON, une par ligne :
  {"op": "user_token", "user": "admin"|"alice"|"bob"|"carol"|"dave", "aud": "rpg-codex"}  -> {"token": ...}
  {"op": "membership_files"}  -> réécrit `<dir>/<service>.token` (jetons rpg-hub de 5 min)
  {"op": "cookie", "user": ...}  -> {"cookie": ..., "name": ...} (session du navigateur du membre, pour son profil)
  {"op": "co_gm", "user": ..., "campaign": "campaign/…"}  -> {"ok": true}
      Le hub n'a pas de route pour nommer un co-MJ : comme ses tests, la recette écrit l'appartenance en base.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

import uvicorn
from rpg_hub.api.app import create_app
from rpg_hub.config import Settings
from jetons import JetonsMembres
from rpg_hub.core.observability import configure_logging

data, members, port = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
origin = f"http://127.0.0.1:{port}"
PASSWORD = "A-private-long-password"
# Clé maître des clés d'IA des membres (recette des fournisseurs d'IA) : sans elle, leur enregistrement est désactivé.
settings = Settings(data, "sqlite:///" + str(data / "hub.sqlite"), origin=origin, development=True,
                    provider_key_file=os.environ.get("HUB_PROVIDER_KEY_FILE") or None)
configure_logging()  # journaux JSON sur stderr, comme `rpg-hub serve`
transport = None
if os.environ.get("RECETTE_FOURNISSEUR_SIMULE") == "1":
    import httpx

    # « Tester » sans réseau (recette des fournisseurs d'IA, --simule) : une clé « invalide » est refusée, les autres valides.
    transport = httpx.MockTransport(lambda request: httpx.Response(
        401 if "invalide" in request.headers.get("x-api-key", "") else 200, json={}))
app = create_app(settings, provider_transport=transport)
accounts, issuer = app.state.accounts, app.state.issuer
admin = accounts.bootstrap("admin", PASSWORD)
alice = accounts.register("alice", PASSWORD, accounts.invite(admin.id))
users = {"admin": admin, "alice": alice}
users |= {name: accounts.register(name, PASSWORD, accounts.invite(admin.id)) for name in ("bob", "carol", "dave")}
issuer.rotate()
cookies = {name: accounts.login(name, PASSWORD, "recette")[1] for name in users}

# Droits de production des clients machine ; le hub leur donne la campagne de chaque partie lancée (P-2).
CLIENTS = {
    "gm-agents": {"rpg-rules": ["rules:read"], "rpg-characters": ["characters:read", "characters:state"],
                  "rpg-codex": ["codex:read", "codex:write", "codex:prepare"], "rpg-media": ["media:read", "media:generate", "media:prepare"],
                  "rpg-table": ["table:read", "table:state", "table:write"],
                  "rpg-hub": ["hub:read", "hub:membership", "hub:append"]},  # hub:append : mémoire de campagne
    "table": {"rpg-hub": ["hub:read", "hub:membership", "hub:append"], "rpg-codex": ["codex:read", "codex:write", "codex:reveal"],
              "rpg-media": ["media:read", "media:generate"], "rpg-characters": ["characters:read", "characters:state"],
              "rpg-rules": ["rules:read"], "rpg-gm-agents": ["gm-agents:run"]},
}
MEMBERS = {
    # media:read et media:generate : portraits des joueurs (direction artistique, lot 5), comme en production.
    "characters": {"rpg-hub": ["hub:membership", "hub:read"], "rpg-codex": ["codex:read"],
                   "rpg-media": ["media:read", "media:generate"]},
    # media:generate : cartes générées du codex (univers par chat, lot 6), comme en production (docs/deployment.md).
    "codex": {"rpg-hub": ["hub:membership"], "rpg-media": ["media:read", "media:prepare", "media:generate"]},
    # codex:read : media lit la fiche de direction artistique de l'univers à chaque image (lot 1), comme en production.
    "media": {"rpg-hub": ["hub:membership"], "rpg-codex": ["codex:read"]},
}
secrets = {name: issuer.register_service(admin.id, cookies["admin"], name, grants, {}) for name, grants in CLIENTS.items()}
secrets |= {name: issuer.register_service(admin.id, cookies["admin"], name, grants, {}, True)
            for name, grants in MEMBERS.items()}
# Navigateur d'un membre à la table (consentement SSO de la table), pour les captures d'écran de la démo de recette.
for name, path in (("table", "/auth/callback"), ("table-presence", "/auth/presence/callback")):
    issuer.register_ui(admin.id, cookies["admin"], name, os.environ["HUB_TABLE_ORIGIN"] + path)


def write(path, value):
    path.unlink(missing_ok=True)
    path.touch(mode=0o600)
    path.write_text(value)


def granted_campaigns(service):
    """Campagnes que le hub accorde au client de service (lues en base, sans émettre de jeton)."""
    from rpg_hub.identity.issuer import ServiceClient
    from sqlmodel import Session
    with Session(accounts.engine) as db:
        return dict(db.get(ServiceClient, service).campaigns)


tokens = JetonsMembres(granted_campaigns)


def membership_files():
    """Réécrit seulement les jetons réémis : chaque émission compte dans le quota de service du hub (YVE-519)."""
    members.mkdir(mode=0o700, exist_ok=True)
    for name, grants in MEMBERS.items():
        token, fresh = tokens.get((name, "rpg-hub"), name, lambda: issuer.service_token(name, secrets[name], "rpg-hub", grants["rpg-hub"]))
        if fresh or not (members / f"{name}.token").exists():
            write(members / f"{name}.token", token)
    token, fresh = tokens.get(("characters", "rpg-codex"), "characters",
                              lambda: issuer.service_token("characters", secrets["characters"], "rpg-codex", ["codex:read"]))
    if fresh or not (members / "characters-codex.token").exists():
        write(members / "characters-codex.token", token)
    for name in ("table", "codex", "characters", "media"):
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
print(json.dumps({"origin": origin, "gm_secret": secrets["gm-agents"], **{name: user.id for name, user in users.items()}}),
      flush=True)
for line in sys.stdin:
    cmd = json.loads(line)
    if cmd["op"] == "user_token":
        out = {"token": issuer.user_token(cookies[cmd["user"]], cmd["aud"])["access_token"]}
    elif cmd["op"] == "membership_files":
        membership_files()
        out = {"ok": True}
    elif cmd["op"] == "cookie":
        out = {"cookie": cookies[cmd["user"]], "name": settings.cookie_name}
    elif cmd["op"] == "co_gm":
        from rpg_hub.core.campaigns import Membership
        from sqlmodel import Session
        with Session(accounts.engine) as db:
            db.add(Membership(campaign_id=cmd["campaign"], user_id=users[cmd["user"]].id, role="gm"))
            db.commit()
        out = {"ok": True}
    else:
        out = {"error": "unknown op"}
    print(json.dumps(out), flush=True)

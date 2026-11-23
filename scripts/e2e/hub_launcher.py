"""Hub RÉEL pour le test de bout en bout « Lancer une partie » ; lancé avec le Python du venv de rpg-hub.

Fait ce qu'un opérateur fait une fois au déploiement, et rien de plus :
- comptes de l'hôte et des joueurs (le CLI `create-user` exige un terminal) ;
- première clé de signature ;
- clients machine de la plateforme, enregistrés SANS AUCUNE campagne : c'est le parcours « Lancer une partie » qui
  doit les autoriser sur la partie créée (P-2, aucune action manuelle) ;
- jetons machine en fichier de characters, codex et media, réécrits toutes les 2 s comme le ferait le
  renouvellement du déploiement (ces jetons vivent 5 min).

Arguments : <dossier de données> <dossier des secrets> <port>. Variables HUB_*_ORIGIN déjà positionnées.
Écrit une ligne JSON (origine, secrets) sur stdout quand le hub répond, puis sert jusqu'à SIGTERM.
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

data, secrets_dir, port = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
PASSWORD = os.environ['E2E_PASSWORD']
origin = f'http://127.0.0.1:{port}'
app = create_app(Settings(data, 'sqlite:///' + str(data / 'hub.sqlite'), origin=origin, development=True))
accounts, issuer = app.state.accounts, app.state.issuer
host = accounts.bootstrap('hote', PASSWORD)
players = {name: accounts.register(name, PASSWORD, accounts.invite(host.id)) for name in ('joueuse', 'retardataire')}
issuer.rotate()
cookie = accounts.login('hote', PASSWORD, 'e2e')[1]

GRANTS = {
    'table': {'rpg-hub': ['hub:read', 'hub:membership', 'hub:append'], 'rpg-media': ['media:read'],
              'rpg-characters': ['characters:read'], 'rpg-codex': ['codex:read'], 'rpg-gm-agents': ['gm-agents:run']},
    'gm-agents': {'rpg-rules': ['rules:read'], 'rpg-codex': ['codex:read'],
                  'rpg-characters': ['characters:read', 'characters:state'], 'rpg-media': ['media:read', 'media:generate'],
                  'rpg-table': ['table:read', 'table:state', 'table:write'], 'rpg-hub': ['hub:read', 'hub:membership']},
    'characters': {'rpg-hub': ['hub:membership', 'hub:read'], 'rpg-codex': ['codex:read']},
    'codex': {'rpg-hub': ['hub:membership']},
}
secrets = {name: issuer.register_service(host.id, cookie, name, grants, {}, name in ('characters', 'codex'))
           for name, grants in GRANTS.items()}
secrets_dir.mkdir(mode=0o700, exist_ok=True)
FILES = {'characters.token': ('characters', 'rpg-hub', ['hub:membership', 'hub:read']),
         'characters-codex.token': ('characters', 'rpg-codex', ['codex:read']),
         'codex.token': ('codex', 'rpg-hub', ['hub:membership'])}


def write(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as stream:
        stream.write(value)
    os.replace(tmp, path)


def refresh_files():
    for filename, (service, audience, scopes) in FILES.items():
        token = issuer.service_token(service, secrets[service], audience, scopes)['access_token']
        write(secrets_dir / filename, token)


write(secrets_dir / 'table.secret', secrets['table'])
refresh_files()


def refresher():
    while True:
        time.sleep(2)
        try:
            refresh_files()
        except Exception as error:  # le test lira l'échec côté service ; on ne tue pas le hub
            print('refresh failed: ' + type(error).__name__, file=sys.stderr, flush=True)


server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning', access_log=False))
threading.Thread(target=server.run, daemon=True).start()
while not server.started:
    time.sleep(0.05)
threading.Thread(target=refresher, daemon=True).start()
print(json.dumps({'origin': origin, 'gm_secret': secrets['gm-agents'], 'host': host.id,
                  'players': {name: user.id for name, user in players.items()}}), flush=True)
try:
    while True:
        time.sleep(3600)
except KeyboardInterrupt:
    pass

#!/usr/bin/env python3
"""Bout en bout « Lancer une partie » (lot 3) : univers -> partie avec MJ IA factice -> un joueur rejoint -> 3 tours.

Vrais services en processus séparés, chacun avec SON venv et une base SQLite jetable : hub, rules, codex, characters,
table et gm-agents (`LLM_PROVIDER=fake`, `GM_AGENTS_ENV=dev`). Aucun Docker, aucun réseau externe, aucune clé.
Le pilote ne fait que ce que font les écrans : il appelle le hub (hôte, joueur), le codex pour créer l'univers, la
hub pour rattacher la TV (P-5) et la table pour jouer. Il n'appelle JAMAIS la création de salle ni le branchement du MJ IA : c'est le
hub qui orchestre (P-2, OT-1).

Emplacement des services : RPG_SERVICES_ROOT (dossier contenant rpg-hub, rpg-rules…), sinon le dossier de
rpg-platform lui-même (services rangés dedans), sinon son parent. Python de chaque service :
<service>/.venv/bin/python, ou RPG_<SERVICE>_PYTHON (ex. RPG_GM_AGENTS_PYTHON).

Usage : e2e-lancer-partie.py [--json-out FICHIER] [--keep DOSSIER]
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid

import httpx

PLATFORM = pathlib.Path(__file__).resolve().parents[1]
LAUNCHER = pathlib.Path(__file__).resolve().parent / 'e2e' / 'hub_launcher.py'
SERVICES = ('hub', 'rules', 'codex', 'characters', 'table', 'gm-agents')
EDITION = 'dnd5e-srd-5.2.1'
PASSWORD = 'Un-mot-de-passe-de-test-assez-long'
REFUS = 'refus : le LLM factice est interdit quand GM_AGENTS_ENV=production'
TURNS = ('Je pousse la porte de la taverne et je salue le tavernier.',
         'Je commande une bière et je demande les dernières rumeurs du port.',
         'Je cherche une table près du feu pour écouter les marins.')


class ParcoursError(Exception):
    pass


def garde_production(env) -> None:
    """Fail-closed : seules les valeurs dev/test (ou absente) autorisent le LLM factice."""
    if env.get('GM_AGENTS_ENV', 'dev').strip().lower() not in ('dev', 'test'):
        raise ParcoursError(REFUS)


def services_root(env=os.environ) -> pathlib.Path:
    if env.get('RPG_SERVICES_ROOT'):
        return pathlib.Path(env['RPG_SERVICES_ROOT'])
    for candidate in (PLATFORM, PLATFORM.parent):
        if (candidate / 'rpg-hub').is_dir():
            return candidate
    return PLATFORM.parent


def python_of(name, root, env=os.environ) -> pathlib.Path:
    override = env.get('RPG_' + name.upper().replace('-', '_') + '_PYTHON')
    return pathlib.Path(override) if override else root / f'rpg-{name}' / '.venv' / 'bin' / 'python'


def missing_reason(env=os.environ) -> str | None:
    root = services_root(env)
    for name in SERVICES:
        if not (root / f'rpg-{name}' / ('rpg_' + name.replace('-', '_'))).is_dir():
            return f'sources de rpg-{name} introuvables sous {root}'
        if not python_of(name, root, env).exists():
            return f'venv de rpg-{name} introuvable ({python_of(name, root, env)})'
    if not (root / 'rpg-rules' / 'data' / 'dnd5e' / 'srd-5.2.1').is_dir():
        return 'données SRD de rpg-rules absentes'
    return None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class Stack:
    """Les six services, démarrés dans l'ordre des dépendances ; `stop()` les arrête tous."""

    def __init__(self, folder: pathlib.Path, env=os.environ):
        self.folder, self.root, self.base_env = folder, services_root(env), dict(env)
        self.procs, self.logs = {}, {}
        self.ports = {name: free_port() for name in SERVICES}
        self.urls = {name: f'http://127.0.0.1:{port}' for name, port in self.ports.items()}
        self.secrets = folder / 'secrets'
        self.hub = {}

    def env(self, extra):
        clean = {k: v for k, v in self.base_env.items() if not k.startswith(('PYTHONPATH', 'VIRTUAL_ENV'))}
        return clean | extra

    def spawn(self, name, args, extra, *, cwd=None):
        self.logs[name] = self.folder / f'{name}.log'
        (self.folder / name).mkdir(exist_ok=True)
        self.procs[name] = subprocess.Popen([str(python_of(name, self.root, self.base_env)), *args],
            stdout=open(self.logs[name], 'w'), stderr=subprocess.STDOUT, cwd=str(cwd or self.folder / name),
            env=self.env(extra))

    def log(self, name, size=2500):
        try:
            return self.logs[name].read_text(errors='replace')[-size:]
        except (KeyError, OSError):
            return ''

    def wait(self, name, timeout=120):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.procs[name].poll() is not None:
                raise ParcoursError(f'{name} s’est arrêté : {self.log(name)}')
            try:
                if httpx.get(self.urls[name] + '/healthz', timeout=2, trust_env=False).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        raise ParcoursError(f'{name} n’a pas démarré : {self.log(name)}')

    def start(self):
        try:
            self._start()
        except BaseException:
            self.stop()
            raise
        return self

    def _start(self):
        hub, urls = self.urls['hub'], self.urls
        identity = lambda p: {f'{p}_DEVELOPMENT': 'true', f'{p}_JWT_ISSUER': hub,
                              f'{p}_JWKS_URL': hub + '/.well-known/jwks.json', f'{p}_HUB_ORIGIN': hub}
        # Hub : il connaît les origines de ses voisins dès le départ (P-2 les appelle).
        (self.folder / 'hub').mkdir()
        self.logs['hub'] = self.folder / 'hub.log'
        self.procs['hub'] = subprocess.Popen(
            [str(python_of('hub', self.root, self.base_env)), str(LAUNCHER), str(self.folder / 'hub'),
             str(self.secrets), str(self.ports['hub'])], stdout=subprocess.PIPE, stderr=open(self.logs['hub'], 'w'),
            text=True, cwd=str(self.folder / 'hub'), env=self.env({
                'E2E_PASSWORD': PASSWORD, 'HUB_RULES_ORIGIN': urls['rules'], 'HUB_CODEX_ORIGIN': urls['codex'],
                'HUB_CHARACTERS_ORIGIN': urls['characters'], 'HUB_TABLE_ORIGIN': urls['table']}))
        line = self.procs['hub'].stdout.readline()
        if not line:
            raise ParcoursError('hub : démarrage impossible : ' + self.log('hub'))
        self.hub = json.loads(line)
        rules = self.root / 'rpg-rules'
        self.spawn('rules', ['-m', 'rpg_rules.cli', 'serve', '--port', str(self.ports['rules']),
                             '--data', str(rules / 'data'), '--db', str(self.folder / 'rules.sqlite')], {})
        codex = identity('CODEX') | {'CODEX_DATA_DIR': str(self.folder / 'codex'),
            'CODEX_DATABASE_URL': 'sqlite:///' + str(self.folder / 'codex.sqlite'), 'CODEX_RULES_ORIGIN': urls['rules'],
            'CODEX_HUB_MEMBERSHIP_TOKEN_FILE': str(self.secrets / 'codex.token'), 'CODEX_UI_ORIGIN': urls['codex']}
        (self.folder / 'codex').mkdir(exist_ok=True)
        migrate = subprocess.run([str(python_of('codex', self.root, self.base_env)), '-m', 'rpg_codex.cli', 'migrate'],
                                 capture_output=True, text=True, cwd=str(self.folder), env=self.env(codex))
        if migrate.returncode:
            raise ParcoursError('codex migrate : ' + (migrate.stdout + migrate.stderr)[-800:])
        self.spawn('codex', ['-m', 'rpg_codex.cli', 'serve', '--port', str(self.ports['codex'])], codex)
        self.wait('rules')
        self.wait('codex')
        self.spawn('characters', ['-m', 'rpg_characters.cli', 'serve', '--port', str(self.ports['characters'])],
            identity('CHARACTERS') | {'CHARACTERS_DATA_DIR': str(self.folder / 'characters'),
                'CHARACTERS_RULES_ORIGIN': urls['rules'], 'CHARACTERS_CODEX_ORIGIN': urls['codex'],
                'CHARACTERS_RULES_TRANSPORT': 'rest', 'CHARACTERS_UI_ORIGIN': urls['characters'],
                'CHARACTERS_HUB_TOKEN_FILE': str(self.secrets / 'characters.token'),
                'CHARACTERS_CODEX_TOKEN_FILE': str(self.secrets / 'characters-codex.token')})
        self.spawn('table', ['-m', 'rpg_table.cli', 'serve', '--port', str(self.ports['table'])], {
            'TABLE_DEVELOPMENT': 'true', 'TABLE_DATABASE_URL': 'sqlite:///' + str(self.folder / 'table' / 'table.sqlite'),
            'TABLE_ISSUER': hub, 'TABLE_JWKS_URL': hub + '/.well-known/jwks.json', 'TABLE_HUB_ORIGIN': hub,
            'TABLE_HUB_SECRET_FILE': str(self.secrets / 'table.secret'), 'TABLE_GM_AGENTS_ORIGIN': urls['gm-agents'],
            'TABLE_CHARACTERS_ORIGIN': urls['characters'], 'TABLE_CODEX_ORIGIN': urls['codex'],
            'TABLE_RULES_ORIGIN': urls['rules'], 'TABLE_MEDIA_ORIGIN': 'http://127.0.0.1:9',
            'TABLE_ALLOWED_ORIGINS': urls['table']})
        self.spawn('gm-agents', ['-m', 'rpg_gm_agents.cli', 'serve', '--port', str(self.ports['gm-agents'])], {
            'GM_AGENTS_ENV': 'dev', 'LLM_PROVIDER': 'fake', 'GM_AGENTS_MEDIA': 'off',
            'GM_AGENTS_HUB_URL': hub, 'GM_AGENTS_HUB_SECRET': self.hub['gm_secret'],
            'GM_AGENTS_DATABASE_URL': 'sqlite:///' + str(self.folder / 'gm-agents.sqlite'),
            'RULES_MCP_URL': urls['rules'] + '/mcp', 'CHARACTERS_MCP_URL': urls['characters'] + '/mcp',
            'CODEX_MCP_URL': urls['codex'] + '/mcp', 'TABLE_MCP_URL': urls['table'] + '/mcp'})
        for name in ('characters', 'table', 'gm-agents'):
            self.wait(name)

    def stop(self):
        for proc in self.procs.values():
            if proc.poll() is None:
                proc.terminate()
        for proc in self.procs.values():
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


class Browser:
    """Un utilisateur du hub : cookie de session + jeton CSRF, comme l'interface web."""

    def __init__(self, stack, username):
        self.stack, self.username = stack, username
        self.client = httpx.Client(base_url=stack.urls['hub'], timeout=60, trust_env=False)
        response = self.client.post('/api/v1/auth/login', json={'username': username, 'password': PASSWORD},
                                    headers={'Origin': stack.urls['hub']})
        expect(response, 200, 'connexion ' + username)
        self.headers = {'Origin': stack.urls['hub'], 'X-CSRF-Token': response.json()['csrf_token']}

    def get(self, path, **kw):
        return self.client.get('/api/v1' + path, **kw)

    def send(self, method, path, body=None):
        return self.client.request(method, '/api/v1' + path, json=body, headers=self.headers)

    def token(self, audience):
        response = self.send('POST', '/auth/token', {'audience': audience})
        expect(response, 200, 'jeton ' + audience)
        return response.json()['access_token']


def expect(response, status, what):
    if response.status_code != status:
        raise ParcoursError(f'{what} : HTTP {response.status_code} {response.text[:600]}')
    return response


def poll(fn, check, what, timeout=90, every=0.5):
    end, value = time.monotonic() + timeout, None
    while time.monotonic() < end:
        value = fn()
        if check(value):
            return value
        time.sleep(every)
    raise ParcoursError(f'{what} : délai dépassé ({json.dumps(value, ensure_ascii=False)[:600]})')


def creer_univers(stack, host) -> dict:
    """Étape « univers » : un univers minimal jouable (lieu de départ + scénario), créé par l'hôte dans le codex."""
    token = host.token('rpg-codex')
    codex = httpx.Client(base_url=stack.urls['codex'], timeout=30, trust_env=False,
                         headers={'Authorization': 'Bearer ' + token})
    expect(codex.post('/api/v1/universes', json={'id': 'universe/phare-des-brumes', 'owner_sub': stack.hub['host'],
        'edition_id': EDITION, 'name': {'en': 'Mist Lighthouse', 'fr': 'Le Phare des Brumes'},
        'description': {'en': 'A harbour town in the fog.', 'fr': 'Un port dans la brume.'}}), 201, 'univers')
    common = {'universe_id': 'universe/phare-des-brumes', 'visibility': 'players', 'tags': []}
    expect(codex.post('/api/v1/universes/phare-des-brumes/entities', json=common | {
        'id': 'location/taverne-du-flacon', 'type': 'location', 'name': {'en': 'The Flask Tavern', 'fr': 'La taverne du Flacon'},
        'body': {'en': 'A smoky tavern at the harbour.', 'fr': 'Une taverne enfumée sur le port.'}, 'data': {}}), 201, 'lieu')
    expect(codex.post('/api/v1/universes/phare-des-brumes/entities', json=common | {
        'visibility': 'gm', 'id': 'scenario/lumiere-disparue', 'type': 'scenario',
        'name': {'en': 'The Missing Light', 'fr': 'La lumière disparue'},
        'body': {'en': 'The lighthouse went dark.', 'fr': 'Le phare s’est éteint.'},
        'data': {'summary': {'en': 'Relight the lighthouse.', 'fr': 'Rallumer le phare.'}}}), 201, 'scénario')
    return {'universe_ref': 'codex:universe/phare-des-brumes'}


def parcours(stack) -> dict:
    garde_production(stack.base_env)
    host = Browser(stack, 'hote')
    creer_univers(stack, host)

    # P-1 : les 4 étapes, telles que l'écran les enchaîne.
    universes = expect(host.get('/games/universes'), 200, 'étape univers').json()['items']
    universe = next(u for u in universes if u['id'] == 'codex:universe/phare-des-brumes')
    scenarios = expect(host.get('/games/scenarios', params={'universe_ref': universe['id']}), 200,
                       'étape scénario').json()['items']
    scenario = next(s for s in scenarios if s['id'] == 'codex:scenario/lumiere-disparue')
    lobby = expect(host.send('POST', '/games', {'universe_ref': universe['id'], 'edition_id': universe['edition_id'],
        'scenario': {'id': scenario['id'], 'name': scenario['name']}, 'gm_type': 'ai', 'expected_players': 2,
        'lang': 'fr'}), 201, 'lancer la partie').json()
    ident = lobby['session_id'].removeprefix('session/')
    table = lobby['table']
    if not (table.get('table_ready') and table.get('ai_gm') == 'waiting_start'):
        raise ParcoursError('salon : table non préparée ' + json.dumps(table))
    qr = host.client.get(lobby['qr_url'])
    if qr.status_code != 200 or b'<svg' not in qr.content:
        raise ParcoursError('salon : QR code absent')

    # P-5 : la TV affiche son propre code, sans compte ; l'hôte la rattache depuis le hub.
    tv = httpx.Client(base_url=stack.urls['table'], timeout=30, trust_env=False)
    page = tv.get('/tv')
    found = re.search(r'class="tv-code"[^>]*>([^<]+)<', page.text)
    if page.status_code != 200 or not found:
        raise ParcoursError(f'TV : pas de code affiché ({page.status_code})')
    code_tele = found.group(1).strip()
    expect(host.send('POST', f'/games/{ident}/tv', {'code': code_tele}), 200, 'rattacher la télé')
    paired = tv.get('/tv', follow_redirects=False)
    if paired.status_code != 303 or paired.headers['location'] != f'/sessions/{ident}/tv':
        raise ParcoursError(f'rattachement TV : {paired.status_code} {paired.headers.get("location")}')

    # R-1 : la joueuse suit le lien, choisit un prêt-à-jouer et l'audio privé, en un seul écran.
    player = Browser(stack, 'joueuse')
    token = lobby['join_url'].rsplit('/', 1)[1]
    expect(player.send('POST', '/join', {'token': token}), 200, 'rejoindre')
    seat = expect(player.get(f'/games/{ident}/seat'), 200, 'écran rejoindre').json()
    pregen = next(p for p in seat['pregens'] if p['id'] == 'magicien-humain')
    seat = expect(player.send('PUT', f'/games/{ident}/seat', {'pregen': pregen['id'], 'private_audio': True}), 200,
                  'choisir son perso').json()
    if seat['status'] != 'ready' or not seat['character_ref']:
        raise ParcoursError('joueuse non prête : ' + json.dumps(seat))
    lobby = expect(host.get(f'/games/{ident}'), 200, 'salon').json()
    statuses = [(p['username'], p['status'], p['private_audio']) for p in lobby['players']]
    if statuses != [('joueuse', 'ready', True)] or not lobby['can_start']:
        raise ParcoursError('salon : statut des joueurs ' + json.dumps(statuses))

    # OT-1 : « Démarrer la partie » — le hub appelle « prépare-toi », qui branche le MJ IA.
    lobby = expect(host.send('POST', f'/games/{ident}/start'), 200, 'démarrer').json()
    if lobby['state'] != 'running' or lobby['table'].get('status') != 'ready' or lobby['table'].get('ai_gm') != 'connected':
        raise ParcoursError('démarrage : ' + json.dumps(lobby['table']))
    if lobby['table'].get('roster') != [seat['character_ref']]:
        raise ParcoursError('roster du MJ IA : ' + json.dumps(lobby['table']))
    tv_context = tv.get(f'/api/v1/sessions/{ident}/browser-context')
    if tv_context.status_code != 200 or not tv_context.json().get('tv'):
        raise ParcoursError(f'TV : {tv_context.status_code} {tv_context.text[:300]}')

    # 3 tours joués par la joueuse ; personne n'intervient côté table ni MJ.
    table_api = httpx.Client(base_url=stack.urls['table'] + f'/api/v1/sessions/{ident}', timeout=60, trust_env=False)
    turns = []
    for text in TURNS:
        expect(player.send('PUT', f'/sessions/{ident}/presence', {'character_ref': seat['character_ref']}), 200,
               'présence')
        bearer = {'Authorization': 'Bearer ' + player.token('rpg-table')}
        queued = expect(table_api.post('/actions', headers=bearer, json={'operation_id': str(uuid.uuid4()),
            'text': text, 'character_ref': seat['character_ref'], 'lang': 'fr'}), 202, 'action').json()
        done = poll(lambda: table_api.get('/actions/' + queued['action_id'].removeprefix('action/'), headers=bearer).json(),
                    lambda v: v.get('status') not in ('queued', 'running'), 'tour')
        if done.get('status') != 'completed':
            raise ParcoursError('tour non terminé : ' + json.dumps(done, ensure_ascii=False)[:800])
        turns.append(done)
    bearer = {'Authorization': 'Bearer ' + player.token('rpg-table')}
    events = expect(table_api.get('/events', headers=bearer, params={'limit': 200}), 200, 'journal').json()['items']
    narrations = [e['payload'].get('data', {}).get('text') for e in events if e.get('type') == 'agent.narration']
    if len(narrations) != 3 or not all(isinstance(t, str) and len(t) >= 20 for t in narrations):
        raise ParcoursError('narrations du MJ IA : ' + json.dumps(narrations, ensure_ascii=False))
    gm_turns = {t.get('gm_turn_id') for t in turns}
    if None in gm_turns or len(gm_turns) != 3:
        raise ParcoursError('tours du MJ IA : ' + json.dumps(turns, ensure_ascii=False)[:600])
    # La TV voit la partie publique (les narrations), sans compte et en lecture seule.
    tv_events = expect(tv.get(f'/api/v1/sessions/{ident}/events', params={'limit': 200}), 200, 'événements TV').json()
    tv_narrations = [e for e in tv_events['items'] if e.get('type') == 'agent.narration']
    if len(tv_narrations) != 3:
        raise ParcoursError(f'TV : {len(tv_narrations)} narrations visibles')
    return {'session_id': lobby['session_id'], 'tours': len(turns), 'narrations': len(narrations),
            'joueurs': statuses, 'code_tele': code_tele, 'textes': narrations,
            'events': [e.get('type') for e in events]}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--json-out', type=pathlib.Path)
    p.add_argument('--keep', type=pathlib.Path, help='dossier de travail conservé (journaux des services)')
    a = p.parse_args(argv)
    try:
        garde_production(os.environ)
        reason = missing_reason()
        if reason:
            raise ParcoursError(reason)
        folder = a.keep or pathlib.Path(tempfile.mkdtemp(prefix='e2e-lancer-partie-'))
        folder.mkdir(parents=True, exist_ok=True)
        stack = Stack(folder).start()
        try:
            summary = parcours(stack)
        except ParcoursError:
            for name in SERVICES:
                print(f'--- {name}.log ---\n{stack.log(name, 1200)}', file=sys.stderr)
            raise
        finally:
            stack.stop()
            if not a.keep:
                shutil.rmtree(folder, ignore_errors=True)
    except ParcoursError as e:
        print(f'ECHEC {e}', file=sys.stderr)
        return 1
    if a.json_out:
        a.json_out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print('OK lancer une partie -> rejoindre -> 3 tours (MJ IA factice) :', json.dumps(
        {k: summary[k] for k in ('tours', 'narrations', 'joueurs', 'code_tele')}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

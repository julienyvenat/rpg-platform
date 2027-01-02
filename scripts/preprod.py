#!/usr/bin/env python3
"""Données et contrôles de la préprod (CDC « Documentation de mise en préprod et en production », lots 1 et 3).

    scripts/platform.sh -p rpgplat-preprod preprod seed     # comptes de test, univers et parties « Le Phare des Brumes »
    scripts/platform.sh -p rpgplat-preprod preprod verify   # que des données de test (DOC-15, DOC-16) ; liste de contrôle
    scripts/platform.sh -p rpgplat-preprod preprod roles    # tests de sécurité par rôle de la checklist (DOC-9)
    scripts/platform.sh -p rpgplat-preprod preprod restore-test --identity <fichier>   # test de restauration (DOC-12)
    scripts/platform.sh -p rpgplat-preprod preprod doc-en-retard   # répétition : doc en retard => deploy refusé (DOC-25)

Refuse de partir (code 2, avant toute action) hors d'un projet `rpgplat-preprod*` dont le domaine commence par
`preprod.` : ce script n'écrit jamais dans la production. Bibliothèque standard seulement (Python du NAS).

Comptes : `preprod-admin` (administrateur), `preprod-mj` (MJ humain), `preprod-hote` (hôte d'une partie au MJ IA) et
`preprod-joueur1` à `3`. Ils sont créés par `rpg-hub bootstrap-admin` / `create-user` dans le conteneur du hub, au travers
d'un terminal (ces commandes l'exigent). Les mots de passe sont tirés au hasard et rangés dans `.local/preprod-comptes.json`
(mode 600, hors git) avec les liens d'invitation des parties ; ils ne sont jamais affichés.
"""
import argparse
import http.cookiejar
import json
import os
import pty
import re
import secrets
import select
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
# Dossier de travail : RPG_PLATFORM_ROOT le sépare des scripts pour la commande restreinte des agents de déploiement.
ROOT = Path(os.environ.get('RPG_PLATFORM_ROOT') or SCRIPTS.parent).resolve()
sys.path.insert(0, str(SCRIPTS))
from importlib import import_module  # noqa: E402

read_value = import_module('env-value').read_value

EDITION = 'dnd5e-srd-5.2.1'
DEMO = SCRIPTS.parent / 'recette/phare-des-brumes.json'  # ancienne démo, encore semée par la recette Claude
# Démo de recette (CDC « Parcours jusqu'à la première séance », lot 0) : contenu servi par le codex, liste de contrôle ici.
CHECKLIST = SCRIPTS.parent / 'recette/demo/liste-de-controle.json'
ADMIN = 'preprod-admin'
MJ, HOTE = 'preprod-mj', 'preprod-hote'
JOUEURS = ['preprod-joueur1', 'preprod-joueur2', 'preprod-joueur3']
ACCOUNTS = [ADMIN, MJ, HOTE, *JOUEURS]
# Une partie par meneur : le MJ mène lui-même, l'hôte lance une partie au MJ IA. Même scénario de démo, univers séparés
# (seul le créateur d'un univers peut y rattacher une campagne).
GAMES = {MJ: ('cote-des-brumes', 'human'), HOTE: ('cote-des-brumes-ia', 'ai')}
SECRETS = '.local/preprod-comptes.json'
# Laissés par la démo en deux clics du hub (rpg_hub/core/demo.py) : son compte système, inscriptible par personne, et
# un univers par version du paquet de démo. Ni vrai compte ni vrai univers.
DEMO_HOST = '@demo'
DEMO_UNIVERSE = re.compile(r'universe/demo-[0-9a-f]{12}')
# Créés par la démo de recette à sa première exécution (scripts/recette-demo.py) : univers de test, pas de partie semée.
# Station Kepler : la campagne Starfinder 2e du passage systemes-de-regles ; l'Archipel des Vents : le passage partage-univers.
RECETTE_UNIVERSES = ('universe/station-kepler', 'universe/archipel-des-vents')


class Refused(Exception):
    """Cible qui n'est pas une préprod : rien n'a été fait."""


def target(root, project, environ):
    """Domaine de la préprod, ou Refused si le projet ou le domaine pourraient être ceux de la production."""
    if not re.fullmatch(r'rpgplat-preprod[a-z0-9-]*', project or ''):
        raise Refused(f"projet '{project}' : ce script ne vise qu'une préprod (-p rpgplat-preprod)")
    domain = read_value(root, 'PLATFORM_DOMAIN', environ)
    if not domain.startswith('preprod.'):
        raise Refused(f"PLATFORM_DOMAIN '{domain}' : le domaine d'une préprod commence par 'preprod.'")
    return domain


# ------------------------------------------------------------------------------------------------ fichier des comptes
def load_secrets(root):
    path = root / SECRETS
    return json.loads(path.read_text()) if path.exists() else {}


def save_secrets(root, data):
    path = root / SECRETS
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)  # jamais à travers un lien
    with os.fdopen(fd, 'w') as out:
        json.dump(data, out, indent=1, sort_keys=True)
    os.replace(tmp, path)


# ------------------------------------------------------------------------------------------------ comptes (terminal)
def create_account(command, username, password, timeout=60):
    """Répond aux invites de `rpg-hub create-user` / `bootstrap-admin` dans un pseudo-terminal. Vrai si le compte est créé.

    `command` : par exemple ['docker', 'exec', '-it', 'rpgplat-preprod-rpg-hub-1', 'rpg-hub', 'create-user']."""
    answers = [username, password, password]
    leader, follower = pty.openpty()
    proc = subprocess.Popen(command, stdin=follower, stdout=follower, stderr=follower, close_fds=True,
                            start_new_session=True)
    os.close(follower)
    output, answered, deadline = b'', 0, time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            ready, _, _ = select.select([leader], [], [], 0.2)
            if ready:
                try:
                    chunk = os.read(leader, 4096)
                except OSError:  # le processus a fermé le terminal
                    break
                if not chunk:
                    break
                output += chunk
                # Chaque invite (« Username: », « Password: », « Confirm password: ») reçoit la réponse suivante.
                if answers and re.search(rb'(Username|Password|password): *$', output[answered:]):
                    os.write(leader, answers.pop(0).encode() + b'\n')
                    answered = len(output)
            elif proc.poll() is not None:
                break
    finally:
        os.close(leader)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    return proc.returncode == 0 and b'Created: user/' in output


def hub_command(project, admin):
    return ['docker', 'exec', '-it', f'{project}-rpg-hub-1', 'rpg-hub', 'bootstrap-admin' if admin else 'create-user']


# ------------------------------------------------------------------------------------------------ HTTP (urllib)
class Http:
    """Transport HTTPS minimal ; remplacé par un faux dans les tests."""

    def __init__(self):
        self.jars = {}

    def __call__(self, user, method, url, headers, body):
        jar = self.jars.setdefault(user, http.cookiejar.CookieJar())
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        # Octets (image, son téléversés) envoyés tels quels, avec leur Content-Type dans `headers` ; sinon du JSON.
        data = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, method=method,
                                         headers={'Content-Type': 'application/json', **headers})
        try:
            with opener.open(request, timeout=60) as response:
                status, raw, retry, kind = response.status, response.read(), None, response.headers.get_content_type()
        except urllib.error.HTTPError as error:
            status, raw, retry = error.code, error.read(), error.headers.get('Retry-After')
            kind = error.headers.get_content_type()
        if kind == 'application/pdf' or kind.startswith(('image/', 'audio/')):  # PDF, images, morceaux : les octets tels quels
            return status, raw, retry
        try:
            value = json.loads(raw) if raw else None
        except ValueError:
            value = None
        return status, value, retry


# Juste après un (re)démarrage du hub (restauration, up), Traefik n'a pas encore republié sa route : 404, ou 502 à 504.
ROUTE_PENDING = (404, 502, 503, 504)
TOKEN_MARGIN_S = 60  # jeton du hub renouvelé une minute avant son expiration


class Member:
    """Session hub d'un compte de test (cookie + CSRF) et jetons par audience, comme e2e/lib.py."""

    def __init__(self, platform, name, password):
        self.platform, self.name, self.tokens = platform, name, {}
        limited = routing = 0
        while True:
            status, body, retry = platform.call(name, 'POST', 'hub', '/api/v1/auth/login',
                                                {'Origin': platform.origin('hub')},
                                                {'username': name, 'password': password})
            if status == 429 and limited < 5:  # Traefik limite la connexion (10/min, rafale 5)
                limited += 1
                platform.sleep(float(retry or 15) + 1)
            elif status in ROUTE_PENDING and routing < 30:  # hub redémarré : Traefik republie sa route avec retard
                routing += 1
                platform.sleep(3)
            else:
                break
        if status != 200:
            raise RuntimeError(f'connexion de {name} refusée (HTTP {status})')
        self.csrf, self.sub = body['csrf_token'], body['user']['id']

    def token(self, audience):
        """Jeton gardé jusqu'à une minute de son expiration (900 s au plus) : une recette longue le renouvelle."""
        token, expires = self.tokens.get(audience, (None, 0))
        if self.platform.clock() >= expires - TOKEN_MARGIN_S:
            status, body, _ = self.platform.call(self.name, 'POST', 'hub', '/api/v1/auth/token',
                                                 {'Origin': self.platform.origin('hub'), 'X-CSRF-Token': self.csrf},
                                                 {'audience': audience})
            if status != 200:
                raise RuntimeError(f'jeton {audience} refusé à {self.name} (HTTP {status})')
            token = body['access_token']
            self.tokens[audience] = token, self.platform.clock() + float(body.get('expires_in') or 300)
        return token

    def forget(self):
        """Les jetons portent les univers et campagnes du compte au moment de leur émission."""
        self.tokens = {}

    def api(self, method, service, path, body=None, headers=None):
        headers = {'Authorization': 'Bearer ' + self.token('rpg-' + service), **(headers or {})}
        status, value, _ = self.platform.call(self.name, method, service, path, headers, body)
        return status, value

    def browser(self, method, path, body=None):
        """Page du hub ouverte par la session du navigateur (cookie et CSRF), sans jeton : « Mes limites » n'accepte que
        celle-ci (garde-fous GF-3)."""
        headers = {'Origin': self.platform.origin('hub'), 'X-CSRF-Token': self.csrf}
        status, value, _ = self.platform.call(self.name, method, 'hub', path, headers, body)
        return status, value


class Platform:
    def __init__(self, domain, transport, sleep=time.sleep, clock=time.monotonic):
        self.domain, self.transport, self.sleep, self.clock = domain, transport, sleep, clock

    def origin(self, service):
        return f'https://{service}.{self.domain}'

    def call(self, user, method, service, path, headers, body=None):
        return self.transport(user, method, self.origin(service) + path, headers, body)


# ------------------------------------------------------------------------------------------------ seed
def expect(status, accepted, what):
    if status not in accepted:
        raise RuntimeError(f'{what} : HTTP {status}')


def demo_package(member):
    """Paquet de la démo de recette servi par le codex déployé (univers, fiches, passages, personnages prêts)."""
    status, demo = member.api('GET', 'codex', '/api/v1/demo')
    expect(status, (200,), 'lecture de la démo de recette du codex')
    return demo


def contains(stored, wanted):
    """Le codex enregistre aussi les valeurs par défaut de `data` (listes vides, `overrides`…) : seul compte ce que la
    démo fixe."""
    if isinstance(wanted, dict):
        return isinstance(stored, dict) and all(contains(stored.get(key), value) for key, value in wanted.items())
    if isinstance(wanted, list) and wanted:
        return isinstance(stored, list) and len(stored) == len(wanted) and all(map(contains, stored, wanted))
    return stored == wanted


def update_entity(member, slug, entity):
    """Fiche déjà semée : remise au contenu de la démo si elle a changé depuis (passage ajouté ou modifié)."""
    path = f"/api/v1/universes/{slug}/entities/{entity['id']}"
    status, current = member.api('GET', 'codex', path + '?view=bilingual')
    expect(status, (200,), f"lecture de la fiche {entity['id']}")
    wanted = {'visibility': 'gm', 'field_visibility': {}, 'data': {}, 'body': None, **entity}
    changes = {key: wanted[key] for key in ('name', 'body', 'visibility', 'field_visibility') if current.get(key) != wanted[key]}
    if not contains(current.get('data'), wanted['data']):
        changes['data'] = wanted['data']
    if changes:
        status, _ = member.api('PATCH', 'codex', path, {'expected_revision': current['revision'], **changes})
        expect(status, (200,), f"mise à jour de la fiche {entity['id']}")


def seed_random_table(member, slug, table, update):
    """Table aléatoire de l'univers (passage tables-aleatoires) : créée une fois ; `update` la remet au contenu du paquet."""
    base = f'/api/v1/universes/{slug}/random-tables'
    status, _ = member.api('POST', 'codex', base, table)
    expect(status, (201, 409), f"table {table['id']} de universe/{slug}")
    if status != 409 or not update:
        return
    path = f"{base}/{table['id'].removeprefix('random-table/')}"
    status, current = member.api('GET', 'codex', path)
    expect(status, (200,), f"lecture de la table {table['id']}")
    changes = {key: table[key] for key in ('name', 'category', 'rows') if not contains(current.get(key), table[key])}
    if changes:
        status, _ = member.api('PATCH', 'codex', path, {'expected_revision': current['revision'], **changes})
        expect(status, (200,), f"mise à jour de la table {table['id']}")


def seed_map(member, slug, card):
    """Carte de la démo (passage carte-du-monde) : importée une fois avec ses lieux, puis ses zones ; lieux et zones sont
    remis au contenu du paquet s'ils en diffèrent (carte déjà là, ou zones manquantes après une mise en place coupée)."""
    base = f'/api/v1/universes/{slug}/maps'
    status, current = member.api('POST', 'codex', base + '/import', {k: v for k, v in card.items() if k != 'areas'})
    expect(status, (201, 409), f"carte {card['id']} de universe/{slug}")
    path = f"{base}/{card['id'].removeprefix('map/')}"
    if status == 409:
        status, current = member.api('GET', 'codex', path)
        expect(status, (200,), f"lecture de la carte {card['id']}")
    placed = {p.get('location_id'): p for p in current.get('places') or []}
    if any(not contains(placed.get(p['location_id']), {'known': False, **p}) for p in card.get('places') or []):
        status, current = member.api('PUT', 'codex', path + '/places', {
            'expected_revision': current['revision'], 'places': [{'known': False, **p} for p in card['places']]})
        expect(status, (200,), f"lieux de la carte {card['id']}")
    if card.get('areas') and not contains(current.get('areas'), card['areas']):
        status, _ = member.api('PUT', 'codex', path + '/areas', {'expected_revision': current['revision'], 'areas': card['areas']})
        expect(status, (200,), f"zones de la carte {card['id']}")


def seed_universe(member, slug, demo, update=False):
    """Univers, fiches, tables aléatoires et cartes de la démo ; `update` remet à jour les fiches déjà présentes (sinon elles restent telles quelles)."""
    universe = 'universe/' + slug
    status, _ = member.api('GET', 'codex', f'/api/v1/universes/{slug}')
    if status == 404:
        status, _ = member.api('POST', 'codex', '/api/v1/universes', {
            'id': universe, 'owner_sub': member.sub, 'edition_id': EDITION,
            'name': demo['universe']['name'], 'description': demo['universe']['description']})
        expect(status, (201,), f'création de {universe}')
        member.forget()  # le nouveau jeton porte l'univers créé
    else:
        expect(status, (200,), f'lecture de {universe}')
    for entity in demo['entities']:
        status, _ = member.api('POST', 'codex', f'/api/v1/universes/{slug}/entities',
                               {'universe_id': universe, 'visibility': 'gm', 'data': {}, **entity})
        expect(status, (201, 409), f"fiche {entity['id']} de {universe}")  # 409 : déjà là (relance)
        if status == 409 and update:
            update_entity(member, slug, entity)
    for table in demo.get('random_tables') or []:
        seed_random_table(member, slug, table, update)
    for card in demo.get('maps') or []:
        seed_map(member, slug, card)
    return universe


def seed(root, platform, create, out=print):
    data = load_secrets(root)
    accounts = data.setdefault('accounts', {})
    for name in ACCOUNTS:
        account = accounts.setdefault(name, {'password': secrets.token_urlsafe(24), 'created': False})
        save_secrets(root, data)  # le mot de passe est gardé avant d'être donné au hub
        if account['created']:
            out(f'compte {name} : déjà créé')
            continue
        if not create(name, account['password'], name == ADMIN):
            raise RuntimeError(f'création du compte {name} refusée par le hub (nom déjà pris par un autre mot de passe ?)')
        account['created'] = True
        save_secrets(root, data)
        out(f'compte {name} : créé')
    members = {name: Member(platform, name, accounts[name]['password']) for name in ACCOUNTS}
    demo = demo_package(members[MJ])
    games = data.setdefault('games', {})
    for owner, (slug, gm_type) in GAMES.items():
        member = members[owner]
        universe = seed_universe(member, slug, demo, update=True)
        out(f"univers {universe} : « {demo['universe']['name']['fr']} », {len(demo['entities'])} fiches (propriétaire {owner})")
        if slug not in games:
            status, lobby = member.api('POST', 'hub', '/api/v1/games', {
                'universe_ref': 'codex:' + universe, 'edition_id': EDITION, 'gm_type': gm_type,
                'expected_players': len(JOUEURS), 'lang': 'fr',
                'scenario': {'id': 'codex:' + demo['scenario'], 'name': 'Le Phare des Brumes'}})
            expect(status, (200, 201), f'partie de {owner}')
            games[slug] = {'campaign': lobby['campaign_id'], 'session': lobby['session_id'],
                           'join_url': lobby['join_url'], 'gm_type': gm_type, 'owner': owner, 'joined': []}
            save_secrets(root, data)
        game = games[slug]
        for name in JOUEURS:
            if name in game['joined']:
                continue
            status, _ = members[name].api('POST', 'hub', '/api/v1/join', {'token': game['join_url'].rsplit('/', 1)[1]})
            expect(status, (200, 201), f'{name} rejoint la partie de {owner}')
            game['joined'].append(name)
            save_secrets(root, data)
        out(f"partie « Le Phare des Brumes » ({'MJ IA' if gm_type == 'ai' else 'MJ humain'}) : {game['campaign']}, "
            f"hôte {owner}, {len(game['joined'])} joueurs")
    out(f'données de test en place ; mots de passe et liens d’invitation : {SECRETS} (mode 600, jamais affichés)')


# ------------------------------------------------------------------------------------------------ contrôles
class Report:
    def __init__(self, out=print):
        self.out, self.fails = out, 0

    def check(self, label, ok):
        self.out(('PASS  ' if ok else 'FAIL  ') + label)
        self.fails += 0 if ok else 1


def psql(project, role, sql):
    """Requête en lecture dans le conteneur PostgreSQL de la préprod ; mot de passe lu dans le conteneur (smoke-test.sh)."""
    var = role.upper() + '_DB_PASSWORD'
    command = ['docker', 'exec', f'{project}-rpg-postgres-1', 'bash', '-c',
               f'PGPASSWORD="${var}" PGCONNECT_TIMEOUT=5 psql -X -h 127.0.0.1 -U {role} -d {role} -tAc \'{sql}\'']
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise RuntimeError(f'lecture de la base {role} impossible')
    return sorted(line for line in result.stdout.splitlines() if line)


# Le collecteur mesure toutes les 30 s et le hub tient un état de plus de 90 s pour périmé : deux minutes laissent
# le temps d'une première collecte après un démarrage.
HEALTH_WAIT_S, HEALTH_STEP_S = 120, 10
HEALTH_CAUSES = ('voyant de santé « inconnu » : causes à regarder : SANTE_API_TOKEN absent du .env '
                 '(`scripts/platform.sh env-init`, ou ajout à la main selon docs/deploiement/04-secrets.md), '
                 'conteneur rpg-sante arrêté, collecte arrêtée (`scripts/platform.sh logs rpg-sante`)')


def check_health_light(report, platform, member):
    """Le voyant du hub (`GET /api/v1/health/status`) doit avoir un niveau ; `orange` ou `red` (un service en panne) se
    lit sur la page santé et n'échoue pas ici. Aucune lecture du `.env`."""
    waited = 0
    while True:
        status, body = member.api('GET', 'hub', '/api/v1/health/status')
        level = body.get('level') if status == 200 and isinstance(body, dict) else None
        if level not in (None, 'unknown') or waited >= HEALTH_WAIT_S:
            break
        platform.sleep(HEALTH_STEP_S)
        waited += HEALTH_STEP_S
    if level in (None, 'unknown'):
        report.check(HEALTH_CAUSES + ('' if level else f' (réponse du hub : HTTP {status})'), False)
    else:
        report.check(f'voyant de santé : niveau {level}', True)


def verify(root, platform, query, out=print):
    """DOC-15/16 : seuls les comptes et univers de test existent, et les comptes fonctionnent."""
    report, data = Report(out), load_secrets(root)
    accounts = data.get('accounts', {})
    report.check(f'comptes du hub = {", ".join(ACCOUNTS)} (aucun vrai compte)',
                 [u for u in query('hub', 'SELECT username FROM "user"') if u != DEMO_HOST] == sorted(ACCOUNTS))
    expected = sorted('universe/' + slug for slug, _ in GAMES.values())
    # Chaque partie a sa version de l'univers (ligne `<base>-v-<hex>` de codex_universe) : ramenée à sa base.
    found = query('codex', 'SELECT DISTINCT COALESCE(v.base_id, u.id) FROM codex_universe u '
                           'LEFT JOIN codex_universe_version v ON v.universe_id = u.id')
    found = [ref for ref in found if not DEMO_UNIVERSE.fullmatch(ref) and ref not in RECETTE_UNIVERSES]
    report.check(f'univers du codex = {", ".join(expected)} (aucun vrai univers)'
                 + ('' if found == expected else f' ; trouvés : {", ".join(found) or "aucun"}'), found == expected)
    members = {}
    for name in ACCOUNTS:
        try:
            members[name] = Member(platform, name, accounts[name]['password'])
        except (KeyError, RuntimeError):
            members[name] = None
        report.check(f'connexion de {name}', members[name] is not None)
    for slug, game in sorted(data.get('games', {}).items()):
        for name in [game['owner'], *JOUEURS]:
            ok = members.get(name) is not None and \
                members[name].api('GET', 'hub', '/api/v1/campaigns/' + game['campaign'].split('/', 1)[1])[0] == 200
            report.check(f'{name} voit la campagne de {slug}', ok)
    if len(data.get('games', {})) != len(GAMES):
        report.check('parties de démo créées (lancer `preprod seed`)', False)
    if members.get(ADMIN) is not None:
        check_health_light(report, platform, members[ADMIN])
        try:
            demo = demo_package(members[ADMIN])
        except RuntimeError:  # codex déployé sans la démo de recette
            report.check('liste de contrôle : démo de recette lue dans le codex (GET /api/v1/demo)', False)
        else:
            check_checklist(report, demo)
    return report.fails


def check_checklist(report, demo):
    """PRS-13/14 : chaque passage activé de la démo a ses étapes, et chaque étape vise un passage de la démo."""
    steps = json.loads(CHECKLIST.read_text(encoding='utf-8'))['steps']
    passages = {passage['id']: passage['enabled'] for passage in demo['passages']}
    covered = {step['passage'] for step in steps}
    missing = sorted(p for p, enabled in passages.items() if enabled and p not in covered)
    unknown = sorted(covered - set(passages))
    report.check('liste de contrôle : des étapes pour chaque passage activé de la démo'
                 + (f" ; sans étape : {', '.join(missing)}" if missing else ''), not missing)
    report.check('liste de contrôle : chaque étape vise un passage de la démo'
                 + (f" ; passages inconnus : {', '.join(unknown)}" if unknown else ''), not unknown)


def roles(root, platform, out=print):
    """Tests de sécurité par rôle (checklist avant production, DOC-9) : chaque rôle n'atteint que ce qui lui revient."""
    report, data = Report(out), load_secrets(root)
    games = data['games']
    mj_game, ia_game = games['cote-des-brumes'], games['cote-des-brumes-ia']
    mj_campaign = '/api/v1/campaigns/' + mj_game['campaign'].split('/', 1)[1]
    members = {name: Member(platform, name, data['accounts'][name]['password']) for name in ACCOUNTS}
    joueur, mj, hote, admin = members[JOUEURS[0]], members[MJ], members[HOTE], members[ADMIN]
    denied = (401, 403, 404)

    ia_session = ia_game['session'].split('/', 1)[1]
    for service, path in (('hub', mj_campaign), ('codex', '/api/v1/universes/cote-des-brumes'),
                          ('characters', '/api/v1/characters'), ('table', f'/api/v1/sessions/{ia_session}/state')):
        status, _, _ = platform.call('anonyme', 'GET', service, path, {})
        report.check(f'anonyme : GET {service} {path} refusé (401)', status == 401)
    report.check('MJ : lit sa campagne', mj.api('GET', 'hub', mj_campaign)[0] == 200)
    report.check('MJ : lit la fiche « MJ seul » du scénario',
                 mj.api('GET', 'codex', '/api/v1/universes/cote-des-brumes/entities/scenario/phare-des-brumes')[0] == 200)
    report.check('joueur : lit la campagne qu’il a rejointe', joueur.api('GET', 'hub', mj_campaign)[0] == 200)
    report.check('joueur : ne lit pas la fiche « MJ seul » du scénario',
                 joueur.api('GET', 'codex', '/api/v1/universes/cote-des-brumes/entities/scenario/phare-des-brumes')[0]
                 in denied)
    report.check('joueur : ne renomme pas la campagne du MJ',
                 joueur.api('PATCH', 'hub', mj_campaign,  # corps complet : sinon le hub répond 422 sans tester l'accès
                            {'expected_version': 1, 'names': {'fr': 'x', 'en': 'x'}, 'gm_type': 'human'})[0]
                 in denied)
    report.check('joueur : n’invite personne dans la campagne du MJ',
                 joueur.api('POST', 'hub', mj_campaign + '/invitations')[0] in denied)
    report.check('joueur : ne démarre pas la partie de l’hôte',
                 joueur.api('POST', 'hub', f'/api/v1/games/{ia_session}/start')[0] in denied)
    report.check('hôte : ne lit pas l’univers du MJ',
                 hote.api('GET', 'codex', '/api/v1/universes/cote-des-brumes')[0] in denied)
    report.check('hôte : ne lit pas la campagne du MJ', hote.api('GET', 'hub', mj_campaign)[0] in denied)
    report.check('administrateur sans appartenance : ne lit pas la campagne du MJ',
                 admin.api('GET', 'hub', mj_campaign)[0] in denied)
    return report.fails


BACKUP_FILES = [f'db/{db}.dump.age' for db in ('hub', 'table', 'codex', 'media', 'characters', 'gm_agents')] + \
    [f'volumes/{volume}.tar.age' for volume in ('hub_data', 'media_data')]


def restore_test(root, platform, project, identity, run, out=print, now=time.strftime):
    """Test de restauration régulier (DOC-12) : sauvegarde, renommage de la campagne du MJ, restauration, nom d'avant revenu.

    `run(args)` lance `scripts/platform.sh -p <projet> <args…>` et rend son code de sortie."""
    report, data = Report(out), load_secrets(root)
    password = data['accounts'][MJ]['password']
    campaign = '/api/v1/campaigns/' + data['games']['cote-des-brumes']['campaign'].split('/', 1)[1]
    status, before = Member(platform, MJ, password).api('GET', 'hub', campaign)
    expect(status, (200,), 'lecture de la campagne du MJ')
    stamp = now('%Y%m%dT%H%M%S')
    backup = root / 'backups' / f'{project}-{stamp}'
    report.check(f'sauvegarde {backup.name}', run(['backup', str(backup)]) == 0)
    report.check('la sauvegarde contient les bases et les médias',
                 all((backup / name).is_file() and (backup / name).stat().st_size for name in BACKUP_FILES))
    if report.fails:
        return report.fails
    marker = f'test de restauration {stamp}'
    status, _ = Member(platform, MJ, password).api('PATCH', 'hub', campaign, {
        'names': {'fr': marker, 'en': marker}, 'gm_type': before['gm_type'], 'expected_version': before['version']})
    report.check('campagne du MJ renommée après la sauvegarde', status == 200)
    restored = run(['restore', str(backup), '--yes', '--identity', identity]) == 0
    report.check('restauration de la sauvegarde', run(['up']) == 0 and restored)  # up dans tous les cas : préprod relancée
    status, after = Member(platform, MJ, password).api('GET', 'hub', campaign)
    report.check(f"campagne du MJ revenue à son nom d'avant (« {before['names'].get('fr')} »)",
                 status == 200 and after['names'] == before['names'])
    report.check('santé après restauration (smoke)', run(['smoke']) == 0)
    out(f"test de restauration du {now('%d/%m/%Y')} : {'FAIL' if report.fails else 'PASS'} (à noter dans le rapport)")
    return report.fails


def doc_lag_test(root, run, out=print):
    """Répétition (lot 6, DOC-25) : `deploy` refuse une version de rpg-platform dont la documentation est en retard (code 3),
    avant toute sauvegarde ou mise à jour. La version essayée est un commit jetable : la version en place plus un secret
    absent de docs/deploiement/, écrit par la plomberie git (ni extrait, ni rattaché à une branche, ni poussé).

    `run(args)` lance `scripts/platform.sh -p <projet> <args…>` et rend son code de sortie et sa sortie d'erreur."""
    report = Report(out)
    git = lambda *args, **kw: subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True,  # noqa: E731
                                             text=True, **kw).stdout.strip()
    head, backups = git('rev-parse', 'HEAD'), root / 'backups'
    before = sorted(backups.iterdir()) if backups.is_dir() else []
    env_example = git('show', 'HEAD:.env.example') + '\nREPETITION_DOC_EN_RETARD_API_KEY=\n'
    blob = git('hash-object', '-w', '--stdin', input=env_example)
    index = root / git('rev-parse', '--git-path', 'repetition-index')  # relatif à root, ou absolu (worktree)
    try:
        env = {**os.environ, 'GIT_INDEX_FILE': str(index), 'GIT_AUTHOR_NAME': 'repetition', 'GIT_AUTHOR_EMAIL': 'repetition@preprod',
               'GIT_COMMITTER_NAME': 'repetition', 'GIT_COMMITTER_EMAIL': 'repetition@preprod'}
        git('read-tree', head, env=env)
        git('update-index', '--cacheinfo', f'100644,{blob},.env.example', env=env)
        lagging = git('commit-tree', git('write-tree', env=env), '-p', head, '-m', 'répétition : secret non documenté',
                      env=env)
    finally:
        index.unlink(missing_ok=True)
    code, errors = run(['deploy', '--yes', f'rpg-platform={lagging}'])
    sys.stderr.write(errors)
    report.check('documentation en retard : mise en production refusée (code 3)',
                 code == 3 and 'REPETITION_DOC_EN_RETARD_API_KEY' in errors)
    after = sorted(backups.iterdir()) if backups.is_dir() else []
    report.check("rien n'a été sauvegardé ni mis à jour", git('rev-parse', 'HEAD') == head and after == before)
    return report.fails


def main(argv=None, environ=None):
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('-p', dest='project', default=environ.get('RPG_PROJECT', ''))
    parser.add_argument('command', choices=['seed', 'verify', 'roles', 'restore-test', 'doc-en-retard'])
    parser.add_argument('--identity', default=environ.get('RESTORE_AGE_IDENTITY', ''),
                        help='identité age privée de la préprod (restore-test)')
    args = parser.parse_args(argv)
    if args.command == 'restore-test' and not args.identity:
        parser.error('restore-test exige --identity <fichier> (ou RESTORE_AGE_IDENTITY)')
    try:
        domain = target(ROOT, args.project, environ)
    except Refused as refused:
        print('erreur : ' + str(refused), file=sys.stderr)
        return 2
    platform = Platform(domain, Http())
    run = lambda command: subprocess.run([str(SCRIPTS / 'platform.sh'), '-p', args.project, *command]).returncode  # noqa: E731
    try:
        if args.command == 'seed':
            seed(ROOT, platform, lambda name, password, admin: create_account(
                hub_command(args.project, admin), name, password))
            return 0
        if args.command == 'restore-test':
            fails = restore_test(ROOT, platform, args.project, args.identity, run)
        elif args.command == 'doc-en-retard':
            fails = doc_lag_test(ROOT, lambda command: (lambda done: (done.returncode, done.stderr))(subprocess.run(
                [str(SCRIPTS / 'platform.sh'), '-p', args.project, *command], stderr=subprocess.PIPE, text=True)))
        elif args.command == 'verify':
            fails = verify(ROOT, platform, lambda role, sql: psql(args.project, role, sql))
        else:
            fails = roles(ROOT, platform)
    except (RuntimeError, KeyError, OSError, subprocess.CalledProcessError) as error:
        print(f'erreur : {error}', file=sys.stderr)
        return 1
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())

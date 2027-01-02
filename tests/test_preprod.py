"""Préprod (CDC « Documentation de mise en préprod et en production », lots 1 et 3) : garde-fous, données et comptes de
test, tests de sécurité par rôle.

Aucun conteneur ni réseau : un faux hub/codex en mémoire répond comme les vrais services sur les routes utilisées, et un
faux `rpg-hub create-user` exige un vrai terminal comme celui du hub.
"""
import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('preprod', ROOT / 'scripts/preprod.py')
preprod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preprod)

DOMAIN = 'preprod.jdr.example'
CHECKLIST = json.loads((ROOT / 'recette/demo/liste-de-controle.json').read_text())
# Paquet de démo servi par le faux codex (GET /api/v1/demo) : fiches de l'ancienne démo, passages de la liste de contrôle
# activés, plus un passage désactivé sans étape.
LEGACY = json.loads((ROOT / 'recette/phare-des-brumes.json').read_text())
PACKAGE = {'version': 1, 'universe': LEGACY['universe'], 'scenario': LEGACY['scenario'], 'entities': LEGACY['entities'],
           'passages': [{'id': passage, 'enabled': True} for passage in sorted({s['passage'] for s in CHECKLIST['steps']})]
           + [{'id': 'xp', 'enabled': False}], 'characters': []}


class FakeStack:
    """Hub et codex réduits aux règles d'accès qu'exercent seed, verify et roles."""

    def __init__(self):
        self.passwords, self.universes, self.entities, self.campaigns, self.calls = {}, {}, {}, {}, []
        self.tables = {}  # tables aléatoires de l'univers (passage tables-aleatoires)
        self.maps = {}  # cartes de l'univers (passage carte-du-monde)
        self.package = copy.deepcopy(PACKAGE)
        self.versions = {}  # version de campagne -> univers de base : le hub lie chaque partie avec version_from='base'
        self.leak = False  # vrai : le codex laisse un joueur lire une fiche « MJ seul »
        self.health = ['green']  # niveaux successifs du voyant (hub GET /api/v1/health/status) ; le dernier reste

    def create(self, name, password, admin):
        if name in self.passwords:
            return False
        self.passwords[name] = password
        return True

    def __call__(self, user, method, url, headers, body):
        service, path = url.removeprefix('https://').split('.' + DOMAIN, 1)
        self.calls.append((user, method, service, path))
        if service == 'hub' and path == '/api/v1/auth/login':
            ok = self.passwords.get(body['username']) == body['password'] and headers['Origin'] == f'https://hub.{DOMAIN}'
            return (200, {'csrf_token': 'csrf-' + user, 'user': {'id': 'user/' + user}}, None) if ok else (401, None, None)
        if service == 'hub' and path == '/api/v1/auth/token':
            return 200, {'access_token': f"{user}|{body['audience']}"}, None
        auth = headers.get('Authorization', '')
        if not auth:
            return 401, None, None
        who, audience = auth.removeprefix('Bearer ').split('|')
        assert audience == 'rpg-' + service and who == user
        return self.route(who, method, service, path, body)

    def route(self, who, method, service, path, body):
        parts = path.split('/')
        if service == 'codex' and method == 'GET' and path == '/api/v1/demo':
            return 200, copy.deepcopy(self.package), None
        if service == 'codex' and method == 'POST' and path == '/api/v1/universes':
            self.universes[body['id']] = who
            return 201, body, None
        if service == 'codex' and path.startswith('/api/v1/universes/'):
            universe = 'universe/' + parts[4]
            if universe not in self.universes or self.universes[universe] != who and not (self.leak and 'entities' in path):
                return 404, None, None
            if method == 'POST' and path.endswith('/entities'):
                key = (universe, body['id'])
                if key in self.entities:
                    return 409, None, None
                assert body['visibility'] in ('gm', 'players') and body['universe_id'] == universe
                self.entities[key] = {'body': None, 'field_visibility': {}, **body, 'revision': 1}  # défauts du codex
                return 201, body, None
            if method == 'POST' and path.endswith('/random-tables'):
                key = (universe, body['id'])
                if key in self.tables:
                    return 409, None, None
                self.tables[key] = {**body, 'origin': 'gm', 'status': 'corrected', 'revision': 1}
                return 201, self.tables[key], None
            if '/random-tables/' in path:
                key = (universe, 'random-table/' + parts[6].split('?')[0])
                if method == 'GET':
                    return (200, copy.deepcopy(self.tables[key]), None) if key in self.tables else (404, None, None)
                current = self.tables[key]
                if body.pop('expected_revision') != current['revision']:
                    return 409, None, None
                current.update(body, revision=current['revision'] + 1)
                return 200, current, None
            if method == 'POST' and path.endswith('/maps/import'):
                key = (universe, body['id'])
                if key in self.maps:
                    return 409, None, None
                self.maps[key] = {**body, 'places': [{'known': False, **p} for p in body.get('places', [])], 'areas': [],
                                  'revision': 1}
                return 201, copy.deepcopy(self.maps[key]), None
            if '/maps/' in path:
                current = self.maps[(universe, 'map/' + parts[6])]
                if method == 'GET':
                    return 200, copy.deepcopy(current), None
                if body.pop('expected_revision') != current['revision']:
                    return 409, None, None
                current.update(body, revision=current['revision'] + 1)
                return 200, copy.deepcopy(current), None
            key = (universe, '/'.join(parts[6:8]).split('?')[0])
            if method == 'GET' and '/entities/' in path:
                return (200, copy.deepcopy(self.entities[key]), None) if key in self.entities else (404, None, None)
            if method == 'PATCH' and '/entities/' in path:
                current = self.entities[key]
                if body.pop('expected_revision') != current['revision']:
                    return 409, None, None
                current.update(body, revision=current['revision'] + 1)
                return 200, current, None
            return 200, {'id': universe}, None
        if service == 'hub' and method == 'POST' and path == '/api/v1/games':
            ident = f'{len(self.campaigns)}'
            base = body['universe_ref'].removeprefix('codex:')
            assert self.universes[base] == who
            self.versions[f'{base}-v-{ident}'] = base
            self.campaigns[ident] = {'owner': who, 'members': {who}, 'token': 'join-token-' + ident * 16,
                                     'names': {'fr': body['scenario']['name'], 'en': None}, 'version': 1,
                                     'gm_type': body['gm_type']}
            return 201, {'campaign_id': 'campaign/' + ident, 'session_id': 'session/' + ident,
                         'join_url': f'https://hub.{DOMAIN}/join/' + self.campaigns[ident]['token']}, None
        if service == 'hub' and path == '/api/v1/join':
            campaign = next(c for c in self.campaigns.values() if c['token'] == body['token'])
            campaign['members'].add(who)
            return 200, {}, None
        if service == 'hub' and parts[3] in ('campaigns', 'games'):
            if method == 'PATCH' and (set(body) != {'names', 'gm_type', 'expected_version'}
                                      or body['gm_type'] not in ('human', 'ai')):
                return 422, None, None  # le hub valide le corps (Update, extra=forbid) avant tout contrôle d'accès
            campaign = self.campaigns[parts[4]]
            if who not in campaign['members']:
                return 404, None, None
            view = {key: campaign[key] for key in ('names', 'version', 'gm_type')}
            if method == 'GET':
                return 200, view, None
            if who != campaign['owner']:
                return 403, None, None
            if method == 'PATCH':
                if body['expected_version'] != campaign['version']:
                    return 409, None, None
                campaign.update(names=body['names'], version=campaign['version'] + 1, gm_type=body['gm_type'])
            return 200, view, None
        if service == 'hub' and method == 'GET' and path == '/api/v1/health/status':
            level = self.health.pop(0) if len(self.health) > 1 else self.health[0]
            return 200, {'level': level, 'message': {'fr': level, 'en': level}, 'notice': None, 'computed_at': None}, None
        raise AssertionError(f'route inattendue {method} {service}{path}')


def seeded(tmp_path):
    stack = FakeStack()
    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack, sleep=lambda s: None), stack.create, out=lambda line: None)
    return stack


def query_for(stack):
    def query(role, sql):
        if role == 'hub':
            return sorted(stack.passwords)
        if 'codex_universe_version' in sql:  # chaque ligne de codex_universe ramenée à son univers de base
            return sorted({*stack.universes, *stack.versions.values()})
        return sorted({*stack.universes, *stack.versions})  # la table brute : bases et versions de campagne
    return query


# ------------------------------------------------------------------------------------------------ cible
@pytest.mark.parametrize('project, domain', [
    ('rpgplat', DOMAIN), ('', DOMAIN), ('rpgplat-test', DOMAIN), ('rpgplat-preprod', 'jdr.yvenat.eu'),
    ('rpgplat-preprod', ''), ('rpgplat-preprod', 'hub.preprod.jdr.yvenat.eu.evil')])
def test_anything_but_a_preprod_is_refused_before_any_action(project, domain, capsys):
    environ = {'PLATFORM_DOMAIN': domain}
    with pytest.raises(preprod.Refused):
        preprod.target(ROOT, project, environ)
    assert preprod.main(['-p', project, 'seed'], environ) == 2
    assert capsys.readouterr().err.startswith('erreur : ')


def test_a_preprod_project_with_a_preprod_domain_is_accepted():
    assert preprod.target(ROOT, 'rpgplat-preprod', {'PLATFORM_DOMAIN': DOMAIN}) == DOMAIN


# ------------------------------------------------------------------------------------------------ comptes (terminal)
FAKE_HUB = r'''
import sys
from getpass import getpass
from pathlib import Path
if not sys.stdin.isatty() or not sys.stderr.isatty():
    raise SystemExit("User creation requires a private interactive terminal")
username = input("Username: ")
password = getpass("Password: ")
if getpass("Confirm password: ") != password:
    raise SystemExit("User creation failed: check account input and configuration")
store = Path(sys.argv[1])
if store.exists() and username in store.read_text().split():
    raise SystemExit("User creation failed: check account input and configuration")
with store.open("a") as out:
    out.write(username + " " + password + "\n")
print("Created: user/0f0e")
'''


def test_accounts_are_created_through_a_private_terminal(tmp_path):
    fake = tmp_path / 'rpg-hub.py'
    fake.write_text(FAKE_HUB)
    store = tmp_path / 'users.txt'
    command = [sys.executable, str(fake), str(store)]
    assert preprod.create_account(command, 'preprod-mj', 'Un-mot-de-passe-long') is True
    assert store.read_text() == 'preprod-mj Un-mot-de-passe-long\n'
    assert preprod.create_account(command, 'preprod-mj', 'Un-autre-mot-de-passe') is False  # nom déjà pris
    # Sans terminal, le vrai hub refuse : c'est bien le pseudo-terminal qui fait passer la création.
    result = subprocess.run(command, input='preprod-x\n', capture_output=True, text=True)
    assert result.returncode != 0 and 'interactive terminal' in result.stderr


def test_hub_commands_target_the_preprod_hub_container():
    assert preprod.hub_command('rpgplat-preprod', True) == [
        'docker', 'exec', '-it', 'rpgplat-preprod-rpg-hub-1', 'rpg-hub', 'bootstrap-admin']
    assert preprod.hub_command('rpgplat-preprod', False)[-1] == 'create-user'


def test_a_member_renews_a_token_before_the_hub_lets_it_expire():
    """Le hub émet des jetons de 900 s : une recette plus longue (fournisseurs d'IA, ~22 min) doit les renouveler."""
    stack, now, issued = FakeStack(), [0.0], []
    stack.create('preprod-joueur2', 'secret', False)

    def transport(user, method, url, headers, body):
        if url.endswith('/api/v1/auth/token'):
            issued.append(now[0])
            return 200, {'access_token': f"{user}|{body['audience']}", 'expires_in': 900}, None
        if url.endswith('/events'):
            return (401, None, None) if now[0] - issued[-1] >= 900 else (200, {'items': []}, None)
        return stack(user, method, url, headers, body)

    member = preprod.Member(preprod.Platform(DOMAIN, transport, clock=lambda: now[0]), 'preprod-joueur2', 'secret')
    assert member.api('GET', 'table', '/events')[0] == 200
    now[0] = 1320.0  # 22 minutes plus tard
    assert member.api('GET', 'table', '/events')[0] == 200
    assert issued == [0.0, 1320.0]
    now[0] = 1330.0  # un jeton encore valide est réutilisé
    assert member.api('GET', 'table', '/events')[0] == 200 and len(issued) == 2


# ------------------------------------------------------------------------------------------------ seed
def test_seed_creates_test_accounts_demo_universes_and_games(tmp_path, capsys):
    stack = FakeStack()
    created = []

    def create(name, password, admin):
        created.append((name, admin))
        return stack.create(name, password, admin)

    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), create)
    output = capsys.readouterr().out
    assert created == [('preprod-admin', True), ('preprod-mj', False), ('preprod-hote', False),
                       ('preprod-joueur1', False), ('preprod-joueur2', False), ('preprod-joueur3', False)]
    assert stack.universes == {'universe/cote-des-brumes': 'preprod-mj', 'universe/cote-des-brumes-ia': 'preprod-hote'}
    assert len(stack.entities) == 2 * len(PACKAGE['entities'])  # le contenu vient du codex (GET /api/v1/demo)
    assert all(c['members'] == {c['owner'], 'preprod-joueur1', 'preprod-joueur2', 'preprod-joueur3'}
               for c in stack.campaigns.values())
    games = (('hub', '/api/v1/games'),)
    assert [c[0] for c in stack.calls if c[2:] in games] == ['preprod-mj', 'preprod-hote']
    # Mots de passe et liens d'invitation : dans le fichier 600 seulement, jamais affichés.
    secrets_file = tmp_path / '.local/preprod-comptes.json'
    assert stat.S_IMODE(secrets_file.stat().st_mode) == 0o600
    saved = json.loads(secrets_file.read_text())
    for account in saved['accounts'].values():
        assert len(account['password']) >= 24 and account['password'] not in output
    for game in saved['games'].values():
        assert game['join_url'] not in output and game['join_url'].rsplit('/', 1)[1] not in output
    assert {g['gm_type'] for g in saved['games'].values()} == {'human', 'ai'}
    assert 'Le Phare des Brumes' in output and 'preprod-comptes.json' in output


def test_seed_can_be_run_again_without_creating_anything_twice(tmp_path):
    stack = seeded(tmp_path)
    before = (dict(stack.passwords), copy.deepcopy(stack.entities), dict(stack.campaigns))
    stack.calls.clear()
    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), lambda *a: pytest.fail('compte recréé'), out=lambda l: None)
    assert (stack.passwords, stack.entities, stack.campaigns) == before
    posts = {(c[2], c[3]) for c in stack.calls if c[1] == 'POST'}
    assert ('hub', '/api/v1/games') not in posts and ('hub', '/api/v1/join') not in posts
    assert ('codex', '/api/v1/universes') not in posts
    assert not [c for c in stack.calls if c[1] == 'PATCH']  # fiches inchangées : aucune nouvelle révision


def test_seed_brings_the_demo_of_an_existing_preprod_up_to_date(tmp_path):
    """Un passage ajouté ou modifié dans le codex arrive dans les univers déjà semés (PRS-14)."""
    stack = seeded(tmp_path)
    scene = next(e for e in stack.package['entities'] if e['id'] == 'scene/le-quai')
    scene['body'] = {'fr': 'Nouveau texte du quai.', 'en': 'New quay text.'}
    stack.package['entities'].append({'id': 'npc/gwen-la-naufrageuse', 'type': 'npc', 'name': {'fr': 'Gwen', 'en': 'Gwen'}})
    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), stack.create, out=lambda line: None)
    for universe in ('universe/cote-des-brumes', 'universe/cote-des-brumes-ia'):
        assert stack.entities[(universe, 'scene/le-quai')]['body'] == scene['body']
        assert stack.entities[(universe, 'scene/le-quai')]['revision'] == 2
        assert (universe, 'npc/gwen-la-naufrageuse') in stack.entities
    assert len([c for c in stack.calls if c[1] == 'PATCH']) == 2


RUMORS = {'id': 'random-table/rumeurs-du-noroit', 'category': 'rumor', 'name': {'fr': 'Rumeurs du Noroît', 'en': 'Rumours'},
          'rows': [{'id': 'phare', 'label': {'fr': 'Le phare', 'en': 'The lighthouse'}},
                   {'id': 'araignees', 'label': {'fr': 'Araignées', 'en': 'Spiders'}, 'themes': ['spiders-insects']}]}


def test_seed_creates_the_random_tables_of_the_demo_once_and_brings_them_up_to_date(tmp_path):
    """Tables aléatoires, lot 5 : la table de rumeurs du paquet est créée dans chaque univers semé ; relancé, rien n'est
    recréé ; une table modifiée dans le paquet est remise à jour (PRS-14)."""
    stack = FakeStack()
    stack.package['random_tables'] = [copy.deepcopy(RUMORS)]
    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), stack.create, out=lambda line: None)
    for universe in ('universe/cote-des-brumes', 'universe/cote-des-brumes-ia'):
        assert stack.tables[(universe, RUMORS['id'])]['rows'] == RUMORS['rows']
    stack.calls.clear()
    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), stack.create, out=lambda line: None)
    assert not [c for c in stack.calls if c[1] == 'PATCH']
    stack.package['random_tables'][0]['rows'][0]['label'] = {'fr': 'Le phare éteint', 'en': 'The dark lighthouse'}
    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), stack.create, out=lambda line: None)
    for universe in ('universe/cote-des-brumes', 'universe/cote-des-brumes-ia'):
        table = stack.tables[(universe, RUMORS['id'])]
        assert table['rows'][0]['label']['fr'] == 'Le phare éteint' and table['revision'] == 2


BAY = {'id': 'map/baie', 'level': 'region', 'visibility': 'players', 'name': {'fr': 'La baie', 'en': 'The bay'},
       'image_base64': 'iVBORw0KGgo=', 'places': [{'location_id': 'location/quai-des-brumes', 'x': 0.3, 'y': 0.8, 'known': True}]}
WORLD = {'id': 'map/monde', 'level': 'world', 'world': True, 'visibility': 'players', 'name': {'fr': 'Monde', 'en': 'World'},
         'image_base64': 'iVBORw0KGgo=', 'areas': [{'id': 'cote', 'known': True, 'map_id': 'map/baie', 'c': [0, 0, 1, 0, 1, 1]}]}


def test_seed_imports_the_maps_of_the_demo_with_their_areas_once(tmp_path):
    """Carte du monde, lot 5 : les cartes du paquet sont importées dans chaque univers semé, avec leurs lieux puis leurs
    zones ; relancé, rien n'est réimporté ni réécrit ; un lieu déplacé dans le paquet est remis à sa place (PRS-14)."""
    stack = FakeStack()
    stack.package['maps'] = [copy.deepcopy(BAY), copy.deepcopy(WORLD)]
    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), stack.create, out=lambda line: None)
    for universe in ('universe/cote-des-brumes', 'universe/cote-des-brumes-ia'):
        world = stack.maps[(universe, 'map/monde')]
        assert world['world'] and world['areas'] == WORLD['areas'] and stack.maps[(universe, 'map/baie')]['areas'] == []
        assert stack.maps[(universe, 'map/baie')]['places'] == BAY['places']
    stack.calls.clear()
    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), stack.create, out=lambda line: None)
    assert not [c for c in stack.calls if c[1] == 'PUT' and '/maps/' in c[3]]
    stack.package['maps'][0]['places'][0]['x'] = 0.4
    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), stack.create, out=lambda line: None)
    bay = stack.maps[('universe/cote-des-brumes', 'map/baie')]
    assert bay['places'][0]['x'] == 0.4 and bay['revision'] == 2


def test_seed_ignores_the_defaults_the_codex_adds_to_stored_entities(tmp_path):
    stack = seeded(tmp_path)
    for entity in stack.entities.values():
        entity['data'] = {'npc_ids': [], 'issues': [], 'overrides': {}, **entity['data']}
    stack.calls.clear()
    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), stack.create, out=lambda line: None)
    assert not [c for c in stack.calls if c[1] == 'PATCH']
    assert preprod.contains({'a': [{'b': 1, 'c': None}], 'd': {}}, {'a': [{'b': 1}]})
    assert not preprod.contains({'a': [{'b': 1}, {'b': 2}]}, {'a': [{'b': 1}]})
    assert not preprod.contains({'fr': 'Ancien', 'en': None}, {'fr': 'Nouveau', 'en': None})
    assert not preprod.contains({'issues': [{'id': 'a'}]}, {'issues': []})


def test_recette_claude_seeding_never_rewrites_the_demo(tmp_path):
    """La recette Claude sème encore l'ancien fichier dans l'univers de l'hôte : elle ne remplace pas la démo."""
    stack = seeded(tmp_path)
    before = copy.deepcopy(stack.entities)
    member = preprod.Member(preprod.Platform(DOMAIN, stack), 'preprod-hote',
                            json.loads((tmp_path / '.local/preprod-comptes.json').read_text())['accounts']['preprod-hote']['password'])
    old = copy.deepcopy(LEGACY)
    old['entities'][0]['body'] = {'fr': 'Ancien texte.', 'en': None}
    preprod.seed_universe(member, 'cote-des-brumes-ia', old)
    assert stack.entities == before


def test_seed_resumes_after_an_interruption_with_the_saved_passwords(tmp_path):
    stack = FakeStack()
    calls = []

    def flaky(name, password, admin):
        calls.append(name)
        if name == 'preprod-hote' and calls.count(name) == 1:
            raise KeyboardInterrupt  # coupure pendant la création
        return stack.create(name, password, admin)

    with pytest.raises(KeyboardInterrupt):
        preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), flaky, out=lambda l: None)
    preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), flaky, out=lambda l: None)
    saved = json.loads((tmp_path / '.local/preprod-comptes.json').read_text())['accounts']
    assert calls.count('preprod-mj') == 1 and stack.passwords == {n: a['password'] for n, a in saved.items()}


def test_seed_stops_when_the_hub_refuses_an_account(tmp_path):
    stack = FakeStack()
    stack.passwords['preprod-mj'] = 'mot-de-passe-inconnu-du-fichier'
    with pytest.raises(RuntimeError, match='preprod-mj'):
        preprod.seed(tmp_path, preprod.Platform(DOMAIN, stack), stack.create, out=lambda l: None)


# ------------------------------------------------------------------------------------------------ verify
def test_verify_passes_on_a_preprod_holding_only_test_data(tmp_path):
    stack = seeded(tmp_path)
    lines = []
    assert preprod.verify(tmp_path, preprod.Platform(DOMAIN, stack), query_for(stack), out=lines.append) == 0
    assert lines and all(line.startswith('PASS') for line in lines)


def verify_health(tmp_path, stack):
    """Rejoue verify avec une horloge qui n'avance que par les attentes du contrôle ; rend (échecs, lignes, attentes)."""
    now, waits, lines = [0.0], [], []

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    platform = preprod.Platform(DOMAIN, stack, sleep=sleep, clock=lambda: now[0])
    return preprod.verify(tmp_path, platform, query_for(stack), out=lines.append), lines, waits


@pytest.mark.parametrize('level', ['green', 'orange', 'red'])
def test_verify_accepts_any_known_health_level(tmp_path, level):
    stack = seeded(tmp_path)
    stack.health = [level]  # un service en panne n'est pas l'objet du contrôle : la page santé le montre
    fails, lines, waits = verify_health(tmp_path, stack)
    assert fails == 0 and not waits, lines
    assert any(line.startswith('PASS  voyant de santé') for line in lines)


def test_verify_waits_for_a_first_collection_before_judging_the_health_light(tmp_path):
    stack = seeded(tmp_path)
    stack.health = ['unknown', 'unknown', 'green']  # collecteur qui vient de démarrer
    fails, lines, waits = verify_health(tmp_path, stack)
    assert fails == 0 and len(waits) == 2, lines


def test_verify_fails_with_the_causes_when_the_health_light_stays_unknown(tmp_path):
    stack = seeded(tmp_path)
    stack.health = ['unknown']
    fails, lines, waits = verify_health(tmp_path, stack)
    assert fails == 1 and 0 < sum(waits) <= 150
    failed = [line for line in lines if line.startswith('FAIL')]
    assert len(failed) == 1 and 'voyant de santé' in failed[0]
    for cause in ('SANTE_API_TOKEN', 'env-init', '04-secrets.md', 'rpg-sante', 'collecte'):
        assert cause in failed[0]


def test_verify_never_prints_a_secret_in_the_health_check(tmp_path):
    stack = seeded(tmp_path)
    stack.health = ['unknown']
    _, lines, _ = verify_health(tmp_path, stack)
    secrets = json.loads((tmp_path / preprod.SECRETS).read_text())
    assert not any(a['password'] in line for a in secrets['accounts'].values() for line in lines)


def test_verify_fails_when_a_real_account_or_universe_is_present(tmp_path):
    stack = seeded(tmp_path)
    stack.passwords['julien'] = 'vrai-compte'
    stack.universes['universe/mon-vrai-monde'] = 'julien'
    lines = []
    assert preprod.verify(tmp_path, preprod.Platform(DOMAIN, stack), query_for(stack), out=lines.append) == 2
    assert [line for line in lines if line.startswith('FAIL')] == [
        'FAIL  comptes du hub = preprod-admin, preprod-mj, preprod-hote, preprod-joueur1, preprod-joueur2, '
        'preprod-joueur3 (aucun vrai compte)',
        'FAIL  univers du codex = universe/cote-des-brumes, universe/cote-des-brumes-ia (aucun vrai univers) ; '
        'trouvés : universe/cote-des-brumes, universe/cote-des-brumes-ia, universe/mon-vrai-monde']


def test_verify_accepts_what_the_two_click_demo_leaves_behind(tmp_path):
    """La démo en deux clics du hub (rpg_hub/core/demo.py) crée le compte système « @demo » et un univers
    `demo-<empreinte>` par version du paquet de démo : ce ne sont pas de vraies données (YVE-291)."""
    stack = seeded(tmp_path)
    stack.passwords['@demo'] = 'aléatoire'
    stack.universes['universe/demo-d97e435a9ce6'] = '@demo'
    stack.universes['universe/demo-0123456789ab'] = '@demo'
    lines = []
    assert preprod.verify(tmp_path, preprod.Platform(DOMAIN, stack), query_for(stack), out=lines.append) == 0, lines


def test_verify_accepts_the_starfinder_universe_of_the_acceptance_demo(tmp_path):
    """Station Kepler, univers de test de la campagne Starfinder 2e (passage systemes-de-regles), créé par la démo de
    recette à sa première exécution : présent ou non, ce n'est pas une vraie donnée (YVE-473)."""
    stack = seeded(tmp_path)
    stack.universes['universe/station-kepler'] = 'preprod-hote'
    lines = []
    assert preprod.verify(tmp_path, preprod.Platform(DOMAIN, stack), query_for(stack), out=lines.append) == 0, lines


def test_verify_still_fails_on_a_real_universe_named_like_a_demo(tmp_path):
    stack = seeded(tmp_path)
    stack.universes['universe/demo-de-julien'] = 'julien'
    lines = []
    assert preprod.verify(tmp_path, preprod.Platform(DOMAIN, stack), query_for(stack), out=lines.append) == 1


def test_verify_fails_when_an_enabled_passage_has_no_checklist_step(tmp_path):
    stack = seeded(tmp_path)
    stack.package['passages'] += [{'id': 'passage-sans-etape', 'enabled': True}, {'id': 'pupitre', 'enabled': False}]
    lines = []
    assert preprod.verify(tmp_path, preprod.Platform(DOMAIN, stack), query_for(stack), out=lines.append) == 1
    assert [line for line in lines if line.startswith('FAIL')] == [
        'FAIL  liste de contrôle : des étapes pour chaque passage activé de la démo ; sans étape : passage-sans-etape']


def test_verify_fails_when_a_checklist_step_aims_at_a_passage_missing_from_the_demo(tmp_path):
    stack = seeded(tmp_path)
    stack.package['passages'] = [p for p in stack.package['passages'] if p['id'] != 'porte']
    lines = []
    assert preprod.verify(tmp_path, preprod.Platform(DOMAIN, stack), query_for(stack), out=lines.append) == 1
    assert [line for line in lines if line.startswith('FAIL')] == [
        'FAIL  liste de contrôle : chaque étape vise un passage de la démo ; passages inconnus : porte']


def test_verify_reports_a_codex_without_the_demo_instead_of_stopping(tmp_path):
    stack = seeded(tmp_path)
    stack.package = None  # codex déployé sans GET /api/v1/demo
    real = stack.route
    stack.route = lambda who, method, service, path, body: (404, None, None) if path == '/api/v1/demo' else \
        real(who, method, service, path, body)
    lines = []
    assert preprod.verify(tmp_path, preprod.Platform(DOMAIN, stack), query_for(stack), out=lines.append) == 1
    assert [line for line in lines if line.startswith('FAIL')] == [
        'FAIL  liste de contrôle : démo de recette lue dans le codex (GET /api/v1/demo)']


def test_checklist_steps_are_bilingual_and_unique():
    steps = CHECKLIST['steps']
    assert CHECKLIST['version'] == 1 and len({s['id'] for s in steps}) == len(steps) >= 10
    for step in steps:
        assert set(step) == {'id', 'passage', 'service', 'expected'}
        assert step['service'] in ('hub', 'codex', 'characters', 'table', 'gm-agents', 'rules', 'media')
        assert step['expected']['fr'] and step['expected']['en']


def test_verify_fails_before_seeding(tmp_path):
    stack = FakeStack()
    lines = []
    assert preprod.verify(tmp_path, preprod.Platform(DOMAIN, stack), query_for(stack), out=lines.append) > 0
    assert 'FAIL  parties de démo créées (lancer `preprod seed`)' in lines


# ------------------------------------------------------------------------------------------------ roles
def test_security_by_role_passes_when_each_role_only_reaches_its_own_data(tmp_path):
    stack = seeded(tmp_path)
    lines = []
    assert preprod.roles(tmp_path, preprod.Platform(DOMAIN, stack), out=lines.append) == 0
    assert len(lines) == 14 and all(line.startswith('PASS') for line in lines)
    assert {line.split(' : ')[0][6:] for line in lines} == {'anonyme', 'MJ', 'joueur', 'hôte',
                                                             'administrateur sans appartenance'}


def test_security_by_role_reports_a_player_reading_gm_only_content(tmp_path):
    stack = seeded(tmp_path)
    stack.leak = True
    lines = []
    assert preprod.roles(tmp_path, preprod.Platform(DOMAIN, stack), out=lines.append) == 1
    assert [line for line in lines if line.startswith('FAIL')] == [
        'FAIL  joueur : ne lit pas la fiche « MJ seul » du scénario']


# ------------------------------------------------------------------------------------------------ restore-test
class FakePlatformCommands:
    """`scripts/platform.sh -p rpgplat-preprod <commande>` : la sauvegarde fige les campagnes, la restauration les remet."""

    def __init__(self, stack, restores=True, files=preprod.BACKUP_FILES):
        self.stack, self.restores, self.files, self.calls, self.saved = stack, restores, files, [], None

    def __call__(self, args):
        self.calls.append(args[0] if args[0] != 'restore' else ' '.join(args[:1] + args[2:]))
        if args[0] == 'backup':
            for name in self.files:
                (Path(args[1]) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(args[1]) / name).write_bytes(b'age')
            self.saved = copy.deepcopy(self.stack.campaigns)
        if args[0] == 'restore' and self.restores:
            self.stack.campaigns = copy.deepcopy(self.saved)
        return 0


def test_restore_test_renames_after_backup_and_finds_the_old_name_after_restore(tmp_path):
    stack = seeded(tmp_path)
    commands, lines = FakePlatformCommands(stack), []
    fails = preprod.restore_test(tmp_path, preprod.Platform(DOMAIN, stack), 'rpgplat-preprod', '/etc/rpg-preprod/age.txt',
                                 commands, out=lines.append, now=lambda fmt: '02/12/2026' if '/' in fmt else '20261202T1000')
    assert fails == 0, lines
    assert commands.calls == ['backup', 'restore --yes --identity /etc/rpg-preprod/age.txt', 'up', 'smoke']
    assert [call[1:] for call in stack.calls if call[1] == 'PATCH'] == [('PATCH', 'hub', '/api/v1/campaigns/0')]
    assert lines[-1] == 'test de restauration du 02/12/2026 : PASS (à noter dans le rapport)'
    assert "PASS  campagne du MJ revenue à son nom d'avant (« Le Phare des Brumes »)" in lines


def test_restore_test_fails_when_the_restore_does_not_bring_the_data_back(tmp_path):
    stack = seeded(tmp_path)
    lines = []
    assert preprod.restore_test(tmp_path, preprod.Platform(DOMAIN, stack), 'rpgplat-preprod', 'id',
                                FakePlatformCommands(stack, restores=False), out=lines.append) == 1
    assert lines[-1].endswith(': FAIL (à noter dans le rapport)')


def test_restore_test_restarts_the_preprod_even_when_the_restore_fails(tmp_path):
    stack = seeded(tmp_path)
    commands = FakePlatformCommands(stack)
    commands_with_failure = lambda args: 1 if args[0] == 'restore' else commands(args)
    lines = []
    assert preprod.restore_test(tmp_path, preprod.Platform(DOMAIN, stack), 'rpgplat-preprod', 'id',
                                commands_with_failure, out=lines.append) > 0
    assert 'up' in commands.calls and 'FAIL  restauration de la sauvegarde' in lines


def test_restore_test_stops_before_changing_anything_when_media_are_missing_from_the_backup(tmp_path):
    stack = seeded(tmp_path)
    commands, lines = FakePlatformCommands(stack, files=preprod.BACKUP_FILES[:-1]), []
    assert preprod.restore_test(tmp_path, preprod.Platform(DOMAIN, stack), 'rpgplat-preprod', 'id', commands,
                                out=lines.append) == 1
    assert commands.calls == ['backup'] and not any(call[1] == 'PATCH' for call in stack.calls)


def test_restore_test_requires_an_identity(capsys):
    with pytest.raises(SystemExit):
        preprod.main(['-p', 'rpgplat-preprod', 'restore-test'], environ={'PLATFORM_DOMAIN': DOMAIN})
    assert 'restore-test exige --identity' in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ platform.sh
def copy_platform(tmp_path, env):
    for name in ('compose.yaml', '.env.example'):
        shutil.copy(ROOT / name, tmp_path / name)
    shutil.copytree(ROOT / 'scripts', tmp_path / 'scripts')
    shutil.copytree(ROOT / 'docs', tmp_path / 'docs')
    shutil.copytree(ROOT / 'recette', tmp_path / 'recette')
    if env is not None:
        (tmp_path / '.env').write_text(env)
    return tmp_path


def run_platform(root, *args, extra_env=None):
    """Faux `docker` (fonction bash exportée) qui laisse un marqueur s'il est appelé, comme test_deploiement_doc.py."""
    marker = root / 'docker-called'
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('RPG_', 'COMPOSE_', 'PLATFORM_')) and key != 'ANTHROPIC_API_KEY'}
    env.update(extra_env or {})
    env['BASH_FUNC_docker%%'] = f'() {{ touch {marker}; return 0; }}'
    result = subprocess.run([str(root / 'scripts/platform.sh'), *args], cwd=root, env=env,
                            capture_output=True, text=True, timeout=60)
    return result, marker.exists()


@pytest.mark.parametrize('env, message', [
    ('PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\nRPG_IMAGE_TAG=local\n', 'RPG_IMAGE_TAG=preprod'),
    ('PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\n', 'RPG_IMAGE_TAG=preprod'),
    ('PLATFORM_DOMAIN=jdr.yvenat.eu\nRPG_IMAGE_TAG=preprod\n', "commence par 'preprod.'"),
    (None, '.env absent'),
])
def test_preprod_project_refuses_production_images_or_domain_before_docker(tmp_path, env, message):
    root = copy_platform(tmp_path, env)
    for command in (['up'], ['build'], ['run', '--rm', '--no-deps', 'rpg-hub-init'], ['down'], ['backup']):
        result, docker_called = run_platform(root, '-p', 'rpgplat-preprod', *command)
        assert result.returncode == 2, (command, result.stderr)
        assert message in result.stderr
        assert not docker_called


@pytest.mark.parametrize('env', [
    'PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\nRPG_IMAGE_TAG=preprod\n',
    'PLATFORM_DOMAIN=jdr.yvenat.eu\nRPG_IMAGE_TAG=preprod\n',
    'PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\n',
])
def test_preprod_env_with_the_production_project_is_refused_before_docker(tmp_path, env):
    """Un `-p` oublié dans le dossier de la préprod viserait les conteneurs et volumes `rpgplat_*` de la production."""
    root = copy_platform(tmp_path, env)
    for command in (['up'], ['down', '-v'], ['backup'], ['smoke']):
        result, docker_called = run_platform(root, *command)
        assert result.returncode == 2, (command, result.stderr)
        assert '-p rpgplat-preprod' in result.stderr
        assert not docker_called


def test_preprod_project_with_its_own_tag_and_domain_reaches_docker(tmp_path):
    root = copy_platform(tmp_path, 'PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\nRPG_IMAGE_TAG=preprod\n')
    result, docker_called = run_platform(root, '-p', 'rpgplat-preprod', 'run', '--rm', '--no-deps', 'rpg-hub-init')
    assert result.returncode == 0, result.stderr
    assert docker_called


def test_env_init_of_a_preprod_sets_its_image_tag_and_domain(tmp_path):
    root = copy_platform(tmp_path, None)
    result, docker_called = run_platform(root, '-p', 'rpgplat-preprod', 'env-init', 'preprod.jdr.yvenat.eu')
    assert result.returncode == 0, result.stderr
    assert 'Domaine : preprod.jdr.yvenat.eu' in result.stdout and 'RPG_IMAGE_TAG=preprod' in result.stdout
    env = (root / '.env').read_text().splitlines()
    assert 'RPG_IMAGE_TAG=preprod' in env and 'PLATFORM_DOMAIN=preprod.jdr.yvenat.eu' in env
    assert not docker_called


def test_env_init_of_a_local_stack_has_no_server_provider(tmp_path):
    """Lots 2 et 3 (FIP-3) : la pile locale tourne en mode production ; gm-agents y refuse tout fournisseur du serveur."""
    root = copy_platform(tmp_path, None)
    result, _ = run_platform(root, '--local', '-p', 'rpgplat-test', 'env-init')
    assert result.returncode == 0, result.stderr
    env = (root / '.env').read_text().splitlines()
    assert 'LLM_PROVIDER=none' in env and 'GM_AGENTS_FREE_ONLY=false' in env and 'GM_AGENTS_ENV=production' in env
    assert not any(line.startswith('OPENROUTER_API_KEY=') and line != 'OPENROUTER_API_KEY=' for line in env)


def test_env_init_of_a_preprod_refuses_the_production_domain(tmp_path):
    root = copy_platform(tmp_path, None)
    result, _ = run_platform(root, '-p', 'rpgplat-preprod', 'env-init')
    assert result.returncode == 2 and "commence par 'preprod.'" in result.stderr
    assert not (root / '.env').exists()


def test_preprod_command_is_refused_outside_a_preprod(tmp_path):
    root = copy_platform(tmp_path, 'PLATFORM_DOMAIN=jdr.yvenat.eu\n')
    result, docker_called = run_platform(root, 'preprod', 'seed')
    assert result.returncode == 2 and "ne vise qu'une préprod" in result.stderr
    assert not docker_called


def test_preprod_command_runs_the_preprod_script_for_the_project(tmp_path):
    root = copy_platform(tmp_path, 'PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\nRPG_IMAGE_TAG=preprod\n')
    result, _ = run_platform(root, '-p', 'rpgplat-preprod', 'preprod', 'nimporte')
    assert result.returncode == 2 and "invalid choice: 'nimporte'" in result.stderr


# ------------------------------------------------------------------------------------------------ documentation
DOCS = ROOT / 'docs/deploiement'


def test_preprod_procedure_gives_the_commands_of_a_deployment_from_scratch():
    text = (DOCS / '05-mise-en-preprod.md').read_text()
    for command in ('env-init preprod.jdr.yvenat.eu', 'scripts/platform.sh -p rpgplat-preprod up',
                    'register-ui-client', 'register-service-client', 'scripts/platform.sh -p rpgplat-preprod smoke',
                    'preprod seed', 'preprod verify', 'down -v'):
        assert command in text, command
    assert all(name in text for name in preprod.ACCOUNTS[:3]) and 'preprod-joueur1' in text
    assert 'ANTHROPIC_API_KEY' in text and 'Attendu' in text


def test_preprod_procedure_gives_the_identity_folders_to_the_service_uid():
    """Les services vérifient propriétaire et mode du dossier monté, pas seulement du fichier (docs/deployment.md)."""
    text = (DOCS / '05-mise-en-preprod.md').read_text()
    assert ('sudo chown -R 10001:10001 .local/hub-identity/table .local/hub-identity/codex '
            '.local/hub-identity/characters') in text
    assert 'sudo rm -f .local/hub-identity/table/hub.secret' in text


def test_checklist_covers_doc9_and_links_the_report_template():
    text = (DOCS / '06-checklist-production.md').read_text()
    for item in ('Documentation à jour', 'Tests automatiques', 'Santé', 'Tests de sécurité par rôle',
                 'Recette Claude API', 'preprod roles', '](modele-rapport-production.md)'):
        assert item in text, item
    # Garde-fous, lot 9 (GF-27, GF-28) : banc de manipulation avant chaque mise en production, bloquant.
    banc = text.split('**Banc de manipulation du MJ IA**', 1)[1].split('\n11. ', 1)[0]
    assert 'banc-manipulation haiku 1' in banc and '**bloquant**' in banc and 'accept <id> --by julien' in banc
    # DOC-9 (v1.1) : démo de recette passée, jouée par l'agent de recette, et à la main par Julien s'il le souhaite.
    demo = text.split('**Démo de recette**', 1)[1].split('\n9. ', 1)[0]
    for part in ('recette-demo', "l'agent de recette", 'recette-demo-manuel', 'Julien', 'facultative',
                 '](../demo-de-recette.md#jouer-la-démo-à-la-main-prs-16)'):
        assert part in demo, part


def test_preprod_demo_data_is_the_acceptance_demo_with_its_checklist():
    """DOC-15 (v1.1) : la partie de démo de la préprod est la démo de recette, avec sa liste de contrôle."""
    for name in ('02-environnements.md', '05-mise-en-preprod.md'):
        text = (DOCS / name).read_text()
        assert '](../demo-de-recette.md)' in text, name
        assert 'recette/demo/liste-de-controle.json' in text, name


def test_report_template_has_every_part_required_by_doc19():
    text = (DOCS / 'modele-rapport-production.md').read_text()
    for part in ('### 2. Changements', '### 4. Résultats de la checklist', '### 5. Coût de la recette Claude API',
                 '### 6. Risques', '### 8. Retour arrière', 'scripts/platform.sh rollback'):
        assert part in text, part


# ------------------------------------------------------------------------- clé Claude API de test (CDC Claude API, lot 4)
CLE_TEST = 'sk-ant-SENTINELLE-NE-PAS-AFFICHER'
# Production : aucun fournisseur de la plateforme (FIP-3, lots 2 et 3), seules les clés des membres servent.
PROD_ENV = 'PLATFORM_DOMAIN=jdr.yvenat.eu\nRPG_IMAGE_TAG=latest\nLLM_PROVIDER=none\nGM_AGENTS_FREE_ONLY=false\n'
PREPROD_ENV = 'PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\nRPG_IMAGE_TAG=preprod\n'


@pytest.mark.parametrize('dans_env, dans_shell', [(True, False), (False, True)])
def test_production_refuses_to_start_with_the_claude_test_key(tmp_path, dans_env, dans_shell):
    """CA-16 : la clé du crédit Claude API de test, dans le .env ou le shell, bloque `up` et `run` de la production."""
    root = copy_platform(tmp_path, PROD_ENV + (f'ANTHROPIC_API_KEY="{CLE_TEST}"\n' if dans_env else ''))
    shell = {'ANTHROPIC_API_KEY': CLE_TEST} if dans_shell else {}
    for command in (['up', '-d'], ['run', '--rm', '--no-deps', 'rpg-gm-agents']):
        result, docker_called = run_platform(root, *command, extra_env=shell)
        assert result.returncode == 2, (command, result.stderr)
        assert 'ANTHROPIC_API_KEY' in result.stderr and 'production' in result.stderr
        assert CLE_TEST not in result.stdout + result.stderr
        assert not docker_called


def test_claude_test_key_check_reads_the_production_env_file(tmp_path):
    root = copy_platform(tmp_path, PROD_ENV)
    (root / '.env.production').write_text(PROD_ENV + f'ANTHROPIC_API_KEY={CLE_TEST}\n')
    result, docker_called = run_platform(root, 'up', '-d', extra_env={'COMPOSE_ENV_FILES': '.env.production'})
    assert result.returncode == 2 and 'ANTHROPIC_API_KEY' in result.stderr and not docker_called


@pytest.mark.parametrize('env', [PROD_ENV, PROD_ENV + 'ANTHROPIC_API_KEY=\n'])
def test_production_without_the_claude_test_key_reaches_docker(tmp_path, env):
    root = copy_platform(tmp_path, env)
    result, docker_called = run_platform(root, 'run', '--rm', '--no-deps', 'rpg-hub-init')
    assert result.returncode == 0, result.stderr
    assert docker_called


def test_preprod_may_hold_the_claude_test_key(tmp_path):
    root = copy_platform(tmp_path, PREPROD_ENV)
    result, docker_called = run_platform(root, '-p', 'rpgplat-preprod', 'run', '--rm', '--no-deps', 'rpg-hub-init',
                                         extra_env={'ANTHROPIC_API_KEY': CLE_TEST})
    assert result.returncode == 0, result.stderr
    assert docker_called


# ------------------------------------------------------------------------- faux fournisseur (CDC Fournisseurs d'IA, lot 6)
# En production, aucun fournisseur d'IA n'est fourni par la plateforme (FIP-3) : le faux fournisseur réactif répondrait à la
# place du MJ IA sans que personne ne le voie. gm-agents le refuse avec GM_AGENTS_ENV=production, qu'un .env peut changer.
@pytest.mark.parametrize('variable, value', [('LLM_PROVIDER', 'fake'), ('LLM_PROVIDER', 'FAKE'), ('GM_AGENTS_ENV', 'dev')])
@pytest.mark.parametrize('dans_env', [True, False])
def test_production_refuses_to_start_with_the_fake_provider(tmp_path, variable, value, dans_env):
    root = copy_platform(tmp_path, PROD_ENV + (f'{variable}={value}\n' if dans_env else ''))
    shell = {} if dans_env else {variable: value}
    for command in (['up', '-d'], ['run', '--rm', '--no-deps', 'rpg-gm-agents']):
        result, docker_called = run_platform(root, *command, extra_env=shell)
        assert result.returncode == 2, (command, result.stderr)
        assert variable in result.stderr and 'faux fournisseur' in result.stderr and 'production' in result.stderr
        assert not docker_called


@pytest.mark.parametrize('line', ['LLM_PROVIDER=fake\n', 'GM_AGENTS_ENV=dev\n', f'ANTHROPIC_API_KEY={CLE_TEST}\n'])
def test_production_deploy_refuses_to_start_with_the_fake_provider_or_the_claude_test_key(tmp_path, line):
    """`deploy` (mise en production) démarre les services sans passer par `up` : il est contrôlé avant toute sauvegarde."""
    root = copy_platform(tmp_path, PROD_ENV + line)
    result, docker_called = run_platform(root, 'deploy', '--yes', 'rpg-hub=0123456')
    assert result.returncode == 2, result.stderr
    assert line.split('=')[0] in result.stderr and 'production' in result.stderr
    assert CLE_TEST not in result.stdout + result.stderr
    assert not docker_called


def test_fake_provider_check_reads_the_production_env_file(tmp_path):
    root = copy_platform(tmp_path, PROD_ENV)
    (root / '.env.production').write_text(PROD_ENV + 'LLM_PROVIDER=fake\n')
    result, docker_called = run_platform(root, 'up', '-d', extra_env={'COMPOSE_ENV_FILES': '.env.production'})
    assert result.returncode == 2 and 'LLM_PROVIDER' in result.stderr and not docker_called


@pytest.mark.parametrize('env', [PROD_ENV + 'GM_AGENTS_ENV=production\n', PROD_ENV + 'GM_AGENTS_ENV=\n'])
def test_production_with_members_keys_only_reaches_docker(tmp_path, env):
    root = copy_platform(tmp_path, env)
    result, docker_called = run_platform(root, 'run', '--rm', '--no-deps', 'rpg-hub-init')
    assert result.returncode == 0, result.stderr
    assert docker_called


@pytest.mark.parametrize('line, variable', [('LLM_PROVIDER=openrouter\n', 'LLM_PROVIDER'), ('LLM_PROVIDER=\n', 'LLM_PROVIDER'),
                                            ('GM_AGENTS_FREE_ONLY=true\n', 'GM_AGENTS_FREE_ONLY'),
                                            ('GM_AGENTS_FREE_ONLY=\n', 'GM_AGENTS_FREE_ONLY')])
def test_production_refuses_a_platform_provider(tmp_path, line, variable):
    """Lots 2 et 3 (FIP-3) : en production, ni fournisseur du serveur (défaut du compose : openrouter) ni mode gratuit."""
    root = copy_platform(tmp_path, ''.join(kept for kept in PROD_ENV.splitlines(keepends=True)
                                           if not kept.startswith(variable + '=')) + line)
    for command in (['up', '-d'], ['deploy', '--yes', 'rpg-hub=0123456']):
        result, docker_called = run_platform(root, *command)
        assert result.returncode == 2 and variable in result.stderr and 'production' in result.stderr, result.stderr
        assert not docker_called


def test_compose_keeps_gm_agents_in_production_with_a_real_provider_by_default():
    compose = (ROOT / 'compose.yaml').read_text()
    service = compose.split('\n  rpg-gm-agents:\n', 1)[1].split('\n  # ---', 1)[0]
    assert 'GM_AGENTS_ENV: ${GM_AGENTS_ENV:-production}' in service
    assert 'LLM_PROVIDER: ${LLM_PROVIDER:-openrouter}' in service


def test_compose_marks_gm_agents_preprod_for_the_claude_test_key():
    """gm-agents n'admet la clé en production qu'avec GM_AGENTS_DEPLOYMENT=preprod, dérivé du tag réservé à la préprod."""
    compose = (ROOT / 'compose.yaml').read_text()
    service = compose.split('\n  rpg-gm-agents:\n', 1)[1].split('\n  # ---', 1)[0]
    assert 'GM_AGENTS_DEPLOYMENT: ${RPG_IMAGE_TAG:-local}' in service


def test_prepare_does_not_report_a_secret_missing_from_a_directory_the_operator_cannot_read(tmp_path):
    """Étape 9 : le dossier appartient à <SERVICE>_UID en 700, l'opérateur ne voit plus hub.secret ; ne pas le dire absent."""
    root = copy_platform(tmp_path, f'PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\nRPG_IMAGE_TAG=preprod\nMEDIA_UID={os.getuid()}\n')
    hidden, empty = root / '.local/hub-identity/table', root / '.local/hub-identity/codex'
    for directory in (hidden, empty):
        directory.mkdir(parents=True, mode=0o700)
    (hidden / 'hub.secret').write_text('x')
    hidden.chmod(0o600)  # non traversable, comme un dossier d'un autre UID en 700
    try:
        result, _ = run_platform(root, '-p', 'rpgplat-preprod', 'prepare')
    finally:
        hidden.chmod(0o700)
    assert 'table/hub.secret absent' not in result.stderr
    assert 'codex/hub.secret absent' in result.stderr


PROD_LABELS = 'web-secure|default|web'  # entrées et resolver de Traefik lus sur le hub de production (docker inspect)


def run_platform_with_production(root, *args, labels=PROD_LABELS):
    """Faux `docker` : `inspect` répond par les étiquettes Traefik du hub de production (ou échoue si `labels` est None)."""
    marker = root / 'docker-called'
    inspect = f"printf '%s\\n' '{labels}'; return 0" if labels is not None else 'return 1'
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('RPG_', 'COMPOSE_', 'PLATFORM_', 'TRAEFIK_')) and key != 'ANTHROPIC_API_KEY'}
    env['BASH_FUNC_docker%%'] = (f'() {{ if [ "$1" = inspect ]; then {inspect}; fi; '
                                 f'[ "$1" = info ] || touch {marker}; return 0; }}')
    result = subprocess.run([str(root / 'scripts/platform.sh'), *args], cwd=root, env=env,
                            capture_output=True, text=True, timeout=120)
    return result, marker.exists()


PREPROD_ENV = 'PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\nRPG_IMAGE_TAG=preprod\n'


def test_preprod_up_refuses_traefik_entrypoints_unknown_to_the_production_traefik(tmp_path):
    """Premier déploiement (YVE-149) : `websecure` (défaut) au lieu de `web-secure` → Traefik ignore les routeurs, 404."""
    root = copy_platform(tmp_path, PREPROD_ENV + 'TRAEFIK_HTTPS_ENTRYPOINT=websecure\nTRAEFIK_CERTRESOLVER=default\n')
    result, compose_called = run_platform_with_production(root, '-p', 'rpgplat-preprod', 'up')
    assert result.returncode == 2, result.stderr
    assert 'TRAEFIK_HTTPS_ENTRYPOINT=web-secure' in result.stderr
    assert 'TRAEFIK_HTTP_ENTRYPOINT' not in result.stderr  # `web` par défaut, identique à la production
    assert not compose_called


def test_preprod_up_refuses_a_certresolver_different_from_production(tmp_path):
    root = copy_platform(tmp_path, PREPROD_ENV + 'TRAEFIK_HTTPS_ENTRYPOINT=web-secure\n')
    result, compose_called = run_platform_with_production(root, '-p', 'rpgplat-preprod', 'up')
    assert result.returncode == 2, result.stderr
    assert 'TRAEFIK_CERTRESOLVER=default' in result.stderr
    assert not compose_called


def test_preprod_up_with_the_production_traefik_settings_goes_on(tmp_path):
    root = copy_platform(tmp_path, PREPROD_ENV + 'TRAEFIK_HTTPS_ENTRYPOINT=web-secure\nTRAEFIK_CERTRESOLVER=default\n')
    result, compose_called = run_platform_with_production(root, '-p', 'rpgplat-preprod', 'up')
    assert 'TRAEFIK_' not in result.stderr, result.stderr
    assert "rpg-rules n'est pas un dépôt git" in result.stderr  # garde-fou franchi : `prepare` a commencé


def test_preprod_up_without_a_running_production_does_not_check_traefik(tmp_path):
    root = copy_platform(tmp_path, PREPROD_ENV)
    result, compose_called = run_platform_with_production(root, '-p', 'rpgplat-preprod', 'up', labels=None)
    assert 'TRAEFIK_' not in result.stderr, result.stderr
    assert "rpg-rules n'est pas un dépôt git" in result.stderr  # garde-fou franchi : `prepare` a commencé


def test_login_waits_a_bounded_time_for_the_hub_route_after_a_restart():
    """Répétition YVE-151 : restore-test échouait sur « connexion de preprod-mj refusée (HTTP 404) » juste après la
    restauration, Traefik n'ayant pas encore republié la route du hub."""
    stack, slept = FakeStack(), []
    stack.create('mj', 'secret', False)
    answers = [(404, None, None), (502, None, None)]

    def transport(user, method, url, headers, body):
        return answers.pop(0) if answers else stack(user, method, url, headers, body)

    member = preprod.Member(preprod.Platform(DOMAIN, transport, sleep=slept.append), 'mj', 'secret')
    assert member.csrf == 'csrf-mj' and slept == [3, 3]


def test_login_gives_up_when_the_hub_route_never_comes_back():
    slept = []
    platform = preprod.Platform(DOMAIN, lambda *a: (404, None, None), sleep=slept.append)
    with pytest.raises(RuntimeError, match='HTTP 404'):
        preprod.Member(platform, 'mj', 'secret')
    assert len(slept) == 30

"""Démo de recette jouée par des joueurs simulés (CDC « Parcours jusqu'à la première séance et démo de recette », lot 1).

Aucun service, conteneur ni réseau : les vérifications sont remplacées par des fausses, la table par un faux qui demande
des dés, docker par un faux exécuteur. Le jeu réel des 41 étapes se rejoue sur la pile locale :
`scripts/recette-demo.py local` (docs/demo-de-recette.md).
"""
import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import time
import uuid
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
spec = importlib.util.spec_from_file_location('recette_demo', ROOT / 'scripts/recette-demo.py')
rd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rd)

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
STEPS = rd.checklist()
DEMO = {'scenario': 'scenario/phare-des-brumes',
        'passages': [{'id': p, 'enabled': p != 'pupitre', 'title': {'fr': p.title(), 'en': p}}
                     for p in ('arrivee', 'garde-fous', 'taverne', 'sentier', 'porte', 'combat', 'effets-de-combat', 'butin',
                               'inventaire-de-groupe', 'vision', 'hauteur', 'xp', 'fin', 'tables-aleatoires', 'carnet',
                               'exports-pdf', 'jets-un-clic', 'carte-du-monde', 'ecran-salle', 'observateur', 'musique-generee',
                               'chat-vocal', 'saisie-vocale', 'dessin', 'acces-rapide', 'systemes-de-regles', 'partage-univers',
                               'cartes-3d', 'direction-artistique', 'pupitre')]}


def demo(**kw):
    return rd.Demo({}, DEMO, kw.pop('seed', 7), slugs={}, prepare=lambda: None, sleep=lambda s: None, **kw)


# ------------------------------------------------------------------------------------------------ couverture
def test_chaque_etape_de_la_liste_de_controle_a_sa_verification_automatique():
    ids = [s['id'] for s in STEPS]
    assert set(rd.CHECKS) == set(ids)  # PRS-15 : l'agent de recette coche toute la liste, rien n'est oublié
    assert {setup for setup, _, _ in rd.CHECKS.values()} <= set(rd.SETUPS)


# ------------------------------------------------------------------------------------------------ déroulé (PRS-18)
def test_meme_graine_meme_deroule_autre_graine_autre_deroule():
    def run(seed):
        d = demo(seed=seed)
        d.step = 'combat-attaque'
        faces = [d.face(1, 20) for _ in range(20)]
        d.note('verdict', status='réussie')
        return faces, d.fingerprint()
    assert run(7) == run(7)
    assert run(7)[1] != run(8)[1] and run(7)[0] != run(8)[0]


class FakeTable:
    """Table qui demande les dés d'une attaque en deux allers-retours (attaque, puis dégâts), comme rpg-rules."""

    def __init__(self):
        self.bodies = []

    def __call__(self, game, role, method, path, body=None, **kw):
        if method == 'GET':
            return {'version': 3}
        self.bodies.append(body)
        sent = {r['id'] for r in body['rolls']}
        if 'attack_roll:t' not in sent:
            return {'outcome': 'roll_required', 'rolls': [{'id': 'attack_roll:t', 'dice': {'count': 1, 'faces': 20}}]}
        if 'damage:t:0' not in sent:
            return {'outcome': 'roll_required', 'rolls': [{'id': 'damage:t:0', 'dice': {'count': 2, 'faces': 6}}]}
        return {'outcome': 'effects'}


def test_les_des_des_joueurs_simules_viennent_de_la_graine_et_s_accumulent():
    d = demo()
    d.games['mj'] = {'gm': 'mj'}
    d.table = FakeTable()
    answer = rd.with_dice(d, 'mj', 'joueur2', '/resolve', {'action': {}}, 'attaque', {'attack_roll': (14, 19)})
    assert answer == {'outcome': 'effects'}
    last = d.table.bodies[-1]
    assert last['dice'] == 'manual' and [r['id'] for r in last['rolls']] == ['attack_roll:t', 'damage:t:0']
    attack, damage = last['rolls'][0]['dice'], last['rolls'][1]['dice']
    assert 14 <= attack[0] <= 19 and len(damage) == 2 and all(1 <= f <= 6 for f in damage)
    again = demo()
    again.games['mj'], again.table = {'gm': 'mj'}, FakeTable()
    rd.with_dice(again, 'mj', 'joueur2', '/resolve', {'action': {}}, 'attaque', {'attack_roll': (14, 19)})
    assert again.table.bodies[-1]['rolls'] == last['rolls']  # même graine, mêmes dés


def test_la_scene_se_mesure_a_sa_diffusion_aux_joueurs_et_non_a_la_reponse_du_mj(monkeypatch):
    d, sent, delays = demo(), [], [0.3, 2.5]

    def launch(game, role, method, path, body=None, **kw):  # la diffusion suit la commande de `delay` secondes
        stamp = datetime.now(timezone.utc) + timedelta(seconds=delays.pop(0))
        sent.extend({'seq': len(sent) + 1, 'type': t, 'created_at': stamp.isoformat().replace('+00:00', 'Z')}
                    for t in ('scene.stage', 'narration.published'))
    d.table = launch
    monkeypatch.setattr(d, 'events', lambda game, role, after=0: [e for e in sent if e['seq'] > after])
    assert 'lancée en 0.' in rd.check_scene(d)
    with pytest.raises(rd.Failed, match='1 s au plus'):
        rd.check_scene(d)


def test_l_etat_s_affiche_sur_le_pion_du_personnage_vu_par_lui_et_par_les_autres(monkeypatch):
    d = demo()
    d.games['mj'] = {'players': ['joueur1', 'joueur2'], 'poisoned': 'joueur2',
                     'characters': {'joueur1': 'characters:character/a', 'joueur2': 'characters:character/b'}}
    seen = {'joueur2': ['condition/poisoned'], 'joueur1': ['condition/poisoned']}
    monkeypatch.setattr(rd, 'state_tokens', lambda d, game, viewer: [
        {'source_ref': 'characters:character/b', 'rules': {'conditions': [{'id': c} for c in seen[viewer]]}}])
    assert 'empoisonné' in rd.check_condition(d)
    seen['joueur1'] = []
    with pytest.raises(rd.Failed, match='pion non, fiche oui'):
        rd.check_condition(d)


def test_l_effet_du_combat_existe_sans_que_personne_le_demande():
    """Passage `effets-de-combat` : le rejeu du MJ prouve que la table a calculé l'effet ; 404 sinon."""
    d, calls = demo(), []
    d.games['mj'] = {'gm': 'mj'}
    answers = {'/state': (200, {'effects': {'enabled': True, 'reduced': False}}),
               '/effects/replay': (200, {'event_id': 'e5c1b0de-0000-4000-8000-000000000000'})}

    def table(game, role, method, path, body=None, what=None, **kw):
        calls.append((role, method, path))
        status, value = answers[path]
        if status != 200:
            raise rd.Failed(f'{what} : HTTP {status}')
        return value
    d.table = table
    d.team = {'mj': type('Member', (), {'api': lambda self, *a: (200, None)})()}
    assert 'rejoué (e5c1b0de…)' in rd.check_combat_effects(d)
    assert ('mj', 'POST', '/effects/replay') in calls
    answers['/effects/replay'] = (404, None)
    with pytest.raises(rd.Failed, match='aucun effet calculé'):
        rd.check_combat_effects(d)
    answers['/effects/replay'] = (200, {'event_id': 'e5c1b0de-0000-4000-8000-000000000000'})
    d.team = {'mj': type('Member', (), {'api': lambda self, *a: (404, None)})()}
    with pytest.raises(rd.Failed, match='licence JB2A non servie'):
        rd.check_combat_effects(d)
    answers['/state'] = (200, {'effects': {'enabled': False, 'reduced': False}})
    with pytest.raises(rd.Failed, match='réglages des effets'):
        rd.check_combat_effects(d)
def test_le_butin_se_partage_avec_un_de_pour_chaque_reclamant_et_la_bourse_va_a_la_caisse():
    """Passage `inventaire-de-groupe` : deux réclamations sur la lanterne, un d20 chacun, un seul gagnant ; 12 po à la
    caisse commune ; rien de perdu ni de dupliqué."""
    d, calls = demo(), []
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'campaign': 'campaign/c1',
                     'characters': {'joueur1': 'characters:character/a', 'joueur2': 'characters:character/b'}}
    item = 'party-item/0f0f0f0f-0000-4000-8000-000000000001'
    rounds = [[{'character_ref': 'characters:character/a', 'total': 7},
               {'character_ref': 'characters:character/b', 'total': 16}]]
    world = {'purse': {'gp': 3}, 'holder': 'character/b', 'status': 'open', 'rounds': rounds, 'to': 'characters:character/b'}

    def share():
        return {'share_id': 'loot-share/s1', 'status': world['status'], 'items': [{'item_id': item, 'name': 'Lanterne'}],
                'outcome': {item: {'to': world['to'], 'rounds': world['rounds'], 'status': 'done'}}}

    def call(role, method, service, path, body=None, what=None, **kw):
        calls.append((role, method, service, path.split('?')[0], body))
        if service == 'characters' and method == 'GET':
            return {'purse': dict(world['purse']), 'stash': {'items': []},
                    'characters': [{'id': world['holder'], 'items': [{'id': item, 'name': 'Lanterne'}]}]}
        if path.startswith('/api/v1/campaigns/c1/loot'):
            world['purse']['gp'] += world.get('coins', 12)
            return {'loot': {'id': 'loot/l1'}}
        if path.endswith('/resolve'):
            world['status'] = 'shared'
        if path.endswith('/loot-shares') and method == 'GET':
            return {'items': [share()]}
        return share()
    d.call = call
    d.table = lambda game, role, method, path, body=None, **kw: call(role, method, 'table', path, body, **kw)
    result = rd.check_party_loot(d)
    assert 'joueur2' in result and '12 po' in result, result
    claims = [(role, body['item_id']) for role, method, _, path, body in calls if path.endswith('/claims')]
    assert ('joueur1', item) in claims and ('joueur2', item) in claims
    world.update(status='open', rounds=[[{'character_ref': 'characters:character/b', 'total': 16}]])
    with pytest.raises(rd.Failed, match='un dé pour chacun'):
        rd.check_party_loot(d)
    world.update(status='open', rounds=rounds, to='characters:character/a')
    with pytest.raises(rd.Failed, match='plus haut dé'):
        rd.check_party_loot(d)
    world.update(status='open', to='characters:character/b', coins=0)  # pièces perdues en route
    with pytest.raises(rd.Failed, match='caisse commune : 0 po'):
        rd.check_party_loot(d)


def test_l_xp_de_fin_de_seance_permet_au_joueur_de_monter_au_niveau_2():
    """Passage `xp` : le MJ attribue au groupe le seuil du niveau 2 par personnage ; la fiche l'annonce ; joueur1 franchit
    l'assistant avec les choix proposés et passe au niveau 2."""
    d, calls = demo(), []
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'campaign': 'campaign/c1',
                     'characters': {'joueur1': 'characters:character/a', 'joueur2': 'characters:character/b'}}
    world = {'xp': 0, 'level': 1, 'share': None, 'step': 'hit_points'}
    steps = {'hit_points': 'features', 'features': 'review'}

    def call(role, method, service, path, body=None, what=None, **kw):
        calls.append((role, method, path.split('?')[0], body))
        path = path.split('?')[0]
        if path.endswith('/xp-awards'):
            world['xp'] += world['share'] if world['share'] is not None else body['amount'] // 2
            return {'share': body['amount'] // 2}
        if path.endswith('/campaigns/c1/progression'):
            return {'progression': {'mode': world.get('mode', 'xp')},
                    'characters': [{'id': 'character/a', 'xp': world['xp']}, {'id': 'character/b', 'xp': world['xp']}]}
        if path.endswith('/progression'):
            can = world['xp'] >= 300 and world['level'] == 1
            return {'xp': world['xp'], 'level': world['level'], 'next_level_xp': 300 if world['level'] == 1 else 900,
                    'can_level_up': can, 'notice': 'Tu peux monter de niveau' if can else None}
        if path.endswith('/step'):
            world['step'] = steps[body['step']]
        if path.endswith('/apply'):
            world['level'] += 1
        return {'step': world['step'], 'fields': [{'name': 'weapon_mastery', 'selected': ['longsword']}],
                'operation_id': 'op-1'}
    d.call = call
    result = rd.check_xp_level_up(d)
    assert '600 XP pour 2 personnages, 300 chacun' in result and 'niveau 2' in result, result
    award = next(body for _, method, path, body in calls if path.endswith('/xp-awards'))
    assert (award['source'], award['amount']) == ('manual', 600)
    assert ('joueur1', 'POST', '/api/v1/characters/a/level-up/assistant/step',
            {'step': 'features', 'values': {'weapon_mastery': ['longsword']}}) in calls
    world.update(xp=0, level=1, step='hit_points', share=100)  # part mal calculée
    with pytest.raises(rd.Failed, match='fiche à 100 XP'):
        rd.check_xp_level_up(d)
    world.update(xp=0, level=1, step='hit_points', share=None, mode='milestones')  # démo changée : jalons
    with pytest.raises(rd.Failed, match='attendue en XP'):
        rd.check_xp_level_up(d)


class FakeMember:
    """Débutant de la démo en deux clics : réponses du hub et de la table par (méthode, chemin sans requête)."""

    def __init__(self, demo=True, campaign='campaign/demo-1'):
        self.demo, self.campaign, self.calls, self.forgotten = demo, campaign, [], 0

    def forget(self):
        self.forgotten += 1

    def api(self, method, service, path, body=None, headers=None):
        self.calls.append((method, service, path.split('?')[0], body))
        route = (method, path.split('?')[0])
        if route == ('GET', '/api/v1/demo'):
            return 200, {'characters': [{'id': 'guerriere-naine'}, {'id': 'clerc-elfe'}]}
        if route == ('POST', '/api/v1/demo'):
            return 201, {'session_id': 'session/s-demo', 'state': 'running'}
        if route == ('GET', '/api/v1/sessions/s-demo/context'):
            return 200, {'demo': self.demo, 'campaign_ref': self.campaign, 'viewer_role': 'player',
                         'participants': [{'role': 'player', 'character_ref': 'characters:character/d'}]}
        if route == ('GET', '/api/v1/sessions/s-ia/context'):
            return 200, {'demo': False, 'campaign_ref': 'campaign/ia'}
        raise AssertionError(route)


def test_la_demo_en_deux_clics_ouvre_une_partie_du_mj_de_la_demo_sans_vraie_campagne():
    member = FakeMember()
    d = rd.Demo({'joueur2': member}, DEMO, 7, slugs={}, prepare=lambda: None, sleep=lambda s: None)
    d.games['ia'] = {'session': 's-ia', 'campaign': 'campaign/ia', 'players': ['joueur1', 'joueur2']}
    assert 'deux clics' in rd.check_two_clicks(d)
    assert ('POST', 'hub', '/api/v1/demo', {'character': 'guerriere-naine', 'lang': 'fr'}) in member.calls
    assert member.forgotten and d.games['demo'] == {
        'session': 's-demo', 'campaign': 'campaign/demo-1', 'gm': 'joueur2', 'players': ['joueur2'],
        'characters': {'joueur2': 'characters:character/d'}}
    d.games.pop('demo')
    d.team['joueur2'] = FakeMember(campaign='campaign/ia')  # le débutant retrouve une vraie campagne : échec
    with pytest.raises(rd.Failed, match='vraie campagne'):
        rd.check_two_clicks(d)
    d.team['joueur2'] = FakeMember(demo=False)
    with pytest.raises(rd.Failed, match='pas une démo'):
        rd.check_two_clicks(d)


class QuickAccessMember:
    """Accès rapide (YVE-361) : parties en cours du hub et refus de la table, selon le compte."""

    def __init__(self, items, table=200):
        self.items, self.table = items, table

    def api(self, method, service, path, body=None, headers=None):
        if (method, service, path) == ('GET', 'hub', '/api/v1/games/current'):
            return 200, {'items': self.items}
        if (method, service, path) == ('GET', 'table', '/api/v1/sessions/s-ia/state'):
            return self.table, {'error': {'code': 'not_found', 'message': 'Not found'}} if self.table == 404 else {}
        raise AssertionError((method, service, path))


def test_reprendre_mene_a_la_table_par_le_lien_direct_et_un_compte_sans_role_est_refuse():
    table = 'https://table.example/sessions/s-ia'
    ia = {'session_id': 'session/s-ia', 'state': 'running', 'role': 'player', 'table_url': table, 'resume_url': table}
    other = {**ia, 'session_id': 'session/s-autre', 'state': 'open', 'table_url': None, 'resume_url': '/games/s-autre/seat'}
    team = {'joueur1': QuickAccessMember([ia, other]), 'joueur3': QuickAccessMember([], table=404)}
    d = rd.Demo(team, DEMO, 7, slugs={}, prepare=lambda: None, sleep=lambda s: None)
    d.games['ia'] = {'session': 's-ia', 'campaign': 'campaign/ia', 'gm': 'hote', 'players': ['joueur1', 'joueur2']}
    assert 'Reprendre' in rd.check_quick_access(d)
    team['joueur1'].items = [other, ia]  # la partie en cours n'est pas en tête
    with pytest.raises(rd.Failed, match='en tête'):
        rd.check_quick_access(d)
    team['joueur1'].items = [{**ia, 'resume_url': '/games/s-ia/seat'}]  # « Reprendre » ne mène pas à la table
    with pytest.raises(rd.Failed, match='lien direct'):
        rd.check_quick_access(d)
    team['joueur1'].items = [ia]
    team['joueur3'].items = [ia]  # un compte sans rôle dans la partie la voit
    with pytest.raises(rd.Failed, match='sans rôle'):
        rd.check_quick_access(d)
    team['joueur3'] = QuickAccessMember([], table=200)  # … ou la table le laisse entrer
    with pytest.raises(rd.Failed, match='sans rôle'):
        rd.check_quick_access(d)


class HumanGmHub:
    """Hub d'un MJ humain qui mène déjà `running` (ART-10) : tout démarrage d'une autre partie est refusé en la nommant,
    jusqu'à sa mise en pause. `refuse=False` : le hub ne fait pas respecter la règle."""
    def __init__(self, running=None, refuse=True, older=(), pausable=True):
        self.running, self.refuse, self.calls, self.created, self.older = running, refuse, [], 0, list(older)
        self.pausable, self.present = pausable, True

    def api(self, method, service, path, body=None, headers=None):
        self.calls.append((method, path))
        if service == 'codex':  # univers déjà semé
            return 200, {}
        if (method, path) == ('POST', '/api/v1/games'):
            self.created += 1
            ident = f'000{self.created}'
            return 201, {'session_id': f'session/{ident}', 'campaign_id': f'campaign/{ident}',
                         'join_url': f'https://hub/join/j{ident}'}
        if path == '/api/v1/join':
            return 200, {}
        if path.endswith('/members'):
            return 200, {'items': [{'user_id': 'user/g', 'role': 'gm'}, {'user_id': 'user/j1', 'role': 'player'}]}
        if method == 'DELETE':
            return 200, {'status': 'ok'}
        if path.endswith('/seat'):
            return 200, {'character_ref': 'characters:character/c-' + path.split('/')[4]}
        if path.endswith('/presence'):
            self.present = True
            return 200, {}
        if path.endswith('/pause'):
            self.present = False  # des dizaines de parties à mettre en pause : plus de 90 s, présence expirée (YVE-377)
            if self.pausable and path.split('/')[4] == (self.running or '').removeprefix('session/'):
                self.running = self.older.pop(0) if self.older else None
            return 200, {'paused': True}
        if path.endswith('/start'):
            if not self.present:
                return 409, {'error': {'code': 'conflict', 'message': 'conflict', 'details': [{'code': 'no_ready_player'}]}}
            if self.refuse and self.running and self.running != 'session/' + path.split('/')[4]:
                return 409, {'error': {'code': 'conflict', 'message': 'Conflit', 'details': [
                    {'code': 'gm_game_active', 'session_id': self.running, 'name': 'Le Phare des Brumes'}]}}
            self.running = 'session/' + path.split('/')[4]
            return 200, {'state': 'running'}
        raise AssertionError((method, service, path))

    def forget(self):
        pass


def test_le_mj_humain_d_une_execution_precedente_met_sa_partie_en_pause_avant_d_en_demarrer_une_autre():
    """YVE-365 (ART-10) : en préprod, la partie au MJ humain de l'exécution précédente tourne encore ; le démarrage de la
    nouvelle est refusé, la démo les met en pause une à une comme le propose le salon, puis démarre la sienne. Une
    partie que la pause n'arrête pas fait échouer la mise en place au lieu de boucler."""
    hub = HumanGmHub(running='session/ancienne', older=['session/plus-ancienne'])
    team = {'mj': hub, 'joueur1': hub, 'joueur2': hub}
    d = rd.Demo(team, DEMO, 7, slugs={'mj': 'cote-mj'}, prepare=lambda: None, sleep=lambda s: None)
    assert d.create_game('mj', 'mj', 'human', ['joueur1', 'joueur2']) == {'state': 'running'}
    starts = [p for m, p in hub.calls if p.endswith(('/start', '/pause'))]
    assert starts == ['/api/v1/games/0001/start', '/api/v1/games/ancienne/pause', '/api/v1/games/0001/start',
                      '/api/v1/games/plus-ancienne/pause', '/api/v1/games/0001/start']
    assert hub.running == 'session/0001' and d.games['mj']['characters']['joueur1'].endswith('c-0001')
    stuck = HumanGmHub(running='session/ancienne', pausable=False)  # la pause n'arrête pas la partie
    d = rd.Demo({'mj': stuck, 'joueur1': stuck}, DEMO, 7, slugs={'mj': 'cote-mj'}, prepare=lambda: None,
                sleep=lambda s: None)
    with pytest.raises(rd.Failed, match='HTTP 409'):
        d.create_game('mj', 'mj', 'human', ['joueur1'])
    assert [p for m, p in stuck.calls if p.endswith(('/start', '/pause'))] == [
        '/api/v1/games/0001/start', '/api/v1/games/ancienne/pause', '/api/v1/games/0001/start']


class ClosingHub(HumanGmHub):
    """`HumanGmHub` qui rend le contexte d'une séance et la clôt (version vérifiée comme au hub), lit et archive les
    fiches (rpg-characters : `DELETE` avec la version lue et un identifiant d'opération, 404 ensuite)."""
    def __init__(self, **kw):
        super().__init__(**kw)
        self.closed, self.failing, self.archived, self.failing_sheets, self.order = [], set(), [], set(), []

    def api(self, method, service, path, body=None, headers=None):
        if service == 'characters':
            ident = path.rsplit('/', 1)[1]
            if ident in self.archived:
                return 404, {'error': {'code': 'not_found'}}
            if method == 'GET':
                return 200, {'id': ident, 'version': 4}
            assert method == 'DELETE' and body['expected_version'] == 4 and body['operation_id']
            if ident in self.failing_sheets:
                return 409, {'error': {'code': 'conflict'}}
            self.archived.append(ident)
            self.order.append(('fiche', ident))
            return 200, {'id': ident, 'archived': True}
        if '/api/v1/sessions/' in path and not path.endswith('/presence'):
            ident = path.split('/')[4]
            if ident in self.failing:
                return 503, {'error': {'code': 'service_unavailable'}}
            if method == 'GET' and path.endswith('/context'):
                return 200, {'session': {'version': 3, 'state': 'closed' if ident in self.closed else 'running'}}
            assert (method, body) == ('PATCH', {'expected_version': 3, 'state': 'closed'}) and ident not in self.closed
            self.closed.append(ident)
            self.order.append(('partie', ident))
            return 200, {'state': 'closed'}
        return super().api(method, service, path, body, headers)


def play_two_human_games(monkeypatch, hub, crash=None):
    """Exécution qui lance une partie au MJ IA et deux parties au MJ humain, puis se termine (ou s'interrompt)."""
    def run_steps(d, steps, enabled):
        d.create_game('ia', 'mj', 'ai', ['joueur1'])
        hub.running = 'session/ancienne'  # laissée par une exécution interrompue, ou créée à la main
        d.create_game('mj', 'mj', 'human', ['joueur1'])
        d.create_game('obs', 'mj', 'human', ['joueur1'])
        d.games['obs'] = {}  # remplacée ensuite : la partie démarrée reste à clore
        if crash:
            raise crash
    monkeypatch.setattr(rd.Demo, 'run_steps', run_steps)
    return rd.play({'mj': hub, 'joueur1': hub}, DEMO, 7, slugs={'ia': 'cote-ia', 'mj': 'cote-mj', 'obs': 'cote-mj'},
                   prepare=lambda: None, sleep=lambda s: None)


def test_la_demo_termine_a_la_fin_toutes_ses_parties_et_archive_les_fiches_qu_elle_a_creees(monkeypatch):
    """YVE-377 : laissées en pause, les parties s'accumulaient (34 en préprod) et le hub les relisait une à une à chaque
    démarrage. YVE-571 : MJ IA compris, et une fiche archivée par place prise. Seul ce que cette exécution a créé est
    touché : une autre partie du compte est seulement mise en pause, sa fiche n'est pas lue."""
    hub = ClosingHub()
    play_two_human_games(monkeypatch, hub)
    assert hub.closed == ['0001', '0002', '0003']
    assert hub.archived == ['c-0001', 'c-0002', 'c-0003']
    assert ('POST', '/api/v1/games/ancienne/pause') in hub.calls
    assert not any('ancienne' in p for m, p in hub.calls if m in ('PATCH', 'DELETE'))
    assert [kind for kind, _ in hub.order] == ['partie'] * 3 + ['fiche'] * 3  # fiche engagée : séances closes d'abord


def test_la_demo_range_meme_si_elle_s_interrompt(monkeypatch):
    hub = ClosingHub()
    with pytest.raises(KeyboardInterrupt):
        play_two_human_games(monkeypatch, hub, crash=KeyboardInterrupt())
    assert hub.closed == ['0001', '0002', '0003'] and hub.archived == ['c-0001', 'c-0002', 'c-0003']


def test_un_refus_de_rangement_est_signale_sans_changer_le_verdict_ni_bloquer_les_autres(monkeypatch, capsys):
    hub = ClosingHub()
    hub.failing.add('0002')
    hub.failing_sheets.add('c-0001')
    d = play_two_human_games(monkeypatch, hub)
    assert hub.closed == ['0001', '0003'] and hub.archived == ['c-0002', 'c-0003'] and d.results == []
    err = capsys.readouterr().err
    assert '0002' in err and 'c-0001' in err
    d.close_games()  # déjà rangé : aucune deuxième clôture ni archivage
    assert hub.closed == ['0001', '0003'] and hub.archived == ['c-0002', 'c-0003']


def test_une_deuxieme_partie_du_mj_humain_est_refusee_au_demarrage():
    def demo(hub):
        d = rd.Demo({'mj': hub, 'joueur1': hub}, DEMO, 7, slugs={'mj': 'cote-mj'}, prepare=lambda: None,
                    sleep=lambda s: None)
        d.games['mj'] = {'session': 's-mj', 'campaign': 'campaign/mj', 'gm': 'mj', 'players': ['joueur1'],
                         'slug': 'cote-mj'}
        return d
    hub = HumanGmHub(running='session/s-mj')
    assert 'refusée' in rd.check_one_active_game(demo(hub))
    assert hub.running == 'session/s-mj'  # la partie de la taverne continue, la deuxième reste ouverte
    assert not any(p.endswith('/pause') for _, p in hub.calls)
    assert ('DELETE', '/api/v1/campaigns/0001/members/j1') in hub.calls  # le joueur ne garde pas cette partie
    with pytest.raises(rd.Failed, match='gm_game_active'):  # le hub laisse démarrer une deuxième partie
        rd.check_one_active_game(demo(HumanGmHub(running='session/s-mj', refuse=False)))

def test_le_faux_fournisseur_joue_la_demo_et_une_partie_normale_n_est_pas_une_demo(monkeypatch):
    d = rd.Demo({'joueur1': FakeMember()}, DEMO, 7, slugs={}, prepare=lambda: None, sleep=lambda s: None)
    d.games.update(ia={'session': 's-ia'}, demo={'session': 's-demo', 'players': ['joueur2']})
    turns = []
    monkeypatch.setattr(rd, 'ai_action', lambda d, role, text, game='ia': turns.append((role, game)) or (
        'completed', ['Yann le passeur vous attend sur le quai.']))
    assert 'faux fournisseur' in rd.check_fake_provider(d) and turns == [('joueur2', 'demo')]
    monkeypatch.setattr(rd, 'ai_action', lambda d, role, text, game='ia': ('failed', []))
    with pytest.raises(rd.Failed, match='failed'):
        rd.check_fake_provider(d)
    d.games.pop('demo')  # second clic en échec : aucune démo à jouer, un message clair et non « KeyError » (YVE-290)
    with pytest.raises(rd.Failed, match='aucune démo ouverte : l’étape arrivee-deux-clics a échoué'):
        rd.check_fake_provider(d)


class SafetyStack:
    """Hub et table de la partie au MJ IA pour le passage garde-fous : « Mes limites » par la session du navigateur,
    contrôle du salon, corrections, annulation et journal de l'hôte. `leak`, `named`, `silent` : un défaut à détecter."""

    def __init__(self, warn=True, leak=False, named=False, refuse=False, silent=False):
        self.warn, self.leak, self.named, self.refuse, self.silent = warn, leak, named, refuse, silent
        self.limits, self.events, self.journal, self.calls = {}, [], set(), []

    def member(self, name):
        stack = self

        class Member:
            sub = 'user/' + name

            def browser(self, method, path, body=None):
                stack.calls.append(('browser', name, method, path))
                if method == 'PUT':
                    stack.limits[name] = body['items']
                    return 200, {'items': body['items'], 'source': 'campaign'}
                return 200, {'items': stack.limits.get(name, [])}

            def api(self, method, service, path, body=None, headers=None):
                return stack.api(name, method, service, path.split('?')[0], body)
        member = Member()
        member.name = name
        return member

    def api(self, user, method, service, path, body):
        self.calls.append((user, method, service, path))
        if (method, path) == ('GET', '/api/v1/campaigns/c-ia/limits/table'):
            if self.leak:
                return 200, {'lines': [{'id': 'confinement'}], 'veils': [], 'free_lines': [], 'free_veils': []}
            return 403, {'error': {'code': 'forbidden'}}
        if (method, path) == ('POST', '/api/v1/games/s-ia/limits-check'):
            warnings = [{'theme': 'confinement', 'label': 'Enfermement et étouffement'}] if self.warn else []
            return 200, {'status': 'checked', 'warnings': warnings, 'complete': True, 'stale': False,
                         **({'by': 'joueur1'} if self.named else {})}
        if (method, path) == ('PUT', '/api/v1/sessions/s-ia/presence'):
            return 200, {}
        if (method, path) == ('GET', '/api/v1/sessions/s-ia/events'):
            return 200, {'items': list(self.events)}
        if (method, path) == ('POST', '/api/v1/sessions/s-ia/corrections'):
            kind = 'correction.refused' if self.refuse else 'correction.applied'
            self.events.append({'seq': len(self.events) + 1, 'type': 'agent.' + kind,
                                'payload': {'data': {'reason': 'Yann tient bien une lanterne.'}}})
            self.journal |= {'correction.requested', kind}
            return 202, {'action_id': 'action/c1'}
        if (method, path) == ('GET', '/api/v1/sessions/s-ia/actions/c1'):
            return 200, {'status': 'completed'}
        if (method, path) == ('GET', '/api/v1/sessions/s-ia/console/journal'):
            return 200, {'items': [{'kind': 'safety', 'type': kind} for kind in sorted(self.journal)]}
        if (method, path) == ('POST', '/api/v1/sessions/s-ia/console/undo-turn'):
            if user != 'hote':
                return 403, {'error': {'code': 'forbidden'}}
            if not self.silent:
                self.events.append({'seq': len(self.events) + 1, 'type': 'turn.undone'})
                self.journal.add('turn.undone')
            return 200, {'undone': 'action/a1', 'since_seq': 3, 'unrestored': []}
        raise AssertionError((user, method, service, path))


def safety_demo(stack, monkeypatch=None):
    team = {role: stack.member(role) for role in ('hote', 'joueur1', 'joueur2')}
    d = rd.Demo(team, DEMO, 7, slugs={}, prepare=lambda: None, sleep=lambda s: None)
    d.games['ia'] = {'session': 's-ia', 'campaign': 'campaign/c-ia', 'gm': 'hote', 'players': ['joueur1', 'joueur2'],
                     'characters': {'joueur1': 'characters:character/j1', 'joueur2': 'characters:character/j2'}}
    if monkeypatch is not None:
        monkeypatch.setattr(rd, 'ai_action', lambda d, role, text, game='ia': ('completed', ['Yann vous regarde.']))
    return d


def test_la_ligne_d_un_joueur_est_posee_pour_la_campagne_et_seul_le_mj_ia_lit_celles_de_la_table():
    stack = SafetyStack()
    assert "ni l'hôte ni l'autre joueur" in rd.check_limits(safety_demo(stack))
    assert ('browser', 'joueur1', 'PUT', '/api/v1/me/campaigns/c-ia/limits') in stack.calls  # jamais le profil
    assert stack.limits['joueur1'] == [{'type': 'line', 'theme': 'confinement'}]
    assert {('hote', 'GET', 'hub', '/api/v1/campaigns/c-ia/limits/table'),
            ('joueur2', 'GET', 'hub', '/api/v1/campaigns/c-ia/limits/table')} <= set(stack.calls)
    with pytest.raises(rd.Failed, match='lues par hote'):
        rd.check_limits(safety_demo(SafetyStack(leak=True)))


def test_l_hote_est_prevenu_du_theme_sans_savoir_qui():
    assert '« Enfermement et étouffement », sans nom' in rd.check_launch_warning(safety_demo(SafetyStack()))
    with pytest.raises(rd.Failed, match=r"avertissements \[\]"):
        rd.check_launch_warning(safety_demo(SafetyStack(warn=False)))
    with pytest.raises(rd.Failed, match='nomme joueur1'):
        rd.check_launch_warning(safety_demo(SafetyStack(named=True)))


def test_une_correction_appliquee_ou_refusee_est_notee_au_journal_de_l_hote(monkeypatch):
    assert 'correction appliquée' in rd.check_correction(safety_demo(SafetyStack(), monkeypatch))
    refused = rd.check_correction(safety_demo(SafetyStack(refuse=True), monkeypatch))
    assert 'refusée' in refused and 'Yann tient bien une lanterne.' in refused


def test_seul_l_hote_annule_le_dernier_tour_et_la_table_l_annonce():
    stack = SafetyStack()
    assert 'refusé à un joueur' in rd.check_undo(safety_demo(stack))
    assert ('joueur1', 'POST', 'table', '/api/v1/sessions/s-ia/console/undo-turn') in stack.calls
    with pytest.raises(rd.Failed, match='non annoncée'):
        rd.check_undo(safety_demo(SafetyStack(silent=True)))


class AmbianceTable:
    """Table d'une partie au MJ humain : l'ambiance suit le mode sauf verrou du MJ (PA-9). `ignore_lock` : la table
    changerait l'ambiance verrouillée à tort."""

    def __init__(self, ignore_lock=False):
        self.ignore_lock, self.mode, self.calls = ignore_lock, 'narration', []
        self.ambiance = {'ambiance': 'narration', 'manual': False, 'locked': False}

    def __call__(self, game, role, method, path, body=None, **kw):
        self.calls.append((role, method, path, {k: v for k, v in (body or {}).items() if k not in ('operation_id', 'expected_version')}))
        if path == '/ambiance/audio':
            if 'ambiance' in body:
                self.ambiance.update(ambiance=body['ambiance'], manual=True)
            if 'locked' in body:
                self.ambiance['locked'] = body['locked']
        elif path == '/mode':
            self.mode = body['mode']
            if self.ignore_lock or not self.ambiance['locked']:
                self.ambiance.update(ambiance=body['mode'], manual=False)
        return {'version': 4, 'mode': self.mode, 'ambiance': dict(self.ambiance)}


def test_le_mj_choisit_la_taverne_et_la_verrouille_le_mode_ne_la_change_plus():
    """Pupitre d'ambiance, lot 5 (PA-8, PA-9) : choisie et verrouillée au pupitre, la taverne tient pendant un changement
    de mode ; libérée, l'ambiance suit de nouveau la partie (mode d'origine rendu)."""
    d = demo()
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2']}
    d.table = table = AmbianceTable()
    assert 'taverne' in rd.check_tavern_ambiance(d)
    writes = [(path, body) for role, method, path, body in table.calls if method == 'POST']
    assert writes[0] == ('/ambiance/audio', {'ambiance': 'taverne', 'locked': True})
    assert ('/ambiance/audio', {'locked': False}) in writes and writes[-1] == ('/mode', {'mode': 'narration'})
    assert {role for role, method, *_ in table.calls if method == 'POST'} == {'mj'}  # le pupitre est au MJ
    assert table.mode == 'narration' and table.ambiance == {'ambiance': 'narration', 'manual': False, 'locked': False}
    d.table = AmbianceTable(ignore_lock=True)
    with pytest.raises(rd.Failed, match='verrouill'):
        rd.check_tavern_ambiance(d)


class MeasureTable:
    """Table de la mesure des distances : une mesure privée n'est rendue qu'à son auteur ; partagée, à la télé aussi.
    `leak` : la table montrerait une mesure privée à la télé (`tv`) ou au MJ (`gm`) ; `down` : le moteur ne répond pas."""

    def __init__(self, leak=None, down=False):
        self.leak, self.down, self.calls, self.measures = leak, down, [], {}

    def __call__(self, game, role, method, path, body=None, **kw):
        self.calls.append((role, method, path, body))
        if path == '/state':
            return {'tokens': [{'id': 'token/j1', 'source_ref': 'characters:character/j1', 'x': 2, 'y': 3},
                               {'id': 'token/loup', 'source_ref': 'codex:npc/loup', 'x': 8, 'y': 3},
                               {'id': 'token/j2', 'source_ref': 'characters:character/j2', 'x': 12, 'y': 9},
                               {'id': 'token/gwen', 'source_ref': 'codex:npc/gwen', 'x': 4, 'y': 4}]}
        if method == 'POST':
            cells = max(abs(body['points'][1]['x'] - body['points'][0]['x']), abs(body['points'][1]['y'] - body['points'][0]['y']))
            self.measures[body['measure_id']] = item = {**body, 'actor': role, 'shared': body.get('shared', False),
                'approximate': self.down, 'distance': {'cells': cells, 'feet': cells * 5, 'meters': cells * 1.5}}
            return item
        if method == 'DELETE':
            self.measures.pop(path.rsplit('/', 1)[-1], None)
            return None
        tv = path.endswith('view=tv')
        leaks = self.leak == 'tv' and tv or self.leak == 'gm' and role == 'mj' and not tv
        return {'items': [m for m in self.measures.values() if m['shared'] or leaks or not tv and m['actor'] == role]}


def test_un_joueur_mesure_jusqu_a_l_ennemi_le_plus_eloigne_puis_partage_sur_la_tele():
    """Mesure des distances, lot 1 : 9 m (6 cases) du pion au loup (l'autre joueur, plus loin, n'est pas un ennemi), vue
    du seul joueur, puis sur la télé, puis effacée."""
    d = demo()
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'tokens': {'joueur1': 'token/j1'}}
    d.table = table = MeasureTable()
    assert rd.check_measure(d) == 'mesure de 9 m (6 cases) par le moteur de règles ; vue du seul joueur, puis partagée sur la télé'
    posts = [body for role, method, path, body in table.calls if method == 'POST']
    assert posts[0]['points'] == [{'x': 2, 'y': 3}, {'x': 8, 'y': 3}] and posts[1]['shared'] is True
    assert {role for role, method, *_ in table.calls if method in ('POST', 'DELETE')} == {'joueur1'}
    assert table.measures == {}  # effacée à la fin : rien ne reste sur la télé
    for leak in ('tv', 'gm'):  # ni la télé, ni le MJ ne voient une mesure privée (MD-8)
        d.table = MeasureTable(leak=leak)
        with pytest.raises(rd.Failed, match='privée visible'):
            rd.check_measure(d)
    d.table = MeasureTable(down=True)
    with pytest.raises(rd.Failed, match='sans le moteur'):
        rd.check_measure(d)


class RangeTable:
    """Table des portées : le loup est hors de portée d'un sort de contact ; une demande va au MJ seul, une exception
    accordée laisse partir le jet. `leak` : l'autre joueur verrait la demande ; `lax` : la table laisserait partir un jet
    hors de portée sans exception ; `down` : le moteur ne répond pas."""

    def __init__(self, leak=False, lax=False, down=False):
        self.leak, self.lax, self.down, self.calls, self.requests = leak, lax, down, [], {}

    def __call__(self, game, role, method, path, body=None, accepted=(200, 201), **kw):
        self.calls.append((role, method, path, body))
        if path == '/state':
            return {'version': 4, 'tokens': [{'id': 'token/j1', 'source_ref': 'characters:character/j1', 'x': 2, 'y': 3},
                                             {'id': 'token/loup', 'source_ref': 'codex:npc/loup', 'x': 8, 'y': 3},
                                             {'id': 'token/j2', 'source_ref': 'characters:character/j2', 'x': 3, 'y': 3}]}
        if path == '/ranges':
            return {'approximate': self.down, 'targets': [
                {'target': 'token/loup', 'band': None if self.down else 'out_of_range', 'distance_feet': 30, 'distance_meters': 9},
                {'target': 'token/j2', 'band': None if self.down else 'normal', 'distance_feet': 5, 'distance_meters': 1.5}]}
        if path == '/range-requests' and method == 'POST':
            ident = f'range-request/{len(self.requests)}'
            self.requests[ident] = item = {'id': ident, 'status': 'pending', 'actor': role}
            return item
        if path.startswith('/range-requests?') or path == '/range-requests':
            items = [r for r in self.requests.values() if r['status'] == 'pending']
            return {'items': items if role == 'mj' or self.leak else []}
        if path.endswith('/decision'):
            ident = 'range-request/' + path.split('/')[2]
            self.requests[ident]['status'] = 'accepted' if body['accepted'] else 'refused'
            return self.requests[ident]
        if path == '/resolve':
            granted = self.requests.get(body.get('range_exception'), {}).get('status') == 'accepted'
            status = 200 if granted or self.lax else 409
            if status not in accepted:
                raise rd.Failed(f'jet : HTTP {status}')
            return {'outcome': 'effects'}
        raise AssertionError(path)


def test_hors_de_portee_le_mj_refuse_puis_accorde_et_l_exception_est_au_journal():
    """Mesure des distances, lot 2 : le loup à 9 m est hors de portée d'un sort de contact ; jet refusé ; demande au MJ
    seul ; refusée, rien ne part ; accordée, le jet part et l'exception est lue au journal du hub."""
    d = demo()
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'tokens': {'joueur1': 'token/j1'}, 'session': 's'}
    d.table = table = RangeTable()
    journal = []
    d.call = lambda role, method, service, path, body=None, **kw: {'items': journal}
    d.wait = lambda what, probe, timeout=60.0, every=1.0: probe() or (_ for _ in ()).throw(rd.Failed(what))
    journal.append({'data': {'range_request_id': 'range-request/1'}})
    assert rd.check_range(d).startswith('cible à 9 m hors de portée de Poigne électrique : jet refusé')
    resolves = [body for role, method, path, body in table.calls if path == '/resolve']
    assert [r.get('range_exception') for r in resolves] == [None, 'range-request/0', 'range-request/1']
    assert all(r['range'] == {'spell': 'spell/shocking-grasp'} and r['action']['target'] == 'token/loup' for r in resolves)
    for broken, match in ((dict(leak=True), 'autre joueur'), (dict(lax=True), 'HTTP 200'), (dict(down=True), 'sans le moteur')):
        d.table = RangeTable(**broken)
        with pytest.raises(rd.Failed, match=match):
            rd.check_range(d)
    d.table, journal[:] = RangeTable(), []
    with pytest.raises(rd.Failed, match='journal'):
        rd.check_range(d)


class RandomTablesStack:
    """Tables aléatoires de la partie au MJ humain : rencontres de base filtrées par le niveau, rumeurs de l'univers dont
    une ligne sur les araignées, écartée dès qu'un joueur a posé sa ligne ; journal de séance du hub (MJ : tout ;
    joueurs : le public). `leak` : un tirage privé au journal public ; `unfiltered` : la ligne n'écarte rien ; `heavy` :
    rencontre hors du budget du groupe ; `extra` : le tirage montré envoie aussi les lignes ; `slow` : 2 s par tirage."""
    RUMORS = ['phare-eteint', 'lumieres-recifs', 'cloche-greve', 'araignees-cave']

    def __init__(self, leak=False, unfiltered=False, heavy=False, extra=False, slow=False):
        self.leak, self.unfiltered, self.heavy, self.extra, self.slow = leak, unfiltered, heavy, extra, slow
        self.journal, self.limits, self.draws, self.now, self.rng = [], [], [], 0.0, __import__('random').Random(3)

    def table(self, game, role, method, path, body=None, **kw):
        if path.startswith('/random-tables?'):
            return {'tables': [{'id': rd.ENCOUNTERS}, {'id': rd.RUMORS}], 'party': {'level': 1, 'size': 2},
                    'unavailable': [], 'draws': list(reversed(self.draws))}
        if path == '/random-tables/draws':
            self.now += 2.0 if self.slow else 0.1
            return self.draw(body)
        if path == '/random-tables/show':
            draw = next(d for d in self.draws if d['id'] == body['draw_id'])
            shown = {'draw_id': draw['id'], 'name': 'Rumeurs du Noroît', 'category': 'rumor', 'label': draw['result']['label'],
                     'count': None, 'die': {'faces': 3, 'value': 1}, 'lang': 'fr'}
            self.write('public', shown | ({'rows': self.RUMORS} if self.extra else {}), 'shown')
            return {'draw': draw}
        raise AssertionError(path)

    def write(self, visibility, data, action):
        self.journal.append({'visibility': visibility, 'text': action, 'data': data | {'kind': 'random_table', 'action': action}})

    def call(self, role, method, service, path, body=None, **kw):
        assert (method, service) == ('GET', 'hub') and path.startswith('/api/v1/sessions/s/journal?')
        items = [e for e in self.journal if role == 'mj' or e['visibility'] == 'public']
        offset = int(path.split('offset=')[1])
        return {'items': items[offset:offset + 200], 'total': len(items)}

    def draw(self, body):
        table = body.get('table') or next(d['table'] for d in self.draws if d['id'] == body['reroll_of'])
        if table == rd.ENCOUNTERS:
            result, filtered = {'row': 'bandit', 'label': 'Bandit', 'count': 2, 'xp': 500 if self.heavy else 50}, 18
        else:
            rows = [r for r in self.RUMORS if self.unfiltered or r != rd.SPIDERS or not self.limits]
            if body.get('choose'):
                if body['choose'] not in rows:
                    return {'draw': None, 'referral': {'reason': 'invalid_request'}}
                row = body['choose']
            else:
                row = self.rng.choice(rows)
            result, filtered = {'row': row, 'label': row.replace('-', ' ')}, 4 - len(rows)
        draw = {'id': f'draw/{len(self.draws)}', 'table': table, 'mode': 'reroll' if body.get('reroll_of') else 'roll',
                'reroll_of': body.get('reroll_of'), 'result': result, 'steps': [{'filtered': filtered}]}
        self.draws.append(draw)
        self.write('public' if self.leak else 'gm', draw, 'drawn')
        return {'draw': draw, 'referral': None}


def random_tables_demo(stack):
    d = demo()
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'session': 's', 'campaign': 'campaign/c-mj'}
    d.table, d.call = stack.table, stack.call
    d.clock = lambda: stack.now
    d.wait = lambda what, probe, timeout=60.0, every=1.0: probe() or (_ for _ in ()).throw(rd.Failed(what))

    class Member:
        def api(self, method, service, path, body=None, headers=None):
            assert path == '/api/v1/sessions/s/random-tables'
            return 403, None

        def browser(self, method, path, body=None):
            assert path == '/api/v1/me/campaigns/c-mj/limits'  # la campagne de la partie, jamais le profil
            stack.limits = body['items']
            return 200, {'items': body['items']}
    d.team = {role: Member() for role in ('mj', 'joueur1', 'joueur2')}
    return d


def test_le_mj_tire_une_rencontre_a_la_mesure_du_groupe_en_prive_puis_la_relance():
    stack = RandomTablesStack()
    observed = rd.check_random_encounter(random_tables_demo(stack))
    assert observed.startswith('« Bandit » (×2, 50 XP sur un budget de 150) pour 2 personnages de niveau 1')
    assert [d['mode'] for d in stack.draws] == ['roll', 'reroll'] and stack.draws[1]['reroll_of'] == 'draw/0'
    for broken, match in ((dict(leak=True), 'non montré lu par joueur1'), (dict(heavy=True), 'non adaptée')):
        with pytest.raises(rd.Failed, match=match):
            rd.check_random_encounter(random_tables_demo(RandomTablesStack(**broken)))


def test_la_rumeur_montree_arrive_chez_les_joueurs_sans_les_autres_lignes():
    assert 'montrée sur la télé et chez les joueurs avec son dé (d3)' in rd.check_random_rumor(random_tables_demo(RandomTablesStack()))
    with pytest.raises(rd.Failed, match='envoie aussi rows'):
        rd.check_random_rumor(random_tables_demo(RandomTablesStack(extra=True)))
    with pytest.raises(rd.Failed, match='non montré lu par joueur1'):
        rd.check_random_rumor(random_tables_demo(RandomTablesStack(leak=True)))


def test_un_theme_refuse_par_un_joueur_n_est_jamais_tire_ni_choisi():
    stack = RandomTablesStack()
    observed = rd.check_random_line(random_tables_demo(stack))
    assert stack.limits == [{'type': 'line', 'theme': 'spiders-insects'}]
    assert observed.startswith('16 tirages sans la rumeur des araignées') and 'choix refusé (invalid_request)' in observed
    for broken, match in ((dict(unfiltered=True), 'malgré la ligne'), (dict(slow=True), 'au-delà de 1 s')):
        with pytest.raises(rd.Failed, match=match):
            rd.check_random_line(random_tables_demo(RandomTablesStack(**broken)))


class MudTable:
    """Combat sur la carte 20 × 10 sans murs (Mesure des distances, lot 4) : la boue dessinée par le MJ compte double pour
    la magicienne (9 m de déplacement) ; `free` : la table ne compterait pas la boue ; `leak` : la joueuse recevrait les
    contours du MJ ; `lax` : la table laisserait passer un pas au-delà du restant ; `free_move` : le trajet compterait la
    boue, pas le déplacement."""

    def __init__(self, free=False, leak=False, lax=False, free_move=False):
        self.free, self.leak, self.lax, self.free_move, self.calls = free, leak, lax, free_move, []
        self.active, self.moved, self.mud, self.at = 'token/bandit', 0.0, [], (7, 4)

    def __call__(self, game, role, method, path, body=None, accepted=(200, 201), **kw):
        self.calls.append((role, method, path, body))
        mud = {3, 4} if self.mud else set()
        if path == '/combat/next':
            self.active, self.moved = 'token/a' if self.active == 'token/bandit' else 'token/bandit', 0.0
        elif path == '/terrain':
            self.mud = body['difficult_terrain']
        elif '/path?' in path:
            x = int(path.split('x=')[1].split('&')[0])
            cells = x - self.at[0]
            extra = 0 if self.free else len([c for c in range(self.at[0] + 1, x + 1) if c in mud])
            return {'path': [[c, 4] for c in range(self.at[0], x + 1)], 'cells': cells, 'movement_cells': cells + extra}
        elif path.endswith('/move'):
            x = body['x']
            if not body.get('override_speed'):
                cells = x - self.at[0] + (0 if self.free or self.free_move else len([c for c in range(self.at[0] + 1, x + 1) if c in mud]))
                if self.moved + 5 * cells > 30 and not self.lax:
                    assert 409 in accepted
                    return {'error': {'code': 'movement_exceeded', 'request_id': 'r'}}
                self.moved += 5 * cells
            self.at = (x, body['y'])
            return {}
        if method != 'GET':
            return {}
        state = {'version': 5, 'map': {'width': 20, 'height': 10, 'distance_per_cell': 5, 'unit': 'ft'},
                 'tokens': [{'id': 'token/a', 'x': self.at[0], 'y': self.at[1]}],
                 'combat': {'active_token_id': self.active, 'moved_ft': self.moved, 'order': [
                     {'token_id': 'token/bandit', 'walk_speed_ft': 30}, {'token_id': 'token/a', 'walk_speed_ft': 30}]}}
        if self.mud:
            cells = ''.join('1' if x in mud else '0' for _ in range(10) for x in range(20))
            state['difficult_terrain'] = {'cells': cells} | ({'zones': self.mud} if role == 'mj' or self.leak else {})
        return state


def test_dans_la_boue_le_deplacement_compte_double_et_un_pas_au_dela_du_restant_est_refuse():
    """Mesure des distances, lot 4 (MD-4, MD-6, MD-15, MD-16) : le MJ dessine la boue en partie ; à son tour, la
    magicienne la traverse : 3 cases à plat, 5 de déplacement ; il lui reste 1,5 m et un pas de plus est refusé ; la boue
    est retirée et le pion remis en place."""
    table = MudTable()
    d = vision_demo(table)
    assert rd.check_mud(d) == ('boue dessinée par le MJ en partie ; la magicienne la traverse : 3 cases à plat, 5 de '
                               'déplacement (la boue compte double) ; reste 1,5 m, un pas au-delà est refusé')
    assert [path for role, method, path, _ in table.calls if path == '/combat/next'] == ['/combat/next']
    moves = [(role, body) for role, method, path, body in table.calls if path.endswith('/move')]
    assert [role for role, body in moves if not body.get('override_speed')] == ['joueur1', 'joueur1']
    assert table.mud == [] and table.at == (7, 4)  # rien ne reste pour la suite de la démo
    for broken, message in ((dict(free=True), 'la boue ne compte pas double'), (dict(leak=True), 'contours'),
                            (dict(lax=True), 'au-delà du déplacement restant'), (dict(free_move=True), 'au lieu de')):
        with pytest.raises(rd.Failed, match=message):
            rd.check_mud(vision_demo(MudTable(**broken)))


class VisionTable:
    """Table d'une carte avec murs (passage « Murs et lumière ») : la vue de chaque joueur selon la porte et la lumière.
    `leak` : ce que la table enverrait à tort au joueur (`gwen`, porte `secret`e, clé `dc`)."""
    GWEN, BANDIT = 'token/gwen', 'token/bandit'

    def __init__(self, leak=None):
        self.leak, self.door, self.dark, self.calls = leak, 'closed', False, []

    def __call__(self, game, role, method, path, body=None, **kw):
        self.calls.append((role, method, path))
        if path == '/doors/use':
            self.door = 'open'
            return {}
        if path == '/ambiance' and body['ambiance'] == 'underground':
            self.dark = True
        if method != 'GET' or role == 'mj':
            return {'version': 3, 'combat': None}
        light = [0] * 200
        light[7 * 20 + 16] = 2  # le naufrageur sous la lanterne
        tokens = [{'id': self.BANDIT}] if self.dark else []
        if self.door == 'open' and (not self.dark or role == 'joueur2') or self.leak == 'gwen':
            tokens.append({'id': self.GWEN, 'source_ref': 'codex:npc/unknown'})  # vu, jamais nommé
        doors = [{'id': rd.DOOR, 'c': [0.5, 0.4, 0.5, 0.6], 'door': self.door}]
        if self.leak == 'secret':
            doors.append({'id': rd.SECRET_DOOR, 'c': [0.5, 0.8, 0.5, 0.9], 'door': 'closed'})
        vision = {'cells': '2' * 200, 'light': light, 'doors': doors} | ({'dc': 25} if self.leak == 'dc' else {})
        return {'version': 3, 'map': {'width': 20, 'height': 10}, 'tokens': tokens, 'vision': vision}


def vision_demo(table):
    d = demo()
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'tokens': {
        'joueur1': 'token/a', 'joueur2': 'token/b', rd.GWEN: VisionTable.GWEN, rd.BANDITS[0]: VisionTable.BANDIT}}
    d.table = table
    return d


def test_la_porte_fermee_cache_gwen_et_la_porte_secrete_puis_s_ouvre_d_un_clic():
    table = VisionTable()
    assert 'laisse voir Gwen' in rd.check_vision_door(vision_demo(table))
    assert ('joueur1', 'POST', '/doors/use') in table.calls  # la joueuse ouvre, pas le MJ
    for leak, message in (('gwen', 'Gwen, derrière le mur'), ('secret', 'secret du MJ'), ('dc', r"secret du MJ.*'dc'")):
        with pytest.raises(rd.Failed, match=message):
            rd.check_vision_door(vision_demo(VisionTable(leak)))


def test_sous_terre_la_lanterne_n_eclaire_qu_autour_d_elle_et_la_naine_voit_dans_le_noir():
    table = VisionTable()
    table.door = 'open'
    assert 'guerrière naine qui voit dans le noir' in rd.check_vision_lantern(vision_demo(table))
    leaking = VisionTable('gwen')
    leaking.door = 'open'
    with pytest.raises(rd.Failed, match='dans le noir pour la magicienne'):
        rd.check_vision_lantern(vision_demo(leaking))


class SightTable:
    """Carte du phare pour la mesure (Mesure des distances, lot 3) : porte refermée et l'autre côté oublié, la règle d'un
    joueur ne va pas au-delà du mur ; porte ouverte, le trajet passe par elle. `leak` : `ruler`, la table mesurerait
    jusqu'à Gwen cachée ; `empty`, elle ne refuserait que la case de Gwen (le refus la trahirait) ; `path`, le trajet
    traverserait le mur."""

    def __init__(self, leak=None):
        self.leak, self.door, self.calls = leak, 'closed', []

    def __call__(self, game, role, method, path, body=None, accepted=(200, 201), **kw):
        self.calls.append((role, method, path, body))
        if path == '/doors':
            self.door = body['door']
        if path == '/measures':
            end = body['points'][-1]
            hidden = role != 'mj' and self.door == 'closed' and end['x'] >= 10 and (
                self.leak != 'ruler' and (self.leak != 'empty' or (end['x'], end['y']) == (14, 4)))
            if hidden:
                assert 422 in accepted
                return {'error': {'code': 'measure_out_of_sight', 'request_id': 'r'}}
            return {'measure_id': body['measure_id'], 'distance': {'cells': 5, 'feet': 25, 'meters': 7.5}, 'approximate': False}
        if '/path?' in path:
            route = [[8, 1], [9, 2], [10, 3], [11, 3], [12, 3]] if self.leak == 'path' else \
                [[8, 1], [9, 2], [9, 3], [9, 4], [10, 4], [11, 3], [12, 3]]
            return {'path': route, 'cells': len(route) - 1, 'movement_cells': len(route) - 1}
        return {'version': 3, 'combat': None}


def test_la_regle_ne_va_pas_jusqu_a_gwen_cachee_et_le_trajet_passe_par_la_porte():
    """Mesure des distances, lot 3 (MD-5, MD-10) : la joueuse ne mesure ni jusqu'à Gwen cachée ni dans l'inexploré
    (même refus) ; le MJ mesure tout ; le trajet proposé contourne le mur par la porte."""
    table = SightTable()
    d = vision_demo(table)
    assert rd.check_vision_measure(d) == ("règle de la joueuse refusée jusqu'à Gwen cachée comme sur une case jamais vue, "
                                          "le MJ mesure Gwen à 7,5 m (5 cases) ; trajet proposé par la porte ouverte en "
                                          "6 cases au lieu de 4")
    reset = next(body for role, method, path, body in table.calls if path == '/vision/explored')
    assert reset['action'] == 'reset' and reset['area'] == {'x': 10, 'y': 0, 'w': 10, 'h': 10}
    assert [role for role, method, path, _ in table.calls if method == 'DELETE'] == ['mj']  # rien ne reste
    for leak, message in (('ruler', "jusqu'à ce qu'elle ne voit pas"), ('empty', "jusqu'à ce qu'elle ne voit pas"),
                          ('path', 'ne passe pas par la porte')):
        with pytest.raises(rd.Failed, match=message):
            rd.check_vision_measure(vision_demo(SightTable(leak)))


class HeightTable:
    """Table du passage « hauteur » : altitude des pions, règle, sphère, chute et vue par-dessus les murs bas.
    `leak` : ce que la table ferait à tort — `hidden` (le pion caché envoyé au joueur), `ruler` (la règle prend son
    altitude), `zone` (la sphère ignore la hauteur), `fall` (pas de chute), `wall` (la hauteur des murs ignorée)."""
    HERO, OTHER, GWEN, FLYER, HIDDEN = 'token/a', 'token/b', 'token/gwen', 'token/vol', 'token/cache'

    def __init__(self, leak=None):
        self.leak, self.walls, self.calls = leak, [], []
        self.tokens = {t: {'id': t, 'x': 0, 'y': 0, 'visibility': 'public'} for t in
                       (self.HERO, self.OTHER, self.GWEN, self.FLYER, self.HIDDEN)}
        self.tokens[self.FLYER]['rules'] = {'hit_points': {'current': 11, 'max': 11}}
        self.measures = {}

    def seen(self, token):
        """Ce que voit la magicienne : mur de 1 m (y < 6) ou de 6 m (y ≥ 6) entre x = 6 et le pion, sauf du haut."""
        if not self.walls or token['x'] < 6:
            return True
        height = 1 if token['y'] < 6 else 6
        return self.leak == 'wall' or (self.tokens[self.HERO].get('altitude_m') or 0) > height

    def altitude(self, role, x, y):
        found = [t for t in self.tokens.values() if (t['x'], t['y']) == (x, y)
                 and (role == 'mj' or t['visibility'] == 'public' or self.leak == 'ruler')]
        return found[0].get('altitude_m') or 0 if found else 0

    def __call__(self, game, role, method, path, body=None, accepted=(200, 201), **kw):
        self.calls.append((role, method, path, body))
        ident = 'token/' + path.split('/')[2] if path.startswith('/tokens/') else None
        if path == '/state' and method == 'GET':
            tokens = [dict(t) for t in self.tokens.values() if role == 'mj' or (
                (t['visibility'] == 'public' or self.leak == 'hidden') and self.seen(t))]
            return {'version': 3, 'combat': None, 'tokens': tokens}
        if path == '/walls':
            self.walls = body['walls']
        elif ident and path.endswith('/move'):
            self.tokens[ident].update(x=body['x'], y=body['y'])
        elif ident and method == 'PATCH':
            self.tokens[ident].update({k: v for k, v in body.items() if k in ('altitude_m', 'visibility')})
        elif path == '/measures':
            (x0, y0), (x1, y1) = ((p['x'], p['y']) for p in body['points'])
            heights = [self.altitude(role, x0, y0), self.altitude(role, x1, y1)]
            cells = max(abs(x1 - x0), abs(y1 - y0), round(abs(heights[1] - heights[0]) / 1.5))
            self.measures[body['measure_id']] = role
            return {'measure_id': body['measure_id'], 'approximate': False,
                    'distance': {'cells': cells, 'feet': cells * 5, 'meters': cells * 1.5}} | (
                {'altitudes_m': heights} if any(heights) else {})
        elif method == 'DELETE':
            assert self.measures.pop(path.rsplit('/', 1)[1]) == role
            return {}
        elif path == '/zones/check':
            reach = 4 if self.leak == 'zone' else 4 - (self.tokens[self.FLYER].get('altitude_m') or 0) / 1.5
            return {'status': 'checked', 'touched': [self.GWEN] + ([self.FLYER] if reach >= 0 else [])}
        elif path == '/resolve':
            flyer = self.tokens[self.FLYER]
            if self.leak == 'fall' or not flyer.get('altitude_m'):
                return {'outcome': 'effects', 'falls': []}
            flyer.pop('altitude_m')
            flyer['rules']['hit_points']['current'] = 2
            return {'outcome': 'effects', 'falls': [{'creature': self.FLYER, 'fall_meters': 9}]}
        return {'version': 3, 'combat': None}


def height_demo(table):
    d = demo()
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'tokens': {
        'joueur1': HeightTable.HERO, 'joueur2': HeightTable.OTHER, rd.GWEN: HeightTable.GWEN,
        rd.BANDITS[1]: HeightTable.FLYER, rd.BANDITS[0]: HeightTable.HIDDEN}}
    d.table = table
    return d


def test_le_naufrageur_vole_a_9_m_et_la_regle_compte_la_hauteur_sans_trahir_le_cache():
    """Hauteur et altitude, lot 4 (HA-1, HA-4, HA-11) : pastille chez chaque joueur, règle avec la hauteur, et vers un
    pion caché en hauteur, la distance d'une case vide ; rien ne reste (règles effacées, caché redevenu public)."""
    table = HeightTable()
    assert rd.check_height_flight(height_demo(table)) == (
        "naufrageur en vol à 9 m chez les deux joueurs ; règle de la magicienne jusqu'à lui : 9 m (6 cases), hauteur "
        "comprise ; vers le naufrageur caché à 6 m, la distance d'une case vide, son altitude jamais envoyée")
    assert not table.measures and table.tokens[HeightTable.HIDDEN] | {'x': 0, 'y': 0} == {
        'id': HeightTable.HIDDEN, 'x': 0, 'y': 0, 'visibility': 'public', 'altitude_m': 0}
    for leak, message in (('hidden', 'caché est envoyé'), ('ruler', 'le trahit')):
        with pytest.raises(rd.Failed, match=message):
            rd.check_height_flight(height_demo(HeightTable(leak)))


def test_la_sphere_au_sol_epargne_le_naufrageur_a_9_m_et_le_touche_a_3_m():
    table = HeightTable()
    assert rd.check_height_zone(height_demo(table)).startswith('sphère de 6 m posée au sol : naufrageur à 9 m épargné')
    assert table.tokens[HeightTable.FLYER]['altitude_m'] == 9  # prêt pour la chute
    with pytest.raises(rd.Failed, match='touche le naufrageur à 9 m'):
        rd.check_height_zone(height_demo(HeightTable('zone')))


def test_le_naufrageur_mis_a_terre_en_vol_tombe_par_le_moteur():
    table = HeightTable()
    assert rd.check_height_fall(height_demo(table)) == (
        'mis à terre à 9 m, le naufrageur tombe : chute résolue par le moteur, PV 11 → 2, au sol')
    [resolve] = [body for role, method, path, body in table.calls if path == '/resolve']
    assert resolve['action'] | {'source': None} == {'kind': 'apply_condition', 'target': HeightTable.FLYER,
                                                    'condition': 'condition/prone', 'source': None}
    with pytest.raises(rd.Failed, match='ne tombe pas'):
        rd.check_height_fall(height_demo(HeightTable('fall')))


def test_du_toit_la_magicienne_voit_par_dessus_la_palissade_pas_par_dessus_le_mur():
    table = HeightTable()
    table.tokens[HeightTable.GWEN].update(x=10, y=4)
    assert rd.check_height_roof(height_demo(table)).startswith('au sol, la palissade de 1 m cache Gwen')
    assert not table.walls and not table.tokens[HeightTable.HERO].get('altitude_m')  # rien ne reste
    walls = next(body['walls'] for role, method, path, body in table.calls if path == '/walls' and body['walls'])
    assert [(w['id'], w['height']) for w in walls] == [('palissade', 1), ('mur-du-hangar', 6)]
    leaking = HeightTable('wall')
    leaking.tokens[HeightTable.GWEN].update(x=10, y=4)
    with pytest.raises(rd.Failed, match='palissade de 1 m'):
        rd.check_height_roof(height_demo(leaking))


class FakeOnboardingHub:
    """Assistant « Préparer ta première partie » du hub (docs/onboarding.md) : choix, partie, lien, barre, lancement."""

    def __init__(self, leftover=None, launch_early=False, running=()):
        self.calls, self.seated, self.joined, self.launch_early = [], {}, set(), launch_early
        self.present = True
        self.running = list(running)  # parties à MJ humain déjà menées par l'hôte, table en marche (ART-10)
        self.view = {'status': 'done', 'session_id': None, 'game': None}
        if leftover is not None:  # assistant resté ouvert sur une partie, deux joueurs déjà assis
            self.view = {'status': 'active', 'session_id': 'session/s-old', 'game': {**self.lobby('s-old'), **leftover}}
            self.joined, self.seated = {'joueur1', 'joueur2'}, {'joueur1': 'c/1', 'joueur2': 'c/2'}

    def lobby(self, session):
        return {'session_id': 'session/' + session, 'campaign_id': 'campaign/' + session, 'state': 'open',
                'name': 'Le Phare des Brumes', 'gm_type': 'human', 'universe_ref': 'codex:universe/cote-des-brumes-ia',
                'scenario': {'id': 'codex:scenario/phare-des-brumes', 'name': 'Le Phare des Brumes'},
                'join_url': 'https://hub/join/jeton-' + session}

    def shown(self):
        view = dict(self.view)
        if view['game']:
            players = [{'username': role, 'character_ref': self.seated.get(role)} for role in sorted(self.joined)]
            view['game'] = {**view['game'], 'progress': self.progress(), 'players': players}
        return 200, view

    def member(self, role):
        hub = self

        class Member:
            forgotten, name = 0, role

            def forget(self):
                self.forgotten += 1

            def api(self, method, service, path, body=None, headers=None):
                return hub.api(role, method, path, body)
        return Member()

    def progress(self):
        accounts, characters = len(self.joined), len(self.seated)
        ready = accounts == 4 and characters == 4
        return {'accounts': {'done': accounts, 'expected': 4}, 'characters': {'done': characters, 'expected': 4},
                'present': characters, 'provider': {'required': False, 'accepted': True}, 'all_ready': ready,
                'can_launch': characters > 0}

    def api(self, role, method, path, body):
        self.calls.append((role, method, path, body))
        if path == '/api/v1/onboarding' and method == 'POST':
            if self.view['status'] == 'done':
                self.view = {'status': 'active', 'session_id': None, 'game': None}
            self.view['status'] = 'active'
            return self.shown()
        if path == '/api/v1/onboarding' and method == 'GET':
            return self.shown()
        if path == '/api/v1/onboarding' and method == 'PUT':
            if self.view['session_id'] and set(body) - {'step'}:
                return 409, {'error': {'code': 'conflict', 'message': 'conflict', 'details': [{'code': 'game_created'}]}}
            if body.get('step') == 'invites' and not self.view['session_id']:
                return 409, {'error': {'code': 'conflict', 'message': 'conflict', 'details': [{'code': 'game_missing'}]}}
            self.view.update(body)
            return self.shown()
        if path == '/api/v1/onboarding/game':
            assert self.view.get('universe_ref') and self.view.get('gm_type') == 'human'
            self.view.update(session_id='session/s-new', game=self.lobby('s-new'), step='invites')
            self.joined, self.seated = set(), {}
            return self.shown()
        if path == '/api/v1/onboarding/launch':
            if self.view['game']['state'] != 'open':
                return 409, {'error': {'code': 'conflict', 'message': 'x'}}
            if not self.progress()['all_ready'] and not (body or {}).get('anyway') and not self.launch_early:
                return 409, {'error': {'code': 'conflict', 'message': 'conflict', 'details': [{'code': 'not_ready'}]}}
            if not self.present:
                return 409, {'error': {'code': 'conflict', 'message': 'conflict', 'details': [{'code': 'no_ready_player'}]}}
            if self.running:  # Games.single_active : une seule partie active par MJ humain
                return 409, {'error': {'code': 'conflict', 'message': 'conflict', 'details': [
                    {'code': 'gm_game_active', 'session_id': self.running[0], 'name': 'Le Phare des Brumes'}]}}
            self.running.append(self.view['session_id'])
            self.view['status'], self.view['game'] = 'done', {**self.view['game'], 'state': 'running'}
            return self.shown()
        if method == 'POST' and path.startswith('/api/v1/games/') and path.endswith('/pause'):
            assert role == 'hote'
            self.running.remove('session/' + path.split('/')[4])
            self.present = False  # présence expirée pendant les mises en pause
            return 200, {'paused': True}
        if path == '/api/v1/join':
            assert body['token'] == 'jeton-' + self.view['session_id'].split('/')[1]
            self.joined.add(role)
            return 200, {}
        if method == 'PUT' and path.endswith('/presence'):
            assert role == 'hote' or body == {'character_ref': self.seated[role]}
            self.present = True
            return 200, {}
        if method == 'PUT' and path.endswith('/seat'):
            if role in self.seated:  # Campaigns.assign : le personnage d'un participant actif ne change plus
                return 409, {'error': {'code': 'conflict', 'message': 'conflict', 'details': [{'code': 'character_locked'}]}}
            self.seated[role] = 'characters:character/' + role
            return 200, {'character_ref': self.seated[role]}
        raise AssertionError((method, path))


def new_host_demo(hub, clock=None):
    roles = ('hote', 'joueur1', 'joueur2', 'joueur3', 'joueur4')
    times = iter(clock or [0.0, 30.0])
    return rd.Demo({role: hub.member(role) for role in roles}, DEMO, 7, slugs={'ia': 'cote-des-brumes-ia'},
                   prepare=lambda: None, sleep=lambda s: None, clock=lambda: next(times))


def test_un_nouvel_hote_lance_sa_partie_avec_l_assistant_et_quatre_joueurs_invites_par_le_lien():
    """Lot 7 : du compte au lancement avec 4 joueurs, barre de progression et bouton qui ne s'allume qu'une fois prêts."""
    hub = FakeOnboardingHub()
    d = new_host_demo(hub)
    observed = rd.check_new_host(d)
    assert 'partie lancée en 30 s' in observed and '3 personnages sur 4' in observed
    host = [(m, p, b) for r, m, p, b in hub.calls if r == 'hote' and m != 'GET']
    assert host[0] == ('POST', '/api/v1/onboarding', None)
    assert ('PUT', '/api/v1/onboarding', {'step': 'gm', 'universe_source': 'existing', 'expected_players': 4,
            'universe_ref': 'codex:universe/cote-des-brumes-ia', 'edition_id': rd.preprod.EDITION,
            'scenario': {'id': 'codex:scenario/phare-des-brumes', 'name': 'Le Phare des Brumes'}}) in host
    assert ('PUT', '/api/v1/onboarding', {'gm_type': 'human'}) in host
    # « Lancer la partie » refusé à 3 personnages sur 4, puis lancé sans « quand même » une fois tout prêt.
    launches = [b for m, p, b in host if p == '/api/v1/onboarding/launch']
    assert launches == [{}, {}]
    assert set(hub.seated) == {'joueur1', 'joueur2', 'joueur3', 'joueur4'}
    assert d.games['parcours']['session'] == 's-new' and d.games['parcours']['players'][0] == 'joueur1'
    assert [e for e in d.log if e['what'] == 'partie'] == [{'step': None, 'what': 'partie', 'game': 'parcours',
                                                             'players': 4}]


def test_le_parcours_de_l_hote_echoue_au_dela_de_15_minutes_ou_si_le_bouton_s_allume_trop_tot():
    with pytest.raises(rd.Failed, match='16 min.*limite du CDC : 15 min'):
        rd.check_new_host(new_host_demo(FakeOnboardingHub(), clock=[0.0, 960.0]))
    with pytest.raises(rd.Failed, match='3 personnages sur 4'):
        rd.check_new_host(new_host_demo(FakeOnboardingHub(launch_early=True)))


def test_une_partie_laissee_par_une_execution_interrompue_est_close_puis_le_parcours_rejoue_en_entier():
    """Revue : reprendre la partie sauterait la barre à 3 sur 4, et une régression ne serait rouge qu'une fois."""
    hub = FakeOnboardingHub(leftover={})
    observed = rd.check_new_host(new_host_demo(hub))
    assert 'close avant' in observed and '3 personnages sur 4' in observed and hub.view['status'] == 'done'
    launches = [(r, b) for r, m, p, b in hub.calls if p == '/api/v1/onboarding/launch']
    # Le reste, puis 3 sur 4, puis prête : refusée tant que le reste, lancé pour le clore, est actif ; rejouée après pause.
    assert launches == [('hote', {'anyway': True}), ('hote', {}), ('hote', {}), ('hote', {})]
    assert [p for r, m, p, b in hub.calls if p.endswith('/pause')] == ['/api/v1/games/s-old/pause']
    assert [p for r, m, p, b in hub.calls if p == '/api/v1/onboarding/game'] == ['/api/v1/onboarding/game']


@pytest.mark.parametrize('leftover', [None, {}])
def test_le_nouvel_hote_met_en_pause_la_partie_encore_active_d_une_demo_precedente(leftover):
    """YVE-377 : l'hôte menait encore la partie d'une démo passée ; le hub refusait le lancement (409 gm_game_active)."""
    hub = FakeOnboardingHub(leftover=leftover, running=['session/s-passee'])
    assert 'partie lancée' in rd.check_new_host(new_host_demo(hub))
    paused = [p for r, m, p, b in hub.calls if p.endswith('/pause')]
    assert paused == ['/api/v1/games/s-passee/pause'] + (['/api/v1/games/s-old/pause'] if leftover is not None else [])
    assert hub.running == ['session/s-new']


@pytest.mark.parametrize('foreign', [{'gm_type': 'ai'}, {'state': 'closed'}, {'universe_ref': 'codex:universe/autre'},
                                     {'scenario': {'id': 'codex:scenario/autre', 'name': 'Autre'}}])
def test_une_partie_de_l_assistant_qui_n_est_pas_celle_de_la_recette_n_est_jamais_touchee(foreign):
    hub = FakeOnboardingHub(leftover=foreign)
    with pytest.raises(rd.Failed, match="pas celle de la recette"):
        rd.check_new_host(new_host_demo(hub))
    assert not [c for c in hub.calls if c[1] != 'GET' and c[2] not in ('/api/v1/onboarding',)]


class TurnTable:
    """Table d'une partie au MJ IA dont le tour finit en `failed` : un joueur ne voit de l'erreur que « Agent turn
    failed », le MJ voit la trame d'erreur de gm-agents (rpg-table, state.project_event)."""

    def __init__(self, frame=True):
        self.frame = frame

    def __call__(self, game, role, method, path, body=None, **kw):
        if method == 'POST':
            return {'action_id': 'action/a1'}
        if path.startswith('/actions/'):
            return {'status': 'failed', 'error_code': 'conflict'}
        error = ({'error': {'code': 'conflict', 'message': 'Authoritative context changed',
                            'details': [{'code': 'context_changed'}]}, 'request_id': 'req-42'}
                 if role == 'hote' else {'code': 'service_unavailable', 'message': 'Agent turn failed'})
        return {'items': [{'seq': 9, 'type': 'agent.error', 'payload': {'data': error}}] if self.frame else []}


@pytest.mark.parametrize('frame, gm, expected', [
    # YVE-487 : la raison de gm-agents (details[0].code) nomme le service en cause, journaux de gm-agents perdus
    (True, 'hote', 'failed (conflict : Authoritative context changed ; requête req-42) ; raison context_changed'),
    (True, 'joueur1', 'failed (conflict)'),  # trame masquée (démo : son MJ n'est qu'un joueur) : code de la table
    (False, 'hote', 'failed (conflict)'),
])
def test_un_tour_du_mj_ia_en_echec_dit_pourquoi(frame, gm, expected):
    """YVE-294 : « tour du MJ IA failed » sans plus, et les journaux de gm-agents perdus avec son conteneur recréé."""
    d = demo()
    d.games['ia'] = {'session': 's-ia', 'gm': gm, 'players': ['joueur1'], 'characters': {'joueur1': 'c/1'}}
    d.present = lambda game: None
    d.team['joueur1'] = type('M', (), {'api': lambda self, *a: (202, {'action_id': 'action/a1'})})()
    d.table = TurnTable(frame)
    status, texts = rd.ai_action(d, 'joueur1', 'Je demande à Yann.')
    assert (status, texts) == (expected, [])
    with pytest.raises(rd.Failed, match=r'tour du MJ IA failed \(conflict'):
        rd.check_narration(d)


@pytest.mark.parametrize('data, expected', [
    ('Agent turn failed', ' (conflict)'),
    (['x'], ' (conflict)'),
    ({'error': {'code': 'service_unavailable', 'message': 'm', 'details': 5}}, ' (service_unavailable : m)'),
    ({'error': {'code': 'service_unavailable', 'message': 'm', 'details': ['x']}}, ' (service_unavailable : m)'),
    ({'error': 'boom'}, ' (conflict)'),
])
def test_une_trame_d_erreur_mal_formee_ne_remplace_pas_le_statut_du_tour(data, expected):
    """YVE-487 : la raison est un diagnostic au mieux, jamais une exception à la place du statut du tour."""
    d = demo()
    d.games['ia'] = {'gm': 'hote'}
    d.events = lambda game, role, after=0: [{'type': 'agent.error', 'payload': {'data': data}}]
    assert rd.turn_error(d, 'ia', {'error_code': 'conflict'}, 0) == expected


def test_une_erreur_d_un_service_donne_son_identifiant_de_requete_pour_ses_journaux():
    """YVE-289 : « HTTP 409 (conflict : conflict) » sans plus ; l'identifiant retrouve la requête dans les journaux."""
    value = {'error': {'code': 'conflict', 'message': 'conflict'}, 'request_id': '3dc648c3-babf-4496-a058-0dc6d5b5fa2a'}
    assert rd.reason(value) == ' (conflict : conflict ; requête 3dc648c3-babf-4496-a058-0dc6d5b5fa2a)'
    assert rd.reason({'error': {'code': 'not_found', 'message': 'x'}}) == ' (not_found : x)'


# ------------------------------------------------------------------------------------------------ script tolérant
@pytest.fixture
def fake_checks(monkeypatch):
    """Mises en place et vérifications factices : la partie au MJ humain ne démarre pas, un PNJ lève une exception."""
    calls = []

    def setup_ok(d):
        d.games['ia'] = {'players': ['joueur1'], 'session': 's-ia'}

    def setup_ko(d):
        raise rd.Failed('import du portrait de Corentin : HTTP 422')

    def ok(d):
        calls.append(d.step)
        return 'vu'

    def boom(d):
        raise KeyError('npc')
    checks = {s['id']: ('ia', 'ia', ok) for s in STEPS}
    checks.update({'taverne-pnj-voix': ('mj', 'mj', ok), 'taverne-indice': ('mj', 'mj', ok), 'fin-memoire': ('ia', 'ia', boom)})
    del checks['butin-objet']
    monkeypatch.setattr(rd, 'CHECKS', checks)
    monkeypatch.setattr(rd, 'SETUPS', {'ia': setup_ok, 'mj': setup_ko})
    return calls


def test_une_etape_echouee_n_arrete_pas_la_demo(fake_checks):
    shots = []
    d = demo(broken='porte-jet-cache', capture=lambda step, role, session: shots.append((step, role, session)) or True)
    results = {r['id']: r for r in d.run_steps(STEPS, {p['id']: p['enabled'] for p in DEMO['passages']})}
    # Mise en place en échec : ses étapes échouent avec la cause ; les autres étapes sont jouées quand même.
    assert results['taverne-pnj-voix']['status'] == 'échouée'
    assert results['taverne-indice']['observed'] == 'mise en place « mj » : import du portrait de Corentin : HTTP 422'
    assert results['arrivee-narration']['status'] == 'réussie' and 'fin-recapitulatif' in fake_checks
    # Réponse inattendue : notée comme un échec, la démo continue ; étape sans vérification : à cocher à la main.
    assert results['fin-memoire']['status'] == 'échouée' and results['fin-memoire']['observed'].startswith('KeyError')
    assert results['butin-objet']['status'] == 'manuel'
    # L'étape cassée volontairement (--casser) échoue, avec sa capture.
    assert results['porte-jet-cache']['status'] == 'échouée' and 'volontairement cassée' in results['porte-jet-cache']['observed']
    assert ('porte-jet-cache', 'joueur1', 's-ia') in shots and results['porte-jet-cache']['capture'] is True
    assert not results['taverne-indice'].get('capture')  # partie jamais lancée : rien à capturer


def test_un_passage_desactive_n_a_aucune_etape_jouee(fake_checks):
    enabled = {p['id']: p['enabled'] for p in DEMO['passages']} | {'combat': False}
    results = demo().run_steps(STEPS, enabled)
    assert not [r for r in results if r['passage'] == 'combat']


# ------------------------------------------------------------------------------------------------ rapport (PRS-17)
def test_le_rapport_met_les_echecs_en_tete_avec_leur_capture_et_sans_secret(fake_checks, tmp_path):
    d = demo(broken='porte-jet-cache', capture=lambda *a: True)
    d.run_steps(STEPS, {p['id']: p['enabled'] for p in DEMO['passages']})
    d.results[0]['observed'] = 'Corentin : Il paie pour que le phare reste éteint ; https://hub.preprod.x/join/T0K'
    r = rd.result(label='recette-demo-20261204T150000Z', mode='preprod', seed=7, broken='porte-jet-cache', started=NOW,
                  seconds=600, demo=d, commits={'rpg-table': 'abc1234'})
    text = rd.render(r)
    head = text.split('## Étapes échouées')[0]
    assert '**Démo de recette : ÉCHEC**' in head and 'échouées' in head
    failed = text.split('## Étapes échouées')[1].split('Exécution')[0]
    assert '**porte-jet-cache**' in failed and '`captures/porte-jet-cache.png`' in failed
    assert 'graine 7' in text and r['fingerprint'] in text and 'coût 0.00 $' in text and 'rpg-table@abc1234' in text
    assert 'Il paie' not in text and '/join/' not in text
    folder = rd.save(tmp_path, r, {'porte-jet-cache': b'\x89PNG'})
    assert (folder / 'captures/porte-jet-cache.png').read_bytes() == b'\x89PNG'
    assert 'Il paie' not in (folder / 'resultat.json').read_text() and (folder / 'rapport.md').stat().st_mode & 0o077 == 0
    assert rd.read_capture(tmp_path, r['label'], 'porte-jet-cache') == b'\x89PNG'


def test_une_capture_ne_se_lit_que_par_son_nom_et_jamais_a_travers_un_lien(tmp_path):
    folder = tmp_path / 'recette-demo-20261204T150000Z' / 'captures'
    folder.mkdir(parents=True)
    (tmp_path / 'secret.png').write_bytes(b'secret')
    os.symlink(tmp_path / 'secret.png', folder / 'combat-zone.png')
    for label, step in (('recette-demo-20261204T150000Z', 'combat-zone'), ('../x', 'combat-zone'),
                        ('recette-demo-20261204T150000Z', '../../secret')):
        with pytest.raises((ValueError, OSError)):
            rd.read_capture(tmp_path, label, step)


def test_tout_reussi_le_rapport_le_dit_en_tete(monkeypatch):
    monkeypatch.setattr(rd, 'CHECKS', {s['id']: ('ia', 'ia', lambda d: 'vu') for s in STEPS})
    monkeypatch.setattr(rd, 'SETUPS', {'ia': lambda d: None})
    d = demo()
    d.run_steps(STEPS, {p['id']: True for p in DEMO['passages']})
    r = rd.result(label='l', mode='local', seed=1, broken=None, started=NOW, seconds=60, demo=d, commits={})
    assert rd.render(r).splitlines()[2].startswith(f'**Démo de recette : RÉUSSIE** — {len(STEPS)} étapes réussies, 0 échouées')


# ------------------------------------------------------------------------------------------------ mode manuel (PRS-16)
def test_la_liste_de_julien_reprend_les_etapes_des_passages_actives_avec_un_commentaire():
    sheet = rd.manual_sheet(DEMO | {'passages': [p | {'enabled': p['id'] != 'combat'} for p in DEMO['passages']]})
    assert '| Fait | Passage | Étape | Attendu | Commentaire |' in sheet
    assert '| [ ] | Porte | porte-jet-cache |' in sheet and 'combat-attaque' not in sheet
    assert sheet.count('| [ ] |') == len([s for s in STEPS if s['passage'] != 'combat'])


# ------------------------------------------------------------------------------------------------ capture (préprod)
def test_la_capture_tourne_dans_un_conteneur_epingle_sur_le_reseau_de_la_preprod():
    seen, folder = [], {}

    def runner(argv, input=None, capture_output=None, timeout=None):
        seen.append((argv, input))
        return type('Done', (), {'returncode': 0, 'stdout': b'\x89PNGimage'})()
    capture = rd.docker_capture('rpgplat-preprod', 'preprod.jdr.example', 'proxy-rpg-preprod',
                                {'joueur1': ('preprod-joueur1', 'mot-de-passe-de-test')}, folder, runner)
    assert capture('combat-zone', 'joueur1', 's1') is True and folder == {'combat-zone': b'\x89PNGimage'}
    argv, stdin = seen[0]
    assert argv[argv.index(rd.CAPTURE_IMAGE) + 1:] == ['python3', '/capture.py']
    assert argv[argv.index('--pull') + 1] == 'never'  # l'image construite sur la préprod, jamais un homonyme tiré
    assert argv[argv.index('--network') + 1] == 'proxy-rpg-preprod' and argv[argv.index('--name') + 1].startswith('rpgplat-preprod-')
    assert {'--read-only', '--rm'} <= set(argv) and 'ALL' == argv[argv.index('--cap-drop') + 1]
    assert 'mot-de-passe-de-test' not in ' '.join(argv)  # jamais en argument (visible dans ps) : sur l'entrée standard
    job = json.loads(stdin)
    assert job['password'] == 'mot-de-passe-de-test' and job['table'] == 'https://table.preprod.jdr.example'
    assert job['session'] == 's1' and job['map_to'] == 'traefik'
    failing = rd.docker_capture('p', 'd', 'n', {'joueur1': ('u', 'mot-de-passe')}, folder, lambda *a, **k: type(
        'Done', (), {'returncode': 1, 'stdout': b'', 'stderr': b'Traceback\nError: Page.goto: net::ERR_CONNECTION_REFUSED '
                                                               b'at https://hub.d/healthz (mot-de-passe)\n'})())
    # Une capture manquée ne fait jamais échouer la démo, mais dit pourquoi (YVE-290), sans mot de passe.
    assert failing('x', 'joueur1', 's') == ('Error: Page.goto: net::ERR_CONNECTION_REFUSED at https://hub.d/healthz '
                                            '([mot de passe retiré])')

    edge = rd.docker_capture('p', 'd', 'n', {'joueur1': ('u', 'mot-de-passe')}, folder, lambda *a, **k: type(
        'Done', (), {'returncode': 1, 'stdout': b'', 'stderr': b'x' * 295 + b'mot-de-passe'})())('x', 'joueur1', 's')
    assert 'mot-de' not in edge and len(edge) == 300  # coupé après le retrait du mot de passe, jamais avant

    def late(*a, **k):
        raise rd.subprocess.TimeoutExpired(a[0], 180)
    assert 'délai de 180 s' in rd.docker_capture('p', 'd', 'n', {'joueur1': ('u', 'p')}, folder, late)('x', 'joueur1', 's')


def test_l_image_de_capture_ajoute_le_paquet_playwright_des_navigateurs_de_l_image_epinglee():
    # L'image Playwright officielle n'a que les navigateurs : sans le paquet Python, « No module named 'playwright' »
    # (YVE-294). Le paquet est installé par-dessus, à la version de ses navigateurs.
    lines = rd.CAPTURE_DOCKERFILE.read_text().splitlines()
    base = next(line.split()[1] for line in lines if line.startswith('FROM '))
    version = re.search(r':v(\d+\.\d+\.\d+)-noble@sha256:[0-9a-f]{64}$', base).group(1)
    assert f'playwright=={version}' in next(line for line in lines if line.startswith('RUN ')).split()


def test_la_demo_en_preprod_construit_l_image_de_capture_avant_de_jouer(monkeypatch, tmp_path):
    seen = []

    def runner(argv, env=None):
        seen.append(argv)
        return ''

    class Started(Exception):
        pass

    def stop(*a, **k):
        raise Started
    accounts = {name: {'password': 'p'} for name in rd.PREPROD_USERS.values()}
    monkeypatch.setattr(rd.preprod, 'load_secrets', lambda root: {'accounts': accounts})
    monkeypatch.setattr(rd.preprod, 'Member', lambda *a: None)
    monkeypatch.setattr(rd.preprod, 'demo_package', lambda mj: {})
    monkeypatch.setattr(rd.claude, 'claude_gm_agents', stop)
    with pytest.raises(Started):
        rd.run_preprod(tmp_path, 'rpgplat-preprod', 'preprod.jdr.example', 1, None, {}, runner)
    assert seen[0] == ['docker', 'build', '-q', '-t', rd.CAPTURE_IMAGE, '-f', str(rd.CAPTURE_DOCKERFILE),
                       str(rd.CAPTURE_DOCKERFILE.parent)]


def test_une_image_de_capture_non_construite_donne_sa_raison_a_chaque_capture(monkeypatch, tmp_path):
    played = {}

    def runner(argv, env=None):
        raise RuntimeError('docker build … : code 1 : ERROR: Could not find a version that satisfies playwright')

    class Started(Exception):
        pass

    def play(*a, capture=None, **k):
        played['capture'] = capture
        raise Started
    accounts = {name: {'password': 'p'} for name in rd.PREPROD_USERS.values()}
    monkeypatch.setattr(rd.preprod, 'load_secrets', lambda root: {'accounts': accounts})
    monkeypatch.setattr(rd.preprod, 'Member', lambda *a: None)
    monkeypatch.setattr(rd.preprod, 'demo_package', lambda mj: {})
    monkeypatch.setattr(rd.claude, 'claude_gm_agents', lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(rd, 'play', play)
    with pytest.raises(Started):
        rd.run_preprod(tmp_path, 'rpgplat-preprod', 'preprod.jdr.example', 1, None, {}, runner)
    assert played['capture']('arrivee-narration', 'joueur1', 's') == (
        'image de capture non construite : docker build … : code 1 : ERROR: Could not find a version that satisfies '
        'playwright')


class SharedJarHub:
    """Comme `preprod.Http` devant le hub : un pot de cookies par compte, chaque connexion y remplace la session ; le
    jeton exige le CSRF de la session du pot (sinon 403 csrf_invalid)."""

    def __init__(self):
        self.jars, self.logins = {}, 0

    def __call__(self, user, method, url, headers, body):
        if url.endswith('/api/v1/auth/login'):
            self.logins += 1
            self.jars[user] = f'session-{self.logins}'
            return 200, {'csrf_token': 'csrf-' + self.jars[user], 'user': {'id': 'user/' + user}}, None
        if url.endswith('/api/v1/auth/token'):
            if headers.get('X-CSRF-Token') != 'csrf-' + self.jars.get(user, ''):
                return 403, {'error': {'code': 'csrf_invalid'}}, None
            return 200, {'access_token': f'{user}:{body["audience"]}'}, None
        return 200, {'passages': []}, None


def test_le_compte_qui_joue_deux_roles_n_ouvre_qu_une_session(monkeypatch, tmp_path):
    """YVE-298 : en préprod, preprod-mj joue `mj` et `joueur4` ; une seconde connexion rendait caduc le CSRF de la
    première (jeton rpg-codex refusé, HTTP 403)."""
    hub = SharedJarHub()

    class Started(Exception):
        pass

    def play(team, *a, **k):
        assert team['joueur4'].token('rpg-table') == 'preprod-mj:rpg-table'
        raise Started
    accounts = {name: {'password': 'p'} for name in rd.PREPROD_USERS.values()}
    monkeypatch.setattr(rd.preprod, 'load_secrets', lambda root: {'accounts': accounts})
    monkeypatch.setattr(rd.preprod, 'Http', lambda: hub)
    monkeypatch.setattr(rd.claude, 'claude_gm_agents', lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(rd, 'play', play)
    with pytest.raises(Started):
        rd.run_preprod(tmp_path, 'rpgplat-preprod', 'preprod.jdr.example', 1, None, {}, lambda argv, env=None: '')
    assert hub.logins == len(set(rd.PREPROD_USERS.values()))


def test_une_capture_manquee_dit_pourquoi_dans_le_rapport(fake_checks):
    d = demo(broken='porte-jet-cache', capture=lambda *a: 'docker: Error response from daemon: network n not found')
    d.run_steps(STEPS, {p['id']: p['enabled'] for p in DEMO['passages']})
    step = next(r for r in d.results if r['id'] == 'porte-jet-cache')
    assert step['capture'] is False
    r = rd.result(label='l', mode='preprod', seed=1, broken='porte-jet-cache', started=NOW, seconds=60, demo=d, commits={})
    assert ('capture : non disponible (docker: Error response from daemon: network n not found)'
            in rd.render(r).split('## Étapes échouées')[1])


def test_une_etape_sans_partie_echoue_sans_capture_et_la_demo_continue(fake_checks, monkeypatch):
    """YVE-516 : l'état d'une étape sans partie (musique, partage) n'a pas de joueur dont capturer l'écran ; la capture
    plantait toute la démo (KeyError 'players') au lieu de noter l'étape échouée."""
    def music(d):
        d.games['musique'] = {}
        raise rd.Failed('aucune version gardée')
    monkeypatch.setitem(rd.CHECKS, 'porte-jet-cache', ('ia', 'musique', music))
    shots = []
    d = demo(capture=lambda step, role, session: shots.append(step) or True)
    results = {r['id']: r for r in d.run_steps(STEPS, {p['id']: p['enabled'] for p in DEMO['passages']})}
    assert results['porte-jet-cache']['status'] == 'échouée' and 'capture' not in results['porte-jet-cache']
    assert 'porte-jet-cache' not in shots and results['fin-memoire']['status'] == 'échouée'  # la suite est jouée


# ------------------------------------------------------------------------------------------------ lancement
def preprod_root(tmp_path):
    (tmp_path / '.env').write_text('PLATFORM_DOMAIN=preprod.jdr.example\nRPG_IMAGE_TAG=preprod\n')
    (tmp_path / '.local').mkdir()
    accounts = {name: {'password': 'x', 'created': True} for name in rd.PREPROD_USERS.values()}
    (tmp_path / '.local/preprod-comptes.json').write_text(json.dumps({'accounts': accounts}))
    return tmp_path


def test_lancement_refuse_une_etape_inconnue_ou_hors_preprod(tmp_path, capsys):
    root = preprod_root(tmp_path)
    assert rd.main(['preprod', '-p', 'rpgplat-preprod', '--casser', 'etape-inconnue'], root=root, environ={}) == 2
    assert 'étape inconnue' in capsys.readouterr().err
    assert rd.main(['preprod', '-p', 'rpgplat'], root=root, environ={}) == 2
    assert "ne vise qu'une préprod" in capsys.readouterr().err


def test_preprod_gm_agents_au_faux_fournisseur_le_temps_de_la_demo_puis_remis(tmp_path, monkeypatch, capsys):
    calls = []

    def runner(argv, env=None):
        calls.append(argv)
        return ''
    monkeypatch.setattr(rd.preprod, 'Member', lambda platform, name, password: name)
    monkeypatch.setattr(rd.preprod, 'demo_package', lambda member: DEMO)

    def play(team, demo, seed, **kw):
        assert any('deploy/preprod/recette-demo.yaml' in argv for argv in calls)  # pendant la démo : surcharge
        d = rd.Demo(team, demo, seed, slugs=kw['slugs'], prepare=kw['prepare'])
        d.step = 'porte-jet-cache'
        d.results.append({'id': 'porte-jet-cache', 'passage': 'porte', 'service': 'table', 'expected': 'e',
                          'status': 'échouée', 'observed': 'volontairement cassée', 'capture': True})
        kw['capture'].__self__ if hasattr(kw['capture'], '__self__') else None
        assert kw['slugs'] == {'ia': 'cote-des-brumes-ia', 'mj': 'cote-des-brumes'} and kw['broken'] == 'porte-jet-cache'
        kw['prepare'](['universe/cote-des-brumes-ia:scene/le-quai'])
        return d
    monkeypatch.setattr(rd, 'play', play)
    root = preprod_root(tmp_path)
    code = rd.main(['preprod', '-p', 'rpgplat-preprod', '--graine', '3', '--casser', 'porte-jet-cache'], root=root,
                   environ={}, runner=runner, now=NOW)
    assert code == 1  # une étape échouée : code 1, rapport rangé
    ups = [argv for argv in calls if 'up' in argv]
    assert len(ups) == 2 and 'deploy/preprod/recette-demo.yaml' in ups[0] and 'deploy/preprod/recette-demo.yaml' not in ups[1]
    assert ['docker', 'exec', 'rpgplat-preprod-rpg-gm-agents-1', 'sh', '-c', 'rpg-gm-agents prepare "$@" || [ $? -eq 1 ]',
            'prepare', '--limit', '50', '--scene', 'universe/cote-des-brumes-ia:scene/le-quai'] in calls
    report = (root / '.local/recettes-demo/recette-demo-20261204T150000Z/rapport.md').read_text()
    assert report.startswith('# Démo de recette') and 'graine 3' in report and 'porte-jet-cache' in report
    assert report in capsys.readouterr().out


def test_la_mise_en_place_ia_ne_prepare_que_la_scene_attendue_et_le_stock_de_l_univers():
    """YVE-282 : en préprod, la file du codex (tous les univers, du plus ancien au plus récent) faisait attendre la scène
    du quai plus de 240 s derrière les autres. La démo prépare la scène qu'elle attend, quelle que soit la file."""
    asked = []

    class Hote:
        def api(self, method, service, path, body=None):
            return 200, {}

    def stop(*args, **kw):
        raise rd.Failed('arrêt du test après la préparation')
    d = rd.Demo({'hote': Hote()}, DEMO, 7, slugs={'ia': 'cote-ia'}, prepare=lambda owners: asked.append(owners),
                sleep=lambda s: None)
    d.call = lambda *a, **kw: {'scenes': [{'owner_id': 'scene/le-quai', 'state': 'ready', 'pending': False}]}
    d.create_game = stop
    with pytest.raises(rd.Failed, match='arrêt du test'):
        rd.setup_ai(d)
    assert asked == [['universe/cote-ia:scene/le-quai', 'universe/cote-ia:universe/cote-ia']]


def test_la_mise_en_place_ia_revele_yann_aux_joueurs_de_la_campagne():
    """Carnet du joueur (YVE-402) : sans révélation, la projection joueur du codex ne donne aucune fiche à gm-agents, et
    aucune entrée automatique n'est écrite. Le faux fournisseur n'appelle pas l'outil `reveal` du MJ IA : la démo le fait."""
    calls = []

    class Hote:
        def api(self, method, service, path, body=None):
            return 200, {}

    def call(role, method, service, path, body=None, **kw):
        calls.append((role, method, service, path, body))
        return {'scenes': [{'owner_id': 'scene/le-quai', 'state': 'ready', 'pending': False}]}

    def create_game(game, owner, gm_type, players):
        d.games[game] = {'campaign': 'campaign/c-ia', 'session': 's', 'gm': owner}
        return {'table': {'ai_gm': 'connected'}}
    d = rd.Demo({'hote': Hote()}, DEMO, 7, slugs={'ia': 'cote-ia'}, prepare=lambda owners: None, sleep=lambda s: None)
    d.call, d.create_game = call, create_game
    d.table = lambda *a, **kw: {'scenes': [{'id': 'scene/le-quai', 'state': 'ready'}]}
    rd.setup_ai(d)
    assert ('hote', 'POST', 'codex', '/api/v1/universes/cote-ia/revelations', {
        'resource_id': 'npc/yann-le-passeur', 'campaign_ref': 'campaign/c-ia', 'scope': 'all_fields'}) in calls


def ai_setup(scene, prepared):
    """Mise en place « ia » dont l'avancement rend toujours `scene` et la préparation `prepared` ; horloge de 10 s par appel."""
    class Hote:
        def api(self, method, service, path, body=None):
            return 200, {}
    ticks = iter(range(0, 10_000, 10))
    calls = []
    d = rd.Demo({'hote': Hote()}, DEMO, 7, slugs={'ia': 'cote-ia'}, prepare=lambda owners: calls.append(owners) or prepared,
                sleep=lambda s: None, clock=lambda: next(ticks))
    d.call = lambda *a, **kw: {'scenes': [scene]}
    return d, calls


def test_la_scene_jamais_prete_dit_son_dernier_etat_et_la_derniere_preparation():
    """YVE-283 : « rien après 240 s » ne disait pas pourquoi. L'échec rapporte ce qui a été vu en dernier."""
    d, _ = ai_setup({'owner_id': 'scene/le-quai', 'state': 'in_progress', 'pending': True, 'counts': {'ambiance': 1},
                     'errors': 0}, 'code 2 : rpg-gm-agents: The codex preparation queue is not available (queue_forbidden)')
    with pytest.raises(rd.Failed) as failed:
        rd.setup_ai(d)
    assert 'rien après 240 s' in str(failed.value)
    assert 'in_progress' in str(failed.value) and "'pending': True" in str(failed.value)
    assert 'queue_forbidden' in str(failed.value)


def test_une_scene_a_revoir_echoue_tout_de_suite_avec_ses_erreurs():
    d, calls = ai_setup({'owner_id': 'scene/le-quai', 'state': 'review', 'pending': False, 'counts': {'image': 2},
                         'errors': 1}, {'counts': {'failed': 1}})
    with pytest.raises(rd.Failed, match='à revoir') as failed:
        rd.setup_ai(d)
    assert len(calls) == 1 and "'errors': 1" in str(failed.value) and "'failed': 1" in str(failed.value)


def test_la_preparation_en_preprod_rend_son_rapport_ou_son_erreur_au_lieu_de_la_taire(tmp_path, monkeypatch):
    seen, outcomes = {}, iter([json.dumps({'counts': {'failed': 1}}), RuntimeError(
        'docker exec rpgplat-preprod-rpg-gm-agents-1 sh -c … : code 2 : '
        'rpg-gm-agents: The codex preparation queue is not available (queue_forbidden)')])

    def runner(argv, env=None):
        if 'prepare' in argv:  # code 1 (éléments en échec) rendu 0 par sh : le rapport reste sur la sortie standard
            outcome = next(outcomes)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return ''
    monkeypatch.setattr(rd.preprod, 'Member', lambda platform, name, password: name)
    monkeypatch.setattr(rd.preprod, 'demo_package', lambda member: DEMO)

    def play(team, demo, seed, **kw):
        seen['report'] = kw['prepare'](['universe/cote-des-brumes-ia:scene/le-quai'])
        seen['prepared'] = kw['prepare'](['universe/cote-des-brumes-ia:scene/le-quai'])
        return rd.Demo(team, demo, seed, slugs=kw['slugs'], prepare=kw['prepare'])
    monkeypatch.setattr(rd, 'play', play)
    rd.main(['preprod', '-p', 'rpgplat-preprod'], root=preprod_root(tmp_path), environ={}, runner=runner, now=NOW)
    assert seen['report'] == {'counts': {'failed': 1}}
    assert 'code 2' in seen['prepared'] and 'queue_forbidden' in seen['prepared']


def test_la_capture_se_demande_avec_le_projet_avant_l_execution(tmp_path, capsysbinary):
    """`platform.sh recette-demo-capture` passe `capture -p <projet> <exécution> <étape>` : argparse avant 3.12 refusait
    les positionnels placés après l'option (« unrecognized arguments », YVE-283)."""
    folder = tmp_path / 'recette-demo-20261204T150000Z' / 'captures'
    folder.mkdir(parents=True)
    (folder / 'combat-zone.png').write_bytes(b'\x89PNG')
    code = rd.main(['capture', '-p', 'rpgplat-preprod', 'recette-demo-20261204T150000Z', 'combat-zone',
                    '--out', str(tmp_path)], root=tmp_path, environ={})
    assert code == 0 and capsysbinary.readouterr().out == b'\x89PNG'


def test_deux_executions_de_la_liste_avec_la_meme_graine_donnent_le_meme_deroule(monkeypatch):
    """PRS-18 sur le déroulé entier : dés d'une commande de règles et case tirée, verdicts, dans l'ordre de la liste."""
    def attack(d):
        rd.with_dice(d, 'mj', 'joueur2', '/resolve', {'action': {}}, 'attaque', {'attack_roll': (14, 19)})
        return 'touché'

    def move(d):
        return f'case {d.face(6, 9)}'
    monkeypatch.setattr(rd, 'CHECKS', {'combat-attaque': ('mj', 'mj', attack), 'sentier-brouillard': ('mj', 'mj', move)})
    monkeypatch.setattr(rd, 'SETUPS', {'mj': lambda d: d.games.update(mj={'gm': 'mj', 'players': ['joueur1']})})

    def run(seed):
        d = demo(seed=seed)
        d.table, d.present = FakeTable(), lambda game: None
        d.run_steps(STEPS, {p['id']: p['enabled'] for p in DEMO['passages']})
        return d.log, d.fingerprint()
    first, second = run(11), run(11)
    assert first == second
    assert [e['what'] for e in first[0]].count('dé') == 4  # case, attaque, deux dés de dégâts
    assert run(12)[1] != first[1]


# ------------------------------------------------------------------------------------------------ Claude API sur demande
def claude_world(monkeypatch, calls, envs):
    def runner(argv, env=None):
        calls.append(argv)
        envs.append(env or {})
        if argv[-3:-1] == ['--run', 'recette-demo-20261204T150000Z'] or 'costs' in argv:
            return json.dumps({'tests': [{'run': 'recette-demo-20261204T150000Z', 'cost': 0.4321, 'calls': 12}]})
        return ''
    monkeypatch.setattr(rd.preprod, 'Member', lambda platform, name, password: name)
    monkeypatch.setattr(rd.preprod, 'demo_package', lambda member: DEMO)
    return runner


def test_avec_claude_la_demo_prend_la_cle_sur_l_entree_standard_et_rapporte_le_cout(tmp_path, monkeypatch, capsys):
    calls, envs = [], []
    runner = claude_world(monkeypatch, calls, envs)

    def play(team, demo, seed, **kw):
        up = next(argv for argv in calls if 'up' in argv)
        assert 'deploy/preprod/recette-claude.yaml' in up and 'deploy/preprod/recette-demo.yaml' not in up
        return rd.Demo(team, demo, seed, slugs=kw['slugs'], prepare=kw['prepare'])
    monkeypatch.setattr(rd, 'play', play)
    root = preprod_root(tmp_path)
    code = rd.main(['preprod', '-p', 'rpgplat-preprod', '--claude', 'haiku', '1.5'], root=root, environ={},
                   runner=runner, now=NOW, stdin=io.StringIO('sk-ant-cle-de-test\n'))
    assert code == 0
    keyed = envs[next(i for i, argv in enumerate(calls) if 'up' in argv)]
    assert keyed['ANTHROPIC_API_KEY'] == 'sk-ant-cle-de-test' and keyed['RECETTE_LLM_RUN_BUDGET'] == '1.5'
    assert keyed['RECETTE_LLM_COST_RUN'] == 'recette-demo-20261204T150000Z'
    ups = [argv for argv in calls if 'up' in argv]
    assert len(ups) == 2 and not any('.yaml' in a and 'recette' in a for a in ups[1])  # remis sans la clé
    out = capsys.readouterr().out
    assert 'Claude API (claude-haiku-5-5, plafond 1.5 $), coût 0.4321 $' in out and 'sk-ant' not in out
    history = [json.loads(line) for line in (root / '.local/recettes-claude/historique.jsonl').read_text().splitlines()]
    assert [(h['label'], h['cost'], h.get('provisional')) for h in history] == [
        ('recette-demo-20261204T150000Z', 0.4321, None)]


def test_avec_claude_les_plafonds_de_la_recette_claude_s_appliquent(tmp_path, monkeypatch, capsys):
    calls, envs = [], []
    runner = claude_world(monkeypatch, calls, envs)
    root = preprod_root(tmp_path)
    run = lambda argv, key='sk\n': rd.main(['preprod', '-p', 'rpgplat-preprod', *argv], root=root,  # noqa: E731
                                           environ={}, runner=runner, now=NOW, stdin=io.StringIO(key))
    assert run(['--claude', 'sonnet', '11']) == 2 and 'plafond 11 $ refusé' in capsys.readouterr().err
    assert run(['--claude', 'haiku', '1'], key='') == 2 and 'clé Claude API absente' in capsys.readouterr().err
    (root / '.local/recettes-claude').mkdir(parents=True)
    (root / '.local/recettes-claude/historique.jsonl').write_text(json.dumps(
        {'date': NOW.isoformat(), 'label': 'recette-claude-sonnet-x', 'cost': 15.0}) + '\n')
    assert run(['--claude', 'sonnet', '10']) == 2 and 'plafond du jour' in capsys.readouterr().err
    assert calls == []  # rien lancé


def test_gm_agents_est_remis_meme_quand_la_demo_s_interrompt(tmp_path, monkeypatch, capsys):
    calls, envs = [], []
    runner = claude_world(monkeypatch, calls, envs)

    def play(team, demo, seed, **kw):
        raise ConnectionError('hub injoignable')
    monkeypatch.setattr(rd, 'play', play)
    code = rd.main(['preprod', '-p', 'rpgplat-preprod'], root=preprod_root(tmp_path), environ={}, runner=runner, now=NOW)
    assert code == 1 and 'démo interrompue (ConnectionError)' in capsys.readouterr().err
    ups = [argv for argv in calls if 'up' in argv]
    assert len(ups) == 2 and 'deploy/preprod/recette-demo.yaml' in ups[0] and 'deploy/preprod/recette-demo.yaml' not in ups[1]


def test_l_ambiance_de_la_scene_preparee_joue_seulement_si_la_table_la_met(monkeypatch):
    """Pupitre d'ambiance, lot 2 : la musique préparée ne joue que tant que l'ambiance est celle de la scène lancée."""
    d = demo()
    stage = {'scene': {'id': 'scene/le-quai'}, 'music': {'url': 'scenes/files/x/0', 'license': {'license': 'CC0'}}}
    ambiance = {'ambiance': 'mystere', 'scene_id': 'scene/le-quai'}
    d.table = lambda game, role, method, path, body=None, **kw: stage if path == '/scenes/stage' else {'ambiance': ambiance}
    assert 'CC0' in rd.check_ambiance(d) and 'mystere' in rd.check_ambiance(d)
    ambiance['scene_id'] = None
    with pytest.raises(rd.Failed, match='ambiance de la table'):
        rd.check_ambiance(d)


def test_le_combat_joue_l_ambiance_de_combat_puis_l_exploration_revient(monkeypatch):
    """Pupitre d'ambiance, lot 2 (§13) : narration → combat → exploration, vu par un joueur."""
    d = demo()
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2']}
    current, ended = {'value': 'combat'}, []

    def table(game, role, method, path, body=None, **kw):
        if method == 'POST' and path == '/combat/end':
            ended.append(body)
            current['value'] = 'exploration'
            return {}
        return {'version': 9, 'ambiance': {'ambiance': current['value']}}
    d.table = table
    assert 'exploration' in rd.check_combat_ambiance(d) and ended
    current['value'], ended[:] = 'narration', []
    with pytest.raises(rd.Failed, match='combat'):
        rd.check_combat_ambiance(d)


class PresenceMember:
    def __init__(self, role, log):
        self.role, self.log = role, log

    def api(self, method, service, path, body=None, headers=None):
        self.log.append((self.role, method, service, path, body))
        return 200, {}


def test_chaque_etape_de_la_partie_au_mj_humain_renouvelle_la_presence_de_ses_joueurs(monkeypatch):
    """YVE-378 : le hub oublie un joueur non vu depuis 90 s et la table refuse alors ses commandes (404). Les écrans des
    joueurs restent ouverts pendant toute la partie au MJ humain : leur présence est renouvelée avant chaque étape."""
    log = []

    def setup_human(d):
        d.games['mj'] = {'session': 's-mj', 'gm': 'mj', 'players': ['joueur1', 'joueur2'],
                         'characters': {'joueur1': 'characters:character/a', 'joueur2': 'characters:character/b'}}

    def check(d):
        log.append(('étape', d.step))
        return 'vu'
    monkeypatch.setattr(rd, 'CHECKS', {'butin-objet': ('mj', 'mj', check), 'inventaire-de-groupe-partage': ('mj', 'mj', check)})
    monkeypatch.setattr(rd, 'SETUPS', {'mj': setup_human})
    d = demo()
    d.team = {role: PresenceMember(role, log) for role in ('mj', 'joueur1', 'joueur2')}
    d.run_steps(STEPS, {p['id']: True for p in DEMO['passages']})
    presence = '/api/v1/sessions/s-mj/presence'
    renewed = [('mj', 'PUT', 'hub', presence, {}),
               ('joueur1', 'PUT', 'hub', presence, {'character_ref': 'characters:character/a'}),
               ('joueur2', 'PUT', 'hub', presence, {'character_ref': 'characters:character/b'})]
    assert log == [*renewed, ('étape', 'butin-objet'), *renewed, ('étape', 'inventaire-de-groupe-partage')]


# ------------------------------------------------------------------------------------------------ carnet du joueur
class FakeBook:
    """Carnet tenu par rpg-characters, vu par l'écran du carnet (relais de la table) et par les accès directs."""

    def __init__(self, leak=None):
        self.entries, self.drafts, self.leak = [], {}, leak or set()

    def add(self, owner, title, content, *, source='player', kind='note', visibility='private', codex_ref=None):
        entry = {'id': f'notebook-entry/00000000-0000-4000-8000-{len(self.entries):012d}', 'owner': owner, 'kind': kind,
                 'title': title, 'content': content, 'source': source, 'visibility': visibility, 'version': 1,
                 'codex_ref': codex_ref}
        self.entries.append(entry)
        return entry

    def table(self, game, role, method, path, body=None, **kw):
        route, _, query = path.partition('?')
        params = dict(p.split('=', 1) for p in query.split('&') if p)
        if route == '/notebook/drafts':
            if method == 'PUT':
                self.drafts[role] = body
            return {'items': [{'entry_id': None, **self.drafts[role]}] if role in self.drafts else []}
        if route == '/notebook' and method == 'POST':
            if body.pop('from_draft', False):
                self.drafts.pop(role, None)
            return self.add(role, body['title'], body['content'], visibility=body.get('visibility', 'private'))
        if route == '/chat':
            return self.add(body['to'].rsplit('/', 1)[1], body['document_title'], body['text'], source='gm', kind='document')
        if route.startswith('/notebook/') and method == 'PATCH':
            entry = next(e for e in self.entries if e['id'].endswith(route.rsplit('/', 1)[1]))
            entry['visibility'] = body['visibility']
            return entry
        assert route == '/notebook' and method == 'GET', path
        seen = [e for e in self.entries if (e['visibility'] == 'group' if params['scope'] == 'group' else e['owner'] == role)
                or (e['title'] in self.leak and role != e['owner'])]
        word = rd.re.sub('[ÉE]', 'e', params.get('q', '').lower())
        return {'items': [e for e in seen if word in (e['title'] + e['content']).lower().replace('é', 'e')
                          and params.get('kind', e['kind']) == e['kind']]}


def notebook_demo(book):
    d = demo()
    d.table = book.table
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'session': 's', 'campaign': 'campaign/c',
                     'characters': {'joueur1': 'characters:character/joueur1', 'joueur2': 'characters:character/joueur2'}}
    return d


def test_le_carnet_retrouve_la_note_dictee_et_la_lettre_partagee_et_garde_la_note_privee():
    book = FakeBook()
    d = notebook_demo(book)
    refused = type('Member', (), {'api': lambda self, *a: (404, {'error': {'code': 'not_found'}})})()
    owner = type('Member', (), {'api': lambda self, *a: (200, {'items': book.entries[:1]})})()
    d.team = {'mj': refused, 'joueur2': refused, 'joueur1': owner}
    d.call = lambda role, method, service, path, **kw: {'items': [e for e in book.entries if e['visibility'] == 'group']}
    assert '« INCENDIE » la retrouve' in rd.check_notebook_dictation(d)
    assert book.drafts == {} and book.entries[0]['visibility'] == 'private'
    assert 'partagée, lue par joueur2' in rd.check_notebook_document(d)
    assert [e['visibility'] for e in book.entries] == ['private', 'group']
    assert 'la lettre sans la note privée' in rd.check_notebook_private(d)
    d.team['joueur2'] = type('Member', (), {'api': lambda self, *a: (200, {'content': rd.NOTE[1]})})()
    with pytest.raises(rd.Failed, match="joueur2 lit l'entrée : HTTP 200"):
        rd.check_notebook_private(d)
    d.team['joueur2'], d.team['joueur1'] = refused, refused  # route mal écrite : le témoin le dit
    with pytest.raises(rd.Failed, match='joueur1 ne relit pas sa note'):
        rd.check_notebook_private(d)


def test_une_lettre_lue_par_un_autre_joueur_avant_d_etre_partagee_fait_echouer_l_etape():
    book = FakeBook(leak={rd.LETTER[0]})
    d = notebook_demo(book)
    rd.check_notebook_dictation(d)
    with pytest.raises(rd.Failed, match='lue par joueur2 avant'):
        rd.check_notebook_document(d)


def test_le_pnj_rencontre_est_note_seul_sans_fiche_gardee_au_mj_ni_secret(monkeypatch):
    book = FakeBook()
    d = notebook_demo(book)
    d.games['ia'] = {**d.games['mj'], 'gm_session': 'g'}
    monkeypatch.setattr(d, 'present', lambda game: None)
    for role in ('joueur1', 'joueur2'):
        book.add(role, 'Yann le passeur', 'Rencontré pendant la séance.', source='automatic', kind='npc', codex_ref=rd.YANN)
    assert '« Yann le passeur » noté seul chez joueur2' in rd.check_notebook_npc(d)
    book.add('joueur2', 'Corentin', rd.SECRETS[0], source='automatic', kind='npc', codex_ref=rd.CORENTIN_REF)
    with pytest.raises(rd.Failed, match='Corentin, gardée au MJ'):
        rd.check_notebook_npc(d)


def test_le_mj_ia_cite_le_carnet_de_groupe_jamais_la_note_privee(monkeypatch):
    book = FakeBook()
    d = notebook_demo(book)
    d.games['ia'] = {**d.games['mj'], 'gm_session': 'g'}
    monkeypatch.setattr(d, 'present', lambda game: None)
    said = ['Elarion se souvient de ce que le groupe a noté dans son carnet : « Yann doit nous prêter sa barque grise ».']
    monkeypatch.setattr(rd, 'ai_action', lambda d, role, text: ('completed', said))
    assert 'barque grise' in rd.check_notebook_ai(d)
    assert [(e['title'], e['visibility']) for e in book.entries] == [(rd.GROUP_NOTE, 'group'), (rd.PRIVATE_NOTE, 'private')]
    said[0] += " « Pièce d'or cachée dans ma botte »"
    with pytest.raises(rd.Failed, match='note privée'):
        rd.check_notebook_ai(d)
    said[0] = 'Une narration sans le carnet.'
    with pytest.raises(rd.Failed, match='ne cite pas le carnet de groupe'):
        rd.check_notebook_ai(d)


# ------------------------------------------------------------------------------------------------ exports PDF
def fake_pdf(*pages, fills=((0.97, 0.96, 0.93),), font='Cinzel', accent=True):
    """PDF écrit comme fpdf2 : police TrueType en Identity-H (codes de 2 octets, table ToUnicode), flux compressés,
    chaînes littérales échappées ; `fills` : couleurs des zones peintes de chaque page."""
    chars = sorted({c for page in pages for c in page})
    code = {c: 0x100 + i for i, c in enumerate(chars)} | {'(': 0x28}  # 0x28 s'écrit « ( » : la chaîne l'échappe
    cmap = 'beginbfchar\n' + ''.join(f'<{n:04X}> <{c.encode("utf-16-be").hex().upper()}>\n' for c, n in code.items()) + 'endbfchar'
    objects = {1: None, 2: '<</Type /Catalog /Pages 1 0 R>>', 3: f'<</BaseFont /MPDFAA+{font} /Subtype /Type0 '
               '/Encoding /Identity-H /ToUnicode 4 0 R /Type /Font>>', 4: cmap.encode(), 5: '<</Font <</F1 3 0 R>>>>'}
    kids = []
    for page in pages:
        shown = b''.join(code[c].to_bytes(2, 'big') for c in page).replace(b'\\', b'\\\\').replace(b'(', b'\\(').replace(b')', b'\\)')
        paint = ''.join(f'{r} {g} {b} rg 10 10 50 50 re f\n' for r, g, b in fills)
        accent_ops = '0.8314 0.6863 0.3922 RG\n' if accent else ''
        content = (f'q 0.1 0.1 0.1 rg BT /F1 12 Tf ET Q\n{accent_ops}{paint}q BT 10 10 Td 0.1 0.1 0.1 rg ('.encode()
                   + shown + b') Tj ET Q\n')
        number = len(objects) + 1
        objects[number] = zlib.compress(content)
        objects[number + 1] = f'<</Type /Page /Parent 1 0 R /Contents {number} 0 R /Resources 5 0 R>>'
        kids.append(f'{number + 1} 0 R')
    objects[1] = f'<</Type /Pages /Kids [{" ".join(kids)}] /Count {len(kids)}>>'
    out = b'%PDF-1.4\n'
    for number, body in objects.items():
        if isinstance(body, bytes):
            flate = '/Filter /FlateDecode ' if body[:1] == b'x' else ''
            body = f'<</{flate}/Length {len(body)}>>\nstream\n'.encode() + body + b'\nendstream'
        else:
            body = body.encode()
        out += f'{number} 0 obj\n'.encode() + body + b'\nendobj\n'
    return out + b'%%EOF\n'


def test_le_lecteur_pdf_lit_le_texte_les_zones_peintes_et_le_style():
    pdf = rd.read_pdf(fake_pdf('Clé du phare (sous la marche) \\ « MJ seul »', 'Page deux', fills=((0.1, 0.1, 0.1),)))
    assert [p['text'] for p in pdf['pages']] == ['Clé du phare (sous la marche) \\ « MJ seul »', 'Page deux']
    assert pdf['pages'][0]['fills'] == [(0.1, 0.1, 0.1)]  # le texte, peint en sombre, n'est jamais une zone peinte
    assert 'Cinzel' in pdf['fonts'] and rd.ACCENT in pdf['colours']
    assert rd.pdf_literal(rb'(a\051\n\\b)') == b'a)\n\\b'
    ranges = b'beginbfrange\n<0001> <0002> <0041>\n<0010> <0011> <D835DC00>\nendbfrange'
    assert rd.pdf_cmap(ranges) == {1: 'A', 2: 'B', 0x10: '\U0001d400', 0x11: '\U0001d401'}


class PdfCharacters:
    """rpg-characters vu par la démo : fiche JSON, fiche et carnet en PDF (propriétaire seul pour le carnet)."""

    def __init__(self, light_fill=(0.97, 0.96, 0.93), english='SAVING THROWS', leak=None):
        self.light_fill, self.english, self.leak, self.notes = light_fill, english, leak, []
        self.sheet = ('Elarion · Niveau 1 · POINTS DE VIE 8 / 8 FOR −1 8 DEX +2 14 CON +1 12 INT +3 17 SAG +1 13 '
                      'CHA +0 10 JETS DE SAUVEGARDE COMPÉTENCES ATTAQUES ÉQUIPEMENT SORTS')

    def call(self, role, method, service, path, body=None, accepted=(200, 201), what=None, **kw):
        status, value = self.api(role, method, service, path, body)
        if status not in accepted:
            raise rd.Failed(f'{what} : HTTP {status}')
        return value

    def api(self, role, method, service, path, body=None):
        route, _, query = path.partition('?')
        params = dict(p.split('=', 1) for p in query.split('&') if p)
        owner = route.split('/')[4]
        if not route.endswith('pdf'):
            return 200, {'version': 3, 'data': {'name': 'Elarion', 'progression': {'abilities': dict(zip(
                ('strength', 'dexterity', 'constitution', 'intelligence', 'wisdom', 'charisma'), (8, 14, 12, 17, 13, 10)))}}}
        if role != owner and (route.endswith('notebook/pdf') or role != 'mj') and role != self.leak:
            return 403, {'error': {'code': 'forbidden'}}
        light = params.get('ink') == 'light'
        if route.endswith('notebook/pdf'):
            fills = (() if self.light_fill is None else (self.light_fill,)) if light else ((0.12, 0.12, 0.14),)
            return 200, fake_pdf(' '.join(self.notes) or 'Carnet vide', fills=fills)
        text = self.sheet.replace('JETS DE SAUVEGARDE', self.english) if params.get('lang') == 'en' else self.sheet
        return 200, fake_pdf(text, fills=(self.light_fill,) if light else ((0.12, 0.12, 0.14), (0.83, 0.69, 0.39)))

    def table(self, game, role, method, path, body=None, **kw):
        assert (method, path) == ('POST', '/notebook') and body['kind'] == 'note'
        self.notes.append(f"{body['title']} {body['content']}")
        return {'id': 'notebook-entry/n', 'visibility': 'private'}


def pdf_demo(characters):
    d = demo()
    d.call, d.table = characters.call, characters.table
    d.team = {role: type('Member', (), {'api': lambda self, *a, role=role: characters.api(role, *a)})()
              for role in ('mj', 'joueur1', 'joueur2')}
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'session': 's', 'campaign': 'campaign/c',
                     'characters': {r: f'characters:character/{r}' for r in ('joueur1', 'joueur2')}}
    return d


def test_la_fiche_exportee_est_complete_dans_la_charte_et_l_encre_legere_sans_fond_sombre():
    assert 'encre légère sans fond sombre' in rd.check_pdf_sheet(pdf_demo(PdfCharacters()))
    with pytest.raises(rd.Failed, match='fond sombre'):
        rd.check_pdf_sheet(pdf_demo(PdfCharacters(light_fill=(0.2, 0.2, 0.2))))
    with pytest.raises(rd.Failed, match='normal sans le fond anthracite'):
        rd.light_ink(rd.read_pdf(fake_pdf('Fiche')), rd.read_pdf(fake_pdf('Fiche', fills=())), 'fiche')
    with pytest.raises(rd.Failed, match='titres anglais'):
        rd.check_pdf_sheet(pdf_demo(PdfCharacters(english='JETS DE SAUVEGARDE')))
    incomplete = PdfCharacters()
    incomplete.sheet = incomplete.sheet.replace('INT +3 17', 'INT +3 ?')  # 17 reste ailleurs : pas une preuve
    incomplete.sheet += ' page 17'
    with pytest.raises(rd.Failed, match=r"fiche incomplète : \['INT 17'\]"):
        rd.check_pdf_sheet(pdf_demo(incomplete))


def test_le_carnet_exporte_contient_la_note_et_un_autre_joueur_n_exporte_rien():
    characters = PdfCharacters()
    d = pdf_demo(characters)
    assert '« Clé du phare »' in rd.check_pdf_notebook(d)
    characters.light_fill = None  # encre légère sur papier blanc : aucune zone peinte, rien de sombre
    assert '« Clé du phare »' in rd.check_pdf_notebook(d)
    assert 'joueur2 refusé pour la fiche et le carnet de joueur1' in rd.check_pdf_rights(d)
    with pytest.raises(rd.Failed, match='joueur2 exporte la fiche de joueur1 : HTTP 200'):
        rd.check_pdf_rights(pdf_demo(PdfCharacters(leak='joueur2')))


class PdfHub:
    """Journal de campagne et journal souvenir du hub : versions joueurs et MJ, tâche d'export, fin de campagne."""

    def __init__(self, players_text='Le quai · Yann le passeur', gm_pages=2, mark_every_page=True):
        self.players_text, self.gm_pages, self.mark_every_page = players_text, gm_pages, mark_every_page
        self.memory, self.ended, self.polls = [], False, 0

    def book(self, version, ink='normal'):
        if version == 'players':
            return fake_pdf(self.players_text, fills=((0.97, 0.96, 0.93),) if ink == 'light' else ((0.12, 0.12, 0.14),))
        secret = ' '.join(f"{e['title']} {e['text']}" for e in self.memory)
        return fake_pdf(*(('MJ SEUL · ' if n == 0 or self.mark_every_page else '') + f'Chapitre {n} {secret}'
                          for n in range(self.gm_pages)))

    def call(self, role, method, service, path, body=None, accepted=(200, 201), what=None, **kw):
        status, value = self.api(role, method, service, path, body)
        if status not in accepted:
            raise rd.Failed(f'{what} : HTTP {status}')
        return value

    def api(self, role, method, service, path, body=None):
        route = path.split('?')[0]
        gm = role == 'hote'
        if route.endswith('/memory'):
            if method == 'POST':
                self.memory.append(body)
            return 201 if method == 'POST' else 200, {'items': self.memory}
        if route.endswith('/journal-exports'):
            return ((202, {'id': f"journal-export/{body['version']}-{body['ink']}"}) if gm or body['version'] == 'players'
                    else (403, {}))
        if route.startswith('/api/v1/journal-exports/'):
            version, ink = route.split('/')[4].split('-')
            if route.endswith('/file'):
                return 200, self.book(version, ink)
            self.polls += 1
            return 200, {'status': 'ready' if self.polls % 2 == 0 else 'running'}
        if route.endswith('/end'):
            self.ended = True
            return 200, {'ended_at': 'now'}
        if route == '/api/v1/me/souvenirs':
            return 200, {'items': [{'campaign_ref': 'campaign/c'}] if self.ended else []}
        if route.endswith('/souvenirs'):
            return 200, {'items': [{'version': v, 'lang': lang, 'status': 'ready'} for v in ('players', 'gm')
                                   for lang in ('fr', 'en') if gm or v == 'players']}
        version = route.split('/')[-2]
        return (403, {}) if version == 'gm' and not gm else (200, self.book(version))


def journal_demo(hub):
    d = demo()
    d.call = hub.call
    d.team = {role: type('Member', (), {'api': lambda self, *a, role=role: hub.api(role, *a)})()
              for role in ('hote', 'joueur1', 'joueur2')}
    d.games['ia'] = {'gm': 'hote', 'players': ['joueur1', 'joueur2'], 'session': 's', 'campaign': 'campaign/c',
                     'gm_session': 'g'}
    return d


def test_le_journal_joueurs_n_a_pas_le_secret_du_mj_et_le_journal_mj_porte_mj_seul_a_chaque_page():
    hub = PdfHub()
    assert '« MJ seul » sur chaque page' in rd.check_pdf_journal(journal_demo(hub))
    assert [e['title'] for e in hub.memory] == [rd.PDF_SECRET[0]]
    rd.check_pdf_journal(journal_demo(hub))
    assert len(hub.memory) == 1  # le secret n'est écrit qu'une fois
    with pytest.raises(rd.Failed, match='un secret du scénario dans la version joueurs') as leaked:
        rd.check_pdf_journal(journal_demo(PdfHub(players_text='Yann et ' + rd.SECRETS[1])))
    assert not any(word in str(leaked.value) for word in ('Maëlle', 'cachette', rd.PDF_MARK))  # rapport sans secret
    with pytest.raises(rd.Failed, match='le secret écrit par le MJ dans la version joueurs'):
        rd.check_pdf_journal(journal_demo(PdfHub(players_text='Yann et Noircombe')))
    with pytest.raises(rd.Failed, match=r'absent des pages \[2\]'):
        rd.check_pdf_journal(journal_demo(PdfHub(mark_every_page=False)))


def test_en_fin_de_campagne_le_souvenir_est_propose_a_tous_et_la_version_mj_au_seul_mj():
    hub = PdfHub()
    d = journal_demo(hub)
    hub.memory.append({'title': rd.PDF_SECRET[0], 'text': rd.PDF_SECRET[1]})
    assert 'souvenir proposé à 2 joueurs' in rd.check_pdf_souvenir(d) and hub.ended
    with pytest.raises(rd.Failed, match='Yann, rencontré au quai, absent'):
        rd.check_pdf_souvenir(journal_demo(PdfHub(players_text='Un livre vide')))


def test_le_transport_rend_les_octets_d_un_pdf_ou_d_une_image_et_le_json_des_autres_reponses(monkeypatch):
    from email.message import Message

    class Response:
        def __init__(self, kind, raw):
            self.status, self.raw, self.headers = 200, raw, Message()
            self.headers['Content-Type'] = kind

        def read(self):
            return self.raw

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False
    answers = [Response('application/pdf', b'%PDF-1.4 octets'), Response('application/json', b'{"ok": true}'),
               Response('image/png', b'\x89PNG carte')]
    opener = type('Opener', (), {'open': lambda self, request, timeout: answers.pop(0)})()
    monkeypatch.setattr(rd.preprod.urllib.request, 'build_opener', lambda *_: opener)
    http = rd.preprod.Http()
    assert http('joueur1', 'GET', 'https://characters.x/pdf', {}, None) == (200, b'%PDF-1.4 octets', None)
    assert http('joueur1', 'GET', 'https://characters.x/fiche', {}, None) == (200, {'ok': True}, None)
    assert http('joueur1', 'GET', 'https://table.x/world-map/m/image', {}, None) == (200, b'\x89PNG carte', None)
    refused = rd.preprod.urllib.error.HTTPError('https://characters.x/pdf', 403, 'Forbidden', Message(),
                                                io.BytesIO(b'{"error": {"code": "forbidden"}}'))
    refused.headers['Content-Type'] = 'application/json'
    opener.open = lambda request, timeout: (_ for _ in ()).throw(refused)
    assert http('joueur2', 'GET', 'https://characters.x/pdf', {}, None) == (403, {'error': {'code': 'forbidden'}}, None)


# ------------------------------------------------------------------------------------------------ jets en un clic
class OneClickTable:
    """Table des jets en un clic, à la façon de rpg-table et rpg-rules : arme de la fiche (1d8 + 3, +5 à l'attaque),
    avantage proposé contre Gwen entravée, critique sur un 20, dégâts liés à une attaque touchée ; demandes de jet,
    corrections, jets secrets. `leak` : ce qui fuirait vers un joueur (`ac`, `secret`, le jet touché par la joueuse en jet
    `public` ou en `event`) ; `lax` : la table laisserait un
    joueur corriger après la fin du tour ; `flat` : le critique ne doublerait pas les dés."""

    def __init__(self, leak=None, lax=False, flat=False, armed=True):
        self.leak, self.lax, self.flat, self.armed = leak, lax, flat, armed
        self.hp, self.conditions, self.attacks, self.calls = 30, [], {}, []
        self.modes, self.hidden, self.rolls, self.turn = {'campaign': 'server'}, {}, {}, 0

    def gwen(self):
        return {'id': 'token/gwen', 'source_ref': 'codex:npc/gwen-la-naufrageuse',
                'rules': {'hit_points': {'current': self.hp}, 'conditions': self.conditions}}

    def __call__(self, game, role, method, path, body=None, accepted=(200, 201), **kw):
        self.calls.append((role, method, path, body))
        route = path.split('?')[0]
        if route == '/state':
            return {'version': 9, 'tokens': [self.gwen()]}
        if route == '/roll-options':
            return {'available': True, 'checks': [{'check': 'skill/perception', 'bonus': 2 if role == 'joueur2' else 1}],
                    'attacks': [{'kind': 'weapon', 'name': 'Hache', 'attack_bonus': 5,
                                 'damage': [{'dice': '1d8', 'bonus': 3, 'damage_type': 'slashing'}]}] if self.armed else []}
        if route == '/dice-mode':
            if method == 'PUT':
                self.modes['campaign' if body['scope'] == 'campaign' else role] = body['mode']
                return {}
            return {'effective': self.modes.get(role) or self.modes['campaign']}
        if route == '/conditions':
            self.conditions.append({'id': body['condition'], 'instance': 'restrained#1'})
            return {}
        if route == '/conditions/remove':
            self.conditions = [c for c in self.conditions if c['instance'] != body['instance']]
            return {}
        if route == '/resolve':
            return self.resolve(role, body, accepted)
        if route == '/combat/next':
            self.turn += 1
            return {}
        if route == '/rolls' and method == 'POST':
            ident = f'roll/{len(self.rolls)}'
            self.rolls[ident] = {'roll_id': ident, 'author': role, 'total': body['entered'][0] + 3, 'turn': self.turn}
            return self.rolls[ident]
        if route == '/rolls':
            leaked = {'secret': [{'roll_id': 'roll/s'}], 'public': [{'roll_id': 'roll/h'}]}.get(self.leak, [])
            return {'items': [{'type': 'roll.result', 'payload': roll} for roll in [*self.rolls.values(), *leaked]]}
        if route.startswith('/rolls/'):
            roll = self.rolls['roll/' + route.split('/')[2]]
            status = 200 if role == 'mj' or (role == roll['author'] and (self.lax or roll['turn'] == self.turn)) else 403
            if status not in accepted:
                raise rd.Failed(f'correction : HTTP {status}')
            roll['total'] = body['entered'][0] + 3
            return roll
        if route == '/hidden-rolls' and method == 'POST':
            return self.ask(body)
        if route == '/hidden-rolls':
            return {'items': [self.view(item, role, 'view=tv' in path) for item in self.hidden.values()]}
        if route.endswith('/roll'):
            item = self.hidden['hidden-roll/' + route.split('/')[2]]
            item.update(status='rolled', roll_id='roll/h', result={'total': (body.get('entered') or [11])[0] + 2})
            return self.view(item, role, False)
        raise AssertionError(path)

    def resolve(self, role, body, accepted):
        action = body['action']
        if action['kind'] == 'attack_roll':
            advantage = any(c['id'] == 'condition/restrained' for c in self.conditions)
            roll = {'id': 'attack_roll:x', 'mode': 'advantage' if advantage else 'normal',
                    'advantage_sources': ['condition/restrained'] if advantage else [],
                    'dice': {'count': 2 if advantage else 1, 'faces': 20}, 'target': {'kind': 'ac'}}
            if self.leak == 'ac':
                roll['target']['value'] = 12
            if not body.get('rolls'):
                return {'outcome': 'roll_required', 'rules': {'rolls': [roll]}}
            dice = body['rolls'][0]['dice']
            kept = max(dice) if advantage else dice[0]
            ident = f'resolution/{len(self.attacks)}'
            self.attacks[ident] = kept
            return {'outcome': 'effects', 'resolution_id': ident, 'rules': {'effects': [
                {'brick': 'outcome.d20_test', 'dice': dice, 'kept': kept, 'success': kept + 5 >= 12, 'critical': kept == 20}]}}
        if role != 'mj' and body.get('attack') not in self.attacks:
            raise rd.Failed('dégâts : HTTP 403')
        count = 2 if self.attacks[body['attack']] == 20 and not self.flat else 1
        if not body.get('rolls'):
            return {'outcome': 'roll_required', 'rules': {'rolls': [{'id': 'damage:x:0', 'dice': {'count': count, 'faces': 8}}]}}
        if body.get('apply', True):
            self.hp -= body['rolls'][0]['total'] + 3
        return {'outcome': 'effects', 'resolution_id': 'resolution/d', 'rules': {'effects': [{'brick': 'outcome.damage'}]}}

    def ask(self, body):
        ident = f'hidden-roll/{len(self.hidden)}'
        if body['kind'] == 'group':
            self.hidden[ident] = {'hidden_roll_id': ident, 'kind': 'group', 'status': 'requested'}
            for member in body['members']:
                other = f'hidden-roll/{len(self.hidden)}'
                self.hidden[other] = {'hidden_roll_id': other, 'kind': 'requested', 'group_id': ident, 'status': 'requested',
                                      'check': body['check'], 'character_ref': member['target'],
                                      'expression': '1d20+2' if member['target'].endswith('b') else '1d20+1'}
            return self.hidden[ident]
        self.hidden[ident] = item = {'hidden_roll_id': ident, 'kind': body['kind'], 'secret': body.get('secret', False),
                                     'status': 'requested'}
        if body['kind'] == 'secret':
            item.update(status='rolled', roll_id='roll/s', result={'total': body['entered'][0] + 3})
        return dict(item)

    def view(self, item, role, tv):
        secret = item.get('secret') or item['kind'] == 'secret'
        if secret and (role != 'mj' or tv) and self.leak != 'secret':
            return {k: v for k, v in item.items() if k != 'result'} | {'roll_id': None}  # comme rpg-table (JU-3)
        return dict(item)


def one_click_demo(table):
    d = demo()
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'session': 's',
                     'tokens': {'joueur1': 'token/j1', 'joueur2': 'token/j2', rd.GWEN: 'token/gwen'},
                     'characters': {'joueur1': 'characters:character/a', 'joueur2': 'characters:character/b'}}
    d.table = table
    d.gm_write = lambda game, method, path, body: table(game, 'mj', method, path, body)
    d.events = lambda game, role, after=0: [{'type': 'roll.result', 'payload': {'roll_id': 'roll/h'}}] \
        if table.leak == 'event' else []
    d.grants = []

    def characters(role, method, service, path, body=None, **kw):
        if method == 'POST':
            d.grants.append((role, path, body['ref']))
            table.armed = True
        return {'version': 2}
    d.call = characters
    return d


def test_l_attaque_de_la_fiche_touche_puis_ses_degats_suivent_l_attaque():
    """combat-attaque : depuis rpg-table#105, un joueur ne fait des dégâts qu'après une attaque touchée (JU-10)."""
    d = one_click_demo(table := OneClickTable())
    assert 'PV de Gwen : 30 →' in rd.check_attack(d)
    damage = [body for _, _, path, body in table.calls if path == '/resolve' and body['action']['kind'] == 'damage']
    assert damage and all(body['attack'] == 'resolution/0' for body in damage)
    assert damage[-1]['action'] == {'kind': 'damage', 'user': 'token/j2', 'label': 'Hache',
                                    'damage': [{'dice': '1d8', 'bonus': 3, 'damage_type': 'slashing'}]}


def test_un_personnage_pret_sans_arme_fait_echouer_l_attaque_sans_don_du_mj():
    """YVE-537 : les personnages prêts partent avec leurs armes ; la recette ne leur en remet plus, elle échoue."""
    d = one_click_demo(OneClickTable(armed=False))
    with pytest.raises(rd.Failed, match='aucune arme'):
        rd.check_attack(d)
    assert d.grants == []


def test_avantage_propose_au_vrai_de_le_plus_haut_garde_puis_degats_tapes_et_gwen_liberee():
    d = one_click_demo(table := OneClickTable())
    said = rd.check_one_click_advantage(d)
    assert 'avantage proposé (condition/restrained)' in said and '« Lance 1d8 »' in said, said
    assert table.modes == {'campaign': 'manual', 'joueur1': 'server'} and table.conditions == [] and table.hp < 30
    typed = next(body['rolls'][0]['dice'] for _, _, path, body in table.calls
                 if path == '/resolve' and body['action']['kind'] == 'attack_roll' and body.get('rolls'))
    assert len(typed) == 2 and typed[0] >= 14 and typed[1] <= 5
    with pytest.raises(rd.Failed, match='défense de la cible'):
        rd.check_one_click_advantage(one_click_demo(OneClickTable(leak='ac')))


def test_sans_etat_l_avantage_n_est_pas_propose_et_l_etape_echoue():
    table = OneClickTable()
    d = one_click_demo(table)
    d.gm_write = lambda *a, **kw: {}  # l'état « entravé » n'est jamais posé
    with pytest.raises(rd.Failed, match='avantage non proposé'):
        rd.check_one_click_advantage(d)


def test_un_20_naturel_double_les_des_de_degats_annonces():
    d = one_click_demo(OneClickTable())
    assert 'Critique : lance 2d8' in rd.check_one_click_critical(d)
    with pytest.raises(rd.Failed, match='dés du critique'):
        rd.check_one_click_critical(one_click_demo(OneClickTable(flat=True)))


def test_perception_pour_tout_le_monde_au_de_de_la_table_et_au_vrai_de():
    table = OneClickTable()
    table.modes.update(campaign='manual', joueur1='server')
    said = rd.check_one_click_request(one_click_demo(table))
    assert 'joueur1 13 (dé de la table)' in said and '(vrai dé)' in said, said
    typed = [body for _, _, path, body in table.calls if path.endswith('/roll') and 'entered' in body]
    assert len(typed) == 1 and typed[0]['mode'] == 'normal'


def test_la_faute_se_corrige_avant_la_fin_du_tour_puis_par_le_mj_seul():
    d = one_click_demo(table := OneClickTable())
    journal = [{'data': {'corrects': 'roll/0', 'by': 'gm'}}]
    d.call = lambda role, method, service, path, body=None, **kw: {'items': journal}
    d.wait = lambda what, probe, timeout=60.0, every=1.0: probe() or (_ for _ in ()).throw(rd.Failed(what))
    assert 'MJ corrige' in rd.check_one_click_typo(d)
    assert table.turn == 1
    d = one_click_demo(OneClickTable(lax=True))
    d.call = lambda *a, **kw: {'items': journal}
    with pytest.raises(rd.Failed, match='HTTP 200'):
        rd.check_one_click_typo(d)


def test_un_jet_secret_n_arrive_ni_chez_un_joueur_ni_sur_la_tele():
    assert 'aucun résultat chez les joueurs' in rd.check_one_click_secret(one_click_demo(OneClickTable()))
    for leak, match in (('secret', 'jet secret'), ('public', 'jets publics'), ('event', 'roll.result')):
        with pytest.raises(rd.Failed, match=match):
            rd.check_one_click_secret(one_click_demo(OneClickTable(leak=leak)))


def test_sans_les_jets_tires_chez_le_mj_la_fuite_ne_peut_pas_etre_cherchee():
    table = OneClickTable()
    shown = table.view
    table.view = lambda item, role, tv: {k: v for k, v in shown(item, role, tv).items() if k != 'roll_id'}
    with pytest.raises(rd.Failed, match='absents chez le MJ'):
        rd.check_one_click_secret(one_click_demo(table))


class AiRequestTable:
    """Table d'une partie au MJ IA : le tour du joueur qui tend l'oreille y crée (ou non) une demande de Perception.
    `leak` : la difficulté partirait vers le joueur ; `secret` : le MJ IA a demandé un jet secret (le joueur ne voit pas le
    total, le MJ si) ; `leak_total` : le total d'un jet secret partirait vers le joueur ; `gm_blind` : le MJ ne l'a pas."""

    def __init__(self, asks=True, leak=False, secret=False, leak_total=False, gm_blind=False):
        self.asks, self.leak, self.secret, self.leak_total, self.gm_blind = asks, leak, secret, leak_total, gm_blind
        self.items, self.rolled = [{'hidden_roll_id': 'hidden-roll/old'}], []

    def turn(self):
        if self.asks:
            self.items.append({'hidden_roll_id': 'hidden-roll/p', 'kind': 'requested', 'check': 'skill/perception',
                               'status': 'requested', 'expression': '1d20+3', **({'difficulty': 12} if self.leak else {}),
                               **({'secret': True} if self.secret else {})})

    def __call__(self, game, role, method, path, body=None, **kw):
        assert game == 'ia' and role in ('joueur1', 'hote')
        if path == '/hidden-rolls?recent=true':
            if role == 'hote':
                return {'items': [dict(i) | ({} if self.gm_blind else {'result': {'total': 15}}) for i in self.items]}
            return {'items': [dict(i) for i in self.items]}
        if path == '/hidden-rolls/p/roll':
            self.rolled.append(body)
            hidden = self.secret and not self.leak_total
            self.items[-1].update(status='rolled', **({} if hidden else {'result': {'total': 15}}))
            return dict(self.items[-1])
        raise AssertionError(path)


def test_le_mj_ia_demande_la_perception_de_la_fiche_au_joueur_qui_tend_l_oreille(monkeypatch):
    d = demo()
    d.games['ia'] = {'characters': {'joueur1': 'characters:character/a'}}
    d.table = table = AiRequestTable()
    monkeypatch.setattr(rd, 'ai_action', lambda d, role, text: table.turn() or ('completed', ["C'est au tour d'Elarion."]))
    said = rd.check_one_click_ai_request(d)
    assert 'Perception demandée par le MJ IA' in said and '15' in said, said
    assert [set(b) for b in table.rolled] == [{'operation_id', 'mode'}]
    with pytest.raises(rd.Failed, match='aucune demande de Perception'):
        d.table = table = AiRequestTable(asks=False)
        rd.check_one_click_ai_request(d)
    with pytest.raises(rd.Failed, match='difficulté'):
        d.table = table = AiRequestTable(leak=True)
        rd.check_one_click_ai_request(d)
    monkeypatch.setattr(rd, 'ai_action', lambda d, role, text: ('failed', []))
    with pytest.raises(rd.Failed, match='tour du MJ IA failed'):
        rd.check_one_click_ai_request(d)


def test_le_mj_ia_peut_demander_un_jet_secret_le_total_reste_au_mj(monkeypatch):
    d = demo()
    d.games['ia'] = {'characters': {'joueur1': 'characters:character/a'}}
    monkeypatch.setattr(rd, 'ai_action', lambda d, role, text: d.table.turn() or ('completed', ['Le MJ demande un jet.']))
    d.table = AiRequestTable(secret=True)
    said = rd.check_one_click_ai_request(d)
    assert 'jet secret : total au MJ seul' in said and '(15)' in said, said
    d.table = AiRequestTable(secret=True, leak_total=True)  # le total partirait vers le joueur
    with pytest.raises(rd.Failed, match='jet secret demandé'):
        rd.check_one_click_ai_request(d)
    d.table = AiRequestTable(secret=True, gm_blind=True)
    with pytest.raises(rd.Failed, match='absent chez le MJ'):
        rd.check_one_click_ai_request(d)
    d.table = AiRequestTable()  # variante normale inchangée
    assert 'total 15' in rd.check_one_click_ai_request(d)


# ------------------------------------------------------------------------------------------------ carte du monde
NORTH_LAND, LAND, FOG = (104, 112, 92), (122, 138, 92), (182, 190, 194)


def png(width, height, colour):
    """PNG RGB 8 bits, sans filtre (le nord est la première ligne de pixels de la mappemonde)."""
    def chunk(kind, data):
        return len(data).to_bytes(4, 'big') + kind + data + zlib.crc32(kind + data).to_bytes(4, 'big')
    rows = b''.join(b'\0' + bytes(c for x in range(width) for c in colour(x, y)) for y in range(height))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', width.to_bytes(4, 'big') + height.to_bytes(4, 'big') + bytes([8, 2, 0, 0, 0]))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def test_le_lecteur_png_lit_les_filtres_et_les_palettes():
    """Images servies par le codex : RGB réencodé (vue joueur voilée) ou palette de 16 couleurs (image importée)."""
    rgb = png(3, 2, lambda x, y: (10 * x, 20 * y, 7))
    assert rd.png_pixels(rgb)(0.9, 0.9) == (20, 20, 7) and rd.png_pixels(rgb)(0, 0) == (0, 0, 7)
    data = bytes([0, 0x12, 2, 0x10])  # 4 bits par pixel : ligne 0 sans filtre, ligne 1 filtre « haut » (0x10 + 0x12)
    head = (2).to_bytes(4, 'big') + (2).to_bytes(4, 'big') + bytes([4, 3, 0, 0, 0])

    def chunk(kind, body):
        return len(body).to_bytes(4, 'big') + kind + body + zlib.crc32(kind + body).to_bytes(4, 'big')
    paletted = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', head) + chunk(b'PLTE', bytes([0, 0, 0, 255, 0, 0, 0, 255, 0]))
                + chunk(b'IDAT', zlib.compress(data)) + chunk(b'IEND', b''))
    pixel = rd.png_pixels(paletted)
    assert [pixel(0, 0), pixel(0.9, 0), pixel(0, 0.9), pixel(0.9, 0.9)] == [(255, 0, 0), (0, 255, 0), (0, 255, 0), (0, 255, 0)]
    with pytest.raises(rd.Failed, match='PNG illisible'):
        rd.png_pixels(rgb[:40])  # coupée : l'étape échoue, la démo continue


class WorldTable:
    """Table de la carte du monde (rpg-table, lots 1 à 4) réduite à ce que joue le passage : atlas filtré par rôle,
    voyage jour par jour avec horloge, tirage de « Routes du royaume », lieux entendus ou visités, épingles du carnet.
    `leak` : 'lair' (le repaire part chez les joueurs), 'draw' (la rencontre aussi), 'image' (mappemonde non voilée),
    'clock' (le dernier jour oublie la fin de la marche)."""
    ELAPSED = 2 * rd.DAY + 20 * 3600  # 68 miles à 24 par jour

    def __init__(self, leak=None):
        self.leak, self.clock, self.world_map, self.ruin, self.route, self.pins = leak, 0, None, 'secret', None, []

    def atlas(self, gm):
        places = [{'location_id': 'location/quai-des-brumes', 'x': 0.3, 'y': 0.8, 'name': 'Quai des Brumes', 'state': 'known'},
                  {'location_id': 'location/phare-des-brumes', 'x': 0.5, 'y': 0.62, 'name': 'Phare des Brumes', 'state': 'known'},
                  {'location_id': rd.PORT, 'x': 0.8, 'y': 0.4, 'name': 'Port-Granit', 'state': 'known'},
                  {'location_id': rd.RUIN, 'x': 0.43, 'y': 0.13, 'name': rd.RUIN_NAME, 'state': self.ruin},
                  {'location_id': rd.LAIR, 'x': 0.62, 'y': 0.72, 'name': 'Repaire des naufrageurs', 'state': 'secret'}]
        areas = [{'id': a, 'c': [0, 0, 1, 0, 1, 1], 'state': 'known'} for a in rd.KNOWN_AREAS]
        areas[0]['map_id'] = rd.BAY_MAP
        areas.append({'id': 'nord', 'c': [0, 0, 1, 0, 1, 0.2], 'state': 'secret'})
        if not gm:  # la table n'envoie pas `location_id` aux joueurs
            places = [{k: v for k, v in (p if p['state'] != 'heard' else dict(p, x=0.45, y=0.15, approximate=True)).items()
                       if k != 'location_id'} for p in places
                      if p['state'] != 'secret' or self.leak == 'lair' and p['location_id'] == rd.LAIR]
            areas = [a for a in areas if a['state'] != 'secret']
        return {'world': rd.WORLD_MAP, 'items': [
            {'id': rd.WORLD_MAP, 'level': 'world', 'world': True, 'parent': None, 'places': [], 'areas': areas},
            {'id': rd.BAY_MAP, 'name': 'La baie des Brumes', 'level': 'region', 'parent': {'map_id': rd.WORLD_MAP,
             'area_id': 'cote-des-brumes'}, 'places': places, 'areas': []}]}

    def seconds(self, at):
        return at * rd.DAY if at <= 2 else 2 * rd.DAY + (at - 2) * (self.ELAPSED - 2 * rd.DAY)

    def view(self, gm):
        route = dict(self.route) if self.route else None
        if route and not gm and self.leak != 'draw':
            route.pop('encounter', None)
        at = self.route['at'] if self.route else 0
        return {'map_id': rd.BAY_MAP, 'position': [round(0.3 + 0.5 * at / 3, 6), round(0.8 - 0.4 * at / 3, 6)],
                'trail': [[0.3, 0.8]] + ([[0.4, 0.7]] if at else []), 'route': route}

    def travel(self, role, body):
        gm, action = role == 'mj', body['action']
        if action == 'propose':
            self.route = {'id': 'route/r', 'status': 'proposed', 'distance_miles': 68, 'day': 0, 'at': 0,
                          'estimate': {'days': 3, 'elapsed_seconds': self.ELAPSED, 'miles_per_day': 24}}
        elif action == 'validate':
            self.route['status'] = 'validated'
        elif action == 'advance':
            at = min(int(self.route['at']) + 1, 3)
            self.clock += int(self.seconds(at) - self.seconds(self.route['at'])) - (3600 if at == 3 and self.leak == 'clock' else 0)
            self.route.update(at=at, day=at, status='arrived' if at == 3 else 'validated')
        elif action == 'halt':
            at = self.route['at'] + body['at']
            self.clock += int(self.seconds(at) - self.seconds(self.route['at']))
            self.route.update(at=at, status='halted', halt_reason=body['reason'],
                              encounter={'source': 'table', 'draw_id': body['draw_id'], 'label': self.label, 'day': 2, 'at': 0.5})
        elif action == 'resume':
            self.route['status'] = 'validated'
            self.route.pop('encounter')
        return self.view(gm)

    def __call__(self, game, role, method, path, body=None, **kw):
        route, _, query = path.partition('?')
        params = dict(p.split('=', 1) for p in query.split('&') if p)
        if route == '/state':
            return {'version': 3, 'map': {'width': 20, 'height': 10, 'world_map': self.world_map}, 'clock': {'seconds': self.clock}}
        if route == '/map':
            self.world_map = body['map']['world_map']
            return {}
        if route == '/world-map':
            return self.atlas(role == 'mj' and params.get('view') != 'tv')
        if route == '/travel':
            return self.travel(role, body) if method == 'POST' else self.view(role == 'mj')
        if route == '/random-tables/draws':
            assert body['table'] == rd.ROADS
            self.label = 'Trois naufrageurs en maraude barrent la route.'
            return {'draw': {'id': 'draw/d', 'result': {'label': self.label}}, 'referral': None}
        if route.startswith('/world-map/places/'):
            assert role == 'mj' and route.endswith('ruine-du-cairn')
            self.ruin = body['state']
            return {'state': body['state']}
        if route == '/notebook' and method == 'POST':
            self.pins.append(dict(body, owner=role))
            return {}
        assert route == '/notebook', path
        return {'items': [p for p in self.pins if (p['owner'] == role if params['scope'] == 'mine' else p['visibility'] == 'group')]}


def world_demo(table):
    ticks = iter(range(10**6))
    d = demo(clock=lambda: next(ticks) / 4)  # un quart de seconde par lecture de l'horloge : une attente vaine finit vite
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'session': 's'}
    d.table = table
    d.events = lambda game, role, after=0: [{'type': 'state.updated', 'payload': {'map': {'world_map': table.world_map}}}]

    class Screen:
        def __init__(self, role):
            self.role = role

        def api(self, method, service, path, body=None):
            veiled = self.role != 'mj' and table.leak != 'image'
            return 200, png(4, 4, lambda x, y: LAND if y else FOG if veiled else NORTH_LAND)
    d.team = {role: Screen(role) for role in ('mj', 'joueur1', 'joueur2')}
    return d


WORLD_STEPS = (rd.check_world_start, rd.check_world_region, rd.check_world_travel, rd.check_world_encounter,
               rd.check_world_ruin, rd.check_world_pin, rd.check_world_secrets)


def play_world(table):
    d, seen = world_demo(table), {}
    for check in WORLD_STEPS:
        try:
            seen[check.__name__] = check(d)
        except rd.Failed as error:
            seen[check.__name__] = 'ÉCHEC ' + str(error)
    return seen, table


def test_le_voyage_de_trois_jours_s_arrete_le_deuxieme_jour_puis_arrive_a_l_heure_estimee():
    seen, table = play_world(WorldTable())
    assert not [s for s in seen.values() if s.startswith('ÉCHEC')], seen
    assert table.world_map == 'world' and table.route['status'] == 'arrived' and table.clock == WorldTable.ELAPSED
    assert 'Trois naufrageurs' in seen['check_world_encounter'] and '(0.45, 0.15)' in seen['check_world_ruin']
    assert table.pins[0]['pin'] == {'map': 'codex:' + rd.BAY_MAP, 'x': 0.45, 'y': 0.2}


@pytest.mark.parametrize('leak, failed', [
    ('lair', {'check_world_start', 'check_world_secrets'}),
    ('draw', {'check_world_encounter'}),
    ('image', {'check_world_start'}),
    ('clock', {'check_world_encounter'}),
])
def test_un_lieu_secret_une_rencontre_une_image_ou_une_horloge_fausse_font_echouer_leur_etape(leak, failed):
    seen, _ = play_world(WorldTable(leak))
    assert {name for name, s in seen.items() if s.startswith('ÉCHEC')} == failed, seen


class DeafTable(WorldTable):
    """La ruine notée entendue par le MJ n'arrive jamais chez les joueurs."""

    def atlas(self, gm):
        ruin, self.ruin = self.ruin, self.ruin if gm else 'secret'
        try:
            return super().atlas(gm)
        finally:
            self.ruin = ruin


def test_la_ruine_jamais_entendue_par_le_joueur_fait_echouer_l_etape():
    with pytest.raises(rd.Failed, match='ruine entendue chez le joueur'):
        rd.check_world_ruin(world_demo(DeafTable()))


# ------------------------------------------------------------------------------------------------ écran salle
class FakeScreenTable:
    """Table vue par l'écran salle : télés à cookie, rattachements, état d'affichage, images publiées au MJ seul.
    `leak` fait fuiter une clé de la vue du MJ (`notes`, `tokens`) vers la télé, `reuse` accepte un code déjà utilisé,
    `amnesia` oublie la télé à sa reconnexion (nouveau code), `blind` cache à la télé tout pion qui n'est pas un héros
    (hors de la vision du groupe)."""

    def __init__(self, leak=None, reuse=False, amnesia=False, blind=False):
        self.leak, self.reuse, self.amnesia, self.blind = leak, reuse, amnesia, blind
        self.state = {'version': 1, 'mode': 'combat', 'screen': {'mode': 'follow', 'content': None, 'zoom': None},
                      'notes': {}, 'tokens': {'token/hero': {'id': 'token/hero', 'source_ref': 'characters:character/hero', 'x': 2, 'y': 4,
                                                 'visibility': 'public'}}}
        self.codes, self.pairings, self.cookies, self.images = {}, {}, 0, []

    def bump(self, **changes):
        self.state.update(changes, version=self.state['version'] + 1)

    def view(self):
        public = {k: v for k, v in self.state.items() if k not in ('notes', 'tokens')}
        public['tokens'] = {k: t for k, t in self.state['tokens'].items() if t['visibility'] == 'public'
                            and not (self.blind and k != 'token/hero')}
        return public | ({self.leak: self.state[self.leak]} if self.leak else {})

    def on_screen(self):
        return (self.state['screen'].get('content') or {}).get('asset_ref') if self.state['screen']['mode'] != 'follow' \
            else None

    def tv(self):
        return FakeTv(self)

    def table(self, game, role, method, path, body=None, accepted=(200, 201), **kw):
        route = path.split('?')[0]
        if (method, route) == ('GET', '/state'):
            return dict(self.state)
        if (method, route) == ('POST', '/tv-pairings'):
            cookie = self.codes.pop(body['code'], None)
            if cookie is None:
                raise rd.Failed('code inconnu : HTTP 404')
            if self.reuse:
                self.codes[body['code']] = cookie
            pairing = f'tv-pairing/p{len(self.pairings)}'
            self.pairings[pairing] = cookie
            return {'id': pairing}
        if (method, route) == ('GET', '/tv-pairings'):
            return {'items': [{'id': p} for p in self.pairings]}
        if method == 'DELETE':
            del self.pairings['tv-pairing/' + route.rsplit('/', 1)[1]]
            return None
        if route == '/presentation/import':
            assert body == rd.PNG and kw['headers'] == {'Content-Type': 'image/png'}
            self.images.append(f'media:asset/0000000{len(self.images)}-0000-0000-0000-000000000000')
            return {'asset_ref': self.images[-1]}
        if route == '/media':
            assert body['visibility'] == 'gm' and body['asset_ref'] in self.images
            return {}
        if route == '/mode':
            self.bump(mode=body['mode'])
        elif route == '/screen':
            self.bump(screen={'content': None, 'zoom': None} | {k: v for k, v in body.items() if k in ('mode', 'content', 'zoom')})
        elif route == '/notes':
            self.bump(notes=body['notes'])
        elif route == '/tokens':
            assert (body['x'], body['y']) == (3, 4)  # à côté du héros
            self.state['tokens']['token/caché'] = {'id': 'token/caché', 'name': body['name'], 'visibility': body['visibility']}
            self.bump()
        elif route == '/tokens/caché':
            self.state['tokens']['token/caché']['visibility'] = body['visibility']
            self.bump()
        else:
            raise AssertionError((method, path))
        return {}

    def member(self, role):
        table = self

        class Member:
            def api(self, method, service, path, body=None, headers=None):
                if method == 'POST' and path.endswith('/tv-pairings'):
                    return (201, {}) if body['code'] in table.codes else (404, {'error': {'code': 'tv_code_unknown'}})
                if method == 'PUT' and path.endswith('/screen'):
                    return 403, {}
                if '/file' in path:
                    return 404, None
                raise AssertionError((role, method, path))
        return Member()


class FakeTv:
    def __init__(self, table, cookie=None):
        self.table, self.cookie, self.origin = table, cookie, 'https://table.x'

    def reconnect(self):
        return FakeTv(self.table, None if self.table.amnesia else self.cookie)

    def open(self):
        return rd.Tele.open(self)

    def call(self, method, path, body=None, headers=None):
        table, route = self.table, path.split('?')[0]
        paired = self.cookie in table.pairings.values()
        if route == '/tv':
            if paired:
                return 303, '', {'Location': '/sessions/s/tv'}
            table.cookies += 1
            self.cookie = self.cookie or f'c{table.cookies}'
            code = 'K7M2Q' + 'ABCDEFGH'[table.cookies]
            table.codes[code] = self.cookie
            return 200, f'<p class="tv-code" aria-label="Code de la télé">{code}</p>', {}
        if route == '/auth/me':
            return 200, {'csrf_token': 'csrf'}, {}
        if not paired:
            return 401, None, {}
        if method == 'PUT' or route.endswith('/tv-pairings'):
            return 403, None, {}
        if route.endswith('/state'):
            return 200, table.view(), {}
        if route.endswith('/tv-lobby'):
            return 200, {'join_url': 'https://hub.x/games/s/seat', 'players': [
                {'name': None, 'role': 'gm'}, {'name': 'Elarion', 'role': 'player'}, {'name': 'Brunhild', 'role': 'player'}]}, {}
        if route.endswith('/qr.svg'):
            return 200, '<svg xmlns="http://www.w3.org/2000/svg"/>', {}
        if route.endswith('/file'):
            return (200 if route.split('/')[-2] == (table.on_screen() or '').split('/')[-1] else 404), None, {}
        return 200, {'items': []}, {}


def screen_demo(table):
    d = demo()
    d.table, d.tele, d.clock = table.table, table.tv, lambda: 0.0
    d.team = {role: table.member(role) for role in ('mj', 'joueur1')}
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'session': 's'}
    return d


def test_l_ecran_salle_s_appaire_se_pilote_se_double_revient_apres_une_coupure_et_ne_montre_aucun_secret():
    table = FakeScreenTable()
    d = screen_demo(table)
    assert '2 joueurs connectés (Elarion, Brunhild)' in rd.check_tv_rally(d)
    assert 'lettre lue par la télé seule' in rd.check_tv_pilot(d)
    assert table.state['mode'] == 'combat' and table.state['screen']['mode'] == 'follow'  # mode de la table rendu
    assert 'même version' in rd.check_tv_two_screens(d)
    assert 'sans nouveau code' in rd.check_tv_network_cut(d)
    assert list(table.pairings) == ['tv-pairing/p0']  # le vidéoprojecteur détaché, la télé gardée
    assert 'télé détachée' in rd.check_tv_secrets(d)
    assert not table.pairings


def test_un_code_de_tele_accepte_deux_fois_fait_echouer_le_ralliement():
    with pytest.raises(rd.Failed, match='code déjà utilisé'):
        rd.check_tv_rally(screen_demo(FakeScreenTable(reuse=True)))


def test_une_tele_qui_redemande_un_code_apres_la_coupure_fait_echouer_l_etape():
    d = screen_demo(FakeScreenTable(amnesia=True))
    rd.check_tv_rally(d), rd.check_tv_pilot(d), rd.check_tv_two_screens(d)
    with pytest.raises(rd.Failed, match='redemande un appairage'):
        rd.check_tv_network_cut(d)


@pytest.mark.parametrize('leak', ['notes', 'tokens'])
def test_une_note_ou_un_pion_cache_du_mj_sur_la_tele_fait_echouer_l_etape(leak):
    d = screen_demo(FakeScreenTable(leak=leak))
    rd.check_tv_rally(d)
    rd.check_tv_pilot(d)
    with pytest.raises(rd.Failed, match='secret du MJ dans état de la télé'):
        rd.check_tv_secrets(d)


def test_un_pion_hors_de_la_vue_de_la_tele_ne_prouve_rien_et_fait_echouer_l_etape():
    d = screen_demo(FakeScreenTable(blind=True))
    rd.check_tv_rally(d)
    with pytest.raises(rd.Failed, match='ne prouverait rien'):
        rd.check_tv_secrets(d)


def test_une_etape_d_ecran_sans_ralliement_le_dit():
    with pytest.raises(rd.Failed, match='ralliement a échoué'):
        rd.check_tv_pilot(screen_demo(FakeScreenTable()))


@pytest.mark.parametrize('cookie', ['__Host-rpg-tv', 'rpg-table-dev-tv'])  # préprod, pile locale (TABLE_DEVELOPMENT)
def test_la_tele_ne_garde_que_son_cookie_et_ne_suit_pas_les_redirections(monkeypatch, cookie):
    from email.message import Message
    sent = []

    def answer(status, text, **headers):
        message = Message()
        for name, value in headers.items():
            message[name.replace('_', '-')] = value
        return rd.urllib.error.HTTPError('https://table.x/tv', status, '', message, io.BytesIO(text.encode()))

    answers = [answer(200, '<p class="tv-code" aria-label="Code">ABC234</p>', Set_Cookie=f'{cookie}=v1; Path=/; Secure'),
               answer(303, '', Location='/sessions/s/tv')]

    def open_(request, timeout):
        sent.append(dict(request.header_items()))
        raise answers.pop(0)
    monkeypatch.setattr(rd.urllib.request, 'build_opener', lambda *h: type('O', (), {'open': staticmethod(open_)})())
    tv = rd.Tele('https://table.x')
    assert tv.open() == ('ABC234', None)
    again = tv.reconnect()
    assert again.open() == (None, '/sessions/s/tv')
    assert 'Cookie' not in sent[0] and sent[1]['Cookie'] == f'{cookie}=v1'
    assert not any('Authorization' in h for h in sent)


# ------------------------------------------------------------------------------------------------ rôle observateur
class FakeObserved:
    """Hub et table d'une partie observée (contrats rpg-hub docs/observers.md et rpg-table docs/observers.md), avec des
    défauts à la demande : `leak` (note du MJ dans la WebSocket de l'observateur), `named` (l'opposant dans la liste de
    l'hôte), `unlimited` (pas de plafond), `open_chat` (chat des observateurs lu par un joueur en séance), `obeys`
    (l'observateur jette les dés)."""

    SUBS = {'hote': 'user/h', 'joueur1': 'user/j1', 'joueur2': 'user/j2', 'observateur1': 'user/o1', 'observateur2': 'user/o2'}

    def __init__(self, **faults):
        self.faults, self.rows, self.started, self.ended = faults, [], False, False
        self.state = {'version': 3, 'tokens': {'token/a': {'id': 'token/a', 'x': 1, 'y': 1}}, 'notes': {}}
        self.chat, self.private, self.observer_chat, self.summary_open = [], [], [], False

    # ---- hub ----
    def place(self, ident):
        return next(r for r in self.rows if r['id'].endswith(ident))

    def hub(self, who, method, path, body):
        if path == '/api/v1/games/s/observers' and method == 'POST':
            if len([r for r in self.rows if r['status'] in ('invited', 'admitted')]) >= 5 and not self.faults.get('unlimited'):
                return 409, {'error': {'code': 'conflict', 'details': [{'code': 'observer_limit'}]}}
            row = {'id': f'observer/o{len(self.rows)}', 'code': f'CODE{len(self.rows):08d}', 'user': None, 'status': 'invited',
                   'summary_access': False}
            self.rows.append(row)
            return 201, {**row, 'invite_url': 'https://hub.x/observe/' + row['code']}
        if path == '/api/v1/games/s/observers':
            rows = [r for r in self.rows if r['status'] != 'removed']
            if who == 'hote':
                named = {'opposed_by': 'user/j2'} if self.faults.get('named') else {}
                return 200, {'items': [r | named for r in rows], 'limit': 5}
            return 200, {'items': [{'id': r['id'], 'username': r['user'], 'status': r['status'], 'can_oppose': r['status'] == 'invited'}
                                   for r in rows if r['user']], 'limit': 5}
        if path == '/api/v1/observe':
            row = next(r for r in self.rows if r['code'] == body['code'])
            row['user'] = who
            return 200, {'items': []}
        if path.endswith('/opposition'):
            self.place(path.split('/')[-2])['status'] = 'refused'
            return 200, {'items': []}
        if path.endswith('/summary') and method == 'PUT':
            self.summary_open = body['open']
            return 200, {'items': [{'id': r['id'], 'summary_access': self.summary_open} for r in self.rows]}
        if path.startswith('/api/v1/observing/') and path.endswith('/summary'):
            if not self.summary_open:
                return 403, {'error': {'code': 'forbidden', 'details': [{'code': 'summary_closed'}]}}
            return 200, {'session_ref': None, 'lang': None, 'text': None, 'created_at': None}
        if path == '/api/v1/observing':
            return 200, {'items': [{'id': r['id'], 'status': r['status'],
                                    'table_url': 'https://table.x/sessions/s' if r['status'] == 'admitted' else None}
                                   for r in self.rows if r['user'] == who and r['status'] != 'removed']}
        if method == 'DELETE':
            row = self.place(path.split('/')[-1])
            if row['status'] == 'refused':
                return 409, {'error': {'code': 'conflict', 'details': [{'code': 'observer_refused'}]}}
            row['status'] = 'removed'
            return 200, {'items': []}
        if path.endswith('/limits'):
            return 200, {'items': body['items']}
        return 403, {'error': {'code': 'forbidden'}}

    def start(self, *args):
        self.started = True
        for row in self.rows:
            if row['status'] == 'invited' and row['user']:
                row['status'] = 'admitted'
        return {}

    def admitted(self, who):
        return any(r['user'] == who and r['status'] == 'admitted' for r in self.rows)

    # ---- table ----
    def table(self, game, role, method, path, body=None, accepted=(200, 201), **kw):
        if path == '/state' and method == 'GET':
            return self.state if role == 'hote' else {k: v for k, v in self.state.items() if k != 'notes'}
        if path == '/notes':
            self.state['notes'] = body['notes']
        elif path == '/tokens' and method == 'POST':
            ident = f"token/t{len(self.state['tokens'])}"
            self.state['tokens'][ident] = {'id': ident, **{k: v for k, v in body.items() if k not in ('operation_id', 'expected_version')}}
            return {'token': self.state['tokens'][ident]}
        elif path.startswith('/tokens/'):
            self.state['tokens']['token/' + path.split('/')[-1]].update(visibility=body['visibility'])
        elif path == '/chat':
            (self.private if body.get('to') else self.chat).append(body['text'])
            return {}
        elif path == '/hidden-rolls':
            return {'hidden_roll_id': 'hidden-roll/h1'}
        elif path == '/tv-pairings':
            return {'id': 'tv-pairing/p0'}
        elif path == '/lifecycle':
            return {'version': 9}
        elif path == '/end':
            self.ended = True
        return {'version': self.state['version']} if method != 'DELETE' else None

    def events(self, game, role, after=0):
        return [{'type': 'chat.message', 'payload': {'text': t}} for t in self.chat + (self.private if role == 'joueur1' else [])]

    def tv_view(self):
        tokens = {k: v for k, v in self.state['tokens'].items() if v.get('visibility') != 'gm'}
        return {'version': self.state['version'], 'tokens': tokens}

    def table_rest(self, who, method, path, body):
        if who.startswith('observateur') and not self.admitted(who):
            return 404, {'error': {'code': 'not_found'}}
        if path.endswith('/browser-context'):
            return 200, {'observer': True}
        if path.endswith('/observer-chat'):
            if method == 'POST':
                if self.ended:
                    return 409, {'error': {'code': 'session_ended'}}
                self.observer_chat.append({'text': body['text'], 'actor_sub': self.SUBS[who]})
                return 201, {'seq': 1}
            return 200, {'items': self.observer_chat, 'readable': self.ended}
        if method == 'GET' and any(r in path for r in ('party?view=tv', 'media?view=tv', 'hidden-rolls?view=tv')):
            return 200, {'items': [{'kind': 'requested', 'status': 'open', 'secret': False}]}
        return 403, {'error': {'code': 'forbidden'}}

    # ---- comptes, navigateurs, télé ----
    def member(self, role):
        fake = self

        class Member:
            sub = self.SUBS[role]

            def api(self, method, service, path, body=None, headers=None):
                if service == 'hub':
                    return fake.hub(role, method, path, body)
                if path.endswith('/observer-chat') and (fake.ended or fake.faults.get('open_chat')):
                    return 200, {'items': [{'text': m['text']} for m in fake.observer_chat], 'readable': True}
                return 403, {'error': {'code': 'forbidden', 'details': [{'code': 'observer_chat_closed'}]}}

            def browser(self, method, path, body=None):
                return fake.hub(role, method, path, body)
        return Member()

    def nav(self, role):
        fake = self

        class Nav:
            username = role

            def login(self):
                return self

            def call(self, service, method, path, body=None):
                return fake.hub(role, method, path, body) if service == 'hub' else fake.table_rest(role, method, path, body)

            def enter(self, session):
                return 200 if fake.admitted(role) else 401

            def socket(self, session):
                return FakeSocket(fake, role)
        return Nav()

    def tele(self):
        fake = self

        class Tv:
            origin, cookie = 'https://table.x', 'rpg-table-dev-tv=v'

            def open(self):
                return 'ABC234', None

            def call(self, method, path, body=None, headers=None):
                return 200, {'items': [{'kind': 'requested', 'status': 'open', 'secret': False}]}, {}
        return Tv()


class FakeSocket:
    def __init__(self, world, who, path=None, cookie=None):
        self.world, self.who, self.closed, self.sent, self.seen, self.told = world, who, None, {}, 0, 0

    def send(self, kind, payload):
        rid = f'r{len(self.sent)}'
        self.sent[rid] = kind
        return rid

    def frames(self, seconds=2.0):
        w = self.world
        found = [{'type': 'state.snapshot', 'payload': {'state': w.tv_view()}}] if not self.seen else []
        found += [{'type': 'chat.message', 'payload': {'text': t}} for t in w.chat[self.told:]]
        self.told = len(w.chat)
        if w.faults.get('leak'):
            found.append({'type': 'state.updated', 'payload': {'notes': w.state['notes']}})
        for rid, kind in self.sent.items():
            obeyed = w.faults.get('obeys') and kind == 'roll.request'
            found.append({'type': 'ack' if obeyed else 'error', 'request_id': rid,
                          'payload': {'error': {'code': 'forbidden'}}})
        self.sent, self.seen = {}, self.seen + 1
        return found

    def close(self):
        pass


def observed_demo(monkeypatch, **faults):
    world = FakeObserved(**faults)
    d = demo()
    d.team = {role: world.member(role) for role in FakeObserved.SUBS}
    d.table, d.events, d.tele, d.navigateur = world.table, world.events, world.tele, world.nav
    d.present, d.start_game = (lambda game: None), world.start
    d.games['obs'] = {'gm': 'hote', 'players': ['joueur1', 'joueur2'], 'session': 's', 'campaign': 'campaign/c',
                      'characters': {'joueur1': 'characters:character/1', 'joueur2': 'characters:character/2'},
                      'observers': {}}
    monkeypatch.setattr(rd, 'Prise', lambda origin, path, cookie: FakeSocket(world, 'tv'))
    return d, world


def test_l_observateur_est_admis_ne_voit_que_la_tele_ne_fait_rien_et_son_chat_attend_la_fin_de_la_seance(monkeypatch):
    d, world = observed_demo(monkeypatch)
    assert '6ᵉ invitation refusée (409 observer_limit)' in rd.check_observer_invite(d)
    assert [r['status'] for r in world.rows] == ['admitted', 'refused', 'removed', 'removed', 'removed', 'removed']
    assert 'à l’identique' in rd.check_observer_view(d)
    assert 'l’observateur n’en reçoit rien' in rd.check_observer_secrets(d)
    hidden = [t for t in world.state['tokens'].values() if t.get('name') == {'fr': rd.OBS_HIDDEN}]
    assert [t['visibility'] for t in hidden] == ['gm']  # le pion du MJ est posé public, puis caché
    assert '5 commandes WebSocket refusées' in rd.check_observer_actions(d)
    assert '[403, 200, 403]' in rd.check_observer_summary(d)
    assert 'joueur1 le lit sans le compte' in rd.check_observer_chat(d) and world.ended
    assert 'refus de l’autre gardé (409)' in rd.check_observer_removal(d)
    assert world.rows[0]['status'] == 'removed'


def test_l_opposant_designe_dans_la_liste_de_l_hote_fait_echouer_l_invitation(monkeypatch):
    with pytest.raises(rd.Failed, match='l’opposant est désigné'):
        rd.check_observer_invite(observed_demo(monkeypatch, named=True)[0])


def test_une_sixieme_invitation_acceptee_fait_echouer_l_invitation(monkeypatch):
    with pytest.raises(rd.Failed, match='409 observer_limit attendu'):
        rd.check_observer_invite(observed_demo(monkeypatch, unlimited=True)[0])


def test_une_note_du_mj_chez_l_observateur_fait_echouer_l_etape_des_secrets(monkeypatch):
    d, _ = observed_demo(monkeypatch, leak=True)
    rd.check_observer_invite(d)
    with pytest.raises(rd.Failed, match=r'secret chez l’observateur \(WebSocket\[\d+\] state.updated\) : 1 marqueur'):
        rd.check_observer_secrets(d)


def test_un_jet_accepte_de_l_observateur_fait_echouer_l_etape_des_actions(monkeypatch):
    d, _ = observed_demo(monkeypatch, obeys=True)
    rd.check_observer_invite(d)
    with pytest.raises(rd.Failed, match=r"non refusées : \['roll.request'\]"):
        rd.check_observer_actions(d)


def test_un_chat_des_observateurs_lu_par_un_joueur_en_seance_fait_echouer_l_etape(monkeypatch):
    d, _ = observed_demo(monkeypatch, open_chat=True)
    rd.check_observer_invite(d)
    with pytest.raises(rd.Failed, match='lu par joueur1 pendant la séance'):
        rd.check_observer_chat(d)


def test_un_pion_cache_chez_l_observateur_fait_echouer_l_etape_des_secrets(monkeypatch):
    d, world = observed_demo(monkeypatch)
    rd.check_observer_invite(d)
    world.tv_view = lambda: {'version': 3, 'tokens': world.state['tokens']}  # la visibilité du MJ ignorée
    with pytest.raises(rd.Failed, match='pion caché par le MJ chez l’observateur'):
        rd.check_observer_secrets(d)


def test_un_pion_jamais_vu_public_par_l_observateur_ne_prouve_rien(monkeypatch):
    d, world = observed_demo(monkeypatch)
    rd.check_observer_invite(d)
    world.tv_view = lambda: {'version': 3, 'tokens': {}}
    with pytest.raises(rd.Failed, match='ne prouverait rien'):
        rd.check_observer_secrets(d)


def test_une_etape_d_observateur_sans_admission_le_dit(monkeypatch):
    with pytest.raises(rd.Failed, match='observateur-invitation a échoué'):
        rd.check_observer_view(observed_demo(monkeypatch)[0])


def test_seul_le_drapeau_secret_d_un_jet_cache_est_public():
    assert rd.key_paths({'items': [{'kind': 'requested', 'status': 'open', 'secret': False}]}, rd.GM_ONLY) == []
    assert rd.key_paths({'walls': [{'secret': False}], 'dc': None}, rd.GM_ONLY) == ['.dc=null', '.walls[0].secret=false']
    assert rd.key_paths({'items': [{'dc': 17}]}, rd.GM_ONLY) == ['.items[0].dc=17']


def test_le_rapport_retire_les_liens_et_codes_d_observateur():
    text = rd.redact('lien https://hub.x/observe/ABCDEFGHJKMN, code ABCD-EFGH-JKMN, salon https://hub.x/join/t')
    assert 'ABCD' not in text and '/observe/' not in text and '/join/' not in text


def test_le_code_d_erreur_vient_du_detail_du_hub_sinon_de_l_enveloppe():
    assert rd.error_code({'error': {'code': 'conflict', 'details': [{'code': 'observer_limit'}]}}) == 'observer_limit'
    assert rd.error_code({'error': {'code': 'forbidden'}}) == 'forbidden'
    assert rd.error_code('texte') is None


# ---- navigateur et WebSocket de la démo (bibliothèque standard) ----
def ws_frame(opcode, data):
    size = len(data)
    head = bytes([0x80 | opcode]) + (bytes([size]) if size < 126 else bytes([126]) + size.to_bytes(2, 'big'))
    return head + data


def unmask(raw):
    """Trames masquées du client, dans l'ordre : [(opcode, données)]."""
    found = []
    while raw:
        size, start = raw[1] & 0x7F, 2
        if size == 126:
            size, start = int.from_bytes(raw[2:4], 'big'), 4
        mask = raw[start:start + 4]
        found.append((raw[0] & 0x0F, bytes(b ^ mask[i % 4] for i, b in enumerate(raw[start + 4:start + 4 + size]))))
        raw = raw[start + 4 + size:]
    return found


def test_la_prise_ouvre_la_websocket_du_navigateur_lit_les_longues_trames_repond_au_ping_et_note_la_fermeture(monkeypatch):
    import socket
    client, server = socket.socketpair()
    monkeypatch.setattr(socket, 'create_connection', lambda address, timeout: client)
    long = json.dumps({'type': 'state.snapshot', 'payload': {'state': {'notes': 'x' * 300}}}).encode()
    server.sendall(b'HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Protocol: rpg-table.v1\r\n\r\n'
                   + ws_frame(1, long) + ws_frame(9, b'p') + ws_frame(8, (1008).to_bytes(2, 'big')))
    prise = rd.Prise('http://table.x:8080', '/api/v1/sessions/s/ws', 'rpg-table-dev=v')
    handshake = server.recv(4096).decode()
    assert handshake.startswith('GET /api/v1/sessions/s/ws HTTP/1.1') and 'Cookie: rpg-table-dev=v' in handshake
    assert 'Origin: http://table.x:8080' in handshake and 'Sec-WebSocket-Protocol: rpg-table.v1' in handshake
    rid = prise.send('resume', {'after_seq': 0})
    frames = prise.frames(1)
    assert frames == [json.loads(long)] and prise.closed == 1008
    prise.close()
    server.settimeout(1)
    sent = b''
    while len(unmask(sent)) < 3:
        sent += server.recv(65536)
    (opcode, data), pong, close = unmask(sent)
    assert opcode == 1 and json.loads(data)['request_id'] == rid and json.loads(data)['type'] == 'resume'
    assert pong == (10, b'p') and close == (8, (1000).to_bytes(2, 'big'))  # pong puis fermeture, masqués
    server.close()


def test_une_websocket_refusee_fait_echouer_l_etape(monkeypatch):
    import socket
    client, server = socket.socketpair()
    monkeypatch.setattr(socket, 'create_connection', lambda address, timeout: client)
    server.sendall(b'HTTP/1.1 403 Forbidden\r\n\r\n')
    with pytest.raises(rd.Failed, match='WebSocket de la table refusée : HTTP 403'):
        rd.Prise('http://table.x', '/ws', '')
    server.close()


def test_le_navigateur_garde_un_pot_par_origine_et_suit_la_connexion_unique(monkeypatch):
    from email.message import Message
    sent = []

    def answer(url, status, text='', cookies=(), location=None):
        message = Message()
        for cookie in cookies:
            message['Set-Cookie'] = cookie
        if location:
            message['Location'] = location
        return rd.urllib.error.HTTPError(url, status, '', message, io.BytesIO(text.encode()))

    answers = [
        answer('h', 200, '{"csrf_token": "c-hub"}', ['hub=h1; Path=/; HttpOnly']),
        answer('t', 303, '', ['login=pending; Path=/'], 'https://hub.x/oauth/authorize?state=s'),
        answer('h', 303, '', [], 'https://table.x/auth/callback?code=k&state=s'),
        answer('t', 303, '', ['table=t1; Path=/', 'login=; Max-Age=0; Path=/'], '/sessions/s'),
        answer('t', 200, '{"csrf_token": "c-table"}'),
    ]

    def open_(request, timeout):
        sent.append((request.full_url, dict(request.header_items())))
        raise answers.pop(0)
    monkeypatch.setattr(rd.urllib.request, 'build_opener', lambda *h: type('O', (), {'open': staticmethod(open_)})())
    nav = rd.Navigateur('https://hub.x', 'https://table.x', 'carol', 'secret-pass').login()
    assert nav.enter('s') == 200
    urls = [url for url, _ in sent]
    assert urls == ['https://hub.x/api/v1/auth/login', 'https://table.x/auth/login?return_to=%2Fsessions%2Fs',
                    'https://hub.x/oauth/authorize?state=s', 'https://table.x/auth/callback?code=k&state=s',
                    'https://table.x/auth/me']
    cookies = [headers.get('Cookie') for _, headers in sent]
    assert cookies == [None, None, 'hub=h1', 'login=pending', 'table=t1']  # jamais le cookie du hub à la table
    assert nav.csrf == {'hub': 'c-hub', 'table': 'c-table'} and nav.jars['https://table.x'] == {'table': 't1'}
    assert not any('Authorization' in headers for _, headers in sent)

    # Lien de « Mes parties » (YVE-559) : la session de la table sert l'autre partie, rien ne passe par le hub.
    sent.clear()
    answers.extend([answer('t', 200, '<div id="root"></div>'), answer('t', 200, '{"csrf_token": "c-table"}'),
                    answer('t', 200, '{"presence_ready": true}')])
    assert nav.visit('u') == (200, True)
    assert [url for url, _ in sent] == ['https://table.x/sessions/u', 'https://table.x/auth/me',
                                        'https://table.x/api/v1/sessions/u/browser-context']
    assert {headers.get('Cookie') for _, headers in sent} == {'table=t1'}


# ------------------------------------------------------------------------------------------------ musique générée
def music_wav(seconds=121, rate=8000, cut=False):
    """Boucle WAV 16 bits mono : sinusoïde d'un nombre entier de périodes (jointure continue), ou coupée en plein cycle."""
    import io
    import math
    import wave
    count = seconds * rate - (rate // 7 if cut else 0)
    frames = b''.join(int(8000 * math.sin(2 * math.pi * 100 * i / rate)).to_bytes(2, 'little', signed=True)
                      for i in range(count))
    out = io.BytesIO()
    with wave.open(out, 'wb') as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(frames)
    return out.getvalue()


class FakeMusicCodex:
    """Bibliothèque musicale d'un univers (rpg-codex docs/music.md) : demandes, versions générées, choix du créateur."""

    def __init__(self, status=202, generate=True):
        self.status, self.generate, self.tracks, self.requests, self.wav = status, generate, [], [], music_wav()
        self.calls = []  # journal du PC de calcul simulé

    def api(self, method, service, path, body=None, headers=None):
        if method == 'GET':  # univers déjà semé (mise en place du passage)
            return 200, {'id': 'universe/cote-des-brumes'}
        assert (method, service) == ('POST', 'codex') and path.endswith('/music/requests'), path
        if self.status != 202:
            return self.status, {'error': {'code': {503: 'service_unavailable', 409: 'conflict'}.get(self.status, 'forbidden')}}
        request = {'id': f'music-request/{len(self.requests)}', 'status': 'pending'}
        self.requests.append(request)
        if self.generate:
            self.tracks += [{'id': f'music/{request["id"][-1]}{v}', 'request_id': request['id'], 'version': v,
                             'status': 'to_review', 'model': 'ace-step-1.5-turbo', 'revision': 1,
                             'license': {'source': 'ACE-Step 1.5', 'license': 'MIT'}} for v in (1, 2)]
        return 202, request

    def call(self, role, method, service, path, body=None, what=None, **kw):
        if path.endswith('/file'):
            return self.wav
        if path.endswith('/decision'):
            ident = 'music/' + path.split('/music/')[1].split('/')[0]
            kept = next(t for t in self.tracks if t['id'] == ident)
            for track in self.tracks:
                if track['request_id'] == kept['request_id'] and track['status'] == 'to_review':
                    track['status'] = 'rejected'
            kept['status'] = body['status']
            return kept
        shown = [t for t in self.tracks if 'include_rejected' in path or t['status'] != 'rejected']
        return {'items': shown, 'requests': [r for r in self.requests if not any(t['request_id'] == r['id']
                                                                               for t in self.tracks)]}


def music_demo(codex, music_pc=True):
    d = demo(music_pc=(lambda: codex.calls) if music_pc else None)
    d.slugs, d.team, d.call = {'mj': 'cote-des-brumes'}, {'mj': codex}, codex.call
    return d


def test_le_createur_ecoute_les_versions_et_garde_la_deuxieme():
    codex = FakeMusicCodex()
    d = music_demo(codex)
    observed = rd.check_music_listen(d)
    assert 'deuxième gardée' in observed and '121 s' in observed and 'MIT' in observed
    assert {t['version']: t['status'] for t in codex.tracks} == {1: 'rejected', 2: 'kept'}
    assert d.games['musique']['kept'] == 'music/02'
    codex.wav = music_wav(seconds=60)
    codex.tracks.clear()
    with pytest.raises(rd.Failed, match='60 s au lieu de 2 à 3 min'):
        rd.check_music_listen(music_demo(codex))


def test_sans_pc_de_calcul_la_musique_est_a_cocher_a_la_main_en_preprod():
    """Préprod sans PC de calcul : étapes « manuel », jamais échouées ; sur la pile locale (PC simulé), échouées."""
    d = music_demo(FakeMusicCodex(status=503), music_pc=False)
    with pytest.raises(rd.Manual, match='PC de calcul absent'):
        rd.check_music_listen(d)
    with pytest.raises(rd.Manual, match='aucun morceau gardé'):
        rd.check_music_console(d)
    with pytest.raises(rd.Manual, match='pas encore générées'):
        rd.check_music_listen(music_demo(FakeMusicCodex(generate=False), music_pc=False))
    with pytest.raises(rd.Failed, match='HTTP 503'):
        rd.check_music_listen(music_demo(FakeMusicCodex(status=503)))
    with pytest.raises(rd.Failed, match='HTTP 403'):  # une autre réponse est une panne, même en préprod
        rd.check_music_listen(music_demo(FakeMusicCodex(status=403), music_pc=False))
    assert 'file pleine' in str(pytest.raises(rd.Manual, rd.check_music_listen,
                                              music_demo(FakeMusicCodex(status=409), music_pc=False)).value)
    d = music_demo(FakeMusicCodex(status=503), music_pc=False)
    d.run_steps([s for s in STEPS if s['id'] == 'musique-generee-ecoute'], {'musique-generee': True})
    assert d.results[0]['status'] == 'manuel' and 'PC de calcul absent' in d.results[0]['observed']


def test_pendant_la_partie_la_nouvelle_demande_attend():
    codex = FakeMusicCodex(generate=False)
    d = music_demo(codex)
    assert 'toujours en attente' in rd.check_music_during_game(d)
    codex.generate = True
    with pytest.raises(rd.Failed, match='pendant la partie'):
        rd.check_music_during_game(d)
    codex.generate, codex.tracks = False, []  # job commencé mais pas fini : seul le journal du PC le voit
    d.sleep = lambda s: codex.calls.append({'at': 0, 'seed': 1, 'prompt': 'x'})
    with pytest.raises(rd.Failed, match='PC de calcul a généré'):
        rd.check_music_during_game(d)


def test_le_morceau_garde_joue_en_boucle_sans_coupure_au_pupitre():
    d = demo()
    d.games.update(musique={'kept': 'music/02', 'rejected': ['music/01']}, mj={'gm': 'mj', 'players': ['joueur1']})
    sent, offered, state = [], [{'id': 'music/02', 'status': 'kept'}], {'mode': 'narration', 'ambiance': {}}
    wav = {'raw': music_wav()}

    def table(game, role, method, path, body=None, **kw):
        if path == '/ambiance/universe-music':
            return {'items': offered}
        if path == '/ambiance/universe-music/02':  # sans « music/ », comme le lecteur de la table
            return wav['raw']
        return state
    d.table = table

    def gm_write(game, method, path, body):
        sent.append((path, body))
        if 'track' in body:
            state['ambiance'] = {'track': body['track']}
    d.gm_write = gm_write
    observed = rd.check_music_console(d)
    assert 'boucle de 121 s' in observed and 'mode narration' in observed
    assert sent[0] == ('/ambiance/audio', {'track': 'music/02'}) and sent[-1] == ('/mode', {'mode': 'narration'})
    wav['raw'] = music_wav(cut=True)
    with pytest.raises(rd.Failed, match='jointure de la boucle'):
        rd.check_music_console(d)
    wav['raw'] = music_wav().replace(music_wav()[44:], bytes(len(music_wav()) - 44))  # bords silencieux
    with pytest.raises(rd.Failed, match='silence à la jointure'):
        rd.check_music_console(d)
    wav['raw'] = music_wav()
    offered.append({'id': 'music/01', 'status': 'to_review'})
    with pytest.raises(rd.Failed, match='pupitre'):
        rd.check_music_console(d)


# ------------------------------------------------------------------------------------------------ chat vocal
class FakeVoice:
    """Chat vocal de la table (contrat rpg-table docs/voice-chat.md), avec des défauts à la demande : `broadcast` (une
    trame `voice.signal` remise à tous), `anyone_mutes` (un joueur coupe un autre), `quiet` (l'état de connexion
    n'est pas annoncé), `secret` (le secret du relais dans `voice.joined`), `transcription` (réponse de la
    retranscription), `leak` (le message dit à la voix chez joueur2)."""

    def __init__(self, **faults):
        self.faults, self.sockets, self.peers, self.chat, self.spoken = faults, [], {}, [], []
        self.detached = False

    def listing(self):
        return [{'peer_id': p, 'kind': v['kind'], 'subject': v['subject'], 'quality': v['quality'], 'muted': v['muted']}
                for p, v in self.peers.items()]

    def announce(self):
        for sock in self.sockets:
            if sock.peer:
                sock.inbox.append({'type': 'voice.peers', 'payload': {'peers': self.listing()}})

    def command(self, sock, rid, kind, payload):
        def ack(body=None):
            sock.inbox.append({'type': 'ack', 'request_id': rid, 'payload': body or {}})

        def refuse(code):
            sock.inbox.append({'type': 'error', 'request_id': rid, 'payload': {'error': {'code': code}}})
        if kind == 'resume':
            return
        if kind == 'voice.join':
            sock.peer = f'peer-{len(self.peers)}-{sock.who}'
            self.peers[sock.peer] = {'kind': sock.kind, 'subject': None if sock.kind == 'tv' else 'user/' + sock.who,
                                     'quality': 'ok', 'muted': False}
            server = {'urls': ['turn:turn.x:3478?transport=udp'], 'username': f'9999999999:{sock.peer}', 'credential': 'c2ln'}
            if self.faults.get('secret'):
                server['secret'] = 's'
            sock.inbox.append({'type': 'voice.joined', 'payload': {'peer_id': sock.peer, 'ice_servers': [server],
                                                                   'peers': self.listing()}})
            ack({'peer_id': sock.peer})
            self.announce()
        elif kind == 'voice.leave':
            self.peers.pop(sock.peer, None)
            sock.peer = None
            ack()
            self.announce()
        elif kind == 'voice.signal':
            for other in self.sockets:
                if other.peer and (other.peer == payload['to'] or self.faults.get('broadcast') and other is not sock):
                    other.inbox.append({'type': 'voice.signal', 'payload': {'from': sock.peer, **{
                        k: v for k, v in payload.items() if k != 'to'}}})
        elif kind == 'voice.mute':
            if sock.kind != 'gm' and not self.faults.get('anyone_mutes'):
                return refuse('forbidden')
            self.peers[payload['peer_id']]['muted'] = payload['muted']
            ack()
            self.announce()
        elif kind == 'voice.quality':
            self.peers[sock.peer]['quality'] = payload['state']
            ack()
            if not self.faults.get('quiet'):
                self.announce()

    def socket(self, who, kind):
        world = self

        class Socket:
            def __init__(self):
                self.who, self.kind, self.peer, self.inbox = who, kind, None, []
                world.sockets.append(self)

            def send(self, kind_, payload):
                rid = f'r{id(payload)}'
                world.command(self, rid, kind_, payload)
                return rid

            def frames(self, seconds=2.0):
                found, self.inbox = self.inbox, []
                return found

            def close(self):
                world.peers.pop(self.peer, None)
        return Socket()

    def table(self, game, role, method, path, body=None, accepted=(200, 201), **kw):
        if method == 'DELETE':
            self.detached = True
            return None
        if path == '/chat':
            for sock in self.sockets:
                if sock.kind == 'gm':
                    sock.inbox.append({'type': 'chat.message', 'payload': {'text': body['text']}})
            return {}
        return {'id': 'tv-pairing/p0'}

    def events(self, game, role, after=0):
        mine = role == 'joueur1' or self.faults.get('leak')
        return [{'event_id': 'event/e1', 'type': 'chat.message', 'payload': {'to': 'gm', 'spoken': True, 'text': t}}
                for t in self.spoken if mine]

    def member(self, role):
        world = self

        class Member:
            def api(self, method, service, path, body=None, headers=None):
                status, value = world.faults.get('transcription', (200, None))
                if status != 200:
                    return status, value
                if not world.spoken:
                    world.spoken.append('Je fouille discrètement la poche du garde.')
                return 200, {'operation_id': body['operation_id'], 'event_id': 'event/e1', 'seq': 4, 'text': world.spoken[0]}
        return Member()

    def nav(self, role):
        world = self

        class Nav:
            username = role

            def login(self):
                return self

            def enter(self, session):
                return 200

            def join(self, session):
                return not world.faults.get('absent')

            def socket(self, session):
                return world.socket(role, 'gm' if role == 'mj' else 'player')
        return Nav()


def voice_demo(monkeypatch, **faults):
    world = FakeVoice(**faults)
    d = demo()
    d.team = {role: world.member(role) for role in ('mj', 'joueur1', 'joueur2')}
    d.table, d.events, d.navigateur = world.table, world.events, world.nav

    class Tv:
        origin, cookie = 'https://table.x', 'rpg-table-dev-tv=v'

        def open(self):
            return 'ABC234', None
    d.tele = Tv
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'session': 's'}
    d.games['ia'] = {'gm': 'hote', 'players': ['joueur1', 'joueur2'], 'session': 'a'}
    monkeypatch.setattr(rd, 'Prise', lambda origin, path, cookie: world.socket('tele', 'tv'))
    return d, world


def test_le_salon_et_deux_joueurs_entrent_et_la_signalisation_ne_va_qu_a_son_destinataire(monkeypatch):
    d, world = voice_demo(monkeypatch)
    observed = rd.check_voice_room(d)
    assert '4 participants annoncés' in observed and '4 identifiants de relais signés' in observed
    assert 'n’arrive qu’au MJ' in observed
    for fault, message in (('broadcast', 'joueur2 reçoit la signalisation'), ('secret', 'reçoit un secret du relais'),
                           ('absent', 'sans présence à la partie')):
        d, world = voice_demo(monkeypatch, **{fault: True})
        with pytest.raises(rd.Failed, match=message):
            rd.check_voice_room(d)
        assert world.detached and world.peers == {} and 'voice' not in d.games['mj']  # rien ne reste rattaché
    d, world = voice_demo(monkeypatch)
    d.navigateur = lambda role: (_ for _ in ()).throw(OSError('réseau coupé'))  # pas une Failed : nettoyé aussi
    with pytest.raises(OSError):
        rd.check_voice_room(d)
    assert world.detached


def test_le_mj_coupe_un_micro_que_tous_voient_et_un_joueur_ne_coupe_personne(monkeypatch):
    d, world = voice_demo(monkeypatch)
    rd.check_voice_room(d)
    assert 'joueur1 ne peut couper personne' in rd.check_voice_mute(d)
    assert not any(p['muted'] for p in world.peers.values())  # parole rendue
    d, _ = voice_demo(monkeypatch, anyone_mutes=True)
    rd.check_voice_room(d)
    with pytest.raises(rd.Failed, match='joueur1 coupe joueur2 : accepté'):
        rd.check_voice_mute(d)


def test_une_connexion_trop_faible_passe_a_l_ecrit_et_les_autres_le_voient(monkeypatch):
    d, world = voice_demo(monkeypatch)
    rd.check_voice_room(d)
    assert 'nouveau pair à l’état ok' in rd.check_voice_fallback(d)
    assert world.peers == {}  # chacun est sorti, la télé détachée
    d, _ = voice_demo(monkeypatch, quiet=True)
    rd.check_voice_room(d)
    with pytest.raises(rd.Failed, match='repli vu par mj'):
        rd.check_voice_fallback(d)


def test_le_prive_dit_au_mj_ia_devient_un_message_ecrit_ou_reste_a_verifier_a_la_main(monkeypatch):
    d, _ = voice_demo(monkeypatch)
    assert 'marqué « dit à la voix »' in rd.check_voice_ai(d)
    d, _ = voice_demo(monkeypatch, leak=True)
    with pytest.raises(rd.Failed, match='joueur2 reçoit le message privé'):
        rd.check_voice_ai(d)
    for answer in ((503, {'error': {'code': 'transcription_unavailable'}}), (422, {'error': {'code': 'transcription_empty'}})):
        d, _ = voice_demo(monkeypatch, transcription=answer)
        with pytest.raises(rd.Manual, match=answer[1]['error']['code']):
            rd.check_voice_ai(d)
    d, _ = voice_demo(monkeypatch, transcription=(422, {'error': {'code': 'transcription_rejected'}}))
    with pytest.raises(rd.Failed, match='HTTP 422'):
        rd.check_voice_ai(d)
    with pytest.raises(rd.Manual, match='à l’écoute'):
        rd.check_voice_listen(d)


# ------------------------------------------------------------------------------------------------ transcription de séance
class FakeRecording:
    """Transcription de séance de la table (contrat rpg-table docs/session-transcription.md) ; `lax` : un morceau accepté
    avant l'accord de tous ; `sticky` : le refus n'efface rien chez rpg-media ; `open` : transcriptions lisibles d'un joueur."""

    def __init__(self, lax=False, sticky=False, open=False):
        self.lax, self.sticky, self.open = lax, sticky, open
        self.requested, self.answers, self.pieces, self.media = False, {}, [], []

    def state(self):
        if not self.requested:
            return 'off'
        if False in self.answers.values():
            return 'refused'
        return 'on' if all(self.answers.get(r) for r in ('joueur1', 'joueur2')) else 'asking'

    def member(self, role):
        world = self

        class Member:
            def api(self, method, service, path, body=None, headers=None):
                if path.endswith('/recording'):
                    return 200, {'state': world.state()}
                if path.endswith('/recording/request'):
                    world.requested = True
                    return 200, {'state': world.state()}
                if path.endswith('/recording/consent'):
                    world.answers[role] = body['accept']
                    if world.state() == 'on' and not world.media:
                        world.media.append({'session_ref': 'hub:session/m', 'status': 'recording'})
                    if world.state() == 'refused' and not world.sticky:
                        world.media.clear()
                    return 200, {'state': world.state()}
                if path.endswith('/recording/pieces'):
                    if world.state() != 'on' and not world.lax:
                        return 409, {'error': {'code': 'recording_off'}}
                    world.pieces.append((role, body))
                    return 200, {}
                if path.endswith('/recording/transcripts'):
                    if role != 'mj' and not world.open:
                        return 403, {'error': {'code': 'forbidden'}}
                    return 200, {'items': list(world.media)}
                return 200, {}
        return Member()


def recording_demo(**faults):
    world = FakeRecording(**faults)
    d = demo()
    d.team = {role: world.member(role) for role in ('mj', 'joueur1', 'joueur2')}
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'session': 'm', 'characters': {}}
    return d, world


def test_la_seance_n_est_enregistree_qu_avec_l_accord_de_tous_et_un_refus_efface_tout():
    d, world = recording_demo()
    assert 'un refus efface tout' in rd.check_session_recording(d)
    assert [role for role, _ in world.pieces] == ['joueur1'] and world.answers == {'joueur1': True, 'joueur2': False}
    assert world.media == []  # jamais un enregistrement laissé derrière la démo
    for faults, message in (({'lax': True}, 'sans l’accord de joueur2'), ({'sticky': True}, 'encore chez rpg-media'),
                            ({'open': True}, 'lisibles d’un joueur')):
        d, world = recording_demo(**faults)
        with pytest.raises(rd.Failed, match=message):
            rd.check_session_recording(d)
        assert world.answers.get('joueur2') is False and (world.media == [] or faults.get('sticky'))  # refus toujours joué
    with pytest.raises(rd.Manual, match='Transcriptions des séances'):
        rd.check_session_recording_night(d)


# ------------------------------------------------------------------------------------------------ saisie vocale
class FakeDictation:
    """Dictée de la table (contrat rpg-table docs/saisie-vocale.md) : `answer` (statut et corps de la transcription),
    `slow` (secondes passées), `leak` (audio dans les événements), `lax` (accord glissé dans la dictée accepté)."""

    def __init__(self, answer=None, slow=0.0, leak=False, lax=False, slow_once=False):
        self.answer = answer or (200, {'text': "Je demande au tavernier s'il a vu passer Corentin.", 'lang': 'fr',
                                       'provider': 'local-whisper', 'model': 'large-v3-turbo (simulé)', 'external': False})
        self.slow, self.leak, self.lax, self.now, self.notes, self.consents = slow, leak, lax, 0.0, [], {}
        self.slow_once, self.dictations, self.fail_once = slow_once, 0, set()

    def member(self, role):
        world = self

        class Member:
            def api(self, method, service, path, body=None, headers=None):
                if path.endswith('/notebook'):
                    world.notes.append((role, body))
                    return 201, {'id': 'entry/1'}
                if path.endswith('/transcription/consent'):
                    if not isinstance(body.get('external'), bool):
                        return 422, {'error': {'code': 'validation_error'}}
                    if (role, body['external']) in world.fail_once:
                        world.fail_once.discard((role, body['external']))
                        return 500, {'error': {'code': 'internal_error'}}
                    world.consents[(path.split('/')[4], role)] = body['external']
                    return 200, {'external': body['external']}
                if path.endswith('/transcription'):
                    if 'external_consent' in body and not world.lax:
                        return 422, {'error': {'code': 'validation_error'}}
                    world.dictations += 1
                    world.now += 2.5 if world.slow_once and world.dictations == 1 else world.slow
                    return world.answer
                return 200, {}
        return Member()


def dictation_demo(local=False, **faults):
    world = FakeDictation(**faults)
    d = demo(clock=lambda: world.now, **({'music_pc': lambda: []} if local else {}))
    d.team = {role: world.member(role) for role in ('hote', 'joueur1', 'joueur2')}
    d.games['ia'] = {'gm': 'hote', 'players': ['joueur1', 'joueur2'], 'session': 'a', 'characters': {}}
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'session': 'm', 'characters': {}}
    d.events = lambda game, role, after=0: [{'type': 'chat.message', 'payload': {'text': 'UklGRiQ' if world.leak else 'ok'}}]
    return d, world


def test_la_phrase_dictee_revient_vite_avec_le_nom_connu_et_part_au_mj_ia_comme_un_texte_tape(monkeypatch):
    d, world = dictation_demo(slow=0.8)
    observed = rd.check_dictation_name(d)
    assert '« Je demande au tavernier s\'il a vu passer Corentin. » en 0.80 s' in observed
    assert world.notes[0][0] == 'joueur1' and world.notes[0][1]['kind'] == 'npc' and world.notes[0][1]['title'] == 'Corentin'
    sent = []
    monkeypatch.setattr(rd, 'ai_action', lambda d, role, text: sent.append((role, text)) or ('completed', ['…']))
    assert 'reçu par le MJ IA comme une action écrite' in rd.check_dictation_ai(d)
    assert sent == [('joueur1', "Je demande au tavernier s'il a vu passer Corentin. Discrètement.")]
    d, world = dictation_demo(slow=0.5, slow_once=True)  # la première phrase a traîné : une deuxième
    assert 'en 0.50 s' in rd.check_dictation_name(d) and world.dictations == 2
    for faults, message in (({'slow': 2.5}, 'revenue en 2.50 s'), ({'local': True, 'answer': (503, {'error': {
                                'code': 'transcription_unavailable'}})}, 'avec le PC de calcul simulé'), ({'leak': True}, 'audio est gardé'),
                            ({'answer': (200, {'text': 'Je demande s’il a vu passer Corantin.', 'model': 'x (simulé)',
                                               'external': False})}, 'mal orthographié'),
                            ({'answer': (200, {'text': 'Corentin', 'model': 'x', 'external': True})}, 'extérieur sans accord'),
                            ({'answer': (422, {'error': {'code': 'transcription_rejected'}})}, 'HTTP 422')):
        d, _ = dictation_demo(**faults)
        with pytest.raises(rd.Failed, match=message):
            rd.check_dictation_name(d)


def test_sans_pc_ou_avec_le_vrai_whisper_sur_un_bip_la_dictee_est_a_verifier_a_la_main():
    for answer, message in (((503, {'error': {'code': 'transcription_unavailable'}}), 'transcription_unavailable'),
                            ((200, {'text': '', 'model': 'large-v3-turbo', 'external': False}), 'bip de la démo'),
                            # Le vrai Whisper recopie l'invite (le vocabulaire) sur le bip : pas une voix entendue.
                            ((200, {'text': 'Corentin.', 'model': 'large-v3-turbo', 'external': False}), 'bip de la démo')):
        d, _ = dictation_demo(answer=answer, slow=2.5)
        with pytest.raises(rd.Manual, match=message):
            rd.check_dictation_name(d)
        with pytest.raises(rd.Manual, match='saisie-vocale-nom-propre'):
            rd.check_dictation_ai(d)
    with pytest.raises(rd.Manual, match='Corentin'):
        rd.check_dictation_listen(d)


def test_seule_la_table_garde_l_accord_du_secours_et_l_ecran_ne_peut_pas_le_glisser():
    d, world = dictation_demo()
    assert 'gardé par la table' in rd.check_dictation_fallback(d)
    # Sur la séance au MJ humain, jamais celle au MJ IA où l'avertissement se vérifie à la main ; l'accord de joueur1
    # retiré après la vérification.
    assert world.consents == {('m', 'joueur2'): False, ('m', 'joueur1'): False}
    d, world = dictation_demo()
    world.fail_once = {('joueur1', False)}  # le retrait de l'accord échoue une fois
    with pytest.raises(rd.Failed):
        rd.check_dictation_fallback(d)
    assert world.consents[('m', 'joueur1')] is False  # accord retiré même quand la vérification échoue
    d, _ = dictation_demo(lax=True)
    with pytest.raises(rd.Failed, match='accord glissé'):
        rd.check_dictation_fallback(d)


# ------------------------------------------------------------------------------------------------ dessin et pointeur
class FakeDrawing:
    """Dessin et pointeur partagé de la table (contrat rpg-table docs/drawing.md), avec des défauts à la demande : `slow`
    (le pointage arrive en 200 ms), `slow_tv` (sur la télé seulement), `slow_stroke` (le tracé en cours), `fog_leak` (pointage accepté sous le brouillard), `tells` (refus différent sur une
    case occupée), `leak_private` (dessin privé envoyé à tous), `no_expire` (l'éphémère reste), `no_clear` (« Tout
    effacer » oublie les épinglés), `no_cut` (dessin coupé sans effet), `ai_silent` (le MJ IA ne lit pas le plan),
    `refused_broadcast` (trait refusé sous le brouillard mais diffusé aux autres), `stroke_spike` (un seul tracé en
    retard), `late_ready` (instantané et session.ready au deuxième relevé), `catching_up` (l'écran du MJ reçoit son
    instantané puis l'historique de la partie, rejoué pendant trois relevés : il n'est dans la salle, et ne reçoit les
    images en direct, qu'après ; son `pong` vient après l'historique). Une connexion non lue pendant un tour du MJ IA est
    fermée (uvicorn : ping sans réponse)."""
    COLORS = {'joueur1': '#e07a5f', 'joueur2': '#3d85c6', 'mj': '#9b59b6'}
    GWEN = (16, 3)

    def __init__(self, **faults):
        self.faults, self.sockets, self.drawings, self.enabled, self.detached = faults, [], {}, True, 0
        self.present, self.placed, self.reads, self.strokes = set(), False, [], 0

    @staticmethod
    def fogged(x, y):
        return not (0 <= x < 12 and 3 <= y < 7)

    def visible(self, item, who, kind):
        if item['visibility'] == 'private' and not self.faults.get('leak_private'):
            return who == item['author']
        return True

    def send_to(self, item, kind_, payload):
        for sock in self.sockets:
            if self.visible(item, sock.who, sock.kind):
                sock.inbox.append({'type': kind_, 'payload': payload})

    def public(self, ident):
        item = self.drawings[ident]
        body = {'drawing_id': ident, 'author_sub': 'user/' + item['author'], 'color': self.COLORS[item['author']],
                'shape': item['shape'], 'points': item['points'], 'pinned': item['pinned'], 'visibility': item['visibility']}
        return body if item['pinned'] else body | {'expires_in_ms': 8000}

    def command(self, sock, rid, kind, payload):
        def ack(body=None):
            sock.inbox.append({'type': 'ack', 'request_id': rid, 'payload': body or {}})

        def refuse(code):
            sock.inbox.append({'type': 'error', 'request_id': rid, 'payload': {'error': {'code': code}}})
        if kind == 'ping':
            sock.pong = rid
            return sock.catch_up(0)
        if kind == 'resume':
            pinned = [self.public(i) for i, v in self.drawings.items() if v['pinned'] and self.visible(v, sock.who, sock.kind)]
            sock.inbox.append({'type': 'session.ready', 'payload': {} if sock.kind == 'tv' else {
                'drawing_color': self.COLORS[sock.who]}})
            sock.inbox.append({'type': 'state.snapshot', 'payload': {'state': {'drawings': pinned}}})
            return
        player = sock.kind == 'player'
        if kind in ('pointer.show', 'drawing.stroke', 'drawing.create') and player:
            if not self.enabled and not self.faults.get('no_cut'):
                return refuse('drawing_disabled')
            cells = [(int(p['x']), int(p['y'])) for p in (payload.get('points') or [payload])]
            if any(self.fogged(*c) for c in cells) and not self.faults.get('fog_leak'):
                if self.faults.get('refused_broadcast') and kind == 'drawing.create':
                    for other in self.sockets:
                        if other is not sock:
                            other.inbox.append({'type': 'drawing.created', 'payload': dict(payload)})
                return refuse('hidden_token' if self.faults.get('tells') and self.GWEN in cells else 'hidden_area')
        if kind.startswith('drawing.') and 'drawing_id' in payload:
            try:
                uuid.UUID(payload['drawing_id'])
            except ValueError:
                return refuse('validation_error')
        if kind == 'pointer.show':
            for other in [o for o in self.sockets if o.lag == 0]:
                other.inbox.append({'type': 'pointer.shown', 'payload': {
                    'author_sub': 'user/' + sock.who, 'color': self.COLORS[sock.who], 'x': payload['x'], 'y': payload['y']}})
        elif kind == 'drawing.stroke':
            self.strokes += 1
            for other in self.sockets:
                if other is not sock and other.lag == 0:
                    other.inbox.append({'type': 'drawing.stroke', 'payload': {**payload, 'author_sub': 'user/' + sock.who}})
        elif kind == 'drawing.create':
            if payload.get('visibility') == 'private' and player:
                return refuse('forbidden')
            ident = payload['drawing_id']
            self.drawings[ident] = {'author': sock.who, 'shape': payload['shape'], 'points': payload['points'],
                                    'pinned': bool(payload.get('pinned')), 'alive': True,
                                    'visibility': payload.get('visibility', 'shared')}
            ack({'drawing': self.public(ident)})
            self.send_to(self.drawings[ident], 'drawing.pinned' if payload.get('pinned') else 'drawing.created',
                         self.public(ident))
        elif kind == 'drawing.pin':
            item = self.drawings.get(payload['drawing_id'])
            if not item or not item['alive']:
                return refuse('drawing_not_found')
            item['pinned'] = True
            ack({'drawing': self.public(payload['drawing_id'])})
            self.send_to(item, 'drawing.pinned', self.public(payload['drawing_id']))
        elif kind == 'drawing.show':
            if sock.kind != 'gm':
                return refuse('forbidden')
            item = self.drawings[payload['drawing_id']]
            item['visibility'] = 'shared'
            ack({'drawing': self.public(payload['drawing_id'])})
            self.send_to(item, 'drawing.pinned', self.public(payload['drawing_id']))
        elif kind == 'drawing.delete':
            if self.drawings.pop(payload['drawing_id'], None) is None:
                return refuse('drawing_not_found')
            ack({'drawing_id': payload['drawing_id']})
        elif kind == 'drawing.clear':
            if not self.faults.get('no_clear'):
                self.drawings.clear()
            ack()
            for other in self.sockets:
                other.inbox.append({'type': 'drawings.cleared', 'payload': {}})

    def tick(self, seconds):
        if not self.faults.get('no_expire'):
            for item in self.drawings.values():
                item['alive'] = item['alive'] and item['pinned']

    def socket(self, who, kind):
        world = self

        class Socket:
            def __init__(self):
                self.who, self.kind, self.inbox, self.closed = who, kind, [], None
                self.lag, self.pong = 3 if world.faults.get('catching_up') and who == 'mj' else 0, None
                world.sockets.append(self)

            def catch_up(self, reads):
                """L'historique rejoué avance de `reads` relevés ; le `pong` attendu part une fois l'écran dans la salle."""
                self.lag = max(0, self.lag - reads)
                if self.lag == 0 and self.pong and world.faults.get('catching_up') == 'drop' and who == 'mj':
                    self.closed, self.pong = 1013, None  # file pleine côté table pendant le rejeu
                if self.lag == 0 and self.pong:
                    self.inbox.append({'type': 'pong', 'request_id': self.pong, 'payload': {}})
                    self.pong = None

            def send(self, kind_, payload):
                rid = f'r{len(world.sockets)}-{id(payload)}'
                world.command(self, rid, kind_, payload)
                return rid

            def frames(self, seconds=2.0):
                world.reads.append(self)
                if world.faults.get('late_ready') and world.reads.count(self) == 1:
                    return []
                self.catch_up(1)
                found, self.inbox = self.inbox, []
                kinds = {f['type'] for f in found}
                if ('pointer.shown' in kinds and (world.faults.get('slow') or world.faults.get('slow_tv') and self.kind == 'tv')
                        or 'drawing.stroke' in kinds and (world.faults.get('slow_stroke')
                                                          or world.faults.get('stroke_spike') and world.strokes == 1)):
                    import time
                    time.sleep(0.2)
                return found

            def close(self):
                world.sockets.remove(self)
        return Socket()

    def table(self, game, role, method, path, body=None, accepted=(200, 201), **kw):
        if path == '/state':
            return {'version': 3, 'fog': {'enabled': True, 'revealed': [{'x': 0, 'y': 3, 'w': 12, 'h': 4}]},
                    'map': {'width': 20, 'height': 10},
                    'tokens': [{'source_ref': 'codex:' + rd.GWEN, 'x': self.GWEN[0], 'y': self.GWEN[1]}] + (
                        [] if self.faults.get('no_token') and not self.placed else
                        [{'id': 'token/5d0c5e1a-0000-4000-8000-000000000001', 'source_ref': 'characters:character/1', 'x': 1, 'y': 4}])}
        if path == '/tokens':
            if game not in self.present:  # la table refuse le pion d'un joueur que le hub ne voit plus (90 s)
                raise rd.Failed('POST table /tokens : HTTP 422 (validation_error)')
            self.placed = True
            return {'operation_id': body['operation_id'], 'event_id': 'event/1', 'version': 4, 'seq': 9}  # un reçu, sans le pion
        if path.startswith('/tokens/') and method == 'DELETE':
            if self.faults.get('stuck_token'):
                raise rd.Failed('DELETE table /tokens : HTTP 409 (version_conflict)')
            assert path == '/tokens/5d0c5e1a-0000-4000-8000-000000000001'
            self.placed = 'removed'
            return None
        if path.startswith('/drawings'):
            kind = 'tv' if 'view=tv' in path else 'gm' if role == 'mj' else 'player'
            return {'items': [self.public(i) for i, v in self.drawings.items()
                              if v['pinned'] and self.visible(v, role, kind) and (kind != 'tv' or v['visibility'] == 'shared'
                                                                                 or self.faults.get('leak_private'))]}
        if path == '/player-drawing':
            self.enabled = body['enabled']
            return {}
        if method == 'DELETE':
            self.detached += 1
            return None
        return {'id': 'tv-pairing/p0'}

    def ai_action(self, d, role, text, game='ia'):
        plan = [v for v in self.drawings.values() if v['pinned']]
        if self.faults.get('ai_silent') or not plan:
            return 'completed', ['Les regards se tournent vers Brunhild.']
        end = plan[0]['points'][-1]
        for sock in self.sockets:
            sock.inbox.append({'type': 'pointer.shown', 'payload': {'author_sub': 'service/gm-agents', 'x': end['x'], 'y': end['y']}})
        import time
        reads, until = len(self.reads), time.monotonic() + 1  # un tour long : l'écran du joueur doit être servi pendant
        while len(self.reads) == reads and time.monotonic() < until:
            time.sleep(0.01)
        for sock in self.sockets:
            if len(self.reads) == reads:  # ping sans réponse : uvicorn ferme la connexion (1011)
                sock.inbox, sock.closed = [], 1011
        return 'completed', ['Brunhild agit sans hésiter. Brunhild suit le plan épinglé sur la carte par joueur1 : une flèche.']

    def nav(self, role):
        world = self

        class Nav:
            username, inside = role, None

            def login(self):
                return self

            def enter(self, session):
                self.inside = session  # la session de la table suit la dernière partie ouverte
                return 200

            def join(self, session):
                return True

            def socket(self, session):
                if session != self.inside:
                    raise rd.Failed('WebSocket de la table refusée : HTTP 403')
                sock = world.socket(role, 'gm' if role == 'mj' else 'player')
                sock.send('resume', {'after_seq': 0})
                return sock
        return Nav()


def drawing_demo(monkeypatch, **faults):
    world = FakeDrawing(**faults)
    d = rd.Demo({}, DEMO, 7, slugs={}, prepare=lambda: None, sleep=world.tick)
    d.team = {role: type('M', (), {'sub': 'user/' + role})() for role in ('mj', 'joueur1', 'joueur2')}
    d.table, d.navigateur = world.table, world.nav

    class Tv:
        origin, cookie = 'https://table.x', 'rpg-table-dev-tv=v'

        def open(self):
            return 'ABC234', None

        def call(self, method, path, body=None, headers=None):
            return 200, world.table('mj', 'tele', 'GET', '/drawings?view=tv'), {}
    d.tele, d.present = Tv, world.present.add
    d.games['mj'] = {'gm': 'mj', 'players': ['joueur1', 'joueur2'], 'session': 's'}
    d.games['ia'] = {'gm': 'hote', 'players': ['joueur1', 'joueur2'], 'session': 'a',
                     'characters': {'joueur1': 'characters:character/1'}}
    monkeypatch.setattr(rd, 'Prise', lambda origin, path, cookie: world.socket('tele', 'tv'))
    monkeypatch.setattr(rd, 'ai_action', world.ai_action)
    return d, world


def test_le_pointage_et_la_fleche_arrivent_chez_tous_dans_sa_couleur_puis_la_fleche_s_efface(monkeypatch):
    d, world = drawing_demo(monkeypatch)
    observed = rd.check_drawing_live(d)
    assert 'trois couleurs distinctes' in observed and 'drawing_not_found' in observed
    assert world.sockets == [] and world.detached == 1  # écrans fermés, télé détachée
    for fault, message in (('slow', 'pointage chez .* \\(médiane de 5\\)'), ('slow_tv', 'pointage chez tele'),
                           ('slow_stroke', 'tracé en cours de joueur1 chez .* \\(médiane de 5\\)'),
                           ('no_expire', 'accepté \\(drawing_not_found attendu\\)')):
        d, world = drawing_demo(monkeypatch, **{fault: True})
        with pytest.raises(rd.Failed, match=message):
            rd.check_drawing_live(d)
        assert world.sockets == [] and world.detached == 1
    d, world = drawing_demo(monkeypatch, stroke_spike=True)  # un seul pic ne fait pas échouer : médiane de 5 tracés
    assert 'tracés en cours reçus en' in rd.check_drawing_live(d) and world.strokes == 5
    d, _ = drawing_demo(monkeypatch, late_ready=True)  # NAS chargé : l'instantané n'est pas là au premier relevé
    assert 'trois couleurs distinctes' in rd.check_drawing_live(d)
    # YVE-499 : l'écran du MJ a son instantané mais rejoue encore l'historique ; on attend qu'il soit dans la salle.
    d, world = drawing_demo(monkeypatch, catching_up=True)
    assert 'trois couleurs distinctes' in rd.check_drawing_live(d) and world.sockets == []
    d, world = drawing_demo(monkeypatch, catching_up='drop')
    with pytest.raises(rd.Failed, match=r'écran de mj : connexion fermée \(1013\) pendant le rejeu'):
        rd.check_drawing_live(d)
    assert world.sockets == [] and world.detached == 1


def test_les_echecs_du_dessin_ne_recopient_ni_auteur_ni_session(monkeypatch):
    d, world = drawing_demo(monkeypatch)
    command = world.command

    def wrong_color(sock, rid, kind, payload):  # le pointage arrive sans la couleur de son auteur
        command(sock, rid, kind, payload)
        for frame in [f for other in world.sockets for f in other.inbox if f['type'] == 'pointer.shown']:
            frame['payload']['color'] = '#000000'
    world.command = wrong_color
    with pytest.raises(rd.Failed, match='sans sa couleur') as failed:
        rd.check_drawing_live(d)
    d, world = drawing_demo(monkeypatch)
    world.public = lambda ident, public=world.public: {**public(ident), 'pinned': False, 'session_id': 'session/s'}
    with pytest.raises(rd.Failed, match='sans rester à joueur1') as plan:
        rd.check_drawing_plan(d)
    for message in (str(failed.value), str(plan.value)):
        assert 'user/' not in message and 'session/' not in message


def test_un_navigateur_qui_n_a_pas_pu_rejoindre_entre_a_nouveau(monkeypatch):
    d, world = drawing_demo(monkeypatch)
    rd.drawing_navs(d, 'mj', ['joueur1'])
    nav = d.drawing_navs['joueur1']
    nav.join = lambda session: False
    with pytest.raises(rd.Failed, match='Rejoindre la session'):
        rd.drawing_navs(d, 'ia', ['joueur1'])
    entered = []
    nav.enter = lambda session: entered.append(session) or 200
    nav.join = lambda session: True
    rd.drawing_navs(d, 'mj', ['joueur1'])
    assert entered == ['s']  # la session de la table a suivi la partie ia : il entre à nouveau à la partie mj


def test_le_plan_epingle_reste_et_le_mj_ia_le_lit_pointe_et_le_cite(monkeypatch):
    d, _ = drawing_demo(monkeypatch)
    assert 'trois couleurs distinctes' in rd.check_drawing_live(d)
    assert 'le MJ IA lit le plan, pointe en (9.5, 3.5)' in rd.check_drawing_plan(d)
    assert 'même refus' in rd.check_drawing_fog(d)  # de retour à la partie au MJ humain : chacun y entre à nouveau
    d, _ = drawing_demo(monkeypatch, ai_silent=True)
    with pytest.raises(rd.Failed, match='pointage du MJ IA'):
        rd.check_drawing_plan(d)
    d, world = drawing_demo(monkeypatch, no_token=True)  # démo complète : le pion est posé après plus de 90 s sans présence
    assert 'pointe en (9.5, 3.5)' in rd.check_drawing_plan(d)
    assert world.placed == 'removed' and world.drawings == {}  # plan et pion retirés de la partie ia en fin de passage
    d, world = drawing_demo(monkeypatch, no_token=True, ai_silent=True)
    with pytest.raises(rd.Failed, match='pointage du MJ IA'):
        rd.check_drawing_plan(d)
    assert world.placed == 'removed' and world.drawings == {} and world.sockets == []  # rangé même après un échec
    d, _ = drawing_demo(monkeypatch, no_token=True, ai_silent=True, stuck_token=True)
    with pytest.raises(rd.Failed, match='pointage du MJ IA'):  # l'échec du tour, pas celui du rangement
        rd.check_drawing_plan(d)
    d, _ = drawing_demo(monkeypatch, no_token=True, stuck_token=True)
    with pytest.raises(rd.Failed, match='HTTP 409'):  # un rangement raté ne passe pas sous silence
        rd.check_drawing_plan(d)
    d, _ = drawing_demo(monkeypatch, no_expire=True)  # le plan n'a besoin que d'un épinglé : l'éphémère n'y est pas testé
    assert 'toujours là après 8 s' in rd.check_drawing_plan(d)


def test_rien_ne_se_pointe_ni_ne_se_dessine_sous_le_brouillard_et_le_refus_ne_trahit_rien(monkeypatch):
    d, _ = drawing_demo(monkeypatch)
    assert 'même refus (hidden_area' in rd.check_drawing_fog(d)
    for fault, message in (('fog_leak', 'case de Gwen : accepté'), ('tells', 'hidden_token \\(hidden_area attendu\\)'),
                           ('refused_broadcast', 'pointage ou trait refusé reçu par : \\[.joueur2., .tele.\\]')):
        d, world = drawing_demo(monkeypatch, **{fault: True})
        with pytest.raises(rd.Failed, match=message):
            rd.check_drawing_fog(d)
        assert world.sockets == []


def test_le_dessin_prive_du_mj_ne_va_chez_aucun_joueur_ni_la_tele_jusqu_a_ce_qu_il_le_montre(monkeypatch):
    d, _ = drawing_demo(monkeypatch)
    assert '« Montrer au groupe »' in rd.check_drawing_private(d)
    d, _ = drawing_demo(monkeypatch, leak_private=True)
    with pytest.raises(rd.Failed, match='dessin privé du MJ chez : .*joueur1.*GET /drawings de joueur1.*instantané de joueur1.*instantané de la télé'):
        rd.check_drawing_private(d)


def test_le_mj_efface_tout_et_coupe_le_dessin_des_joueurs_puis_le_rouvre(monkeypatch):
    d, world = drawing_demo(monkeypatch)
    assert 'drawing_disabled' in rd.check_drawing_control(d)
    assert world.enabled and world.drawings == {}
    d, world = drawing_demo(monkeypatch, no_clear=True)
    with pytest.raises(rd.Failed, match='dessins restés après « Tout effacer »'):  # le privé du MJ compris
        rd.check_drawing_control(d)
    d, world = drawing_demo(monkeypatch, no_cut=True)
    with pytest.raises(rd.Failed, match='dessin coupé : accepté \\(aucun refus en 5 s'):
        rd.check_drawing_control(d)
    assert world.enabled  # rouvert même après l'échec
    with pytest.raises(rd.Manual, match='390 px'):
        rd.check_drawing_touch(d)


# ------------------------------------------------------------------------------------------------ portrait animé (ID-14)
def animated_demo(animated):
    d = demo()
    said = []

    def table(game, role, method, path, body=None, **kw):
        npc = {'id': rd.CORENTIN, 'portrait': True, 'voice': 'line' if body.get('key') else 'narrator'}
        if body.get('key') and animated or not body.get('key') and animated == 'toujours':
            npc['animated'] = True
        said.append({'seq': len(said) + 1, 'type': 'narration.published', 'payload': {'npc': npc}})
        return {}
    d.table = table
    d.events = lambda game, role, after=0: [e for e in said if e['seq'] > after]
    return d


def test_portrait_anime_verifie_sur_la_reponse_de_la_table():
    assert 'animé' in rd.check_npc_animated(animated_demo(True))
    with pytest.raises(rd.Manual):  # pas encore de nuit, ou pas de PC de calcul (préprod)
        rd.check_npc_animated(animated_demo(False))
    with pytest.raises(rd.Failed):  # une réplique improvisée n'est jamais animée
        rd.check_npc_animated(animated_demo('toujours'))


# ------------------------------------------------------------------------------------------------ accès rapide (lot 7)
class QuickWorld:
    """Hub, table et navigateur de joueur1 simulés pour le passage accès rapide : horloge avancée par les ouvertures de
    table par la connexion unique (`open` s), les liens suivis dans la table déjà ouverte (`link` s), « Rejoindre la
    session » (`join` s), les changements de vue (`view` s) et l'attente des trames. Défauts au choix : `cache` (paquet de la
    table sans cache), `timing_error` (mesure refusée), `lost_view` (vue jamais reçue), `player_status` (panneau lu par un
    joueur), `preload` (la porte envoie la narration de l'embuscade), `uncorrected` (la scène jouée ignore la correction),
    `changed_to_player` (`upcoming.changed` chez joueur1), `missing_game` (une partie absente de « Mes parties »),
    `snapshot_leak` (la réplique de Gwen dans l'instantané d'un écran de joueur1), `unprepared` (l'embuscade jamais prête),
    `deaf` (une table affichée qui ne sert aucune commande), `slow_launch` (l'embuscade diffusée tout de suite, la réponse
    au MJ `slow_launch` s plus tard)."""

    def __init__(self, open=1.0, view=0.2, cache='public, max-age=300', timing_error=False, lost_view=False,
                 player_status=403, preload=False, uncorrected=False, changed_to_player=False, missing_game=False,
                 snapshot_leak=False, unprepared=False, deaf=False, slow_launch=0, late_leak=False, link=0.3, join=0.0):
        self.clock, self.open, self.view, self.cache = 0.0, open, view, cache
        self.link, self.join, self.visited, self.joined = link, join, [], []
        self.timing_error, self.lost_view, self.player_status = timing_error, lost_view, player_status
        self.preload, self.uncorrected, self.changed_to_player, self.missing_game = preload, uncorrected, changed_to_player, missing_game
        self.mode, self.current, self.events, self.sockets, self.timings, self.entered = 'combat', None, [], {}, [], []
        self.paused, self.resumed, self.snapshot_leak, self.unprepared, self.deaf = False, [], snapshot_leak, unprepared, deaf
        self.slow_launch, self.late_leak = slow_launch, late_leak
        self.items = [
            {'id': 'prepared/l-embuscade-narration-1', 'kind': 'narration', 'key': 'main', 'text': "Des silhouettes surgissent."},
            {'id': 'prepared/l-embuscade-image-2', 'kind': 'image', 'key': 'encounter/naufrageurs', 'text': ''},
            {'id': 'prepared/l-embuscade-npc-line-3', 'kind': 'npc_line', 'key': 'npc/gwen#1', 'npc_id': rd.GWEN,
             'text': 'Personne ne « passe » ! "Jamais".\nFuyez.'}]  # guillemets et saut de ligne : échappés en JSON
        self.status = {i['id']: 'prepared' for i in self.items}

    def push(self, who, frame):
        for sock in self.sockets.get(who, []):
            if sock.closed is None:
                sock.queue.append(frame)

    def emit(self, kind, **payload):
        stamp = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
        self.events.append({'seq': len(self.events) + 1, 'type': kind, 'created_at': stamp, 'payload': payload})

    def panel(self):
        return {'scene_id': self.current, 'items': [i | {'scene_id': rd.AMBUSH_SCENE, 'distance': 1, 'ready': not self.unprepared,
                                                          'status': self.status[i['id']]} for i in self.items]}

    def table(self, game, role, method, path, body=None, **kw):
        story = self.items[0]
        if (method, path) == ('GET', '/state'):
            return {'mode': self.mode, 'version': 4}
        if (method, path) == ('POST', '/mode') and self.paused:
            raise rd.Failed('vue : HTTP 409 (session_paused)')
        if (method, path) == ('POST', '/mode'):
            self.clock += self.view
            self.mode = body['mode']
            if not self.lost_view:
                self.push('joueur1', {'type': 'state.updated', 'payload': {'state': {'mode': self.mode}}})
            return {}
        if (method, path) == ('GET', '/scenes'):
            return {'current': self.current}
        if (method, path) == ('GET', '/scenes/stage'):
            return {'scene_id': self.current}
        if path == '/scenes/la-porte/launch':
            self.current = rd.DOOR_SCENE
            self.emit('scene.stage', title='La porte', preload=story['text'] if self.preload else None)
            return {}
        if path.startswith('/scenes/upcoming?'):
            return self.panel()
        if path in ('/scenes/upcoming/validate', '/scenes/upcoming/correct'):
            if path.endswith('correct'):
                self.corrected = body['text']
                if not self.uncorrected:
                    story['text'] = body['text']
            self.status[body['element_id']] = 'validated' if path.endswith('validate') else 'corrected'
            for who in ('mj', 'joueur1') if self.changed_to_player else ('mj',):
                self.push(who, {'type': 'upcoming.changed', 'payload': {}})
            return {'status': self.status[body['element_id']]}
        if path == '/scenes/l-embuscade/launch':
            self.current = rd.AMBUSH_SCENE
            self.emit('scene.stage', title="L'embuscade")
            self.emit('narration.published', text=story['text'], prepared={'element_id': story['id']})
            for event in self.events[-2:]:
                self.push('joueur1', event)
            self.status[story['id']] = 'appeared'
            if self.slow_launch:  # la réponse attend encore (préchargement) une fois l'écran de joueur1 servi
                deadline = time.monotonic() + 5
                while any(sock.queue for sock in self.sockets['joueur1']) and time.monotonic() < deadline:
                    time.sleep(0.001)
                if self.late_leak:  # trame envoyée à tort à joueur1 après le décor, avant la réponse au MJ
                    self.push('joueur1', {'type': 'upcoming.changed', 'payload': {}})
                self.clock += self.slow_launch
            return {}
        raise AssertionError(path)


class QuickSocket:
    def __init__(self, world, who):
        leak = world.items[2]['text'] if world.snapshot_leak and who == 'joueur1' else None
        self.world, self.queue, self.closed = world, [{'type': 'session.ready'}, {'type': 'state.snapshot', 'payload': {
            'line': leak}}], None
        world.sockets.setdefault(who, []).append(self)

    def frames(self, seconds=2.0):
        time.sleep(0.001)  # laisse avancer une requête faite dans un autre fil (lancement de l'embuscade)
        self.world.clock += seconds
        found, self.queue = self.queue, []
        return found

    def send(self, kind, payload):
        rid = str(uuid.uuid4())
        if kind == 'timing':
            self.world.timings.append(payload)
            if self.world.timing_error:
                self.queue.append({'type': 'error', 'payload': {'code': 'validation_error'}})
        if kind == 'ping' and not self.world.deaf:
            self.queue.append({'type': 'pong', 'request_id': rid})
        return rid

    def close(self):
        self.closed = 1000


class QuickNav:
    origins = {'hub': 'https://hub', 'table': 'https://table'}

    def __init__(self, world, role='joueur1'):
        self.world, self.role, self.after, self.present = world, role, [], set()

    def call(self, service, method, path, body=None):
        games = [('s-mj', 'human')] + ([] if self.world.missing_game else [('s-ia', 'ai')])
        if path == '/api/v1/games/current':
            return 200, {'items': [{'session_id': f'session/{s}', 'resume_url': f'https://table/sessions/{s}'} for s, _ in games]}
        assert path == '/api/v1/me/games'
        return 200, {'items': [{'session_id': f'session/{s}', 'url': f'/sessions/{s}', 'your_turn': False} for s, _ in games]}

    def raw(self, method, url, body=None, headers=None):
        return 200, '', {'Cache-Control': self.world.cache}

    def enter(self, session):
        self.world.clock += self.world.open
        self.world.entered.append(session)
        self.present = set()  # nouvelle session de la table : les présences de l'ancienne sont perdues
        return 200

    def visit(self, session):
        self.world.clock += self.world.link
        self.world.visited.append(session)
        return 200, session in self.present

    def join(self, session):
        self.world.clock += self.world.join
        self.world.joined.append(session)
        self.present.add(session)
        return True

    def socket(self, session, after=0):
        self.after.append(after)
        return QuickSocket(self.world, self.role)


def quick_demo(monkeypatch, **faults):
    world = QuickWorld(**faults)
    d = demo(clock=lambda: world.clock)
    d.games = {'mj': {'gm': 'mj', 'session': 's-mj', 'slug': 'cote', 'campaign': 'campaign/c', 'players': ['joueur1']},
               'ia': {'gm': 'hote', 'session': 's-ia'}}
    d.table, d.prepare = world.table, lambda owners: {}
    d.call = lambda role, method, service, path, body=None, **kw: {'items': [
        {'session_id': 'session/s-mj', 'paused': world.paused}]}
    d.present = lambda game: None

    def start_paused(game, path, body=None):
        world.resumed.append(path)
        world.paused = False
        return 200, {'paused': False}
    d.start_paused = start_paused
    d.events = lambda game, role, after=0: [e for e in world.events if e['seq'] > after]
    d.team = {'joueur1': type('Member', (), {'api': lambda self, *a: (world.player_status, {})})(),
              'mj': type('Member', (), {'api': lambda self, *a: (200, {})})()}
    world.navs = {role: QuickNav(world, role) for role in ('mj', 'joueur1')}
    monkeypatch.setattr(rd, 'drawing_navs', lambda d, game, roles: {role: world.navs[role] for role in roles})
    return d, world


def test_reprendre_ouvre_la_table_en_moins_de_3_s_et_envoie_la_mesure_a_la_page_sante(monkeypatch):
    d, world = quick_demo(monkeypatch, open=1.2)
    assert 'table ouverte en 1.22 s' in rd.check_quick_resume(d)  # lecture de l'instantané comprise
    assert world.timings == [{'kind': 'table_open', 'duration_ms': 1220}]
    assert world.entered == ['s-mj', 's-ia', 's-mj', 's-ia', 's-mj']  # de l'autre partie à celle-ci, trois fois
    assert set(world.navs['joueur1'].after) == {0}  # chaque ouverture repart de 0, comme le navigateur
    for faults, message in (({'open': 3.4}, 'table ouverte en 3.42 s .*3 s au plus ; essais 3.42, 3.42, 3.42 s \\(connexion unique 3.40 s \\(max 3.40\\)'),
                            ({'cache': 'no-store'}, 'paquet de la table sans cache'),
                            ({'timing_error': True}, 'mesure table_open refusée'),
                            ({'deaf': True}, 'affichée en 1.01 s, mais aucune commande servie 10 s plus tard')):
        d, _ = quick_demo(monkeypatch, **faults)
        with pytest.raises(rd.Failed, match=message):
            rd.check_quick_resume(d)


def test_mes_parties_change_de_partie_en_moins_de_2_s(monkeypatch):
    d, world = quick_demo(monkeypatch, open=0.9, join=1.2)  # ancienne mesure : 2,12 s par changement, au-dessus de 2 s
    rd.check_quick_resume(d)
    joined = len(world.joined)
    # Lien de « Mes parties » dans la table ouverte, comme le navigateur (YVE-559) : la session de la table est gardée,
    # aucune connexion unique ; seule la première visite de la partie au MJ IA dans ce navigateur la rejoint.
    assert 'changement de partie en 0.32 s (médiane de 6' in rd.check_quick_switch(d)
    assert world.entered[-1] == 's-mj' and len(world.entered) == 5
    assert world.visited == ['s-ia', 's-mj'] * 3 and world.joined[joined:] == ['s-ia']
    assert world.visited[-1] == 's-mj' and d.drawing_games['joueur1'] == 'mj'  # le passage continue à la partie au MJ humain
    for faults, message in (({'link': 2.3}, 'changement de partie en 2.32 s .*\\(page et contexte 2.30 s'),
                            ({'missing_game': True}, '« Mes parties » sans la partie ia')):
        d, _ = quick_demo(monkeypatch, **faults)
        with pytest.raises(rd.Failed, match=message):
            rd.check_quick_switch(d)


def test_chaque_vue_arrive_au_joueur_en_moins_d_une_seconde_puis_la_table_revient_a_sa_vue(monkeypatch):
    d, world = quick_demo(monkeypatch)
    assert 'vues narration, exploration puis combat reçues' in rd.check_quick_view(d)
    assert world.mode == 'combat' and world.timings[-1]['kind'] == 'view_switch'
    for faults, message in (({'view': 1.5}, 'changement de vue en 1.5. s'), ({'lost_view': True}, 'jamais reçue')):
        d, _ = quick_demo(monkeypatch, **faults)
        with pytest.raises(rd.Failed, match=message):
            rd.check_quick_view(d)


def play_door(d):
    return rd.check_quick_upcoming(d), rd.check_quick_door(d), rd.check_quick_secrets(d)


def test_l_embuscade_prete_corrigee_dans_a_venir_arrive_sans_attente_et_rien_avant_la_porte(monkeypatch):
    d, world = quick_demo(monkeypatch)
    upcoming, door, secrets = play_door(d)
    assert 'narration corrigée' in upcoming and '(403)' in upcoming
    assert 'narration corrigée par le MJ' in door and world.current == rd.AMBUSH_SCENE
    assert 'jamais reçus par joueur1 avant la porte' in secrets
    assert world.corrected.startswith('Des silhouettes surgissent. (Corrigé à la table, recette ')
    assert world.navs['mj'].after == [1]  # écran du MJ déjà ouvert : repris au dernier événement (la porte)
    assert world.navs['joueur1'].after == [0, 0]  # écran de joueur1 ouvert avant la porte, puis écran neuf inspecté
    assert all(sock.closed for socks in world.sockets.values() for sock in socks)
    d, world = quick_demo(monkeypatch)
    world.items[0]['text'] += ' (Corrigé à la table, recette 0123abcd.)'  # correction d'une exécution précédente
    rd.check_quick_upcoming(d)
    assert world.corrected.count('Corrigé') == 1


def test_un_joueur_qui_lit_le_panneau_ou_recoit_l_embuscade_avant_la_porte_fait_echouer(monkeypatch):
    d, _ = quick_demo(monkeypatch, player_status=200)
    with pytest.raises(rd.Failed, match="'joueur1': \\(200, 200\\)"):
        rd.check_quick_upcoming(d)
    d, _ = quick_demo(monkeypatch, preload=True)
    rd.check_quick_upcoming(d), rd.check_quick_door(d)
    with pytest.raises(rd.Failed, match='reçu par joueur1 avant la porte : \\[.Des silhouettes'):
        rd.check_quick_secrets(d)
    d, _ = quick_demo(monkeypatch, changed_to_player=True)
    rd.check_quick_upcoming(d), rd.check_quick_door(d)
    with pytest.raises(rd.Failed, match="upcoming.changed"):
        rd.check_quick_secrets(d)


def test_l_embuscade_est_chronometree_a_l_ecran_de_joueur1_pas_a_la_reponse_du_mj(monkeypatch):
    """YVE-512 : la table répondait au MJ après 7,9 s (préchargement) ; l'écran de joueur1 n'était lu qu'après, et l'étape
    échouait sans l'avoir regardé. Il est lu pendant le lancement : c'est l'arrivée de la scène qui compte."""
    d, world = quick_demo(monkeypatch, slow_launch=8)
    rd.check_quick_upcoming(d)
    assert 'embuscade affichée à l’écran de joueur1 en 0.' in rd.check_quick_door(d)
    assert world.clock > 8  # la réponse du MJ est bien attendue avant la suite
    # Ce qui arrive à joueur1 après le décor, jusqu'à la réponse au MJ, compte encore pour les fuites.
    d, world = quick_demo(monkeypatch, slow_launch=8, late_leak=True)
    rd.check_quick_upcoming(d), rd.check_quick_door(d)
    with pytest.raises(rd.Failed, match='upcoming.changed'):
        rd.check_quick_secrets(d)


def test_une_porte_sans_la_correction_ou_sans_temoin_ne_passe_pas(monkeypatch):
    d, _ = quick_demo(monkeypatch, uncorrected=True)
    with pytest.raises(rd.Failed, match='panneau après validation et correction'):
        rd.check_quick_upcoming(d)
    d, world = quick_demo(monkeypatch)
    rd.check_quick_upcoming(d)
    world.uncorrected, world.items[0]['text'] = True, 'Des silhouettes surgissent.'
    with pytest.raises(rd.Failed, match='sans la correction du MJ'):
        rd.check_quick_door(d)
    d, _ = quick_demo(monkeypatch)
    with pytest.raises(rd.Failed, match='pas de témoin'):
        rd.check_quick_secrets(d)
    with pytest.raises(rd.Manual, match='téléphone milieu de gamme'):
        rd.check_quick_phone(d)


def test_la_partie_au_mj_humain_mise_en_pause_par_l_observateur_est_reprise_avant_le_passage(monkeypatch):
    d, world = quick_demo(monkeypatch)
    world.paused = True  # pile locale : l'hôte, qui a lancé la partie de l'observateur, est aussi le MJ
    rd.check_quick_view(d)
    assert world.resumed == ['/api/v1/games/s-mj/resume']
    rd.check_quick_view(d)
    assert len(world.resumed) == 1  # en cours : rien à reprendre


def test_les_scenes_de_l_acces_rapide_n_ecrasent_pas_la_porte_des_murs():
    """La porte de la scène (`scene/la-porte`) n'est pas la porte des murs du passage vision (`porte-du-phare`)."""
    assert rd.vision_walls('closed')[1]['id'] == rd.DOOR == 'porte-du-phare'
    assert (rd.DOOR_SCENE, rd.AMBUSH_SCENE) == ('scene/la-porte', 'scene/l-embuscade')


def test_une_replique_de_gwen_dans_l_instantane_d_un_ecran_neuf_est_une_fuite_meme_echappee(monkeypatch):
    d, _ = quick_demo(monkeypatch, snapshot_leak=True)
    rd.check_quick_upcoming(d), rd.check_quick_door(d)
    with pytest.raises(rd.Failed, match='reçu par joueur1 avant la porte : \\[.Personne ne « passe »'):
        rd.check_quick_secrets(d)
    assert rd.leaked(['a "b"\nc'], [{'payload': 'a "b"\nc'}]) == ['a "b"\nc']


def test_une_embuscade_jamais_prete_fait_echouer_les_etapes_sans_interrompre_la_demo(monkeypatch):
    d, world = quick_demo(monkeypatch, unprepared=True)
    for check in (rd.check_quick_upcoming, rd.check_quick_door, rd.check_quick_secrets):
        with pytest.raises(rd.Failed, match='prêtes dans « À venir » : rien après 240 s'):
            check(d)
    assert world.sockets['joueur1'][0].closed and len(world.sockets['joueur1']) == 1  # une seule attente, écran fermé


def test_un_ecran_de_joueur1_ferme_par_la_table_avant_la_porte_ne_laisse_pas_passer_les_fuites(monkeypatch):
    d, world = quick_demo(monkeypatch)
    rd.check_quick_upcoming(d)
    world.sockets['joueur1'][0].closed = 1006
    with pytest.raises(rd.Failed, match='fermé par la table avant la porte'):
        rd.check_quick_door(d)
    with pytest.raises(rd.Failed, match='pas de témoin'):
        rd.check_quick_secrets(d)


# ------------------------------------------------------------------------------------------------ systèmes de règles (lot 5)
SF_MODULE = {'available': True, 'per_turn': [{'id': 'action', 'count': 3, 'label': 'Action'},
                                              {'id': 'reaction', 'count': 1, 'label': 'Réaction'}],
             'modes': [{'id': 'normal'}], 'degrees': [{'id': d} for d in ('critical_failure', 'failure', 'success', 'critical_success')],
             'saves': [{'id': 'fortitude', 'label': 'Vigueur'}, {'id': 'reflex', 'label': 'Réflexes'}, {'id': 'will', 'label': 'Volonté'}]}
DND_MODULE = {'available': True, 'per_turn': [{'id': 'action', 'count': 1, 'label': 'Action'}, {'id': 'bonus', 'count': 1, 'label': 'Action bonus'},
                                              {'id': 'reaction', 'count': 1, 'label': 'Réaction'}],
              'modes': [{'id': 'normal'}, {'id': 'advantage'}, {'id': 'disadvantage'}],
              'degrees': [{'id': 'failure'}, {'id': 'success'}], 'saves': []}


class SystemsPlatform:
    """Hub, rpg-rules et tables des deux campagnes (Starfinder `s-sf`, 5e `s-mj`) du passage systemes-de-regles.
    `broken` : ce que la plateforme ferait de travers (règle de la 5e en Starfinder, système modifiable, etc.)."""

    def __init__(self, broken=()):
        self.broken, self.calls, self.conditions, self.combat = set(broken), [], [], None

    def member(self, role):
        platform = self

        class Member:
            def api(self, method, service, path, body=None, headers=None):
                platform.calls.append((role, method, service, path, body))
                return platform.answer(role, method, service, path, body)

            def forget(self):
                pass
        return Member()

    def arbiter(self):
        return arbiter_result(self.broken)

    def degree(self, session, action, die):
        total = die + action['rollers'][0]['modifier']
        if session == 's-mj' or 'kernel-5e' in self.broken:
            return 'success' if total >= action['dc'] else 'failure', total
        rank = 2 if total >= action['dc'] + 10 else 1 if total >= action['dc'] else 0
        rank = rank - (die == 1) + (die == 20)
        return ('failure', 'success', 'critical_success')[max(0, min(rank, 2))], total

    def answer(self, role, method, service, path, body):
        sf = f'codex:universe/{rd.SF_SLUG}'
        if path.endswith('/context'):
            return 200, {'session': {'state': 'paused' if 'pause-5e' in self.broken else 'running'}}
        if path.startswith('/api/v1/ui/universes'):
            return 200, {'total': 2, 'items': [{'ref': sf, 'editions': [rd.STARFINDER, rd.preprod.EDITION] if 'universe' in self.broken
                                    else [rd.STARFINDER]},
                                   {'ref': 'codex:universe/cote-des-brumes', 'editions': [rd.preprod.EDITION]}]}
        if (method, path) == ('POST', '/api/v1/games'):
            if 'campaign-5e' in self.broken:
                return 201, {}
            code = 'dependency_unavailable' if 'rules-down' in self.broken else 'invalid_reference'
            return (503 if 'rules-down' in self.broken else 422), {'error': {'code': code, 'details': []}}
        if path == '/api/v1/campaigns/c-sf':
            if method == 'PATCH':
                return (200, {}) if 'edition-change' in self.broken else (422, {'error': {'code': 'validation_error'}})
            return 200, {'names': {'fr': 'Kepler'}, 'gm_type': 'human', 'version': 3, 'edition_id': rd.STARFINDER}
        if path == '/api/v1/characters/' + '0' * 8 + '-0000-0000-0000-' + '0' * 12:
            return 200, self.sheet()
        if path.startswith(f'/api/v1/editions/{rd.STARFINDER}/module'):
            return 200, {'data': {'languages': ['en', 'fr'] if 'langues' in self.broken else ['en']},
                         'license': ['ORC License'], 'attribution': ['Starfinder Player Core © Paizo Inc.']}
        session = path.split('/')[4]
        if path.endswith('/rules/module?lang=fr'):
            module = DND_MODULE if session == 's-mj' or 'interface-5e' in self.broken else SF_MODULE
            return 200, module
        if path.endswith('/state'):
            pirate = {'id': 'token/pirate', 'rules': {'conditions': [{'id': c} for c in self.conditions]}}
            return 200, {'version': 4, 'tokens': [pirate], 'combat': self.combat}
        if '/combat/' in path:
            return 200, self.fight(path.rsplit('/', 1)[1], body)
        if path.endswith('/resolve') and body['action']['kind'] == 'attack_roll':
            return 200, self.attack(body)
        if path.endswith('/resolve'):
            action = body['action']
            roller = action['rollers'][0]
            # Contrat de rpg-rules : champ inconnu refusé (renvoi au MJ, comme une demande mal formée).
            if set(action) - {'kind', 'ability', 'skill', 'dc', 'rollers'} or set(roller) - {'creature', 'modifier', 'roll_mode'}:
                return 200, {'outcome': 'gm_referral'}
            mode = roller.get('roll_mode') or 'normal'
            if session == 's-sf' and mode != 'normal' and 'advantage' not in self.broken:
                return 200, {'outcome': 'gm_referral'}
            if not body['rolls']:
                return 200, {'outcome': 'roll_required', 'rules': {'outcome': 'roll_required', 'rolls': [
                    {'id': 'ability_check:' + roller['creature'], 'mode': mode, 'dice': {'count': 1, 'faces': 20}}]}}
            degree, total = self.degree(session, action, body['rolls'][0]['dice'][0])
            effect = {'success': degree != 'failure', 'total': total} | \
                ({} if session == 's-mj' and 'degree-5e' not in self.broken else {'degree': degree})
            return 200, {'outcome': 'effects', 'rules': {'effects': [effect]}}
        if path.endswith('/hidden-rolls') and method == 'POST':  # jet secret du MJ : l'issue vient du moteur de règles
            face = body['entered'][0]
            degree = {10: 'critical_success', 1: 'failure'}[face]
            degree = 'success' if 'hidden-5e' in self.broken else degree
            self.hidden = getattr(self, 'hidden', []) + [f'hidden-roll/h{face}']
            return 200, {'hidden_roll_id': f'hidden-roll/h{face}', 'outcome': degree,
                         'result': {'total': face + 15, 'outcome_source': 'fallback' if 'hidden-fallback' in self.broken else 'rules'}}
        if path.endswith('/hidden-rolls?recent=true'):
            leak = {'difficulty': 15} if 'hidden-leak' in self.broken else {}
            hidden = [] if 'hidden-absent' in self.broken else getattr(self, 'hidden', [])  # indicateurs absents de la liste
            return 200, {'items': [{'hidden_roll_id': h, 'status': 'rolled'} | leak for h in hidden]}
        if path.endswith('/agent-session'):  # pont vers gm-agents, relié par le MJ pour consulter l'arbitre
            if method == 'POST':
                self.linked = True
            linked = getattr(self, 'linked', False)
            return (200, {'status': 'ready'}) if linked else (404, {'error': {'code': 'not_found'}})
        if path.endswith('/consult/arbiter'):
            self.consulted = body
            return 202, {'action_id': 'action/a1', 'status': 'queued'}
        if path.endswith('/actions/a1'):
            return 200, {'status': 'completed', 'result': self.arbiter()}
        if path.endswith('/conditions/catalog?lang=fr'):
            ids = ['condition/poisoned', 'condition/prone'] if session == 's-mj' else ['condition/off-guard', 'condition/prone']
            return 200, {'conditions': [{'id': i} for i in ids + (['condition/poisoned'] if 'catalog' in self.broken else [])]}
        if path.endswith('/conditions'):
            if 'engine-referral' in self.broken:
                return 200, {'outcome': 'gm_referral'}
            if 'unseen' not in self.broken:
                self.conditions.append(body['condition'])
            return 200, {'outcome': 'effects'}
        raise AssertionError((role, method, service, path))

    def fight(self, command, body):
        """Combat de la table : initiative de la fiche et du bloc de statistiques, pastilles du module (trois actions, une
        réaction), comme rpg_table/combat.py."""
        if command == 'start':
            initiative = None if 'no-stat-block' in self.broken else 6
            self.combat = {'order': [{'token_id': 'token/pirate', 'initiative': initiative},
                                     {'token_id': 'token/nadia', 'initiative': 4}],
                           'active_token_id': 'token/pirate', 'spent': {}}
        elif command == 'next':
            self.combat['active_token_id'] = 'token/nadia'
        elif command == 'spend':
            used = self.combat['spent'].setdefault('token/' + body['token_id'], [])
            cap = 4 if 'economy-5e' in self.broken else {'action': 3, 'reaction': 1}[body['resource']]
            if used.count(body['resource']) < cap:
                used.append(body['resource'])
            used.sort(key=['action', 'reaction'].index)
        elif command == 'end':
            self.combat = None
        return {}

    def attack(self, body):
        """Attaque de Nadia (+7) contre la CA 17 du pirate, baissée de 2 par off-guard : quatre degrés."""
        roller = body['action']['rollers'][0]
        if not body['rolls']:
            return {'outcome': 'roll_required', 'rules': {'outcome': 'roll_required', 'rolls': [
                {'id': 'attack_roll:' + roller['creature'], 'dice': {'count': 1, 'faces': 20}}]}}
        die = body['rolls'][0]['dice'][0]
        lowered = 'condition/off-guard' in self.conditions and 'defense-ignored' not in self.broken
        modifiers = [{'source': 'condition/off-guard', 'value': -2, 'type': 'circumstance', 'applied': True}] if lowered else []
        ac, total = 17 - 2 * lowered, die + roller['modifier']
        rank = 2 if total >= ac + 10 else 1 if total >= ac else 0
        rank = rank + 1 + (die == 20) - (die == 1)
        if 'binary-attack' in self.broken:
            degree = 'success' if total >= ac else 'failure'
        else:
            degree = ('critical_failure', 'failure', 'success', 'critical_success')[max(0, min(rank, 3))]
        effect = {'brick': 'outcome.d20_test', 'degree': degree, 'total': total,
                  'target': {'kind': 'ac', 'base': 17, 'value': ac, 'modifiers': modifiers}}
        return {'outcome': 'effects', 'rules': {'effects': [effect]}}


    def sheet(self):
        """Fiche de Nadia telle que rpg-characters la calcule depuis le module Starfinder (YVE-505)."""
        if 'text-sheet' in self.broken:
            return {'sheet_mode': 'text', 'adapter_version': 'text', 'data': {'text_sheet': 'Mécanicienne de bord.'}}
        derived = {'level': 1, 'perception': 6, 'hp_max': 19, 'armor_class': 17, 'speed_ft': 25,
                   'saves': {'fortitude': 6, 'reflex': 9, 'will': 6}, 'names': dict(rd.SF_NAMES)}
        if 'name-5e' in self.broken:
            derived['names']['class/operative'] = 'Rogue'
        if 'uncomputed' in self.broken:
            derived['hp_max'] = None
        combat = {'schema_version': '1', 'edition_id': rd.STARFINDER, 'initiative_bonus': 6, 'walk_speed_ft': 25,
                  'sources': {'license': 'ORC', 'attribution': 'Starfinder Player Core © 2025 Paizo Inc.'}}
        if 'combat' in self.broken:
            combat['initiative_bonus'] = None
        return {'sheet_mode': 'rules', 'adapter_version': 'module-1.1.0', 'derived': derived, 'combat': combat,
                'data': {'module_choices': {'class_ref': 'class/operative', 'ancestry_ref': 'ancestry/human',
                                            'heritage_ref': 'heritage/urbanite-human',
                                            'background_ref': 'background/bounty-hunter', 'armor_ref': None,
                                            'class_options': {'specialization': 'feature/sniper'},
                                            'skills': ['acrobatics', 'computers']}}}


def arbiter_result(broken):
    """Réponse de l'arbitre de gm-agents à la consultation du MJ de la partie Starfinder (une règle de la 5e si `broken`)."""
    five = 'arbiter-5e' in broken
    return {'kind': 'arbiter', 'applied': False, 'visibility': 'gm', 'refused': None, 'success': True,
            'degree': None if five else 'critical_success', 'summary': 'Fouille : 26 contre 15.',
            'events': [{'event': 'roll', 'data': {'reason': 'Fouille', 'mode': 'adv' if 'arbiter-adv' in broken else 'normal'}},
                       {'event': 'rule.cited', 'data': {'ref': 'rules:module/resolution',
                                                        'edition_id': rd.preprod.EDITION if five else rd.STARFINDER,
                                                        'license': 'CC-BY-4.0' if five else 'ORC'}}]}


def systems_demo(platform):
    d = demo()
    d.slugs = {'mj': 'cote-des-brumes'}
    d.team = {role: platform.member(role) for role in ('meneur-sf', 'mj', 'joueur1', 'joueur3')}
    d.games['sf'] = {'session': 's-sf', 'campaign': 'campaign/c-sf', 'gm': 'meneur-sf', 'players': ['joueur3'],
                     'characters': {'joueur3': 'characters:character/' + '0' * 8 + '-0000-0000-0000-' + '0' * 12}, 'tokens': {'joueur3': 'token/nadia', rd.SF_PIRATE['id']: 'token/pirate'}}
    d.games['mj'] = {'session': 's-mj', 'gm': 'mj', 'players': ['joueur1'], 'characters': {}, 'tokens': {'joueur1': 'token/j1'}}
    d.present = lambda game: None
    return d


def test_une_campagne_starfinder_se_joue_en_meme_temps_que_la_partie_5e_avec_les_regles_de_son_module():
    """Systèmes de règles multiples, lot 5 : choix du système gardé, interface, degrés de réussite et états de chaque
    module, les deux parties en cours."""
    platform = SystemsPlatform()
    d = systems_demo(platform)
    assert 'la 5e refusée dans cet univers (invalid_reference), système gardé' in rd.check_systems_choice(d)
    assert rd.check_systems_sheet(d) == ('Nadia, Operative Human (Bounty Hunter) niveau 1 calculée par le module : '
                                         'Perception +6, Vigueur +6, Réflexes +9, Volonté +6, PV 19, CA 17 ; combat : '
                                         'initiative +6, vitesse 25 pi, licence ORC')
    assert rd.check_systems_interface(d).startswith('en même temps : Starfinder, trois actions et une réaction')
    assert 'succès critique ; 1 naturel, échec ; avantage renvoyé au MJ. 5e : avantage demandé' in rd.check_systems_roll(d)
    assert 'off-guard posé sur le pirate par le moteur de règles et vu du joueur' in rd.check_systems_conditions(d)
    assert rd.check_systems_ai_arbiter(d).endswith('module Starfinder cité (ORC), degré critical_success')
    assert 'dé de 10 critical_success, dé de 1 failure, rien chez le joueur' in rd.check_systems_hidden_roll(d)
    assert platform.linked and platform.consulted['character_ref'] == d.games['sf']['characters']['joueur3']
    patches = [body for _, method, _, path, body in platform.calls if method == 'PATCH']
    assert patches == [{'names': {'fr': 'Kepler'}, 'gm_type': 'human', 'expected_version': 3, 'edition_id': rd.preprod.EDITION}]
    faces = {(path.split('/')[4], role, body['rolls'][0]['dice'][0]) for role, _, _, path, body in platform.calls
             if path.endswith('/resolve') and body['rolls']}
    # Même jet dans les deux campagnes, chacun par son MJ : un dé de 10 à 19, puis le 1 naturel.
    assert {(session, role) for session, role, _ in faces} == {('s-sf', 'meneur-sf'), ('s-mj', 'mj')}
    assert sorted(face for session, _, face in faces if session == 's-sf')[0] == 1 and len(faces) == 4


@pytest.mark.parametrize('broken, check, message', [
    ('universe', 'choice', 'systèmes de Station Kepler'),
    ('text-sheet', 'sheet', 'au lieu d’une fiche à règles'),
    ('name-5e', 'sheet', "noms {'class/operative': 'Rogue'}"),
    ('uncomputed', 'sheet', 'une valeur non calculée'),
    ('combat', 'sheet', 'bloc combat de Nadia : initiative None'),
    ('campaign-5e', 'choice', 'campagne en 5e a été créée'),
    ('edition-change', 'choice', 'système de la campagne changé'),
    ('langues', 'choice', 'langue signalée'),
    ('interface-5e', 'interface', 'table de la campagne Starfinder'),
    ('kernel-5e', 'roll', r'Starfinder, \+15 contre DD 15'),
    ('advantage', 'roll', 'avec avantage'),
    ('rules-down', 'choice', 'au lieu du refus invalid_reference'),
    ('pause-5e', 'interface', 'au lieu de continuer'),
    ('degree-5e', 'roll', 'sans degré'),
    ('catalog', 'conditions', 'empoisonné True'),
    ('engine-referral', 'conditions', 'gm_referral, au lieu d’être posé par le moteur'),
    ('unseen', 'conditions', 'absent du pion du pirate'),
    ('no-stat-block', 'combat', 'initiative Starfinder'),
    ('economy-5e', 'combat', 'au lieu de trois actions puis une réaction'),
    ('binary-attack', 'combat', 'success sur un 20, failure sur un 1'),
    ('defense-ignored', 'combat', 'off-guard appliqué : False'),
    ('engine-referral', 'combat', 'au lieu d’être posé par le moteur'),
    ('arbiter-adv', 'ai_arbiter', 'au lieu de jets en mode normal seul'),
    ('arbiter-5e', 'ai_arbiter', 'règle du module non citée'),
    ('hidden-5e', 'hidden_roll', 'au lieu de \\[critical_success'),
    ('hidden-fallback', 'hidden_roll', 'au lieu du moteur de règles'),
    ('hidden-leak', 'hidden_roll', 'voit la difficulté ou l'+"'"+'issue avant la révélation'),
    ('hidden-absent', 'hidden_roll', 'manque dans la liste du joueur'),
])
def test_une_regle_de_la_5e_dans_la_campagne_starfinder_fait_echouer_l_etape(broken, check, message):
    d = systems_demo(SystemsPlatform([broken]))
    with pytest.raises(rd.Failed, match=message):
        getattr(rd, 'check_systems_' + check)(d)


def test_une_rencontre_starfinder_se_joue_de_bout_en_bout():
    """YVE-506 : initiative de la fiche et du bloc de statistiques, trois actions puis une réaction au tour de Nadia,
    attaque à quatre degrés contre la CA baissée par off-guard posé par le moteur, combat clos."""
    platform = SystemsPlatform()
    d = systems_demo(platform)
    assert rd.check_systems_combat(d) == (
        'initiative de Nadia 4 (fiche), du pirate 6 (bloc) ; trois actions puis une réaction, la quatrième action sans '
        'effet ; attaque +7 contre CA 17 baissée à 15 par off-guard posé par le moteur : succès critique sur un 20, échec '
        'critique sur un 1')
    assert platform.conditions == ['condition/off-guard'] and platform.combat is None
    spends = [(role, body['resource']) for role, _, _, path, body in platform.calls if path.endswith('/combat/spend')]
    assert spends == [('joueur3', 'action')] * 4 + [('joueur3', 'reaction')]
    attacks = [(role, body['rolls'][0]['dice']) for role, _, _, path, body in platform.calls if path.endswith('/resolve')]
    # Chaque attaque : demande sans dés puis avec le dé (même corps, complété) ; jouées par le MJ avec le dé du joueur.
    assert attacks == [('meneur-sf', [20])] * 2 + [('meneur-sf', [1])] * 2


def test_le_pirate_du_vide_a_le_bloc_de_statistiques_d_une_creature_starfinder():
    assert rd.SF_PIRATE['data']['stat_block'] == {'base': {'ref': 'rules:monster/line-class-soldier-robot',
                                                           'edition_id': rd.STARFINDER}, 'overrides': {}}
    steps = [step['id'] for step in json.loads((ROOT / 'recette/demo/liste-de-controle.json').read_text(encoding='utf-8'))[
        'steps'] if step.get('passage') == 'systemes-de-regles']
    assert steps.index('systemes-de-regles-combat') == steps.index('systemes-de-regles-etats') + 1
    assert set(steps) <= set(rd.CHECKS)


def test_l_avantage_se_demande_par_le_roll_mode_du_lanceur_et_la_5e_le_prend():
    """Témoin du refus Starfinder : la même demande, bien formée, est prise avec avantage par la 5e."""
    platform = SystemsPlatform()
    rd.check_systems_roll(systems_demo(platform))
    asked = [(path.split('/')[4], body['action']['rollers'][0]) for _, _, _, path, body in platform.calls
             if path.endswith('/resolve') and body['action']['rollers'][0].get('roll_mode')]
    assert [session for session, _ in asked] == ['s-mj', 's-sf']
    assert all(roller['roll_mode'] == 'advantage' and 'mode' not in roller for _, roller in asked)


def test_sans_la_partie_5e_en_cours_le_passage_echoue():
    d = systems_demo(SystemsPlatform())
    del d.games['mj']
    with pytest.raises(rd.Failed, match='doit se jouer en même temps'):
        rd.check_systems_interface(d)

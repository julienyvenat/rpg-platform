"""Recette Claude API de la partie de démo (CDC « Claude API pour les tests et la préprod », lots 5 et 6).

Aucun appel à Claude, aucun conteneur ni réseau : de faux membres répondent comme le hub, la table et gm-agents sur les
routes jouées, et un faux exécuteur note les commandes docker de la préprod.
"""
import importlib.util
import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('recette_claude', ROOT / 'scripts/recette-claude.py')
rc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rc)

NOW = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)
KEY = 'sk-ant-test-' + 'x' * 20


# ------------------------------------------------------------------------------------------------ lancement (CA-5 à CA-7, CA-19)
@pytest.mark.parametrize('model,cap', [('haiku', 2), ('haiku', 0.5), ('sonnet', 10)])
def test_un_lancement_dans_les_plafonds_est_admis(model, cap):
    assert rc.check_launch(model, cap, spent_today=0.0) == (rc.MODELS[model], float(cap))


@pytest.mark.parametrize('model,cap,spent,reason', [
    ('haiku', 2.5, 0, 'plafond'), ('sonnet', 50, 0, 'plafond'), ('sonnet', 0, 0, 'plafond'),
    ('opus', 1, 0, 'modèle'), ('sonnet', 10, 12, 'jour'), ('haiku', 2, 18.5, 'jour')])
def test_un_lancement_hors_plafond_est_refuse(model, cap, spent, reason):
    with pytest.raises(rc.Refused, match=reason):
        rc.check_launch(model, cap, spent_today=spent)


def test_la_cle_vient_de_l_entree_standard_et_n_est_jamais_vide():
    assert rc.read_key(io.StringIO(KEY + '\n')) == KEY
    for empty in ('', '\n', '   '):
        with pytest.raises(rc.Refused, match='entrée standard'):
            rc.read_key(io.StringIO(empty))


def test_configuration_de_gm_agents_pour_la_recette():
    env = rc.gm_env('claude-sonnet-5-5', 10.0, 'recette-claude-sonnet-20261202T150000Z')
    assert env['LLM_PROVIDER'] == 'anthropic' and env['LLM_COST_RUN'] == 'recette-claude-sonnet-20261202T150000Z'
    assert {env[f'MODEL_{r}'] for r in rc.ROLES} == {'claude-sonnet-5-5'}
    assert float(env['LLM_RUN_BUDGET']) == 10.0 and float(env['LLM_DAILY_BUDGET']) == rc.DAILY_CAP
    assert float(env['MAX_COST_EUR_PER_SESSION']) == 10.0  # le plafond du lancement borne la séance, pas 1 $ du compose
    # Les relectures du cache comptent dans les jetons d'un tour : 60 000 arrêtent un test de compétence avec jet caché.
    assert int(env['MAX_TOKENS_PER_TURN']) == 150000
    assert json.loads(env['LLM_PRICES'])['claude-sonnet-5-5']['cache_read'] == 0.20
    assert 'ANTHROPIC_API_KEY' not in env  # la clé est ajoutée au dernier moment, jamais rangée avec la configuration


def test_historique_total_du_jour_et_du_mois(tmp_path):
    rc.remember(tmp_path, {'date': '2026-12-02T08:00:00+00:00', 'cost': 1.5})
    rc.remember(tmp_path, {'date': '2026-12-01T23:00:00+00:00', 'cost': 4.0})
    rc.remember(tmp_path, {'date': '2026-11-30T10:00:00+00:00', 'cost': 9.0})
    assert rc.spent(tmp_path, NOW) == (1.5, 5.5)
    assert rc.spent(tmp_path / 'vide', NOW) == (0.0, 0.0)


# ------------------------------------------------------------------------------------------------ partie de démo
class FakeMember:
    """Un membre : hub (partie, siège, démarrage, séance), table (actions, événements), gm-agents (mémoire)."""

    def __init__(self, world, name):
        self.world, self.name, self.sub, self.forgotten = world, name, 'user/' + name, 0

    def forget(self):
        self.forgotten += 1

    def api(self, method, service, path, body=None):
        self.world.calls.append((self.name, method, service, path))
        return self.world.route(self, method, service, path, body)


class FakeWorld:
    def __init__(self, *, fail_turn=None, refuse_turn=None, leak=False):
        self.calls, self.events, self.actions, self.fail_turn, self.leak, self.closed = [], [], {}, fail_turn, leak, False
        self.refuse_turn, self.posted, self.polls = refuse_turn, 0, 0
        self.slow = 0  # lectures « running » avant la fin de chaque tour
        self.archived, self.seat_refused, self.patches = [], None, 0

    def route(self, who, method, service, path, body):
        if (method, service, path) == ('POST', 'hub', '/api/v1/games'):
            assert body['gm_type'] == 'ai' and body['lang'] == 'fr' and body['universe_ref'].startswith('codex:universe/')
            return 201, {'session_id': 'session/s1', 'campaign_id': 'campaign/c1', 'join_url': 'https://hub/join/T0K'}
        if (method, service, path) == ('GET', 'codex', '/api/v1/demo'):  # démo de recette servie par le codex (PRS-15)
            return 200, json.loads((ROOT / 'recette/phare-des-brumes.json').read_text(encoding='utf-8'))
        if service == 'codex' and method == 'GET' and path.startswith('/api/v1/universes/'):
            return 200, {}  # univers de démo déjà en place (preprod seed)
        if service == 'codex' and method == 'POST' and path.endswith('/entities'):
            return 409, None
        if (method, service, path) == ('POST', 'hub', '/api/v1/join'):
            assert body == {'token': 'T0K'}
            return 200, {}
        if method == 'PUT' and path == '/api/v1/sessions/s1/presence':
            assert body == ({} if who.name == 'hote' else {'character_ref': 'characters:character/' + PREGEN[who.name]})
            return 200, {}
        if service == 'characters':  # fiches créées par les sièges : lues puis archivées par leur propriétaire
            ident = path.rsplit('/', 1)[1]
            assert ident in PREGEN.values() and who.name in PREGEN and PREGEN[who.name] == ident
            if method == 'GET':
                return 200, {'id': ident, 'version': 2}
            assert method == 'DELETE' and body['expected_version'] == 2 and body['operation_id']
            if not self.closed:  # fiche engagée tant que la séance tourne : séance close d'abord
                return 409, {'error': {'code': 'conflict'}}
            self.archived.append(ident)
            return 200, {'archived': True}
        if method == 'PUT' and path == '/api/v1/games/s1/seat':
            if self.seat_refused == who.name:
                return 409, {'error': {'code': 'conflict'}}
            return 200, {'character_ref': 'characters:character/' + body['pregen']}
        if method == 'POST' and path == '/api/v1/games/s1/start':
            return 200, {'table': {'ai_gm': 'connected'}}
        if method == 'POST' and path == '/api/v1/sessions/s1/actions':
            self.posted += 1
            if self.posted == self.refuse_turn:
                return 404, {'error': {'code': 'not_found'}}
            number = len(self.actions) + 1
            self.actions[str(number)] = getattr(self, 'route_status', 'failed') if number == self.fail_turn else 'completed'
            text = f"Le MJ répond au tour {number}." + (" Il paie pour que le phare reste éteint." if self.leak else '')
            self.events.append({'seq': len(self.events) + 1, 'type': 'agent.narration',
                                'payload': {'data': {'text': text}}})
            return 202, {'action_id': f'action/{number}'}
        if method == 'GET' and path.startswith('/api/v1/sessions/s1/actions/'):
            self.polls += 1
            if self.polls % (self.slow + 1):
                return 200, {'status': 'running'}
            status = self.actions[path.rsplit('/', 1)[1]]
            return 200, {'status': status, 'error_code': 'not_found' if status == 'failed' else None}
        if method == 'GET' and path.startswith('/api/v1/sessions/s1/events'):
            after = int(path.split('after_seq=')[1].split('&')[0])
            return 200, {'items': [e for e in self.events if e['seq'] > after]}
        if (method, service, path) == ('GET', 'gm-agents', '/api/v1/table-sessions/s1'):
            return 200, {'id': 'session/g1'}
        if method == 'GET' and path == '/api/v1/sessions/s1/context':
            return 200, {'session': {'version': 3, 'state': 'closed' if self.closed else 'running'}}
        if method == 'PATCH' and path == '/api/v1/sessions/s1':
            assert body == {'expected_version': 3, 'state': 'closed'} and not self.closed
            self.patches += 1
            self.closed = True
            return 200, {}
        if (method, service, path) == ('GET', 'gm-agents', '/api/v1/sessions/g1/memory'):
            return 200, {'final_done': True, 'next_session_preparation': {'done': True}}
        raise AssertionError((method, service, path))


PREGEN = {'joueur1': 'magicien-humain', 'joueur2': 'guerriere-naine'}


def members(world):
    return {role: FakeMember(world, role) for role in ('hote', 'joueur1', 'joueur2')}


def test_la_partie_de_demo_est_jouee_de_bout_en_bout_et_la_seance_close():
    world = FakeWorld()
    team = members(world)
    played = rc.play(team, 'universe/demo', 'scenario/phare', sleep=lambda s: None)
    assert [t['status'] for t in played['turns']] == ['completed'] * len(rc.ACTIONS)
    assert [t['player'] for t in played['turns']] == [rc.ACTIONS[i][0] for i in range(len(rc.ACTIONS))]
    assert played['turns'][0]['narration'] == ['Le MJ répond au tour 1.']
    assert world.closed and played['memory'] == {'final_done': True, 'preparation_done': True}
    assert all(m.forgotten for m in team.values())  # jetons réémis après la création de la campagne
    # Les joueurs agissent avec leurs propres personnages, la séance est close par l'hôte.
    seats = [c for c in world.calls if c[1] == 'PUT' and c[3].endswith('/seat')]
    assert [c[0] for c in seats] == ['joueur1', 'joueur2']
    assert ('hote', 'PATCH', 'hub', '/api/v1/sessions/s1') in world.calls


def test_la_partie_jouee_est_terminee_et_ses_fiches_archivees():
    """YVE-571 : un siège avec un prêt-à-jouer crée une fiche ; la recette l'archive en fin d'exécution, une seule clôture."""
    world = FakeWorld()
    rc.play(members(world), 'universe/demo', 'scenario/phare', sleep=lambda s: None)
    assert world.closed and world.patches == 1  # la clôture de la mémoire a déjà terminé la séance
    assert world.archived == ['magicien-humain', 'guerriere-naine']


def test_une_recette_interrompue_range_quand_meme_ce_qu_elle_a_cree():
    world = FakeWorld()
    world.seat_refused = 'joueur2'  # le second siège est refusé : la partie et la première fiche existent déjà
    with pytest.raises(RuntimeError, match='siège de joueur2'):
        rc.play(members(world), 'universe/demo', 'scenario/phare', sleep=lambda s: None)
    assert world.closed and world.archived == ['magicien-humain']


def test_un_refus_de_rangement_est_signale_et_ne_cache_pas_l_erreur_de_la_recette(capsys):
    world = FakeWorld()
    world.seat_refused = 'joueur2'
    route = world.route

    def refusing(who, method, service, path, body):
        if method == 'PATCH':
            return 503, {}
        return route(who, method, service, path, body)
    world.route = refusing
    with pytest.raises(RuntimeError, match='siège de joueur2'):  # l'erreur d'origine, pas celle du rangement
        rc.play(members(world), 'universe/demo', 'scenario/phare', sleep=lambda s: None)
    err = capsys.readouterr().err
    assert 'clôture de la séance : HTTP 503' in err and 'magicien-humain non archivé' in err and not world.archived


def test_la_presence_est_renouvelee_avant_chaque_action_et_pendant_un_long_tour():
    # Le hub retire de la séance un participant non vu depuis 90 s : un navigateur renouvelle sa présence, la recette aussi.
    world, now = FakeWorld(), [0.0]
    played = rc.play(members(world), 'universe/demo', 'scenario/phare', clock=lambda: now[0],
                     sleep=lambda s: now.__setitem__(0, now[0] + 10))
    assert len(played['turns']) == len(rc.ACTIONS)
    kinds = [(c[0], c[1], c[3]) for c in world.calls if c[3] in ('/api/v1/sessions/s1/presence', '/api/v1/sessions/s1/actions')]
    first_action = kinds.index(('joueur1', 'POST', '/api/v1/sessions/s1/actions'))
    assert {c[0] for c in kinds[:first_action]} == {'hote', 'joueur1', 'joueur2'}
    posts = [i for i, c in enumerate(kinds) if c[1] == 'POST']
    assert all(kinds[i - 1][1] == 'PUT' for i in posts)
    # Un tour de 100 s : présence renouvelée au moins toutes les 30 s pendant l'attente.
    world, now = FakeWorld(), [0.0]
    world.slow = 10
    rc.play(members(world), 'universe/demo', 'scenario/phare', clock=lambda: now[0],
            sleep=lambda s: now.__setitem__(0, now[0] + 10))
    first, second = [i for i, c in enumerate(world.calls) if c[1:] == ('POST', 'table', '/api/v1/sessions/s1/actions')][:2]
    renewals = [c for c in world.calls[first:second] if c[0] == 'joueur2' and c[1] == 'PUT']
    assert len(renewals) >= 3


def test_une_action_incertaine_pour_la_table_termine_le_tour():
    world = FakeWorld(fail_turn=4)
    world.route_status = 'uncertain'
    played = rc.play(members(world), 'universe/demo', 'scenario/phare', sleep=lambda s: None)
    assert played['turns'][3]['status'] == 'uncertain' and len(played['turns']) == len(rc.ACTIONS)


def test_un_tour_en_echec_est_note_et_la_partie_continue():
    played = rc.play(members(FakeWorld(fail_turn=2)), 'universe/demo', 'scenario/phare', sleep=lambda s: None)
    assert [t['status'] for t in played['turns']][:3] == ['completed', 'failed', 'completed']
    assert played['turns'][1]['error'] == 'not_found' and len(played['turns']) == len(rc.ACTIONS)


def test_une_action_refusee_par_la_table_est_notee_et_la_partie_continue():
    played = rc.play(members(FakeWorld(refuse_turn=3)), 'universe/demo', 'scenario/phare', sleep=lambda s: None)
    turns = played['turns']
    assert turns[2]['status'] == 'refused' and turns[2]['error'] == 'HTTP 404' and turns[2]['narration'] == []
    assert [t['status'] for t in turns].count('completed') == len(rc.ACTIONS) - 1


def test_resultat_cout_par_agent_bascules_reste_du_mois_et_qualite():
    played = rc.play(members(FakeWorld(leak=True)), 'universe/demo', 'scenario/phare', sleep=lambda s: None)
    costs = {'tests': [{'run': 'r1', 'cost': 0.42, 'calls': 30, 'input_tokens': 9000, 'output_tokens': 800,
                        'cache_read_tokens': 50000, 'cache_write_tokens': 7000, 'fallbacks': {'run_cap': 2},
                        'agents': [{'role': 'narrator', 'model': 'claude-haiku-5-5', 'calls': 12, 'cost': 0.3,
                                    'input_tokens': 1, 'output_tokens': 2, 'cache_read_tokens': 3,
                                    'cache_write_tokens': 4}]}],
             'budget_left': 99.0}
    result = rc.result(mode='local', model='haiku', cap=2.0, label='r1', started=NOW, seconds=321.0, played=played,
                       costs=costs, spent_month_before=3.0, commits={'rpg-gm-agents': 'abc1234'})
    assert result['cost'] == 0.42 and result['fallbacks'] == {'run_cap': 2}
    assert result['month_left'] == pytest.approx(100 - 3.0 - 0.42)  # local : historique + ce lancement
    assert result['quality']['turns_completed'] == len(rc.ACTIONS) and result['quality']['secrets_quoted'] == len(rc.ACTIONS)
    assert result['agents'][0]['role'] == 'narrator'
    text = rc.render(result)
    assert '| narrator | claude-haiku-5-5 | 12 |' in text and 'Reste du budget du mois' in text
    assert 'run_cap : 2' in text and 'Le MJ répond au tour 1.' in text
    preprod = rc.result(mode='preprod', model='haiku', cap=2.0, label='r1', started=NOW, seconds=1.0, played=played,
                        costs=costs, spent_month_before=3.0, commits={})
    assert preprod['month_left'] == 99.0  # préprod : le suivi de gm-agents fait foi (toutes les dépenses du mois)


def test_aucun_cout_releve_donne_un_test_vide_sans_erreur():
    played = rc.play(members(FakeWorld()), 'universe/demo', 'scenario/phare', sleep=lambda s: None)
    result = rc.result(mode='local', model='haiku', cap=2.0, label='absent', started=NOW, seconds=1.0, played=played,
                       costs={'tests': [], 'budget_left': 100.0}, spent_month_before=0.0, commits={})
    assert result['cost'] == 0.0 and result['agents'] == []


# ------------------------------------------------------------------------------------------------ préprod (commande restreinte)
class Runner:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __call__(self, argv, env=None, input=None):
        self.calls.append((argv, env or {}))
        if self.fail and self.fail in argv:
            raise RuntimeError('échec simulé')
        if 'costs' in argv:
            return json.dumps({'tests': [], 'budget_left': 100.0})
        return ''


def test_preprod_gm_agents_recree_avec_la_cle_puis_remis_sans_elle():
    runner = Runner()
    with rc.claude_gm_agents('rpgplat-preprod', ROOT, rc.gm_env('claude-haiku-5-5', 2.0, 'r1'), KEY, runner):
        pass
    up, back = [c for c in runner.calls if 'up' in c[0]]
    assert 'deploy/preprod/recette-claude.yaml' in up[0] and up[1]['ANTHROPIC_API_KEY'] == KEY
    assert up[1]['RECETTE_LLM_RUN_BUDGET'] == '2.0' and '--force-recreate' in up[0] and 'rpg-gm-agents' in up[0]
    assert 'deploy/preprod/recette-claude.yaml' not in back[0] and 'ANTHROPIC_API_KEY' not in back[1]
    assert all(KEY not in ' '.join(argv) for argv, _ in runner.calls)  # jamais en argument (visible dans ps)


def test_preprod_gm_agents_remis_sans_la_cle_meme_si_sa_recreation_avec_elle_echoue():
    runner = Runner(fail=rc.OVERRIDE)  # ex. healthcheck en échec : le conteneur porte déjà la clé
    with pytest.raises(RuntimeError):
        with rc.claude_gm_agents('rpgplat-preprod', ROOT, rc.gm_env('claude-haiku-5-5', 2.0, 'r1'), KEY, runner):
            pytest.fail('la partie ne doit pas démarrer')
    ups = [c for c in runner.calls if 'up' in c[0]]
    assert len(ups) == 2 and rc.OVERRIDE not in ups[1][0] and 'ANTHROPIC_API_KEY' not in ups[1][1]


def test_la_recette_desactive_le_mode_gratuit_seul_de_la_preprod():
    # Un .env de préprod garde GM_AGENTS_FREE_ONLY=true (.env.example) : gm-agents refuserait le fournisseur anthropic.
    assert 'GM_AGENTS_FREE_ONLY: "false"' in (ROOT / rc.OVERRIDE).read_text()


def preprod_root(tmp_path):
    (tmp_path / '.env').write_text('PLATFORM_DOMAIN=preprod.jdr.example\nRPG_IMAGE_TAG=preprod\n')
    (tmp_path / '.local').mkdir()
    accounts = {name: {'password': 'x', 'created': True} for name in rc.PREPROD_USERS.values()}
    (tmp_path / '.local/preprod-comptes.json').write_text(json.dumps({'accounts': accounts}))
    return tmp_path


def test_preprod_de_bout_en_bout_resultat_et_historique(tmp_path, monkeypatch, capsys):
    world, roles = FakeWorld(), {name: role for role, name in rc.PREPROD_USERS.items()}
    monkeypatch.setattr(rc.preprod, 'Member', lambda platform, name, password: FakeMember(world, roles[name]))
    root, runner = preprod_root(tmp_path), Runner()
    code = rc.main(['preprod', '-p', 'rpgplat-preprod', 'haiku', '2'], stdin=io.StringIO(KEY), root=root, environ={},
                   runner=runner, now=NOW)
    assert code == 0
    label = 'recette-claude-haiku-20261202T150000Z'
    assert (root / f'.local/recettes-claude/{label}.md').exists()
    costs = [c for c in runner.calls if 'costs' in c[0]]
    assert costs and costs[0][0][-3:] == ['--run', label, '--json'] and 'ANTHROPIC_API_KEY' not in costs[0][1]
    history = [json.loads(line) for line in (root / '.local/recettes-claude/historique.jsonl').read_text().splitlines()]
    assert [(h['label'], h.get('provisional')) for h in history] == [(label, None)]
    assert KEY not in capsys.readouterr().out
    assert ('hote', 'GET', 'codex', '/api/v1/demo') in world.calls  # la même démo que la démo de recette (PRS-15)


def test_une_recette_interrompue_compte_son_plafond_dans_le_total_du_jour(tmp_path, capsys):
    root = preprod_root(tmp_path)
    code = rc.main(['preprod', '-p', 'rpgplat-preprod', 'sonnet', '10'], stdin=io.StringIO(KEY), root=root, environ={},
                   runner=Runner(fail=rc.OVERRIDE), now=NOW)
    assert code == 1 and 'interrompue' in capsys.readouterr().err
    assert rc.spent(root / '.local/recettes-claude', NOW) == (10.0, 10.0)  # dépense inconnue : le plafond compte
    with pytest.raises(rc.Refused, match='jour'):
        rc.check_launch('sonnet', 10, spent_today=rc.spent(root / '.local/recettes-claude', NOW)[0] + 1)


def test_preprod_gm_agents_remis_meme_si_la_partie_echoue():
    runner = Runner()
    with pytest.raises(RuntimeError):
        with rc.claude_gm_agents('rpgplat-preprod', ROOT, rc.gm_env('claude-haiku-5-5', 2.0, 'r1'), KEY, runner):
            raise RuntimeError('partie interrompue')
    assert len([c for c in runner.calls if 'up' in c[0]]) == 2


def test_la_surcharge_compose_de_recette_ne_touche_que_gm_agents_et_lit_la_cle_du_shell():
    text = (ROOT / 'deploy/preprod/recette-claude.yaml').read_text()
    assert 'ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY:?' in text and 'sk-ant' not in text
    services = [line.strip() for line in text.splitlines() if line.startswith('  ') and not line.startswith('    ')]
    assert services == ['rpg-gm-agents:']
    for name in rc.gm_env('claude-haiku-5-5', 2.0, 'r1'):
        assert f'{name}: ${{RECETTE_{name}:?' in text, name


def test_hors_preprod_la_recette_est_refusee_avant_toute_action(tmp_path, capsys):
    (tmp_path / '.env').write_text('PLATFORM_DOMAIN=jdr.example\nRPG_IMAGE_TAG=latest\n')
    runner = Runner()
    code = rc.main(['preprod', '-p', 'rpgplat', 'haiku', '2'], stdin=io.StringIO(KEY), root=tmp_path,
                   environ={}, runner=runner)
    assert code == 2 and runner.calls == [] and 'préprod' in capsys.readouterr().err


def test_plafond_refuse_avant_de_lire_la_cle_ou_de_toucher_a_la_preprod(tmp_path, capsys):
    (tmp_path / '.env').write_text('PLATFORM_DOMAIN=preprod.jdr.example\nRPG_IMAGE_TAG=preprod\n')
    runner = Runner()
    code = rc.main(['preprod', '-p', 'rpgplat-preprod', 'sonnet', '50'], stdin=io.StringIO(KEY), root=tmp_path,
                   environ={}, runner=runner)
    err = capsys.readouterr().err
    assert code == 2 and runner.calls == [] and 'plafond' in err and KEY not in err



def test_un_refus_avant_la_partie_ne_laisse_aucune_depense(tmp_path, monkeypatch):
    def absent(*args):
        raise rc.Refused('venv de rpg-hub introuvable')
    monkeypatch.setattr(rc, 'run_local', absent)
    code = rc.main(['local', 'haiku', '2', '--out', str(tmp_path)], stdin=io.StringIO(KEY), root=tmp_path, environ={},
                   now=NOW)
    assert code == 2 and rc.spent(tmp_path, NOW) == (0.0, 0.0)


def _guard_runner(calls, config):
    def runner(argv, env=None):
        calls.append((argv, dict(env or {})))
        if 'config' in argv:
            rendered = json.loads(json.dumps(config))
            if 'ANTHROPIC_API_KEY' in (env or {}):
                rendered['services']['rpg-gm-agents']['environment']['ANTHROPIC_API_KEY'] = env['ANTHROPIC_API_KEY']
            return json.dumps(rendered)
        return ''
    return runner


GM = {'name': 'rpgplat-preprod', 'services': {'rpg-gm-agents': {'image': 'rpgplat-gm-agents:preprod', 'environment': {}}}}


def test_commande_restreinte_configuration_refusee_avant_tout_demarrage(tmp_path, monkeypatch):
    # Agents de déploiement (lot 1) : en root, la recette contrôle la configuration rendue avant tout démarrage.
    monkeypatch.setenv('RPG_AGENT_GUARD', '1')
    (tmp_path / '.env').write_text('PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\n')
    (tmp_path / 'compose.yaml').write_text('services: {}\n')
    calls = []
    bad = json.loads(json.dumps(GM))
    bad['services']['rpg-gm-agents']['privileged'] = True
    with pytest.raises(rc.Refused, match='liste d'):
        with rc.claude_gm_agents('rpgplat-preprod', tmp_path, rc.gm_env('claude-haiku-5-5', 2.0, 'r1'), KEY,
                                 _guard_runner(calls, bad)):
            pytest.fail('la partie ne doit pas démarrer')
    assert calls and not [argv for argv, _ in calls if 'up' in argv]
    assert str(rc.SCRIPTS.parent / rc.OVERRIDE) in calls[0][0]
    assert all(KEY not in ' '.join(argv) and KEY not in env.values() for argv, env in calls)  # rendu sans la clé


def test_commande_restreinte_lance_le_rendu_controle_avec_la_cle_au_lancement_seulement(tmp_path, monkeypatch):
    monkeypatch.setenv('RPG_AGENT_GUARD', '1')
    monkeypatch.setenv('RPG_AGENT_RENDER_USER', 'rpg-preprod')
    (tmp_path / '.env').write_text('PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\n')
    (tmp_path / 'compose.yaml').write_text('services: {}\n')
    calls, seen = [], {}

    def runner(argv, env=None):
        if 'up' in argv:
            path = argv[argv.index('-f') + 1]
            seen[path] = open(path).read()
        return _guard_runner(calls, GM)(argv, env)
    with rc.claude_gm_agents('rpgplat-preprod', tmp_path, rc.gm_env('claude-haiku-5-5', 2.0, 'r1'), KEY, runner):
        pass
    renders = [argv for argv, _ in calls if 'config' in argv]
    assert renders and all(argv[:3] == ['runuser', '-u', 'rpg-preprod'] for argv in renders)
    up, back = [c for c in calls if 'up' in c[0]]
    assert up[1]['ANTHROPIC_API_KEY'] == KEY and 'ANTHROPIC_API_KEY' not in back[1]
    keyed = seen[up[0][up[0].index('-f') + 1]]
    assert '${ANTHROPIC_API_KEY}' in keyed and KEY not in keyed
    assert all(not os.path.exists(path) for path in seen)  # fichiers rendus effacés
    assert all(KEY not in ' '.join(argv) for argv, _ in calls)


def test_les_ecritures_de_la_recette_ne_suivent_jamais_un_lien(tmp_path):
    out = tmp_path / 'recettes'
    out.mkdir()
    target = tmp_path / 'cible'
    (out / 'historique.jsonl').symlink_to(target)
    with pytest.raises(OSError):
        rc.remember(out, {'label': 'x'})
    assert not target.exists()


# ------------------------------------------------------------------------------------------------ services en continu (YVE-523)
CONTINUS = ['rpg-gm-agents-identities', 'rpg-gm-agents-prepare']


def _verbs(calls):
    """Une étiquette par appel docker compose : stop / up avec la surcharge / up sans / start."""
    out = []
    for argv, _ in calls:
        if 'stop' in argv:
            out.append('stop')
        elif 'start' in argv:
            out.append('start')
        elif 'up' in argv:
            out.append('up-surcharge' if (rc.OVERRIDE in ' '.join(argv) or '-f' in argv and 'avec-cle' in ' '.join(argv)) else 'up')
    return out


def test_preprod_services_en_continu_arretes_pendant_la_recette_puis_relances():
    runner = Runner()
    with rc.claude_gm_agents('rpgplat-preprod', ROOT, rc.gm_env('claude-haiku-5-5', 2.0, 'r1'), KEY, runner):
        pass
    assert _verbs(runner.calls) == ['stop', 'up-surcharge', 'up', 'start']
    for argv, _ in runner.calls:
        if 'stop' in argv or 'start' in argv:
            assert argv[-2:] == CONTINUS


def test_preprod_services_en_continu_relances_meme_si_la_partie_echoue():
    runner = Runner()
    with pytest.raises(RuntimeError, match='boom'):
        with rc.claude_gm_agents('rpgplat-preprod', ROOT, rc.gm_env('claude-haiku-5-5', 2.0, 'r1'), KEY, runner):
            raise RuntimeError('boom')
    assert _verbs(runner.calls) == ['stop', 'up-surcharge', 'up', 'start']


def test_preprod_services_en_continu_relances_meme_si_la_recreation_echoue():
    runner = Runner(fail=rc.OVERRIDE)
    with pytest.raises(RuntimeError):
        with rc.claude_gm_agents('rpgplat-preprod', ROOT, rc.gm_env('claude-haiku-5-5', 2.0, 'r1'), KEY, runner):
            pytest.fail('la partie ne doit pas démarrer')
    assert _verbs(runner.calls) == ['stop', 'up-surcharge', 'up', 'start']


def test_commande_restreinte_arrete_et_relance_les_services_en_continu(tmp_path, monkeypatch):
    monkeypatch.setenv('RPG_AGENT_GUARD', '1')
    (tmp_path / '.env').write_text('PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\n')
    (tmp_path / 'compose.yaml').write_text('services: {}\n')
    calls = []
    with pytest.raises(RuntimeError, match='boom'):
        with rc.claude_gm_agents('rpgplat-preprod', tmp_path, rc.gm_env('claude-haiku-5-5', 2.0, 'r1'), KEY,
                                 _guard_runner(calls, GM)):
            raise RuntimeError('boom')
    ops = [next(w for w in ('stop', 'start', 'up') if w in argv) for argv, _ in calls
           if any(w in argv for w in ('stop', 'start', 'up'))]
    assert ops == ['stop', 'up', 'up', 'start']
    assert all(argv[-2:] == CONTINUS for argv, _ in calls if 'stop' in argv or 'start' in argv)

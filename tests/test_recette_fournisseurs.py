"""Recette des fournisseurs d'IA en production (CDC « Fournisseurs d'IA en production », lot 7).

Aucun appel à Claude, aucun conteneur : de faux membres répondent comme le hub et la table sur les routes jouées ; les
refus de démarrer en production passent par le vrai scripts/platform.sh (refus avant toute commande docker).
"""
import importlib.util
import io
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
spec = importlib.util.spec_from_file_location('recette_fournisseurs', ROOT / 'scripts/recette-fournisseurs.py')
rf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rf)

KEY = 'sk-ant-api03-' + 'cle-de-test-' * 3 + 'Zk42'


# ------------------------------------------------------------------------------------------------ lancement
@pytest.mark.parametrize('cap', [0.01, 0.04, 1])
def test_plafond_de_seance_admis(cap):
    assert rf.check_cap(cap) == cap


@pytest.mark.parametrize('cap', [0, -1, 1.5, 20])
def test_plafond_de_seance_refuse(cap):
    with pytest.raises(rf.Refused, match='plafond'):
        rf.check_cap(cap)


def test_hors_preprod_refusee_avant_de_lire_la_cle(tmp_path, capsys):
    stdin = io.StringIO(KEY + '\n')
    assert rf.main(['preprod', '-p', 'rpgplat', '0.04', '--out', str(tmp_path)], stdin=stdin, root=tmp_path,
                   environ={}) == 2
    assert stdin.read() == KEY + '\n' and 'erreur' in capsys.readouterr().err
    assert not (tmp_path / 'historique.jsonl').exists()


@pytest.mark.parametrize('argv,reason', [
    (['local', '1.5'], 'plafond'), (['local', '0'], 'plafond'), (['preprod', '0.04', '--simule'], 'pile locale seulement'),
    (['local', '0.04'], 'clé Claude API absente')])
def test_refus_avant_toute_action(tmp_path, capsys, monkeypatch, argv, reason):
    monkeypatch.setattr(rf.preprod, 'target', lambda root, project, environ: 'preprod.example.org')
    assert rf.main([*argv, '--out', str(tmp_path)], stdin=io.StringIO(''), root=tmp_path, environ={}) == 2
    assert reason in capsys.readouterr().err


def test_la_plateforme_joue_claude_avec_les_plafonds_de_jetons_des_recettes():
    # YVE-313 : à 60 000 jetons par tour (relectures du cache comprises), un test de compétence avec jet caché finit
    # `budget_exceeded`, montré au joueur comme `rate_limited` ; la clé Claude d'un membre joue avec ces défauts.
    compose, example = (ROOT / 'compose.yaml').read_text(), (ROOT / '.env.example').read_text()
    for name, value in rf.TOKEN_CAPS.items():
        assert f'{name}: ${{{name}:-{value}}}' in compose
        assert f'\n{name}={value}\n' in example


@pytest.mark.parametrize('values,missing', [
    ({'MAX_TOKENS_PER_TURN': '60000', 'MAX_TOKENS_PER_SESSION': '5000000'}, 'MAX_TOKENS_PER_TURN=60000'),
    ({'MAX_TOKENS_PER_TURN': '150000', 'MAX_TOKENS_PER_SESSION': '1500000'}, 'MAX_TOKENS_PER_SESSION=1500000'),
    ({'MAX_TOKENS_PER_TURN': '150000'}, 'MAX_TOKENS_PER_SESSION=?'),
    ({'MAX_TOKENS_PER_TURN': '²', 'MAX_TOKENS_PER_SESSION': '5000000'}, 'MAX_TOKENS_PER_TURN=²')])
def test_plafonds_de_jetons_de_la_preprod_trop_bas_refuses_avant_toute_depense(values, missing):
    with pytest.raises(rf.Refused, match=missing.replace('?', r'\?')) as refused:
        rf.check_token_caps(values.get)
    assert '.env' in str(refused.value)


def test_preprod_sous_les_plafonds_de_jetons_refusee_avant_la_cle_de_test(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(rf.preprod, 'target', lambda root, project, environ: 'preprod.example.org')
    seen = []

    def docker(argv, **kw):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, {'MAX_TOKENS_PER_TURN': '60000\n'}.get(argv[-1], '5000000\n'), '')
    monkeypatch.setattr(rf.subprocess, 'run', docker)
    monkeypatch.setattr(rf, 'keys', lambda *a: pytest.fail('clé de test enregistrée'))
    assert rf.main(['preprod', '-p', 'rpgplat-preprod', '0.04', '--out', str(tmp_path)], stdin=io.StringIO(KEY + '\n'),
                   root=tmp_path, environ={}) == 2
    assert 'MAX_TOKENS_PER_TURN=60000' in capsys.readouterr().err
    assert seen[0][:3] == ['docker', 'exec', 'rpgplat-preprod-rpg-gm-agents-1'] and len(seen) == 2
    assert not (tmp_path / 'historique.jsonl').read_text().strip()  # la ligne provisoire est retirée


def test_plafonds_de_jetons_de_la_preprod_admis():
    rf.check_token_caps({'MAX_TOKENS_PER_TURN': '150000', 'MAX_TOKENS_PER_SESSION': '6000000'}.get)


def test_le_credit_de_test_garde_son_plafond_du_jour(tmp_path, capsys):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    (tmp_path / 'historique.jsonl').write_text(json.dumps({'date': now.isoformat(), 'label': 'recette-claude-sonnet-x',
                                                           'cost': 19.5}) + '\n')
    assert rf.main(['local', '0.5', '--out', str(tmp_path)], stdin=io.StringIO(KEY + '\n'), root=tmp_path, environ={}) == 2
    assert 'plafond du jour' in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ contrôles
def test_une_cle_ou_un_morceau_reconnaissable_est_trouve_jamais_ses_4_derniers_caracteres():
    texts = [('réponse', json.dumps({'last4': KEY[-4:]})), ('journal hub', 'x' + KEY[10:30] + 'y'),
             ('journal table', 'clé ' + KEY), ('propre', 'rien')]
    assert rf.leaks(texts, KEY) == ['journal hub', 'journal table']
    assert rf.leaks([('page', '…' + KEY[-4:])], KEY) == []


def test_montants_reperes_a_toute_profondeur():
    seat = {'ai_provider': {'model': 'claude-haiku-5-5', 'member': 'hote'},
            'games': [{'sessions': [{'spent_usd': 1}]}], 'percent': 80}
    assert rf.amount_keys(seat) == ['games[0].sessions[0].spent_usd', 'percent']
    assert rf.amount_keys({'ai_provider': {'mode': 'claude_api', 'recipient': 'anthropic'}}) == []


def test_refus_de_demarrer_en_production_par_platform_sh_et_gm_agents():
    report, seen = rf.Report(), []

    def gm(values):
        seen.append(values)
        reason = {'fake': 'fake_in_production', 'anthropic': 'server_provider_in_production'}.get(
            values['LLM_PROVIDER'], 'claude_test_key_in_production')
        return 3, reason
    rf.production_refusals(report, gm)
    assert report.ok() and len(report.checks) == 6, report.checks
    assert all(v['GM_AGENTS_ENV'] == 'production' and v['GM_AGENTS_DEPLOYMENT'] == '' for v in seen)
    assert KEY not in json.dumps(report.checks)  # le refus de la clé de préprod se joue avec un repère, jamais la clé


def test_un_demarrage_admis_en_production_est_un_echec():
    report = rf.Report()

    def started(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, '', '')
    rf.production_refusals(report, lambda values: (0, ''), runner=started)
    assert not any(c['ok'] for c in report.checks)


# ------------------------------------------------------------------------------------------------ partie jouée
class World:
    """Hub et table simulés : relève vers le joueur 1 au tour `relief_at`, MJ humain au tour suivant le retrait."""

    def __init__(self, relief_at=3, error_at=None):
        self.relief_at, self.turn, self.withdrawn, self.events, self.handed = relief_at, 0, False, [], False
        self.error_at = error_at

    def act(self):
        self.turn += 1
        seq = len(self.events)
        if self.withdrawn and not self.handed:
            self.handed = True
            self.events += [('ai.provider_relief', {'outcome': 'human'}), ('console.taken_over', {}),
                            ('action.failed', {'error_code': 'ai_gm_handed_over'})]
            return seq, 'failed', 'ai_gm_handed_over'
        self.events.append(('agent.narration', {'text': f'récit {self.turn}'}))
        if self.turn == self.error_at:
            self.events.append(('agent.error', {'code': 'service_unavailable'}))
        if self.turn == self.relief_at:
            self.events.append(('ai.provider_relief', {'outcome': 'key', 'member': 'joueur1', 'mode': 'claude_api'}))
        return seq, 'completed', None


class FakeMember:
    def __init__(self, world, name):
        self.world, self.name, self.last = world, name, None

    def api(self, method, service, path, body=None, headers=None):
        if path.endswith('/presence'):
            return 200, {}
        if method == 'POST' and path.endswith('/actions'):
            self.last = self.world.act()
            return 202, {'action_id': 'action/1'}
        if '/actions/' in path:
            return 200, {'status': self.last[1], 'error_code': self.last[2]}
        if '/events' in path:
            after = int(path.split('after_seq=')[1].split('&')[0])
            return 200, {'items': [{'seq': i + 1, 'type': t, 'payload': {'data': d}}
                                   for i, (t, d) in enumerate(self.world.events) if i + 1 > after]}
        raise AssertionError(path)

    def browser(self, method, path, body=None):
        if path == '/api/v1/me/ai-usage':
            # Les comptes de test gardent les alertes des recettes précédentes : elles ne comptent pas.
            old = [{'scope': 'session', 'period': 'session/ancienne', 'threshold': t} for t in (80, 100)]
            now = [{'scope': 'session', 'period': 'session/s1', 'threshold': t} for t in (80, 100)]
            return 200, {'alerts': old + (now if self.name == 'hote' and self.world.turn >= self.world.relief_at else [])}
        if path == '/api/v1/me/ai-requests':
            return 200, {'items': [{'id': 'provider-consent/1', 'status': 'accepted'}]}
        if path.startswith('/api/v1/me/ai-requests/'):
            assert body == {'decision': 'withdraw'} and self.name == 'joueur1'
            self.world.withdrawn = True
            return 200, {}
        raise AssertionError(path)


def team(world):
    return {role: FakeMember(world, role) for role in ('hote', 'joueur1', 'joueur2')}


def test_releve_puis_mj_humain_sans_erreur_pour_les_joueurs():
    world, report = World(relief_at=3), rf.Report()
    turns = rf.play(report, team(world), 's1', ['c1', 'c2'], sleep=lambda s: None)
    assert report.ok(), [c for c in report.checks if not c['ok']]
    assert len(turns) == 5 and turns[2]['relief'][0]['member'] == 'joueur1'
    assert turns[-1]['error'] == 'ai_gm_handed_over'


def test_une_erreur_vue_par_un_joueur_fait_echouer_la_recette():
    world, report = World(relief_at=3, error_at=2), rf.Report()
    rf.play(report, team(world), 's1', ['c1', 'c2'], sleep=lambda s: None)
    assert [c['id'] for c in report.checks if not c['ok']] == ['aucune-erreur-pour-les-joueurs']


def test_sans_releve_la_recette_echoue_et_s_arrete(monkeypatch):
    monkeypatch.setattr(rf, 'MAX_TURNS', 4)
    world, report = World(relief_at=99), rf.Report()
    rf.play(report, team(world), 's1', ['c1', 'c2'], sleep=lambda s: None)
    failed = {c['id'] for c in report.checks if not c['ok']}
    assert {'releve-cle-annoncee', 'alerte-80-pour-le-payeur'} <= failed and world.turn <= 5


def test_cout_mesure_de_la_seance_de_la_recette_seulement():
    class Payer:
        def __init__(self, name):
            self.name = name

        def browser(self, method, path, body=None):
            return 200, {'games': [{'sessions': [
                {'session_id': 'session/ancienne', 'spent_usd': 5, 'calls': 9, 'input_tokens': 9, 'output_tokens': 9},
                {'session_id': 'session/s1', 'spent_usd': 0.03, 'calls': 4, 'input_tokens': 40, 'output_tokens': 8}]}]}
    found = rf.costs({'hote': Payer('hote'), 'joueur1': Payer('joueur1')}, 's1')
    assert found['hote'] == {'spent_usd': 0.03, 'calls': 4, 'input_tokens': 40, 'output_tokens': 8}


class Deleting:
    def __init__(self, answers):
        self.name, self.answers, self.stored = 'hote', list(answers), True

    def browser(self, method, path, body=None):
        if method == 'DELETE':
            status = self.answers.pop(0) if self.answers else 503
            self.stored = self.stored and status not in (200, 204)
            return status, None
        return 200, {'items': [{'kind': 'claude_api'}] if self.stored else []}


def test_la_cle_de_test_est_supprimee_puis_relue_meme_apres_un_503():
    report, member = rf.Report(), Deleting([503, 204])
    rf.cleanup(report, {'hote': member}, sleep=lambda s: None)
    assert report.ok() and not member.stored


def test_une_cle_de_test_restee_enregistree_fait_echouer_la_recette():
    report = rf.Report()
    rf.cleanup(report, {'hote': Deleting([])}, sleep=lambda s: None)
    assert [c['id'] for c in report.checks if not c['ok']] == ['cle-supprimee-en-fin-hote']


def test_un_journal_illisible_n_est_jamais_compte_comme_lu(monkeypatch):
    monkeypatch.setattr(rf, 'production_refusals', lambda report, gm: None)
    report = rf.Report()
    rf.finish(report, [], {}, [('réponse', '{}')], [('journal rpg-hub', 'ok'), ('journal rpg-table', '')], None, KEY)
    assert [c['id'] for c in report.checks if not c['ok']] == ['aucune-cle-dans-les-journaux']


# ------------------------------------------------------------------------------------------------ rangement (YVE-571)
class SeatingMember:
    """Hub et characters pour `game()` : la partie est créée, deux fiches prises, puis le choix du fournisseur échoue."""
    log = None

    def __init__(self, name, log):
        self.name, self.sub, self.log = name, 'user/' + name, log

    def forget(self):
        pass

    def browser(self, method, path, body=None):
        return (500, {}) if path.endswith('/ai') else (200, {})

    def api(self, method, service, path, body=None):
        self.log.append((self.name, method, service, path))
        if path == '/api/v1/games':
            return 201, {'session_id': 'session/s1', 'campaign_id': 'campaign/c1', 'join_url': 'https://hub/join/T0K'}
        if path.endswith('/seat'):
            return 200, {'character_ref': 'characters:character/c-' + self.name}
        if service == 'characters':
            return (200, {'version': 2}) if method == 'GET' else (200, {'archived': True})
        if path.endswith('/context'):
            return 200, {'session': {'version': 3, 'state': 'running'}}
        return 200, {}


def test_la_recette_des_fournisseurs_range_sa_partie_et_ses_fiches_meme_quand_elle_echoue():
    log = []
    members = {role: SeatingMember(role, log) for role in ('hote', 'joueur1', 'joueur2')}
    cleanup = rf.recette_nettoyage.Nettoyage()
    with pytest.raises(RuntimeError, match='fournisseur et relève'):
        rf.game(rf.Report(), members, 'universe/demo', 'scenario/phare', 1.0, cleanup)
    cleanup.terminer()
    assert ('hote', 'PATCH', 'hub', '/api/v1/sessions/s1') in log
    assert [c[3] for c in log if c[1] == 'DELETE'] == ['/api/v1/characters/c-joueur1', '/api/v1/characters/c-joueur2']
    assert [c[0] for c in log if c[1] == 'DELETE'] == ['joueur1', 'joueur2']  # chacun archive la fiche qu'il possède


@pytest.mark.parametrize('fails', [False, True])
def test_run_local_range_sa_partie_et_ses_fiches_aussi_quand_la_recette_echoue(tmp_path, monkeypatch, fails):
    """Le branchement de `terminer()` dans les `finally` de run_local : retiré, ce test échoue."""
    sys.path.insert(0, str(ROOT / 'recette'))
    import support.stack as stack_module
    log = []

    class FakeStack:
        logs = {}

        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            return self

        def stop(self):
            pass

    def game(report, team, universe, scenario, cap, rangement):
        rangement.partie(team['hote'], 'session/s1', 'campaign/c1')
        for role in ('joueur1', 'joueur2'):
            rangement.personnage(team[role], 'characters:character/c-' + role, 'campaign/c1')
        return 's1', {}

    def play(*args, **kwargs):
        if fails:
            raise RuntimeError('tour refusé')
        return []

    monkeypatch.setattr(stack_module, 'Stack', FakeStack)
    monkeypatch.setattr(stack_module, 'missing_reason', lambda: None)
    monkeypatch.setattr(rf, 'LocalMember', lambda stack, user, recorded: SeatingMember(user, log))
    monkeypatch.setattr(rf.claude, 'LOCAL_USERS', {'hote': 'hote', 'joueur1': 'joueur1', 'joueur2': 'joueur2'})
    monkeypatch.setattr(rf.preprod, 'demo_package', lambda member: {'universe': {'id': 'universe/demo'}, 'scenario': 'x'})
    monkeypatch.setattr(rf.preprod, 'seed_universe', lambda *args: 'universe/demo')
    for name, fake in {'keys': lambda *a: None, 'game': game, 'play': play, 'costs': lambda *a: 0,
                       'cleanup': lambda *a, **k: None, 'close': lambda *a: None}.items():
        monkeypatch.setattr(rf, name, fake)
    if fails:
        with pytest.raises(RuntimeError, match='tour refusé'):
            rf.run_local(rf.Report(), KEY, 1.0, tmp_path)
    else:
        rf.run_local(rf.Report(), KEY, 1.0, tmp_path)
    assert ('hote', 'PATCH', 'hub', '/api/v1/sessions/s1') in log
    assert [c[3] for c in log if c[1] == 'DELETE'] == ['/api/v1/characters/c-joueur1', '/api/v1/characters/c-joueur2']

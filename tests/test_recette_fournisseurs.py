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

    def __init__(self, relief_at=3):
        self.relief_at, self.turn, self.withdrawn, self.events, self.handed = relief_at, 0, False, [], False

    def act(self):
        self.turn += 1
        seq = len(self.events)
        if self.withdrawn and not self.handed:
            self.handed = True
            self.events += [('ai.provider_relief', {'outcome': 'human'}), ('console.taken_over', {}),
                            ('action.failed', {'error_code': 'ai_gm_handed_over'})]
            return seq, 'failed', 'ai_gm_handed_over'
        self.events.append(('agent.narration', {'text': f'récit {self.turn}'}))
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
            alerts = [{'scope': 'session', 'threshold': 80}, {'scope': 'session', 'threshold': 100}]
            return 200, {'alerts': alerts if self.name == 'hote' and self.world.turn >= self.world.relief_at else []}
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


def test_sans_releve_la_recette_echoue_et_s_arrete(monkeypatch):
    monkeypatch.setattr(rf, 'MAX_TURNS', 4)
    world, report = World(relief_at=99), rf.Report()
    rf.play(report, team(world), 's1', ['c1', 'c2'], sleep=lambda s: None)
    failed = {c['id'] for c in report.checks if not c['ok']}
    assert {'releve-cle-annoncee', 'alerte-80-pour-le-payeur'} <= failed and world.turn <= 5

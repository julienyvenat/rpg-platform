"""Démo de recette jouée par des joueurs simulés (CDC « Parcours jusqu'à la première séance et démo de recette », lot 1).

Aucun service, conteneur ni réseau : les vérifications sont remplacées par des fausses, la table par un faux qui demande
des dés, docker par un faux exécuteur. Le jeu réel des 14 étapes se rejoue sur la pile locale :
`scripts/recette-demo.py local` (docs/demo-de-recette.md).
"""
import importlib.util
import json
import os
import sys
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
                     for p in ('arrivee', 'taverne', 'sentier', 'porte', 'combat', 'butin', 'fin', 'pupitre')]}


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
    assert rd.render(r).splitlines()[2].startswith('**Démo de recette : RÉUSSIE** — 14 étapes réussies, 0 échouées')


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
    assert '@sha256:' in rd.CAPTURE_IMAGE and argv[argv.index(rd.CAPTURE_IMAGE) - 2:] [0] != ''
    assert argv[argv.index('--network') + 1] == 'proxy-rpg-preprod' and argv[argv.index('--name') + 1].startswith('rpgplat-preprod-')
    assert {'--read-only', '--rm'} <= set(argv) and 'ALL' == argv[argv.index('--cap-drop') + 1]
    assert 'mot-de-passe-de-test' not in ' '.join(argv)  # jamais en argument (visible dans ps) : sur l'entrée standard
    job = json.loads(stdin)
    assert job['password'] == 'mot-de-passe-de-test' and job['table'] == 'https://table.preprod.jdr.example'
    assert job['session'] == 's1' and job['map_to'] == 'traefik'
    failing = rd.docker_capture('p', 'd', 'n', {'joueur1': ('u', 'p')}, folder,
                                lambda *a, **k: type('Done', (), {'returncode': 1, 'stdout': b''})())
    assert failing('x', 'joueur1', 's') is False  # une capture manquée ne fait jamais échouer la démo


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
        kw['prepare']()
        return d
    monkeypatch.setattr(rd, 'play', play)
    root = preprod_root(tmp_path)
    code = rd.main(['preprod', '-p', 'rpgplat-preprod', '--graine', '3', '--casser', 'porte-jet-cache'], root=root,
                   environ={}, runner=runner, now=NOW)
    assert code == 1  # une étape échouée : code 1, rapport rangé
    ups = [argv for argv in calls if 'up' in argv]
    assert len(ups) == 2 and 'deploy/preprod/recette-demo.yaml' in ups[0] and 'deploy/preprod/recette-demo.yaml' not in ups[1]
    assert ['docker', 'exec', 'rpgplat-preprod-rpg-gm-agents-1', 'rpg-gm-agents', 'prepare', '--limit', '50'] in calls
    report = (root / '.local/recettes-demo/recette-demo-20261204T150000Z/rapport.md').read_text()
    assert report.startswith('# Démo de recette') and 'graine 3' in report and 'porte-jet-cache' in report
    assert report in capsys.readouterr().out

"""État de la CI de chaque dépôt (CDC Intégration continue, lot 4 : CI-8 ; CDC Page santé : SA-10c)."""
import json
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'sante'))

from rpg_sante.api import creer_serveur  # noqa: E402
from rpg_sante.ci import DEPOTS, EtatCI  # noqa: E402
from rpg_sante.collecte import Collecteur  # noqa: E402
from rpg_sante.stockage import Stockage  # noqa: E402

API = 'https://api.github.com/repos/julienyvenat'
T0 = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
SHA = 'c' * 40


def run(nom, conclusion='success', statut='completed', ident=1):
    return {'id': ident, 'name': nom, 'head_sha': SHA, 'status': statut, 'conclusion': conclusion,
            'html_url': f'https://github.com/julienyvenat/rpg-hub/actions/runs/9/job/{ident}'}


class FauxGitHub:
    """Réponses par URL : (statut, corps) ; ETag rendu sur chaque 200, 304 si If-None-Match correspond."""

    def __init__(self, reponses):
        self.reponses, self.appels = reponses, []

    def __call__(self, url, entetes, delai):
        self.appels.append((url, dict(entetes)))
        statut, corps = self.reponses.get(url, (404, None))
        etag = f'"{hash(json.dumps(corps))}"'
        if statut == 200 and entetes.get('If-None-Match') == etag:
            return 304, None, {}
        return statut, corps, ({'ETag': etag} if statut == 200 else {})


def runs_main(depot, *runs):
    return {f'{API}/{depot}/commits/main/check-runs?per_page=100': (200, {'total_count': len(runs),
                                                                         'check_runs': list(runs)})}


def releve(reponses, depots=('rpg-hub',)):
    github = FauxGitHub(reponses)
    ci = EtatCI(depots=depots, ouvrir=github, horloge=lambda: T0)
    ci.relever_tout()
    return ci, github


def test_les_huit_depots_sont_suivis():
    assert DEPOTS == ('rpg-platform', 'rpg-rules', 'rpg-media', 'rpg-characters', 'rpg-codex', 'rpg-gm-agents',
                      'rpg-hub', 'rpg-table')


def test_main_verte():
    ci, github = releve(runs_main('rpg-hub', run('pytest'), run('rapides', ident=2)))
    (item,) = ci.lire()['items']
    assert item == {'repo': 'rpg-hub', 'level': 'green', 'sha': SHA, 'checked_at': '2026-12-15T09:00:00.000Z',
                    'url': f'https://github.com/julienyvenat/rpg-hub/commit/{SHA}/checks', 'failed': [], 'running': [],
                    'error': None}
    url, entetes = github.appels[0]
    assert 'Authorization' not in entetes  # dépôts publics : aucun jeton, aucun secret


def test_main_rouge_avec_le_test_en_echec():
    reponses = runs_main('rpg-hub', run('pytest (0)'), run('pytest (1)', 'failure', ident=7),
                         run('rapides', 'failure', ident=8))
    reponses[f'{API}/rpg-hub/check-runs/7/annotations'] = (200, [
        {'annotation_level': 'warning', 'message': 'Node.js 20 is deprecated.', 'path': '.github'},
        {'annotation_level': 'failure', 'message': 'Process completed with exit code 1.', 'path': '.github'},
        {'annotation_level': 'failure', 'message': 'FAILED tests/test_sante.py::test_voyant - AssertionError',
         'path': 'tests/test_sante.py', 'start_line': 12}])
    reponses[f'{API}/rpg-hub/check-runs/8/annotations'] = (200, [
        {'annotation_level': 'failure', 'message': 'Process completed with exit code 1.', 'path': '.github'}])
    ci, _ = releve(reponses)
    (item,) = ci.lire()['items']
    assert item['level'] == 'red'
    assert item['failed'] == [
        {'name': 'pytest (1)', 'url': 'https://github.com/julienyvenat/rpg-hub/actions/runs/9/job/7',
         'message': 'tests/test_sante.py:12 : FAILED tests/test_sante.py::test_voyant - AssertionError'},
        {'name': 'rapides', 'url': 'https://github.com/julienyvenat/rpg-hub/actions/runs/9/job/8', 'message': None}]


def test_seule_la_derniere_execution_d_un_job_compte():
    # Passage du lundi : `rapides` a deux exécutions sur le même commit, dans un ordre que GitHub ne garantit pas.
    for ancien, recent, niveau in (('failure', 'success', 'green'), ('success', 'failure', 'red')):
        ci, _ = releve(runs_main('rpg-hub', run('rapides', recent, ident=9), run('pytest', ident=2),
                                 run('rapides', ancien, ident=3)))
        (item,) = ci.lire()['items']
        assert item['level'] == niveau
        assert [echec['url'][-1] for echec in item['failed']] == (['9'] if niveau == 'red' else [])


def test_en_cours_et_absente():
    reponses = {**runs_main('rpg-hub', run('pytest', None, 'in_progress')), **runs_main('rpg-rules'),
                **runs_main('rpg-media', run('rapides')), **runs_main('rpg-codex', run('pytest', 'skipped'), run('rapides'))}
    ci, _ = releve(reponses, ('rpg-hub', 'rpg-rules', 'rpg-media', 'rpg-codex'))
    niveaux = {item['repo']: (item['level'], item['running']) for item in ci.lire()['items']}
    assert niveaux == {'rpg-hub': ('pending', ['pytest']), 'rpg-rules': ('missing', []), 'rpg-media': ('missing', []),
                       'rpg-codex': ('missing', [])}


def test_reponse_inattendue_sans_arret_de_la_passe():
    # Plus d'une page de jobs (un rouge pourrait être sur la suivante), annotation qui n'est pas un objet : la passe
    # continue pour les dépôts suivants.
    reponses = runs_main('rpg-hub', run('pytest'))
    reponses[f'{API}/rpg-hub/commits/main/check-runs?per_page=100'][1]['total_count'] = 101
    reponses.update(runs_main('rpg-rules', run('pytest', 'failure', ident=7)))
    reponses[f'{API}/rpg-rules/check-runs/7/annotations'] = (200, ['texte', None])
    reponses.update(runs_main('rpg-media', run('pytest')))
    ci, _ = releve(reponses, ('rpg-hub', 'rpg-rules', 'rpg-media'))
    items = {item['repo']: item for item in ci.lire()['items']}
    assert items['rpg-hub']['level'] == 'unknown' and items['rpg-hub']['error'] == 'GitHub : réponse incomplète'
    assert items['rpg-rules']['level'] == 'red' and items['rpg-rules']['failed'][0]['message'] is None
    assert items['rpg-media']['level'] == 'green'


def test_etag_un_releve_inchange_ne_coute_rien_et_garde_l_etat():
    ci, github = releve(runs_main('rpg-hub', run('pytest', 'failure', ident=7)))
    ci.relever_tout()
    assert len(github.appels) == 3  # check-runs, annotations, puis check-runs conditionnel (304) : pas d'annotations
    assert github.appels[2][1]['If-None-Match'].startswith('"')
    assert ci.lire()['items'][0]['level'] == 'red'


def test_github_injoignable_ou_limite_garde_le_dernier_etat_connu():
    ci, github = releve(runs_main('rpg-hub', run('pytest')))
    github.reponses = {f'{API}/rpg-hub/commits/main/check-runs?per_page=100': (403, None)}
    ci._etags.clear()
    ci.relever_tout()
    item = ci.lire()['items'][0]
    assert item['level'] == 'green' and item['error'] == 'GitHub : 403'

    def panne(url, entetes, delai):
        raise OSError('réseau coupé')
    neuf = EtatCI(depots=('rpg-hub',), ouvrir=panne, horloge=lambda: T0)
    neuf.relever_tout()
    item = neuf.lire()['items'][0]
    assert item['level'] == 'unknown' and item['error'] == 'GitHub injoignable' and item['checked_at'] is None


def test_route_reservee_au_hub(tmp_path):
    ci, _ = releve(runs_main('rpg-hub', run('pytest')))
    collecteur = Collecteur(Stockage(str(tmp_path / 's.sqlite')), [], '', ci=ci)
    serveur = creer_serveur(collecteur, 'jeton-api', hote='127.0.0.1', port=0)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        url = f'http://127.0.0.1:{serveur.server_port}/api/v1/ci'
        try:
            urllib.request.urlopen(url, timeout=5)
            raise AssertionError('route ouverte sans jeton')
        except urllib.error.HTTPError as erreur:
            assert erreur.code == 401
        requete = urllib.request.Request(url, headers={'Authorization': 'Bearer jeton-api'})
        with urllib.request.urlopen(requete, timeout=5) as reponse:
            corps = json.loads(reponse.read())
        assert [item['level'] for item in corps['items']] == ['green']
    finally:
        serveur.shutdown()
        serveur.server_close()


def test_sans_releve_configure_la_route_est_vide(tmp_path):
    collecteur = Collecteur(Stockage(str(tmp_path / 's.sqlite')), [], '')
    serveur = creer_serveur(collecteur, 'jeton-api', hote='127.0.0.1', port=0)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        requete = urllib.request.Request(f'http://127.0.0.1:{serveur.server_port}/api/v1/ci',
                                         headers={'Authorization': 'Bearer jeton-api'})
        with urllib.request.urlopen(requete, timeout=5) as reponse:
            assert json.loads(reponse.read()) == {'items': []}
    finally:
        serveur.shutdown()
        serveur.server_close()

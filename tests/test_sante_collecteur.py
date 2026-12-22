"""Collecteur de santé (CDC Page santé, lot 1) : mesures, journaux, voyant, API réservée au hub."""
import json
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'sante'))

from rpg_sante import __main__ as cli  # noqa: E402
from rpg_sante import etat  # noqa: E402
from rpg_sante.api import creer_serveur  # noqa: E402
from rpg_sante.collecte import Cible, Collecteur, lire_cibles  # noqa: E402
from rpg_sante.stockage import Stockage, nettoyer_ligne  # noqa: E402

JETON = 'jeton-sonde-test'
T0 = datetime(2026, 12, 5, 21, 0, tzinfo=timezone.utc)


class Horloge:
    def __init__(self, moment=T0):
        self.moment = moment

    def __call__(self):
        return self.moment

    def avancer(self, secondes):
        self.moment += timedelta(seconds=secondes)


def corps_sante(service, **extra):
    return {'status': 'ok', 'service': service, 'version': 'a' * 40, 'started_at': '2026-12-05T20:00:00.000Z',
            'dependencies': {'database': {'status': 'ok', 'latency_ms': 1}}, **extra}


class FauxReseau:
    """Remplace HTTP : réponses par URL, ou panne (OSError) quand `panne` est vrai."""

    def __init__(self, reponses):
        self.reponses, self.panne, self.appels = reponses, False, []

    def __call__(self, url, entetes, delai):
        self.appels.append((url, dict(entetes)))
        if self.panne:
            raise OSError('connexion refusée')
        for prefixe, reponse in self.reponses.items():
            if url.startswith(prefixe):
                reponse = reponse() if callable(reponse) else reponse
                return 200, json.dumps(reponse).encode()
        return 404, b''


@pytest.fixture
def stockage(tmp_path):
    return Stockage(str(tmp_path / 'sante.sqlite'))


def collecteur(stockage, reseau, horloge, cibles=('rpg-media',)):
    return Collecteur(stockage, [Cible(nom, f'http://{nom}:8000', f'{nom[4:]}.exemple.test') for nom in cibles], JETON,
                      ouvrir=reseau, horloge=horloge)


def test_cibles_et_entetes_de_sonde():
    cibles = lire_cibles('rpg-hub=http://rpg-hub:8000, rpg-table=http://rpg-table:8000/', 'jdr.exemple.test')
    assert cibles == [Cible('rpg-hub', 'http://rpg-hub:8000', 'hub.jdr.exemple.test'),
                      Cible('rpg-table', 'http://rpg-table:8000', 'table.jdr.exemple.test')]
    with pytest.raises(ValueError):
        lire_cibles('rpg-hub=file:///etc/passwd')


def test_mesure_enregistree_avec_version_dependances_et_jeton(stockage):
    reseau, horloge = FauxReseau({'http://rpg-media:8000/healthz': corps_sante('rpg-media')}), Horloge()
    c = collecteur(stockage, reseau, horloge)
    c.mesurer()
    _, entetes = reseau.appels[0]
    assert entetes['Host'] == 'media.exemple.test' and entetes['X-Sante-Token'] == JETON
    [mesure] = stockage.mesures('rpg-media')
    assert mesure['ok'] and mesure['version'] == 'a' * 40 and mesure['started_at'] == '2026-12-05T20:00:00.000Z'
    assert mesure['dependencies'] == {'database': {'status': 'ok', 'latency_ms': 1}}
    assert isinstance(mesure['latency_ms'], int) and mesure['ts'] == '2026-12-05T21:00:00.000Z'
    assert c.etat()['level'] == 'green'
    assert c.etat()['message'] == {'fr': 'Tout fonctionne normalement.', 'en': 'Everything is working normally.'}


class ServiceLent(BaseHTTPRequestHandler):
    delai = 0.0

    def do_GET(self):
        time.sleep(type(self).delai)
        donnees = json.dumps(corps_sante('rpg-media')).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(donnees)))
        self.end_headers()
        self.wfile.write(donnees)

    def log_message(self, *_):
        pass


def test_voyant_orange_sur_lenteur_simulee(stockage, monkeypatch):
    """§13 : le voyant passe à l'orange sur lenteur simulée (vrai service HTTP, temps mesuré par le collecteur)."""
    monkeypatch.setattr(etat, 'LENT_MS', 150)
    serveur = ThreadingHTTPServer(('127.0.0.1', 0), ServiceLent)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        c = Collecteur(stockage, [Cible('rpg-media', f'http://127.0.0.1:{serveur.server_port}')], JETON)
        for _ in range(3):
            c.mesurer()
        assert c.etat()['level'] == 'green'
        ServiceLent.delai = 0.3
        for _ in range(3):
            c.mesurer()
        resultat = c.etat()
        assert resultat['level'] == 'orange'
        assert resultat['services']['rpg-media'] == {'level': 'orange', 'reason': 'temps de réponse lent'}
        assert resultat['message'] == {'fr': 'Les images et les voix sont lentes en ce moment.',
                                       'en': 'Images and voices are slow right now.'}
    finally:
        ServiceLent.delai = 0.0
        serveur.shutdown()


def test_tombe_apres_deux_minutes_sans_reponse(stockage):
    """SA-16 : orange tant que la panne dure moins de 2 minutes, rouge ensuite."""
    reseau, horloge = FauxReseau({'http://rpg-gm-agents:8000/healthz': corps_sante('rpg-gm-agents')}), Horloge()
    c = collecteur(stockage, reseau, horloge, cibles=('rpg-gm-agents',))
    c.mesurer()
    reseau.panne = True
    for _ in range(3):  # 90 s sans réponse
        horloge.avancer(30)
        c.mesurer()
    assert c.etat()['services']['rpg-gm-agents']['level'] == 'orange'
    horloge.avancer(30)
    c.mesurer()
    resultat = c.etat()
    assert resultat['level'] == 'red'
    assert resultat['message']['fr'] == 'Le MJ IA est indisponible pour le moment.'
    reseau.panne = False
    horloge.avancer(30)
    c.mesurer()
    assert c.etat()['level'] == 'green'


def test_etat_inconnu_si_collecte_arretee(stockage):
    """Robustesse : collecte arrêtée = « état inconnu », jamais un faux vert."""
    reseau, horloge = FauxReseau({'http://rpg-media:8000/healthz': corps_sante('rpg-media')}), Horloge()
    c = collecteur(stockage, reseau, horloge)
    assert c.etat()['level'] == 'unknown'  # aucune passe encore
    c.mesurer()
    assert c.etat()['level'] == 'green'
    horloge.avancer(3 * 30 + 1)  # plus aucune passe depuis 3 intervalles
    resultat = c.etat()
    assert resultat['level'] == 'unknown'
    assert resultat['message'] == {'fr': 'État de la plateforme inconnu pour le moment.',
                                   'en': 'Platform status is unknown right now.'}
    assert resultat['services']['rpg-media']['level'] == 'unknown'


def test_dependance_en_panne_rouge_et_degradee_orange(stockage):
    horloge = Horloge()
    corps = corps_sante('rpg-hub', status='degraded', dependencies={'database': {'status': 'down', 'latency_ms': 3}})
    c = collecteur(stockage, FauxReseau({'http://rpg-hub': corps}), horloge, cibles=('rpg-hub',))
    c.mesurer()
    assert c.etat()['services']['rpg-hub'] == {'level': 'red', 'reason': 'dépendance en panne'}
    corps['dependencies'] = {'database': {'status': 'degraded', 'latency_ms': 3}}
    horloge.avancer(30)
    c.mesurer()
    assert c.etat()['services']['rpg-hub']['level'] == 'orange'


def test_fournisseur_ia_en_echec_et_file_pleine_passent_a_l_orange(stockage):
    horloge = Horloge()
    ia = {'provider': 'openrouter', 'kind': 'narrator', 'session_id': None, 'calls': 0, 'errors': 0, 'slow': 0,
          'relays': 0, 'last_error_at': None}
    corps = corps_sante('rpg-gm-agents', metrics={'ai_providers': [ia]})
    c = collecteur(stockage, FauxReseau({'http://rpg-gm-agents': lambda: corps}), horloge, cibles=('rpg-gm-agents',))
    c.mesurer()
    ia.update(calls=4, errors=1)
    horloge.avancer(30)
    c.mesurer()
    assert c.etat()['level'] == 'green'
    ia.update(calls=8, errors=5)
    horloge.avancer(30)
    c.mesurer()
    assert c.etat()['services']['rpg-gm-agents'] == {'level': 'orange', 'reason': "fournisseur d'IA openrouter en échec"}

    file = corps_sante('rpg-media', metrics={'jobs': {'queued': {'image': 15, 'speech': 5, 'sound': 0}}})
    m = collecteur(stockage, FauxReseau({'http://rpg-media': file}), horloge)
    m.mesurer()
    assert m.etat()['services']['rpg-media']['reason'] == 'file des images et voix pleine'

    # Musique générée : un lot de nuit en file est compté, mais ne fait jamais une file « pleine ».
    nuit = corps_sante('rpg-media', metrics={'jobs': {'queued': {'image': 1, 'speech': 0, 'sound': 0, 'music': 40}}})
    n = collecteur(stockage, FauxReseau({'http://rpg-media': nuit}), horloge)
    n.mesurer()
    assert n.etat()['services']['rpg-media']['level'] == 'green'
    assert 40 in [m['metrics'].get('jobs', {}).get('queued', {}).get('music') for m in stockage.mesures('rpg-media')]


def test_aucune_cle_ni_montant_dans_les_mesures(stockage):
    """CDC : jamais les clés ni les montants des membres dans les mesures, même si un service les envoyait."""
    sentinelles = ('sk-or-v1-SENTINELLE', 'MONTANT-SENTINELLE', 'Clé de Julien', 'PROMPT-SENTINELLE')
    metrics = {
        'api_key': sentinelles[0], 'cost_eur': 12.5,
        'ai_providers': [{'provider': 'Clé de Julien', 'kind': 'narrator', 'session_id': 'session/1', 'calls': 3,
                          'errors': 1, 'slow': 0, 'relays': 0, 'last_error_at': None, 'cost_eur': 3.2,
                          'key': sentinelles[0], 'amount': sentinelles[1], 'prompt': sentinelles[3]}],
        'jobs': {'queued': {'image': 1, 'speech': 0, 'sound': 0, 'prompt': sentinelles[3]}, 'price': 9},
        'connections': {'active_sessions': 1, 'connections': 2, 'latency_ms_p50': 40, 'latency_ms_max': 80,
                        'sessions': [{'session_id': 'session/1', 'connections': 2, 'latency_ms_p50': 40,
                                      'player': sentinelles[2]}]},
    }
    corps = corps_sante('rpg-media', metrics=metrics, secret=sentinelles[0])
    collecteur(stockage, FauxReseau({'http://rpg-media': corps}), Horloge()).mesurer()
    [mesure] = stockage.mesures('rpg-media')
    texte = json.dumps(mesure, ensure_ascii=False)
    for sentinelle in sentinelles:
        assert sentinelle not in texte
    assert 'cost' not in texte and 'amount' not in texte and 'price' not in texte and '12.5' not in texte
    assert mesure['metrics']['ai_providers'][0]['provider'] is None
    assert mesure['metrics']['ai_providers'][0]['calls'] == 3


def test_aucun_montant_dans_les_journaux_releves():
    """Filet du collecteur : les lignes de budget de rpg-gm-agents (`spent`, `limit`) perdent leurs montants."""
    alerte = {'event': 'llm.budget.alert', 'level': 'warning', 'scope': 'month', 'unit': 'eur', 'spent': 40.12,
              'limit': 50.0, 'cost_eur': 0.3, 'error_type': 'ConnectError'}
    assert nettoyer_ligne(alerte) == {'event': 'llm.budget.alert', 'level': 'warning', 'scope': 'month',
                                      'unit': 'eur', 'error_type': 'ConnectError'}
    assert nettoyer_ligne({'event': 'budget.exceeded', 'budget_eur': 5, 'spent': 7.5}) == {'event': 'budget.exceeded'}

def test_journaux_releves_filtrables_et_reprise_apres_redemarrage(stockage):
    lignes = [
        {'seq': 1, 'timestamp': '2026-12-05T21:00:01.000Z', 'level': 'info', 'service': 'rpg-table',
         'event': 'ws.command', 'message': 'WebSocket command handled', 'request_id': 'r-1', 'session_id': 's-1',
         'user_id': 'user/1'},
        {'seq': 2, 'timestamp': '2026-12-05T21:00:02.000Z', 'level': 'ERROR', 'service': 'rpg-table',
         'event': 'http.request', 'message': 'HTTP request handled', 'request_id': 'r-2', 'api_key': 'sk-SENTINELLE'},
    ]
    reponse = {'instance': 'inst-A', 'next': 2, 'lost': 0, 'lines': lignes}
    reseau = FauxReseau({'http://rpg-table:8000/healthz/journaux': lambda: reponse})
    c = collecteur(stockage, reseau, Horloge(), cibles=('rpg-table',))
    assert c.relever_tout() == 2
    assert 'after=0' in reseau.appels[-1][0] and reseau.appels[-1][1]['X-Sante-Token'] == JETON
    assert [l['request_id'] for l in stockage.journaux(session_id='s-1')] == ['r-1']
    assert [l['request_id'] for l in stockage.journaux(niveau='warning')] == ['r-2']
    assert stockage.journaux(service='rpg-table', request_id='r-1')[0]['level'] == 'info'
    assert 'SENTINELLE' not in json.dumps(stockage.journaux())
    # Relève suivante : reprise après le curseur.
    reponse.update(lines=[], next=2)
    c.relever_tout()
    assert 'after=2' in reseau.appels[-1][0]
    # Service redémarré : autre instance, on repart de zéro.
    reponse.update(instance='inst-B', next=1, lines=[dict(lignes[0], seq=1, request_id='r-3')])
    c.relever_tout()
    assert 'after=0' in reseau.appels[-1][0]
    assert {l['request_id'] for l in stockage.journaux()} == {'r-1', 'r-2', 'r-3'}


def _get(port, chemin, jeton=None):
    entetes = {'Authorization': f'Bearer {jeton}'} if jeton is not None else {}
    try:
        with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{port}{chemin}', headers=entetes),
                                    timeout=5) as reponse:
            return reponse.status, json.loads(reponse.read())
    except urllib.error.HTTPError as erreur:
        return erreur.code, json.loads(erreur.read())


@pytest.fixture
def api(stockage):
    reseau = FauxReseau({'http://rpg-media:8000/healthz': corps_sante('rpg-media')})
    c = collecteur(stockage, reseau, Horloge(datetime.now(timezone.utc)))
    c.mesurer()

    def lancer(jeton_api):
        serveur = creer_serveur(c, jeton_api, hote='127.0.0.1', port=0, version='b' * 40)
        threading.Thread(target=serveur.serve_forever, daemon=True).start()
        lances.append(serveur)
        return serveur.server_port

    lances = []
    yield lancer
    for serveur in lances:
        serveur.shutdown()
        serveur.server_close()


def test_api_reservee_au_jeton_du_hub(api):
    port = api('jeton-api-test')
    statut, corps = _get(port, '/healthz')
    assert statut == 200 and corps['service'] == 'rpg-sante' and corps['version'] == 'b' * 40
    for chemin in ('/api/v1/status', '/api/v1/services', '/api/v1/measures', '/api/v1/logs', '/api/v1/backup',
                   '/api/v1/alerts', '/api/v1/history'):
        assert _get(port, chemin)[0] == 401
        assert _get(port, chemin, 'mauvais')[0] == 401
        assert _get(port, chemin, 'jeton-api-test')[0] == 200
    statut, corps = _get(port, '/api/v1/status', 'jeton-api-test')
    assert corps['level'] == 'green' and corps['services']['rpg-media']['level'] == 'green'
    statut, corps = _get(port, '/api/v1/measures?service=rpg-media&limit=0', 'jeton-api-test')
    assert statut == 422 and corps['error']['code'] == 'validation_error' and corps['request_id']
    assert _get(port, '/nulle-part', 'jeton-api-test')[1]['error']['code'] == 'not_found'
    assert _get(port, '/api/v1/alerts', 'jeton-api-test')[1] == {'items': []}
    assert _get(port, '/api/v1/history?service=rpg-media', 'jeton-api-test')[1] == {'items': []}


def test_api_fermee_sans_jeton_configure(api):
    port = api('')
    assert _get(port, '/api/v1/status', '')[0] == 401
    assert _get(port, '/api/v1/status')[0] == 401


def test_sauvegarde_enregistree_par_la_commande(tmp_path, monkeypatch, api):
    monkeypatch.setenv('SANTE_DATA_DIR', str(tmp_path))
    cli.main(['backup', 'failed'])
    cli.main(['backup', 'ok', '123456'])
    derniere = Stockage(str(tmp_path / 'sante.sqlite')).derniere_sauvegarde()
    assert derniere['ok'] is True and derniere['size_bytes'] == 123456 and derniere['at'].endswith('Z')
    with pytest.raises(SystemExit):
        cli.main(['backup', 'peut-etre'])


def test_une_reponse_http_invalide_ne_bloque_pas_la_passe(stockage):
    """Un service qui répond n'importe quoi est compté en échec ; les autres sont mesurés et la passe est notée."""
    import http.client

    def ouvrir(url, entetes, delai):
        if url.startswith('http://rpg-table'):
            raise http.client.BadStatusLine('n importe quoi')
        return 200, json.dumps(corps_sante('rpg-hub')).encode()

    c = collecteur(stockage, ouvrir, Horloge(), cibles=('rpg-hub', 'rpg-table'))
    c.mesurer()
    assert c.derniere_passe is not None
    assert stockage.mesures('rpg-hub')[0]['ok'] and not stockage.mesures('rpg-table')[0]['ok']
    assert c.relever_tout() == 0


def mesures_table(ouverture, vue):
    def ligne(objectif, valeurs):
        return {'target_ms': objectif, 'count': len(valeurs), 'p50_ms': round(statistics.median(valeurs)) if valeurs else None,
                'max_ms': max(valeurs, default=None), 'over_target': sum(v > objectif for v in valeurs)}
    return {'window_s': 3600, 'table_open': ligne(3000, ouverture), 'view_switch': ligne(1000, vue)}


def test_temps_d_ouverture_et_de_vue_gardes_sans_identite(stockage):
    """Accès rapide aux tables, lot 1 (ART-6, SA-10b) : la mesure de la table passe la liste blanche, rien d'autre."""
    timings = mesures_table([1200, 2500, 4100], [300, 1500])
    timings['table_open'].update(player='SENTINELLE-JOUEUR', session_id='session/1')
    timings['secret'] = 'SENTINELLE-SECRET'
    corps = corps_sante('rpg-table', metrics={'timings': timings})
    collecteur(stockage, FauxReseau({'http://rpg-table': corps}), Horloge(), cibles=('rpg-table',)).mesurer()
    [mesure] = stockage.mesures('rpg-table')
    assert mesure['metrics']['timings'] == {
        'window_s': 3600,
        'table_open': {'target_ms': 3000, 'count': 3, 'p50_ms': 2500, 'max_ms': 4100, 'over_target': 1},
        'view_switch': {'target_ms': 1000, 'count': 2, 'p50_ms': 900, 'max_ms': 1500, 'over_target': 1}}
    assert 'SENTINELLE' not in json.dumps(mesure) and 'session/1' not in json.dumps(mesure)


@pytest.mark.parametrize('ouverture, vue, raison', [
    ([3500, 4000, 5000], [], "ouverture des tables au-delà de 3 s"),
    ([], [1200, 1500, 800], 'changement de vue au-delà de 1 s'),
])
def test_depassement_durable_des_objectifs_passe_a_l_orange(stockage, ouverture, vue, raison):
    corps = corps_sante('rpg-table', metrics={'timings': mesures_table(ouverture, vue)})
    c = collecteur(stockage, FauxReseau({'http://rpg-table': corps}), Horloge(), cibles=('rpg-table',))
    c.mesurer()
    etat_table = c.etat()
    assert etat_table['services']['rpg-table'] == {'level': 'orange', 'reason': raison}
    assert etat_table['message']['fr'] == 'La table de jeu est lente en ce moment.'


@pytest.mark.parametrize('ouverture, vue', [
    ([9000, 9000], [5000, 5000]),  # deux mesures lentes ne font pas un dépassement durable
    ([1000, 2000, 9000], [200, 300, 4000]),  # une ouverture lente isolée : la médiane reste sous l'objectif
    ([3000, 3000, 3000], [1000, 1000, 1000]),  # une médiane égale à l'objectif le tient encore
])
def test_depassement_isole_reste_vert(stockage, ouverture, vue):
    corps = corps_sante('rpg-table', metrics={'timings': mesures_table(ouverture, vue)})
    c = collecteur(stockage, FauxReseau({'http://rpg-table': corps}), Horloge(), cibles=('rpg-table',))
    c.mesurer()
    assert c.etat()['services']['rpg-table'] == {'level': 'green', 'reason': 'normal'}

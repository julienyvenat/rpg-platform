"""Rétention du collecteur (CDC Page santé, lot 5, SA-19 à SA-21) : détail 14 jours, puis compressé jusqu'à 60 jours,
effacé au-delà."""
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'sante'))

from rpg_sante.etat import iso  # noqa: E402
from rpg_sante.stockage import Stockage  # noqa: E402

from test_sante_collecteur import T0  # noqa: E402


@pytest.fixture
def stockage(tmp_path):
    return Stockage(str(tmp_path / 'sante.sqlite'))


def il_y_a(jours, secondes=0):
    return iso(T0 - timedelta(days=jours, seconds=secondes))


def mesure(ts, ok=True, latence=100):
    return {'ts': ts, 'service': 'rpg-media', 'ok': ok, 'latency_ms': latence if ok else None, 'status': 'ok',
            'metrics': {'jobs': {'queued': {'image': 1}}}}


def ligne(ts, niveau, request_id):
    return {'timestamp': ts, 'level': niveau, 'service': 'rpg-table', 'event': 'ws.command', 'message': 'm',
            'request_id': request_id, 'session_id': 'session/1'}


def test_apres_14_jours_compresse_apres_60_jours_efface(stockage):
    """§13 : après 14 jours les données sont compressées ; après 60 jours, effacées."""
    # Mesures : une récente, un créneau de 5 minutes vieux de 20 jours (trois relevés dont un en échec), une de 61 jours.
    base = T0 - timedelta(days=20)
    base = base.replace(minute=10, second=0)
    for secondes, ok, latence in ((0, True, 100), (30, True, 300), (60, False, None), (300, True, 50)):
        stockage.ajouter_mesure(mesure(iso(base + timedelta(seconds=secondes)), ok, latence))
    stockage.ajouter_mesure(mesure(il_y_a(1)))
    stockage.ajouter_mesure(mesure(il_y_a(61)))
    # Journaux : récents (tout gardé), vieux de 20 jours (seules les erreurs restent), vieux de 61 jours (effacés).
    stockage.ajouter_journaux('rpg-table', [ligne(il_y_a(1), 'info', 'r-recent'), ligne(il_y_a(20), 'info', 'r-info'),
                                            ligne(il_y_a(20), 'ERROR', 'r-erreur'), ligne(il_y_a(61), 'ERROR', 'r-vieux')])
    stockage.noter_sauvegarde(il_y_a(61), True, 1)
    stockage.noter_sauvegarde(il_y_a(2), True, 2)
    stockage.ouvrir_alerte('panne:rpg-media', 'normal', 'rpg-media ne répond plus', '', il_y_a(62))
    vieille = stockage.alertes()[0]
    stockage.clore_alerte(vieille['id'], il_y_a(61))
    stockage.ouvrir_alerte('sauvegarde', 'normal', 'Sauvegarde échouée', '', il_y_a(20))

    bilan = stockage.compacter(T0)

    assert [m['ts'] for m in stockage.mesures()] == [il_y_a(1)]  # détail : 14 derniers jours seulement
    historique = stockage.historique(service='rpg-media')
    assert historique == [
        {'service': 'rpg-media', 'ts': iso(base + timedelta(minutes=5)), 'samples': 1, 'failures': 0,
         'latency_avg_ms': 50, 'latency_max_ms': 50},
        {'service': 'rpg-media', 'ts': iso(base), 'samples': 3, 'failures': 1, 'latency_avg_ms': 200,
         'latency_max_ms': 300}]
    assert [l['request_id'] for l in stockage.journaux()] == ['r-recent', 'r-erreur']
    assert stockage.journaux(request_id='r-erreur')[0]['level'] == 'ERROR'
    assert stockage.journaux(niveau='error', session_id='session/1')[0]['request_id'] == 'r-erreur'
    assert stockage.journaux(depuis=il_y_a(2))[0]['request_id'] == 'r-recent'
    assert [a['key'] for a in stockage.alertes()] == ['sauvegarde']
    assert stockage.derniere_sauvegarde()['size_bytes'] == 2
    assert bilan == {'measures_compressed': 5, 'logs_compressed': 2, 'logs_deleted': 3, 'purged': 4}
    # Compresser deux fois ne double rien.
    assert stockage.compacter(T0)['measures_compressed'] == 0
    assert len(stockage.historique()) == 2


def test_journaux_archives_compresses_dans_la_base(stockage):
    """Les erreurs gardées au-delà de 14 jours sont stockées compressées (zlib), pas en clair."""
    stockage.ajouter_journaux('rpg-table', [dict(ligne(il_y_a(20), 'ERROR', 'r-erreur'), message='x' * 2000)])
    stockage.compacter(T0)
    [(brut,)] = stockage._db.execute('SELECT line FROM logs_archive').fetchall()
    assert isinstance(brut, bytes) and len(brut) < 300
    assert stockage.journaux()[0]['message'] == 'x' * 2000


def test_creneau_a_cheval_sur_deux_passes(stockage):
    """Un créneau de 5 minutes compressé en deux passes reste une seule ligne, moyennes justes."""
    base = (T0 - timedelta(days=14)).replace(minute=0, second=0)
    stockage.ajouter_mesure(mesure(iso(base), latence=100))
    stockage.ajouter_mesure(mesure(iso(base + timedelta(minutes=2)), latence=300))
    stockage.compacter(base + timedelta(days=14, minutes=1))
    stockage.compacter(base + timedelta(days=14, minutes=5))
    [creneau] = stockage.historique()
    assert creneau['samples'] == 2 and creneau['latency_avg_ms'] == 200


def test_la_derniere_sauvegarde_reste_meme_vieille_de_60_jours(stockage):
    """Une sauvegarde échouée il y a 61 jours, et aucune depuis : l'alerte ne se ferme pas sur un oubli de l'historique."""
    stockage.noter_sauvegarde(il_y_a(70), True, 1)
    stockage.noter_sauvegarde(il_y_a(61), False, None)
    stockage.compacter(T0)
    assert stockage.derniere_sauvegarde() == {'at': il_y_a(61), 'ok': False, 'size_bytes': None}


def test_erreurs_archivees_de_meme_horodatage_dans_l_ordre(stockage):
    ts = il_y_a(20)
    stockage.ajouter_journaux('rpg-table', [ligne(ts, 'ERROR', f'r-{n}') for n in range(3)])
    stockage.compacter(T0)
    assert [l['request_id'] for l in stockage.journaux()] == ['r-2', 'r-1', 'r-0']
    assert [l['request_id'] for l in stockage.journaux(limite=1)] == ['r-2']

"""Alertes Pushover du collecteur (CDC Page santé, lot 4, SA-13 à SA-17) : urgent / normal, seuil 2 minutes, une seule
alerte par problème, puis retour à la normale."""
import http.client
import json
import sys
import urllib.parse
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'sante'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rpg_sante import alertes as module  # noqa: E402
from rpg_sante.alertes import Alertes, envoyeur_pushover  # noqa: E402
from rpg_sante.collecte import Cible, Collecteur  # noqa: E402
from rpg_sante.stockage import Stockage  # noqa: E402
from test_sante_collecteur import JETON, T0, FauxReseau, Horloge, corps_sante  # noqa: E402

SERVICES = ('rpg-hub', 'rpg-table', 'rpg-gm-agents', 'rpg-media')


class FauxPushover:
    def __init__(self):
        self.envois, self.panne = [], False

    def __call__(self, titre, message, priorite):
        if self.panne:
            return False
        self.envois.append({'titre': titre, 'message': message, 'priorite': priorite})
        return True


@pytest.fixture
def stockage(tmp_path):
    return Stockage(str(tmp_path / 'sante.sqlite'))


def pile(stockage, corps=None, disque=None):
    corps = {nom: corps_sante(nom) for nom in SERVICES} | (corps or {})
    reseau = FauxReseau({f'http://{nom}:8000/healthz': (lambda nom=nom: corps[nom]) for nom in SERVICES})
    horloge, pushover = Horloge(), FauxPushover()
    c = Collecteur(stockage, [Cible(nom, f'http://{nom}:8000') for nom in SERVICES], JETON, ouvrir=reseau,
                   horloge=horloge, alertes=Alertes(stockage, pushover, disque=disque or (lambda: None)))
    return c, reseau, horloge, pushover, corps


class ReseauPartiel(FauxReseau):
    """Un seul service en panne : les autres répondent."""

    def __init__(self, reseau, en_panne):
        super().__init__(reseau.reponses)
        self.en_panne = en_panne

    def __call__(self, url, entetes, delai):
        if self.en_panne and url.startswith(f'http://{self.en_panne}:'):
            raise OSError('connexion refusée')
        return super().__call__(url, entetes, delai)


def passer(c, horloge, secondes, pas=30):
    for _ in range(secondes // pas):
        horloge.avancer(pas)
        c.mesurer()


def test_panne_de_gm_agents_en_partie_une_seule_alerte_urgente_puis_retour(stockage):
    """§13 : panne simulée de gm-agents pendant une partie : alerte urgente en 2 à 3 minutes, une seule, puis retour."""
    phare = {'session_id': 'session/6f1c', 'name': 'Le Phare des Brumes'}
    c, reseau, horloge, pushover, corps = pile(stockage, {'rpg-hub': corps_sante('rpg-hub', metrics={'sessions': [phare]})})
    c.ouvrir = partiel = ReseauPartiel(reseau, None)
    c.mesurer()
    panne_a = horloge.moment + timedelta(seconds=10)
    partiel.en_panne = 'rpg-gm-agents'
    passer(c, horloge, 90)
    assert pushover.envois == []  # moins de 2 minutes : rien
    passer(c, horloge, 90)
    [alerte] = pushover.envois
    assert alerte == {'titre': 'URGENT — rpg-gm-agents ne répond plus',
                      'message': 'Partie en cours : « Le Phare des Brumes ».', 'priorite': 1}
    [ouverte] = stockage.alertes()
    delai = (module.horodatage(ouverte['opened_at']) - panne_a).total_seconds()
    assert 120 <= delai <= 180
    passer(c, horloge, 600)  # la panne dure : aucun doublon
    assert len(pushover.envois) == 1
    partiel.en_panne = None
    passer(c, horloge, 90)
    assert len(pushover.envois) == 2
    retour = pushover.envois[1]
    assert retour['titre'] == 'Retour à la normale' and retour['priorite'] == 0
    assert retour['message'].startswith('rpg-gm-agents ne répond plus : résolu après ')
    [close] = stockage.alertes()
    assert close['level'] == 'urgent' and close['resolved_at'] and close['resolved_sent_at']
    passer(c, horloge, 600)
    assert len(pushover.envois) == 2


def test_panne_hors_partie_normale_et_hub_tombe_urgent(stockage):
    c, reseau, horloge, pushover, _ = pile(stockage, {'rpg-hub': corps_sante('rpg-hub', metrics={'sessions': []})})
    c.ouvrir = partiel = ReseauPartiel(reseau, 'rpg-media')
    passer(c, horloge, 180)
    assert pushover.envois == [{'titre': 'rpg-media ne répond plus', 'message': 'Aucune partie en cours.', 'priorite': 0}]
    partiel.en_panne = 'rpg-hub'
    passer(c, horloge, 180)
    assert pushover.envois[-1]['titre'] == 'URGENT — Production tombée (rpg-hub ne répond plus)'
    assert pushover.envois[-1]['priorite'] == 1


def test_partie_en_cours_lue_sur_la_table_si_le_hub_ne_dit_rien(stockage):
    table = corps_sante('rpg-table', metrics={'connections': {'sessions': [
        {'session_id': 'session/6f1c', 'connections': 3, 'latency_ms_p50': 40},
        {'session_id': 'session/vide', 'connections': 0, 'latency_ms_p50': None}]}})
    c, reseau, horloge, pushover, _ = pile(stockage, {'rpg-table': table})
    c.ouvrir = ReseauPartiel(reseau, None)
    c.mesurer()
    c.ouvrir.en_panne = 'rpg-gm-agents'
    passer(c, horloge, 180)
    assert pushover.envois[0]['message'] == 'Partie en cours : « session/6f1c ».' and pushover.envois[0]['priorite'] == 1


def test_base_en_panne_une_seule_alerte_pour_tous_les_services(stockage):
    """SA-17 : Postgres tombé = un problème, même si le hub, la table et le codex le signalent chacun."""
    base = {'database': {'status': 'down', 'latency_ms': 5}}
    corps = {nom: corps_sante(nom, status='degraded', dependencies=base) for nom in ('rpg-hub', 'rpg-table')}
    c, _, horloge, pushover, _ = pile(stockage, corps)
    passer(c, horloge, 300)
    assert pushover.envois == [{'titre': 'URGENT — Production tombée (database en panne : rpg-hub, rpg-table)',
                                'message': 'Aucune partie en cours.', 'priorite': 1}]


def test_panne_normale_devient_urgente_si_une_partie_commence(stockage):
    """SA-14 : la partie commence pendant la panne : l'alerte est renvoyée une fois, en urgent."""
    hub = corps_sante('rpg-hub', metrics={'sessions': []})
    c, reseau, horloge, pushover, corps = pile(stockage, {'rpg-hub': hub})
    c.ouvrir = ReseauPartiel(reseau, 'rpg-gm-agents')
    passer(c, horloge, 180)
    assert [e['priorite'] for e in pushover.envois] == [0]
    hub['metrics'] = {'sessions': [{'session_id': 'session/6f1c', 'name': 'Le Phare des Brumes'}]}
    passer(c, horloge, 300)
    assert pushover.envois[1] == {'titre': 'URGENT — rpg-gm-agents ne répond plus',
                                  'message': 'Partie en cours : « Le Phare des Brumes ».', 'priorite': 1}
    assert len(pushover.envois) == 2 and len(stockage.alertes()) == 1
    hub['metrics'] = {'sessions': []}  # la partie finit, la panne dure : rien de plus
    passer(c, horloge, 300)
    assert len(pushover.envois) == 2


def test_un_envoi_rate_arrete_les_envois_de_la_passe(stockage):
    """Pushover qui ne répond pas ne retarde la passe que d'un envoi : les autres attendent la passe suivante."""
    tentatives = []

    def envoyer(*_):
        tentatives.append(1)
        return False
    alertes = Alertes(stockage, envoyer, disque=lambda: None)
    for cle in ('a', 'b', 'c'):
        stockage.ouvrir_alerte(cle, 'normal', cle, '', '2026-12-05T21:00:00.000Z')
    alertes.notifier(T0)
    assert len(tentatives) == 1


def test_les_alertes_urgentes_partent_en_premier(stockage):
    """Une alerte normale que Pushover refuse ne retient jamais une urgente plus récente."""
    vus = []
    alertes = Alertes(stockage, lambda titre, message, priorite: vus.append(titre) or False, disque=lambda: None)
    stockage.ouvrir_alerte('sauvegarde', 'normal', 'Sauvegarde échouée', '', '2026-12-05T21:00:00.000Z')
    stockage.ouvrir_alerte('panne:rpg-hub', 'urgent', 'Production tombée', '', '2026-12-05T21:05:00.000Z')
    alertes.notifier(T0)
    assert vus == ['URGENT — Production tombée']


def test_alertes_normales_sauvegarde_gpu_ia_disque(stockage):
    """SA-15 et alerte disque : sauvegarde échouée, carte graphique saturée, fournisseur d'IA en erreur, disque plein."""
    media = corps_sante('rpg-media', metrics={
        'jobs': {'queued': {'image': 18, 'speech': 3, 'sound': 0}},
        'gpu': {'configured': True, 'reachable': True, 'busy': True, 'memory_used_bytes': 10, 'memory_total_bytes': 12},
        'storage': {'free_bytes': 5, 'total_bytes': 100}})
    appels = {'n': 0}

    def gm():
        appels['n'] += 4
        return corps_sante('rpg-gm-agents', metrics={'ai_providers': [
            {'provider': 'claude-api', 'kind': 'text', 'calls': appels['n'], 'errors': appels['n']}]})
    c, reseau, horloge, pushover, corps = pile(stockage, {'rpg-media': media}, disque=lambda: (50, 1000))
    reseau.reponses['http://rpg-gm-agents:8000/healthz'] = gm
    stockage.noter_sauvegarde('2026-12-05T03:00:00.000Z', False, None)
    passer(c, horloge, 150)
    titres = sorted((e['titre'], e['priorite']) for e in pushover.envois)
    assert titres == [('Carte graphique saturée', 0), ('Disque presque plein : rpg-media', 0),
                      ('Disque presque plein : rpg-sante', 0), ("Fournisseur d'IA claude-api : beaucoup d'erreurs", 0),
                      ('Sauvegarde échouée', 0)]
    stockage.noter_sauvegarde('2026-12-06T03:00:00.000Z', True, 1234)
    passer(c, horloge, 90)
    assert [e['message'] for e in pushover.envois[5:]] == ['Sauvegarde échouée : résolu après 2 min.']


def test_probleme_bref_sans_alerte(stockage):
    """SA-16 : une panne de moins de 2 minutes ne sonne pas."""
    c, reseau, horloge, pushover, _ = pile(stockage)
    c.ouvrir = partiel = ReseauPartiel(reseau, 'rpg-table')
    passer(c, horloge, 90)
    partiel.en_panne = None
    passer(c, horloge, 600)
    assert pushover.envois == [] and stockage.alertes() == []


def test_pushover_injoignable_renvoi_au_passage_suivant_sans_doublon(stockage):
    c, reseau, horloge, pushover, _ = pile(stockage)
    c.ouvrir = ReseauPartiel(reseau, 'rpg-media')
    pushover.panne = True
    passer(c, horloge, 180)
    assert pushover.envois == [] and stockage.alertes()[0]['sent_at'] is None
    pushover.panne = False
    passer(c, horloge, 60)
    assert len(pushover.envois) == 1


def test_redemarrage_du_collecteur_sans_doublon(stockage):
    c, reseau, horloge, pushover, _ = pile(stockage)
    c.ouvrir = ReseauPartiel(reseau, 'rpg-media')
    passer(c, horloge, 180)
    assert len(pushover.envois) == 1
    c.alertes = Alertes(stockage, pushover, disque=lambda: None)  # nouveau processus : état en mémoire perdu
    passer(c, horloge, 300)
    assert len(pushover.envois) == 1


def test_sans_cle_pushover_alertes_notees_sans_envoi(stockage):
    c, reseau, horloge, _, _ = pile(stockage)
    c.alertes = Alertes(stockage, None, disque=lambda: None)
    c.ouvrir = ReseauPartiel(reseau, 'rpg-media')
    passer(c, horloge, 180)
    [alerte] = stockage.alertes()
    assert alerte['title'] == 'rpg-media ne répond plus' and alerte['sent_at'] is None


def test_envoyeur_pushover_requete(monkeypatch):
    recu = {}

    class Reponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, *_):
            return json.dumps({'status': 1}).encode()

    class Ouvreur:
        def open(self, requete, timeout):
            recu.update(url=requete.full_url, corps=urllib.parse.parse_qs(requete.data.decode()), timeout=timeout)
            return Reponse()

    monkeypatch.setattr(module.urllib.request, 'build_opener', lambda *_: Ouvreur())
    assert envoyeur_pushover('', 'u') is None and envoyeur_pushover('t', '') is None
    envoyer = envoyeur_pushover('jeton-app', 'cle-utilisateur')
    assert envoyer('URGENT — x' + 'y' * 300, 'détail', 1)
    assert recu['url'] == 'https://api.pushover.net/1/messages.json'
    assert recu['corps']['token'] == ['jeton-app'] and recu['corps']['user'] == ['cle-utilisateur']
    assert recu['corps']['priority'] == ['1'] and len(recu['corps']['title'][0]) == 250

    for erreur in (OSError('réseau'), http.client.IncompleteRead(b''), http.client.BadStatusLine('x')):
        def refus(*_, erreur=erreur, **__):
            raise erreur
        monkeypatch.setattr(Ouvreur, 'open', refus)
        assert envoyer('titre', 'message', 0) is False



def test_commande_alerte_test(monkeypatch, capsys):
    from rpg_sante import __main__ as cli
    monkeypatch.delenv('PUSHOVER_APP_TOKEN', raising=False)
    with pytest.raises(SystemExit) as sortie:
        cli.main(['alerte-test'])
    assert 'PUSHOVER_APP_TOKEN' in str(sortie.value)
    envois = []
    monkeypatch.setattr(cli, 'envoyeur_pushover', lambda jeton, cle: lambda *a: envois.append((jeton, cle, a)) or True)
    monkeypatch.setenv('PUSHOVER_APP_TOKEN', 'a')
    monkeypatch.setenv('PUSHOVER_USER_KEY', 'u')
    cli.main(['alerte-test'])
    assert envois == [('a', 'u', ('Test des alertes JDR 4.0', 'Les alertes de la page santé arrivent bien.', 0))]
    assert 'clé' not in capsys.readouterr().out


def test_un_lot_de_musique_de_nuit_ne_sature_pas_la_carte(stockage):
    """Musique générée (rpg-media docs/music.md) : 40 morceaux en file, en dernière priorité, n'alertent pas."""
    media = corps_sante('rpg-media', metrics={
        'jobs': {'queued': {'image': 0, 'speech': 1, 'sound': 0, 'music': 40}},
        'gpu': {'configured': True, 'reachable': True, 'busy': True, 'memory_used_bytes': 2, 'memory_total_bytes': 12},
        'storage': {'free_bytes': 80, 'total_bytes': 100}})
    c, reseau, horloge, pushover, corps = pile(stockage, {'rpg-media': media}, disque=lambda: (900, 1000))
    passer(c, horloge, 150)
    assert 'Carte graphique saturée' not in [e['titre'] for e in pushover.envois]

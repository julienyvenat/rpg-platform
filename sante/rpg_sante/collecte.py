"""Collecte : sonde chaque /healthz (temps de réponse mesuré ici) et relève les journaux de chaque service.

Les services ne poussent rien : si le collecteur s'arrête, ils continuent sans rien attendre (CDC, robustesse).
"""
import http.client
import json
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from rpg_sante.etat import calculer, iso

FENETRE_ETAT_S = 900
TAILLE_REPONSE_MAX = 8 * 1024 * 1024


@dataclass(frozen=True)
class Cible:
    nom: str
    url: str
    hote: str | None = None


def lire_cibles(texte, domaine=''):
    """`rpg-hub=http://rpg-hub:8000,…` ; l'en-tête Host vaut `hub.<domaine>` (liste d'hôtes admis des services)."""
    cibles = []
    for morceau in (texte or '').split(','):
        if not morceau.strip():
            continue
        nom, _, url = morceau.strip().partition('=')
        if not nom or not url.startswith(('http://', 'https://')):
            raise ValueError(f'cible invalide : {morceau.strip()!r} (attendu nom=http://hôte:port)')
        hote = f'{nom.removeprefix("rpg-")}.{domaine}' if domaine else None
        cibles.append(Cible(nom, url.rstrip('/'), hote))
    return cibles


def ouvrir_http(url, entetes, delai):
    """GET sans proxy ni redirection : (statut, corps)."""
    requete = urllib.request.Request(url, headers=entetes)
    ouvreur = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with ouvreur.open(requete, timeout=delai) as reponse:
            return reponse.status, reponse.read(TAILLE_REPONSE_MAX)
    except urllib.error.HTTPError as erreur:
        return erreur.code, b''


def maintenant_utc():
    return datetime.now(timezone.utc)


class Collecteur:
    def __init__(self, stockage, cibles, jeton, intervalle_mesures=30, intervalle_journaux=10, delai=10,
                 ouvrir=ouvrir_http, horloge=maintenant_utc, alertes=None, intervalle_retention=3600, ci=None,
                 intervalle_ci=1800):
        self.stockage, self.cibles, self.jeton = stockage, cibles, jeton
        self.intervalle_mesures, self.intervalle_journaux, self.delai = intervalle_mesures, intervalle_journaux, delai
        self.intervalle_retention = intervalle_retention
        self.ci, self.intervalle_ci = ci, intervalle_ci  # état de la CI des dépôts (rpg_sante/ci.py), None = non relevé
        self.ouvrir, self.horloge, self.alertes = ouvrir, horloge, alertes
        self.derniere_passe = None
        self._arret = threading.Event()

    def _entetes(self, cible):
        entetes = {'Accept': 'application/json'}
        if cible.hote:
            entetes['Host'] = cible.hote
        if self.jeton:
            entetes['X-Sante-Token'] = self.jeton
        return entetes

    # ------------------------------------------------------------------ mesures
    def sonder(self, cible):
        debut = time.monotonic()
        mesure = {'ts': iso(self.horloge()), 'service': cible.nom, 'ok': False, 'latency_ms': None}
        try:
            statut, corps = self.ouvrir(cible.url + '/healthz', self._entetes(cible), self.delai)
            mesure['latency_ms'] = round((time.monotonic() - debut) * 1000)
            corps = json.loads(corps) if statut == 200 else None
        except (OSError, ValueError, http.client.HTTPException):
            return mesure
        if isinstance(corps, dict) and corps.get('status') in ('ok', 'degraded'):
            mesure.update(ok=True, status=corps['status'], version=corps.get('version'),
                          started_at=corps.get('started_at'), dependencies=corps.get('dependencies'),
                          metrics=corps.get('metrics'))
        return mesure

    def mesurer(self):
        with ThreadPoolExecutor(max_workers=max(1, len(self.cibles))) as groupe:
            mesures = list(groupe.map(self.sonder, self.cibles))
        for mesure in mesures:
            self.stockage.ajouter_mesure(mesure)
        self.derniere_passe = self.horloge()
        if self.alertes is not None:
            self.alertes.verifier(self._recents(self.derniere_passe), self.derniere_passe)
        return mesures

    # ------------------------------------------------------------------ journaux
    def relever(self, cible):
        """Relève les lignes nouvelles d'un service ; un nouveau processus (autre `instance`) repart de zéro."""
        instance, suivant = self.stockage.curseur(cible.nom)
        for _ in range(2):
            url = f'{cible.url}/healthz/journaux?{urlencode({"after": suivant, "limit": 5000})}'
            try:
                statut, corps = self.ouvrir(url, self._entetes(cible), self.delai)
                corps = json.loads(corps) if statut == 200 else None
            except (OSError, ValueError, http.client.HTTPException):
                return 0
            if not isinstance(corps, dict) or not isinstance(corps.get('lines'), list):
                return 0
            if corps.get('instance') == instance or suivant == 0:
                break
            instance, suivant = corps.get('instance'), 0
        nombre = self.stockage.ajouter_journaux(cible.nom, corps['lines'])
        prochain = corps.get('next')
        self.stockage.noter_curseur(cible.nom, corps.get('instance'), prochain if isinstance(prochain, int) else suivant)
        return nombre

    def relever_tout(self):
        return sum(self.relever(cible) for cible in self.cibles)

    # ------------------------------------------------------------------ voyant
    def _recents(self, maintenant):
        """Relevés des 15 dernières minutes de chaque service, du plus ancien au plus récent."""
        depuis = iso(maintenant - timedelta(seconds=FENETRE_ETAT_S))
        return {c.nom: list(reversed(self.stockage.mesures(c.nom, depuis=depuis, limite=200))) for c in self.cibles}

    def etat(self):
        maintenant = self.horloge()
        return calculer(self._recents(maintenant), maintenant, self.derniere_passe, self.intervalle_mesures)

    # ------------------------------------------------------------------ rétention (lot 5)
    def compacter(self):
        bilan = self.stockage.compacter(self.horloge())
        print(json.dumps({'timestamp': iso(self.horloge()), 'level': 'INFO', 'service': 'rpg-sante',
                          'event': 'retention_pass', 'message': 'Retention pass done', **bilan}), flush=True)
        return bilan

    # ------------------------------------------------------------------ boucles
    def _boucle(self, action, intervalle):
        while not self._arret.is_set():
            try:
                action()
            except Exception as erreur:  # une passe ratée ne doit pas arrêter la collecte
                print(json.dumps({'timestamp': iso(self.horloge()), 'level': 'ERROR', 'service': 'rpg-sante',
                                  'event': 'collect_failed', 'message': 'Collection pass failed',
                                  'error_type': type(erreur).__name__}), flush=True)
            self._arret.wait(intervalle)

    def demarrer(self):
        boucles = [(self.mesurer, self.intervalle_mesures), (self.relever_tout, self.intervalle_journaux),
                   (self.compacter, self.intervalle_retention)]
        if self.ci is not None:
            boucles.append((self.ci.relever_tout, self.intervalle_ci))
        for action, intervalle in boucles:
            threading.Thread(target=self._boucle, args=(action, intervalle), daemon=True).start()

    def arreter(self):
        self._arret.set()

"""API du collecteur, réservée au hub (jeton SANTE_API_TOKEN) ; seul /healthz est ouvert. Aucune route publique (Traefik)."""
import hmac
import json
import os
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from rpg_sante.etat import horodatage, iso

DEMARRE_LE = iso(datetime.now(timezone.utc))


class ErreurRequete(Exception):
    def __init__(self, statut, code, message, details=()):
        super().__init__(message)
        self.statut, self.code, self.message, self.details = statut, code, message, list(details)


def _entier(parametres, nom, defaut, mini, maxi):
    valeur = parametres.get(nom, [None])[0]
    if valeur is None:
        return defaut
    if not valeur.isdigit() or not mini <= int(valeur) <= maxi:
        raise ErreurRequete(422, 'validation_error', 'Invalid parameters', [{'field': f'query.{nom}', 'code': 'out_of_range'}])
    return int(valeur)


def _instant(parametres, nom):
    valeur = parametres.get(nom, [None])[0]
    if valeur is None:
        return None
    try:
        return iso(horodatage(valeur))
    except ValueError:
        raise ErreurRequete(422, 'validation_error', 'Invalid parameters', [{'field': f'query.{nom}', 'code': 'invalid'}])


def _texte(parametres, nom):
    return parametres.get(nom, [None])[0]


def creer_serveur(collecteur, jeton_api, hote='0.0.0.0', port=8000, version=None):
    stockage = collecteur.stockage

    def sante(_):
        debut = time.monotonic()
        try:
            stockage.ping()
            base = {'status': 'ok'}
        except Exception:
            base = {'status': 'down'}
        base['latency_ms'] = round((time.monotonic() - debut) * 1000)
        return {'status': 'ok' if base['status'] == 'ok' else 'degraded', 'service': 'rpg-sante',
                'version': version or None, 'started_at': DEMARRE_LE, 'dependencies': {'database': base}}

    def services(_):
        etat = collecteur.etat()
        resultat = []
        for cible in collecteur.cibles:
            dernieres = stockage.mesures(cible.nom, limite=1)
            resultat.append({'service': cible.nom, **etat['services'][cible.nom],
                             'last_measure': dernieres[0] if dernieres else None})
        return {'items': resultat, 'computed_at': etat['computed_at']}

    def mesures(p):
        return {'items': stockage.mesures(_texte(p, 'service'), _instant(p, 'since'), _instant(p, 'until'),
                                          _entier(p, 'limit', 500, 1, 5000))}

    def journaux(p):
        return {'items': stockage.journaux(_texte(p, 'service'), _texte(p, 'level'), _texte(p, 'session_id'),
                                           _texte(p, 'user_id'), _texte(p, 'request_id'), _instant(p, 'since'),
                                           _instant(p, 'until'), _entier(p, 'limit', 200, 1, 1000))}

    def alertes(p):
        return {'items': stockage.alertes(depuis=_instant(p, 'since'), limite=_entier(p, 'limit', 200, 1, 1000))}

    def historique(p):
        return {'items': stockage.historique(_texte(p, 'service'), _instant(p, 'since'), _instant(p, 'until'),
                                             _entier(p, 'limit', 2000, 1, 20000))}

    routes = {'/healthz': (sante, False), '/api/v1/status': (lambda _: collecteur.etat(), True),
              '/api/v1/services': (services, True), '/api/v1/measures': (mesures, True),
              '/api/v1/logs': (journaux, True), '/api/v1/backup': (lambda _: {'backup': stockage.derniere_sauvegarde()}, True),
              '/api/v1/alerts': (alertes, True), '/api/v1/history': (historique, True),
              '/api/v1/ci': (lambda _: collecteur.ci.lire() if collecteur.ci is not None else {'items': []}, True)}

    class Gestionnaire(BaseHTTPRequestHandler):
        server_version = 'rpg-sante'
        sys_version = ''

        def _repondre(self, statut, corps, request_id):
            donnees = json.dumps(corps, ensure_ascii=False).encode()
            self.send_response(statut)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(donnees)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Request-ID', request_id)
            if statut == 401:
                self.send_header('WWW-Authenticate', 'Bearer')
            self.end_headers()
            self.wfile.write(donnees)

        def do_GET(self):
            request_id = str(uuid.uuid4())
            adresse = urlparse(self.path)
            try:
                route = routes.get(adresse.path)
                if route is None:
                    raise ErreurRequete(404, 'not_found', 'Not found')
                action, protegee = route
                if protegee:
                    fourni = self.headers.get('Authorization', '')
                    attendu = f'Bearer {jeton_api}'
                    if not jeton_api or not hmac.compare_digest(fourni.encode(), attendu.encode()):
                        raise ErreurRequete(401, 'unauthorized', 'Authentication required')
                self._repondre(200, action(parse_qs(adresse.query)), request_id)
            except ErreurRequete as erreur:
                self._repondre(erreur.statut, {'error': {'code': erreur.code, 'message': erreur.message,
                                                         'details': erreur.details}, 'request_id': request_id}, request_id)
            except Exception:
                self._repondre(500, {'error': {'code': 'internal_error', 'message': 'Internal error', 'details': []},
                                     'request_id': request_id}, request_id)

        def log_message(self, *_):  # pas de journal d'accès (ni chemin ni en-tête)
            pass

    return ThreadingHTTPServer((hote, port), Gestionnaire)


def version_deployee():
    return os.environ.get('RPG_VERSION') or None

"""État de la CI GitHub Actions de `main` dans chaque dépôt (CDC Intégration continue, CI-8 ; CDC Page santé, SA-10c).

Lu par l'API publique de GitHub, sans jeton (dépôts publics) : 60 appels par heure et par adresse, partagés entre la
production, la préprod et la commande des agents (même NAS). Une passe coûte un appel par dépôt (une réponse 304 compte
aussi, mesuré le 15/12/2026) : toutes les 30 minutes par défaut, soit 32 appels par heure pour les deux collecteurs. Les
annotations ne sont lues que pour les jobs en échec d'un nouveau commit (ETag : un main inchangé répond 304, sans corps).
Rien n'est stocké : au redémarrage, tout est relu.
"""
import http.client
import json
import re
import threading
import urllib.error
import urllib.request

from rpg_sante.collecte import maintenant_utc
from rpg_sante.etat import iso

DEPOTS = ('rpg-platform', 'rpg-rules', 'rpg-media', 'rpg-characters', 'rpg-codex', 'rpg-gm-agents', 'rpg-hub',
          'rpg-table')
PROPRIETAIRE = 'julienyvenat'
API = 'https://api.github.com'
VERTS = ('success', 'skipped', 'neutral')  # mêmes conclusions que la commande des agents (CI-10)
SANS_DETAIL = re.compile(r'Process completed with exit code \d+\.?')  # annotation générique de tout job en échec
TAILLE_MAX = 4 * 1024 * 1024


def ouvrir_github(url, entetes, delai):
    """GET sans mandataire ni redirection : (statut, corps JSON ou None, en-têtes de réponse)."""
    requete = urllib.request.Request(url, headers=entetes)
    ouvreur = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with ouvreur.open(requete, timeout=delai) as reponse:
            return reponse.status, json.loads(reponse.read(TAILLE_MAX)), dict(reponse.headers)
    except urllib.error.HTTPError as erreur:
        return erreur.code, None, dict(erreur.headers or {})


class EtatCI:
    def __init__(self, depots=DEPOTS, ouvrir=ouvrir_github, horloge=None, delai=10, api=API, proprietaire=PROPRIETAIRE):
        self.depots, self.ouvrir, self.horloge = depots, ouvrir, horloge or maintenant_utc
        self.delai, self.api, self.proprietaire = delai, api, proprietaire
        self._etags = {}
        self._etat = {d: {'repo': d, 'level': 'unknown', 'sha': None, 'url': None, 'checked_at': None, 'failed': [],
                          'running': [], 'error': None} for d in depots}
        self._verrou = threading.Lock()

    def _get(self, chemin, etag=None):
        entetes = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28',
                   'User-Agent': 'rpg-sante'}
        if etag:
            entetes['If-None-Match'] = etag
        return self.ouvrir(f'{self.api}/repos/{self.proprietaire}/{chemin}', entetes, self.delai)

    def _message(self, depot, job):
        """Premier échec précis d'un job (test, règle de style, type) ; None si GitHub n'en donne pas."""
        try:
            statut, annotations, _ = self._get(f'{depot}/check-runs/{job["id"]}/annotations')
        except (OSError, ValueError, http.client.HTTPException):
            return None
        for annotation in annotations if statut == 200 and isinstance(annotations, list) else []:
            if not isinstance(annotation, dict):
                continue
            message = str(annotation.get('message') or '').strip()
            if annotation.get('annotation_level') != 'failure' or not message or SANS_DETAIL.fullmatch(message):
                continue
            chemin = annotation.get('path')
            if chemin and chemin != '.github':
                ligne = annotation.get('start_line')
                message = f'{chemin}{f":{ligne}" if ligne else ""} : {message}'
            return message[:500]
        return None

    def relever(self, depot):
        etat = self._etat[depot]
        try:
            statut, corps, entetes = self._get(f'{depot}/commits/main/check-runs?per_page=100', self._etags.get(depot))
        except (OSError, ValueError, http.client.HTTPException):
            statut, corps, entetes = None, None, {}
        if statut == 304:
            nouveau = {'checked_at': iso(self.horloge()), 'error': None}
        elif (statut == 200 and isinstance(corps, dict) and isinstance(corps.get('check_runs'), list)
              and corps.get('total_count') != len(corps['check_runs'])):  # une seule page lue (100 jobs)
            nouveau = {'error': 'GitHub : réponse incomplète'}
        elif statut == 200 and isinstance(corps, dict) and isinstance(corps.get('check_runs'), list):
            derniers = {}  # un job relancé, ou repassé le lundi, a plusieurs exécutions sur ce commit : la dernière compte
            for job in sorted((j for j in corps['check_runs'] if isinstance(j, dict)), key=lambda j: j.get('id') or 0):
                derniers[job.get('name')] = job
            jobs = list(derniers.values())
            sha = next((j.get('head_sha') for j in jobs if j.get('head_sha')), None)
            rouges = {j.get('name'): j for j in jobs if j.get('status') == 'completed' and j.get('conclusion') not in VERTS}
            en_cours = sorted({str(j.get('name')) for j in jobs if j.get('status') != 'completed'})
            reussi = any(str(j.get('name', '')).startswith('pytest') and j.get('conclusion') == 'success' for j in jobs)
            niveau = 'red' if rouges else 'pending' if en_cours else 'green' if reussi else 'missing'
            nouveau = {'level': niveau, 'sha': sha, 'checked_at': iso(self.horloge()), 'running': en_cours,
                       'error': None, 'url': f'https://github.com/{self.proprietaire}/{depot}/commit/{sha}/checks'
                       if sha else None,
                       'failed': [{'name': str(nom), 'url': job.get('html_url'), 'message': self._message(depot, job)}
                                  for nom, job in sorted(rouges.items(), key=lambda paire: str(paire[0]))]}
            if entetes.get('ETag'):
                self._etags[depot] = entetes['ETag']
        else:  # limite atteinte, GitHub en panne : on garde le dernier état connu, avec la raison
            nouveau = {'error': f'GitHub : {statut}' if statut else 'GitHub injoignable'}
        with self._verrou:
            self._etat[depot] = {**etat, **nouveau}

    def relever_tout(self):
        for depot in self.depots:
            try:
                self.relever(depot)
            except Exception:  # réponse inattendue : ce dépôt garde son état, les suivants sont relevés
                with self._verrou:
                    self._etat[depot] = {**self._etat[depot], 'error': 'GitHub : réponse inattendue'}

    def lire(self):
        with self._verrou:
            return {'items': [dict(self._etat[d]) for d in self.depots]}

"""Stockage SQLite du collecteur : mesures horodatées, journaux relevés, sauvegardes, curseurs de relève.

Seuls les champs de mesure du contrat (docs/conventions-inter-services.md, lot 1) sont gardés : une clé, un montant ou un
texte ajouté par erreur à un service n'entre jamais ici. Les journaux arrivent déjà filtrés par le service ; on retire en
plus toute clé de nom sensible (filet de sécurité).
"""
import json
import re
import sqlite3
import threading

TYPES_MEDIA = ('image', 'speech', 'sound')
CHAMPS_IA = ('provider', 'kind', 'session_id', 'calls', 'errors', 'slow', 'relays', 'last_error_at')
CHAMPS_SESSION = ('session_id', 'connections', 'latency_ms_p50')
TEXTE_SUR = re.compile(r'^[A-Za-z0-9_.:/+@-]{1,100}$')
CLE_SENSIBLE = re.compile(r'(api_?key|secret|password|passwd|authorization|cookie|cost|eur|usd|amount|price|montant|spent|limit|budget)',
                          re.I)
MAX_LIGNES_IA = 200
GRAVITES = {'DEBUG': 10, 'INFO': 20, 'WARNING': 30, 'WARN': 30, 'ERROR': 40, 'CRITICAL': 50}

SCHEMA = """
CREATE TABLE IF NOT EXISTS measures (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, service TEXT NOT NULL, ok INTEGER NOT NULL, latency_ms INTEGER,
  status TEXT, version TEXT, started_at TEXT, dependencies TEXT, metrics TEXT);
CREATE INDEX IF NOT EXISTS measures_service_ts ON measures (service, ts);
CREATE TABLE IF NOT EXISTS logs (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, service TEXT NOT NULL, level TEXT NOT NULL, severity INTEGER NOT NULL,
  event TEXT, request_id TEXT, session_id TEXT, user_id TEXT, line TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS logs_ts ON logs (ts);
CREATE INDEX IF NOT EXISTS logs_service_ts ON logs (service, ts);
CREATE INDEX IF NOT EXISTS logs_request ON logs (request_id);
CREATE INDEX IF NOT EXISTS logs_session ON logs (session_id);
CREATE INDEX IF NOT EXISTS logs_user ON logs (user_id);
CREATE TABLE IF NOT EXISTS backups (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, ok INTEGER NOT NULL, size_bytes INTEGER);
CREATE TABLE IF NOT EXISTS cursors (service TEXT PRIMARY KEY, instance TEXT, next INTEGER NOT NULL);
"""


def _nombre(valeur):
    return valeur if isinstance(valeur, (int, float)) and not isinstance(valeur, bool) else None


def _texte(valeur):
    return valeur if isinstance(valeur, str) and TEXTE_SUR.match(valeur) else None


def _booleen(valeur):
    return valeur if isinstance(valeur, bool) else None


def _par_type(valeur):
    valeur = valeur if isinstance(valeur, dict) else {}
    return {k: _nombre(valeur.get(k)) or 0 for k in TYPES_MEDIA}


def filtrer_metriques(metriques):
    """Liste blanche du contrat : tout champ inconnu disparaît, chaque valeur garde son type attendu."""
    if not isinstance(metriques, dict):
        return {}
    propres = {}
    if isinstance(metriques.get('storage'), dict):
        propres['storage'] = {k: _nombre(metriques['storage'].get(k)) for k in ('free_bytes', 'total_bytes')}
    if isinstance(metriques.get('jobs'), dict):
        propres['jobs'] = {k: _par_type(metriques['jobs'].get(k)) for k in ('queued', 'running', 'failed_last_hour')}
    if isinstance(metriques.get('gpu'), dict):
        gpu = metriques['gpu']
        propres['gpu'] = {'configured': _booleen(gpu.get('configured')), 'reachable': _booleen(gpu.get('reachable')),
                          'busy': _booleen(gpu.get('busy')),
                          'memory_used_bytes': _nombre(gpu.get('memory_used_bytes')),
                          'memory_total_bytes': _nombre(gpu.get('memory_total_bytes'))}
    if isinstance(metriques.get('ai_providers'), list):
        lignes = [ligne for ligne in metriques['ai_providers'][:MAX_LIGNES_IA] if isinstance(ligne, dict)]
        propres['ai_providers'] = [
            {k: (_texte(ligne.get(k)) if k in ('provider', 'kind', 'session_id', 'last_error_at')
                 else _nombre(ligne.get(k)) or 0) for k in CHAMPS_IA} for ligne in lignes]
    if isinstance(metriques.get('connections'), dict):
        cnx = metriques['connections']
        propres['connections'] = {k: _nombre(cnx.get(k))
                                  for k in ('active_sessions', 'connections', 'latency_ms_p50', 'latency_ms_max')}
        sessions = cnx.get('sessions') if isinstance(cnx.get('sessions'), list) else []
        propres['connections']['sessions'] = [
            {'session_id': _texte(s.get('session_id')), 'connections': _nombre(s.get('connections')),
             'latency_ms_p50': _nombre(s.get('latency_ms_p50'))} for s in sessions[:MAX_LIGNES_IA] if isinstance(s, dict)]
    return propres


def filtrer_dependances(dependances):
    if not isinstance(dependances, dict):
        return {}
    return {nom: {'status': d.get('status') if d.get('status') in ('ok', 'degraded', 'down') else 'down',
                  'latency_ms': _nombre(d.get('latency_ms'))}
            for nom, d in list(dependances.items())[:20] if _texte(nom) and isinstance(d, dict)}


def nettoyer_ligne(objet):
    """Retire, à toute profondeur, les clés de nom sensible d'une ligne de journal."""
    if isinstance(objet, dict):
        return {k: nettoyer_ligne(v) for k, v in objet.items() if not CLE_SENSIBLE.search(str(k))}
    if isinstance(objet, list):
        return [nettoyer_ligne(v) for v in objet]
    return objet


class Stockage:
    def __init__(self, chemin):
        self._verrou = threading.Lock()
        self._db = sqlite3.connect(chemin, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._verrou:
            self._db.execute('PRAGMA journal_mode=WAL')
            self._db.executescript(SCHEMA)

    def _ecrire(self, sql, lignes):
        with self._verrou, self._db:
            self._db.executemany(sql, lignes)

    def _lire(self, sql, parametres=()):
        with self._verrou:
            return [dict(ligne) for ligne in self._db.execute(sql, parametres)]

    def ping(self):
        self._lire('SELECT 1')

    # ------------------------------------------------------------------ mesures
    def ajouter_mesure(self, mesure):
        self._ecrire('INSERT INTO measures (ts, service, ok, latency_ms, status, version, started_at, dependencies, metrics)'
                     ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                     [(mesure['ts'], mesure['service'], int(mesure['ok']), mesure.get('latency_ms'), mesure.get('status'),
                       _texte(mesure.get('version')), _texte(mesure.get('started_at')),
                       json.dumps(filtrer_dependances(mesure.get('dependencies'))),
                       json.dumps(filtrer_metriques(mesure.get('metrics'))))])

    def mesures(self, service=None, depuis=None, jusqu_a=None, limite=1000):
        clauses, valeurs = [], []
        for sql, valeur in (('service = ?', service), ('ts >= ?', depuis), ('ts <= ?', jusqu_a)):
            if valeur is not None:
                clauses.append(sql)
                valeurs.append(valeur)
        where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
        lignes = self._lire(f'SELECT * FROM measures{where} ORDER BY ts DESC, id DESC LIMIT ?', (*valeurs, limite))
        for ligne in lignes:
            ligne['ok'] = bool(ligne['ok'])
            ligne['dependencies'] = json.loads(ligne['dependencies'] or '{}')
            ligne['metrics'] = json.loads(ligne['metrics'] or '{}')
            del ligne['id']
        return lignes

    # ------------------------------------------------------------------ journaux
    def ajouter_journaux(self, service, lignes):
        lot = []
        for objet in lignes:
            if not isinstance(objet, dict):
                continue
            objet = nettoyer_ligne(objet)
            niveau = str(objet.get('level') or 'INFO').upper()
            lot.append((str(objet.get('timestamp') or ''), service, niveau, GRAVITES.get(niveau, 20),
                        _texte(objet.get('event')), _texte(objet.get('request_id')), _texte(objet.get('session_id')),
                        _texte(objet.get('user_id')), json.dumps(objet, ensure_ascii=False)))
        if lot:
            self._ecrire('INSERT INTO logs (ts, service, level, severity, event, request_id, session_id, user_id, line)'
                         ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', lot)
        return len(lot)

    def journaux(self, service=None, niveau=None, session_id=None, user_id=None, request_id=None, depuis=None,
                 jusqu_a=None, limite=200):
        """Filtres de la page admin (SA-6) : service, partie, joueur, période, gravité (minimale), identifiant de requête."""
        clauses, valeurs = [], []
        for sql, valeur in (('service = ?', service), ('session_id = ?', session_id), ('user_id = ?', user_id),
                            ('request_id = ?', request_id), ('ts >= ?', depuis), ('ts <= ?', jusqu_a),
                            ('severity >= ?', GRAVITES.get(str(niveau).upper()) if niveau else None)):
            if valeur is not None:
                clauses.append(sql)
                valeurs.append(valeur)
        where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
        lignes = self._lire(f'SELECT line FROM logs{where} ORDER BY ts DESC, id DESC LIMIT ?', (*valeurs, limite))
        return [json.loads(ligne['line']) for ligne in lignes]

    def curseur(self, service):
        lignes = self._lire('SELECT instance, next FROM cursors WHERE service = ?', (service,))
        return (lignes[0]['instance'], lignes[0]['next']) if lignes else (None, 0)

    def noter_curseur(self, service, instance, suivant):
        self._ecrire('INSERT INTO cursors (service, instance, next) VALUES (?, ?, ?) '
                     'ON CONFLICT(service) DO UPDATE SET instance = excluded.instance, next = excluded.next',
                     [(service, instance, suivant)])

    # ------------------------------------------------------------------ sauvegardes (SA-11)
    def noter_sauvegarde(self, ts, ok, taille):
        self._ecrire('INSERT INTO backups (ts, ok, size_bytes) VALUES (?, ?, ?)', [(ts, int(ok), taille)])

    def derniere_sauvegarde(self):
        lignes = self._lire('SELECT ts, ok, size_bytes FROM backups ORDER BY ts DESC, id DESC LIMIT 1')
        if not lignes:
            return None
        return {'at': lignes[0]['ts'], 'ok': bool(lignes[0]['ok']), 'size_bytes': lignes[0]['size_bytes']}

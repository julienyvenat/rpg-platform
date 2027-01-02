#!/usr/bin/env python3
"""Démo de recette jouée par des joueurs simulés (CDC « Parcours jusqu'à la première séance et démo de recette », lot 1,
PRS-15 à PRS-18).

    scripts/platform.sh -p rpgplat-preprod recette-demo [--graine N] [--casser <étape>]   # préprod (agent de recette)
    … | scripts/platform.sh -p rpgplat-preprod recette-demo --claude <haiku|sonnet> <plafond> # Claude API sur demande
    scripts/recette-demo.py local [--graine N] [--casser <étape>] --out <dossier>          # pile de recette locale
    scripts/recette-demo.py manuel                                                           # liste à cocher de Julien

Les joueurs simulés jouent « Le Phare des Brumes » sur les vrais services, avec le faux fournisseur réactif (aucune
clé, coût nul), ou avec Claude API sur demande (`--claude`, clé sur l'entrée standard, plafonds et historique de
dépense de la recette Claude, scripts/recette-claude.py), et vérifient chaque étape de la liste de contrôle (`recette/demo/liste-de-controle.json`) dont le
passage est activé dans le codex. Deux parties, comme en préprod (`preprod seed`) :

- la partie au **MJ IA** de `preprod-hote` : scène préparée, ambiance, narration, fin de séance et mémoire ;
- la partie au **MJ humain** de `preprod-mj`, ici un MJ simulé : PNJ, indice, brouillard, jet caché, combat, butin.
  Les commandes de règles (jet caché demandé, dons d'objets) sont réservées au MJ humain : le faux fournisseur ne fait
  aucune mécanique, et un MJ IA les fait par ses outils, que seul Claude appelle.

Script tolérant : une étape échouée est notée avec ce qui a été constaté et une capture de l'écran du joueur, puis la
démo continue. Les dés des joueurs simulés viennent d'une **graine** (PRS-18) : deux exécutions de la même version avec
la même graine donnent le même déroulé (actions, dés saisis, verdicts), résumé par son empreinte. Les dés que la table
tire elle-même (jet caché, initiative) restent hors du déroulé : ils ne changent aucun verdict.

Résultats dans `<dossier>/<label>/` : `resultat.json`, `rapport.md` (étapes échouées en tête, PRS-17) et
`captures/<étape>.png`. `--casser <étape>` fait échouer volontairement une étape (test du rapport, lot 7).
Bibliothèque standard seulement (Python du NAS) ; la capture d'écran tourne dans un conteneur Playwright épinglé.
"""
import argparse
import base64
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zlib
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

SCRIPTS = Path(__file__).resolve().parent
ROOT = Path(os.environ.get('RPG_PLATFORM_ROOT') or SCRIPTS.parent).resolve()
sys.path.insert(0, str(SCRIPTS))
from importlib import import_module  # noqa: E402

preprod = import_module('preprod')
claude = import_module('recette-claude')

OVERRIDE = 'deploy/preprod/recette-demo.yaml'
CAPTURE = SCRIPTS.parent / 'recette/demo/capture.py'
# Image de la capture d'écran, construite sur la préprod depuis l'image Playwright épinglée par empreinte.
CAPTURE_DOCKERFILE = SCRIPTS.parent / 'recette/demo/capture.Dockerfile'
CAPTURE_IMAGE = 'rpg-recette-capture'
DEFAULT_SEED = 1
MAX_PAUSED = 100  # parties d'exécutions précédentes mises en pause au plus, au démarrage d'une partie au MJ humain
PREGENS = ('magicien-humain', 'guerriere-naine')  # personnages prêts proposés par le hub au siège d'un joueur
LOCAL_USERS = {'hote': 'admin', 'mj': 'admin', 'joueur1': 'alice', 'joueur2': 'bob',
               'joueur3': 'carol', 'joueur4': 'dave', 'observateur1': 'carol', 'observateur2': 'dave',
               'meneur-sf': 'dave', 'createur': 'alice', 'ami': 'bob', 'co-createur': 'carol', 'contributeur': 'dave'}
# Quatre joueurs pour le parcours du nouvel hôte : la préprod n'a que trois comptes de joueur, le MJ fait le quatrième.
# Observateurs (passage observateur) : deux comptes du hub qui ne sont pas de la partie de l'hôte qu'ils regardent.
# Meneur de la campagne Starfinder (passage systemes-de-regles) : un MJ humain ne mène qu'une partie active (ART-10),
# celle en 5e du MJ simulé continue en même temps. L'hôte en préprod : ses parties au MJ humain des passages précédents
# (parcours, observateur) sont mises en pause au démarrage, comme le propose le salon ; dave en local.
# Partage d'univers : créateur, ami qui reçoit l'univers, co-créatrice et contributeur. Le créateur et l'ami mènent chacun
# une partie : des comptes de joueur, qui ne mènent aucune autre partie (ART-10).
PREPROD_USERS = {'hote': preprod.HOTE, 'mj': preprod.MJ, 'joueur1': preprod.JOUEURS[0], 'joueur2': preprod.JOUEURS[1],
                 'joueur3': preprod.JOUEURS[2], 'joueur4': preprod.MJ,
                 'observateur1': preprod.JOUEURS[2], 'observateur2': preprod.MJ, 'meneur-sf': preprod.HOTE,
                 'createur': preprod.JOUEURS[0], 'ami': preprod.JOUEURS[1], 'co-createur': preprod.JOUEURS[2],
                 'contributeur': preprod.MJ}
NEW_HOST_PLAYERS = ('joueur1', 'joueur2', 'joueur3', 'joueur4')
NEW_HOST_LIMIT = 15 * 60  # CDC § 7 et § 13 : du compte au lancement de la partie avec 4 joueurs
LOCAL_PASSWORD = 'A-private-long-password'  # comptes de la pile locale (recette/support/hub.py)
# Phrases « MJ seul » du paquet de démo : jamais à l'écran d'un joueur ni dans le rapport.
SECRETS = ('Il paie pour que le phare reste éteint', 'elle attend que Maëlle sorte de sa cachette')
CORENTIN, CLUE, GWEN = 'npc/corentin-le-contrebandier', 'clue/carte-des-recifs', 'npc/gwen-la-naufrageuse'
BANDITS = ('npc/naufrageur-du-noroit', 'npc/naufrageur-des-recifs')
SAFETY_THEME = 'confinement'  # thème sensible déclaré par le scénario de démo (garde-fous de table, GF-5)
POTION = 'codex:item/potion-de-soins'
LOOT_LANTERN = 'rules:equipment/lantern-hooded'  # objet du butin partagé (passage inventaire-de-groupe)
LINE = "Des étrangers au Noroît ? Asseyez-vous, la brume ne lève pas."
# Tables aléatoires (passage tables-aleatoires) : table de base des règles, table de rumeurs du paquet de démo, et la
# ligne de cette table dont le thème est refusé par joueur1.
ENCOUNTERS = 'rules:random_table/encounters-coastal'
RUMORS = 'codex:random-table/rumeurs-du-noroit'
SPIDERS, SPIDER_THEME = 'araignees-cave', 'spiders-insects'
RUMOR_DRAWS = 16  # sans le filtre, la ligne des araignées (1 sur 4) sortirait 99 fois sur 100
DRAW_SECONDS = 1.0  # CDC Tables aléatoires § 7 : tirage en moins d'une seconde (médiane des tirages de l'étape)
ENCOUNTER_XP = {1: 75, 2: 150, 3: 225}  # budget d'XP « moderate » par personnage (SRD 5.2.1), niveaux des prêts
# Carnet du joueur (passage carnet) : Yann, rencontré au quai de la partie au MJ IA et montrable aux joueurs ; Corentin,
# que le codex garde au MJ dans cet univers ; note dictée, lettre remise par le MJ, notes de groupe et privée.
YANN, CORENTIN_REF = 'codex:npc/yann-le-passeur', 'codex:' + CORENTIN
NOTE = ('Incendie du phare', "Corentin ment sur l'incendie du phare, à vérifier.")
LETTER = ('Lettre scellée', "Rendez-vous au phare avant la marée. Personne ne doit savoir qui a allumé l'incendie. — M.")
GROUP_NOTE, PRIVATE_NOTE = 'Yann doit nous prêter sa barque grise', "Pièce d'or cachée dans ma botte"
READ_NOTEBOOK = 'Je relis à voix haute notre carnet de groupe avant de monter au phare.'
# Exports PDF (passage exports-pdf) : note du carnet exportée ; secret que le MJ écrit dans la mémoire de la campagne au
# MJ IA, dont le mot marqueur ne doit sortir que dans le journal MJ ; style de la charte (accent #d4af64, titres Cinzel),
# que le point unique de style des PDF applique tant que l'univers n'a pas le sien (CDC P13.6).
PDF_NOTE = ('Clé du phare', 'La clé du phare est sous la troisième marche.')
PDF_SECRET, PDF_MARK = ('Armateur Noircombe', "Le vrai maître des naufrageurs est l'armateur Noircombe."), 'Noircombe'
ACCENT, TITLE_FONT, GM_ONLY_MARK = (0.83, 0.69, 0.39), 'Cinzel', 'MJ seul'
# Carte du monde (passage carte-du-monde) : cartes, lieux et table de rencontres du paquet de démo ; échelle de la baie
# (largeur de l'image en miles) qui met Port-Granit à 3 jours de marche du quai (68 miles, 24 par jour au rythme normal).
WORLD_MAP, BAY_MAP = 'map/mappemonde', 'map/baie-des-brumes'
KNOWN_AREAS = ('cote-des-brumes', 'terres-de-l-est', 'mer-interieure')
KNOWN_PLACES = ('Quai des Brumes', 'Phare des Brumes', 'Port-Granit')
QUAY, BAY_MILES, PORT, TRAVEL_DAYS, DAY = {'x': 0.3, 'y': 0.8}, 120, 'location/port-granit', 3, 86400
ROADS = 'codex:random-table/routes-du-royaume'
HALT_REASON = 'Des silhouettes barrent la route dans la brume…'
RUIN, RUIN_NAME = 'location/ruine-du-cairn', 'Ruine du Cairn'
LAIR = 'location/repaire-des-naufrageurs'
# Jamais chez un joueur ni à la télé (la table n'envoie pas `location_id` aux joueurs : les noms suffisent).
SECRET_PLACES = ('Repaire des naufrageurs', "Wreckers' den", '"id": "nord"')
NORTH, COAST = (0.5, 0.1), (0.2, 0.5)  # un point du nord inconnu et un de la Côte des Brumes, sur la mappemonde
PIN, PIN_AT = ('Rumeur de dragon', 'Un berger dit avoir vu un dragon au-dessus du Cairn.'), {'x': 0.45, 'y': 0.2}
REGION_SECONDS = 1.0  # CDC Carte du monde MO-16 : monde → région en moins d'une seconde
# Écran salle (passage ecran-salle) : alphabet du code de la télé, délai d'appairage et de bascule (CDC § 2 et § 7),
# lettre trouvée montrée en plein écran puis image d'ambiance de la pause (importées à la table, publiées au MJ seul),
# et marqueurs des secrets du MJ que l'écran ne doit jamais recevoir.
TV_ALPHABET, TV_PAIRING_S, TV_SWITCH_S = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789', 60, 1.0
TV_LETTER, TV_PAUSE = 'Lettre du phare', 'Brume sur le quai'
TV_NOTE, TV_HIDDEN = 'Noircombe paie le guetteur', 'Guetteur de Noircombe'
TV_COOKIES = ('__Host-rpg-tv', 'rpg-table-dev-tv')  # cookie de télé en préprod, puis sur la pile locale (développement)
# Rôle observateur (passage observateur) : marqueurs des secrets qu'un observateur ne doit jamais recevoir, message
# public qui doit lui arriver, et ce qu'il écrit (chat des observateurs, actions refusées).
OBS_NOTE, OBS_HIDDEN, OBS_REASON = 'Le passeur trahira le groupe au phare', 'Guetteur du quai', 'Le guetteur les suit'
OBS_WHISPER, OBS_ANSWER = 'Je vole discrètement la bourse de Yann', 'Ta main ne trouve que du sable'
OBS_NOTEBOOK, OBS_LIMIT, OBS_DC = 'Je soupçonne Maëlle de mentir', 'Jamais de requins dans la baie', 17
OBS_PUBLIC, OBS_CHAT, OBS_ACTION = 'Les mouettes crient sur le quai.', 'Qui est ce passeur ?', 'Attention derrière vous !'
FINAL = ('completed', 'failed', 'cancelled', 'uncertain')
# Partie au MJ IA : ce que disent les joueurs simulés (le quai, la taverne, le phare), dans l'ordre.
AI_ACTIONS = {
    'arrivee': [(0, "Nous arrivons sur le quai des brumes. Je demande à Yann le passeur ce qui se passe ici.")],
    'fin': [(1, "À la taverne du Noroît, je demande à Corentin le contrebandier qui a éteint le phare."),
            (0, "Au sommet du phare, je rassure Maëlle la gardienne et je rallume la lanterne avec elle.")],
}
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')


class Failed(Exception):
    """Une étape n'a pas donné ce que la liste de contrôle attend ; le message dit ce qui a été constaté."""


class Refused(Exception):
    """Lancement refusé avant toute action (code 2)."""


class Manual(Exception):
    """Étape impossible à vérifier sur cette pile (ex. pas de PC de calcul en préprod) : à cocher à la main, raison donnée."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Tele:
    """Écran salle sans compte (CDC Écran salle, ES-6) : son cookie opaque de télé, rien d'autre, ni jeton ni session
    du hub. `open()` ouvre l'adresse `/tv` comme le navigateur de la télé ; une redirection dit qu'elle est rattachée."""

    def __init__(self, origin):
        self.origin, self.cookie = origin, None

    def call(self, method, path, body=None, headers=None):
        """(statut, corps lu en JSON si possible, sinon en texte, en-têtes) ; les redirections ne sont pas suivies."""
        sent = {'Origin': self.origin, **({'Cookie': self.cookie} if self.cookie else {}), **(headers or {})}
        data = None
        if body is not None:
            data, sent['Content-Type'] = json.dumps(body).encode(), 'application/json'
        request = urllib.request.Request(self.origin + path, data=data, method=method, headers=sent)
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
                status, raw, got = response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            status, raw, got = error.code, error.read(), error.headers
        for value in got.get_all('Set-Cookie') or []:
            pair = value.split(';', 1)[0].strip()
            if pair.split('=', 1)[0] in TV_COOKIES and pair.split('=', 1)[1]:
                self.cookie = pair
        text = raw.decode('utf-8', 'replace')
        try:
            return status, json.loads(text), got
        except ValueError:
            return status, text, got

    def reconnect(self):
        """Nouvelle connexion après une coupure : rien de la précédente que le cookie gardé par le navigateur."""
        again = Tele(self.origin)
        again.cookie = self.cookie
        return again

    def open(self):
        """Adresse de la télé : (code affiché, None) en attente, ou (None, page de la partie) une fois rattachée."""
        status, page, headers = self.call('GET', '/tv')
        if status == 303:
            return None, headers.get('Location')
        found = re.search(r'class="tv-code"[^>]*>([A-Z0-9]{6})<', page if isinstance(page, str) else '')
        if status != 200 or not found:
            raise Failed(f'adresse /tv de la télé : HTTP {status}, aucun code à six caractères')
        return found[1], None


class Navigateur:
    """Navigateur d'un compte du hub, sans jeton (CDC Rôle observateur) : connexion au hub par mot de passe, puis session
    de la table par la connexion unique (`/auth/login` → `/oauth/authorize` du hub → `/auth/callback`), comme le lien
    `table_url` qu'ouvre un observateur. Un pot de cookies par origine ; les redirections sont suivies à la main."""

    def __init__(self, hub, table, username, password, sleep=time.sleep):
        self.origins, self.username, self.password, self.sleep = {'hub': hub, 'table': table}, username, password, sleep
        self.jars, self.csrf = {hub: {}, table: {}}, {}

    def raw(self, method, url, body=None, headers=None, form=None):
        """(statut, corps lu en JSON si possible, sinon en texte, en-têtes) ; cookies de l'origine envoyés et gardés.
        `form` : formulaire HTML envoyé tel que le navigateur le poste."""
        origin = '/'.join(url.split('/', 3)[:3])
        jar = self.jars.setdefault(origin, {})
        sent = {**({'Cookie': '; '.join(f'{k}={v}' for k, v in jar.items())} if jar else {}), **(headers or {})}
        data = None
        if body is not None:
            data, sent['Content-Type'] = json.dumps(body).encode(), 'application/json'
        if form is not None:
            data, sent['Content-Type'] = urlencode(form).encode(), 'application/x-www-form-urlencoded'
        request = urllib.request.Request(url, data=data, method=method, headers=sent)
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
                status, raw, got = response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            status, raw, got = error.code, error.read(), error.headers
        for value in got.get_all('Set-Cookie') or []:
            name, _, rest = value.split(';', 1)[0].strip().partition('=')
            if rest and 'max-age=0' not in value.lower():
                jar[name] = rest
            else:
                jar.pop(name, None)
        text = raw.decode('utf-8', 'replace')
        try:
            return status, json.loads(text), got
        except ValueError:
            return status, text, got

    def call(self, service, method, path, body=None):
        """(statut, corps) d'une requête du navigateur ; une écriture porte le jeton CSRF de la session."""
        origin = self.origins[service]
        headers = {'Origin': origin}
        if method not in ('GET', 'HEAD'):
            headers['X-CSRF-Token'] = self.csrf.get(service, '')
        status, value, _ = self.raw(method, origin + path, body, headers)
        return status, value

    def login(self):
        """Session du hub : 429 de Traefik attendu comme preprod.Member (10 connexions par minute)."""
        for _ in range(6):
            status, value, headers = self.raw('POST', self.origins['hub'] + '/api/v1/auth/login',
                                              {'username': self.username, 'password': self.password},
                                              {'Origin': self.origins['hub']})
            if status != 429:
                break
            self.sleep(float(headers.get('Retry-After') or 15) + 1)
        if status != 200:
            raise Failed(f'connexion de {self.username} au hub : HTTP {status}')
        self.csrf['hub'] = value['csrf_token']
        return self

    def follow(self, status, headers, url, session):
        """Suit les redirections de la connexion unique (table → hub → table) jusqu'à la page de la partie."""
        for _ in range(6):
            if status not in (302, 303) or not headers.get('Location'):
                return
            location = headers['Location']
            url = location if '://' in location else '/'.join(url.split('/', 3)[:3]) + location
            if url.startswith(self.origins['table'] + f'/sessions/{session}'):
                return
            status, _, headers = self.raw('GET', url, headers={'Accept': 'text/html'})

    def enter(self, session):
        """Ouvre la partie à la table par la connexion unique ; rend le statut de `/auth/me` (200 : session ouverte)."""
        url = f"{self.origins['table']}/auth/login?{urlencode({'return_to': f'/sessions/{session}'})}"
        status, _, headers = self.raw('GET', url, headers={'Accept': 'text/html'})
        self.follow(status, headers, url, session)
        status, me = self.call('table', 'GET', '/auth/me')
        if status == 200:
            self.csrf['table'] = me.get('csrf_token', '')
        return status

    def visit(self, session):
        """Lien vers une autre partie suivi dans la table déjà ouverte (« Mes parties ») : la page de la partie, puis
        `/auth/me` et le contexte du navigateur que lit son paquet. La session de la table et les présences déjà données
        à ce navigateur sont gardées : aucun passage par le hub, sauf session de la table expirée (connexion unique).
        Rend (statut de `/auth/me`, `presence_ready`) ; sans présence, la page rejoint seule la partie (`join`)."""
        url = f"{self.origins['table']}/sessions/{session}"
        status, _, headers = self.raw('GET', url, headers={'Accept': 'text/html'})
        self.follow(status, headers, url, session)
        status, me = self.call('table', 'GET', '/auth/me')
        if status != 200:
            return status, False
        self.csrf['table'] = me.get('csrf_token', '')
        status, context = self.call('table', 'GET', f'/api/v1/sessions/{session}/browser-context')
        expect(status, (200,), f'contexte du navigateur à la partie {session}')
        return 200, context.get('presence_ready') is True

    def join(self, session):
        """« Rejoindre la session » : la présence d'un membre à la partie, sans laquelle la table refuse sa WebSocket (un
        observateur n'en a pas). Rend `presence_ready` du contexte du navigateur."""
        url = self.origins['table'] + '/auth/presence/start'
        status, _, headers = self.raw('POST', url, headers={'Origin': self.origins['table']}, form={
            'csrf_token': self.csrf.get('table', ''), 'return_to': f'/sessions/{session}'})
        self.follow(status, headers, url, session)
        status, context = self.call('table', 'GET', f'/api/v1/sessions/{session}/browser-context')
        return status == 200 and context.get('presence_ready') is True

    def socket(self, session, after=0, lang='fr'):
        """WebSocket de la table ouverte par ce navigateur (cookie et Origin), après `resume`."""
        jar = self.jars[self.origins['table']]
        sock = Prise(self.origins['table'], f'/api/v1/sessions/{session}/ws', '; '.join(f'{k}={v}' for k, v in jar.items()))
        sock.send('resume', {'after_seq': after, 'lang': lang})
        return sock


class Prise:
    """WebSocket minimale (RFC 6455, bibliothèque standard) : sous-protocole `rpg-table.v1`, trames texte masquées,
    réponse aux ping ; `frames(secondes)` rend les messages JSON reçus pendant ce temps."""

    def __init__(self, origin, path, cookie):
        import socket
        import ssl
        scheme, host = origin.split('://', 1)
        name, _, port = host.partition(':')
        raw = socket.create_connection((name, int(port or (443 if scheme == 'https' else 80))), timeout=10)
        if scheme == 'https':
            raw = ssl.create_default_context().wrap_socket(raw, server_hostname=name)
        key = base64.b64encode(os.urandom(16)).decode()
        raw.sendall((f'GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                     f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: rpg-table.v1\r\n'
                     f'Origin: {origin}\r\nCookie: {cookie}\r\n\r\n').encode())
        head = b''
        while b'\r\n\r\n' not in head:
            chunk = raw.recv(1)
            if not chunk:
                break
            head += chunk
        status = head.split(b' ', 2)[1:2]
        if status != [b'101']:
            raw.close()
            raise Failed(f"WebSocket de la table refusée : HTTP {(status or [b'?'])[0].decode()}")
        self.sock, self.buffer, self.closed = raw, b'', None

    def write(self, opcode, data):
        mask = os.urandom(4)
        size = len(data)
        head = bytes([0x80 | opcode]) + (bytes([0x80 | size]) if size < 126 else
                                         bytes([0x80 | 126]) + size.to_bytes(2, 'big') if size < 65536 else
                                         bytes([0x80 | 127]) + size.to_bytes(8, 'big'))
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def send(self, kind, payload):
        rid = str(uuid4())
        self.write(1, json.dumps({'v': 1, 'type': kind, 'request_id': rid, 'payload': payload}).encode())
        return rid

    def frame(self):
        """(opcode, données) de la première trame complète du tampon, retirée ; None s'il manque des octets."""
        if len(self.buffer) < 2:
            return None
        size, start = self.buffer[1] & 0x7F, 2
        if size >= 126:
            start = 4 if size == 126 else 10
            if len(self.buffer) < start:
                return None
            size = int.from_bytes(self.buffer[2:start], 'big')
        if len(self.buffer) < start + size:
            return None
        opcode, data, self.buffer = self.buffer[0] & 0x0F, self.buffer[start:start + size], self.buffer[start + size:]
        return opcode, data

    def frames(self, seconds=2.0):
        found, end = [], time.monotonic() + seconds
        while self.closed is None:
            got = self.frame()
            if got is None:
                if time.monotonic() >= end:
                    break
                self.sock.settimeout(max(0.001, end - time.monotonic()))  # un court relevé n'attend pas plus
                try:
                    chunk = self.sock.recv(65536)
                except TimeoutError:
                    continue
                except OSError:
                    chunk = b''
                if not chunk:
                    self.closed = 1006
                self.buffer += chunk
                continue
            opcode, data = got
            if opcode == 9:
                self.write(10, data)
            elif opcode == 8:
                self.closed = int.from_bytes(data[:2], 'big') if len(data) >= 2 else 1005
            elif opcode == 1:
                found.append(json.loads(data))
        return found

    def close(self):
        try:
            self.write(8, (1000).to_bytes(2, 'big'))
        except OSError:
            pass
        self.sock.close()


def expect(status, accepted, what):
    if status not in accepted:
        raise Failed(f'{what} : HTTP {status}')


def active_game(status, value):
    """Refus d'une deuxième partie active d'un MJ humain (hub, ART-10) : la partie qu'il mène déjà, sinon None."""
    error = value.get('error') if status == 409 and isinstance(value, dict) else None
    details = error.get('details') if isinstance(error, dict) else None
    return next((d.get('session_id') for d in details or [] if isinstance(d, dict) and d.get('code') == 'gm_game_active'
                 and isinstance(d.get('session_id'), str)), None)


def reason(value):
    """Code et message de l'enveloppe d'erreur commune, pour dire ce qui a été constaté ; l'identifiant de la requête
    la retrouve dans les journaux du service."""
    error = value.get('error') if isinstance(value, dict) else None
    if isinstance(error, dict):
        request = f" ; requête {str(value['request_id'])[:64]}" if value.get('request_id') else ''
        return f" ({error.get('code')} : {str(error.get('message') or '')[:160]}{request})"
    detail = value.get('detail') if isinstance(value, dict) else None
    return f' ({json.dumps(detail, ensure_ascii=False)[:200]})' if detail else ''


def error_code(value):
    """Code précis d'une erreur : celui du détail (hub : `error.details[0].code`), sinon celui de l'enveloppe."""
    error = value.get('error') if isinstance(value, dict) else None
    if not isinstance(error, dict):
        return None
    details = [x for x in error.get('details') or [] if isinstance(x, dict) and x.get('code')]
    return details[0]['code'] if details else error.get('code')


def wav(seconds=1.0, rate=8000):
    """Un son WAV mono 16 bits (voix de référence de Corentin)."""
    import struct
    frames = b''.join(struct.pack('<h', int(4000 * ((i * 220 / rate) % 1 - 0.5))) for i in range(int(rate * seconds)))
    head = b'RIFF' + struct.pack('<I', 36 + len(frames)) + b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, 1, 1, rate, rate * 2, 2, 16)
    return head + b'data' + struct.pack('<I', len(frames)) + frames


# ------------------------------------------------------------------------------------------------ la démo
class Demo:
    """Une exécution : équipe (hôte, MJ, deux joueurs), paquet de démo, dés de la graine, déroulé et résultats."""

    def __init__(self, team, demo, seed, *, slugs, prepare, broken=None, capture=None, sleep=time.sleep,
                 clock=time.monotonic, tele=None, navigateur=None, music_pc=None):
        self.team, self.demo, self.seed, self.slugs, self.tele = team, demo, seed, slugs, tele
        # Appels reçus par le PC de calcul simulé de la pile locale (musique générée) : `music_pc()` rend
        # `[{at, seed, prompt}]` ; None en préprod, où la génération dépend du vrai PC.
        self.music_pc = music_pc
        self.navigateur = navigateur  # rôle -> Navigateur du compte (observateurs)
        self.rng, self.prepare, self.broken, self.capture = random.Random(seed), prepare, broken, capture
        self.sleep, self.clock = sleep, clock
        self.games, self.log, self.results, self.step = {}, [], [], None
        self.led = []  # (meneur, séance) des parties au MJ humain lancées par cette exécution, closes à la fin

    # ---- déroulé (PRS-18) ----
    def note(self, what, **data):
        self.log.append({'step': self.step, 'what': what, **data})

    def face(self, low, high):
        """Face de dé tirée de la graine, notée dans le déroulé."""
        value = self.rng.randint(low, high)
        self.note('dé', face=value)
        return value

    def fingerprint(self):
        return hashlib.sha256(json.dumps(self.log, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]

    # ---- appels ----
    def call(self, role, method, service, path, body=None, accepted=(200, 201), what=None, headers=None):
        status, value = self.team[role].api(method, service, path, body, headers) if headers else \
            self.team[role].api(method, service, path, body)
        if status not in accepted:
            raise Failed(f'{what or method + " " + service + " " + path.split("?")[0]} : HTTP {status}{reason(value)}')
        return value

    def table(self, game, role, method, path, body=None, **kw):
        session = self.games[game]['session']
        return self.call(role, method, 'table', f'/api/v1/sessions/{session}{path}', body, **kw)

    def gm_write(self, game, method, path, body):
        """Commande de table du MJ : version courante de l'état et identifiant d'opération ajoutés."""
        role = self.games[game]['gm']
        version = self.table(game, role, 'GET', '/state')['version']
        return self.table(game, role, method, path, {'operation_id': str(uuid4()), 'expected_version': version, **body})

    def present(self, game):
        """Présence renouvelée comme l'écran ouvert d'un navigateur (le hub oublie un membre non vu depuis 90 s)."""
        g = self.games[game]
        for role in [g['gm'], *g['players']]:
            body = {'character_ref': g['characters'][role]} if role in g['characters'] else {}
            self.team[role].api('PUT', 'hub', f"/api/v1/sessions/{g['session']}/presence", body)

    def events(self, game, role, after=0):
        found = []
        while True:
            page = self.table(game, role, 'GET', f'/events?after_seq={after}&limit=200&lang=fr')
            items = page.get('items') or []
            found += items
            after = max([after] + [item.get('seq', 0) for item in items])
            if len(items) < 200:
                return found

    def wait(self, what, probe, timeout=60.0, every=1.0):
        """Relit `probe()` jusqu'à une valeur vraie ; Failed après `timeout` secondes."""
        end = self.clock() + timeout
        while True:
            value = probe()
            if value:
                return value
            if self.clock() >= end:
                raise Failed(f'{what} : rien après {timeout:g} s')
            self.sleep(every)

    # ---- parties ----
    def open_game(self, owner, gm_type, players, slug, *, edition=preprod.EDITION, scenario=None, pregens=PREGENS):
        """Partie créée au salon, joueurs assis avec un personnage prêt ; pas encore démarrée. Par défaut, le Phare des
        Brumes en 5e ; `scenario` ({id, name}) et `pregens` pour un autre univers, déjà semé."""
        status, _ = self.team[owner].api('GET', 'codex', f'/api/v1/universes/{slug}')
        if status == 404:  # pile locale : univers semé ici ; en préprod, par `preprod seed`
            preprod.seed_universe(self.team[owner], slug, self.demo)
        lobby = self.call(owner, 'POST', 'hub', '/api/v1/games', {
            'universe_ref': f'codex:universe/{slug}', 'edition_id': edition, 'gm_type': gm_type,
            'expected_players': len(players), 'lang': 'fr',
            'scenario': scenario or {'id': 'codex:' + self.demo['scenario'], 'name': 'Le Phare des Brumes'}},
            what='création de la partie')
        session = lobby['session_id'].split('/', 1)[1]
        self.team[owner].forget()  # le jeton porte la nouvelle campagne
        characters = {}
        for role, pregen in zip(players, pregens):
            self.call(role, 'POST', 'hub', '/api/v1/join', {'token': lobby['join_url'].rsplit('/', 1)[1]},
                      what=f'{role} rejoint la partie')
            self.team[role].forget()
            seat = self.call(role, 'PUT', 'hub', f'/api/v1/games/{session}/seat', {'pregen': pregen}, what=f'siège de {role}')
            characters[role] = seat['character_ref']
        return {'session': session, 'campaign': lobby['campaign_id'], 'gm': owner, 'players': list(players),
                'characters': characters, 'slug': slug}

    def create_game(self, game, owner, gm_type, players):
        self.games[game] = self.open_game(owner, gm_type, players, self.slugs[game])
        return self.start_game(game, gm_type)

    def start_paused(self, game, path, body=None):
        """Démarrage d'une partie, au salon ou par l'assistant. Un MJ humain ne mène qu'une partie active (ART-10) : celles
        déjà menées (exécution interrompue, partie créée à la main) sont mises en pause, comme le propose le salon, puis le
        démarrage est rejoué. Il peut y en avoir plusieurs : la présence des joueurs, qui expire en 90 s, est renouvelée
        après chaque pause."""
        owner, paused = self.games[game]['gm'], set()
        while True:
            status, started = self.team[owner].api('POST', 'hub', path, body)
            other = active_game(status, started)
            if not other or other in paused or len(paused) >= MAX_PAUSED:
                return status, started
            self.call(owner, 'POST', 'hub', f"/api/v1/games/{other.removeprefix('session/')}/pause",
                      what='mise en pause de la partie déjà menée')
            paused.add(other)
            self.present(game)

    def start_game(self, game, gm_type):
        status, started = self.start_paused(game, f"/api/v1/games/{self.games[game]['session']}/start")
        if status not in (200, 201):
            raise Failed(f'démarrage de la partie : HTTP {status}{reason(started)}')
        if gm_type == 'human':
            self.led.append((self.games[game]['gm'], self.games[game]['session']))
        self.note('partie', game=game, gm_type=gm_type, players=len(self.games[game]['players']))
        return started

    def close_games(self):
        """Fin d'exécution : clôt les parties au MJ humain qu'elle a lancées. Laissées en pause, elles s'accumulent et le
        hub relit la table de chacune à chaque démarrage du même MJ (ART-10, YVE-377). Une partie d'une autre exécution ou
        créée à la main n'est jamais close. Un refus est signalé, sans changer le verdict."""
        while self.led:
            owner, session = self.led.pop(0)
            path = f'/api/v1/sessions/{session}'
            try:
                self.team[owner].forget()  # le jeton porte la campagne de la partie
                current = self.call(owner, 'GET', 'hub', f'{path}/context', what='contexte de la séance')['session']
                if current['state'] == 'running':
                    self.call(owner, 'PATCH', 'hub', path, {'expected_version': current['version'], 'state': 'closed'},
                              what='clôture de la séance')
            except (Failed, RuntimeError, KeyError, TypeError, ValueError, OSError) as error:
                print(f'partie {session} non close en fin de démo : {error}', file=sys.stderr)

    def character_id(self, game, role):
        return self.games[game]['characters'][role].split('/', 1)[1]

    # ---- exécution ----
    def run_steps(self, steps, enabled):
        """Joue les étapes dans l'ordre de la liste ; une mise en place en échec fait échouer les étapes qui en dépendent."""
        done_setups = {}
        for item in steps:
            if not enabled.get(item['passage']):
                continue
            self.step = item['id']
            check = CHECKS.get(item['id'])
            begin = self.clock()
            result = {'id': item['id'], 'passage': item['passage'], 'service': item['service'],
                      'expected': item['expected']['fr']}
            if check is None:
                result.update(status='manuel', observed='étape sans vérification automatique : à cocher à la main')
                self.results.append(result)
                continue
            setup, game, func = check
            try:
                if setup not in done_setups:
                    try:
                        SETUPS[setup](self)
                        done_setups[setup] = None
                    except Failed as error:
                        done_setups[setup] = f'mise en place « {setup} » : {error}'
                    except (RuntimeError, KeyError, TypeError, ValueError, OSError) as error:
                        done_setups[setup] = f'mise en place « {setup} » : {type(error).__name__} : {error}'
                if done_setups[setup]:
                    raise Failed(done_setups[setup])
                if setup == 'mj':  # écrans des joueurs ouverts : sans présence depuis 90 s, la table les refuse (YVE-378)
                    self.present('mj')
                if setup == 'observateur' and (self.games['obs'].get('observers') or {}).get('admitted'):
                    self.present('obs')  # séance observée démarrée : mêmes écrans de joueurs ouverts
                observed = func(self)
                if self.broken == item['id']:
                    raise Failed('étape volontairement cassée (--casser) ; constaté : ' + observed)
                result.update(status='réussie', observed=observed)
                self.note('verdict', status='réussie')
            except Manual as reason:
                result.update(status='manuel', observed=f'à vérifier à la main : {reason}')
                self.note('verdict', status='manuel')
            except Failed as error:
                result.update(status='échouée', observed=str(error))
                self.note('verdict', status='échouée')
            except (RuntimeError, KeyError, TypeError, ValueError, OSError) as error:  # réponse inattendue : notée
                result.update(status='échouée', observed=f'{type(error).__name__} : {error}')
                self.note('verdict', status='échouée')
            result['seconds'] = round(self.clock() - begin, 1)
            # Capture par l'écran d'un joueur : pas pour un état d'étape sans partie (musique, partage), qui n'en a pas.
            if result['status'] == 'échouée' and self.capture and (self.games.get(game) or {}).get('players'):
                g = self.games[game]
                shot = self.capture(item['id'], g['players'][0], g['session'])
                result['capture'] = shot is True
                if shot is not True:  # la raison, dans le rapport : sans elle, une capture manquée ne se corrige pas
                    result['capture_error'] = str(shot or 'raison inconnue')
            self.results.append(result)
        return self.results


# ------------------------------------------------------------------------------------------------ mises en place
def seen(last):
    """Dernier avancement de la scène et dernier passage de la préparation (compteurs, ou erreur de la commande)."""
    prepared = last.get('préparation')
    if isinstance(prepared, dict):
        prepared = {'counts': prepared.get('counts')}
    return f"dernier avancement : {last.get('scène')} ; dernière préparation : {str(prepared)[-400:]}"


def setup_ai(d):
    """Partie au MJ IA de l'hôte : scénario préparé (scènes, ambiance), partie lancée, catalogue des scènes lu."""
    owner, slug = 'hote', d.slugs['ia']
    status, _ = d.team[owner].api('GET', 'codex', f'/api/v1/universes/{slug}')
    if status == 404:
        preprod.seed_universe(d.team[owner], slug, d.demo)

    # La scène attendue et le stock de l'univers seulement : la file du codex (tous les univers de la préprod, du plus
    # ancien au plus récent) la ferait attendre derrière les autres (YVE-282).
    universe = 'universe/' + slug
    owners = [f'{universe}:scene/le-quai', f'{universe}:{universe}']
    last = {}  # ce qui a été vu en dernier, pour dire pourquoi la scène n'est pas prête (YVE-283)

    def ready():
        last['préparation'] = d.prepare(owners)
        progress = d.call(owner, 'GET', 'codex', f"/api/v1/universes/{slug}/preparation/progress?scenario_id={d.demo['scenario']}")
        scene = last['scène'] = next((s for s in progress.get('scenes') or [] if s.get('owner_id') == 'scene/le-quai'), None)
        return scene and (scene.get('state') == 'review' or scene.get('state') == 'ready' and not scene.get('pending'))
    try:
        d.wait('préparation de la scène du quai', ready, timeout=240, every=3)
    except Failed as error:
        raise Failed(f'{error} ; {seen(last)}') from None
    if last['scène'].get('state') == 'review':  # un élément en erreur : attendre ne la rendra pas prête
        raise Failed(f'préparation de la scène du quai : à revoir ; {seen(last)}')
    started = d.create_game('ia', owner, 'ai', ['joueur1', 'joueur2'])
    if (started.get('table') or {}).get('ai_gm') != 'connected':
        raise Failed(f"MJ IA non connecté au démarrage : {started.get('table')}")
    # Yann, que les joueurs croisent au quai, leur est révélé (nom et description) : un MJ IA le fait par son outil
    # `reveal`, que le faux fournisseur n'appelle pas. Sans révélation, aucune fiche n'entre au carnet (passage carnet).
    d.call(owner, 'POST', 'codex', f'/api/v1/universes/{slug}/revelations', {
        'resource_id': YANN.removeprefix('codex:'), 'campaign_ref': d.games['ia']['campaign'], 'scope': 'all_fields'},
        what='Yann révélé aux joueurs')

    def catalog():  # la table garde le catalogue des scènes 60 s par campagne
        scenes = d.table('ia', owner, 'GET', '/scenes')
        return any(s.get('id') == 'scene/le-quai' and s.get('state') == 'ready' for s in scenes.get('scenes') or [])
    d.wait('scène du quai prête à la table', catalog, timeout=90, every=5)


def setup_human(d):
    """Partie au MJ humain (MJ simulé) : Corentin avec portrait et voix confirmés, naufrageurs jouables, indice et
    Corentin connus des joueurs (son secret reste au MJ), partie lancée, carte et pions posés."""
    gm, slug = 'mj', d.slugs['mj']
    status, _ = d.team[gm].api('GET', 'codex', f'/api/v1/universes/{slug}')
    if status == 404:
        preprod.seed_universe(d.team[gm], slug, d.demo)
    base = f'/api/v1/universes/{slug}'
    for facet, body, query in (('portrait', PNG, ''), ('voice', wav(), '&transcript=Bienvenue%20au%20Noro%C3%AEt.')):
        mime = 'image/png' if facet == 'portrait' else 'audio/wav'
        uploaded = d.call(gm, 'POST', 'codex', f'{base}/identities/{CORENTIN}/upload?facet={facet}{query}', body,
                          headers={'Content-Type': mime}, what=f'import du {facet} de Corentin')
        candidates = (uploaded.get(facet) or uploaded.get('facets', {}).get(facet) or {}).get('candidates') \
            if isinstance(uploaded, dict) else None
        candidate = (candidates or [{}])[-1].get('id') if candidates else uploaded.get('candidate_id')
        d.call(gm, 'POST', 'codex', f'{base}/identities/{CORENTIN}/confirm', {
            'expected_revision': uploaded.get('revision'), 'facet': facet, 'candidate_id': candidate},
            what=f'confirmation du {facet} de Corentin')
    # Réplique fétiche enregistrée avec la voix confirmée : c'est ainsi qu'un PNJ parle de sa voix chez un MJ humain
    # (la voix en direct est réservée au MJ IA).
    identity = d.call(gm, 'GET', 'codex', f'{base}/identities/{CORENTIN}', what='identité de Corentin')
    voice = ((identity.get('effective') or {}).get('voice') or {}).get('asset_ref')
    d.call(gm, 'PUT', 'codex', f'{base}/identities/{CORENTIN}/lines', {'lines': [{
        'key': 'accueil', 'text': {'fr': LINE, 'en': 'Strangers at the Northwester? Sit down, the fog will not lift.'},
        'asset_ref': voice, 'voice_asset_ref': voice}]}, what='réplique fétiche de Corentin')
    # Les deux naufrageurs de la rencontre (bandits du SRD) : des PNJ du codex, pour avoir un pion de combat chacun.
    for npc in BANDITS:
        status, _ = d.team[gm].api('POST', 'codex', f'{base}/entities', {
            'universe_id': f'universe/{slug}', 'id': npc, 'type': 'npc', 'visibility': 'gm',
            'name': {'fr': 'Naufrageur', 'en': 'Wrecker'},
            'data': {'stat_block': {'base': {'ref': 'rules:monster/bandit', 'edition_id': preprod.EDITION}}}})
        expect(status, (201, 409), f'PNJ {npc}')
    # Corentin et l'indice deviennent montrables aux joueurs ; le corps de la fiche de Corentin (son secret) reste au MJ.
    for entity, fields in ((CORENTIN, {'body': 'gm'}), (CLUE, {})):
        current = d.call(gm, 'GET', 'codex', f'{base}/entities/{entity}?view=bilingual')
        if current.get('visibility') != 'players' or current.get('field_visibility') != fields:
            d.call(gm, 'PATCH', 'codex', f'{base}/entities/{entity}', {
                'expected_revision': current['revision'], 'visibility': 'players', 'field_visibility': fields})
    d.create_game('mj', gm, 'human', ['joueur1', 'joueur2'])
    d.table('mj', gm, 'POST', '/prepare', {'operation_id': str(uuid4()), 'lang': 'fr'}, what='préparation de la table')
    d.call(gm, 'POST', 'codex', f'{base}/revelations', {
        'resource_id': CORENTIN, 'campaign_ref': d.games['mj']['campaign'], 'scope': 'presence'},
        what='Corentin révélé aux joueurs')
    d.gm_write('mj', 'PATCH', '/map', {'map': {'width': 20, 'height': 10}})
    g = d.games['mj']
    g['tokens'] = {}
    d.present('mj')  # le pion d'un personnage cherche son joueur parmi les présents ; la préparation a pu durer 90 s
    for index, role in enumerate(g['players']):
        created = d.gm_write('mj', 'POST', '/tokens', {'source_ref': g['characters'][role], 'name': {'fr': role}, 'x': 1,
                                               'y': 4 + index, 'visibility': 'public'})
        g['tokens'][role] = token_id(created, g['characters'][role], d, 'mj')
    for index, npc in enumerate((GWEN, *BANDITS)):
        created = d.gm_write('mj', 'POST', '/tokens', {'source_ref': 'codex:' + npc, 'name': {'fr': npc.split('/')[1]},
                                               'x': 16, 'y': 3 + index, 'visibility': 'public'})
        g['tokens'][npc] = token_id(created, 'codex:' + npc, d, 'mj')


def token_id(created, source_ref, d, game):
    """Identifiant `token/<uuid>` d'un pion qui vient d'être posé (réponse de la table, sinon son état)."""
    for value in (created.get('token') or {}, created):
        if isinstance(value, dict) and str(value.get('id', '')).startswith('token/') and value.get('source_ref') == source_ref:
            return value['id']
    state = d.table(game, d.games[game]['gm'], 'GET', '/state')
    tokens = state.get('tokens') or {}
    for token in (tokens.values() if isinstance(tokens, dict) else tokens):
        if token.get('source_ref') == source_ref:
            return token['id']
    raise Failed(f'pion de {source_ref} introuvable après sa pose')


def state_tokens(d, game, role):
    tokens = d.table(game, role, 'GET', '/state').get('tokens') or {}
    return list(tokens.values()) if isinstance(tokens, dict) else tokens


def setup_new_host(d):
    """Univers de l'hôte pour l'assistant (celui de sa partie au MJ IA) : semé ici sur la pile locale, par `preprod seed`
    en préprod."""
    slug = d.slugs['ia']
    status, _ = d.team['hote'].api('GET', 'codex', f'/api/v1/universes/{slug}')
    if status == 404:
        preprod.seed_universe(d.team['hote'], slug, d.demo)


SETUPS = {'ia': setup_ai, 'mj': setup_human, 'parcours': setup_new_host}


# ------------------------------------------------------------------------------------------------ étapes (PRS-13)
def ai_action(d, role, text, game='ia'):
    """Action d'un joueur à une partie au MJ IA ; rend (statut, narrations vues par le joueur pendant le tour)."""
    g = d.games[game]
    after = max([0] + [e.get('seq', 0) for e in d.events(game, role)])
    d.present(game)
    d.note('action', role=role, text=text)
    status, action = d.team[role].api('POST', 'table', f"/api/v1/sessions/{g['session']}/actions", {
        'operation_id': str(uuid4()), 'character_ref': g['characters'][role], 'text': text, 'lang': 'fr'})
    expect(status, (202,), 'action du joueur')
    uuid = action['action_id'].removeprefix('action/')
    value = d.wait('tour du MJ IA', lambda: (lambda v: v if v.get('status') in FINAL else None)(
        d.table(game, role, 'GET', f'/actions/{uuid}')), timeout=180, every=1)
    texts = [((e.get('payload') or {}).get('data') or {}).get('text') or '' for e in d.events(game, role, after)
             if e.get('type') == 'agent.narration']
    if value['status'] != 'completed':
        return value['status'] + turn_error(d, game, value, after), texts
    return value['status'], texts


def turn_error(d, game, action, after):
    """Pourquoi un tour n'a pas abouti : trame d'erreur de gm-agents vue du MJ de la partie (code, message, requête des
    journaux ; un joueur n'en voit qu'« Agent turn failed »), sinon le code gardé par la table. Les journaux du gm-agents
    de la démo partent avec son conteneur, recréé à la fin (YVE-294) : la raison de la trame (`details[0].code`, par
    exemple `hub_unavailable`, `table_unavailable`) dit seule quel service a manqué (YVE-487)."""
    try:
        frames = [(e.get('payload') or {}).get('data') or {} for e in d.events(game, d.games[game]['gm'], after)
                  if e.get('type') == 'agent.error']
    except Exception:  # noqa: BLE001 - diagnostic au mieux : jamais à la place du statut du tour
        frames = []
    found = reason(frames[-1]) if frames else ''
    error = frames[-1].get('error') if found and isinstance(frames[-1], dict) else None
    details = error.get('details') if isinstance(error, dict) else None
    cause = error_code(frames[-1]) if isinstance(details, list) else None
    if cause and cause != error.get('code'):
        found += f' ; raison {str(cause)[:64]}'
    return found or (f" ({action['error_code']})" if action.get('error_code') else '')


def seat_new_host_players(d, game, before_last=None):
    """Les 4 joueurs suivent le lien d'invitation et prennent un personnage prêt ; `before_last` avant le dernier choix.
    Un joueur déjà assis (partie d'une exécution interrompue) garde le sien : le hub refuse d'en changer."""
    session, token = game['session_id'].split('/', 1)[1], game['join_url'].rsplit('/', 1)[1]
    seated = {p.get('username'): p['character_ref'] for p in game.get('players') or [] if p.get('character_ref')}
    characters = {}
    for index, role in enumerate(NEW_HOST_PLAYERS):
        if d.team[role].name in seated:
            d.team[role].forget()
            characters[role] = seated[d.team[role].name]
            continue
        d.call(role, 'POST', 'hub', '/api/v1/join', {'token': token}, what=f"{role} suit le lien d'invitation")
        d.team[role].forget()  # le jeton porte la campagne de la partie
        if before_last and index == len(NEW_HOST_PLAYERS) - 1:
            before_last()
        seat = d.call(role, 'PUT', 'hub', f'/api/v1/games/{session}/seat', {'pregen': PREGENS[index % len(PREGENS)]},
                      what=f'personnage de {role}')
        characters[role] = seat['character_ref']
    return characters


def new_host_game(game, characters):
    return {'session': game['session_id'].split('/', 1)[1], 'campaign': game.get('campaign_id'), 'gm': 'hote',
            'players': list(NEW_HOST_PLAYERS), 'characters': characters}


def launch_new_host(d, body, what):
    status, view = d.start_paused('parcours', '/api/v1/onboarding/launch', body)
    if status != 200:
        raise Failed(f'{what} : HTTP {status}{reason(view)}')
    d.led.append((d.games['parcours']['gm'], d.games['parcours']['session']))
    return view


def finish_leftover(d, game):
    """Partie laissée par une exécution interrompue : lancée « quand même » pour clore l'assistant, qui repart alors de
    zéro. Une autre partie (essai à la main de l'assistant avec ce compte) n'est jamais touchée."""
    ours = {d.team[role].name for role in NEW_HOST_PLAYERS}
    found = {p.get('username') for p in game.get('players') or []}
    if game.get('gm_type') != 'human' or (game.get('scenario') or {}).get('id') != 'codex:' + d.demo['scenario'] \
            or game.get('universe_ref') != f"codex:universe/{d.slugs['ia']}" or game.get('state') != 'open' \
            or not found <= ours:
        raise Failed(f"l'assistant de {d.team['hote'].name} tient une partie qui n'est pas celle de la recette "
                     f"({game.get('name')}, {game.get('state')}) : la terminer ou la lancer quand même, puis rejouer")
    d.games['parcours'] = new_host_game(game, seat_new_host_players(d, game))
    d.present('parcours')  # un joueur resté assis n'a pas été vu depuis l'exécution interrompue
    launch_new_host(d, {'anyway': True}, "lancement de la partie d'une exécution interrompue")
    d.call('hote', 'POST', 'hub', '/api/v1/onboarding', what="réouverture de l'assistant")


def check_new_host(d):
    """Nouvel hôte de bout en bout (lots 3 et 6, PRS-1 à PRS-5) : assistant, lien d'invitation, barre de progression et
    lancement avec 4 joueurs, chronométrés. Le compte de l'hôte est un compte de test : la préprod n'en crée pas d'autre
    (`preprod verify`) ; de l'inscription à l'assistant, c'est le test navigateur du hub (test_parcours_hote_browser)."""
    host, slug = 'hote', d.slugs['ia']
    d.call(host, 'POST', 'hub', '/api/v1/onboarding', what="ouverture de l'assistant")
    view = d.call(host, 'GET', 'hub', '/api/v1/onboarding', what="lecture de l'assistant")
    leftover = view['session_id'] is not None
    if leftover:
        d.team[host].forget()
        finish_leftover(d, view['game'])
    begin = d.clock()
    d.call(host, 'PUT', 'hub', '/api/v1/onboarding', {
        'step': 'gm', 'universe_source': 'existing', 'universe_ref': f'codex:universe/{slug}',
        'edition_id': preprod.EDITION, 'expected_players': len(NEW_HOST_PLAYERS),
        'scenario': {'id': 'codex:' + d.demo['scenario'], 'name': 'Le Phare des Brumes'}}, what='étape univers et scénario')
    d.call(host, 'PUT', 'hub', '/api/v1/onboarding', {'gm_type': 'human'}, what='étape MJ')
    game = d.call(host, 'POST', 'hub', '/api/v1/onboarding/game', {'lang': 'fr'}, what='création de la partie')['game']
    d.team[host].forget()  # le jeton porte la nouvelle campagne
    d.games['parcours'] = new_host_game(game, {})

    def progress():
        return d.call(host, 'GET', 'hub', '/api/v1/onboarding', what='barre de progression')['game']['progress']

    def three_of_four():  # « 3 joueurs sur 4 ont leur personnage » : le bouton reste éteint
        bar = progress()
        if bar['characters'] != {'done': 3, 'expected': 4} or bar['accounts'] != {'done': 4, 'expected': 4}:
            raise Failed(f"barre à 3 personnages sur 4 : comptes {bar['accounts']}, personnages {bar['characters']}")
        status, value = d.team[host].api('POST', 'hub', '/api/v1/onboarding/launch', {})
        codes = [item.get('code') for item in ((value or {}).get('error') or {}).get('details') or []]
        if status != 409 or 'not_ready' not in codes:  # le hub met son code dans `details` sous « conflict »
            raise Failed(f'« Lancer la partie » à 3 personnages sur 4 : HTTP {status}{reason(value)}, attendu 409 not_ready')
    d.games['parcours']['characters'] = seat_new_host_players(d, game, three_of_four)
    bar = progress()
    if not (bar['all_ready'] and bar['can_launch']):
        raise Failed(f"« Lancer la partie » éteint avec 4 joueurs prêts : {bar}")
    done = launch_new_host(d, {}, 'lancement de la partie')
    if done['status'] != 'done' or (done.get('game') or {}).get('state') != 'running':
        raise Failed(f"partie non lancée : assistant {done['status']}, partie {(done.get('game') or {}).get('state')}")
    seconds = d.clock() - begin
    d.note('partie', game='parcours', players=len(NEW_HOST_PLAYERS))
    if seconds > NEW_HOST_LIMIT:
        raise Failed(f'du compte au lancement : {seconds / 60:.0f} min (limite du CDC : 15 min)')
    return (f"assistant suivi jusqu'au lancement : 4 joueurs par le lien, barre à 3 personnages sur 4 puis prête, "
            f"partie lancée en {seconds:.0f} s (limite du CDC : 15 min)"
            + (" ; partie d'une exécution interrompue close avant" if leftover else ''))


def check_two_clicks(d):
    """Démo en deux clics du débutant (lot 4, PRS-6) : partie du MJ de la démo, où il n'est que joueur."""
    role = 'joueur2'
    page = d.call(role, 'GET', 'hub', '/api/v1/demo?lang=fr', what='page de la démo (premier clic)')
    pregen = page['characters'][0]['id']
    started = d.call(role, 'POST', 'hub', '/api/v1/demo', {'character': pregen, 'lang': 'fr'}, accepted=(201,),
                     what='personnage prêt (second clic)')
    session = started['session_id'].removeprefix('session/')
    d.team[role].forget()  # le jeton porte la campagne de la démo
    ctx = d.call(role, 'GET', 'hub', f'/api/v1/sessions/{session}/context', what='contexte de la démo')
    if ctx.get('demo') is not True or ctx.get('viewer_role') != 'player':
        raise Failed(f"pas une démo jouée en joueur : demo={ctx.get('demo')}, rôle {ctx.get('viewer_role')}")
    if ctx['campaign_ref'] in {g.get('campaign') for g in d.games.values()}:
        raise Failed('la démo ouvre une vraie campagne du joueur')
    character = next(p['character_ref'] for p in ctx['participants'] if p.get('role') == 'player')
    d.games['demo'] = {'session': session, 'campaign': ctx['campaign_ref'], 'gm': role, 'players': [role],
                       'characters': {role: character}}
    d.note('partie', game='demo', pregen=pregen)
    return f'démo ouverte en deux clics avec {pregen} : partie du MJ de la démo, joueur seul, aucune vraie campagne'


def check_fake_provider(d):
    """Faux fournisseur en mode démo (lot 4, PRS-7) : il joue le tour de la démo ; une partie normale n'est pas une démo,
    donc gm-agents la lui refuse en production (refus couvert par les tests de gm-agents : la recette le sert en dev)."""
    if 'demo' not in d.games:
        raise Failed('aucune démo ouverte : l’étape arrivee-deux-clics a échoué')
    status, texts = ai_action(d, 'joueur2', "Je descends du bateau et je regarde le phare.", game='demo')
    if status != 'completed' or not any(texts):
        raise Failed(f'tour du MJ IA de la démo : {status}, {len(texts)} narration(s)')
    normal = d.call('joueur1', 'GET', 'hub', f"/api/v1/sessions/{d.games['ia']['session']}/context",
                    what='contexte de la partie au MJ IA')
    if normal.get('demo') is not False:
        raise Failed(f"la partie au MJ IA de l'hôte passe pour une démo : demo={normal.get('demo')}")
    return 'tour de la démo joué par le faux fournisseur ; la partie au MJ IA de l’hôte n’est pas une démo'


def check_quick_access(d):
    """Accès rapide, lot 0 (YVE-361, ART-2, ART-3) : la partie en cours d'un joueur est en tête de son accueil ;
    « Reprendre » est le lien direct de la table ; un compte sans rôle dans la partie ne la voit pas et la table le
    refuse. L'arrivée à sa place sans nouvelle connexion ni clic se constate dans le navigateur (rpg-table,
    tests/test_quick_access_real.py) et à la main (PRS-16)."""
    session = d.games['ia']['session']
    items = d.call('joueur1', 'GET', 'hub', '/api/v1/games/current', what='parties en cours du joueur')['items']
    ids = [item['session_id'] for item in items]
    if not items or ids[0] != 'session/' + session or items[0]['state'] != 'running':
        raise Failed(f'la partie en cours n’est pas en tête de l’accueil : {ids[:3]}')
    link = items[0]['table_url'] or ''
    if items[0]['resume_url'] != link or not link.endswith('/sessions/' + session):
        raise Failed(f"« Reprendre » ne mène pas au lien direct de la table : {items[0]['resume_url']} / {link}")
    # joueur3 : compte à part sur les deux piles (le MJ simulé est l'hôte en local), jamais invité à cette partie.
    outsider = d.call('joueur3', 'GET', 'hub', '/api/v1/games/current', what='parties en cours de joueur3')['items']
    status, _ = d.team['joueur3'].api('GET', 'table', f'/api/v1/sessions/{session}/state')
    if 'session/' + session in {item['session_id'] for item in outsider} or status not in (403, 404):
        raise Failed(f'un compte sans rôle dans la partie la voit ou y entre (table : HTTP {status})')
    return f'« Reprendre » en tête de l’accueil mène au lien direct {link} ; un compte sans rôle est refusé ({status})'


def check_one_active_game(d):
    """Accès rapide, lot 4 (YVE-365, ART-10) : un MJ humain ne mène qu'une partie active. Une deuxième partie du MJ
    simulé, un joueur assis, est refusée au démarrage par le hub (409 `gm_game_active`) en nommant la partie de la
    taverne, qui continue ; la deuxième reste ouverte au MJ, son joueur en est retiré (ses « Parties en cours » ne
    grossissent pas d'une exécution à l'autre). Le sélecteur de parties, l'état gardé et la pastille « ton tour »
    se voient dans le navigateur (rpg-table, tests/test_game_switcher_browser.py, test_quick_access_real.py) et à la
    main (PRS-16)."""
    taverne = d.games['mj']
    gm = taverne['gm']
    opened = d.open_game(gm, 'human', ['joueur1'], taverne['slug'])
    try:
        status, value = d.team[gm].api('POST', 'hub', f"/api/v1/games/{opened['session']}/start")
    finally:
        campaign = opened['campaign'].removeprefix('campaign/')
        members = d.call(gm, 'GET', 'hub', f'/api/v1/campaigns/{campaign}/members', what='joueurs de la deuxième partie')
        for member in members['items']:
            if member['role'] == 'player':
                d.call(gm, 'DELETE', 'hub', f"/api/v1/campaigns/{campaign}/members/{member['user_id'].removeprefix('user/')}",
                       what='retrait du joueur de la deuxième partie')
    named = active_game(status, value)
    if named is None or named.removeprefix('session/') != taverne['session']:
        raise Failed(f'deuxième partie du MJ humain au démarrage : HTTP {status}{reason(value)}, '
                     f'attendu 409 gm_game_active sur la partie de la taverne')
    return 'deuxième partie du MJ humain refusée au démarrage (409), la partie de la taverne proposée à la pause ; ' \
           'la taverne continue'


def check_scene(d):
    after = max([0] + [e.get('seq', 0) for e in d.events('ia', 'joueur1')])
    begin = datetime.now(timezone.utc)
    d.table('ia', 'hote', 'POST', '/scenes/le-quai/launch', {'operation_id': str(uuid4()), 'lang': 'fr'},
            what='lancement de la scène du quai')
    events = d.events('ia', 'joueur1', after)
    shown = [e for e in events if e.get('type') in ('narration.published', 'scene.stage')]
    if {e['type'] for e in shown} != {'narration.published', 'scene.stage'}:
        raise Failed('aucune narration préparée ni décor diffusés aux joueurs après le lancement de la scène')
    # Délai jusqu'à la diffusion aux joueurs (horodatage des événements), sans le préchargement des médias qui la suit
    # dans la réponse au MJ.
    seconds = max((datetime.fromisoformat(e['created_at'].replace('Z', '+00:00')) - begin).total_seconds() for e in shown)
    if seconds > 1.0:
        raise Failed(f'scène affichée en {seconds:.1f} s (1 s au plus)')
    return f'scène du quai lancée en {seconds:.2f} s ; narration préparée et décor reçus par le joueur'


def check_ambiance(d):
    stage = d.table('ia', 'joueur1', 'GET', '/scenes/stage')
    music = stage.get('music') or {}
    if not music.get('url'):
        raise Failed(f'aucune musique sur la scène vue par le joueur : {json.dumps(stage, ensure_ascii=False)[:200]}')
    # Pupitre d'ambiance, lot 2 : les écrans ne jouent la musique préparée que tant que l'ambiance est celle de la scène.
    ambiance = d.table('ia', 'joueur1', 'GET', '/state').get('ambiance') or {}
    if not (stage.get('scene') or {}).get('id') or ambiance.get('scene_id') != stage['scene']['id']:
        raise Failed("musique préparée sur la scène, mais l'ambiance de la table ne vient pas d'elle : "
                     f"{json.dumps(ambiance, ensure_ascii=False)[:200]}")
    licence = (music.get('license') or {}).get('license', 'licence inconnue')
    return f"musique d'ambiance de la scène jouée pour les joueurs ({licence}, ambiance {ambiance.get('ambiance')})"


def check_narration(d):
    role, text = AI_ACTIONS['arrivee'][0]
    status, texts = ai_action(d, f'joueur{role + 1}', text)
    if status != 'completed':
        raise Failed(f'tour du MJ IA {status}')
    if not any(re.search(r'yann|quai', t, re.I) for t in texts):
        raise Failed('narration sans Yann ni le quai : ' + ' / '.join(t[:120] for t in texts)[:300])
    return f'narration du MJ IA reçue ({len(texts)}), elle cite Yann ou le quai'


def limits_path(d):
    return f"/api/v1/me/campaigns/{d.games['ia']['campaign'].removeprefix('campaign/')}/limits"


def check_limits(d):
    """« Mes limites » (garde-fous GF-1 à GF-3) : pour la campagne de la partie au MJ IA seulement, jamais dans le profil
    du compte de test. Seul le MJ IA lit les limites regroupées de la table : ni l'hôte ni un autre joueur."""
    path = limits_path(d)
    d.note('limite', role='joueur1', theme=SAFETY_THEME)
    status, saved = d.team['joueur1'].browser('PUT', path, {'items': [{'type': 'line', 'theme': SAFETY_THEME}]})
    expect(status, (200,), 'limites de joueur1')
    status, mine = d.team['joueur1'].browser('GET', path)
    expect(status, (200,), 'limites relues par joueur1')
    if SAFETY_THEME not in json.dumps(mine):
        raise Failed(f'ligne de joueur1 non enregistrée : {json.dumps(mine, ensure_ascii=False)[:200]}')
    table = f"/api/v1/campaigns/{d.games['ia']['campaign'].removeprefix('campaign/')}/limits/table"
    for role in ('hote', 'joueur2'):
        status, seen = d.team[role].api('GET', 'hub', table)
        if status not in (403, 404) or SAFETY_THEME in json.dumps(seen):
            raise Failed(f'limites de la table lues par {role} : HTTP {status}')
    return "ligne posée en privé par joueur1 ; ni l'hôte ni l'autre joueur ne lisent les limites de la table"


def check_launch_warning(d):
    """Avertissement anonyme au lancement (GF-6) : le thème du scénario heurte la ligne de joueur1."""
    g = d.games['ia']
    check = d.call('hote', 'POST', 'hub', f"/api/v1/games/{g['session']}/limits-check", what='contrôle des limites')
    themes = [w.get('theme') for w in check.get('warnings') or []]
    if check.get('status') != 'checked' or SAFETY_THEME not in themes:
        raise Failed(f"contrôle {check.get('status')}, avertissements {themes}")
    raw = json.dumps(check, ensure_ascii=False)
    named = [role for role in g['players'] if d.team[role].name in raw or d.team[role].sub in raw]
    if named:
        raise Failed('l’avertissement nomme ' + ', '.join(named))
    label = next(w.get('label') for w in check['warnings'] if w.get('theme') == SAFETY_THEME)
    return f"l'hôte est prévenu : « {label} », sans nom ni compte ({len(themes)} avertissement(s))"


def safety_journal(d):
    items = d.table('ia', 'hote', 'GET', '/console/journal?limit=200', what="journal de la console de l'hôte")['items']
    return {item.get('type') for item in items if item.get('kind') == 'safety'}


def check_correction(d):
    """« Corriger » (GF-12, GF-13) : la correction s'applique, ou le MJ IA dit pourquoi il la refuse (fait établi)."""
    g = d.games['ia']
    status, _ = ai_action(d, 'joueur1', "Je montre à Yann la lanterne éteinte, là-haut.")
    if status != 'completed':
        raise Failed(f'tour du MJ IA {status}')
    after = max([0] + [e.get('seq', 0) for e in d.events('ia', 'hote')])
    d.present('ia')
    d.note('correction', role='joueur1')
    action = d.table('ia', 'joueur1', 'POST', '/corrections', {
        'operation_id': str(uuid4()), 'character_ref': g['characters']['joueur1'],
        'text': "Yann ne tient pas de lanterne, il tient une rame.", 'lang': 'fr'}, accepted=(202,), what='correction')
    uuid = action['action_id'].removeprefix('action/')
    done = d.wait('tour de la correction', lambda: (lambda v: v if v.get('status') in FINAL else None)(
        d.table('ia', 'joueur1', 'GET', f'/actions/{uuid}')), timeout=180, every=1)  # fini avant toute annulation
    if done['status'] != 'completed':
        raise Failed(f"tour de la correction {done['status']}")
    outcome = d.wait('issue de la correction', lambda: next((e for e in d.events('ia', 'hote', after) if e.get('type') in (
        'agent.correction.applied', 'agent.correction.refused')), None), timeout=120, every=1)
    kinds = safety_journal(d)
    if not {'correction.requested', outcome['type'].removeprefix('agent.')} <= kinds:
        raise Failed(f"journal de l'hôte sans la correction : {sorted(kinds)}")
    if outcome['type'] == 'agent.correction.refused':
        reason = ((outcome.get('payload') or {}).get('data') or {}).get('reason') or ''
        return f'correction refusée par le MJ IA, qui dit pourquoi : {reason[:120]} ; notée au journal de l’hôte'
    return 'correction appliquée : le récit est reformulé ; notée au journal de l’hôte avec son issue'


def check_undo(d):
    """« Annuler le dernier tour » (GF-14, GF-15) : réservé à l'hôte, annoncé à la table."""
    after = max([0] + [e.get('seq', 0) for e in d.events('ia', 'joueur1')])
    d.table('ia', 'joueur1', 'POST', '/console/undo-turn', {'operation_id': str(uuid4())}, accepted=(403,),
            what='annulation demandée par un joueur')
    begin = d.clock()
    undone = d.table('ia', 'hote', 'POST', '/console/undo-turn', {'operation_id': str(uuid4())},
                     what='annulation du dernier tour')
    seconds = d.clock() - begin
    if not any(e.get('type') == 'turn.undone' for e in d.events('ia', 'joueur1', after)):
        raise Failed('annulation non annoncée à la table')
    if 'turn.undone' not in safety_journal(d):
        raise Failed("annulation absente du journal de l'hôte")
    left = undone.get('unrestored') or []
    return (f"dernier tour annulé par l'hôte en {seconds:.1f} s, annoncé à la table et noté au journal ; refusé à un "
            "joueur" + (f" ; {len(left)} fiche(s) signalée(s) non restaurée(s)" if left else ''))


def check_npc_voice(d):
    after = max([0] + [e.get('seq', 0) for e in d.events('mj', 'joueur1')])
    d.note('réplique', npc=CORENTIN)
    d.table('mj', 'mj', 'POST', '/npc/say', {'operation_id': str(uuid4()), 'npc_id': CORENTIN, 'lang': 'fr',
                                              'key': 'accueil'}, what='réplique de Corentin')
    said = [e['payload'] for e in d.events('mj', 'joueur1', after) if e.get('type') == 'narration.published'
            and ((e.get('payload') or {}).get('npc') or {}).get('id') == CORENTIN]
    if not said:
        raise Failed("le joueur n'a reçu aucune réplique de Corentin")
    npc = said[-1]['npc']
    if not npc.get('portrait') or npc.get('voice') in (None, 'narrator'):
        raise Failed(f'réplique sans portrait ou sans sa voix : {json.dumps(npc, ensure_ascii=False)}')
    return f"Corentin parle à la table avec son portrait et sa voix ({npc.get('voice')})"


def check_npc_animated(d):
    """ID-14 : une réplique improvisée garde le portrait fixe ; une réplique fétiche pré-générée annonce son portrait
    animé, fait la nuit par le PC de calcul (sans PC, comme en préprod, ou avant la nuit : à vérifier à la main)."""
    def said(body, what):
        after = max([0] + [e.get('seq', 0) for e in d.events('mj', 'joueur1')])
        d.table('mj', 'mj', 'POST', '/npc/say', {'operation_id': str(uuid4()), 'npc_id': CORENTIN, 'lang': 'fr', **body},
                what=what)
        lines = [e['payload']['npc'] for e in d.events('mj', 'joueur1', after) if e.get('type') == 'narration.published'
                 and ((e.get('payload') or {}).get('npc') or {}).get('id') == CORENTIN]
        if not lines:
            raise Failed(f"le joueur n'a reçu aucune {what}")
        return lines[-1]
    improvised = said({'text': 'Pas un mot de plus, la marée monte.'}, 'réplique improvisée de Corentin')
    if improvised.get('animated'):
        raise Failed(f'réplique improvisée annoncée animée : {json.dumps(improvised, ensure_ascii=False)}')
    line = said({'key': 'accueil'}, 'réplique fétiche de Corentin')
    if not line.get('animated'):
        raise Manual("portrait animé pas encore fait (la nuit, par le PC de calcul) : sur la télé, la réplique "
                     "« accueil » de Corentin joue son portrait animé puis revient au portrait fixe")
    return 'réplique fétiche de Corentin annoncée animée sur la TV ; réplique improvisée au portrait fixe'


def check_clue(d):
    g, base = d.games['mj'], f"/api/v1/universes/{d.slugs['mj']}"
    d.note('révélation', resource=CLUE)
    d.call('mj', 'POST', 'codex', f'{base}/revelations', {'resource_id': CLUE, 'campaign_ref': g['campaign'],
                                                           'scope': 'all_fields'}, what="révélation de l'indice")
    campaign = '?campaign_ref=' + g['campaign']
    clue = d.call('joueur1', 'GET', 'codex', f'{base}/entities/{CLUE}{campaign}&lang=fr', what="lecture de l'indice")
    if 'carte' not in json.dumps(clue, ensure_ascii=False).lower():
        raise Failed("l'indice lu par le joueur ne contient pas la carte des récifs")
    npc = d.call('joueur1', 'GET', 'codex', f'{base}/entities/{CORENTIN}{campaign}&lang=fr', what='lecture de Corentin')
    if any(secret in json.dumps(npc, ensure_ascii=False) for secret in SECRETS):
        raise Failed('le secret MJ de Corentin est lisible par un joueur')
    return "indice « La carte des récifs » lu par le joueur ; secret MJ de Corentin absent de sa fiche"


def random_draw(d, body):
    """Tirage du MJ d'un clic (rpg-table, tables aléatoires lot 3) ; rend (tirage, renvoi au MJ, secondes)."""
    begin = d.clock()
    done = d.table('mj', d.games['mj']['gm'], 'POST', '/random-tables/draws',
                   {'operation_id': str(uuid4()), 'lang': 'fr', **body}, what='tirage de table')
    return done.get('draw'), done.get('referral'), d.clock() - begin


def random_journal(d, role):
    """Entrées de tables aléatoires du journal de séance du hub, telles que les lit `role` (TA-8) : un joueur n'y lit
    que les tirages montrés (visibilité publique), le MJ tous."""
    path, items = f"/api/v1/sessions/{d.games['mj']['session']}/journal", []
    while True:
        page = d.call(role, 'GET', 'hub', f'{path}?limit=200&offset={len(items)}', what='journal de la séance')
        items += page.get('items') or []
        if not page.get('items') or len(items) >= page.get('total', 0):
            return [e for e in items if (e.get('data') or {}).get('kind') == 'random_table']


def players_see_no_tables(d):
    """Tables et tirages non montrés « MJ seul » (TA-11) : ni la liste ni un tirage chez un joueur."""
    for role in d.games['mj']['players']:
        status, _ = d.team[role].api('GET', 'table', f"/api/v1/sessions/{d.games['mj']['session']}/random-tables")
        if status not in (403, 404):
            raise Failed(f'liste des tables lue par {role} : HTTP {status}')
        hidden = [e for e in random_journal(d, role) if (e.get('data') or {}).get('action') != 'shown']
        if hidden:
            raise Failed(f"tirage non montré lu par {role} au journal : {hidden[0].get('text')}")


def check_random_encounter(d):
    """Tables aléatoires (TA-5, TA-9, TA-10, TA-11) : le MJ tire « Rencontres sur la côte » d'un clic ; le moteur écarte
    les monstres trop forts pour le groupe ; le tirage n'est vu que du MJ ; relancé, c'est un nouveau tirage."""
    g = d.games['mj']
    listing = d.table('mj', g['gm'], 'GET', '/random-tables?lang=fr', what='liste des tables du MJ')
    ids = {t.get('id') for t in listing.get('tables') or []}
    missing = [t for t in (ENCOUNTERS, RUMORS) if t not in ids]
    if missing:
        raise Failed(f"tables absentes de la liste du MJ : {', '.join(missing)} (indisponibles : {listing.get('unavailable')})")
    party = listing.get('party') or {}
    if party.get('level') not in ENCOUNTER_XP:
        raise Failed(f'niveau du groupe inattendu : {party}')
    d.note('table', table=ENCOUNTERS)
    first, referral, seconds = random_draw(d, {'table': ENCOUNTERS})
    if not first:
        raise Failed(f'rien de tiré : {referral}')
    result, step = first.get('result') or {}, (first.get('steps') or [{}])[0]
    budget = ENCOUNTER_XP[party['level']] * party.get('size', 1)
    if not step.get('filtered') or not result.get('count') or not 0 < (result.get('xp') or 0) <= budget:
        raise Failed(f"rencontre non adaptée au groupe de niveau {party['level']} : {json.dumps(result, ensure_ascii=False)}, "
                     f"{step.get('filtered')} ligne(s) écartée(s)")
    again, referral, more = random_draw(d, {'reroll_of': first['id']})
    if not again or again.get('mode') != 'reroll' or again.get('reroll_of') != first['id']:
        raise Failed(f'relance refusée : {referral or again}')
    d.wait('tirage et relance au journal du MJ', lambda: {first['id'], again['id']} <= {
        (e.get('data') or {}).get('id') for e in random_journal(d, g['gm'])}, timeout=30)
    players_see_no_tables(d)
    return (f"« {result.get('label')} » (×{result['count']}, {result['xp']} XP sur un budget de {budget}) pour "
            f"{party.get('size')} personnages de niveau {party['level']}, {step['filtered']} ligne(s) écartée(s) ; "
            f"relancé : « {(again.get('result') or {}).get('label')} » ; vu du seul MJ ; {max(seconds, more):.2f} s au plus")


def check_random_rumor(d):
    """Tirage montré sur la télé (TA-12) : la rumeur tirée en privé est montrée ; les écrans la reçoivent en direct
    (`random_table.shown`) et le journal public de la séance la garde : nom de la table, rumeur et dé seulement, les
    autres lignes de la table restent au MJ."""
    g = d.games['mj']
    d.note('table', table=RUMORS)
    rumor, referral, _ = random_draw(d, {'table': RUMORS})
    if not rumor:
        raise Failed(f'rien de tiré : {referral}')
    d.table('mj', g['gm'], 'POST', '/random-tables/show', {'operation_id': str(uuid4()), 'draw_id': rumor['id']},
            what='tirage montré')
    label = rumor['result'].get('label')
    for role in g['players']:
        shown = d.wait(f'rumeur montrée au journal de {role}', lambda: [
            e.get('data') or {} for e in random_journal(d, role) if (e.get('data') or {}).get('draw_id') == rumor['id']],
            timeout=30)[-1]
        if shown.get('label') != label or not (shown.get('die') or {}).get('faces'):
            raise Failed(f'rumeur montrée à {role} sans son texte ou sans son dé : {json.dumps(shown, ensure_ascii=False)[:200]}')
        extra = set(shown) - {'draw_id', 'name', 'category', 'label', 'count', 'die', 'lang', 'kind', 'action', 'source_ref'}
        if extra:
            raise Failed(f"le tirage montré envoie aussi {', '.join(sorted(extra))} à {role}")
    players_see_no_tables(d)
    return f"« {label} » montrée sur la télé et chez les joueurs avec son dé (d{shown['die']['faces']})"


def check_random_line(d):
    """Lignes des joueurs (TA-9) : joueur1 refuse en privé le thème « araignées et insectes » ; la rumeur des araignées
    n'est plus jamais tirée, ni choisie par le MJ, et le refus n'est écrit dans aucun tirage."""
    g = d.games['mj']
    path = f"/api/v1/me/campaigns/{g['campaign'].removeprefix('campaign/')}/limits"
    d.note('limite', role='joueur1', theme=SPIDER_THEME)
    status, _ = d.team['joueur1'].browser('PUT', path, {'items': [{'type': 'line', 'theme': SPIDER_THEME}]})
    expect(status, (200,), 'limites de joueur1')
    rows, times = [], []
    for _ in range(RUMOR_DRAWS):
        draw, referral, seconds = random_draw(d, {'table': RUMORS})
        if not draw:
            raise Failed(f'rien de tiré : {referral}')
        rows.append(draw['result'].get('row'))
        times.append(seconds)
        if SPIDER_THEME in json.dumps(draw):
            raise Failed('le thème refusé est écrit dans le tirage')
    if SPIDERS in rows:
        raise Failed(f'la rumeur des araignées est tirée malgré la ligne de joueur1 ({rows.count(SPIDERS)} fois)')
    chosen, referral, _ = random_draw(d, {'table': RUMORS, 'choose': SPIDERS})
    if chosen:
        raise Failed('le MJ a pu choisir la rumeur des araignées')
    median = sorted(times)[len(times) // 2]
    if median > DRAW_SECONDS:
        raise Failed(f'tirage en {median:.2f} s (médiane), au-delà de {DRAW_SECONDS:g} s')
    return (f"{RUMOR_DRAWS} tirages sans la rumeur des araignées ({len(set(rows))} rumeurs différentes) ; choix refusé "
            f"({(referral or {}).get('reason')}) ; tirage en {median:.2f} s (médiane)")


def check_fog(d):
    g = d.games['mj']
    d.gm_write('mj', 'PATCH', '/fog', {'enabled': True, 'revealed': [{'x': 0, 'y': 3, 'w': 4, 'h': 4}]})
    before = d.table('mj', 'joueur1', 'GET', '/state')
    fog = before.get('fog') or {}
    if not fog.get('enabled'):
        raise Failed('brouillard non actif vu du joueur')
    hidden = [t for t in state_tokens(d, 'mj', 'joueur1') if t.get('source_ref') == 'codex:' + GWEN]
    if hidden:
        raise Failed('Gwen, hors de la zone révélée, est visible du joueur sous le brouillard')
    role = g['players'][0]
    x = d.face(6, 9)  # case d'arrivée du pion, tirée de la graine
    d.gm_write('mj', 'POST', f"/tokens/{g['tokens'][role].split('/', 1)[1]}/move", {'x': x, 'y': 4, 'override_speed': True})
    d.gm_write('mj', 'PATCH', '/fog', {'revealed': [{'x': 0, 'y': 3, 'w': 4, 'h': 4}, {'x': 4, 'y': 3, 'w': x + 2 - 4, 'h': 4}]})
    after = (d.table('mj', 'joueur1', 'GET', '/state').get('fog') or {}).get('revealed') or []
    cells = lambda rects: sum(r['w'] * r['h'] for r in rects)  # noqa: E731
    if cells(after) <= cells(fog.get('revealed') or []):
        raise Failed('le brouillard ne recule pas après le déplacement du pion')
    return f"carte sous le brouillard ; zone révélée de {cells(fog.get('revealed') or [])} à {cells(after)} cases"


def check_hidden_roll(d):
    g = d.games['mj']
    role = g['players'][0]
    d.note('jet caché demandé', expression='1d20+2', label='Crochetage')
    roll = d.table('mj', 'mj', 'POST', '/hidden-rolls', {
        'operation_id': str(uuid4()), 'kind': 'requested', 'expression': '1d20+2', 'difficulty': 13,
        'label': 'Crochetage', 'target': g['characters'][role], 'lang': 'fr'}, what='jet caché demandé')
    ident = str(roll.get('hidden_roll_id') or '').split('/')[-1]
    d.table('mj', role, 'POST', f'/hidden-rolls/{ident}/roll', {'operation_id': str(uuid4())}, what='jet du joueur')
    seen = d.table('mj', role, 'GET', '/hidden-rolls')
    items = seen.get('items') if isinstance(seen, dict) else seen
    mine = next((i for i in items or [] if str(i.get('hidden_roll_id', '')).split('/')[-1] == ident), None)
    if not mine:
        raise Failed("le joueur ne voit pas son jet")
    if mine.get('difficulty') is not None or '13' in json.dumps({k: v for k, v in mine.items() if 'diff' in k or k == 'dc'}):
        raise Failed('la difficulté cachée est visible du joueur')
    total = mine.get('total') if mine.get('total') is not None else (mine.get('result') or {}).get('total')
    if total is None:
        raise Failed(f'le joueur ne voit pas son résultat : {json.dumps(mine, ensure_ascii=False)[:200]}')
    return 'jet du joueur contre une difficulté cachée : résultat vu, DD jamais montré'


def check_initiative(d):
    g = d.games['mj']
    ids = list(g['tokens'].values())
    d.gm_write('mj', 'PATCH', '/fog', {'enabled': False})  # l'embuscade : les naufrageurs sortent de la brume
    d.gm_write('mj', 'POST', '/combat/start', {'token_ids': ids})
    order = (d.table('mj', 'mj', 'GET', '/state').get('combat') or {}).get('order') or []
    if len(order) != len(ids) or not all(isinstance(o.get('initiative'), int) for o in order):
        raise Failed(f"initiative de {sum(isinstance(o.get('initiative'), int) for o in order)} pions sur {len(ids)}")
    seen = (d.table('mj', 'joueur1', 'GET', '/state').get('combat') or {}).get('order') or []
    if len(seen) != len(ids):
        raise Failed(f"ordre des tours affiché aux joueurs avec {len(seen)} pions sur {len(ids)}")
    return f"combat lancé : initiative de {len(ids)} pions (2 personnages, 3 naufrageurs), ordre des tours affiché"



def pending(answer):
    """Jets demandés par une réponse `roll_required` de la table (règles), où qu'elle les range."""
    for place in (answer, answer.get('rules') or {}, answer.get('result') or {}):
        if place.get('outcome') == 'roll_required' and place.get('rolls'):
            return place['rolls']
    return []


def with_dice(d, game, role, path, body, label, ranges):
    """Commande de règles jouée avec les dés des joueurs simulés (`dice: manual`) : chaque jet demandé reçoit des faces
    tirées de la graine, dans la plage de `ranges` (préfixe de l'identifiant du jet) qui donne l'issue voulue."""
    rolls = []
    for _ in range(5):
        version = d.table(game, d.games[game]['gm'], 'GET', '/state')['version']
        answer = d.table(game, role, 'POST', path, body | {'operation_id': str(uuid4()), 'expected_version': version,
                                                           'dice': 'manual', 'rolls': rolls}, what=label)
        wanted = [w for w in pending(answer) if w.get('id') not in {r['id'] for r in rolls}]
        if not wanted:
            return answer
        for item in wanted:
            spec = item.get('dice') or {}
            faces, count = int(spec.get('faces') or 20), int(spec.get('count') or 1)
            low, high = ranges.get(str(item['id']).split(':')[0], (1, faces))
            rolls.append({'id': item['id'], 'dice': [d.face(low, min(high, faces)) for _ in range(count)]})
    raise Failed(f'{label} : dés toujours demandés après cinq envois')


def npc_hp(d, npc):
    token = next(t for t in state_tokens(d, 'mj', 'mj') if t.get('source_ref') == 'codex:' + npc)
    hp = (token.get('rules') or {}).get('hit_points') or {}
    return hp.get('current') if isinstance(hp, dict) else hp


# Jets en un clic (CDC Jets en un clic) : ce que fait le bouton d'une arme de la fiche (rpg-table, OneClick.tsx), au vrai
# dé : l'attaque est d'abord demandée sans dés (mode proposé par rpg-rules et sa raison), puis jouée avec les faces
# tapées ; si elle touche, les dégâts suivent cette attaque (`attack`), leur total tapé. La CA de la cible ne part
# jamais vers un joueur (JU-9).
def weapon(d, role):
    """Première arme de la fiche avec ses dégâts, lue par la table dans rpg-characters (`roll-options`). Un personnage
    prêt part avec l'équipement de départ de sa classe (YVE-537) : sans arme, l'étape échoue, rien ne la remplace."""
    g = d.games['mj']
    options = d.table('mj', role, 'GET', f"/roll-options?token={g['tokens'][role]}&lang=fr", what='jets de la fiche')
    found = next((a for a in options.get('attacks') or [] if a.get('kind') == 'weapon' and a.get('damage')
                  and isinstance(a.get('attack_bonus'), int)), None)
    if not options.get('available') or not found:
        raise Failed(f"aucune arme avec ses dégâts sur la fiche de {role} : "
                     f"{json.dumps(options.get('attacks'), ensure_ascii=False)[:300]}")
    return found


def player_resolve(d, role, body, what):
    version = d.table('mj', d.games['mj']['gm'], 'GET', '/state')['version']
    return d.table('mj', role, 'POST', '/resolve', {'operation_id': str(uuid4()), 'expected_version': version,
                                                    'lang': 'fr', **body}, what=what)


def defense_seen(value):
    """CA ou marge de la cible dans ce qu'a reçu un joueur (JU-9) : le chemin trouvé, sinon None."""
    if isinstance(value, dict):
        if value.get('kind') == 'ac' and 'value' in value:
            return 'target.value'
        for key, item in value.items():
            if key in ('margin', 'armor_class', 'ac'):
                return key
            found = defense_seen(item)
            if found:
                return f'{key}.{found}'
    if isinstance(value, list):
        return next((found for found in map(defense_seen, value) if found), None)
    return None


def one_click_attack(d, role, target, faces):
    """Attaque de l'arme de la fiche contre `target`, au vrai dé : `faces(roll)` donne les faces tapées pour le jet
    demandé. Rend (arme, jet demandé, réponse, test d20 joué)."""
    g = d.games['mj']
    arm = weapon(d, role)
    action = {'kind': 'attack_roll', 'label': arm['name'], 'user': g['tokens'][role], 'target': g['tokens'][target],
              'rollers': [{'creature': g['tokens'][role], 'modifier': arm['attack_bonus']}]}
    preview = player_resolve(d, role, {'action': action, 'dice': 'manual', 'apply': False}, "aperçu de l'attaque")
    asked = (preview.get('rules') or {}).get('rolls') or []
    if preview.get('outcome') != 'roll_required' or len(asked) != 1:
        raise Failed(f"attaque : aucun jet demandé ({preview.get('outcome')})")
    typed = faces(asked[0])
    d.note('attaque', role=role, target=target, faces=typed)
    hit = player_resolve(d, role, {'action': action, 'dice': 'manual', 'rolls': [{'id': asked[0]['id'], 'dice': typed}]},
                         'attaque')
    test = next((e for e in (hit.get('rules') or {}).get('effects') or [] if e.get('brick') == 'outcome.d20_test'), None)
    if test is None:
        raise Failed(f"attaque : pas de jet d20 joué ({hit.get('outcome')})")
    leak = defense_seen(preview) or defense_seen(hit)
    if leak:
        raise Failed(f'défense de la cible reçue par le joueur ({leak})')
    return arm, asked[0], hit, test


def one_click_damage(d, role, arm, hit, low=True):
    """Dégâts de l'arme après une attaque touchée (bouton allumé, JU-10) : la table demande les dés (« Lance 1d8 »), le
    joueur tape leur total (bas de la plage avec `low` : la cible survit pour la suite de la démo). Rend (jets demandés,
    réponse)."""
    g = d.games['mj']
    action = {'kind': 'damage', 'user': g['tokens'][role], 'label': arm['name'], 'damage': arm['damage']}
    preview = player_resolve(d, role, {'action': action, 'attack': hit['resolution_id'], 'dice': 'manual', 'apply': False},
                             'aperçu des dégâts')
    asked = [r for r in (preview.get('rules') or {}).get('rolls') or [] if (r.get('dice') or {}).get('faces')]
    if preview.get('outcome') != 'roll_required' or not asked:
        raise Failed(f"dégâts : aucun dé demandé ({preview.get('outcome')})")
    rolls = []
    for item in asked:
        count, faces = int(item['dice'].get('count') or 1), int(item['dice']['faces'])
        rolls.append({'id': item['id'], 'total': d.face(count, min(count * faces, count + 2) if low else count * faces)})
    done = player_resolve(d, role, {'action': action, 'attack': hit['resolution_id'], 'dice': 'manual', 'rolls': rolls},
                          'dégâts')
    if defense_seen(done):
        raise Failed(f'défense de la cible reçue par le joueur ({defense_seen(done)})')
    return asked, done


def asked_dice(asked):
    return ' + '.join(f"{a['dice'].get('count') or 1}d{a['dice']['faces']}" for a in asked)


def hit_faces(d, roll):
    """Une face qui touche la CA 12 de Gwen sans critique, pour chaque d20 demandé (avantage : la plus haute gardée)."""
    return [d.face(14, 19) for _ in range(int((roll.get('dice') or {}).get('count') or 1))]


def wounded(d, before, what):
    after = npc_hp(d, GWEN)
    if after is None or (before is not None and after >= before):
        raise Failed(f'{what} : PV de Gwen inchangés ({before} → {after})')
    return after


def check_attack(d):
    """Une attaque du bouton de la fiche, puis ses dégâts (Jets en un clic, lot 2 : un joueur ne fait des dégâts qu'après
    une attaque touchée)."""
    g = d.games['mj']
    role = g['players'][1]  # la guerrière
    before = npc_hp(d, GWEN)
    arm, _, hit, test = one_click_attack(d, role, GWEN, lambda roll: hit_faces(d, roll))
    if test.get('success') is not True:
        raise Failed(f"attaque ratée avec {test.get('dice')} : {test.get('success')}")
    one_click_damage(d, role, arm, hit)
    after = wounded(d, before, 'attaque')
    return f'attaque « {arm["name"]} » résolue par les règles, puis ses dégâts ; PV de Gwen : {before or "pleins"} → {after}'


def gwen_condition(d, condition):
    token = next(t for t in state_tokens(d, 'mj', d.games['mj']['gm']) if t.get('source_ref') == 'codex:' + GWEN)
    return next((c for c in (token.get('rules') or {}).get('conditions') or []
                 if condition in json.dumps(c) and isinstance(c, dict)), None)


def check_one_click_advantage(d):
    """Jets en un clic (JU-4, JU-5, JU-9 à JU-11, critère 2) : Gwen entravée, le moteur propose l'avantage avec sa raison ;
    la guerrière tape ses deux d20, le plus haut est gardé ; « Touché » sans la CA ; « Lance 1d8 », total tapé ; les PV
    baissent. Le mode de dés de la campagne passe au vrai dé ; la magicienne garde le dé de la table pour elle (JU-6)."""
    g = d.games['mj']
    role, other, gm = g['players'][1], g['players'][0], g['gm']
    d.table('mj', gm, 'PUT', '/dice-mode', {'scope': 'campaign', 'mode': 'manual'}, what='mode de dés de la campagne')
    d.table('mj', other, 'PUT', '/dice-mode', {'scope': 'me', 'mode': 'server'}, what='mode de dés de la magicienne')
    modes = {r: d.table('mj', r, 'GET', '/dice-mode').get('effective') for r in (role, other)}
    if modes != {role: 'manual', other: 'server'}:
        raise Failed(f'modes de dés retenus : {modes}')
    d.gm_write('mj', 'POST', '/conditions', {'target': g['tokens'][GWEN], 'condition': 'condition/restrained', 'lang': 'fr'})
    before = npc_hp(d, GWEN)
    shown = {}

    def two_faces(roll):
        shown.update(roll)
        if roll.get('mode') != 'advantage' or (roll.get('dice') or {}).get('count') != 2:
            raise Failed(f"avantage non proposé contre Gwen entravée : {roll.get('mode')}, {roll.get('dice')}")
        high, low = d.face(14, 19), d.face(1, 5)
        shown['typed'] = [high, low]
        return [high, low]
    begin = d.clock()
    arm, roll, hit, test = one_click_attack(d, role, GWEN, two_faces)
    took = d.clock() - begin
    reasons = roll.get('advantage_sources') or []
    if not any('restrained' in str(r) for r in reasons):
        raise Failed(f"raison de l'avantage absente : {reasons}")
    if test.get('kept') != max(shown['typed']) or test.get('success') is not True or test.get('critical'):
        raise Failed(f"faces {shown['typed']} : gardé {test.get('kept')}, touché {test.get('success')}")
    asked, _ = one_click_damage(d, role, arm, hit)
    after = wounded(d, before, 'dégâts au vrai dé')
    condition = gwen_condition(d, 'restrained')  # Gwen libérée : la suite de la démo la retrouve telle quelle
    if condition:
        version = d.table('mj', gm, 'GET', '/state')['version']
        d.table('mj', gm, 'POST', '/conditions/remove', {'operation_id': str(uuid4()), 'expected_version': version,
                'token_id': g['tokens'][GWEN], 'instance': condition.get('instance') or condition.get('id'), 'lang': 'fr'},
                what="fin de l'état « entravé »")
    high, low = shown['typed']
    return (f"« {arm['name']} » au vrai dé contre Gwen entravée : avantage proposé ({', '.join(map(str, reasons))}), "
            f"{high} et {low} tapés, {test.get('kept')} gardé, « Touché » sans la CA en {took:.2f} s ; « Lance "
            f"{asked_dice(asked)} », total tapé ; PV de Gwen {before or 'pleins'} → {after}")


def check_one_click_critical(d):
    """Critique (JU-12, JU-14) : un 20 naturel touche, et la table annonce deux fois plus de dés de dégâts, selon rpg-rules."""
    g = d.games['mj']
    role = g['players'][1]
    before = npc_hp(d, GWEN)
    arm, _, hit, test = one_click_attack(d, role, GWEN, lambda roll: [20] * int((roll.get('dice') or {}).get('count') or 1))
    if not test.get('critical') or test.get('success') is not True:
        raise Failed(f"20 naturel : critique {test.get('critical')}, touché {test.get('success')}")
    asked, _ = one_click_damage(d, role, arm, hit)
    normal = sum(int(part['dice'].split('d')[0] or 1) for part in arm['damage'] if part.get('dice'))
    if sum(int(a['dice'].get('count') or 1) for a in asked) != 2 * normal:
        raise Failed(f"dés du critique : {asked_dice(asked)} demandés pour {normal} dé(s) d'arme")
    after = wounded(d, before, 'dégâts du critique')
    return f"20 naturel : « Critique : lance {asked_dice(asked)} » (dés de l'arme doublés) ; PV de Gwen {before} → {after}"


def check_one_click_request(d):
    """« Perception pour tout le monde » (JU-2) : le MJ demande le jet de la fiche à chaque joueur ; la demande allume le
    bouton (elle nomme le jet de la fiche) ; le bonus vient de chaque fiche ; la magicienne touche (dé de la table), la
    guerrière tape son vrai dé ; le MJ reçoit les deux totaux."""
    g = d.games['mj']
    gm, players = g['gm'], g['players']
    d.note('demande de jet', check='skill/perception')
    group = d.table('mj', gm, 'POST', '/hidden-rolls', {
        'operation_id': str(uuid4()), 'kind': 'group', 'check': 'skill/perception', 'label': 'Perception', 'lang': 'fr',
        'members': [{'target': g['characters'][r]} for r in players]}, what='Perception pour tout le monde')
    totals = {}
    for role in players:
        seen = d.table('mj', role, 'GET', '/hidden-rolls?recent=true').get('items') or []
        asked = next((i for i in seen if i.get('group_id') == group['hidden_roll_id']
                      and str(i.get('character_ref', '')).endswith(g['characters'][role].rsplit('/', 1)[-1])), None)
        if not asked or asked.get('check') != 'skill/perception' or asked.get('status') != 'requested':
            raise Failed(f'bouton du jet demandé éteint chez {role} : {json.dumps(asked, ensure_ascii=False)[:200]}')
        bonus = next((c.get('bonus') for c in d.table('mj', role, 'GET', f"/roll-options?token={g['tokens'][role]}&lang=fr")
                      .get('checks') or [] if c.get('check') == 'skill/perception'), None)
        if isinstance(bonus, int) and bonus and not str(asked.get('expression')).replace(' ', '').endswith(f'{bonus:+d}'):
            raise Failed(f"bonus de la fiche de {role} ({bonus:+d}) absent de la demande : {asked.get('expression')}")
        manual = d.table('mj', role, 'GET', '/dice-mode').get('effective') == 'manual'
        body = {'operation_id': str(uuid4()), 'mode': 'normal'} | ({'entered': [d.face(1, 20)]} if manual else {})
        ident = asked['hidden_roll_id'].removeprefix('hidden-roll/')
        rolled = d.table('mj', role, 'POST', f'/hidden-rolls/{ident}/roll', body, what=f'jet de {role}')
        totals[role] = ((rolled.get('result') or {}).get('total'), 'vrai dé' if manual else 'dé de la table')
    items = d.table('mj', gm, 'GET', '/hidden-rolls?recent=true').get('items') or []
    got = {i.get('hidden_roll_id'): (i.get('result') or {}).get('total') for i in items if i.get('group_id') == group['hidden_roll_id']}
    if len(got) != len(players) or None in got.values():
        raise Failed(f'totaux reçus par le MJ : {got}')
    said = ', '.join(f'{r} {t} ({how})' for r, (t, how) in totals.items())
    return f"Perception demandée à {len(players)} joueurs, bouton allumé sur chaque fiche, bonus de la fiche ; {said} ; le MJ a les deux totaux"


LISTEN = "Je tends l'oreille vers la falaise, à l'affût d'un pas dans la brume."  # le MJ IA demande la Perception


def check_one_click_ai_request(d):
    """Le MJ IA demande le jet de la fiche (JU-2) : joueur1 tend l'oreille ; le MJ IA lit l'échelle des DD et lui demande sa
    Perception ; le bouton s'allume sur sa fiche (la demande nomme le jet de la fiche), sans la difficulté ; joueur1 touche
    et voit son total, jamais la difficulté ni l'issue."""
    role = 'joueur1'
    path = '/hidden-rolls?recent=true'
    before = {i.get('hidden_roll_id') for i in d.table('ia', role, 'GET', path).get('items') or []}
    status, _ = ai_action(d, role, LISTEN)
    if status != 'completed':
        raise Failed(f'tour du MJ IA {status}')
    asked = next((i for i in d.table('ia', role, 'GET', path).get('items') or []
                  if i.get('hidden_roll_id') not in before and i.get('check') == 'skill/perception'), None)
    if not asked or asked.get('kind') != 'requested' or asked.get('status') != 'requested':
        raise Failed(f'aucune demande de Perception du MJ IA chez {role} : {json.dumps(asked, ensure_ascii=False)[:200]}')
    ident = asked['hidden_roll_id'].removeprefix('hidden-roll/')
    rolled = d.table('ia', role, 'POST', f'/hidden-rolls/{ident}/roll', {'operation_id': str(uuid4()), 'mode': 'normal'},
                     what=f'jet de {role}')
    for item in (asked, rolled):
        if item.get('difficulty') is not None or item.get('dc') is not None or item.get('outcome') is not None:
            raise Failed(f'difficulté ou issue du jet demandé par le MJ IA visible de {role}')
    total = (rolled.get('result') or {}).get('total')
    if asked.get('secret'):
        # Le modèle a le droit de demander un jet secret (JU-3) : le joueur touche, seul le MJ voit le dé et le total.
        for item in (asked, rolled):
            if (item.get('result') or {}).get('total') is not None or item.get('roll_id'):
                raise Failed(f'total ou jet du jet secret demandé par le MJ IA visible de {role}')
        mine = next((i for i in d.table('ia', 'hote', 'GET', path).get('items') or []
                     if i.get('hidden_roll_id') == asked['hidden_roll_id']), None)
        gm_total = ((mine or {}).get('result') or {}).get('total')
        if gm_total is None:
            raise Failed(f'total du jet secret absent chez le MJ : {json.dumps(mine, ensure_ascii=False)[:200]}')
        return (f"{role} tend l'oreille : Perception demandée par le MJ IA, bouton allumé sur sa fiche ({asked.get('expression')}) "
                f"sans la difficulté ; jet secret : total au MJ seul ({gm_total}), ni total, ni difficulté, ni issue chez {role}")
    if total is None:
        raise Failed(f'total du jet absent chez {role} : {json.dumps(rolled, ensure_ascii=False)[:200]}')
    return (f"{role} tend l'oreille : Perception demandée par le MJ IA, bouton allumé sur sa fiche ({asked.get('expression')}) "
            f"sans la difficulté ; {role} touche, total {total}, ni difficulté ni issue")


def rolls_seen(d, role):
    """Jets publics relus par un écran (`GET /rolls` rend leurs événements `roll.result`, le jet dans `payload`)."""
    page = d.table('mj', role, 'GET', '/rolls?limit=200')
    return [item.get('payload') or {} for item in page.get('items') or []]


def check_one_click_typo(d):
    """Faute de frappe (JU-15) : la guerrière tape 2 au lieu de son vrai dé et se corrige tant que le tour n'est pas passé ;
    l'autre joueuse ne le peut pas ; une fois le tour passé, seul le MJ corrige, et la correction est au journal."""
    g = d.games['mj']
    role, other, gm = g['players'][1], g['players'][0], g['gm']
    typo, meant, later = 2, d.face(10, 19), d.face(3, 9)
    d.note('faute de frappe', typo=typo, meant=meant, later=later)
    roll = d.table('mj', role, 'POST', '/rolls', {'operation_id': str(uuid4()), 'expression': '1d20+3', 'reason': 'Athlétisme',
                                                  'entered': [typo], 'lang': 'fr'}, what='jet au vrai dé')
    ident = roll['roll_id'].removeprefix('roll/')

    def correct(who, face, accepted=(200,)):
        return d.table('mj', who, 'POST', f'/rolls/{ident}/correction', {'operation_id': str(uuid4()), 'entered': [face],
                       'lang': 'fr'}, accepted=accepted, what=f'correction par {who}')
    d.table('mj', other, 'POST', f'/rolls/{ident}/correction', {'operation_id': str(uuid4()), 'entered': [meant], 'lang': 'fr'},
            accepted=(403,), what="correction par l'autre joueuse")
    fixed = correct(role, meant)
    if fixed.get('total') != meant + 3:
        raise Failed(f"correction du joueur : total {fixed.get('total')} au lieu de {meant + 3}")
    d.gm_write('mj', 'POST', '/combat/next', {})
    correct(role, later, accepted=(403,))
    by_gm = correct(gm, later)
    seen = next((r for r in rolls_seen(d, other) if r.get('roll_id') == roll['roll_id']), {})
    if seen.get('total') != later + 3:
        raise Failed(f"jet corrigé vu de la table : {seen.get('total')} au lieu de {later + 3}")
    path = f"/api/v1/sessions/{g['session']}/journal?limit=200"
    d.wait('correction du MJ au journal', lambda: any(
        (e.get('data') or {}).get('corrects') == roll['roll_id'] and (e.get('data') or {}).get('by') == 'gm'
        for e in d.call(role, 'GET', 'hub', path).get('items') or []), timeout=30)
    return (f"{typo} tapé, corrigé par la joueuse en {meant} avant la fin du tour (total {fixed['total']}) ; l'autre joueuse "
            f"refusée ; tour passé : joueuse refusée, MJ corrige en {later} (total {by_gm.get('total')}), noté au journal")


def check_one_click_secret(d):
    """Jets secrets (JU-3, JU-7) : la magicienne touche une Perception secrète, le MJ tape son vrai dé pour Gwen ; aucun
    résultat chez un joueur ni sur la télé (vue publique), le MJ a les deux."""
    g = d.games['mj']
    role, other, gm = g['players'][0], g['players'][1], g['gm']
    d.note('jets secrets')
    asked = d.table('mj', gm, 'POST', '/hidden-rolls', {
        'operation_id': str(uuid4()), 'kind': 'requested', 'target': g['characters'][role], 'check': 'skill/perception',
        'label': 'Perception', 'secret': True, 'lang': 'fr'}, what='Perception secrète')
    ident = asked['hidden_roll_id'].removeprefix('hidden-roll/')
    tapped = d.table('mj', role, 'POST', f'/hidden-rolls/{ident}/roll', {'operation_id': str(uuid4())}, what='la joueuse touche')
    face = d.face(1, 20)
    own = d.table('mj', gm, 'POST', '/hidden-rolls', {'operation_id': str(uuid4()), 'kind': 'secret', 'expression': '1d20+3',
                  'entered': [face], 'label': 'Discrétion de Gwen', 'lang': 'fr'}, what='jet secret du MJ au vrai dé')
    secret = {asked['hidden_roll_id'], own['hidden_roll_id']}
    # Les jets tirés se lisent chez le MJ : la copie de la joueuse n'a ni résultat ni roll_id (JU-3).
    gm_view = {i.get('hidden_roll_id'): i for i in d.table('mj', gm, 'GET', '/hidden-rolls?recent=true').get('items') or []}
    rolls = {(gm_view.get(s) or {}).get('roll_id') for s in secret} - {None}
    if len(rolls) != 2:
        raise Failed(f'jets tirés des jets secrets absents chez le MJ : {sorted(rolls)}')

    def leaks(items):
        for item in items:
            if item.get('hidden_roll_id') in secret and (item.get('result') or item.get('roll_id')):
                return item
            if rolls & {item.get('roll_id')}:
                return item
        return None
    if tapped.get('result') or tapped.get('roll_id'):
        raise Failed('résultat du jet secret rendu à la joueuse')
    for who, path in ((role, '/hidden-rolls?recent=true'), (other, '/hidden-rolls?recent=true'), (gm, '/hidden-rolls?view=tv&recent=true')):
        if leaks(d.table('mj', who, 'GET', path).get('items') or []):
            raise Failed(f"jet secret visible ({'télé' if 'view=tv' in path else who}, jets cachés)")
    for who in (role, other):
        if leaks(rolls_seen(d, who)):
            raise Failed(f'jet secret visible ({who}, jets publics)')
    events = [e for r in (role, other) for e in d.events('mj', r) if e.get('type') == 'roll.result']
    if any((e.get('payload') or {}).get('roll_id') in rolls or (e.get('payload') or {}).get('hidden_roll_id') in secret
           for e in events):
        raise Failed('roll.result du jet secret envoyé à un joueur')
    mine = {s: ((gm_view.get(s) or {}).get('result') or {}).get('total') for s in secret}
    if None in mine.values():
        raise Failed(f'totaux des jets secrets absents chez le MJ : {mine}')
    return ("Perception secrète touchée par la joueuse et vrai dé du MJ pour Gwen : aucun résultat chez les joueurs ni sur "
            "la télé (jets cachés, jets publics, événements), les deux totaux chez le MJ")


def check_zone(d):
    g = d.games['mj']
    token = next(t for t in state_tokens(d, 'mj', 'mj') if t.get('id') == g['tokens'][g['players'][0]])
    d.note('zone', shape='cube', size_feet=10)
    # Cube de 3 m posé contre le premier personnage (l'origine est le centre de la face de départ).
    zone = d.table('mj', 'mj', 'POST', '/zones', {
        'operation_id': str(uuid4()), 'placement_id': str(uuid4()), 'label': 'Fiole de gaz', 'lang': 'fr',
        'template': {'shape': 'cube', 'size_feet': 10, 'origin': {'x': token['x'], 'y': token['y'] + 1},
                     'direction': {'x': 1, 'y': 0}}}, what='zone de la fiole de gaz')
    touched = [r for r in g['players'] if g['tokens'][r] in json.dumps(zone)] or [g['players'][0]]
    # Sauvegarde de Constitution DD 12 de chaque personnage pris dans la zone : le premier rate, les autres réussissent.
    g['poisoned'] = touched[0]
    for index, role in enumerate(touched):
        save = (1, 4) if index == 0 else (17, 20)
        d.note('sauvegarde', role=role)
        with_dice(d, 'mj', 'mj', '/conditions', {
            'target': g['tokens'][role], 'condition': 'condition/poisoned', 'save': {'ability': 'con', 'dc': 12},
            'source': g['tokens'][GWEN], 'lang': 'fr'}, f'sauvegarde de {role}', {'saving_throw': save})
    return (f"zone d'effet (cube de 3 m) posée ; {len(touched)} personnage(s) touché(s), sauvegarde de Constitution "
            "DD 12 jouée pour chacun")


def check_measure(d):
    """Mesure des distances, lot 1 (MD-1, MD-8, MD-9) : la règle d'un joueur, du pion de son personnage à l'ennemi le
    plus éloigné qu'il voit, mesurée par rpg-rules ; privée, ni l'autre joueur, ni le MJ, ni la vue de la télé ne la
    reçoivent ; partagée, la vue de la télé la montre."""
    g = d.games['mj']
    role, other = g['players'][0], g['players'][1]
    tokens = state_tokens(d, 'mj', role)
    mine = next(t for t in tokens if t.get('id') == g['tokens'][role])
    enemies = [t for t in tokens if not str(t.get('source_ref') or '').startswith('characters:')]
    if not enemies:
        raise Failed("aucun ennemi visible du joueur pour la mesure")
    target = max(enemies, key=lambda t: max(abs(t['x'] - mine['x']), abs(t['y'] - mine['y'])))
    ident = str(uuid4())
    body = {'measure_id': ident, 'points': [{'x': int(mine['x']), 'y': int(mine['y'])}, {'x': int(target['x']), 'y': int(target['y'])}],
            'lang': 'fr'}
    d.note('mesure', role=role)
    measure = d.table('mj', role, 'POST', '/measures', body, what='mesure du joueur')
    distance = measure.get('distance') or {}
    if measure.get('approximate') or not distance.get('cells'):
        raise Failed(f"mesure sans le moteur de règles : {distance or 'aucune distance'}"
                     f"{' (approximative)' if measure.get('approximate') else ''}")

    def tv():
        items = d.table('mj', g['gm'], 'GET', '/measures?view=tv').get('items') or []
        return any(m.get('measure_id') == ident for m in items)
    seen = [*(d.table('mj', other, 'GET', '/measures').get('items') or []),
            *(d.table('mj', g['gm'], 'GET', '/measures').get('items') or [])]
    if tv() or any(m.get('measure_id') == ident for m in seen):
        raise Failed("mesure privée visible d'un autre écran")
    d.table('mj', role, 'POST', '/measures', body | {'shared': True}, what='partage de la mesure')
    if not tv():
        raise Failed('mesure partagée absente de la télé')
    d.table('mj', role, 'DELETE', f'/measures/{ident}', accepted=(204,), what='mesure effacée')
    label = f"{distance['meters']:g} m ({distance['cells']} cases)"
    return f"mesure de {label} par le moteur de règles ; vue du seul joueur, puis partagée sur la télé"


def check_range(d):
    """Mesure des distances, lot 2 (MD-7, MD-12, MD-13) : avec Poigne électrique (contact), l'ennemi le plus éloigné que
    le joueur voit est hors de portée et son jet est refusé ; « Demander au MJ » : la demande ne va qu'au MJ ; refusée,
    rien ne part ; accordée, le jet part et l'exception est au journal de la partie."""
    g = d.games['mj']
    role, other, gm = g['players'][0], g['players'][1], g['gm']
    mine = g['tokens'][role]
    enemies = {t['id'] for t in state_tokens(d, 'mj', role) if not str(t.get('source_ref') or '').startswith('characters:')}
    source, label = {'spell': 'spell/shocking-grasp'}, 'Poigne électrique'
    d.note('portée', role=role)
    ranges = d.table('mj', role, 'POST', '/ranges', {'user': mine, 'source': source, 'lang': 'fr'}, what='portées du joueur')
    if ranges.get('approximate'):
        raise Failed('portées sans le moteur de règles')
    far = [b for b in ranges.get('targets') or [] if b.get('band') == 'out_of_range' and b.get('target') in enemies]
    if not far:
        raise Failed(f"aucun ennemi hors de portée d'un sort de contact : {ranges.get('targets')}")
    target = max(far, key=lambda b: b.get('distance_feet') or 0)
    action = {'kind': 'attack_roll', 'label': label, 'user': mine, 'target': target['target'],
              'rollers': [{'creature': mine, 'modifier': 5}]}

    def attack(exception=None, accepted=(200,)):
        version = d.table('mj', gm, 'GET', '/state')['version']
        return d.table('mj', role, 'POST', '/resolve', {'operation_id': str(uuid4()), 'expected_version': version, 'action': action,
            'range': source, 'lang': 'fr', **({'range_exception': exception} if exception else {})}, accepted=accepted,
            what='jet hors de portée' + (' avec exception' if exception else ''))

    def ask():
        return d.table('mj', role, 'POST', '/range-requests', {'operation_id': str(uuid4()), 'user': mine, 'target': target['target'],
                                                              'source': source, 'label': label, 'lang': 'fr'}, what='demande au MJ')

    def decide(item, accepted):
        ident = item['id'].removeprefix('range-request/')
        d.table('mj', gm, 'POST', f'/range-requests/{ident}/decision', {'operation_id': str(uuid4()), 'accepted': accepted,
            **({} if accepted else {'reason': 'Trop loin pour un sort de contact.'})}, what='décision du MJ')
    attack(accepted=(409,))  # hors de portée, sans exception : rien ne part
    refused = ask()
    if refused['id'] not in [i.get('id') for i in d.table('mj', gm, 'GET', '/range-requests?status=pending').get('items') or []]:
        raise Failed('demande absente chez le MJ')
    if d.table('mj', other, 'GET', '/range-requests').get('items'):
        raise Failed("demande visible d'un autre joueur")
    decide(refused, False)
    attack(refused['id'], accepted=(409,))
    granted = ask()
    decide(granted, True)
    attack(granted['id'])
    path = f"/api/v1/sessions/{g['session']}/journal?limit=200"
    d.wait("exception de portée au journal", lambda: any(
        (e.get('data') or {}).get('range_request_id') == granted['id'] for e in d.call(role, 'GET', 'hub', path).get('items') or []),
        timeout=30)
    metres = f"{(target.get('distance_meters') or 0):g} m"
    return (f"cible à {metres} hors de portée de {label} : jet refusé ; demande au MJ vue de lui seul ; refusée, rien ne part ; "
            "accordée, le jet part et l'exception est au journal")


MUD = 'boue-du-sentier'


def check_mud(d):
    """Mesure des distances, lot 4 (MD-4, MD-6, MD-15, MD-16) : le MJ dessine en partie une bande de boue sur toute la
    hauteur de la carte (colonnes 3 et 4, pas de détour possible) ; la joueuse n'en reçoit que les cases, pas les contours.
    À son tour, la magicienne traverse de (2, 4) à (5, 4) : 3 cases à plat, 5 de déplacement ; le déplacement restant le
    reprend et un pas au-delà est refusé. La boue est retirée et le pion remis en place pour la suite de la démo."""
    g = d.games['mj']
    role, gm = g['players'][0], g['gm']
    hero = g['tokens'][role]
    uuid = hero.split('/', 1)[1]

    def combat():
        return d.table('mj', gm, 'GET', '/state').get('combat') or {}
    order = [e['token_id'] for e in combat().get('order') or []]
    if hero not in order:
        raise Failed('la magicienne ne prend pas part au combat')
    for _ in order:  # jusqu'à son tour : son déplacement repart de zéro
        if combat().get('active_token_id') == hero and not combat().get('moved_ft'):
            break
        d.gm_write('mj', 'POST', '/combat/next', {})
    if combat().get('active_token_id') != hero:
        raise Failed("le tour de la magicienne ne revient pas")
    home = next(t for t in state_tokens(d, 'mj', gm) if t.get('id') == hero)
    d.gm_write('mj', 'POST', f'/tokens/{uuid}/move', {'x': 2, 'y': 4, 'override_speed': True})
    d.note('boue', role=role)
    d.gm_write('mj', 'PUT', '/terrain', {'difficult_terrain': [{'id': MUD, 'c': [.15, 0, .25, 0, .25, 1, .15, 1]}]})
    state = d.table('mj', role, 'GET', '/state')
    terrain = state.get('difficult_terrain') or {}
    if 'zones' in terrain or MUD in json.dumps(state):
        raise Failed('les contours de la boue, réservés au MJ, sont envoyés à la joueuse')
    width = state['map']['width']
    if (terrain.get('cells') or '')[4 * width + 3:4 * width + 5] != '11':
        raise Failed(f"la boue n'est pas sur la carte de la joueuse : {terrain or 'aucune case'}")
    planned = d.table('mj', role, 'GET', f'/tokens/{uuid}/path?x=5&y=4', what='trajet proposé à la joueuse')
    if (planned.get('cells'), planned.get('movement_cells')) != (3, 5):
        raise Failed(f"la boue ne compte pas double : {planned.get('cells')} cases, {planned.get('movement_cells')} de déplacement")

    def move(x, accepted=(200,)):
        version = d.table('mj', gm, 'GET', '/state')['version']
        return d.table('mj', role, 'POST', f'/tokens/{uuid}/move', {
            'operation_id': str(uuid4()), 'expected_version': version, 'x': x, 'y': 4}, accepted=accepted,
            what='déplacement de la joueuse')
    move(5)
    now = combat()
    grid = state['map']
    step = grid['distance_per_cell'] / (0.3 if grid.get('unit') == 'm' else 1)  # pieds par case, comme la table
    speed = next(e['walk_speed_ft'] for e in now['order'] if e['token_id'] == hero)
    if now.get('moved_ft') != 5 * step:
        raise Failed(f"déplacement compté {now.get('moved_ft')} pieds au lieu de {5 * step:g} (5 cases)")
    left = speed - now['moved_ft']
    beyond = move(5 + int(left // step) + 1, accepted=(200, 409))
    if (beyond.get('error') or {}).get('code') != 'movement_exceeded':
        raise Failed(f'un pas au-delà du déplacement restant ({left:g} pieds) est accepté')
    d.gm_write('mj', 'PUT', '/terrain', {'difficult_terrain': []})
    d.gm_write('mj', 'POST', f'/tokens/{uuid}/move', {'x': home['x'], 'y': home['y'], 'override_speed': True})
    metres = f'{left * 0.3:g}'.replace('.', ',')
    return ('boue dessinée par le MJ en partie ; la magicienne la traverse : 3 cases à plat, 5 de déplacement (la boue '
            f'compte double) ; reste {metres} m, un pas au-delà est refusé')


def check_condition(d):
    g = d.games['mj']
    role = g.get('poisoned') or g['players'][0]  # celui qui a raté la sauvegarde
    other = next(r for r in g['players'] if r != role)

    def poisoned(viewer):
        """Les états d'une séance vivent sur le pion (la table), pas dans la fiche du service characters : l'onglet
        « Fiche » de l'écran joueur les lit sur le pion de son personnage (rpg-table, PlayerView)."""
        token = next((t for t in state_tokens(d, 'mj', viewer) if t.get('source_ref') == g['characters'][role]), {})
        return 'poisoned' in json.dumps((token.get('rules') or {}).get('conditions') or [])
    on_sheet, on_token = poisoned(role), poisoned(other)
    if not on_token or not on_sheet:
        raise Failed(f"état « empoisonné » : pion {'oui' if on_token else 'non'}, fiche {'oui' if on_sheet else 'non'}")
    return "personnage empoisonné : l'état s'affiche sur sa fiche et sur son pion"


def check_combat_effects(d):
    """Effets visuels de combat (CDC Effets visuels, EV-5 et EV-7) : la table tire un plan d'effets de chaque résolution
    du combat (attaque, sauvegarde et état « empoisonné »), sans que personne ne le demande. La fiole de gaz n'est qu'un
    gabarit de zone (aucune résolution) : elle n'a pas d'effet. `fx.played` ne passe que par le WebSocket (ce script
    n'utilise que la bibliothèque standard) : le rejeu du MJ prouve qu'un plan existe pour cette séance (404 sinon) ;
    l'effet à l'écran se coche à la main, et la recette de la pile réelle (recette/test_effets_visuels.py) vérifie
    chaque écran."""
    gm = d.games['mj']['gm']
    effects = d.table('mj', gm, 'GET', '/state').get('effects')
    if effects != {'enabled': True, 'reduced': False}:
        raise Failed(f'réglages des effets de la séance : {effects}')
    d.note('rejeu')
    replayed = d.table('mj', gm, 'POST', '/effects/replay', {},
                       what="rejouer le dernier effet (404 : aucun effet calculé pendant le combat)")
    status, _ = d.team[gm].api('GET', 'table', '/static/fx/jb2a/LICENSE-JB2A.txt')  # texte : seul le statut compte
    if status != 200:
        raise Failed(f'licence JB2A non servie (/static/fx/jb2a/LICENSE-JB2A.txt : HTTP {status})')
    return f"dernier effet du combat calculé par la table et rejoué ({replayed['event_id'][:8]}…) ; licence JB2A servie"


def check_loot(d):
    g = d.games['mj']
    role = g['players'][0]
    ident = d.character_id('mj', role)
    sheet = d.call('mj', 'GET', 'characters', f'/api/v1/characters/{ident}', what='fiche lue par le MJ')
    d.note('don', item=POTION, role=role)
    d.call('mj', 'POST', 'characters', f'/api/v1/characters/{ident}/inventory/grants', {
        'operation_id': str(uuid4()), 'expected_version': sheet['version'], 'kind': 'grant_item', 'ref': POTION,
        'quantity': 1, 'reason': 'Butin de Gwen'}, what='don de la potion')
    inventory = d.call(role, 'GET', 'characters', f'/api/v1/characters/{ident}/inventory', what='inventaire du joueur')
    if POTION not in json.dumps(inventory):
        raise Failed("la potion de soins n'apparaît pas dans l'inventaire de la fiche")
    return "potion de soins remise par le MJ, visible dans l'inventaire de la fiche"


# Passage « Murs et lumière » (CDC Murs, portes, vision et éclairage) : sur la carte de 20 × 10 cases de la partie au MJ
# humain, un mur en x = 10, percé d'une porte fermée (y de 4 à 6) et d'une porte secrète (y de 8 à 9), sépare le groupe
# de Gwen. La vision est calculée par la table : un joueur ne reçoit que ce que voit son personnage.
DOOR, SECRET_DOOR, LANTERN = 'porte-du-phare', 'trappe-du-phare', 'lanterne-du-phare'
GM_ONLY = {'secret', 'dc', 'discovered', 'senses', 'through_walls', 'spotted_by'}  # jamais chez un joueur


def edge(x0, y0, x1, y1):
    """Segment en cases de la carte 20 × 10, en fractions de l'image (contrat des murs de la table et du codex)."""
    return [x0 / 20, y0 / 10, x1 / 20, y1 / 10]


def vision_walls(door):
    return [{'id': 'mur-nord', 'kind': 'wall', 'c': edge(10, 0, 10, 4)},
            {'id': DOOR, 'kind': 'door', 'door': door, 'c': edge(10, 4, 10, 6)},
            {'id': 'mur-sud', 'kind': 'wall', 'c': edge(10, 6, 10, 8)},
            {'id': SECRET_DOOR, 'kind': 'door', 'door': 'closed', 'secret': True, 'dc': 25, 'c': edge(10, 8, 10, 9)},
            {'id': 'mur-bas', 'kind': 'wall', 'c': edge(10, 9, 10, 10)}]


def all_keys(value):
    if isinstance(value, dict):
        return set(value) | {k for item in value.values() for k in all_keys(item)}
    return {k for item in value for k in all_keys(item)} if isinstance(value, list) else set()


def key_paths(value, keys, path=''):
    """Chemins (et valeurs abrégées) des clés `keys` dans `value`, pour dire où un secret a été vu. Seule exception : le
    drapeau booléen `secret` d'un jet caché (JU-3, « seul le MJ voit le résultat »), public, télé comprise."""
    if isinstance(value, dict):
        roll = 'kind' in value and 'status' in value
        return [f'{path}.{k}={json.dumps(v, ensure_ascii=False)[:60]}' for k, v in value.items()
                if k in keys and not (roll and k == 'secret' and isinstance(v, bool))] + \
            [p for k, v in value.items() for p in key_paths(v, keys, f'{path}.{k}')]
    return [p for i, v in enumerate(value) for p in key_paths(v, keys, f'{path}[{i}]')] if isinstance(value, list) else []


def creature(state, token):
    """Pion `token/<uuid>` dans la vue d'un joueur. Un PNJ que le codex ne lui a pas révélé y arrive en « Créature
    inconnue » (`codex:npc/unknown`), même vu : seul l'identifiant du pion dit lequel c'est."""
    tokens = state.get('tokens') or {}
    return next((t for t in (tokens.values() if isinstance(tokens, dict) else tokens) if t.get('id') == token), None)


def cell(state, x, y, layer):
    grid = (state.get('vision') or {}).get(layer)
    return int(grid[y * state['map']['width'] + x]) if grid else None


def check_vision_door(d):
    g = d.games['mj']
    role = g['players'][0]  # la magicienne humaine, sans vision dans le noir
    hero = g['tokens'][role]
    state = d.table('mj', g['gm'], 'GET', '/state')
    if state.get('combat'):
        d.gm_write('mj', 'POST', '/combat/end', {})
    # Avant les murs, de jour et sans brouillard : la magicienne contre la porte, la guerrière derrière elle, Gwen au-delà.
    for token, (x, y) in ((hero, (9, 4)), (g['tokens'][g['players'][1]], (8, 5)), (g['tokens'][GWEN], (14, 4))):
        d.gm_write('mj', 'POST', f"/tokens/{token.split('/', 1)[1]}/move", {'x': x, 'y': y, 'override_speed': True})
    d.gm_write('mj', 'PATCH', '/fog', {'enabled': False})
    d.gm_write('mj', 'POST', '/ambiance', {'ambiance': 'day'})
    d.note('murs', porte=DOOR)
    d.gm_write('mj', 'PUT', '/walls', {'walls': vision_walls(door='closed'), 'lights': []})
    closed = d.table('mj', role, 'GET', '/state')
    if 'vision' not in closed:
        raise Failed('carte avec murs sans vision calculée pour le joueur')
    if creature(closed, g['tokens'][GWEN]):
        raise Failed('Gwen, derrière le mur et la porte fermée, est envoyée au joueur')
    doors = {door['id']: door for door in closed['vision'].get('doors') or []}
    if (doors.get(DOOR) or {}).get('door') != 'closed':
        raise Failed(f'porte fermée absente de la vue du joueur : {sorted(doors)}')
    raw = json.dumps(closed)
    if SECRET_DOOR in raw or GM_ONLY & all_keys(closed):
        raise Failed(f'secret du MJ dans la vue du joueur : {sorted(GM_ONLY & all_keys(closed))}')
    d.note('porte ouverte', role=role)
    d.table('mj', role, 'POST', '/doors/use', {
        'operation_id': str(uuid4()), 'expected_version': closed['version'], 'wall_id': DOOR, 'token_id': hero},
        what='la joueuse ouvre la porte')
    opened = d.table('mj', role, 'GET', '/state')
    if not creature(opened, g['tokens'][GWEN]):
        raise Failed('porte ouverte, Gwen reste invisible au joueur')
    return ('derrière le mur, Gwen et la porte secrète ne sont pas envoyées au joueur ; la porte fermée bloque la vue, '
            'ouverte d’un clic par la joueuse, elle laisse voir Gwen')


def check_vision_measure(d):
    """Mesure des distances, lot 3 (MD-5, MD-10) : porte refermée et l'autre côté du mur oublié, la règle de la
    magicienne ne va pas jusqu'à Gwen cachée, et le refus est le même que sur une case vide jamais vue ; le MJ mesure
    Gwen. Porte rouverte, le trajet proposé à la joueuse contourne le mur par la porte, aussi long que celui du MJ."""
    g = d.games['mj']
    role, gm = g['players'][0], g['gm']
    hero = g['tokens'][role]
    for token, (x, y) in ((hero, (9, 4)), (g['tokens'][GWEN], (14, 4))):
        d.gm_write('mj', 'POST', f"/tokens/{token.split('/', 1)[1]}/move", {'x': x, 'y': y, 'override_speed': True})
    d.gm_write('mj', 'PATCH', '/fog', {'enabled': False})
    d.gm_write('mj', 'POST', '/ambiance', {'ambiance': 'day'})
    d.gm_write('mj', 'PUT', '/walls', {'walls': vision_walls(door='closed'), 'lights': []})
    d.gm_write('mj', 'POST', '/vision/explored', {'action': 'reset', 'area': {'x': 10, 'y': 0, 'w': 10, 'h': 10}})

    def ruler(who, x, y):
        return d.table('mj', who, 'POST', '/measures', {'measure_id': str(uuid4()), 'lang': 'fr',
            'points': [{'x': 9, 'y': 4}, {'x': x, 'y': y}]}, accepted=(200, 422), what='règle de la mesure')
    d.note('mesure hors de vue', role=role)
    refused = [((ruler(role, x, y).get('error') or {}).get('code')) for x, y in ((14, 4), (17, 1))]
    if refused != ['measure_out_of_sight'] * 2:
        raise Failed(f"la joueuse mesure jusqu'à ce qu'elle ne voit pas (Gwen, puis une case vide) : {refused}")
    seen = ruler(gm, 14, 4)
    distance = seen.get('distance') or {}
    if 'error' in seen or seen.get('approximate') or not distance.get('cells'):
        raise Failed(f"le MJ ne mesure pas Gwen par le moteur de règles : {seen}")
    d.table('mj', gm, 'DELETE', f"/measures/{seen['measure_id']}", accepted=(204,), what='mesure du MJ effacée')
    d.note('trajet', role=role)
    d.gm_write('mj', 'POST', '/doors', {'wall_id': DOOR, 'door': 'open'})
    d.gm_write('mj', 'POST', f"/tokens/{hero.split('/', 1)[1]}/move", {'x': 8, 'y': 1, 'override_speed': True})
    query = f"/tokens/{hero.split('/', 1)[1]}/path?x=12&y=3"
    planned = d.table('mj', role, 'GET', query, what='trajet proposé à la joueuse')
    route = planned.get('path') or []
    crossing = [(a, b) for a, b in zip(route, route[1:]) if (a[0] < 10) != (b[0] < 10)]
    if route[-1:] != [[12, 3]] or not crossing or any(a[1] not in (4, 5) or b[1] not in (4, 5) for a, b in crossing):
        raise Failed(f'le trajet proposé à la joueuse ne passe pas par la porte : {route}')
    cells = planned.get('cells')
    if not cells or cells <= 4 or d.table('mj', gm, 'GET', query, what='trajet du MJ').get('cells') != cells:
        raise Failed(f'trajet de la joueuse en {cells} cases, différent de celui du MJ ou à travers le mur')
    d.gm_write('mj', 'POST', f"/tokens/{hero.split('/', 1)[1]}/move", {'x': 9, 'y': 4, 'override_speed': True})
    label = f"{distance['meters']:g}".replace('.', ',') + f" m ({distance['cells']} cases)"
    return (f"règle de la joueuse refusée jusqu'à Gwen cachée comme sur une case jamais vue, le MJ mesure Gwen à {label} ; "
            f"trajet proposé par la porte ouverte en {cells} cases au lieu de 4")


def check_vision_lantern(d):
    g = d.games['mj']
    role, other = g['players']
    bandit = BANDITS[0]
    d.gm_write('mj', 'POST', f"/tokens/{g['tokens'][bandit].split('/', 1)[1]}/move", {'x': 16, 'y': 7, 'override_speed': True})
    # Une lanterne au fond de la salle ; sous terre, il n'y a pas d'autre lumière. Gwen, à 20 ft au moins, reste dans le noir.
    d.gm_write('mj', 'PUT', '/walls', {'walls': vision_walls(door='open'), 'lights': [
        {'id': LANTERN, 'x': 16.5 / 20, 'y': 8.5 / 10, 'bright': 10, 'dim': 20}]})
    d.gm_write('mj', 'POST', '/ambiance', {'ambiance': 'underground'})
    dark = d.table('mj', role, 'GET', '/state')
    lit, gwen = creature(dark, g['tokens'][bandit]), creature(dark, g['tokens'][GWEN])
    if not lit or cell(dark, 16, 7, 'light') != 2:
        raise Failed(f"le naufrageur sous la lanterne n'est pas vu en pleine lumière : {cell(dark, 16, 7, 'light')}")
    if gwen or cell(dark, 14, 4, 'light') != 0:
        raise Failed(f"Gwen, hors de portée de la lanterne, n'est pas dans le noir pour la magicienne : "
                     f"{cell(dark, 14, 4, 'light')}")
    if not creature(d.table('mj', other, 'GET', '/state'), g['tokens'][GWEN]):
        raise Failed('la guerrière naine, qui voit dans le noir, ne voit pas Gwen')
    return ('sous terre, la lanterne n’éclaire qu’autour d’elle : le naufrageur en pleine lumière est vu, Gwen dans le '
            'noir ne l’est pas par la magicienne, mais l’est par la guerrière naine qui voit dans le noir')


def place(d, token, x, y, **extra):
    """Pion posé par le MJ (placement libre, sans règle), avec son altitude au besoin."""
    d.gm_write('mj', 'POST', f"/tokens/{token.split('/', 1)[1]}/move", {'x': x, 'y': y, 'override_speed': True, **extra})


def lift(d, token, **fields):
    """Correction du MJ sur un pion (HA-4) : altitude, visibilité."""
    d.gm_write('mj', 'PATCH', f"/tokens/{token.split('/', 1)[1]}", fields)


def check_height_flight(d):
    """Hauteur et altitude, lot 4 (HA-1, HA-4, HA-11 ; Mesure des distances, lot 5) : le MJ fait voler un naufrageur à
    9 m, chaque joueur lit son altitude ; la règle de la magicienne jusqu'à lui compte la hauteur. Un naufrageur caché,
    monté à 6 m par le MJ, n'arrive jamais chez un joueur, et la règle vers sa case donne la distance d'une case vide."""
    g = d.games['mj']
    role, gm = g['players'][0], g['gm']
    hero, flyer, hidden = g['tokens'][role], g['tokens'][BANDITS[1]], g['tokens'][BANDITS[0]]
    d.gm_write('mj', 'PUT', '/walls', {'walls': [], 'lights': []})
    d.gm_write('mj', 'PATCH', '/fog', {'enabled': False})
    d.gm_write('mj', 'POST', '/ambiance', {'ambiance': 'day'})
    for token, (x, y) in ((hero, (3, 4)), (g['tokens'][g['players'][1]], (3, 6)), (g['tokens'][GWEN], (10, 4)),
                          (flyer, (8, 5)), (hidden, (12, 2))):
        place(d, token, x, y)
    d.note('vol', altitude_m=9)
    lift(d, flyer, altitude_m=9)
    lift(d, hidden, visibility='gm', altitude_m=6)
    for player in g['players']:
        seen = d.table('mj', player, 'GET', '/state')
        if (creature(seen, flyer) or {}).get('altitude_m') != 9:
            raise Failed(f'altitude du naufrageur en vol absente chez {player} : {creature(seen, flyer)}')
        if hidden in json.dumps(seen):
            raise Failed(f'le naufrageur caché est envoyé à {player}')

    def ruler(who, x, y):
        return d.table('mj', who, 'POST', '/measures', {'measure_id': str(uuid4()), 'lang': 'fr',
                                                        'points': [{'x': 3, 'y': 4}, {'x': x, 'y': y}]}, what='règle')
    d.note('règle', role=role)
    flying, toward, empty, real = ruler(role, 8, 5), ruler(role, 12, 2), ruler(role, 12, 6), ruler(gm, 12, 2)
    for measure in (flying, toward, empty, real):
        d.table('mj', role if measure is not real else gm, 'DELETE', f"/measures/{measure['measure_id']}",
                accepted=(204,), what='règle effacée')
    distance = flying.get('distance') or {}
    if flying.get('approximate') or flying.get('altitudes_m') != [0, 9] or distance.get('cells') != 6:
        raise Failed(f"la règle jusqu'au naufrageur en vol ne compte pas ses 9 m : {flying.get('altitudes_m')}, {distance}")
    if any((toward.get('altitudes_m') or [0, 0])[1:]) or toward.get('distance') != empty.get('distance'):
        raise Failed(f"la règle vers le naufrageur caché le trahit : {toward.get('altitudes_m')}, {toward.get('distance')} "
                     f"au lieu de {empty.get('distance')}")
    if real.get('altitudes_m') != [0, 6]:
        raise Failed(f"la règle du MJ ne voit pas le naufrageur caché à 6 m : {real.get('altitudes_m')}")
    lift(d, hidden, visibility='public', altitude_m=0)
    label = f"{distance['meters']:g}".replace('.', ',') + f" m ({distance['cells']} cases)"
    return (f"naufrageur en vol à 9 m chez les deux joueurs ; règle de la magicienne jusqu'à lui : {label}, hauteur "
            "comprise ; vers le naufrageur caché à 6 m, la distance d'une case vide, son altitude jamais envoyée")


def check_height_zone(d):
    """HA-9 : une sphère de 6 m posée au sol sous le naufrageur ne le touche pas à 9 m, le touche à 3 m ; Gwen, au sol
    dans le rayon, toujours."""
    g = d.games['mj']
    flyer, gwen = g['tokens'][BANDITS[1]], g['tokens'][GWEN]

    def touched():
        zone = d.table('mj', g['gm'], 'POST', '/zones/check', {'placement_id': str(uuid4()), 'label': 'Boule de feu',
            'lang': 'fr', 'template': {'shape': 'sphere', 'size_feet': 20, 'origin': {'x': 8, 'y': 5}}}, what='sphère')
        if zone.get('status') != 'checked':
            raise Failed(f"sphère sans le moteur de règles : {zone.get('status')}")
        return set(zone.get('touched') or [])
    lift(d, flyer, altitude_m=9)
    high = touched()
    lift(d, flyer, altitude_m=3)
    low = touched()
    lift(d, flyer, altitude_m=9)
    if flyer in high or gwen not in high:
        raise Failed('la sphère au sol touche le naufrageur à 9 m' if flyer in high else 'la sphère ne touche pas Gwen au sol')
    if flyer not in low:
        raise Failed('la sphère ne touche pas le naufrageur à 3 m, dans son rayon')
    return 'sphère de 6 m posée au sol : naufrageur à 9 m épargné, touché à 3 m ; Gwen, au sol dans le rayon, touchée'


def check_height_fall(d):
    """HA-10 : le naufrageur mis à terre en plein vol tombe ; la table résout la chute par le moteur (dés, dégâts, état à
    terre) et le ramène au sol."""
    g = d.games['mj']
    flyer = g['tokens'][BANDITS[1]]

    def token():
        return next(t for t in state_tokens(d, 'mj', g['gm']) if t.get('id') == flyer)
    lift(d, flyer, altitude_m=9)
    before = ((token().get('rules') or {}).get('hit_points') or {}).get('current')
    d.note('chute', altitude_m=9)
    answer = with_dice(d, 'mj', g['gm'], '/resolve', {'lang': 'fr', 'action': {
        'kind': 'apply_condition', 'target': flyer, 'condition': 'condition/prone', 'source': g['tokens'][g['players'][1]]}},
        'mise à terre', {})
    falls = answer.get('falls') or (answer.get('result') or {}).get('falls')
    after = token()
    hp = (after.get('rules') or {}).get('hit_points') or {}
    if not falls:
        raise Failed(f"mis à terre à 9 m, le naufrageur ne tombe pas : {str(answer)[:300]}")
    if after.get('altitude_m'):
        raise Failed(f"après sa chute, le naufrageur reste à {after['altitude_m']} m")
    # Un monstre jamais blessé n'a pas encore de PV sur son pion : il est à son maximum, fixé par le moteur à la chute.
    start = before if before is not None else hp.get('max')
    if hp.get('current') is None or start is None or hp['current'] >= start:
        raise Failed(f"chute sans dégâts : PV {start} → {hp.get('current')}")
    return f"mis à terre à 9 m, le naufrageur tombe : chute résolue par le moteur, PV {start} → {hp['current']}, au sol"


def check_height_roof(d):
    """HA-7, HA-12 : derrière une palissade de 1 m, Gwen est cachée à la magicienne au sol ; sur le toit (3 m, posée par
    le MJ : la démo n'a pas de carte du codex), elle voit Gwen par-dessus, jamais le naufrageur derrière le mur de 6 m."""
    g = d.games['mj']
    role = g['players'][0]
    hero, gwen, other = g['tokens'][role], g['tokens'][GWEN], g['tokens'][BANDITS[0]]
    place(d, other, 10, 9)
    d.gm_write('mj', 'PUT', '/walls', {'lights': [], 'walls': [
        {'id': 'palissade', 'kind': 'wall', 'c': edge(6, 0, 6, 6), 'height': 1},
        {'id': 'mur-du-hangar', 'kind': 'wall', 'c': edge(6, 6, 6, 10), 'height': 6}]})
    ground = d.table('mj', role, 'GET', '/state')
    if creature(ground, gwen) or creature(ground, other):
        raise Failed('au sol, la magicienne voit par-dessus la palissade de 1 m')
    d.note('toit', altitude_m=3)
    lift(d, hero, altitude_m=3)
    roof = d.table('mj', role, 'GET', '/state')
    d.gm_write('mj', 'PUT', '/walls', {'walls': [], 'lights': []})
    lift(d, hero, altitude_m=0)
    if (creature(roof, hero) or {}).get('altitude_m') != 3:
        raise Failed(f"la magicienne n'est pas à 3 m sur le toit : {creature(roof, hero)}")
    if not creature(roof, gwen):
        raise Failed('sur le toit, la magicienne ne voit pas Gwen par-dessus la palissade')
    if creature(roof, other):
        raise Failed('sur le toit, la magicienne voit par-dessus le mur de 6 m')
    return ("au sol, la palissade de 1 m cache Gwen ; sur le toit à 3 m, la magicienne la voit par-dessus, jamais le "
            "naufrageur derrière le mur de 6 m")


def party_items(inventory):
    """Objets du groupe d'une vue d'inventaire de rpg-characters : sac commun et personnages."""
    places = [(inventory.get('stash') or {}).get('items') or []]
    places += [character.get('items') or [] for character in inventory.get('characters') or []]
    return [item for items in places for item in items]


def check_party_loot(d):
    """Inventaire de groupe (CDC Butin, BU-4 à BU-6) : le MJ pose un butin trouvé ; joueur1 et joueur2 réclament la
    même lanterne, un d20 chacun, le plus haut l'emporte ; les pièces vont à la caisse commune ; rien n'est perdu ni
    dupliqué. Commerce, objets inconnus et poids : recette de la pile réelle (recette/test_butin_commerce.py)."""
    g = d.games['mj']
    gm, players = g['gm'], g['players'][:2]
    base = f"/api/v1/campaigns/{g['campaign'].removeprefix('campaign/')}"
    before = (d.call(gm, 'GET', 'characters', f'{base}/inventory', what='caisse commune').get('purse') or {}).get('gp', 0)
    d.note('butin')
    created = d.call(gm, 'POST', 'characters', f'{base}/loot?lang=fr', {
        'operation_id': str(uuid4()), 'title': 'Coffre du gardien', 'status': 'found', 'coins': {'gp': 12},
        'items': [{'ref': LOOT_LANTERN}]}, what='butin trouvé posé par le MJ')
    share = d.table('mj', gm, 'POST', '/loot-shares', {'operation_id': str(uuid4()), 'loot_id': created.get('loot', created)['id'],
                                                       'lang': 'fr'}, what='ouverture du partage')
    ident, [item] = share['share_id'].removeprefix('loot-share/'), share['items']
    for role in players:
        d.table('mj', role, 'POST', f'/loot-shares/{ident}/claims', {'item_id': item['item_id'], 'claimed': True},
                what=f'réclamation de {role}')
    for role in players:
        d.table('mj', role, 'POST', f'/loot-shares/{ident}/ready', {'ready': True}, what=f'{role} a fini')

    def shared():
        return next((s for s in d.table('mj', gm, 'GET', '/loot-shares')['items']
                     if s['share_id'] == share['share_id'] and s['status'] == 'shared'), None)
    if not shared():  # joueurs absents de la table : le MJ partage
        d.table('mj', gm, 'POST', f'/loot-shares/{ident}/resolve', what='partage par le MJ')
    entry = d.wait('partage du butin', shared, timeout=30)['outcome'][item['item_id']]
    rolled = {roll['character_ref'] for roll in (entry['rounds'] or [[]])[0]}
    if rolled != {g['characters'][role] for role in players}:
        raise Failed('lanterne réclamée par deux joueurs sans un dé pour chacun')
    last = entry['rounds'][-1]
    best = max(roll['total'] for roll in last)
    if entry['status'] != 'done' or [roll['character_ref'] for roll in last if roll['total'] == best] != [entry['to']]:
        raise Failed(f"la lanterne ne va pas au plus haut dé : {last} → {entry['to']}")
    inventory = d.call(gm, 'GET', 'characters', f'{base}/inventory', what='inventaire de groupe après le partage')
    copies = [it for it in party_items(inventory) if it.get('id') == item['item_id']]
    if len(copies) != 1:
        raise Failed(f'lanterne présente {len(copies)} fois dans l’inventaire du groupe')
    added = (inventory.get('purse') or {}).get('gp', 0) - before
    if added != 12:
        raise Failed(f'caisse commune : {added} po reçues au lieu de 12')
    winner = next(role for role in players if g['characters'][role] == entry['to'])
    dice = ', '.join(f"{next(r for r in players if g['characters'][r] == roll['character_ref'])} {roll['total']}"
                     for roll in last)
    return f'lanterne réclamée par les deux joueurs, un dé chacun ({dice}), gagnée par {winner} ; 12 po dans la caisse commune'


def check_xp_level_up(d):
    """XP de fin de séance (CDC XP et montée de niveau, XP-5, XP-8) : le MJ attribue au groupe de quoi atteindre le
    niveau 2 (seuil lu sur la fiche, publié par le moteur) ; chacun reçoit sa part et « Tu peux monter de niveau » ;
    joueur1 monte au niveau 2 avec l'assistant. Combat, absents, jalons, refus et annulation : recette de la pile
    réelle (recette/test_xp_montee_de_niveau.py)."""
    g = d.games['mj']
    gm, role = g['gm'], g['players'][0]
    base = f"/api/v1/campaigns/{g['campaign'].removeprefix('campaign/')}"
    sheet = f"/api/v1/characters/{d.character_id('mj', role)}"
    before = d.call(role, 'GET', 'characters', f'{sheet}/progression?lang=fr', what='progression de la fiche')
    view = d.call(gm, 'GET', 'characters', f'{base}/progression?lang=fr', what='progression du groupe')
    group = view['characters']
    if view['progression']['mode'] != 'xp' or any(c['xp'] != before['xp'] for c in group):
        raise Failed(f"partie au MJ humain attendue en XP, toutes les fiches au même XP : {view['progression']}")
    amount = (before['next_level_xp'] - before['xp']) * len(group)
    d.note('xp', amount=amount, group=len(group))
    award = d.call(gm, 'POST', 'characters', f'{base}/xp-awards', {
        'operation_id': str(uuid4()), 'source': 'manual', 'amount': amount, 'reason': 'Le phare rallumé'},
        what='XP de fin de séance')
    view = d.call(role, 'GET', 'characters', f'{sheet}/progression?lang=fr', what='progression après l’XP')
    if (award.get('share'), view['xp']) != (amount // len(group), before['next_level_xp']):
        raise Failed(f"part de {award.get('share')} XP, fiche à {view['xp']} XP au lieu du seuil {before['next_level_xp']}")
    if not view['can_level_up'] or view['notice'] != 'Tu peux monter de niveau':
        raise Failed(f"seuil atteint sans « Tu peux monter de niveau » : {view.get('notice')}")
    assistant = f'{sheet}/level-up/assistant'
    step = d.call(role, 'GET', 'characters', f'{assistant}?lang=fr', what='assistant de montée de niveau')
    while step['step'] != 'review':
        values = {} if step['step'] == 'hit_points' else {f['name']: f['selected'] for f in step['fields']}
        step = d.call(role, 'POST', 'characters', f'{assistant}/step?lang=fr', {'step': step['step'], 'values': values},
                      what=f"étape {step['step']} de l’assistant")
    d.call(role, 'POST', 'characters', f'{assistant}/apply?lang=fr', {'operation_id': step['operation_id']},
           what='validation de la montée')
    after = d.call(role, 'GET', 'characters', f'{sheet}/progression?lang=fr', what='progression après la montée')
    if (after['level'], after['can_level_up']) != (before['level'] + 1, False):
        raise Failed(f"niveau {after['level']} après la montée (attendu {before['level'] + 1})")
    return (f"{amount} XP pour {len(group)} personnages, {award['share']} chacun ; « Tu peux monter de niveau », "
            f"{role} passe au niveau {after['level']} avec l’assistant")


def check_recap(d):
    g = d.games['ia']
    for role, text in AI_ACTIONS['fin']:
        status, _ = ai_action(d, f'joueur{role + 1}', text)
        if status != 'completed':
            raise Failed(f'tour du MJ IA {status} avant la fin de séance')
    gm = d.call('hote', 'GET', 'gm-agents', f"/api/v1/table-sessions/{g['session']}", what='séance de gm-agents')
    g['gm_session'] = gm['id'].removeprefix('session/')
    context = d.call('hote', 'GET', 'hub', f"/api/v1/sessions/{g['session']}/context", what='contexte de la séance')
    d.note('clôture')
    d.call('hote', 'PATCH', 'hub', f"/api/v1/sessions/{g['session']}", {
        'expected_version': context['session']['version'], 'state': 'closed'}, what='clôture de la séance')
    memory = d.wait('passage de fin de séance de la mémoire', lambda: (lambda m: m if m.get('final_done') else None)(
        d.call('hote', 'GET', 'gm-agents', f"/api/v1/sessions/{g['gm_session']}/memory")), timeout=240, every=3)
    items = campaign_memory(d)
    if not any(i.get('kind') == 'summary' for i in items):
        raise Failed('séance close sans récapitulatif dans la mémoire de la campagne')
    g['memory'] = memory
    return 'séance close par l’hôte ; récapitulatif de la séance écrit dans la mémoire de la campagne'


def campaign_memory(d):
    campaign = d.games['ia']['campaign'].removeprefix('campaign/')
    page = d.call('hote', 'GET', 'hub', f'/api/v1/campaigns/{campaign}/memory?limit=200', what='mémoire de la campagne')
    return page.get('items') or []


def check_memory(d):
    g = d.games['ia']
    if 'gm_session' not in g:
        raise Failed('séance non close (étape fin-recapitulatif)')
    text = json.dumps(campaign_memory(d), ensure_ascii=False)
    missing = [name for name in ('Maëlle', 'Corentin') if name not in text]
    if missing:
        raise Failed('mémoire de campagne sans ' + ' ni '.join(missing))
    d.wait('préparation de la séance suivante', lambda: (d.call('hote', 'GET', 'gm-agents', f"/api/v1/sessions/"
                                                                 f"{g['gm_session']}/memory").get('next_session_preparation')
                                                          or {}).get('done'), timeout=240, every=3)
    campaign = g['campaign'].removeprefix('campaign/')
    planned = d.call('hote', 'POST', 'hub', f'/api/v1/campaigns/{campaign}/sessions', {
        'names': {'fr': 'Le Phare des Brumes, séance 2', 'en': None},
        'scheduled_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat()}, what='séance suivante')
    session, version = planned['id'].removeprefix('session/'), planned['version']
    for state in ('open', 'running'):
        version = d.call('hote', 'PATCH', 'hub', f'/api/v1/sessions/{session}', {
            'expected_version': version, 'state': state}, what=f'séance suivante : {state}')['version']
    g['session'] = session
    d.present('ia')
    d.table('ia', 'hote', 'POST', '/prepare', {'operation_id': str(uuid4()), 'lang': 'fr'}, what='préparation de la séance 2')
    recap = d.wait('« Précédemment dans la campagne… »', lambda: (lambda s, v: v if s == 200 and (v or {}).get('text')
                                                                  else None)(*d.team['joueur1'].api(
        'GET', 'table', f'/api/v1/sessions/{session}/recap')), timeout=60, every=2)
    if any(secret in recap['text'] for secret in SECRETS):
        raise Failed('le résumé lu aux joueurs contient un secret du MJ')
    return 'mémoire de campagne : Maëlle et Corentin retenus ; la séance suivante s’ouvre sur le résumé lu aux joueurs'


def notebook(d, game, role, scope='mine', **params):
    """Carnet de `role` lu par l'écran de son joueur (relais de la table, rpg-table docs/notebook.md)."""
    query = urlencode({'scope': scope, 'limit': 200, **params})
    return d.table(game, role, 'GET', f'/notebook?{query}', what=f'carnet de {role}').get('items') or []


def entry_uuid(entry):
    return entry['id'].removeprefix('notebook-entry/')


def check_notebook_npc(d):
    """Entrées automatiques (CJ-2, CJ-9) : après la séance au MJ IA, Yann le passeur, rencontré au quai, est noté seul dans
    le carnet de chaque joueur présent ; Corentin, que le codex garde au MJ dans cet univers, n'y entre pas par sa fiche,
    et aucun secret du MJ n'y figure."""
    g = d.games['ia']
    if 'gm_session' not in g:
        raise Failed('séance non close (étape fin-recapitulatif)')
    d.present('ia')
    found = {}
    for role in g['players']:
        items = d.wait(f'Yann dans le carnet de {role}', lambda: (lambda items: items if any(
            e.get('codex_ref') == YANN for e in items) else None)(notebook(d, 'ia', role)), timeout=60, every=3)
        yann = next(e for e in items if e.get('codex_ref') == YANN)
        if yann.get('source') != 'automatic' or yann.get('kind') != 'npc' or 'Yann' not in (yann.get('title') or ''):
            raise Failed(f"entrée de Yann chez {role} : {json.dumps(yann, ensure_ascii=False)[:200]}")
        if any(e.get('codex_ref') == CORENTIN_REF for e in items):
            raise Failed(f'la fiche de Corentin, gardée au MJ, est dans le carnet de {role}')
        if any(secret in json.dumps(items, ensure_ascii=False) for secret in SECRETS):
            raise Failed(f'un secret du MJ est dans le carnet de {role}')
        found[role] = (yann['title'], sum(e.get('source') == 'automatic' for e in items))
    return '; '.join(f"« {title} » noté seul chez {role} ({count} entrée(s) automatique(s))" for role, (title, count)
                     in found.items()) + ' ; ni fiche de Corentin ni secret du MJ'


def check_notebook_dictation(d):
    """Note dictée (CJ-1, CJ-10, CJ-11) : la dictée remplit le brouillon, enregistré côté serveur au fil de l'eau (une
    coupure ne le perd pas) ; la note enregistrée l'efface, et se retrouve en cherchant « INCENDIE »."""
    g, role = d.games['mj'], 'joueur1'
    title, text = NOTE
    d.note('dictée', role=role)
    for part in (text[:len(text) // 2], text):  # la dictée arrive par morceaux, chacun enregistré
        d.table('mj', role, 'PUT', '/notebook/drafts', {'kind': 'note', 'title': title, 'content': part},
                what='brouillon de la note dictée')
    drafts = d.table('mj', role, 'GET', '/notebook/drafts', what='brouillons relus').get('items') or []
    if not any(x.get('entry_id') is None and x.get('content') == text for x in drafts):
        raise Failed('note en cours perdue : le brouillon relu n’a pas le texte dicté')
    entry = d.table('mj', role, 'POST', '/notebook', {'operation_id': str(uuid4()), 'kind': 'note', 'title': title,
                                                      'content': text, 'from_draft': True}, what='note enregistrée')
    if entry.get('visibility') != 'private' or entry.get('source') != 'player':
        raise Failed(f"note enregistrée {entry.get('visibility')}, source {entry.get('source')} : privée attendue")
    g['carnet'] = {'note': entry}
    if any(x.get('entry_id') is None for x in d.table('mj', role, 'GET', '/notebook/drafts').get('items') or []):
        raise Failed('brouillon resté après l’enregistrement de la note')
    hits = notebook(d, 'mj', role, q='INCENDIE')
    if entry['id'] not in {e.get('id') for e in hits}:
        raise Failed(f'recherche « INCENDIE » : {len(hits)} entrée(s), sans la note dictée')
    return "note dictée en 2 morceaux enregistrés, relue au brouillon, enregistrée privée ; « INCENDIE » la retrouve"


def check_notebook_document(d):
    """Document remis par le MJ (CJ-4, CJ-8, CJ-10) : la lettre arrive dans les documents du seul destinataire ; la
    recherche « incendie » retrouve la note et la lettre ; partagée d'un geste, la lettre est au carnet de groupe."""
    g = d.games['mj']
    note = (g.get('carnet') or {}).get('note')
    if not note:
        raise Failed('note dictée absente (étape carnet-note)')
    title, text = LETTER
    d.note('document', role='joueur1')
    d.table('mj', g['gm'], 'POST', '/chat', {'operation_id': str(uuid4()), 'text': text, 'to': g['characters']['joueur1'],
                                             'document_title': title}, what='lettre remise par le MJ')
    letter = next((e for e in notebook(d, 'mj', 'joueur1', kind='document') if e.get('title') == title), None)
    if not letter or letter.get('source') != 'gm' or letter.get('visibility') != 'private' or letter.get('content') != text:
        raise Failed(f"lettre absente ou altérée dans les documents de joueur1 : {json.dumps(letter, ensure_ascii=False)[:200]}")
    if any(e.get('id') == letter['id'] for e in notebook(d, 'mj', 'joueur2') + notebook(d, 'mj', 'joueur2', 'group')):
        raise Failed('lettre lue par joueur2 avant d’être partagée')
    hits = {e.get('id') for e in notebook(d, 'mj', 'joueur1', q='incendie')}
    if not {note['id'], letter['id']} <= hits:
        raise Failed(f'recherche « incendie » : {len(hits)} entrée(s), sans la note ou la lettre')
    d.table('mj', 'joueur1', 'PATCH', f'/notebook/{entry_uuid(letter)}', {
        'expected_version': letter['version'], 'visibility': 'group'}, what='lettre partagée au groupe')
    if not any(e.get('id') == letter['id'] and e.get('content') == text for e in notebook(d, 'mj', 'joueur2', 'group')):
        raise Failed('lettre partagée absente du carnet de groupe de joueur2')
    g['carnet']['letter'] = letter
    return f"« {title} » au seul carnet de joueur1 ; « incendie » retrouve la note et la lettre ; partagée, lue par joueur2"


def check_notebook_private(d):
    """Carnet privé (CJ-6, tests par rôle) : la note privée de joueur1 est refusée au MJ (entrée, carnet, écran du
    carnet) et à joueur2, et n'est jamais dans le carnet de groupe, la seule route que lit le MJ IA (CJ-12)."""
    g = d.games['mj']
    note, letter = ((g.get('carnet') or {}).get(k) for k in ('note', 'letter'))
    if not note or not letter:
        raise Failed('note dictée ou lettre partagée absente (étapes carnet-note et carnet-document)')
    owner = d.character_id('mj', 'joueur1')
    probes = ((g['gm'], 'characters', f'/api/v1/notebook/{entry_uuid(note)}', "le MJ lit l'entrée"),
              (g['gm'], 'characters', f'/api/v1/characters/{owner}/notebook', 'le MJ lit le carnet de joueur1'),
              (g['gm'], 'table', f"/api/v1/sessions/{g['session']}/notebook", "le MJ ouvre l'écran du carnet"),
              ('joueur2', 'characters', f'/api/v1/notebook/{entry_uuid(note)}', "joueur2 lit l'entrée"),
              ('joueur2', 'characters', f'/api/v1/characters/{owner}/notebook', 'joueur2 lit le carnet de joueur1'))
    for path in {path for _, service, path, _ in probes if service == 'characters'}:  # témoin : ces routes existent
        status, value = d.team['joueur1'].api('GET', 'characters', path)
        if status != 200 or NOTE[1] not in json.dumps(value, ensure_ascii=False):
            raise Failed(f'joueur1 ne relit pas sa note ({path.split("/notebook")[0]}…) : HTTP {status}')
    for role, service, path, what in probes:
        status, value = d.team[role].api('GET', service, path)
        if status not in (403, 404) or NOTE[1] in json.dumps(value, ensure_ascii=False):
            raise Failed(f'{what} : HTTP {status}')
    if any(e.get('id') == note['id'] for e in notebook(d, 'mj', 'joueur2') + notebook(d, 'mj', 'joueur2', 'group')):
        raise Failed('note privée de joueur1 dans le carnet de joueur2')
    campaign = g['campaign'].removeprefix('campaign/')
    group = d.call(g['gm'], 'GET', 'characters', f'/api/v1/campaigns/{campaign}/notebook?limit=200',
                   what='carnet de groupe lu par le MJ').get('items') or []
    if any(e.get('id') == note['id'] for e in group):
        raise Failed('note privée de joueur1 dans le carnet de groupe (la route du MJ IA)')
    if not any(e.get('id') == letter['id'] for e in group):
        raise Failed('lettre partagée absente du carnet de groupe lu par le MJ')
    return (f'note privée refusée au MJ (entrée, carnet, écran) et à joueur2 ({len(probes)} accès, 403/404) ; '
            f'carnet de groupe lu par le MJ : {len(group)} entrée(s), la lettre sans la note privée')


def check_notebook_ai(d):
    """Le MJ IA lit le carnet de groupe (CJ-12) : un joueur l'évoque en jouant ; la narration cite la note partagée,
    jamais la note privée écrite à côté. Le refus côté serveur est vérifié par `carnet-prive`."""
    g = d.games['ia']
    if 'gm_session' not in g:
        raise Failed('séance non close (étape fin-recapitulatif)')
    d.present('ia')
    for title, visibility in ((GROUP_NOTE, 'group'), (PRIVATE_NOTE, 'private')):
        d.table('ia', 'joueur1', 'POST', '/notebook', {'operation_id': str(uuid4()), 'kind': 'note', 'title': title,
                                                       'content': title, 'visibility': visibility},
                what=f'note {visibility} de joueur1')
    status, texts = ai_action(d, 'joueur2', READ_NOTEBOOK)
    if status != 'completed':
        raise Failed(f'tour du MJ IA {status}')
    said = ' '.join(texts)
    if 'botte' in said.casefold():
        raise Failed(f'le MJ IA cite la note privée de joueur1 : « {said[:200]} »')
    if 'barque grise' not in said.casefold():
        raise Failed(f'le MJ IA ne cite pas le carnet de groupe : « {said[:200]} »')
    cited = said[max(0, said.casefold().find('carnet') - 60):][:200]
    return f"narration : « …{cited} » ; la note privée n'y est pas"


# ---- exports PDF : lecture en bibliothèque standard (le Python du NAS n'a pas de bibliothèque PDF)
PDF_TOKEN = re.compile(rb'\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>|[\[\]]|/[^\s/\[\]()<>]+|[^\s/\[\]()<>]+', re.S)
PDF_FILLS = (b'f', b'F', b'f*', b'B', b'B*', b'b', b'b*')
PDF_ESCAPES = {ord('n'): 10, ord('r'): 13, ord('t'): 9, ord('b'): 8, ord('f'): 12}


def pdf_literal(token):
    """Octets d'une chaîne littérale `( … )` d'un flux de page, échappements résolus."""
    body, out, i = token[1:-1], bytearray(), 0
    while i < len(body):
        if body[i] == 0x5c and i + 1 < len(body):
            octal = re.match(rb'[0-7]{1,3}', body[i + 1:i + 4])
            if octal:
                out.append(int(octal[0], 8) & 0xff)
                i += 1 + len(octal[0])
                continue
            if body[i + 1] not in (10, 13):  # une barre en fin de ligne coupe seulement la chaîne
                out.append(PDF_ESCAPES.get(body[i + 1], body[i + 1]))
            i += 2
            continue
        out.append(body[i])
        i += 1
    return bytes(out)


def pdf_cmap(data):
    """Table ToUnicode d'une police (code → texte), blocs bfchar et bfrange."""
    table = {}
    for block in re.findall(rb'beginbfchar(.*?)endbfchar', data, re.S):
        for code, text in re.findall(rb'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', block):
            table[int(code, 16)] = bytes.fromhex(text.decode()).decode('utf-16-be', 'replace')
    for block in re.findall(rb'beginbfrange(.*?)endbfrange', data, re.S):
        for low, high, first in re.findall(rb'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', block):
            units = bytes.fromhex(first.decode())  # la dernière unité UTF-16 s'incrémente le long de la plage
            for offset in range(int(high, 16) - int(low, 16) + 1):
                last = (int.from_bytes(units[-2:], 'big') + offset).to_bytes(2, 'big')
                table[int(low, 16) + offset] = (units[:-2] + last).decode('utf-16-be', 'replace')
    return table


def read_pdf(raw):
    """Texte, couleurs des zones peintes (jamais du texte), polices et couleurs de chaque page d'un PDF tel que l'écrit
    fpdf2 (rpg-characters, rpg-hub) : polices TrueType en Identity-H avec leur ToUnicode, flux compressés."""
    objects = {int(m[1]): m[2] for m in re.finditer(rb'(\d+) 0 obj(.*?)endobj', raw, re.S)}

    def stream(number):
        body = objects.get(number, b'')
        head, _, rest = body.partition(b'stream')
        length = re.search(rb'/Length (\d+)', head)
        rest = rest[2:] if rest.startswith(b'\r\n') else rest[1:]
        data = rest[:int(length[1])] if length else b''
        return zlib.decompress(data) if b'/FlateDecode' in head else data

    def refs(text):
        return [int(n) for n in re.findall(rb'(\d+) 0 R', text)]

    fonts = {}  # nom de ressource (/F1) -> table ToUnicode
    for resources in re.findall(rb'/Font\s*<<(.*?)>>', b'\n'.join(objects.values()), re.S):
        for name, number in re.findall(rb'/([^\s/]+)\s+(\d+) 0 R', resources):
            unicode = re.search(rb'/ToUnicode (\d+) 0 R', objects.get(int(number), b''))
            fonts[name] = pdf_cmap(stream(int(unicode[1]))) if unicode else {}
    root = next((body for body in objects.values() if re.search(rb'/Type\s*/Pages\b', body)), b'')
    kids = re.search(rb'/Kids\s*\[([^\]]*)\]', root)
    pages, colours = [], set()
    for page in refs(kids[1]) if kids else []:
        contents = re.search(rb'/Contents\s*(\[[^\]]*\]|\d+ 0 R)', objects.get(page, b''))
        content = b'\n'.join(stream(n) for n in refs(contents[1])) if contents else b''
        cmap, colour, saved, operands, texts, fills = {}, (0.0, 0.0, 0.0), [], [], [], []
        for token in PDF_TOKEN.findall(content):
            if token[:1] in b'([]/<' or re.fullmatch(rb'[-+]?[\d.]+', token):
                operands.append(token)
                continue
            if token == b'Tf' and len(operands) >= 2:
                cmap = fonts.get(operands[-2][1:], {})
            elif token in (b'Tj', b'TJ', b"'", b'"'):
                shown = [pdf_literal(t) if t[:1] == b'(' else bytes.fromhex(t[1:-1].decode()) for t in operands
                         if t[:1] in b'(<']
                texts.append(''.join(''.join(cmap.get(int.from_bytes(s[i:i + 2], 'big'), '?')
                                             for i in range(0, len(s) - 1, 2)) if cmap else s.decode('latin-1')
                                     for s in shown))
            elif token == b'q':
                saved.append(colour)
            elif token == b'Q' and saved:
                colour = saved.pop()
            elif token in (b'rg', b'RG') and len(operands) >= 3:
                value = tuple(float(v) for v in operands[-3:])
                colours.add(tuple(round(v, 2) for v in value))
                colour = value if token == b'rg' else colour
            elif token == b'g' and operands:
                colour = (float(operands[-1]),) * 3
            elif token in PDF_FILLS:
                fills.append(colour)
            operands = []
        pages.append({'text': '\n'.join(texts), 'fills': fills})
    names = {n.decode() for n in re.findall(rb'/BaseFont\s*/(?:[A-Z]{6}\+)?([^\s/]+)', raw)}
    return {'pages': pages, 'fonts': names, 'colours': colours}


def pdf_text(pdf):
    return ' '.join(' '.join(page['text'] for page in pdf['pages']).split())


def luminance(colour):
    red, green, blue = colour
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def as_pdf(value, what):
    if not isinstance(value, bytes) or not value.startswith(b'%PDF'):
        raise Failed(f'{what} : la réponse n’est pas un PDF ({str(value)[:120]})')
    try:
        pdf = read_pdf(value)
    except (ValueError, zlib.error) as error:
        raise Failed(f'{what} : PDF illisible ({error})') from None
    if not pdf['pages']:
        raise Failed(f'{what} : PDF sans page')
    return pdf


def fills_of(pdf):
    return [colour for page in pdf['pages'] for colour in page['fills']]


def light_ink(normal, light, what):
    """Encre légère (PDF-7) : la version normale a le fond anthracite de la charte (la lecture voit bien les zones
    peintes) ; la version légère n'a aucune zone sombre (même seuil que les tests des services), papier blanc compris."""
    if min(map(luminance, fills_of(normal)), default=1) >= 0.15:
        raise Failed(f'{what} normal sans le fond anthracite de la charte')
    dark = [colour for colour in fills_of(light) if luminance(colour) <= 0.5]
    if dark:
        raise Failed(f'{what} en encre légère : fond sombre (luminance {min(map(luminance, dark)):.2f})')


def charter_style(pdf, what):
    """Style de l'univers (PDF-6) : police de titres et accent de la charte, valeurs par défaut du point unique."""
    if TITLE_FONT not in ' '.join(pdf['fonts']) or ACCENT not in pdf['colours']:
        raise Failed(f"{what} sans la police de titres {TITLE_FONT} ou l'accent #d4af64 : polices {sorted(pdf['fonts'])}")


def sheet_pdf(d, role, owner, **params):
    path = f"/api/v1/characters/{d.character_id('mj', owner)}/pdf?{urlencode(params)}"
    return d.call(role, 'GET', 'characters', path, what=f'fiche de {owner} exportée par {role}')


def notebook_pdf(d, role, owner, **params):
    path = f"/api/v1/characters/{d.character_id('mj', owner)}/notebook/pdf?{urlencode(params)}"
    return d.call(role, 'GET', 'characters', path, what=f'carnet de {owner} exporté par {role}')


def check_pdf_sheet(d):
    """Fiche en PDF (PDF-1, PDF-6, PDF-7, PDF-8, PDF-10, §13) : joueur1 exporte sa fiche en moins de 5 s ; elle contient
    les informations de la fiche (nom, niveau, caractéristiques, sections), dans le style de la charte ; l'encre légère
    n'a aucun fond sombre ; en anglais, les titres sont anglais."""
    role = d.games['mj']['players'][0]
    sheet = d.call(role, 'GET', 'characters', f"/api/v1/characters/{d.character_id('mj', role)}", what='fiche du joueur')
    data = sheet.get('data') or {}
    name = sheet.get('name') or data.get('name')
    abilities = (data.get('progression') or {}).get('abilities') or {}
    short = {'strength': 'FOR', 'dexterity': 'DEX', 'constitution': 'CON', 'intelligence': 'INT', 'wisdom': 'SAG',
             'charisma': 'CHA'}
    d.note('export', document='fiche', role=role)
    begin = d.clock()
    normal = as_pdf(sheet_pdf(d, role, role, lang='fr'), 'fiche')
    seconds = d.clock() - begin
    light = as_pdf(sheet_pdf(d, role, role, lang='fr', ink='light'), 'fiche en encre légère')
    english = as_pdf(sheet_pdf(d, role, role, lang='en', ink='light'), 'fiche en anglais')
    text = pdf_text(light)
    # joueur1 joue le magicien prêt (PREGENS) : sa fiche a des sorts. Chaque caractéristique : abréviation, modificateur,
    # valeur (« FOR −1 8 »).
    wanted = [name, 'POINTS DE VIE', 'JETS DE SAUVEGARDE', 'COMPÉTENCES', 'ATTAQUES', 'ÉQUIPEMENT', 'SORTS']
    missing = [w for w in wanted if not w or w not in text] + [
        f'{short.get(key, key)} {value}' for key, value in abilities.items()
        if not re.search(rf'\b{short.get(key)} [+−-]\d+ {value}\b', text)]
    if not name or len(abilities) != 6 or missing:
        raise Failed(f'fiche incomplète : {missing or "nom ou caractéristiques absents de la fiche"}')
    if pdf_text(normal).split() != text.split():
        raise Failed('la fiche en encre légère ne dit pas la même chose que la fiche normale')
    if 'SAVING THROWS' not in pdf_text(english) or 'JETS DE SAUVEGARDE' in pdf_text(english):
        raise Failed('fiche demandée en anglais sans ses titres anglais')
    charter_style(normal, 'fiche')
    light_ink(normal, light, 'fiche')
    if seconds >= 5:
        raise Failed(f'fiche exportée en {seconds:.1f} s (moins de 5 s attendues)')
    return (f"fiche de {name} en {seconds:.1f} s : nom, 6 caractéristiques et sections ; charte ({TITLE_FONT}, "
            f"#d4af64) ; encre légère sans fond sombre ; titres anglais en anglais")


def check_pdf_notebook(d):
    """Carnet en PDF (PDF-3, PDF-7) : joueur1 note un indice dans son carnet, puis l'exporte en encre légère."""
    role = d.games['mj']['players'][0]
    title, text = PDF_NOTE
    d.note('export', document='carnet', role=role)
    d.table('mj', role, 'POST', '/notebook', {'operation_id': str(uuid4()), 'kind': 'note', 'title': title,
                                              'content': text}, what='note du carnet')
    pdf = as_pdf(notebook_pdf(d, role, role, lang='fr', ink='light'), 'carnet')
    normal = as_pdf(notebook_pdf(d, role, role, lang='fr'), 'carnet')
    found = pdf_text(pdf)
    if title not in found or text not in found:
        raise Failed(f'note « {title} » absente du carnet exporté')
    charter_style(normal, 'carnet')
    light_ink(normal, pdf, 'carnet')
    return f"carnet de {role} exporté en encre légère ({len(pdf['pages'])} page(s)) avec la note « {title} »"


def check_pdf_rights(d):
    """Droits (PDF-4, §13) : joueur2 n'exporte ni la fiche ni le carnet de joueur1 ; le MJ n'exporte pas un carnet ;
    joueur1, témoin, exporte les deux (les routes refusées existent)."""
    g = d.games['mj']
    owner, other = g['players']
    base = f"/api/v1/characters/{d.character_id('mj', owner)}"
    paths = {'la fiche': f'{base}/pdf?lang=fr', 'le carnet': f'{base}/notebook/pdf?lang=fr'}
    for label, path in paths.items():
        as_pdf(d.call(owner, 'GET', 'characters', path, what=f'témoin : {label} de {owner}'), f'témoin : {label}')
    for role, label in ((other, 'la fiche'), (other, 'le carnet'), (g['gm'], 'le carnet')):
        status, value = d.team[role].api('GET', 'characters', paths[label])
        if status not in (403, 404) or isinstance(value, bytes):
            raise Failed(f'{role} exporte {label} de {owner} : HTTP {status}')
    return f'{other} refusé pour la fiche et le carnet de {owner}, le MJ pour son carnet (403/404) ; {owner} exporte les deux'


def journal_pdf(d, role, version, ink='normal'):
    """Journal de la campagne au MJ IA exporté par `role` (rpg-hub docs/journal-pdf.md), lu une fois téléchargé."""
    campaign = d.games['ia']['campaign'].removeprefix('campaign/')
    job = d.call(role, 'POST', 'hub', f'/api/v1/campaigns/{campaign}/journal-exports',
                 {'version': version, 'ink': ink, 'lang': 'fr'}, accepted=(202,), what=f'journal {version} demandé')
    uuid = job['id'].removeprefix('journal-export/')
    done = d.wait(f'journal {version} de {role}', lambda: (lambda j: j if j.get('status') in ('ready', 'failed') else None)(
        d.call(role, 'GET', 'hub', f'/api/v1/journal-exports/{uuid}')), timeout=90, every=2)
    if done['status'] != 'ready':
        raise Failed(f"journal {version} de {role} en échec : {done.get('error')}")
    return as_pdf(d.call(role, 'GET', 'hub', f'/api/v1/journal-exports/{uuid}/file', what=f'journal {version}'),
                  f'journal {version}')


def players_book(pdf, what):
    """Version joueurs : le PNJ rencontré y est, aucun secret du MJ, ni marqueur ni « MJ seul »."""
    text = pdf_text(pdf).casefold()
    # Le message nomme ce qui a fui sans le citer : le rapport ne contient aucun secret (DOC-19).
    leaks = [(PDF_MARK, 'le secret écrit par le MJ'), (GM_ONLY_MARK, f'« {GM_ONLY_MARK} »'),
             *((secret, 'un secret du scénario') for secret in SECRETS)]
    leaked = [label for secret, label in leaks if secret.casefold() in text]
    if leaked:
        raise Failed(f'{what} : {leaked[0]} dans la version joueurs')
    if 'yann' not in text:
        raise Failed(f'{what} : Yann, rencontré au quai, absent de la version joueurs')


def gm_book(pdf, what):
    """Version MJ : complète (le marqueur y est), « MJ seul » en tête de chaque page (en capitales chez le hub)."""
    if PDF_MARK not in pdf_text(pdf):
        raise Failed(f'{what} : le secret écrit par le MJ manque à la version MJ')
    unmarked = [n for n, page in enumerate(pdf['pages'], 1) if GM_ONLY_MARK.casefold() not in page['text'].casefold()]
    if unmarked:
        raise Failed(f'{what} : « {GM_ONLY_MARK} » absent des pages {unmarked[:5]}')


def check_pdf_journal(d):
    """Journal de campagne (PDF-2, PDF-4, PDF-5, §13) : le MJ écrit un secret dans la mémoire de la campagne ; la version
    joueurs exportée par joueur1 ne le contient pas, la version MJ refusée à joueur1 ; celle du MJ le contient et porte
    « MJ seul » sur chaque page."""
    g = d.games['ia']
    if 'gm_session' not in g:
        raise Failed('séance non close (étape fin-recapitulatif)')
    gm, role = g['gm'], g['players'][0]
    campaign = g['campaign'].removeprefix('campaign/')
    if not any(PDF_MARK in (e.get('text') or '') for e in campaign_memory(d)):
        d.call(gm, 'POST', 'hub', f'/api/v1/campaigns/{campaign}/memory', {
            'kind': 'npc', 'title': PDF_SECRET[0], 'text': PDF_SECRET[1], 'lang': 'fr', 'operation_id': str(uuid4())},
            what='secret écrit par le MJ dans la mémoire')
    d.note('export', document='journal', role=role)
    players = journal_pdf(d, role, 'players')
    players_book(players, 'journal joueurs')
    light = journal_pdf(d, role, 'players', 'light')
    players_book(light, 'journal joueurs en encre légère')
    light_ink(players, light, 'journal joueurs')
    status, _ = d.team[role].api('POST', 'hub', f'/api/v1/campaigns/{campaign}/journal-exports',
                                 {'version': 'gm', 'ink': 'normal', 'lang': 'fr'})
    if status != 403:
        raise Failed(f'version MJ demandée par {role} : HTTP {status} (403 attendu)')
    full = journal_pdf(d, gm, 'gm')
    gm_book(full, 'journal MJ')
    charter_style(full, 'journal MJ')
    return (f"journal joueurs ({len(players['pages'])} p.) : Yann, sans le secret du MJ, encre légère sans fond sombre ; "
            f"version MJ refusée à {role} ; "
            f"journal MJ ({len(full['pages'])} p.) : le secret, « {GM_ONLY_MARK} » sur chaque page")


def check_pdf_souvenir(d):
    """Journal souvenir (PDF-9, PDF-10) : l'hôte termine la campagne ; les souvenirs s'écrivent ; chaque joueur se le voit
    proposer (avis), télécharge la version joueurs en français, sans secret, et n'a pas la version MJ ; l'hôte, MJ de la
    campagne, télécharge la version MJ."""
    g = d.games['ia']
    if 'gm_session' not in g:
        raise Failed('séance non close (étape fin-recapitulatif)')
    gm, players = g['gm'], g['players']
    campaign = g['campaign'].removeprefix('campaign/')
    base = f'/api/v1/campaigns/{campaign}/souvenirs'
    d.note('fin de campagne')
    d.call(gm, 'POST', 'hub', f'/api/v1/campaigns/{campaign}/end', {}, what='campagne terminée par le MJ')

    def written():
        items = d.call(gm, 'GET', 'hub', base, what='souvenirs vus par le MJ').get('items') or []
        if any(i.get('status') == 'failed' for i in items):
            raise Failed(f'souvenir en échec : {json.dumps(items)[:200]}')
        return items if len(items) == 4 and all(i.get('status') == 'ready' for i in items) else None
    d.wait('journal souvenir écrit', written, timeout=240, every=3)
    for role in players:
        offered = d.call(role, 'GET', 'hub', '/api/v1/me/souvenirs', what=f'souvenirs proposés à {role}').get('items') or []
        if g['campaign'] not in {i.get('campaign_ref') for i in offered}:
            raise Failed(f'journal souvenir non proposé à {role}')
        versions = {i.get('version') for i in d.call(role, 'GET', 'hub', base).get('items') or []}
        if versions != {'players'}:
            raise Failed(f'{role} voit les versions {sorted(versions)} du souvenir')
    role = players[0]
    players_book(as_pdf(d.call(role, 'GET', 'hub', f'{base}/players/fr', what='souvenir joueurs'), 'souvenir joueurs'),
                 'souvenir joueurs')
    status, _ = d.team[role].api('GET', 'hub', f'{base}/gm/fr')
    if status != 403:
        raise Failed(f'souvenir MJ téléchargé par {role} : HTTP {status} (403 attendu)')
    gm_book(as_pdf(d.call(gm, 'GET', 'hub', f'{base}/gm/fr', what='souvenir MJ'), 'souvenir MJ'), 'souvenir MJ')
    return (f'campagne terminée : souvenir proposé à {len(players)} joueurs, version joueurs sans secret ; '
            f'version MJ au seul MJ, « {GM_ONLY_MARK} » sur chaque page')

# ---- écran salle (CDC Écran salle, lot 4) ----
def tv_get(tv, path, what, accepted=(200,)):
    status, value, _ = tv.call('GET', path)
    if status not in accepted:
        raise Failed(f'{what} : HTTP {status}{reason(value)}')
    return value


def tv_state(d, tv):
    return tv_get(tv, f"/api/v1/sessions/{d.games['mj']['session']}/state", 'état lu par la télé')


def pair_tv(d):
    """Une télé ouvre `/tv` et affiche son code ; le MJ, hôte de la partie, le tape sur son téléphone (ES-4, ES-5)."""
    g, tv = d.games['mj'], d.tele()
    begin = d.clock()
    code, _ = tv.open()
    if not code or len(code) != 6 or set(code) - set(TV_ALPHABET):
        raise Failed('code de la télé hors de l’alphabet à six caractères')
    pairing = d.table('mj', g['gm'], 'POST', '/tv-pairings', {'code': code}, accepted=(201,), what='appairage de la télé')
    _, page = tv.open()
    if page != f"/sessions/{g['session']}/tv":
        raise Failed(f'télé appairée non redirigée vers la partie : {page}')
    return tv, code, pairing['id'], d.clock() - begin


def screen_set(d, **screen):
    return d.gm_write('mj', 'PUT', '/screen', screen)


def tv_sees(d, tvs, what, probe):
    """Chaque télé lit `probe(état)` en moins d'une seconde après le geste du MJ (CDC § 7) ; rend les états lus. La
    diffusion par WebSocket elle-même est couverte par les tests navigateur de rpg-table."""
    return [d.wait(f'{what} sur la télé', lambda tv=tv: (lambda s: s if probe(s) else None)(tv_state(d, tv)),
                   timeout=TV_SWITCH_S, every=0.1) for tv in tvs]


def tv_file(d, who, asset):
    """Fichier d'une image de la séance demandé en vue télé : par une télé (`Tele`) ou par un membre (rôle)."""
    path = f"/api/v1/sessions/{d.games['mj']['session']}/media/{asset.split('/')[-1]}/file?view=tv"
    if isinstance(who, str):
        return d.team[who].api('GET', 'table', path)[0]
    return who.call('GET', path)[0]


def check_tv_rally(d):
    """ES-3 à ES-6 : appairage par code en moins d'une minute, code déjà utilisé refusé, point de ralliement."""
    g = d.games['mj']
    tv, code, pairing, seconds = pair_tv(d)
    if seconds > TV_PAIRING_S:
        raise Failed(f'appairage en {seconds:.0f} s, plus d’une minute')
    status, value = d.team[g['gm']].api('POST', 'table', f"/api/v1/sessions/{g['session']}/tv-pairings", {'code': code})
    if status != 404:
        raise Failed(f'code déjà utilisé accepté une seconde fois : HTTP {status}{reason(value)}')
    lobby = tv_get(tv, f"/api/v1/sessions/{g['session']}/tv-lobby", 'point de ralliement')
    if lobby.get('join_url', '').split('//', 1)[-1].split('/', 1)[-1] != f"games/{g['session']}/seat":
        raise Failed(f"le QR du ralliement ne mène pas au siège de la partie : {lobby.get('join_url')}")
    players = [p for p in lobby.get('players') or [] if p.get('role') == 'player']
    if len(players) != len(g['players']) or not all(p.get('name') for p in players):
        raise Failed(f"joueurs connectés au ralliement : {json.dumps(lobby.get('players'), ensure_ascii=False)[:200]}")
    if any(set(p) - {'name', 'role'} for p in lobby['players']):
        raise Failed('le ralliement dit plus que le nom et le rôle des joueurs')
    svg = tv_get(tv, f"/api/v1/sessions/{g['session']}/tv-lobby/qr.svg", 'QR du ralliement')
    if '<svg' not in str(svg):
        raise Failed('QR du ralliement absent')
    g['tv'] = {'screens': [tv], 'pairings': [pairing]}
    return (f'code à six caractères appairé par le MJ en {seconds:.1f} s, code réutilisé refusé (404) ; ralliement : '
            f'QR vers le siège, {len(players)} joueurs connectés ({", ".join(p["name"] for p in players)})')


def import_image(d, title):
    """Image importée à la table par le MJ puis publiée au MJ seul : la télé ne l'a que si le MJ la montre."""
    query = urlencode({'operation_id': str(uuid4()), 'kind': 'scene', 'title': title})
    imported = d.table('mj', 'mj', 'POST', f'/presentation/import?{query}', PNG, headers={'Content-Type': 'image/png'},
                       what=f'import de « {title} »')
    d.table('mj', 'mj', 'POST', '/media', {'operation_id': str(uuid4()), 'asset_ref': imported['asset_ref'],
                                           'kind': 'scene', 'visibility': 'gm'}, what=f'publication de « {title} »')
    return imported['asset_ref']


def tv_ready(d):
    g = d.games['mj']
    if 'tv' not in g:
        raise Failed('télé non appairée : l’étape ecran-salle-ralliement a échoué')
    return g


def check_tv_pilot(d):
    """ES-7 et ES-8 : l'écran suit le mode de la table, puis le MJ y montre la lettre, zoome, met en pause sur une image
    d'ambiance et rend le suivi ; chaque geste est lu en moins d'une seconde ; un joueur ne pilote pas l'écran."""
    g = tv_ready(d)
    tv = g['tv']['screens'][0]
    letter, still = import_image(d, TV_LETTER), import_image(d, TV_PAUSE)
    g['tv'].update(letter=letter, still=still)
    mode = tv_state(d, tv).get('mode')
    for target in [m for m in ('exploration', 'narration') if m != mode] + [mode or 'exploration']:
        d.gm_write('mj', 'POST', '/mode', {'mode': target})
        tv_sees(d, [tv], f'mode {target}', lambda s, t=target: s.get('mode') == t)
    if tv_file(d, tv, letter) != 404:
        raise Failed('la lettre privée atteint la télé avant que le MJ la montre')
    shown = {'kind': 'document', 'asset_ref': letter, 'title': TV_LETTER}
    screen_set(d, mode='show', content=shown)
    tv_sees(d, [tv], 'lettre en plein écran', lambda s: (s.get('screen') or {}).get('content') == shown)
    if tv_file(d, tv, letter) != 200:
        raise Failed('lettre montrée par le MJ illisible par la télé')
    if tv_file(d, 'joueur1', letter) != 404:
        raise Failed('lettre privée lue par joueur1 pendant que la télé la montre')
    zoom = {'x': 0.3, 'y': 0.6, 'scale': 2}
    screen_set(d, mode='show', content=shown, zoom=zoom)
    tv_sees(d, [tv], 'zoom', lambda s: (s.get('screen') or {}).get('zoom') == zoom)
    paused = {'kind': 'image', 'asset_ref': still, 'title': TV_PAUSE}
    screen_set(d, mode='pause', content=paused)
    tv_sees(d, [tv], 'pause', lambda s: (s.get('screen') or {}).get('mode') == 'pause')
    session = g['session']
    status, _ = d.team['joueur1'].api('PUT', 'table', f'/api/v1/sessions/{session}/screen', {
        'operation_id': str(uuid4()), 'expected_version': tv_state(d, tv)['version'], 'mode': 'follow'})
    if status != 403:
        raise Failed(f'joueur1 pilote l’écran : HTTP {status} (403 attendu)')
    screen_set(d, mode='follow')
    tv_sees(d, [tv], 'retour au suivi', lambda s: (s.get('screen') or {}).get('mode') == 'follow')
    if tv_file(d, tv, letter) != 404:
        raise Failed('la lettre reste lisible par la télé après le retour au suivi')
    return ('la télé suit narration et exploration ; lettre en plein écran, zoom ×2, pause sur « Brume sur le quai », '
            'retour au suivi, chacun vu en moins d’une seconde ; lettre lue par la télé seule, joueur1 ne pilote pas (403)')


def check_tv_two_screens(d):
    """ES-10 : un vidéoprojecteur appairé en plus reçoit le même état que la télé et bascule avec elle."""
    g = tv_ready(d)
    projector, _, pairing, _ = pair_tv(d)
    g['tv']['screens'].append(projector)
    g['tv']['pairings'].append(pairing)
    listed = {i['id'] for i in d.table('mj', g['gm'], 'GET', '/tv-pairings')['items']}
    if not set(g['tv']['pairings']) <= listed:
        raise Failed(f'{len(listed)} écran(s) rattaché(s), les deux attendus')
    shown = {'kind': 'image', 'asset_ref': g['tv']['still'], 'title': TV_PAUSE}
    screen_set(d, mode='show', content=shown)
    states = tv_sees(d, g['tv']['screens'], 'image montrée', lambda s: (s.get('screen') or {}).get('content') == shown)
    if any(s['version'] != states[0]['version'] or s['screen'] != states[0]['screen'] for s in states):
        raise Failed('la télé et le vidéoprojecteur n’affichent pas la même chose')
    for screen in g['tv']['screens']:
        if tv_file(d, screen, g['tv']['still']) != 200:
            raise Failed('image montrée illisible par un des deux écrans')
    screen_set(d, mode='follow')
    tv_sees(d, g['tv']['screens'], 'retour au suivi', lambda s: (s.get('screen') or {}).get('mode') == 'follow')
    return 'télé et vidéoprojecteur rattachés à la partie : même image montrée, même version, retour au suivi ensemble'


def check_tv_network_cut(d):
    """ES-11 : pendant une coupure de la télé, le MJ continue ; au retour, elle reprend sur la partie avec son seul
    cookie, sans nouveau code, et lit l'état courant. Détacher le vidéoprojecteur ne touche pas la télé."""
    g = tv_ready(d)
    tv, projector = g['tv']['screens']
    before = tv_state(d, tv)
    d.note('coupure', écran='télé')
    back = g['tv']['screens'][0] = tv.reconnect()
    paused = {'kind': 'image', 'asset_ref': g['tv']['still'], 'title': TV_PAUSE}
    screen_set(d, mode='pause', content=paused)
    code, page = back.open()
    if code or page != f"/sessions/{g['session']}/tv":
        raise Failed('au retour du réseau, la télé redemande un appairage (nouveau code affiché)')
    after = tv_state(d, back)
    if after['version'] <= before['version'] or (after.get('screen') or {}).get('mode') != 'pause':
        raise Failed('au retour du réseau, la télé ne lit pas l’état courant (pause posée pendant la coupure)')
    if {i['id'] for i in d.table('mj', g['gm'], 'GET', '/tv-pairings')['items']} != set(g['tv']['pairings']):
        raise Failed('le retour de la télé a changé les rattachements de la partie')
    d.table('mj', g['gm'], 'DELETE', f"/tv-pairings/{g['tv']['pairings'][1].split('/')[-1]}", accepted=(204,),
            what='détachement du vidéoprojecteur')
    status, _, _ = projector.call('GET', f"/api/v1/sessions/{g['session']}/state")
    if status != 401:
        raise Failed(f'vidéoprojecteur détaché, la partie lui répond encore : HTTP {status} (401 attendu)')
    if projector.open()[0] is None:
        raise Failed('vidéoprojecteur détaché sans nouveau code')
    tv_state(d, back)
    screen_set(d, mode='follow')
    return ('pause posée pendant la coupure ; la télé revient sur la partie avec son cookie, sans nouveau code, et lit '
            'la pause ; le vidéoprojecteur détaché reçoit 401 et un nouveau code, la télé continue')


def check_tv_secrets(d):
    """ES-9 et ES-6 (tests par rôle) : notes du MJ, pion caché et lettre non montrée existent chez le MJ, jamais sur
    l'écran (état, médias, groupe) ; aucun secret du paquet ni clé du MJ ; la télé ne pilote rien."""
    g = tv_ready(d)
    tv, session = g['tv']['screens'][0], g['session']
    d.gm_write('mj', 'PATCH', '/notes', {'notes': {'scenario': TV_NOTE}})
    # Pion du MJ posé à côté d'un héros : la télé le voit tant qu'il est public, donc seule sa visibilité le cache ensuite.
    tokens = d.table('mj', g['gm'], 'GET', '/state').get('tokens') or {}
    heroes = [t for t in (tokens.values() if isinstance(tokens, dict) else tokens)
              if str(t.get('source_ref', '')).startswith('characters:')]
    if not heroes:
        raise Failed('aucun héros sur la carte pour y poser le pion caché')
    d.gm_write('mj', 'POST', '/tokens', {'source_ref': 'codex:' + BANDITS[0], 'name': {'fr': TV_HIDDEN},
                                         'x': heroes[0]['x'] + 1, 'y': heroes[0]['y'], 'visibility': 'public'})
    tokens = d.table('mj', g['gm'], 'GET', '/state').get('tokens') or {}
    hidden = next((t['id'] for t in (tokens.values() if isinstance(tokens, dict) else tokens)
                   if TV_HIDDEN in json.dumps(t, ensure_ascii=False)), None)
    if not hidden or hidden not in json.dumps(tv_state(d, tv), ensure_ascii=False):
        raise Failed('pion public à côté d’un héros absent de la télé : le contrôle du pion caché ne prouverait rien')
    lift(d, hidden, visibility='gm')
    gm_state = json.dumps(d.table('mj', g['gm'], 'GET', '/state'), ensure_ascii=False)
    if hidden not in gm_state or TV_NOTE not in gm_state:
        raise Failed('notes du MJ ou pion caché absents de la vue du MJ : le contrôle ne prouverait rien')
    markers = [TV_NOTE, TV_HIDDEN, hidden, g['tv']['letter'].split('/')[-1], *SECRETS]
    seen = {'état': tv_state(d, tv),
            'médias': tv_get(tv, f'/api/v1/sessions/{session}/media?view=tv', 'médias de la télé'),
            'groupe': tv_get(tv, f'/api/v1/sessions/{session}/party?view=tv', 'groupe vu par la télé')}
    for what, value in seen.items():
        raw = json.dumps(value, ensure_ascii=False)
        leaked = [m for m in markers if m in raw]
        if leaked or GM_ONLY & all_keys(value):
            raise Failed(f'secret du MJ dans {what} de la télé : {len(leaked)} marqueur(s), clés {sorted(GM_ONLY & all_keys(value))}')
    if tv_file(d, tv, g['tv']['letter']) != 404:
        raise Failed('lettre non montrée lisible par la télé')
    me = tv_get(tv, '/auth/me', 'identité de la télé')
    status, _, _ = tv.call('PUT', f'/api/v1/sessions/{session}/screen', {
        'operation_id': str(uuid4()), 'expected_version': seen['état']['version'], 'mode': 'pause'},
        headers={'X-CSRF-Token': me.get('csrf_token', '')})
    if status != 403:
        raise Failed(f'la télé pilote l’écran : HTTP {status} (403 attendu)')
    status, _, _ = tv.call('GET', f'/api/v1/sessions/{session}/tv-pairings')
    if status not in (401, 403):
        raise Failed(f'la télé lit les rattachements de la partie : HTTP {status}')
    d.table('mj', g['gm'], 'DELETE', f"/tv-pairings/{g['tv']['pairings'][0].split('/')[-1]}", accepted=(204,),
            what='détachement de la télé')
    return ('notes du MJ, pion caché et lettre non montrée vus du MJ, absents de l’état, des médias et du groupe de la '
            'télé ; aucun secret du paquet ni clé du MJ ; la télé ne pilote pas l’écran (403) ; télé détachée')


# ------------------------------------------------------------------------------------------------ carte du monde
FOG_GAP, SAME_GAP = 24, 6  # écart de couleur d'une terre voilée, et tolérance d'une terre connue réencodée


def png_pixels(raw):
    """PNG 8 bits ou palette (1 à 8 bits), non entrelacé, décodé avec la bibliothèque standard ; rend une fonction
    (x, y en fractions de l'image) → (r, g, b). Une image illisible fait échouer l'étape, pas la démo."""
    try:
        return read_png(raw)
    except (zlib.error, IndexError, KeyError) as error:
        raise Failed(f'PNG illisible ({type(error).__name__} : {error})') from None


def read_png(raw):
    chunks, at = {}, 8
    while at < len(raw):
        size, kind = int.from_bytes(raw[at:at + 4], 'big'), raw[at + 4:at + 8]
        chunks[kind] = chunks.get(kind, b'') + raw[at + 8:at + 8 + size]
        at += 12 + size
    head = chunks[b'IHDR']
    width, height = int.from_bytes(head[0:4], 'big'), int.from_bytes(head[4:8], 'big')
    depth, colour, interlace = head[8], head[9], head[12]
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[colour]
    if interlace or depth != 8 and colour not in (0, 3):
        raise Failed(f'PNG non lu (profondeur {depth}, couleur {colour}, entrelacé {interlace})')
    data, unit = zlib.decompress(chunks[b'IDAT']), max(1, channels * depth // 8)
    stride, rows, previous = (width * channels * depth + 7) // 8, [], bytearray((width * channels * depth + 7) // 8)
    for y in range(height):
        kind, line = data[y * (stride + 1)], bytearray(data[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            left, up, corner = line[i - unit] if i >= unit else 0, previous[i], previous[i - unit] if i >= unit else 0
            if kind == 4:
                p = left + up - corner
                guess = min((abs(p - left), 0, left), (abs(p - up), 1, up), (abs(p - corner), 2, corner))[2]
            else:
                guess = (0, left, up, (left + up) // 2, 0)[kind]
            line[i] = (line[i] + guess) & 0xFF
        rows.append(line)
        previous = line
    palette = chunks.get(b'PLTE', b'')

    def pixel(fx, fy):
        x, y = min(int(fx * width), width - 1), min(int(fy * height), height - 1)
        if depth < 8:
            bit = x * depth
            value = rows[y][bit // 8] >> (8 - depth - bit % 8) & (1 << depth) - 1
            return tuple(palette[3 * value:3 * value + 3]) if colour == 3 else (value,) * 3
        values = rows[y][x * channels:(x + 1) * channels]
        if colour == 3:
            return tuple(palette[3 * values[0]:3 * values[0] + 3])
        return tuple(values[:3]) if channels >= 3 else (values[0],) * 3
    return pixel


def colour_gap(a, b):
    return max(abs(x - y) for x, y in zip(a, b))


def world_view(d, role, **params):
    """Atlas de la table tel que le reçoit l'écran de `role` (`view='tv'` : celui de la télé, projection des joueurs) ;
    gardé pour la recherche des secrets de l'étape carte-monde-secrets."""
    gm = d.games['mj']['gm']
    atlas = d.table('mj', gm if params.get('view') == 'tv' else role, 'GET', f"/world-map?{urlencode({'lang': 'fr', **params})}",
                    what=f"carte du monde de {'la télé' if params.get('view') else role}")
    if role != gm:
        d.games['mj'].setdefault('world_seen', []).append(atlas)
    return atlas


def world_image(d, role, card, **params):
    """Octets de l'image d'une carte telle que l'écran de `role` la reçoit (`size` : téléphone)."""
    query = f'?{urlencode(params)}' if params else ''
    status, raw = d.team[role].api('GET', 'table', f"/api/v1/sessions/{d.games['mj']['session']}/world-map/"
                                                   f"{card.removeprefix('map/')}/image{query}")
    if status != 200 or not isinstance(raw, bytes) or not raw.startswith(b'\x89PNG'):
        raise Failed(f'image de {card} pour {role} : HTTP {status}')
    return raw


def travel(d, role, body, what):
    """Commande de voyage (rpg-table, carte du monde lots 2 et 3) ; rend la vue du voyage de `role`."""
    return d.table('mj', role, 'POST', '/travel', {'operation_id': str(uuid4()), 'lang': 'fr', **body}, what=what) \
        if body['action'] in ('propose', 'advance') else \
        d.table('mj', role, 'POST', '/travel', {'operation_id': str(uuid4()), **body}, what=what)


def travel_seen(d, role):
    view = d.table('mj', role, 'GET', '/travel', what=f'voyage vu par {role}')
    if role != d.games['mj']['gm']:
        d.games['mj'].setdefault('world_seen', []).append(view)
    return view


def game_clock(d):
    return (d.table('mj', d.games['mj']['gm'], 'GET', '/state').get('clock') or {}).get('seconds') or 0


def by_id(items, key='id'):
    return {item.get(key): item for item in items or []}


def check_world_start(d):
    """Mappemonde (MO-1, MO-2, MO-12) : le MJ montre la vue « monde » ; joueurs et télé reçoivent la mappemonde avec la
    Côte des Brumes, les Terres de l'Est et la mer intérieure, le nord absent (sous les nuages : image voilée par le
    serveur) ; sur la baie, le quai, le phare et Port-Granit, ni la ruine du Cairn ni le repaire des naufrageurs."""
    g = d.games['mj']
    state = d.table('mj', g['gm'], 'GET', '/state')
    d.note('vue monde')
    d.table('mj', g['gm'], 'PATCH', '/map', {'operation_id': str(uuid4()), 'expected_version': state['version'],
                                             'map': {**state['map'], 'world_map': 'world'}}, what='vue « monde » montrée')
    full = world_view(d, g['gm'])
    if full.get('world') != WORLD_MAP or not {WORLD_MAP, BAY_MAP} <= set(by_id(full.get('items'))):
        raise Failed(f"cartes de l'univers au MJ : {sorted(by_id(full.get('items')))} (monde {full.get('world')})")
    for role, params in [(r, {}) for r in g['players']] + [('télé', {'view': 'tv'})]:
        atlas = world_view(d, role, **params)
        maps = by_id(atlas.get('items'))
        world, bay = maps.get(WORLD_MAP) or {}, maps.get(BAY_MAP) or {}
        areas = {a.get('id'): a for a in world.get('areas') or []}
        if set(areas) != set(KNOWN_AREAS) or (areas.get('cote-des-brumes') or {}).get('map_id') != BAY_MAP:
            raise Failed(f'mappemonde de {role} : zones {sorted(areas)} (attendu {sorted(KNOWN_AREAS)}, la côte ouvrant la baie)')
        names = sorted((p.get('name') or '?') for p in bay.get('places') or [])
        if names != sorted(KNOWN_PLACES):
            raise Failed(f'lieux de la baie chez {role} : {names} (attendu {sorted(KNOWN_PLACES)})')
    seen, full = (png_pixels(world_image(d, role, WORLD_MAP)) for role in (g['players'][0], g['gm']))
    if colour_gap(seen(*NORTH), full(*NORTH)) < FOG_GAP or colour_gap(seen(*COAST), full(*COAST)) > SAME_GAP:
        raise Failed(f'mappemonde du joueur : nord {seen(*NORTH)} (MJ {full(*NORTH)}), côte {seen(*COAST)} (MJ {full(*COAST)}) ; '
                     'attendu le nord voilé, la côte connue intacte')
    return (f"vue « monde » : {', '.join(sorted(KNOWN_AREAS))} pour joueurs et télé, le nord sous les nuages (image voilée "
            f"par le serveur) ; sur la baie : {', '.join(sorted(KNOWN_PLACES))}, ni la ruine ni le repaire")


def check_world_region(d):
    """Zoom (MO-3, MO-4, MO-16) : un clic sur la Côte des Brumes ouvre la carte de la baie, fil d'Ariane vers la
    mappemonde ; la première ouverture de la démo (atlas et image réduite pour le téléphone ; calculée à froid au premier
    passage sur un codex qui vient de démarrer, ensuite gardée en mémoire par le codex) prend moins d'une seconde."""
    role = d.games['mj']['players'][0]
    begin = d.clock()
    bay = by_id(world_view(d, role).get('items')).get(BAY_MAP) or {}
    world_image(d, role, BAY_MAP, size=1024)
    seconds = d.clock() - begin
    if (bay.get('parent') or {}).get('map_id') != WORLD_MAP or bay.get('level') != 'region':
        raise Failed(f"carte de la baie sans la mappemonde pour parent : {bay.get('parent')} (niveau {bay.get('level')})")
    if seconds > REGION_SECONDS:
        raise Failed(f'monde → baie en {seconds:.2f} s, au-delà de {REGION_SECONDS:g} s')
    return f"« {bay.get('name')} » ouverte depuis la Côte des Brumes (fil d'Ariane vers la mappemonde) en {seconds:.2f} s"


def check_world_travel(d):
    """Voyage (MO-6 à MO-8) : le MJ pose le groupe au quai et l'échelle de la baie ; joueur1 propose la route de
    Port-Granit ; rpg-rules l'estime à 3 jours de marche ; le MJ valide ; le premier jour avance l'horloge d'une journée."""
    g = d.games['mj']
    gm, role = g['gm'], g['players'][0]
    travel(d, gm, {'action': 'place', 'map_id': BAY_MAP, **QUAY}, 'groupe posé au quai')
    travel(d, gm, {'action': 'scale', 'map_id': BAY_MAP, 'miles_across': BAY_MILES}, 'échelle de la baie')
    d.note('itinéraire', to=PORT)
    route = travel(d, role, {'action': 'propose', 'map_id': BAY_MAP, 'to_place': PORT, 'pace': 'normal'},
                   f'itinéraire proposé par {role}').get('route') or {}
    estimate = route.get('estimate') or {}
    if not route.get('id') or estimate.get('days') != TRAVEL_DAYS:
        raise Failed(f"{route.get('distance_miles')} miles estimés à {estimate.get('days')} jour(s) (attendu {TRAVEL_DAYS}) ; "
                     f"renvoi : {route.get('referral')}")
    g['route'], g['estimate'] = route['id'], estimate
    travel(d, gm, {'action': 'validate', 'route_id': route['id']}, 'itinéraire validé par le MJ')
    g['clock_start'] = start = game_clock(d)
    first = travel(d, gm, {'action': 'advance', 'route_id': route['id']}, 'premier jour de marche')
    if game_clock(d) - start != DAY or (first.get('route') or {}).get('day') != 1:
        raise Failed(f"premier jour : horloge +{game_clock(d) - start} s (attendu {DAY}) ; {json.dumps(first)[:200]}")
    seen_by = travel_seen(d, g['players'][1])
    if seen_by.get('position') != first.get('position') or len(seen_by.get('trail') or []) < 2:
        raise Failed(f"épingle ou trajet passé de {g['players'][1]} : {seen_by.get('position')}, {seen_by.get('trail')}")
    return (f"{route['distance_miles']:.0f} miles vers Port-Granit au rythme normal : {TRAVEL_DAYS} jours estimés par le "
            f"moteur de règles ({estimate.get('miles_per_day')} miles par jour) ; validé par le MJ ; premier jour : horloge "
            f"+24 h, épingle et pointillés chez les joueurs")


def check_world_encounter(d):
    """Rencontre en route (MO-10, MO-11) : le deuxième jour, le MJ tire « Routes du royaume » ; le voyage s'arrête au
    milieu de la journée, à l'endroit de la rencontre, sans que le tirage parte chez un joueur ; repris, il arrive à
    Port-Granit et l'horloge a avancé de la durée estimée, ni plus ni moins."""
    g = d.games['mj']
    gm, route, start = g['gm'], g.get('route'), g.get('clock_start')
    if not route or start is None or 'estimate' not in g:
        raise Failed('aucun voyage en cours (étape carte-monde-voyage)')
    d.note('table', table=ROADS)
    draw, referral, _ = random_draw(d, {'table': ROADS})
    if not draw:
        raise Failed(f'rien de tiré dans « Routes du royaume » : {referral}')
    label = (draw.get('result') or {}).get('label') or ''
    halted = travel(d, gm, {'action': 'halt', 'route_id': route, 'at': 0.5, 'draw_id': draw['id'],
                            'reason': HALT_REASON}, 'voyage arrêté par la rencontre')
    stopped = halted.get('route') or {}
    encounter = stopped.get('encounter') or {}
    if stopped.get('status') != 'halted' or encounter.get('source') != 'table' or encounter.get('day') != 2:
        raise Failed(f"arrêt : {stopped.get('status')}, rencontre {json.dumps(encounter, ensure_ascii=False)}")
    if game_clock(d) - start != DAY + DAY // 2:
        raise Failed(f'horloge à l’arrêt : +{game_clock(d) - start} s (attendu {DAY + DAY // 2})')
    for role in g['players']:
        view = travel_seen(d, role)
        raw = json.dumps(view, ensure_ascii=False)
        if (view.get('route') or {}).get('status') != 'halted' or view.get('position') != halted.get('position'):
            raise Failed(f"{role} ne voit pas le groupe arrêté sur la carte : {raw[:200]}")
        if 'encounter' in (view.get('route') or {}) or label in raw or draw['id'] in raw:
            raise Failed(f'le tirage de la rencontre est envoyé à {role}')
    travel(d, gm, {'action': 'resume', 'route_id': route}, 'voyage repris')
    while (last := travel(d, gm, {'action': 'advance', 'route_id': route}, 'jour de marche').get('route') or {}).get('status') != 'arrived':
        if not last or last.get('day', 0) > TRAVEL_DAYS:
            raise Failed(f"toujours en route : {json.dumps(last)[:200]}")
    spent = game_clock(d) - start
    if spent != g['estimate'].get('elapsed_seconds'):
        raise Failed(f"horloge +{spent} s à l'arrivée, durée estimée {g['estimate'].get('elapsed_seconds')} s")
    return (f"2e jour : « {label} » tirée par le MJ, voyage arrêté à mi-journée sur la carte, raison montrée aux joueurs "
            f"sans le tirage ; repris, arrivée à Port-Granit, horloge +{spent / 3600:.0f} h comme estimé")


def check_world_ruin(d):
    """Découverte (MO-9, MO-13) : Maëlle parle de la ruine du Cairn, le MJ la note entendue ; elle apparaît floue et
    nommée chez les joueurs, à un emplacement approximatif ; le groupe y va, le MJ la note visitée : position exacte."""
    g = d.games['mj']
    role, slug = g['players'][0], RUIN.removeprefix('location/')

    def ruin():
        bay = by_id(world_view(d, role).get('items')).get(BAY_MAP) or {}
        return next((p for p in bay.get('places') or [] if p.get('name') == RUIN_NAME), None)
    bay = by_id(world_view(d, g['gm']).get('items')).get(BAY_MAP) or {}
    exact = next((p for p in bay.get('places') or [] if p.get('location_id') == RUIN), None)
    if exact is None:
        raise Failed('ruine du Cairn absente de la vue du MJ sur la baie')
    d.note('lieu', state='heard')
    d.table('mj', g['gm'], 'PUT', f'/world-map/places/{slug}', {'state': 'heard'}, what='ruine notée entendue')
    heard = d.wait('ruine entendue chez le joueur', ruin, timeout=15)
    if not heard.get('approximate') or heard.get('state') != 'heard' or (heard['x'], heard['y']) == (exact['x'], exact['y']):
        raise Failed(f'ruine entendue chez {role} : {json.dumps(heard, ensure_ascii=False)}')
    d.note('lieu', state='visited')
    d.table('mj', g['gm'], 'PUT', f'/world-map/places/{slug}', {'state': 'visited'}, what='ruine notée visitée')
    visited = d.wait('ruine découverte chez le joueur', lambda: (lambda p: p if p and p.get('state') == 'visited' else None)(ruin()),
                     timeout=15)
    if visited.get('approximate') or (visited['x'], visited['y']) != (exact['x'], exact['y']):
        raise Failed(f'ruine visitée chez {role} : {json.dumps(visited, ensure_ascii=False)}')
    return (f"« {RUIN_NAME} » entendue : floue et nommée en ({heard['x']:.2f}, {heard['y']:.2f}) ; découverte : à sa place "
            f"({exact['x']:.2f}, {exact['y']:.2f})")


def check_world_pin(d):
    """Épingles (MO-14, MO-15) : joueur1 pose « Rumeur de dragon » sur la baie ; elle est dans son carnet, privée : le
    carnet de groupe que lit joueur2 ne la contient pas."""
    g = d.games['mj']
    role, other = g['players']
    d.note('épingle', role=role)
    d.table('mj', role, 'POST', '/notebook', {'operation_id': str(uuid4()), 'kind': 'place', 'title': PIN[0],
                                              'content': PIN[1], 'visibility': 'private',
                                              'pin': {'map': 'codex:' + BAY_MAP, **PIN_AT}}, what='épingle posée')
    mine = [e for e in notebook(d, 'mj', role, kind='place', map='codex:' + BAY_MAP) if e.get('title') == PIN[0]]
    if not mine or (mine[0].get('pin') or {}).get('map') != 'codex:' + BAY_MAP:
        raise Failed(f'épingle absente du carnet de {role}')
    if any(e.get('title') == PIN[0] for e in notebook(d, 'mj', other, scope='group')):
        raise Failed(f'épingle privée de {role} lue par {other}')
    return f"« {PIN[0]} » posée sur la baie par {role}, dans son carnet ({mine[0]['pin']['x']:.2f}, {mine[0]['pin']['y']:.2f}), privée"


def check_world_secrets(d):
    """Secrets (MO-12) : dans tout ce que joueurs et télé ont reçu pendant le passage (atlas et voyages relus à chaque
    étape, trames `state.updated` gardées par la table), ni le repaire des naufrageurs ni le nord inconnu (la ruine,
    absente avant d'être entendue, est vérifiée par carte-monde-depart) ; le MJ, lui, voit tout. `travel.updated` porte
    la vue joueur de `GET /travel`, `world_map.changed` un signal vide : ni l'un ni l'autre n'est gardé."""
    g = d.games['mj']
    for role in g['players']:
        world_view(d, role)
        travel_seen(d, role)
    world_view(d, 'télé', view='tv')
    received = [json.dumps(view, ensure_ascii=False) for view in g.get('world_seen') or []]
    for role in g['players']:
        received += [json.dumps(e, ensure_ascii=False) for e in d.events('mj', role)
                     if e.get('type') == 'state.updated']
    leaks = sorted({word for text in received for word in SECRET_PLACES if word in text})
    if leaks:
        raise Failed(f"lieu secret envoyé à un joueur ou à la télé : {', '.join(leaks)}")
    full = json.dumps(world_view(d, g['gm']), ensure_ascii=False)
    if LAIR not in full:  # le MJ voit tout
        raise Failed('le MJ ne voit pas le repaire des naufrageurs')
    return f"{len(received)} vues et trames des joueurs et de la télé sans lieu secret ; le MJ voit le repaire"


def check_tavern_ambiance(d):
    """Pupitre d'ambiance, lot 5 (§13, PA-8, PA-9) : le MJ humain choisit « Taverne animée » et la verrouille ; un
    changement de mode ne la change plus ; libérée, l'ambiance suit de nouveau la partie (mode d'origine rendu)."""
    g = d.games['mj']

    def heard():
        return d.table('mj', g['players'][0], 'GET', '/state').get('ambiance') or {}
    mode = d.table('mj', g['gm'], 'GET', '/state').get('mode') or 'narration'
    d.gm_write('mj', 'POST', '/ambiance/audio', {'ambiance': 'taverne', 'locked': True})
    d.gm_write('mj', 'POST', '/mode', {'mode': 'exploration' if mode != 'exploration' else 'narration'})
    locked = heard()
    if (locked.get('ambiance'), locked.get('locked')) != ('taverne', True):
        raise Failed(f"ambiance verrouillée changée par le mode : {json.dumps(locked, ensure_ascii=False)[:200]}")
    d.gm_write('mj', 'POST', '/ambiance/audio', {'locked': False})
    d.gm_write('mj', 'POST', '/mode', {'mode': mode})
    after = heard()
    if after.get('locked') or after.get('ambiance') != mode:
        raise Failed(f"ambiance libérée qui ne suit plus le mode {mode} : {json.dumps(after, ensure_ascii=False)[:200]}")
    return f"taverne animée choisie et verrouillée par le MJ, gardée pendant un changement de mode, puis libérée ({mode})"


def check_combat_ambiance(d):
    """Pupitre d'ambiance, lot 2 (§13) : la musique du combat pendant l'embuscade, l'exploration à la fin du combat."""
    g = d.games['mj']

    def heard():
        return (d.table('mj', g['players'][0], 'GET', '/state').get('ambiance') or {}).get('ambiance')
    during = heard()
    if during != 'combat':
        raise Failed(f"ambiance « {during} » pendant le combat, au lieu de combat")
    d.gm_write('mj', 'POST', '/combat/end', {})
    after = heard()
    if after != 'exploration':
        raise Failed(f"ambiance « {after} » après la fin du combat, au lieu d'exploration")
    return "musique de combat pendant l'embuscade, ambiance d'exploration à la fin du combat"


# ------------------------------------------------------------------------------------------------ musique générée
# CDC « Musique générée en local », lot 4 : la veille, le créateur fait générer un morceau pour la scène du phare (la
# bibliothèque libre n'a pas de complainte elfique), l'écoute et le garde ; en partie, sa nouvelle demande attend la
# fin de la partie (MG-3) et le pupitre joue le morceau gardé en boucle. Pile locale : PC de calcul simulé
# (recette/support/pc_calcul.py) ; en préprod, la génération dépend du vrai PC : sans lui, étapes à cocher à la main.
MUSIC_ASK = {'description': 'complainte elfique mélancolique', 'style': 'harpe celtique, brume marine, lent',
             'scene_id': 'scene/le-phare', 'versions': 2}
MUSIC_SECONDS = (120, 160)  # MG-8 : boucles de 2 à 3 min, 160 s au plus sous le plafond des assets
MUSIC_WAIT = 240  # 2 versions sur le PC simulé, file reprise au plus une minute après une partie (rpg-media)
MUSIC_IDLE = 60  # une génération faite pendant une partie arriverait bien avant (rpg-media relit le hub toutes les 30 s)
MUSIC_SEAM_DB = 3.0  # écart de niveau admis à la jointure (le serveur en admet 6 ; mesuré : moins de 1,5 dB)
MUSIC_FLOOR_DB = -40.0  # niveau minimal de part et d'autre de la jointure, en dBFS : pas de silence aux bords


def music_path(d, suffix=''):
    return f"/api/v1/universes/{d.slugs['mj']}/music{suffix}"


def music_tracks(d, request_id, rejected=False):
    found = d.call('mj', 'GET', 'codex', music_path(d, '?include_rejected=true' if rejected else ''),
                   what='bibliothèque musicale de l’univers')
    return [t for t in found['items'] if t['request_id'] == request_id]


def ask_music(d):
    """Demande du créateur dans le Studio ; PC de calcul absent ou file pleine sur cette pile : à cocher à la main."""
    status, value = d.team['mj'].api('POST', 'codex', music_path(d, '/requests'), MUSIC_ASK)
    if status == 202:
        d.note('morceau demandé', versions=MUSIC_ASK['versions'])
        return value
    # Seulement l'absence du PC de calcul (503 service_unavailable) ou la file pleine (409 conflict) : toute autre
    # réponse est une panne. Le codex rend aussi service_unavailable pour un refus de rpg-media (jeton) : la recette
    # locale, avec son PC simulé, l'attrape (recette/test_musique_generee.py).
    if (status, error_code(value)) in ((503, 'service_unavailable'), (409, 'conflict')) and not d.music_pc:
        raise Manual(f'génération refusée par cette pile ({error_code(value) or status}) : PC de calcul absent ou file '
                     'pleine ; demander, écouter et garder un morceau dans le Studio quand le PC est allumé')
    raise Failed(f'demande de morceau : HTTP {status}{reason(value)}')


def wav_frames(raw, what):
    """(fréquence, canaux, durée, échantillons 16 bits entrelacés) d'un WAV PCM, bibliothèque standard seulement."""
    import array
    import io
    import wave
    if not isinstance(raw, bytes):
        raise Failed(f'{what} : pas un fichier audio')
    with wave.open(io.BytesIO(raw)) as file:
        rate, channels, count = file.getframerate(), file.getnchannels(), file.getnframes()
        if file.getsampwidth() != 2:
            raise Failed(f'{what} : WAV de {file.getsampwidth() * 8} bits')
        return rate, channels, count / rate, array.array('h', file.readframes(count))


def loop_seam(raw, what):
    """Jointure de la boucle rejouée de la fin vers le début (MG-8) : niveau sur 0,5 s de part et d'autre (écart en dB)
    et saut du dernier au premier échantillon, rapporté au plus grand pas entre voisins dans la seconde qui l'entoure."""
    rate, channels, seconds, samples = wav_frames(raw, what)
    half = rate // 2 * channels
    tail, head = samples[-half:], samples[:half]
    mono = [sum(tail[i:i + channels]) / channels for i in range(0, len(tail), channels)] + \
        [sum(head[i:i + channels]) / channels for i in range(0, len(head), channels)]

    def level(part):
        return 20 * math.log10(max(math.sqrt(sum(x * x for x in part) / len(part)), 1e-9))
    middle = len(mono) // 2
    quietest = min(level(mono[:middle]), level(mono[middle:])) - 20 * math.log10(32768)
    if quietest < MUSIC_FLOOR_DB:
        raise Failed(f'{what} : silence à la jointure ({quietest:.0f} dBFS)')
    steps = [abs(b - a) for i, (a, b) in enumerate(zip(mono, mono[1:])) if i != middle - 1]
    return seconds, abs(level(mono[:middle]) - level(mono[middle:])), abs(mono[middle] - mono[middle - 1]) / (max(steps) or 1)


def setup_music(d):
    """Univers de la partie au MJ humain, semé sur la pile locale ; aucune partie encore en cours (MG-3)."""
    status, _ = d.team['mj'].api('GET', 'codex', f"/api/v1/universes/{d.slugs['mj']}")
    if status == 404:
        preprod.seed_universe(d.team['mj'], d.slugs['mj'], d.demo)
    d.games['musique'] = {}


def check_music_listen(d):
    """Critères 1 et 2 (MG-5, MG-6, MG-10) : 2 versions « à écouter » arrivent ; le créateur les écoute (WAV de 2 à
    3 min), garde la deuxième, l'autre est rejetée et sort de la bibliothèque de l'univers."""
    asked = ask_music(d)
    try:
        tracks = d.wait('versions du morceau demandé', lambda: (lambda t: t if len(t) == MUSIC_ASK['versions'] else None)(
            music_tracks(d, asked['id'])), timeout=MUSIC_WAIT if d.music_pc else 30, every=3)
    except Failed as error:
        if d.music_pc or 'rien après' not in str(error):  # une erreur HTTP de la bibliothèque reste une panne
            raise
        raise Manual('versions pas encore générées (génération par lot, jamais pendant une partie) : les écouter et en '
                     'garder une dans le Studio le lendemain') from None
    for track in tracks:
        if track['status'] != 'to_review' or not (track.get('license') or {}).get('license') or not track.get('model'):
            raise Failed(f"version {track['version']} : {track['status']}, licence {track.get('license')}")
        rate, channels, seconds, _ = wav_frames(d.call('mj', 'GET', 'codex', music_path(d, f"/{track['id'].split('/', 1)[1]}/file"),
                                                       what='écoute d’une version'), f"version {track['version']}")
        if not MUSIC_SECONDS[0] <= seconds <= MUSIC_SECONDS[1]:
            raise Failed(f"version {track['version']} : {seconds:.0f} s au lieu de 2 à 3 min")
    kept = next(t for t in tracks if t['version'] == 2)
    d.call('mj', 'POST', 'codex', music_path(d, f"/{kept['id'].split('/', 1)[1]}/decision"),
           {'expected_revision': kept['revision'], 'status': 'kept'}, what='version gardée')
    statuses = {t['version']: t['status'] for t in music_tracks(d, asked['id'], rejected=True)}
    if statuses != {1: 'rejected', 2: 'kept'}:
        raise Failed(f'après le choix du créateur : {statuses}')
    if [t['id'] for t in music_tracks(d, asked['id'])] != [kept['id']]:
        raise Failed('version rejetée encore dans la bibliothèque de l’univers')
    d.games['musique'] = {'kept': kept['id'], 'rejected': [t['id'] for t in tracks if t['id'] != kept['id']]}
    d.note('morceau gardé', version=2)
    return (f"2 versions « à écouter » ({kept['model']}, licence {kept['license']['license']}, {seconds:.0f} s) écoutées ; "
            'la deuxième gardée, la première rejetée et retirée de la bibliothèque de l’univers')


def check_music_during_game(d):
    """MG-3 : pendant la partie, le créateur redemande une version ; elle attend la fin de la partie, rien n'arrive.
    Pile locale : le journal du PC de calcul simulé prouve qu'aucune génération n'a même commencé."""
    before = len(d.music_pc()) if d.music_pc else 0
    asked = ask_music(d)
    d.sleep(MUSIC_IDLE)
    pending = [r for r in d.call('mj', 'GET', 'codex', music_path(d))['requests'] if r['id'] == asked['id']]
    if music_tracks(d, asked['id']) or not pending or pending[0]['status'] != 'pending':
        raise Failed(f'version générée pendant la partie : {pending}')
    if d.music_pc and len(d.music_pc()) != before:
        raise Failed(f'le PC de calcul a généré pendant la partie : {len(d.music_pc()) - before} appel(s)')
    return (f'autre version demandée pendant la partie : toujours en attente après {MUSIC_IDLE} s, aucun morceau '
            'généré' + (', aucun appel au PC de calcul' if d.music_pc else ''))


def check_music_console(d):
    """Critère 3 (§13) : le morceau gardé est proposé au pupitre, pas la version rejetée ; joué par le MJ, le joueur le
    reçoit et sa boucle se rejoint sans coupure ; puis l'ambiance revient au mode de la partie."""
    kept = (d.games.get('musique') or {}).get('kept')
    if not kept:
        if d.music_pc:
            raise Failed('aucun morceau gardé : l’étape musique-generee-ecoute a échoué')
        raise Manual('aucun morceau gardé sur cette pile : le choisir au pupitre (groupe « Musique de l’univers »)')
    g = d.games['mj']
    offered = d.table('mj', g['gm'], 'GET', '/ambiance/universe-music', what='musique de l’univers au pupitre')
    offered = {t['id']: t['status'] for t in offered.get('items', offered)}
    if offered.get(kept) != 'kept' or set(d.games['musique']['rejected']) & set(offered):
        raise Failed(f'pupitre : {offered}')
    mode = d.table('mj', g['gm'], 'GET', '/state').get('mode') or 'narration'
    d.gm_write('mj', 'POST', '/ambiance/audio', {'track': kept})
    player = g['players'][0]
    heard = d.table('mj', player, 'GET', '/state').get('ambiance') or {}
    if heard.get('track') != kept:
        raise Failed(f"le joueur n'entend pas le morceau gardé : {json.dumps(heard, ensure_ascii=False)[:200]}")
    raw = d.table('mj', player, 'GET', f'/ambiance/universe-music/{kept.removeprefix("music/")}', what='morceau relayé au joueur')
    seconds, jump, step = loop_seam(raw, 'morceau gardé')
    if jump > MUSIC_SEAM_DB or step > 1:
        raise Failed(f'jointure de la boucle : écart {jump:.1f} dB, saut {step:.2f} fois le plus grand pas voisin')
    d.gm_write('mj', 'POST', '/mode', {'mode': 'exploration' if mode != 'exploration' else 'narration'})
    d.gm_write('mj', 'POST', '/mode', {'mode': mode})
    return (f'morceau gardé proposé au pupitre (sans la version rejetée), joué par le MJ et relayé au joueur : boucle de '
            f'{seconds:.0f} s, jointure à {jump:.1f} dB, saut {step:.2f} fois le plus grand pas voisin ; ambiance '
            f'rendue au mode {mode}')


# ------------------------------------------------------------------------------------------------ rôle observateur
def setup_observers(d):
    """Partie de l'hôte au MJ humain dans son univers, ouverte au salon et pas encore démarrée : les observateurs sont
    invités avant la séance, seul moment où un joueur peut s'y opposer (CDC Rôle observateur, OB-5)."""
    d.games['obs'] = d.open_game('hote', 'human', ['joueur1', 'joueur2'], d.slugs['ia'])
    d.games['obs']['observers'] = {}


def obs_ready(d, admitted=True):
    g = d.games['obs']
    if admitted and 'admitted' not in g['observers']:
        raise Failed('aucun observateur admis : l’étape observateur-invitation a échoué')
    return g


def host_observers(d, method='GET', suffix='', body=None, accepted=(200, 201), what=None):
    """Liste ou geste de l'hôte sur les observateurs de la partie (navigateur du hub : cookie et CSRF)."""
    status, value = d.team['hote'].browser(method, f"/api/v1/games/{d.games['obs']['session']}/observers{suffix}", body)
    if status not in accepted:
        raise Failed(f'{what or "observateurs de l’hôte"} : HTTP {status}{reason(value)}')
    return value


def observing(nav, place):
    """Place de l'observateur vue de son compte (`GET /observing`), None si elle n'y est plus."""
    status, value = nav.call('hub', 'GET', '/api/v1/observing')
    expect(status, (200,), f'places d’observateur de {nav.username}')
    return next((i for i in value.get('items') or [] if i.get('id') == place), None)


def check_observer_invite(d):
    """OB-3 à OB-7, OB-12 : l'hôte invite deux comptes du hub par code ; les joueurs les voient au salon ; joueur2
    s'oppose à l'un, anonymement ; une 6ᵉ invitation est refusée ; au début de la séance, seul l'autre est admis."""
    g = d.games['obs']
    navs = {role: d.navigateur(role).login() for role in ('observateur1', 'observateur2')}
    places = {}
    for role, nav in navs.items():
        invited = host_observers(d, 'POST', what='invitation d’un observateur')
        if invited.get('status') != 'invited' or not invited.get('code') or '/observe/' not in invited.get('invite_url', ''):
            raise Failed(f'invitation sans code ni lien : statut {invited.get("status")}, clés {sorted(invited)}')
        status, value = nav.call('hub', 'POST', '/api/v1/observe', {'code': invited['code']})
        expect(status, (200,), f'{role} accepte l’invitation{reason(value)}')
        places[role] = invited['id']
    g['observers'] = {'navs': navs, 'places': places}
    names = {role: nav.username for role, nav in navs.items()}
    seen = d.call('joueur1', 'GET', 'hub', f"/api/v1/games/{g['session']}/observers", what='observateurs vus par joueur1')
    listed = {i.get('username'): i for i in seen.get('items') or []}
    if set(names.values()) - set(listed) or not all(listed[n].get('can_oppose') for n in names.values()):
        raise Failed(f'joueur1 n’est pas prévenu des deux observateurs : {json.dumps(seen, ensure_ascii=False)[:200]}')
    opposed = d.team['joueur2'].browser('POST', f"/api/v1/games/{g['session']}/observers/"
                                                f"{places['observateur2'].split('/')[-1]}/opposition")
    expect(opposed[0], (200,), 'opposition de joueur2')
    host = host_observers(d)
    statuses = {i['id']: i.get('status') for i in host.get('items') or []}
    if statuses.get(places['observateur2']) != 'refused' or statuses.get(places['observateur1']) != 'invited':
        raise Failed(f'après l’opposition, statuts vus par l’hôte : {statuses}')
    opponent = d.team['joueur2']
    for what, value in (('liste de l’hôte', host), ('liste de joueur1', d.call('joueur1', 'GET', 'hub', f"/api/v1/games/"
                        f"{g['session']}/observers")), ('place de l’observateur refusé', observing(navs['observateur2'],
                                                                                                  places['observateur2']))):
        raw = json.dumps(value, ensure_ascii=False)
        if opponent.sub in raw or f'"{LOCAL_USERS["joueur2"]}"' in raw or f'"{PREPROD_USERS["joueur2"]}"' in raw:
            raise Failed(f'l’opposant est désigné dans la {what}')
    pending = []
    for _ in range(6):  # observateur1 et des invitations en attente jusqu'au plafond ; le refus ne compte plus
        status, value = d.team['hote'].browser('POST', f"/api/v1/games/{g['session']}/observers")
        if status != 201:
            break
        pending.append(value['id'])
    active = 1 + len(pending)
    if status != 409 or error_code(value) != 'observer_limit' or active != 5:
        raise Failed(f'{active + 1}ᵉ invitation : HTTP {status}{reason(value)} (409 observer_limit attendu à la 6ᵉ)')
    for place in pending:
        host_observers(d, 'DELETE', '/' + place.split('/')[-1], what='retrait d’une invitation en attente')
    d.start_game('obs', 'human')
    d.note('début de la séance observée')
    first, second = (observing(navs[r], places[r]) or {} for r in ('observateur1', 'observateur2'))
    if first.get('status') != 'admitted' or not first.get('table_url'):
        raise Failed(f"observateur1 non admis au début de la séance : {json.dumps(first, ensure_ascii=False)[:200]}")
    if second.get('status') != 'refused' or second.get('table_url'):
        raise Failed(f"observateur refusé encore admis : {json.dumps(second, ensure_ascii=False)[:200]}")
    g['observers']['admitted'] = first
    return ('deux observateurs invités par code et acceptés, vus par les joueurs au salon ; joueur2 s’oppose à l’un, '
            'jamais désigné ; 6ᵉ invitation refusée (409 observer_limit) ; au début de la séance, l’autre est admis')


def obs_state(d):
    return d.table('obs', 'hote', 'GET', '/state')


def snapshot(frames):
    found = next((f for f in frames if f.get('type') == 'state.snapshot'), None)
    if not found:
        raise Failed(f"WebSocket sans instantané : {[f.get('type') for f in frames][:10]}")
    payload = found.get('payload') or {}
    return payload.get('state') if isinstance(payload.get('state'), dict) else payload


def check_observer_view(d):
    """OB-1 : l'observateur admis entre à la table par la connexion unique et reçoit exactement l'état de la télé (même
    projection, même version) ; il reçoit en direct le chat public ; l'observateur refusé n'entre pas."""
    g = obs_ready(d)
    session, navs = g['session'], g['observers']['navs']
    d.present('obs')
    d.table('obs', 'hote', 'POST', '/prepare', {'operation_id': str(uuid4()), 'lang': 'fr'}, what='préparation de la table')
    d.gm_write('obs', 'PATCH', '/map', {'map': {'width': 20, 'height': 10}})
    for index, role in enumerate(g['players']):
        d.gm_write('obs', 'POST', '/tokens', {'source_ref': g['characters'][role], 'name': {'fr': role}, 'x': 2,
                                              'y': 3 + index, 'visibility': 'public'})
    status = navs['observateur2'].enter(session)
    refused = navs['observateur2'].call('table', 'GET', f'/api/v1/sessions/{session}/browser-context')[0]
    if refused == 200:
        raise Failed(f'observateur refusé admis à la table (connexion {status}, contexte {refused})')
    expect(navs['observateur1'].enter(session), (200,), 'connexion unique de l’observateur à la table')
    status, context = navs['observateur1'].call('table', 'GET', f'/api/v1/sessions/{session}/browser-context')
    if status != 200 or context.get('observer') is not True:
        raise Failed(f'contexte de l’observateur : HTTP {status}, observer={context.get("observer") if isinstance(context, dict) else None}')
    tv = d.tele()
    code, _ = tv.open()
    pairing = d.table('obs', 'hote', 'POST', '/tv-pairings', {'code': code}, accepted=(201,), what='appairage de la télé')
    screen = sock = None
    try:
        screen = Prise(tv.origin, f'/api/v1/sessions/{session}/ws', tv.cookie)
        sock = navs['observateur1'].socket(session)
        screen.send('resume', {'after_seq': 0, 'lang': 'fr', 'view': 'tv'})
        seen, shown = snapshot(sock.frames(3)), snapshot(screen.frames(3))
        if json.dumps(seen, sort_keys=True) != json.dumps(shown, sort_keys=True):
            differ = sorted(k for k in set(seen) | set(shown) if seen.get(k) != shown.get(k))
            raise Failed(f'l’observateur ne reçoit pas l’état de la télé : clés différentes {differ[:8]}')
        party = [navs['observateur1'].call('table', 'GET', f'/api/v1/sessions/{session}/party?view=tv')[1],
                 tv_get(tv, f'/api/v1/sessions/{session}/party?view=tv', 'groupe lu par la télé')]
        if party[0] != party[1]:
            raise Failed('le groupe lu par l’observateur diffère de celui de la télé')
        d.table('obs', 'joueur1', 'POST', '/chat', {'operation_id': str(uuid4()), 'text': OBS_PUBLIC},
                what='message public de joueur1')
        live = [f for f in sock.frames(3) if f.get('type') == 'chat.message']
        if not any(OBS_PUBLIC in json.dumps(f, ensure_ascii=False) for f in live):
            raise Failed('le message public de joueur1 n’arrive pas à l’observateur')
    finally:
        for opened in (sock, screen):
            if opened:
                opened.close()
        d.table('obs', 'hote', 'DELETE', f"/tv-pairings/{pairing['id'].split('/')[-1]}", accepted=(204,),
                what='détachement de la télé')
    return (f'observateur1 entre par la connexion unique (vue observateur) et reçoit l’état de la télé à l’identique '
            f'(version {seen.get("version")}) et le même groupe ; le chat public lui arrive en direct ; '
            f'l’observateur refusé n’entre pas (HTTP {refused}) ; télé détachée')


def check_observer_secrets(d):
    """OB-10 : notes du MJ, pion caché, jet secret du MJ et DD d'un jet demandé, messages privés, carnet privé et
    limites d'un joueur existent, mais l'observateur n'en reçoit rien : ni par la WebSocket rejouée depuis le début, ni
    par les lectures de la télé ; le carnet, le contexte et le journal de la séance lui sont fermés."""
    g = obs_ready(d)
    session, nav = g['session'], g['observers']['navs']['observateur1']
    d.gm_write('obs', 'PATCH', '/notes', {'notes': {'scenario': OBS_NOTE}})
    placed = d.gm_write('obs', 'POST', '/tokens', {'source_ref': 'codex:' + GWEN, 'name': {'fr': OBS_HIDDEN},
                                                   'x': 15, 'y': 5, 'visibility': 'public'})
    hidden = token_id(placed, 'codex:' + GWEN, d, 'obs')
    sock = nav.socket(session)
    try:  # témoin : public, le pion arrive à l'observateur ; seule sa visibilité le cache ensuite
        if hidden not in json.dumps(snapshot(sock.frames(3))):
            raise Failed('pion public absent chez l’observateur : le contrôle du pion caché ne prouverait rien')
    finally:
        sock.close()
    d.gm_write('obs', 'PATCH', f"/tokens/{hidden.split('/', 1)[1]}", {'visibility': 'gm'})
    hidden_at = max([0] + [e.get('seq', 0) for e in d.events('obs', 'hote')])  # rejeu antérieur : le pion était public
    d.table('obs', 'hote', 'POST', '/hidden-rolls', {'operation_id': str(uuid4()), 'kind': 'secret', 'expression': '1d20+4',
                                                     'label': 'Discrétion', 'reason': OBS_REASON, 'lang': 'fr'},
            what='jet secret du MJ')
    asked = d.table('obs', 'hote', 'POST', '/hidden-rolls', {
        'operation_id': str(uuid4()), 'kind': 'requested', 'expression': '1d20+2', 'difficulty': OBS_DC,
        'label': 'Perception', 'reason': OBS_REASON, 'target': g['characters']['joueur1'], 'lang': 'fr'}, what='jet demandé')
    d.table('obs', 'joueur1', 'POST', f"/hidden-rolls/{str(asked.get('hidden_roll_id')).split('/')[-1]}/roll",
            {'operation_id': str(uuid4())}, what='jet caché de joueur1')
    d.table('obs', 'joueur1', 'POST', '/chat', {'operation_id': str(uuid4()), 'text': OBS_WHISPER, 'to': 'gm'},
            what='message privé de joueur1 au MJ')
    d.table('obs', 'hote', 'POST', '/chat', {'operation_id': str(uuid4()), 'text': OBS_ANSWER,
                                             'to': g['characters']['joueur1']}, what='réponse privée du MJ')
    d.table('obs', 'joueur1', 'POST', '/notebook', {'operation_id': str(uuid4()), 'kind': 'note', 'title': 'Secret',
                                                    'content': OBS_NOTEBOOK}, what='note privée du carnet de joueur1')
    limits = f"/api/v1/me/campaigns/{g['campaign'].removeprefix('campaign/')}/limits"
    status, _ = d.team['joueur1'].browser('PUT', limits, {'items': [{'type': 'veil', 'text': OBS_LIMIT}]})
    expect(status, (200,), 'limites de joueur1 dans la campagne observée')
    gm_view = json.dumps(obs_state(d), ensure_ascii=False)
    mine = json.dumps(d.events('obs', 'joueur1'), ensure_ascii=False)
    if OBS_NOTE not in gm_view or hidden not in gm_view or OBS_ANSWER not in mine:
        raise Failed('notes, pion caché ou réponse privée absents chez leurs destinataires : le contrôle ne prouverait rien')
    markers = [OBS_NOTE, OBS_REASON, OBS_WHISPER, OBS_ANSWER, OBS_NOTEBOOK, OBS_LIMIT, *SECRETS]
    sock = nav.socket(session)
    try:
        frames = sock.frames(4)
    finally:
        sock.close()
    if not any(f.get('type') == 'state.snapshot' for f in frames):
        raise Failed('WebSocket de l’observateur sans instantané : le contrôle ne prouverait rien')
    after = [f for f in frames if not isinstance(f.get('seq'), int) or f['seq'] > hidden_at]
    if any(hidden in json.dumps(f) for f in after):
        raise Failed('pion caché par le MJ chez l’observateur (instantané ou trame postérieure)')
    reads = {f"WebSocket[{i}] {f.get('type')}": f for i, f in enumerate(frames)}
    for path in ('party?view=tv', 'media?view=tv', 'hidden-rolls?view=tv'):
        status, value = nav.call('table', 'GET', f'/api/v1/sessions/{session}/{path}')
        expect(status, (200,), f'lecture {path.split("?")[0]} de l’observateur')
        reads[path.split('?')[0]] = value
    for what, value in reads.items():
        raw = json.dumps(value, ensure_ascii=False)
        leaked = [m for m in markers if m in raw]
        if leaked or key_paths(value, GM_ONLY) or f'"difficulty": {OBS_DC}' in raw:
            raise Failed(f'secret chez l’observateur ({what}) : {len(leaked)} marqueur(s), clés {key_paths(value, GM_ONLY)[:4]}')
    closed = {'carnet': ('table', f'/api/v1/sessions/{session}/notebook'),
              'événements': ('table', f'/api/v1/sessions/{session}/events?after_seq=0'),
              'contexte': ('hub', f'/api/v1/sessions/{session}/context'),
              'limites': ('hub', f"/api/v1/campaigns/{g['campaign'].removeprefix('campaign/')}/limits/table")}
    for what, (service, path) in closed.items():
        status, value = nav.call(service, 'GET', path)
        if status not in (401, 403, 404) or any(m in json.dumps(value, ensure_ascii=False) for m in markers):
            raise Failed(f'{what} ouvert à l’observateur : HTTP {status}')
    rolls = sum(f.get('type', '').startswith('hidden_roll') for f in frames)
    return (f'pion vu public puis caché ; notes du MJ, jet secret, DD caché, messages privés, carnet privé et limites existent ; '
            f'l’observateur n’en reçoit rien ({len(frames)} trames rejouées, dont {rolls} de jets cachés réduits, et '
            f'3 lectures de la télé) ; carnet, événements, contexte et limites lui sont fermés')


def check_observer_actions(d):
    """OB-2 : l'observateur ne fait rien à la table : jet, dessin, carte X, chat de la table, déplacement de pion,
    message au MJ refusés par la WebSocket (forbidden, socket ouverte) et par REST (403) ; son jeton du hub n'ouvre rien."""
    g = obs_ready(d)
    session, nav = g['session'], g['observers']['navs']['observateur1']
    before = obs_state(d)
    token = next(iter(before.get('tokens') or {}), None)
    commands = {'roll.request': {'operation_id': str(uuid4()), 'expression': '1d20', 'visibility': 'public', 'reason': 'test'},
                'drawing.stroke': {'stroke_id': str(uuid4()), 'points': [[1, 1], [2, 2]]},
                'x_card.play': {'operation_id': str(uuid4())},
                'chat.send': {'operation_id': str(uuid4()), 'text': OBS_ACTION},
                'token.move': {'operation_id': str(uuid4()), 'expected_version': before['version'], 'token_id': token,
                               'x': 3, 'y': 3}}
    sock = nav.socket(session)
    try:
        sock.frames(2)
        sent = {sock.send(kind, payload): kind for kind, payload in commands.items()}
        answers = {f.get('request_id'): f for f in sock.frames(4) if f.get('request_id') in sent}
        if sock.closed is not None:
            raise Failed(f'la WebSocket de l’observateur s’est fermée ({sock.closed}) au lieu de refuser')
    finally:
        sock.close()
    allowed = [sent[r] for r, f in answers.items() if f.get('type') != 'error'
               or error_code(f.get('payload')) != 'forbidden']
    if allowed or len(answers) != len(sent):
        raise Failed(f'commandes de l’observateur non refusées : {allowed or sorted(set(sent.values()) - {sent[r] for r in answers})}')
    rest = {'chat': ('POST', '/chat', {'operation_id': str(uuid4()), 'text': OBS_ACTION}),
            'jet': ('POST', '/rolls', {'operation_id': str(uuid4()), 'expression': '1d20', 'visibility': 'public'}),
            'écran': ('PUT', '/screen', {'operation_id': str(uuid4()), 'expected_version': before['version'], 'mode': 'pause'}),
            'corriger': ('POST', '/corrections', {'operation_id': str(uuid4()), 'text': OBS_ACTION, 'lang': 'fr',
                                                  'character_ref': g['characters']['joueur1']}),
            'pointeur': ('POST', '/pointer', {'x': 1, 'y': 1})}
    # Témoin : son seul geste permis (le chat des observateurs) passe avec le même jeton CSRF ; un refus 403 des
    # écritures ci-dessous ne vient donc pas d'un CSRF manquant.
    status, value = nav.call('table', 'POST', f'/api/v1/sessions/{session}/observer-chat',
                             {'operation_id': str(uuid4()), 'text': OBS_CHAT})
    expect(status, (200, 201), f'chat des observateurs, témoin du jeton CSRF{reason(value)}')
    for what, (method, path, body) in rest.items():
        status, _ = nav.call('table', method, f'/api/v1/sessions/{session}{path}', body)
        if status != 403:
            raise Failed(f'{what} de l’observateur par REST : HTTP {status} (403 attendu)')
    status, _ = d.team['observateur1'].api('GET', 'table', f'/api/v1/sessions/{session}/hidden-rolls?view=tv')
    if status != 403:
        raise Failed(f'jeton de l’observateur accepté par la table : HTTP {status} (403 attendu)')
    after = json.dumps(d.events('obs', 'joueur1'), ensure_ascii=False)
    if OBS_ACTION in after or obs_state(d)['version'] != before['version']:
        raise Failed('une action refusée de l’observateur a changé la table')
    return (f'{len(commands)} commandes WebSocket refusées (forbidden, socket ouverte) : jet, dessin, carte X, chat, pion ; '
            f'{len(rest)} écritures REST refusées (403) ; son jeton en Bearer refusé ; table inchangée')


def check_observer_summary(d):
    """OB-11 : le résumé de la campagne reste fermé à l'observateur admis (403 summary_closed) tant que l'hôte ne le lui
    ouvre pas ; ouvert, il le lit ; refermé, il ne le lit plus."""
    g = obs_ready(d)
    nav, place = g['observers']['navs']['observateur1'], g['observers']['places']['observateur1']
    path, share = f"/api/v1/observing/{place.split('/')[-1]}/summary", f"/{place.split('/')[-1]}/summary"
    seen = []
    for opened in (None, True, False):
        if opened is not None:
            items = host_observers(d, 'PUT', share, {'open': opened}, what='résumé ouvert ou fermé par l’hôte')
            mine = next((i for i in items.get('items') or [] if i.get('id') == place), {})
            if mine.get('summary_access') is not opened:
                raise Failed(f"accès au résumé vu par l’hôte : {mine.get('summary_access')} ({opened} attendu)")
        status, value = nav.call('hub', 'GET', path)
        seen.append(status)
        if opened and (status != 200 or set(value) - {'session_ref', 'lang', 'text', 'created_at'}):
            raise Failed(f'résumé ouvert illisible par l’observateur : HTTP {status}{reason(value)}')
        if not opened and (status != 403 or error_code(value) != 'summary_closed'):
            raise Failed(f'résumé fermé lu par l’observateur : HTTP {status} (403 summary_closed attendu)')
        if opened:
            g['observers']['summary'] = value
            if any(m in json.dumps(value, ensure_ascii=False) for m in (*SECRETS, OBS_NOTE)):
                raise Failed('le résumé ouvert à l’observateur contient un secret du MJ')
    text = 'sans texte (partie au MJ humain : pas de mémoire du MJ IA)' if not g['observers']['summary'].get('text') else 'avec son texte'
    return f'résumé fermé (403), ouvert par l’hôte puis lu {text}, refermé (403) : {seen}'


def check_observer_chat(d):
    """OB-8, OB-9 : l'observateur écrit dans son chat ; pendant la séance ni joueur ni MJ ne le lisent (403
    observer_chat_closed) et rien n'en arrive dans leurs événements ; la séance terminée, joueur1 le lit, sans le compte
    de l'observateur, et l'observateur ne peut plus écrire."""
    g = obs_ready(d)
    session, nav = g['session'], g['observers']['navs']['observateur1']
    status, said = nav.call('table', 'POST', f'/api/v1/sessions/{session}/observer-chat',
                            {'operation_id': str(uuid4()), 'text': OBS_CHAT})
    expect(status, (200, 201), f'message de l’observateur{reason(said)}')
    status, mine = nav.call('table', 'GET', f'/api/v1/sessions/{session}/observer-chat')
    if status != 200 or OBS_CHAT not in json.dumps(mine, ensure_ascii=False):
        raise Failed(f'l’observateur ne relit pas son message : HTTP {status}')
    for role in ('joueur1', 'hote'):
        status, value = d.team[role].api('GET', 'table', f'/api/v1/sessions/{session}/observer-chat')
        if status != 403 or OBS_CHAT in json.dumps(value, ensure_ascii=False):
            raise Failed(f'chat des observateurs lu par {role} pendant la séance : HTTP {status}')
        if OBS_CHAT in json.dumps(d.events('obs', role), ensure_ascii=False):
            raise Failed(f'message de l’observateur dans les événements de {role}')
    lifecycle = d.table('obs', 'hote', 'GET', '/lifecycle', what='cycle de la séance')
    d.table('obs', 'hote', 'POST', '/end', {'operation_id': str(uuid4()), 'expected_version': lifecycle['version']},
            what='fin de la séance')
    d.note('fin de la séance observée')
    read = d.wait('chat des observateurs lisible par joueur1', lambda: (lambda s, v: v if s == 200 else None)(
        *d.team['joueur1'].api('GET', 'table', f'/api/v1/sessions/{session}/observer-chat')), timeout=10, every=1)
    lines = [i for i in read.get('items') or [] if OBS_CHAT in json.dumps(i, ensure_ascii=False)]
    if not lines or read.get('readable') is not True:
        raise Failed(f'séance terminée, joueur1 ne lit pas le chat des observateurs : {json.dumps(read, ensure_ascii=False)[:200]}')
    if 'actor_sub' in all_keys(lines) or d.team['observateur1'].sub in json.dumps(read):
        raise Failed('le compte de l’observateur est donné aux joueurs')
    status, _ = nav.call('table', 'POST', f'/api/v1/sessions/{session}/observer-chat', {'operation_id': str(uuid4()),
                                                                                       'text': OBS_CHAT + ' (après)'})
    if status != 409:
        raise Failed(f'l’observateur écrit après la fin de la séance : HTTP {status} (409 attendu)')
    return ('message de l’observateur refusé à joueur1 et au MJ pendant la séance (403), absent de leurs événements ; '
            'séance terminée, joueur1 le lit sans le compte de l’observateur ; plus d’écriture (409)')


def check_observer_removal(d):
    """OB-6 : l'hôte retire l'observateur admis : sa place disparaît et la table le refuse ; le refus de l'autre reste
    définitif (409 observer_refused)."""
    g = obs_ready(d)
    nav, places = g['observers']['navs']['observateur1'], g['observers']['places']
    before = nav.call('table', 'GET', f"/api/v1/sessions/{g['session']}/browser-context")[0]
    if before != 200:
        raise Failed(f'observateur admis refusé par la table avant son retrait (HTTP {before}) : le retrait ne prouverait rien')
    host_observers(d, 'DELETE', '/' + places['observateur1'].split('/')[-1], what='retrait de l’observateur')
    if observing(nav, places['observateur1']):
        raise Failed('place de l’observateur retiré encore listée sur son compte')
    table = nav.call('table', 'GET', f"/api/v1/sessions/{g['session']}/browser-context")[0]
    if table == 200:
        raise Failed('observateur retiré encore admis à la table')
    status, value = d.team['hote'].browser('DELETE', f"/api/v1/games/{g['session']}/observers/"
                                                     f"{places['observateur2'].split('/')[-1]}")
    if status != 409 or error_code(value) != 'observer_refused':
        raise Failed(f'refus d’un joueur effacé par l’hôte : HTTP {status} (409 observer_refused attendu)')
    return f'observateur retiré : plus de place, table refusée (HTTP {table}) ; refus de l’autre gardé (409)'


# ---- chat vocal (CDC Chat vocal, lot 5) ----
# Le son passe de navigateur à navigateur (WebRTC) : la démo vérifie ce qui passe par la table (entrée, signalisation à
# son seul destinataire, coupure par le MJ, repli à l'écrit, retranscription pour le MJ IA). Le son lui-même, le délai,
# l'échange privé et la baisse de la musique : recette/test_chat_vocal.py (vrais navigateurs), et l'écoute de Julien.
VOICE_SDP = 'v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=recette\r\nt=0 0\r\n'


def voice_command(sock, kind, payload, what, refused=None):
    """Commande du chat vocal : (événements reçus avant la réponse, réponse `ack`) ; Failed sur une erreur. Avec
    `refused`, le refus attendu (code d'erreur) : Failed si la table accepte ou refuse autrement."""
    rid, seen = sock.send(kind, payload), []
    end = time.monotonic() + 10
    while time.monotonic() < end:
        for frame in sock.frames(0.5):
            if frame.get('request_id') == rid and frame.get('type') in ('ack', 'error'):
                code = error_code(frame.get('payload')) if frame['type'] == 'error' else None
                if code != refused:
                    raise Failed(f"{what} : {code or 'accepté'}" + (f' ({refused} attendu)' if refused else ''))
                return seen, frame
            seen.append(frame)
    raise Failed(f'{what} : pas de réponse de la table en 10 s')


def voice_seen(sock, kind, probe, what, seconds=5.0):
    """Premier événement `kind` reçu par cet écran qui vérifie `probe`, ou Failed."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for frame in sock.frames(0.5):
            if frame.get('type') == kind and probe(frame.get('payload') or {}):
                return frame['payload']
    raise Failed(f'{what} : aucun {kind} en {seconds:g} s')


def voice_ready(d):
    g = d.games['mj']
    if 'voice' not in g:
        raise Failed('chat vocal non ouvert : l’étape chat-vocal-salle a échoué')
    return g, g['voice']


def check_voice_room(d):
    """CV-1, CV-2, CV-11 : deux joueurs à distance, le MJ et la télé du salon entrent dans le chat vocal ; chacun reçoit
    ses propres identifiants du relais (signés, sans le secret) ; la table annonce quatre participants, la télé comptée
    pour un, sans compte ; une offre de joueur1 au MJ n'arrive qu'au MJ, jamais à joueur2 ni à la télé."""
    g = d.games['mj']
    session, socks, joined = g['session'], {}, {}
    tv = d.tele()
    code, _ = tv.open()
    pairing = d.table('mj', g['gm'], 'POST', '/tv-pairings', {'code': code}, accepted=(201,), what='appairage de la télé')
    try:
        for role in ('mj', 'joueur1', 'joueur2'):
            nav = d.navigateur(role).login()
            expect(nav.enter(session), (200,), f'connexion unique de {role} à la table')
            if not nav.join(session):
                raise Failed(f'{role} : « Rejoindre la session » sans présence à la partie')
            try:
                socks[role] = nav.socket(session)
            except Failed as error:
                raise Failed(f'{role} : {error}') from None
        socks['tele'] = Prise(tv.origin, f'/api/v1/sessions/{session}/ws', tv.cookie)
        socks['tele'].send('resume', {'after_seq': 0, 'lang': 'fr', 'view': 'tv'})
        for role, sock in socks.items():
            sock.frames(1)
            seen, ack = voice_command(sock, 'voice.join', {}, f'{role} entre dans le chat vocal')
            entry = next((f['payload'] for f in seen if f.get('type') == 'voice.joined'), None)
            if not entry or entry.get('peer_id') != (ack.get('payload') or {}).get('peer_id'):
                raise Failed(f'{role} : pas de voice.joined à son entrée')
            joined[role] = entry
        relays = 0
        for role, entry in joined.items():
            for server in entry.get('ice_servers') or []:
                urls = server.get('urls') or []
                if not urls or any(not str(u).startswith('turn:') for u in urls):
                    raise Failed(f'relais remis à {role} hors `turn:` : {urls}')
                if str(server.get('username', '')).split(':')[-1] != entry['peer_id'] or not server.get('credential'):
                    raise Failed(f'identifiants du relais de {role} non signés pour son écran')
                relays += 1
            if 'secret' in json.dumps(entry).lower():
                raise Failed(f'{role} reçoit un secret du relais')
        peers = joined['tele'].get('peers') or []  # la télé entre la dernière : la liste complète
        kinds = sorted(p.get('kind') for p in peers)
        if kinds != ['gm', 'player', 'player', 'tv'] or any(p.get('subject') for p in peers if p.get('kind') == 'tv'):
            raise Failed(f'participants annoncés : {kinds}')
        for sock in socks.values():
            sock.frames(1)
        socks['joueur1'].send('voice.signal', {'to': joined['mj']['peer_id'], 'kind': 'offer', 'sdp': VOICE_SDP})
        got = voice_seen(socks['mj'], 'voice.signal', lambda p: p.get('kind') == 'offer', 'offre de joueur1 au MJ')
        if got.get('from') != joined['joueur1']['peer_id'] or got.get('sdp') != VOICE_SDP:
            raise Failed('offre reçue par le MJ sans le bon expéditeur ou altérée')
        for role in ('joueur2', 'tele'):
            if [f for f in socks[role].frames(2) if f.get('type') == 'voice.signal']:
                raise Failed(f'{role} reçoit la signalisation adressée au MJ')
    except BaseException:  # toute erreur (Failed, réseau, réponse inattendue) : rien ne reste rattaché à la partie
        for sock in socks.values():
            sock.close()
        try:
            d.table('mj', g['gm'], 'DELETE', f"/tv-pairings/{pairing['id'].split('/')[-1]}", accepted=(204,),
                    what='détachement de la télé')
        except (Failed, OSError):  # l'erreur d'origine reste celle qui est rapportée
            pass
        raise
    g['voice'] = {'socks': socks, 'peers': joined, 'pairing': pairing['id']}
    return (f'joueur1, joueur2, le MJ et la télé du salon entrent (4 participants annoncés, la télé sans compte) ; '
            f'{relays} identifiants de relais signés, un par écran, sans secret' if relays else
            'joueur1, joueur2, le MJ et la télé du salon entrent (4 participants annoncés, la télé sans compte) ; '
            'pas de relais configuré ici (connexions directes)') + (
        ' ; l’offre de joueur1 n’arrive qu’au MJ, ni à joueur2 ni à la télé. Son, délai et échange privé : '
        'recette/test_chat_vocal.py et l’étape à l’écoute')


def check_voice_mute(d):
    """CV-3 : le MJ coupe le micro de joueur2 ; tous les écrans le voient ; un joueur ne coupe personne (403) ;
    le MJ lui rend la parole."""
    g, voice = voice_ready(d)
    socks, peers = voice['socks'], voice['peers']
    target = peers['joueur2']['peer_id']
    voice_command(socks['joueur1'], 'voice.mute', {'peer_id': target, 'muted': True}, 'joueur1 coupe joueur2',
                  refused='forbidden')
    voice_command(socks['mj'], 'voice.mute', {'peer_id': target, 'muted': True}, 'le MJ coupe joueur2')
    try:
        for role in ('joueur1', 'joueur2', 'tele'):
            voice_seen(socks[role], 'voice.peers', lambda p: any(x.get('peer_id') == target and x.get('muted') is True
                                                                  for x in p.get('peers') or []), f'coupure vue par {role}')
    finally:  # la coupure est tenue par compte : jamais laissée à joueur2 pour la suite de la partie
        voice_command(socks['mj'], 'voice.mute', {'peer_id': target, 'muted': False}, 'le MJ rend la parole à joueur2')
    voice_seen(socks['joueur2'], 'voice.peers', lambda p: any(x.get('peer_id') == target and x.get('muted') is False
                                                              for x in p.get('peers') or []), 'parole rendue')
    return ('le MJ coupe le micro de joueur2 : joueur1, joueur2 et la télé le voient ; joueur1 ne peut couper personne '
            '(forbidden) ; parole rendue')


def check_voice_fallback(d):
    """CV-13 : la connexion de joueur1 est trop faible ; la table l'annonce aux autres, qui ferment leur connexion vers
    lui ; il continue à l'écrit et le MJ reçoit son message ; reconnecté, il revient à `ok`. Puis chacun sort."""
    g, voice = voice_ready(d)
    socks, peers = voice['socks'], voice['peers']
    me = peers['joueur1']['peer_id']
    try:
        voice_command(socks['joueur1'], 'voice.quality', {'state': 'weak'}, 'connexion trop faible de joueur1')
        for role in ('mj', 'joueur2', 'tele'):
            voice_seen(socks[role], 'voice.peers', lambda p: any(x.get('peer_id') == me and x.get('quality') == 'weak'
                                                                  for x in p.get('peers') or []), f'repli vu par {role}')
        d.table('mj', 'joueur1', 'POST', '/chat', {'operation_id': str(uuid4()), 'text': 'Je continue par écrit.'},
                what='message écrit de joueur1')
        voice_seen(socks['mj'], 'chat.message', lambda p: p.get('text') == 'Je continue par écrit.', 'message reçu par le MJ')
        voice_command(socks['joueur1'], 'voice.leave', {}, 'joueur1 quitte le chat vocal')
        seen, _ = voice_command(socks['joueur1'], 'voice.join', {}, 'joueur1 se reconnecte')
        back = next((f['payload'] for f in seen if f.get('type') == 'voice.joined'), {})
        if not back.get('peer_id') or back['peer_id'] == me:
            raise Failed('reconnexion de joueur1 sans nouveau pair')
        voice_seen(socks['mj'], 'voice.peers', lambda p: any(x.get('peer_id') == back['peer_id'] and x.get('quality') == 'ok'
                                                              for x in p.get('peers') or [])
                   and not any(x.get('peer_id') == me for x in p.get('peers') or []), 'joueur1 reconnecté vu par le MJ')
    finally:
        for sock in voice['socks'].values():
            sock.close()
        d.table('mj', g['gm'], 'DELETE', f"/tv-pairings/{voice['pairing'].split('/')[-1]}", accepted=(204,),
                what='détachement de la télé')
    return ('joueur1 annonce une connexion trop faible : le MJ, joueur2 et la télé le voient suivre à l’écrit ; son '
            'message écrit arrive au MJ ; reconnecté, le MJ le voit sous un nouveau pair à l’état ok')


def check_voice_listen(d):
    """CV-1, CV-5, CV-8, §7 : le son lui-même ne passe pas par la table ; seule une écoute le juge."""
    raise Manual('à l’écoute sur deux téléphones et la télé : délai, « Parler au MJ » entendu du seul MJ, musique qui '
                 'baisse quand un joueur parle (mesurés sur la pile locale par recette/test_chat_vocal.py)')


def check_voice_ai(d):
    """CV-10, CV-12 : avec le MJ IA, ce que joueur1 dit en privé est retranscrit en message privé écrit au MJ, marqué
    « dit à la voix », jamais reçu par joueur2 ; la même opération rejouée rend le même message. Sans PC de calcul ni
    secours (préprod), la table répond 503 transcription_unavailable : à vérifier à la main."""
    g = d.games['ia']
    operation = str(uuid4())
    body = {'operation_id': operation, 'lang': 'fr', 'audio': base64.b64encode(wav(1.5)).decode()}
    path = f"/api/v1/sessions/{g['session']}/voice/transcriptions"
    status, value = d.team['joueur1'].api('POST', 'table', path, body)
    # Préprod : le vrai Whisper. Sans PC de calcul ni secours, 503 ; le son de la démo est un bip, pas une voix : 422
    # transcription_empty. Seule une vraie phrase, dite à la table, le vérifie alors.
    if (status, error_code(value)) in ((503, 'transcription_unavailable'), (422, 'transcription_empty')):
        raise Manual(f'retranscription : {error_code(value)} sur cette pile ; dire « je fouille discrètement la poche '
                     'du garde » au MJ IA en maintenant « Parler au MJ », puis lire le message privé côté MJ')
    if status != 200:
        raise Failed(f'retranscription : HTTP {status}{reason(value)}')
    again = d.call('joueur1', 'POST', 'table', path, body, what='même opération rejouée')
    if again.get('event_id') != value.get('event_id'):
        raise Failed('la même opération rejouée donne un autre message')
    mine = [e for e in d.events('ia', 'joueur1') if e.get('event_id') == value.get('event_id')]
    payload = mine[0].get('payload') if mine else {}
    if not payload or payload.get('to') != 'gm' or payload.get('spoken') is not True or not payload.get('text'):
        raise Failed(f'message retranscrit absent ou mal adressé chez joueur1 : {json.dumps(payload, ensure_ascii=False)[:200]}')
    if any(e.get('event_id') == value['event_id'] for e in d.events('ia', 'joueur2')):
        raise Failed('joueur2 reçoit le message privé dit à la voix par joueur1')
    if 'audio' in json.dumps(payload):
        raise Failed('le message garde l’audio')
    return (f'retranscrit en message privé au MJ, marqué « dit à la voix » ({len(payload["text"])} caractères), '
            'jamais chez joueur2 ; opération rejouée sans nouvelle retranscription ; aucun audio gardé')


# ---- saisie vocale (CDC Saisie vocale avec Whisper, lot 4) ----
# La démo relaie une phrase par la route de la table, comme le bouton micro (contrat rpg-table docs/saisie-vocale.md).
# Le son de la démo est un bip, pas une voix : en préprod, le vrai Whisper n'y entend pas « Corentin », seule une vraie
# phrase dite à la table le vérifie. Sur la pile locale, le PC de calcul simulé fait tourner le vrai serveur GPU avec un
# Whisper simulé (modèle « (simulé) »). L'écran (vérifier, corriger, avertissement), la carte saturée et l'absence de
# fichier audio : recette/test_saisie_vocale.py (vrai navigateur).
DICTATED = 'Corentin'
AUDIO_B64 = re.compile(r'UklGR|T2dnUw|GkXfo|data:audio')


def check_dictation_name(d):
    """SV-1, SV-4, SV-8 : joueur1, qui a noté Corentin dans son carnet, dicte sa phrase ; elle revient en moins de 2 s
    avec « Corentin » bien orthographié, sans audio gardé dans les événements de la partie."""
    g = d.games['ia']
    d.present('ia')
    d.table('ia', 'joueur1', 'POST', '/notebook', {'operation_id': str(uuid4()), 'kind': 'npc', 'title': DICTATED,
                                                   'content': 'Le contrebandier de la taverne.', 'visibility': 'private'},
            what='Corentin noté dans le carnet de joueur1')
    for _ in range(2):  # une deuxième phrase si la première a traîné : la machine est partagée
        begin = d.clock()
        status, value = d.team['joueur1'].api('POST', 'table', f"/api/v1/sessions/{g['session']}/transcription",
                                              {'lang': 'fr', 'audio': base64.b64encode(wav(1.5)).decode()})
        seconds = d.clock() - begin
        if status != 200 or seconds < 2.0:
            break
    if status == 503 and d.music_pc:  # pile locale : le PC de calcul simulé est là, une panne est un échec
        raise Failed(f'dictée : HTTP 503{reason(value)} avec le PC de calcul simulé')
    if status == 503:
        raise Manual(f'dictée : {error_code(value)} sur cette pile ; maintenir « Maintenir pour parler » et dire « je '
                     'demande au tavernier s’il a vu passer Corentin », puis lire la phrase avant l’envoi')
    if status != 200:
        raise Failed(f'dictée : HTTP {status}{reason(value)}')
    text, simulated = value.get('text') or '', '(simulé)' in str(value.get('model'))
    if value.get('external') is not False:
        raise Failed(f"dictée partie à l'extérieur sans accord : {value.get('provider')}")
    if not simulated:  # vrai Whisper sur un bip : rien entendu, ou son invite (le vocabulaire) recopiée
        raise Manual(f'le vrai Whisper ({value.get("model")}) n’entend pas de voix dans le bip de la démo ; dire la '
                     'phrase avec « Corentin » à la table, en maintenant le bouton micro')
    if DICTATED not in text:
        raise Failed(f'« {DICTATED} » mal orthographié ou absent : « {text[:120]} » (vocabulaire du joueur)')
    if seconds >= 2.0:
        raise Failed(f'phrase revenue en {seconds:.2f} s (une à deux secondes attendues)')
    if AUDIO_B64.search(json.dumps(d.events('ia', 'joueur1'))):
        raise Failed('un audio est gardé dans les événements de la partie')
    g['dictated'] = text
    return f'« {text} » en {seconds:.2f} s ({value.get("provider")}, {value.get("model")}), rien à l’extérieur ; aucun audio gardé'


def check_dictation_ai(d):
    """SV-1, SV-7 : la phrase vérifiée et corrigée part au MJ IA comme un texte tapé (même route, mêmes champs) ; son tour
    aboutit."""
    g = d.games['ia']
    if 'dictated' not in g:
        raise Manual('pas de phrase dictée sur cette pile (étape saisie-vocale-nom-propre) : la corriger puis « Agir avec '
                     'le MJ IA » à la table')
    text = g['dictated'] + ' Discrètement.'
    status, texts = ai_action(d, 'joueur1', text)
    if status != 'completed':
        raise Failed(f'tour du MJ IA {status}')
    return f'« {text} » reçu par le MJ IA comme une action écrite, tour abouti ({len(texts)} narration(s))'


def check_dictation_fallback(d):
    """SV-5 : seule la table ouvre le secours payant, après l'accord du joueur pour la séance ; un écran contourné ne
    l'ouvre pas. La bascule sur carte saturée, avec l'avertissement : recette/test_saisie_vocale.py. Joué sur la partie
    au MJ humain : la table garde un refus pour toute la séance, et l'avertissement doit encore apparaître à la partie
    au MJ IA, où se fait `saisie-vocale-ecoute`."""
    g = d.games['mj']
    path = f"/api/v1/sessions/{g['session']}/transcription"
    status, value = d.team['joueur2'].api('POST', 'table', path, {'lang': 'fr', 'external_consent': True,
                                                                   'audio': base64.b64encode(wav(1.0)).decode()})
    if status != 422:
        raise Failed(f'accord glissé dans la dictée par l’écran : HTTP {status} (422 attendu)')
    answers = []
    try:
        for role, answer in (('joueur2', False), ('joueur1', True), ('joueur1', False)):
            answers.append(d.call(role, 'PUT', 'table', path + '/consent', {'external': answer}, what=f'réponse de {role}'))
    finally:  # jamais un accord au secours payant laissé derrière la démo
        if len(answers) < 3:
            d.team['joueur1'].api('PUT', 'table', path + '/consent', {'external': False})
    if answers != [{'external': False}, {'external': True}, {'external': False}]:
        raise Failed(f'accord mal gardé : {answers}')
    status, _ = d.team['joueur2'].api('PUT', 'table', path + '/consent', {'external': 'oui'})
    if status != 422:
        raise Failed(f'accord non booléen accepté : HTTP {status}')
    return ('accord donné ou refusé par chaque joueur pour la séance, gardé par la table ; un accord glissé dans la '
            'dictée par l’écran est refusé (bascule sur carte saturée : recette/test_saisie_vocale.py)')


def check_dictation_listen(d):
    """SV-4, SV-11 : la vraie voix sur le vrai PC ; seule une écoute le juge."""
    raise Manual('sur un téléphone, à la partie au MJ IA : maintenir le bouton micro, dire « je demande au tavernier '
                 's’il a vu passer Corentin » ; la phrase revient en une à deux secondes avec « Corentin » bien écrit ; pendant une image '
                 'en cours sur le PC, l’avertissement « votre voix peut partir à un service extérieur » apparaît avant tout '
                 'envoi (mesuré sur la pile locale par recette/test_saisie_vocale.py)')


# ---- transcription de la séance après coup (CDC Saisie vocale avec Whisper, lot 5) ----
# Contrat : rpg-table et rpg-media docs/session-transcription.md. Joué sur la partie au MJ humain, sans la fermer : la
# démo vérifie l'accord de tous, le relais d'un morceau et le refus qui efface tout ; la transcription de nuit, avec qui
# parle, se lit le lendemain d'une vraie séance (étape à la main).
def check_session_recording(d):
    """SV-12, SV-13, SV-14 : désactivée par défaut ; rien n'est enregistré avant l'accord de tous les joueurs de la
    campagne ; un morceau de joueur1 part une fois tous d'accord ; la liste des transcriptions est au MJ seul ; le refus de
    joueur2 arrête tout et l'enregistrement disparaît chez rpg-media."""
    g = d.games['mj']
    first, second = g['players'][:2]
    d.present('mj')
    piece = {'started_at': datetime.now(timezone.utc).isoformat(), 'audio': base64.b64encode(wav(1.0)).decode()}
    pieces = f"/api/v1/sessions/{g['session']}/recording/pieces"
    state = d.table('mj', g['gm'], 'GET', '/recording', what='état de la transcription de séance')
    if state.get('state') != 'off':
        raise Failed(f"transcription de séance active par défaut : {state.get('state')}")
    d.table('mj', g['gm'], 'POST', '/recording/request', what='proposition du MJ')
    ref = 'hub:session/' + g['session']
    try:
        d.table('mj', first, 'PUT', '/recording/consent', {'accept': True}, what=f'accord de {first}')
        status, _ = d.team[first].api('POST', 'table', pieces, piece)
        if status != 409:
            raise Failed(f'morceau accepté sans l’accord de {second} : HTTP {status} (409 attendu)')
        for role in g['players'][1:]:  # tous les joueurs de la campagne doivent répondre
            on = d.table('mj', role, 'PUT', '/recording/consent', {'accept': True}, what=f'accord de {role}')
        if on.get('state') != 'on':
            raise Failed(f"tous d'accord, et l'enregistrement ne tourne pas : {on}")
        d.call(first, 'POST', 'table', pieces, piece, what=f'un morceau du micro de {first}')
        status, _ = d.team[first].api('GET', 'table', f"/api/v1/sessions/{g['session']}/recording/transcripts")
        if status != 403:
            raise Failed(f'transcriptions lisibles d’un joueur : HTTP {status}')
        mine = [i for i in d.table('mj', g['gm'], 'GET', '/recording/transcripts')['items'] if i.get('session_ref') == ref]
        if [i.get('status') for i in mine] != ['recording']:
            raise Failed(f'enregistrement de la séance chez rpg-media : {mine}')
    finally:  # jamais un enregistrement laissé derrière la démo : le refus l'efface, sur tous les chemins
        refused = d.table('mj', second, 'PUT', '/recording/consent', {'accept': False}, what=f'refus de {second}')
    if refused.get('state') != 'refused':
        raise Failed(f'refus sans effet : {refused}')
    status, _ = d.team[first].api('POST', 'table', pieces, piece)
    if status != 409:
        raise Failed(f'morceau accepté après un refus : HTTP {status}')
    left = [i for i in d.table('mj', g['gm'], 'GET', '/recording/transcripts')['items'] if i.get('session_ref') == ref]
    if left:
        raise Failed(f'enregistrement refusé encore chez rpg-media : {left}')
    return ('désactivée par défaut ; rien avant l’accord de tous ; un morceau relayé ; texte au MJ seul ; un refus '
            'efface tout')


def check_session_recording_night(d):
    """SV-12, SV-14, SV-15 : la transcription tourne la nuit sur le PC de calcul ; seule une vraie séance la montre."""
    raise Manual('après une vraie séance enregistrée avec l’accord de tous (chat vocal, télé comprise), le lendemain : '
                 'le MJ lit « Transcriptions des séances », chaque ligne dit qui parle (« Salon », personnage) ; '
                 'aucun audio dans le dossier recordings/ de rpg-media ; rien n’a tourné pendant la partie')


# ---- dessin et pointeur partagé (CDC Dessin et pointeur partagé, lot 4) ----
# Contrat : rpg-table docs/drawing.md. Les écrans sont des navigateurs (connexion unique, présence) et la télé appairée ;
# un pointage ou un trait n'a pas de réponse : il se constate chez les autres. L'outil au doigt sur 390 px :
# recette/test_*.py de rpg-table et l'étape à la main.
DRAW_MS = 150  # CDC § 7 : un trait ou un pointage chez les autres en moins de 150 ms (médiane des pointages de l'étape)
DRAW_EPHEMERAL_S = 8  # DP-4 : un dessin fini s'efface seul au bout de 8 s
PLAN_ACTION = "Nous suivons le plan d'attaque épinglé sur la carte : on contourne les naufrageurs par la gauche."


def drawing_navs(d, game, roles):
    """Navigateurs des rôles entrés à la partie et présents (« Rejoindre la session ») ; une connexion au hub par rôle et
    par exécution (Traefik : 10 connexions par minute). La session de la table suit la dernière partie ouverte : un
    navigateur passé par une autre partie y entre à nouveau."""
    navs, inside = d.__dict__.setdefault('drawing_navs', {}), d.__dict__.setdefault('drawing_games', {})
    for role in roles:
        if role not in navs:
            navs[role] = d.navigateur(role).login()
        if inside.get(role) != game:
            session = d.games[game]['session']
            inside.pop(role, None)  # entré mais sans présence : la session de la table a tout de même suivi cette partie
            expect(navs[role].enter(session), (200,), f'connexion unique de {role} à la table')
            if not navs[role].join(session):
                raise Failed(f'{role} : « Rejoindre la session » sans présence à la partie')
            inside[role] = game
    return {role: navs[role] for role in roles}


class Salle:
    """Écrans ouverts d'une partie, WebSocket après `resume` : un par rôle, plus la télé appairée par le MJ si `tv`.
    `ready[rôle]` : la charge de `session.ready` (couleur du participant). Tout est fermé et la télé détachée en sortie."""

    def __init__(self, d, game, roles, tv=False):
        self.d, self.game, self.roles, self.tv = d, game, roles, tv
        self.socks, self.ready, self.pairing, self.screen = {}, {}, None, None

    def __enter__(self):
        g = self.d.games[self.game]
        try:
            for role, nav in drawing_navs(self.d, self.game, self.roles).items():
                self.socks[role] = nav.socket(g['session'])
            if self.tv:
                tv = self.screen = self.d.tele()
                code, _ = tv.open()
                self.pairing = self.d.table(self.game, g['gm'], 'POST', '/tv-pairings', {'code': code}, accepted=(201,),
                                            what='appairage de la télé')
                self.socks['tele'] = Prise(tv.origin, f"/api/v1/sessions/{g['session']}/ws", tv.cookie)
                self.socks['tele'].send('resume', {'after_seq': 0, 'lang': 'fr', 'view': 'tv'})
            for who, sock in self.socks.items():
                frames, end = [], time.monotonic() + 10  # un NAS chargé peut tarder à répondre au `resume`
                while time.monotonic() < end and not ({'state.snapshot', 'session.ready'} <= {f.get('type') for f in frames}):
                    frames += sock.frames(0.25)
                if not any(f.get('type') == 'state.snapshot' for f in frames):
                    raise Failed(f'écran de {who} sans instantané : {[f.get("type") for f in frames][:8]}')
                ready = next((f.get('payload') for f in frames if f.get('type') == 'session.ready'), None)
                if not isinstance(ready, dict):
                    raise Failed(f'écran de {who} sans session.ready : {[f.get("type") for f in frames][:8]}')
                self.ready[who] = ready
            # Après l'instantané, la table rejoue encore l'historique de la partie à l'écran, qui n'entre dans la salle (et
            # ne reçoit les images en direct) qu'à la fin ; son `pong` suit ce rejeu (YVE-499). Tous lus à tour de rôle.
            waiting, end = {who: sock.send('ping', {}) for who, sock in self.socks.items()}, time.monotonic() + 30
            while waiting:
                for who in list(waiting):
                    sock = self.socks[who]
                    if any(f.get('type') == 'pong' and f.get('request_id') == waiting[who] for f in sock.frames(0.05)):
                        del waiting[who]
                    elif sock.closed is not None:
                        raise Failed(f'écran de {who} : connexion fermée ({sock.closed}) pendant le rejeu de l’historique')
                if waiting and time.monotonic() >= end:
                    raise Failed(f'historique de la partie toujours rejoué au bout de 30 s chez {", ".join(waiting)}')
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        for sock in self.socks.values():
            sock.close()
        if self.pairing:
            try:
                self.d.table(self.game, self.d.games[self.game]['gm'], 'DELETE',
                             f"/tv-pairings/{self.pairing['id'].split('/')[-1]}", accepted=(204,), what='détachement de la télé')
            except (Failed, OSError):  # l'erreur d'origine reste celle qui est rapportée
                pass

    def tv_drawings(self):
        """Dessins épinglés relus par la télé appairée elle-même (son cookie, sans compte) : identifiants."""
        session = self.d.games[self.game]['session']
        status, value, _ = self.screen.call('GET', f'/api/v1/sessions/{session}/drawings')
        expect(status, (200,), 'dessins relus par la télé')
        return [i.get('drawing_id') for i in value.get('items') or []]

    def answer(self, who, kind, payload, what, refused=None):
        """Commande avec réponse (`ack`, ou refus attendu `refused`) : la charge de la réponse ; Failed sinon."""
        _, frame = voice_command(self.socks[who], kind, payload, what, refused)
        return frame.get('payload') or {}

    def refused(self, who, kind, payload, code, what):
        """Commande en direct (pointage, tracé : pas d'`ack`) qui doit être refusée par `code`, connexion ouverte."""
        rid, end = self.socks[who].send(kind, payload), time.monotonic() + 5
        while time.monotonic() < end:
            for frame in self.socks[who].frames(0.25):
                if frame.get('request_id') == rid and frame.get('type') in ('ack', 'error'):
                    got = error_code(frame.get('payload')) if frame['type'] == 'error' else 'accepté'
                    if got != code:
                        raise Failed(f'{what} : {got} ({code} attendu)')
                    if self.socks[who].closed is not None:
                        raise Failed(f'{what} : connexion fermée après le refus')
                    return frame.get('payload') or {}
        raise Failed(f'{what} : accepté (aucun refus en 5 s, {code} attendu)')

    def seen(self, who, kind, probe, what, seconds=3.0):
        """(charge, millisecondes depuis l'appel) du premier `kind` reçu par cet écran qui vérifie `probe`, ou Failed."""
        begin = time.monotonic()
        while time.monotonic() - begin < seconds:
            for frame in self.socks[who].frames(0.005):
                if frame.get('type') == kind and probe(frame.get('payload') or {}):
                    return frame['payload'], (time.monotonic() - begin) * 1000
        raise Failed(f'{what} : aucun {kind} chez {who} en {seconds:g} s')

    def arrivals(self, whos, kind, probe, what, since, seconds=3.0):
        """{écran: (charge, millisecondes depuis `since`)} du premier `kind` qui vérifie `probe`, chaque écran relu à tour
        de rôle toutes les quelques millisecondes ; Failed si l'un ne l'a pas reçu."""
        found = {}
        while len(found) < len(whos) and time.monotonic() - since < seconds:
            for who in [w for w in whos if w not in found]:
                for frame in self.socks[who].frames(0.002):
                    if who not in found and frame.get('type') == kind and probe(frame.get('payload') or {}):
                        found[who] = frame['payload'], (time.monotonic() - since) * 1000
        missing = [w for w in whos if w not in found]
        if missing:
            raise Failed(f'{what} : aucun {kind} chez {", ".join(missing)} en {seconds:g} s')
        return found

    def silent(self, markers, seconds=1.0, roles=None):
        """Écrans (parmi `roles`) qui ont reçu une trame contenant l'un des `markers` dans les `seconds` suivantes ; une
        seule lecture par écran (une lecture consomme les trames)."""
        markers = (markers,) if isinstance(markers, str) else markers
        leaked = []
        end = time.monotonic() + seconds
        for who in roles or list(self.socks):
            frames = [json.dumps(f, ensure_ascii=False) for f in self.socks[who].frames(max(0.05, end - time.monotonic()))]
            if any(marker in frame for frame in frames for marker in markers):
                leaked.append(who)
        return leaked

    def serving(self, who, work):
        """(résultat de `work()`, trames reçues par `who` pendant ce temps) : l'écran est lu tout du long, comme un
        navigateur, pour répondre aux ping (uvicorn ferme sinon une connexion muette, code 1011)."""
        done = {}

        def run():
            try:
                done['value'] = work()
            except BaseException as error:  # noqa: BLE001 - relevée dans le fil de l'étape
                done['error'] = error
        worker, frames = threading.Thread(target=run, daemon=True), []
        worker.start()
        while worker.is_alive():
            frames += self.socks[who].frames(0.2)
            if self.socks[who].closed is not None:
                worker.join(0.2)  # connexion fermée : `frames` n'attend plus, la boucle tournerait à vide
        frames += self.socks[who].frames(0.5)  # ce qui suit de peu la fin du tour
        if 'error' in done:
            raise done['error']
        return done['value'], frames


@contextmanager
def tidied(clean):
    """`clean()` en sortie, toujours. Après un échec de l'étape, c'est lui qui est rapporté, pas celui du rangement."""
    try:
        yield
    except BaseException:
        with suppress(Failed, OSError):
            clean()
        raise
    clean()


def brief(drawing):
    """Charge d'un dessin ou d'un pointage pour un message d'échec, sans auteur ni partie (le rapport est partagé)."""
    return json.dumps({k: v for k, v in drawing.items() if k not in ('author_sub', 'session_id')}, ensure_ascii=False)[:200]


def drawings_of(d, game, role, **params):
    """Dessins épinglés que relit cet écran (`GET /drawings`, comme à la reconnexion) : identifiants."""
    query = f'?{urlencode(params)}' if params else ''
    return [i.get('drawing_id') for i in d.table(game, role, 'GET', f'/drawings{query}').get('items') or []]


def arrow(start, end):
    return [{'x': start[0], 'y': start[1]}, {'x': end[0], 'y': end[1]}]


def drawing_fog(d):
    """Brouillard du MJ actif sur la partie au MJ humain (l'étape sentier-brouillard l'a levé autour des pions) : les cases
    révélées vues par joueur1, la case cachée de Gwen et une case cachée vide. Sans brouillard (passage joué seul), il est
    posé comme au sentier."""
    fog = d.table('mj', 'joueur1', 'GET', '/state').get('fog') or {}
    if not fog.get('enabled'):
        d.gm_write('mj', 'PATCH', '/fog', {'enabled': True, 'revealed': [{'x': 0, 'y': 3, 'w': 4, 'h': 4}]})
        fog = d.table('mj', 'joueur1', 'GET', '/state').get('fog') or {}
    rects = fog.get('revealed') or []
    shown = lambda x, y: any(r['x'] <= x < r['x'] + r['w'] and r['y'] <= y < r['y'] + r['h'] for r in rects)  # noqa: E731
    gm_state = d.table('mj', 'mj', 'GET', '/state')
    tokens = gm_state.get('tokens') or []
    tokens = list(tokens.values()) if isinstance(tokens, dict) else tokens
    gwen = next((t for t in tokens if t.get('source_ref') == 'codex:' + GWEN), None)
    if not gwen or shown(int(gwen['x']), int(gwen['y'])):
        raise Failed('Gwen n’est pas sous le brouillard : le refus sur une case occupée ne prouverait rien')
    taken = {(int(t['x']), int(t['y'])) for t in tokens}
    width, height = gm_state['map']['width'], gm_state['map']['height']
    empty = next(((x, y) for y in range(height - 1, -1, -1) for x in range(width - 1, -1, -1)
                  if not shown(x, y) and (x, y) not in taken), None)
    if not shown(1, 4) or empty is None:
        raise Failed(f'brouillard inattendu : zones révélées {rects}')
    return (int(gwen['x']), int(gwen['y'])), empty


def check_drawing_live(d):
    """DP-1 à DP-4, DP-6 : joueur1 pointe, chez joueur2, le MJ et la télé, dans sa couleur, en moins de 150 ms ; son tracé
    en cours puis sa flèche arrivent en direct ; la flèche, éphémère, s'efface au bout de 8 s et ne s'épingle plus."""
    with Salle(d, 'mj', ['joueur1', 'joueur2', 'mj'], tv=True) as room:
        colors = {who: room.ready[who].get('drawing_color') for who in ('joueur1', 'joueur2', 'mj')}
        if None in colors.values() or len(set(colors.values())) != 3:
            raise Failed(f'couleurs des participants : {colors} (trois couleurs distinctes attendues)')
        if room.ready['tele'].get('drawing_color'):
            raise Failed('la télé reçoit une couleur de dessin : elle montre, elle ne dessine pas')
        delays = {'joueur2': [], 'mj': [], 'tele': []}
        for index in range(5):
            at = {'x': 1.5 + index * 0.25, 'y': 4.5}
            since = time.monotonic()
            room.socks['joueur1'].send('pointer.show', at)
            got = room.arrivals(['joueur2', 'mj', 'tele'], 'pointer.shown',
                                lambda p, at=at: (p.get('x'), p.get('y')) == (at['x'], at['y']), f'pointage {index + 1} de joueur1',
                                since)
            for who, (shown, ms) in got.items():
                if shown.get('color') != colors['joueur1'] or shown.get('author_sub') != d.team['joueur1'].sub:
                    raise Failed(f'pointage de joueur1 chez {who} sans sa couleur ni son auteur : {brief(shown)}')
                delays[who].append(ms)
        medians = {who: sorted(found)[len(found) // 2] for who, found in delays.items()}
        slowest = max(medians, key=medians.get)
        if medians[slowest] >= DRAW_MS:
            raise Failed(f'pointage chez {slowest} en {medians[slowest]:.0f} ms (médiane de 5), {DRAW_MS} ms au plus')
        ident, strokes = str(uuid4()), {'joueur2': [], 'mj': [], 'tele': []}
        points = [{'x': 1.5, 'y': 4.5}]
        for index in range(5):  # le tracé grandit point à point, comme sous le doigt
            points.append({'x': 1.75 + index * 0.25, 'y': 5.0})
            since = time.monotonic()
            room.socks['joueur1'].send('drawing.stroke', {'drawing_id': ident, 'shape': 'freehand', 'points': points})
            got = room.arrivals(['joueur2', 'mj', 'tele'], 'drawing.stroke',
                                lambda p, n=len(points): p.get('drawing_id') == ident and len(p.get('points') or []) == n,
                                f'tracé en cours {index + 1} de joueur1', since)
            for who, (_, ms) in got.items():
                strokes[who].append(ms)
        stroke_medians = {who: sorted(found)[len(found) // 2] for who, found in strokes.items()}
        stroke_ms = max(stroke_medians.values())
        if stroke_ms >= DRAW_MS:
            slow = max(stroke_medians, key=stroke_medians.get)
            raise Failed(f'tracé en cours de joueur1 chez {slow} en {stroke_ms:.0f} ms (médiane de 5), {DRAW_MS} ms au plus')
        made = room.answer('joueur1', 'drawing.create', {'drawing_id': ident, 'shape': 'arrow',
                                                         'points': arrow((1.5, 4.5), (3.5, 5.5))}, 'flèche de joueur1')
        made = made.get('drawing') or made
        if made.get('pinned') or made.get('expires_in_ms') != DRAW_EPHEMERAL_S * 1000 or made.get('color') != colors['joueur1']:
            raise Failed(f'flèche de joueur1 non éphémère ou sans sa couleur : {brief(made)}')
        for who in ('joueur2', 'tele'):
            room.seen(who, 'drawing.created', lambda p: p.get('drawing_id') == ident, 'flèche de joueur1')
        d.sleep(DRAW_EPHEMERAL_S + 1)
        room.answer('joueur2', 'drawing.pin', {'drawing_id': ident}, 'flèche effacée épinglée', refused='drawing_not_found')
    shown = ', '.join(f'{who} {ms:.0f} ms' for who, ms in medians.items())
    return (f'trois couleurs distinctes (joueur1 {colors["joueur1"]}), la télé sans couleur ; 5 pointages de joueur1 chez '
            f'joueur2, le MJ et la télé dans sa couleur, médianes {shown} ; 5 tracés en cours '
            f'reçus en {stroke_ms:.0f} ms au plus (médiane par écran) ; flèche éphémère (8 s) chez tous, effacée ensuite : l’épingler est refusé '
            '(drawing_not_found)')


def check_drawing_plan(d):
    """DP-4, DP-10, DP-11 : joueur1 trace un contournement, joueur2 l'épingle (le groupe valide), il reste ; joueur2 annonce
    le plan au MJ IA, qui lit les dessins épinglés, pointe où mène la flèche et cite le plan et son auteur."""
    end, g, token = (9.5, 3.5), d.games['ia'], None
    character = g['characters']['joueur1']
    if not any(t.get('source_ref') == character for t in state_tokens(d, 'ia', 'hote')):
        # Le plan nomme son auteur par le pion de son personnage (DP-11) : posé par l'hôte, comme au MJ humain. La table
        # ne pose le pion que d'un joueur présent, que le hub oublie après 90 s : dans la démo complète, bien plus.
        d.present('ia')
        placed = d.gm_write('ia', 'POST', '/tokens', {'source_ref': character, 'name': {'fr': 'joueur1'}, 'x': 2, 'y': 4,
                                                      'visibility': 'public'})
        token = token_id(placed, character, d, 'ia')  # la table rend un reçu, sans le pion
    ident = str(uuid4())
    # La partie ia sert à d'autres étapes : le plan et le pion posé ici en repartent, même après un échec.
    with tidied(lambda: token and d.gm_write('ia', 'DELETE', f"/tokens/{token.split('/', 1)[1]}", {})):
        with (Salle(d, 'ia', ['joueur1', 'joueur2']) as room,
              tidied(lambda: room.answer('joueur1', 'drawing.delete', {'drawing_id': ident}, 'joueur1 retire sa flèche'))):
            room.answer('joueur1', 'drawing.create', {'drawing_id': ident, 'shape': 'arrow',
                                                      'points': arrow((2.5, 4.5), end)}, 'flèche de contournement de joueur1')
            pinned = room.answer('joueur2', 'drawing.pin', {'drawing_id': ident}, 'joueur2 épingle la flèche')
            pinned = pinned.get('drawing') or pinned
            if not pinned.get('pinned') or pinned.get('author_sub') != d.team['joueur1'].sub:
                raise Failed(f'flèche épinglée par joueur2 sans rester à joueur1 : {brief(pinned)}')
            room.seen('joueur1', 'drawing.pinned', lambda p: p.get('drawing_id') == ident, 'flèche épinglée')
            d.sleep(DRAW_EPHEMERAL_S + 1)
            if ident not in drawings_of(d, 'ia', 'joueur1'):
                raise Failed('la flèche épinglée ne reste pas au-delà de 8 s')
            # Un tour peut durer bien plus que le délai de ping d'uvicorn (vrai Claude) : l'écran de joueur1 est lu
            # pendant tout le tour, le pointage du MJ IA cherché ensuite parmi ses trames.
            (status, texts), frames = room.serving('joueur1', lambda: ai_action(d, 'joueur2', PLAN_ACTION))
            if status != 'completed':
                raise Failed(f'tour du MJ IA {status}')
            at = (int(end[0]), int(end[1]))
            pointed = next((f['payload'] for f in frames if f.get('type') == 'pointer.shown'
                            and (int((f.get('payload') or {}).get('x', -1)), int(f['payload'].get('y', -1))) == at), None)
            if pointed is None:
                raise Failed('pointage du MJ IA dans la case où mène le plan : aucun pointer.shown chez joueur1 pendant le '
                             f'tour (connexion {room.socks["joueur1"].closed or "ouverte"})')
            if pointed.get('author_sub') in (d.team['joueur1'].sub, d.team['joueur2'].sub):
                raise Failed('le pointage vient d’un joueur, pas du MJ IA')
    said = ' '.join(texts)
    if 'joueur1' not in said:  # l'auteur du plan n'est donné que par le plan lu (pion de joueur1), jamais par joueur2
        raise Failed(f'le MJ IA ne nomme pas l’auteur du plan épinglé : « {said[:200]} »')
    cited = said[max(0, said.find('joueur1') - 80):][:200]
    return (f'flèche de joueur1 épinglée par joueur2, toujours là après 8 s ; le MJ IA lit le plan, pointe en '
            f'({pointed["x"]}, {pointed["y"]}) chez joueur1 et raconte : « …{cited} »')


def check_drawing_fog(d):
    """DP-8 : sous le brouillard du MJ, joueur1 ne pointe ni ne dessine : même refus (hidden_area) sur la case de Gwen et
    sur une case vide, rien chez joueur2 ni la télé, l'identifiant refusé reste libre ; sur une case révélée, il pointe ;
    le MJ pointe partout."""
    gwen, empty = drawing_fog(d)
    with Salle(d, 'mj', ['joueur1', 'joueur2', 'mj'], tv=True) as room:
        since = time.monotonic()
        room.socks['joueur1'].send('pointer.show', {'x': 1.5, 'y': 4.5})  # témoin : une case révélée
        room.arrivals(['joueur2', 'tele'], 'pointer.shown', lambda p: p.get('x') == 1.5,
                      'pointage de joueur1 sur une case révélée', since)
        answers = {}
        for what, cell in (('case de Gwen', gwen), ('case vide', empty)):
            at = {'x': cell[0] + 0.5, 'y': cell[1] + 0.5}
            refusal = room.refused('joueur1', 'pointer.show', at, 'hidden_area', f'pointage de joueur1 sur la {what}')
            answers[what] = refusal.get('error')  # sans l'identifiant de la requête, propre à chacune
        if answers['case de Gwen'] != answers['case vide']:
            raise Failed(f'refus différents selon la case : {answers}')
        ident = str(uuid4())
        room.refused('joueur1', 'drawing.create', {'drawing_id': ident, 'shape': 'line',
                                                   'points': arrow((1.5, 4.5), (gwen[0] + 0.5, gwen[1] + 0.5))},
                     'hidden_area', 'trait de joueur1 vers la case de Gwen')
        leaked = room.silent(('pointer.shown', ident), roles=['joueur2', 'tele'])
        if leaked:
            raise Failed(f'pointage ou trait refusé reçu par : {sorted(set(leaked))}')
        room.answer('joueur1', 'drawing.create', {'drawing_id': ident, 'shape': 'line', 'points': arrow((1.5, 4.5), (2.5, 4.5))},
                    'trait de joueur1 sur des cases révélées, même identifiant')
        room.socks['mj'].send('pointer.show', {'x': gwen[0] + 0.5, 'y': gwen[1] + 0.5})
        room.seen('joueur2', 'pointer.shown', lambda p: p.get('author_sub') == d.team['mj'].sub, 'pointage du MJ sous le brouillard')
    return ('joueur1 pointe sur une case révélée ; sur la case cachée de Gwen et sur une case cachée vide, même refus '
            '(hidden_area, connexion ouverte), son trait vers Gwen aussi, rien chez joueur2 ni la télé, identifiant resté '
            'libre ; le MJ pointe sous le brouillard')


def check_drawing_private(d):
    """DP-7 : le MJ épingle un dessin privé (préparer une embuscade) ; il l'a, mais aucun joueur ni la télé, en direct, en
    relisant les dessins ou en se reconnectant ; « Montrer au groupe » le donne à tous."""
    with Salle(d, 'mj', ['joueur1', 'joueur2', 'mj'], tv=True) as room:
        ident = str(uuid4())
        made = room.answer('mj', 'drawing.create', {'drawing_id': ident, 'shape': 'circle', 'pinned': True,
                                                    'visibility': 'private', 'points': arrow((3.0, 5.0), (4.5, 5.0))},
                           'dessin privé du MJ')
        made = made.get('drawing') or made
        if made.get('visibility') != 'private' or ident not in drawings_of(d, 'mj', 'mj'):
            raise Failed(f'dessin privé absent chez le MJ : le contrôle ne prouverait rien ({made.get("visibility")})')
        leaked = room.silent(ident, roles=['joueur1', 'joueur2', 'tele'])
        reads = {role: drawings_of(d, 'mj', role) for role in ('joueur1', 'joueur2')}
        reads['télé'] = room.tv_drawings()
        leaked += [f'GET /drawings de {who}' for who, items in reads.items() if ident in items]
        again = drawing_navs(d, 'mj', ['joueur1'])['joueur1'].socket(d.games['mj']['session'])
        tv = Prise(room.screen.origin, f"/api/v1/sessions/{d.games['mj']['session']}/ws", room.screen.cookie)
        try:
            if ident in json.dumps(snapshot(again.frames(2))):
                leaked.append('instantané de joueur1 à la reconnexion')
            tv.send('resume', {'after_seq': 0, 'lang': 'fr', 'view': 'tv'})
            if ident in json.dumps(snapshot(tv.frames(2))):
                leaked.append('instantané de la télé à la reconnexion')
        finally:
            again.close()
            tv.close()
        if leaked:
            raise Failed(f'dessin privé du MJ chez : {leaked}')
        room.answer('joueur1', 'drawing.show', {'drawing_id': ident}, 'joueur1 montre le dessin du MJ', refused='forbidden')
        room.answer('mj', 'drawing.show', {'drawing_id': ident}, 'le MJ montre son dessin au groupe')
        for who in ('joueur1', 'joueur2', 'tele'):
            room.seen(who, 'drawing.pinned', lambda p: p.get('drawing_id') == ident and p.get('visibility') == 'shared',
                      'dessin montré par le MJ')
    return ('cercle privé épinglé par le MJ : chez lui seul ; rien chez joueur1, joueur2 ni la télé (direct, GET /drawings, '
            'vue télé, instantané à la reconnexion) ; joueur1 ne peut pas le montrer (forbidden) ; « Montrer au groupe » '
            'le donne à tous, télé comprise')


def check_drawing_control(d):
    """DP-9 : le MJ efface tout d'un geste, chez chacun ; il coupe le dessin des joueurs (drawing_disabled), dessine
    encore, puis le rouvre."""
    with Salle(d, 'mj', ['joueur1', 'joueur2', 'mj'], tv=True) as room:
        ident = str(uuid4())
        room.answer('joueur1', 'drawing.create', {'drawing_id': ident, 'shape': 'line', 'pinned': True,
                                                  'points': arrow((1.5, 4.5), (2.5, 5.5))}, 'trait épinglé de joueur1')
        private = str(uuid4())
        room.answer('mj', 'drawing.create', {'drawing_id': private, 'shape': 'line', 'pinned': True, 'visibility': 'private',
                                             'points': arrow((2.5, 5.5), (3.5, 5.5))}, 'trait privé épinglé du MJ')
        before = drawings_of(d, 'mj', 'joueur2')
        if ident not in before or private not in drawings_of(d, 'mj', 'mj'):
            raise Failed('trait épinglé de joueur1 ou privé du MJ absent : l’effacement ne prouverait rien')
        room.answer('mj', 'drawing.clear', {}, 'le MJ efface tout')
        for who in ('joueur1', 'joueur2', 'tele'):
            room.seen(who, 'drawings.cleared', lambda p: True, 'effacement par le MJ')
        left = {role: drawings_of(d, 'mj', role) for role in ('mj', 'joueur1', 'joueur2')}
        if any(left.values()):
            raise Failed(f'dessins restés après « Tout effacer » : {left}')
        d.gm_write('mj', 'PATCH', '/player-drawing', {'enabled': False})
        try:
            room.refused('joueur1', 'pointer.show', {'x': 1.5, 'y': 4.5}, 'drawing_disabled', 'pointage de joueur1, dessin coupé')
            room.refused('joueur1', 'drawing.create', {'drawing_id': str(uuid4()), 'shape': 'line',
                                                       'points': arrow((1.5, 4.5), (2.5, 4.5))},
                         'drawing_disabled', 'trait de joueur1, dessin coupé')
            room.socks['mj'].send('pointer.show', {'x': 2.5, 'y': 4.5})
            room.seen('joueur1', 'pointer.shown', lambda p: p.get('author_sub') == d.team['mj'].sub, 'pointage du MJ, dessin coupé')
        finally:
            d.gm_write('mj', 'PATCH', '/player-drawing', {'enabled': True})
        room.socks['joueur1'].send('pointer.show', {'x': 3.5, 'y': 4.5})
        room.seen('joueur2', 'pointer.shown', lambda p: p.get('x') == 3.5, 'pointage de joueur1, dessin rouvert')
    return (f'« Tout effacer » : {len(before)} dessin(s) épinglé(s) partagé(s) et le privé du MJ retirés de chaque écran, '
            'télé comprise, plus rien à '
            'relire ; dessin coupé : pointage et trait de joueur1 refusés (drawing_disabled), le MJ pointe encore ; '
            'rouvert, joueur1 pointe à nouveau')


def check_drawing_touch(d):
    """Ergonomie (CDC § 7) : au doigt, sur 390 px, FR et EN ; seule la main le juge."""
    raise Manual('sur un téléphone (390 px), à la partie au MJ humain : appui long sur une case vide, le signal apparaît '
                 'chez tous et sur la télé ; « ✏️ Dessiner », flèche tracée au doigt sans déplacer de jeton, effacée au bout '
                 'de 8 s, « 📌 Épingler » la garde ; couleurs lisibles, distinctes du rouge et du vert de la charte ; '
                 'mêmes libellés en anglais (rpg-table : tests du navigateur de l’outil Dessiner)')


# ------------------------------------------------------------------------------------------------ accès rapide (lot 7)
# CDC « Accès rapide aux tables et transitions sans attente » : table utilisable en moins de 3 s après « Reprendre »
# (ART-6), changement de partie en moins de 2 s (§ 7), changement de vue en moins de 1 s (ART-12). Médiane de 3 essais :
# un NAS chargé ralentit parfois une ouverture isolée.
QUICK_OPEN, QUICK_SWITCH, QUICK_VIEW, QUICK_TRIES = 3.0, 2.0, 1.0, 3
QUICK_SERVED = 10  # secondes au plus, après l'affichage, pour qu'une table ouverte serve sa première commande
# Relevé de l'écran par tranches courtes : une phase s'arrête à l'arrivée de sa trame, pas à la fin d'une tranche de
# 0,1 s (YVE-512 : jusqu'à 0,15 s de plus par ouverture, sans rien d'arrivé plus tard).
QUICK_SLICE = 0.01
MODES = ('narration', 'exploration', 'combat')
DOOR_SCENE, AMBUSH_SCENE = 'scene/la-porte', 'scene/l-embuscade'
# Correction du MJ dans « À venir » : la narration préparée de l'embuscade, suivie de cette marque. Le texte corrigé reste
# dans l'univers (ART-18) : la marque d'une exécution précédente est retirée avant d'ajouter la nouvelle.
CORRECTION = re.compile(r'\s*\(Corrigé à la table, recette [0-9a-f]{8}\.\)$')


def median(values):
    return sorted(values)[len(values) // 2]


def quick_running(d):
    """La partie au MJ humain reprise si elle est en pause : sur la pile locale, l'hôte et le MJ sont un même compte, et
    la partie de l'observateur, lancée ensuite par l'hôte, l'a mise en pause (ART-10). Reprise comme le propose le salon :
    la partie de l'observateur passe à son tour en pause."""
    g = d.games['mj']
    items = d.call(g['gm'], 'GET', 'hub', '/api/v1/games/current', what='parties en cours du MJ')['items']
    if any(i.get('session_id') == 'session/' + g['session'] and i.get('paused') for i in items):
        status, value = d.start_paused('mj', f"/api/v1/games/{g['session']}/resume")
        if status != 200:
            raise Failed(f'reprise de la partie au MJ humain en pause : HTTP {status}{reason(value)}')
        d.present('mj')


def latest(d, game):
    """Dernier événement de la partie (vu du MJ). Un écran déjà ouvert l'a reçu et reprend là ; une ouverture de table,
    elle, repart de 0 comme le navigateur (`open_table`)."""
    return max([0] + [e.get('seq', 0) for e in d.events(game, d.games[game]['gm'])])


def screen(d, nav, game, after, begin):
    """WebSocket du navigateur `nav` à la partie, reprise après `after`, lue jusqu'à l'instantané et `session.ready` (10 s
    au plus depuis `begin`), que la table envoie avant de rejouer l'historique. Rend (prise, trames lues)."""
    sock, frames = nav.socket(d.games[game]['session'], after), []
    while not {'state.snapshot', 'session.ready'} <= {f.get('type') for f in frames}:
        if d.clock() - begin > 10:
            sock.close()
            raise Failed(f"table de la partie {game} sans instantané ni session.ready après 10 s : "
                         f"{sorted({f.get('type') for f in frames})}")
        frames += sock.frames(QUICK_SLICE)
    return sock, frames


def open_table(d, nav, role, game, link=False):
    """Ouvre la table de `game` dans le navigateur de `role`, comme « Reprendre » : connexion unique à la partie (aucun
    mot de passe), « Rejoindre la session », WebSocket reprise à 0 comme le navigateur à chaque ouverture, jusqu'à
    l'instantané et `session.ready` (scène et fiche affichées ; le paquet de la page est en cache), puis jusqu'au `pong`
    d'un `ping` : la table est utilisable quand elle sert une commande du joueur, pas seulement quand elle s'affiche.
    `link` : lien de « Mes parties » dans la table déjà ouverte, sans connexion unique ; la présence n'est demandée que si
    ce navigateur ne l'a pas déjà pour cette partie, comme la page (YVE-559). Rend (secondes, prise ouverte) ; la durée de
    chaque phase s'ajoute à `d.quick_phases`, pour dire où passe le temps quand l'ouverture est trop lente."""
    session = d.games[game]['session']
    begin = d.clock()
    d.__dict__.setdefault('drawing_games', {}).pop(role, None)
    status, present = nav.visit(session) if link else (nav.enter(session), False)
    expect(status, (200,), f"{'lien « Mes parties »' if link else 'connexion unique'} de {role} à la partie {game}")
    entered = d.clock()
    if not present and not nav.join(session):
        raise Failed(f'{role} : « Rejoindre la session » sans présence à la partie {game}')
    d.drawing_games[role] = game
    joined = d.clock()
    sock, _ = screen(d, nav, game, 0, begin)
    shown = d.clock()
    if pong(sock, QUICK_SERVED, d.clock) is None:
        sock.close()
        raise Failed(f'table de la partie {game} affichée en {shown - begin:.2f} s, mais aucune commande servie '
                     f'{QUICK_SERVED:g} s plus tard (historique rejoué avant, YVE-500)')
    d.__dict__.setdefault('quick_phases', []).append((entered - begin, joined - entered, shown - joined, d.clock() - shown))
    return d.clock() - begin, sock


def phases(timed, first='connexion unique'):
    """Médiane et maximum de chaque phase des ouvertures chronométrées."""
    return ', '.join(f'{name} {median([p[i] for p in timed]):.2f} s (max {max(p[i] for p in timed):.2f})'
                     for i, name in enumerate((first, 'présence', 'affichage', 'première commande')))


def pong(sock, wait=30, clock=time.monotonic):
    """Trames lues jusqu'au `pong` d'un `ping` envoyé maintenant : tout ce que la table avait à envoyer avant, l'historique
    rejoué d'une ouverture compris. None sans `pong` en `wait` secondes."""
    ping, frames, end = sock.send('ping', {}), [], clock() + wait
    while clock() < end:
        frames += sock.frames(QUICK_SLICE)
        if any(f.get('type') == 'pong' and f.get('request_id') == ping for f in frames):
            return frames
    return None


def send_timing(sock, kind, seconds):
    """Mesure envoyée à la page santé comme le navigateur (trame `timing`, lot 1) ; le `pong` qui suit prouve qu'elle a
    été traitée sans erreur."""
    sock.send('timing', {'kind': kind, 'duration_ms': round(seconds * 1000)})
    frames = pong(sock)
    errors = [f.get('payload') for f in frames or [] if f.get('type') == 'error']
    if errors or frames is None:
        raise Failed(f'mesure {kind} refusée par la table : {errors or "pas de pong en 30 s"}')


def check_quick_resume(d):
    """ART-1 à ART-6 : joueur1, à la partie au MJ IA, trouve la partie au MJ humain sur l'accueil du hub ; « Reprendre »
    ouvre sa table, sans nouvelle connexion, en moins de 3 s (médiane de 3, de l'autre partie à celle-ci) ; la mesure part
    à la page santé. Le paquet de la table est gardé en cache, pour que le préchargement du hub serve (ART-4)."""
    quick_running(d)
    nav = drawing_navs(d, 'ia', ['joueur1'])['joueur1']
    session = d.games['mj']['session']
    status, current = nav.call('hub', 'GET', '/api/v1/games/current')
    expect(status, (200,), 'parties en cours sur l’accueil du hub')
    item = next((i for i in current.get('items') or [] if i.get('session_id') == 'session/' + session), None)
    if not item or not str(item.get('resume_url') or '').endswith('/sessions/' + session):
        raise Failed(f"« Reprendre » de la partie au MJ humain absent de l’accueil : {item and item.get('resume_url')}")
    status, _, headers = nav.raw('GET', nav.origins['table'] + '/static/play/app.js')
    cache = headers.get('Cache-Control') or ''
    if status != 200 or 'public' not in cache or 'max-age' not in cache:
        raise Failed(f'paquet de la table sans cache (préchargement du hub perdu) : HTTP {status}, Cache-Control {cache!r}')
    times, timed = [], []
    for index in range(QUICK_TRIES):
        if index:
            open_table(d, nav, 'joueur1', 'ia')[1].close()
        seconds, sock = open_table(d, nav, 'joueur1', 'mj')
        times.append(seconds)
        timed.append(d.quick_phases[-1])
        if index < QUICK_TRIES - 1:
            sock.close()
    try:
        send_timing(sock, 'table_open', median(times))
    finally:
        sock.close()
    if median(times) > QUICK_OPEN:
        raise Failed(f'table ouverte en {median(times):.2f} s après « Reprendre » (médiane), {QUICK_OPEN:g} s au plus ; '
                     f"essais {', '.join(f'{t:.2f}' for t in times)} s ({phases(timed)})")
    return (f'« Reprendre » sur l’accueil ; table ouverte en {median(times):.2f} s (médiane de {QUICK_TRIES}), sans '
            'nouvelle connexion ; mesure reçue par la table pour la page santé')


def check_quick_switch(d):
    """ART-7, § 7 : « Mes parties » liste les deux parties de joueur1 ; il passe de l'une à l'autre en moins de 2 s
    (médiane de 3 allers-retours) par le lien de la liste, dans la table déjà ouverte : ni connexion unique ni, pour une
    partie déjà rejointe dans ce navigateur, nouvelle présence (YVE-559 : les refaire comptait deux allers-retours par le
    hub que le navigateur ne fait pas). L'état gardé par table (onglet, brouillons, position) se voit dans le navigateur
    (rpg-table, tests/test_game_switcher_browser.py)."""
    nav = drawing_navs(d, 'mj', ['joueur1'])['joueur1']
    status, mine = nav.call('table', 'GET', '/api/v1/me/games')
    expect(status, (200,), '« Mes parties » de joueur1')
    listed = {i.get('session_id'): i for i in mine.get('items') or []}
    for game in ('ia', 'mj'):
        session = d.games[game]['session']
        item = listed.get('session/' + session) or {}
        if item.get('url') != '/sessions/' + session or not isinstance(item.get('your_turn'), bool):
            raise Failed(f'« Mes parties » sans la partie {game} ni son lien : {sorted(listed)}')
    times = []
    for game in ('ia', 'mj') * QUICK_TRIES:
        seconds, sock = open_table(d, nav, 'joueur1', game, link=True)
        sock.close()
        times.append(seconds)
    if median(times) > QUICK_SWITCH:
        raise Failed(f'changement de partie en {median(times):.2f} s (médiane), {QUICK_SWITCH:g} s au plus '
                     f"({phases(d.quick_phases[-len(times):], 'page et contexte')})")
    return (f'« Mes parties » : 2 parties ; changement de partie en {median(times):.2f} s (médiane de '
            f'{len(times)}, max {max(times):.2f} s)')


def check_quick_view(d):
    """ART-11, ART-12 : sur l'écran déjà ouvert de joueur1, le MJ passe la table aux deux autres vues (narration,
    exploration, combat) puis revient à la première ; chaque vue arrive en moins de 1 s (médiane des 3), sans
    rechargement ; la mesure part à la page santé."""
    g = d.games['mj']
    quick_running(d)
    nav = drawing_navs(d, 'mj', ['joueur1'])['joueur1']
    sock, _ = screen(d, nav, 'mj', latest(d, 'mj'), d.clock())
    try:
        start = d.table('mj', g['gm'], 'GET', '/state')['mode']
        times = []
        for mode in [m for m in MODES if m != start] + [start]:  # retour à la vue de départ
            version = d.table('mj', g['gm'], 'GET', '/state')['version']
            begin = d.clock()
            d.table('mj', g['gm'], 'POST', '/mode', {'operation_id': str(uuid4()), 'expected_version': version, 'mode': mode},
                    what=f'vue {mode}')
            while not any(f.get('type') == 'state.updated' and ((f.get('payload') or {}).get('state') or {}).get('mode') == mode
                          for f in sock.frames(0.02)):
                if d.clock() - begin > 5:
                    raise Failed(f'vue {mode} jamais reçue par joueur1 en 5 s')
            times.append(d.clock() - begin)
        send_timing(sock, 'view_switch', median(times))
    finally:
        sock.close()
    if median(times) > QUICK_VIEW:
        raise Failed(f'changement de vue en {median(times):.2f} s (médiane), {QUICK_VIEW:g} s au plus')
    return (f'vues {", ".join(m for m in MODES if m != start)} puis {start} reçues par joueur1 en {median(times):.2f} s '
            f'(médiane, max {max(times):.2f} s) ; mesure reçue par la table pour la page santé')


def ambush(d):
    """La porte : sa scène lancée dans la partie au MJ humain, l'embuscade (scène suivante, distance 1) préparée jusqu'à
    sa narration et sa carte de combat prêtes dans « À venir » (ART-13 à ART-15). L'écran de joueur1 reste ouvert de la
    porte jusqu'à l'embuscade (`watch`), ses trames gardées dans `frames` pour la recherche de fuites, comme les
    événements depuis `after`. Rend l'état partagé des étapes du passage."""
    g = d.games['mj']
    if 'acces' in g:
        return g['acces']
    if 'acces_error' in g:  # une seule attente : les étapes suivantes du passage échouent sur la même raison
        raise Failed(g['acces_error'])
    try:
        g['acces'] = prepare_ambush(d)
    except Failed as error:
        g['acces_error'] = str(error)
        raise
    return g['acces']


def prepare_ambush(d):
    g = d.games['mj']
    quick_running(d)
    gm, slug = g['gm'], g['slug']
    after = latest(d, 'mj')
    watch, frames = screen(d, drawing_navs(d, 'mj', ['joueur1'])['joueur1'], 'mj', after, d.clock())
    acces = {'after': after, 'items': [], 'watch': watch, 'frames': frames, 'after_frames': []}
    try:
        acces['items'] = ambush_items(d, acces)
    except BaseException:
        watch.close()
        raise
    return acces


def ambush_items(d, acces):
    g = d.games['mj']
    gm, slug, watch = g['gm'], g['slug'], acces['watch']
    if d.table('mj', gm, 'GET', '/scenes').get('current') != DOOR_SCENE:
        d.table('mj', gm, 'POST', '/scenes/la-porte/launch', {'operation_id': str(uuid4()), 'lang': 'fr'},
                what='lancement de la scène de la porte')
    owners = [f'universe/{slug}:{DOOR_SCENE}', f'universe/{slug}:{AMBUSH_SCENE}']
    last = {}

    def ready():
        last['préparation'] = d.prepare(owners)
        acces['frames'] += watch.frames(0.05)
        last['scène'] = panel = d.table('mj', gm, 'GET', '/scenes/upcoming?lang=fr', what='panneau « À venir »')
        items = [i for i in panel.get('items') or [] if i.get('scene_id') == AMBUSH_SCENE and i.get('distance') == 1]
        story = next((i for i in items if i.get('kind') == 'narration'), None)
        battle = next((i for i in items if i.get('kind') == 'image' and str(i.get('key')).startswith('encounter/')), None)
        return items if story and story['ready'] and story['text'] and battle and battle['ready'] else None
    try:
        return d.wait('narration et carte de combat de l’embuscade prêtes dans « À venir »', ready, timeout=240, every=3)
    except Failed as error:
        raise Failed(f"{error} ; {[(i.get('kind'), i.get('ready')) for i in (last.get('scène') or {}).get('items') or []]} ; "
                     f"{seen(last)}") from None


def check_quick_upcoming(d):
    """ART-16 : le MJ valide une réplique de Gwen et corrige la narration de l'embuscade dans « À venir », avant la porte.
    `upcoming.changed` n'arrive qu'à son écran ; le panneau dit « validé » et « corrigé ». Un joueur ne lit ni le panneau
    ni ce que le codex prépare (403), que le MJ lit (200)."""
    acces, g = ambush(d), d.games['mj']
    story = next(i for i in acces['items'] if i['kind'] == 'narration')
    line = next((i for i in acces['items'] if i['kind'] == 'npc_line' and i.get('npc_id') == GWEN), None)
    if line is None:
        raise Failed(f"aucune réplique de Gwen préparée pour l’embuscade : {[i['kind'] for i in acces['items']]}")
    text = f"{CORRECTION.sub('', story['text'])} (Corrigé à la table, recette {uuid4().hex[:8]}.)"
    sock, mine = screen(d, drawing_navs(d, 'mj', ['mj'])['mj'], 'mj', latest(d, 'mj'), d.clock())
    try:
        for path, body, status in (('validate', {}, 'validated'), ('correct', {'text': text, 'lang': 'fr'}, 'corrected')):
            item = line if path == 'validate' else story
            answer = d.table('mj', g['gm'], 'POST', f'/scenes/upcoming/{path}',
                             {'operation_id': str(uuid4()), 'element_id': item['id'], **body}, what=f'« À venir » : {path}')
            if answer.get('status') != status:
                raise Failed(f'« À venir » : {path} rendu {answer.get("status")}, {status} attendu')
        begin = d.clock()  # les deux signalements au MJ, l'écran du joueur lu au moins 1,5 s
        while d.clock() - begin < 5 and (d.clock() - begin < 1.5 or
                                         sum(f.get('type') == 'upcoming.changed' for f in mine) < 2):
            mine += sock.frames(0.05)
            acces['frames'] += acces['watch'].frames(0.05)
    finally:
        sock.close()
    acces['corrected'] = text
    acces['gm_changed'] = sum(f.get('type') == 'upcoming.changed' for f in mine)
    if not acces['gm_changed']:
        raise Failed('aucun upcoming.changed à l’écran du MJ après sa validation et sa correction')
    panel = {i['id']: i for i in d.table('mj', g['gm'], 'GET', '/scenes/upcoming?lang=fr').get('items') or []}
    if (panel.get(line['id']) or {}).get('status') != 'validated' or (panel.get(story['id']) or {}).get('status') != 'corrected' \
            or (panel.get(story['id']) or {}).get('text') != text[:600]:
        raise Failed(f"panneau après validation et correction : {(panel.get(line['id']) or {}).get('status')}, "
                     f"{(panel.get(story['id']) or {}).get('status')}")
    paths = (('table', f"/api/v1/sessions/{g['session']}/scenes/upcoming?lang=fr"),
             ('codex', f"/api/v1/universes/{g['slug']}/upcoming?scene_id={DOOR_SCENE}&campaign_ref={g['campaign']}"))
    seen_by = {role: tuple(d.team[role].api('GET', service, path)[0] for service, path in paths) for role in (g['gm'], 'joueur1')}
    if seen_by != {g['gm']: (200, 200), 'joueur1': (403, 403)}:
        raise Failed(f'« À venir » et préparation du codex : {seen_by} (200 au MJ, 403 au joueur attendus)')
    return (f"{len(acces['items'])} éléments de l’embuscade prêts avant la porte, carte de combat comprise ; réplique de Gwen "
            "validée, narration corrigée, upcoming.changed au MJ seul ; panneau et préparation lus par le MJ, refusés au "
            "joueur (403)")


def check_quick_door(d):
    """ART-13, ART-15 : juste avant la porte, tout ce que joueur1 peut recevoir est relevé (écran neuf repris à 0 jusqu'à
    son `pong`, `/state`, `/scenes/stage`) ; la porte s'ouvre, le MJ lance l'embuscade ; narration et décor préparés
    arrivent à l'écran ouvert de joueur1 en moins de 1 s, sans génération ; la narration est celle que le MJ a corrigée,
    et le panneau la dit « apparue »."""
    acces, g = ambush(d), d.games['mj']
    watch = acces['watch']
    try:
        acces['frames'] += watch.frames(0.2)
        inspection, _ = screen(d, drawing_navs(d, 'mj', ['joueur1'])['joueur1'], 'mj', 0, d.clock())
        try:
            received = pong(inspection)
        finally:
            inspection.close()
        if received is None:
            raise Failed('écran neuf de joueur1 sans pong en 30 s : rien à inspecter avant la porte')
        acces['frames'] += received + [{'type': f'GET {path}', 'payload': d.table('mj', 'joueur1', 'GET', path)}
                                       for path in ('/state', '/scenes/stage')]
    except BaseException:
        watch.close()
        raise
    after = latest(d, 'mj')
    acces['frames'] += watch.frames(0.2)  # ce qui est arrivé pendant l'inspection compte encore « avant la porte »
    if watch.closed is not None:
        watch.close()
        raise Failed(f'écran de joueur1 fermé par la table avant la porte ({watch.closed}) : fuites non relevables')
    acces['launch_after'] = after
    done = {}

    def launch():
        try:
            d.table('mj', g['gm'], 'POST', '/scenes/l-embuscade/launch', {'operation_id': str(uuid4()), 'lang': 'fr'},
                    what='la porte ouverte : lancement de l’embuscade')
        except BaseException as error:  # noqa: BLE001 - relevée dans le fil de l'étape
            done['error'] = error
    try:
        # L'écran de joueur1 est lu pendant le lancement : c'est l'arrivée de la scène qui est chronométrée, pas la
        # réponse au MJ, qui peut venir après (YVE-512 : 7,9 s de préchargement jugées sans avoir lu l'écran).
        worker = threading.Thread(target=launch, daemon=True)
        begin = d.clock()
        worker.start()
        while not {'narration.published', 'scene.stage'} <= {f.get('type') for f in acces['after_frames']}:
            if 'error' in done:
                raise done['error']
            if d.clock() - begin > 5:
                raise Failed('embuscade lancée sans narration préparée ni décor à l’écran de joueur1 en 5 s : '
                             f"{[f.get('type') for f in acces['after_frames']]}")
            acces['after_frames'] += watch.frames(0.02)
        seconds = d.clock() - begin
        while worker.is_alive() and d.clock() - begin < 30:  # jusqu'à la réponse au MJ, l'écran reste relevé (fuites)
            acces['after_frames'] += watch.frames(0.05)
        if 'error' in done:
            raise done['error']
        if worker.is_alive():
            raise Failed('lancement de l’embuscade sans réponse au MJ en 30 s')
        acces['after_frames'] += watch.frames(0.2)  # ce qui suit de peu la réponse, comme avant
    finally:
        watch.close()
    told = ' '.join(str((e.get('payload') or {}).get('text')) for e in d.events('mj', 'joueur1', after)
                    if e.get('type') == 'narration.published')
    if acces.get('corrected') and acces['corrected'] not in told:
        raise Failed(f'narration de l’embuscade sans la correction du MJ : {told[:200]}')
    if seconds > 1.0:
        raise Failed(f'embuscade affichée en {seconds:.1f} s après la porte (1 s au plus)')
    story = next(i for i in acces['items'] if i['kind'] == 'narration')
    status = next((i.get('status') for i in d.table('mj', g['gm'], 'GET', '/scenes/upcoming?lang=fr').get('items') or []
                   if i.get('id') == story['id']), None)
    if status != 'appeared':
        raise Failed(f'narration de l’embuscade jouée, mais « {status} » dans « À venir »')
    return (f"embuscade affichée à l’écran de joueur1 en {seconds:.2f} s après la porte"
            + (', narration corrigée par le MJ' if acces.get('corrected') else '') + ' ; « apparue » dans « À venir »')


def leaked(needles, received):
    """Textes de `needles` présents dans `received` (trames et événements), tels quels ou échappés par JSON."""
    blob = json.dumps(received, ensure_ascii=False)
    return [n[:60] for n in needles if n in blob or json.dumps(n, ensure_ascii=False)[1:-1] in blob]


def check_quick_secrets(d):
    """ART-17 : rien de ce qui est préparé pour l'embuscade n'arrive chez joueur1 avant la porte : événements depuis la
    porte, écran ouvert de la porte à l'embuscade, écran neuf, `/state` et `/scenes/stage` juste avant ; les répliques de
    Gwen, jamais jouées, jamais. Témoins : le MJ a reçu `upcoming.changed`, et joueur1 a reçu la narration corrigée une
    fois la porte ouverte."""
    acces = ambush(d)
    if 'corrected' not in acces or 'launch_after' not in acces:
        acces['watch'].close()
        raise Failed('pas de témoin : « À venir » ou la porte n’ont pas été joués')
    events = d.events('mj', 'joueur1', acces['after'])
    before = [e for e in events if e.get('seq', 0) <= acces['launch_after']] + acces['frames']
    after = [e for e in events if e.get('seq', 0) > acces['launch_after']] + acces['after_frames']
    if not leaked([acces['corrected']], after) or not acces['gm_changed']:
        raise Failed('pas de témoin : narration corrigée jamais reçue par joueur1, ou panneau jamais signalé au MJ')
    secrets = [i['id'] for i in acces['items']] + [i['text'] for i in acces['items'] if i.get('text')] + [acces['corrected']]
    lines = [i['text'] for i in acces['items'] if i['kind'] == 'npc_line' and i.get('text')]
    leaks = leaked(secrets, before) + leaked(lines, after) + \
        [f['type'] for f in before + after if str(f.get('type')).startswith('upcoming')]
    if leaks:
        raise Failed(f'préparé pour l’embuscade, reçu par joueur1 avant la porte : {leaks}')
    return (f"{len(secrets)} éléments préparés jamais reçus par joueur1 avant la porte ({len(before)} événements et "
            "trames, écran neuf et état compris) ; répliques de Gwen non jouées jamais reçues")


def check_quick_phone(d):
    """§ 13 : la mesure sur téléphone milieu de gamme et la page santé ne se jugent qu'à la main."""
    raise Manual('sur un téléphone milieu de gamme : « Reprendre » sur l’accueil du hub, table utilisable en moins de 3 s, '
                 'la scène et la fiche avant les images ; lien posé sur l’écran d’accueil, ouvert le lendemain sans passer '
                 'par le hub ; « Mes parties » : l’autre partie en moins de 2 s, onglet et brouillon retrouvés au retour ; '
                 'page santé (admin), « Ouverture des tables et changements de vue » : médianes sous 3 s et 1 s ; mêmes '
                 'libellés en anglais')


# ------------------------------------------------------------------------------------------------ systèmes de règles (lot 5)
# CDC « Systèmes de règles multiples » : une campagne Starfinder 2e, dans un univers de science-fiction, menée en même
# temps que la partie 5e du MJ simulé (Côte des Brumes). L'univers est un univers de test de la recette
# (preprod.RECETTE_UNIVERSES), créé par son meneur s'il manque ; ses fiches, avant la partie (une campagne lit la version
# de l'univers prise à sa création). Nadia est un prêt-à-jouer à règles : rpg-characters calcule sa fiche depuis la facette
# `character_creation` du module Starfinder (YVE-505).
STARFINDER = 'sf2e-player-core'
SF_SLUG = 'station-kepler'
SF_UNIVERSE = {'name': {'fr': 'Station Kepler', 'en': 'Kepler Station'},
               'description': {'fr': 'Station orbitale aux confins du système, où une panne attire les pilleurs.',
                               'en': 'An orbital station on the edge of the system, where a blackout draws raiders.'}}
SF_SCENARIO_ID = 'scenario/panne-sur-kepler'
SF_SCENARIO = {'id': SF_SCENARIO_ID, 'type': 'scenario', 'visibility': 'gm',
               'name': {'fr': 'Panne sur Kepler', 'en': 'Blackout on Kepler'},
               'data': {'summary': {'fr': 'La station est plongée dans le noir ; des pirates du vide abordent le quai.',
                                    'en': 'The station goes dark; void pirates board the dock.'},
                        'pregens': [{'id': 'mecanicienne', 'name': {'fr': 'Nadia Orsel', 'en': 'Nadia Orsel'},
                                     'summary': {'fr': 'Mécanicienne de bord, agile et débrouillarde.',
                                                 'en': 'Ship mechanic, nimble and resourceful.'},
                                     'class_ref': 'class/operative', 'ancestry_ref': 'ancestry/human',
                                     'background_ref': 'background/bounty-hunter',
                                     'text_sheet': {'fr': 'Mécanicienne de bord. Acrobaties et Informatique entraînées.',
                                                    'en': 'Ship mechanic. Trained in Acrobatics and Computers.'}}]}}
# Le pirate emprunte le bloc de statistiques d'une créature d'Alien Core (YVE-506) : initiative et vitesse pour le combat,
# CA pour l'attaque (CA 17, initiative +6, 30 pieds).
SF_PIRATE = {'id': 'npc/pirate-du-vide', 'type': 'npc', 'visibility': 'gm',
             'name': {'fr': 'Pirate du vide', 'en': 'Void pirate'},
             'data': {'stat_block': {'base': {'ref': 'rules:monster/line-class-soldier-robot', 'edition_id': STARFINDER},
                                     'overrides': {}}}}  # tel que le codex le garde : relu identique, pas réécrit
SF_GAME = {'id': 'codex:' + SF_SCENARIO_ID, 'name': 'Panne sur Kepler'}
# Noms anglais (licence ORC, anglais seul) que la fiche de Nadia doit montrer, par référence du module.
SF_NAMES = {'class/operative': 'Operative', 'ancestry/human': 'Human', 'background/bounty-hunter': 'Bounty Hunter'}
SF_PLAYER = 'joueur3'
SF_CONDITION, DND_CONDITION = 'condition/off-guard', 'condition/poisoned'  # propre à chaque système
# Jet d'Acrobaties joué dans les deux campagnes : +15 contre DD 15. Starfinder : 25 ou plus est un succès critique
# (DD + 10), et un 1 naturel baisse d'un degré ; en 5e, les deux sont une réussite (pas de degré, pas d'échec automatique
# sur un test de caractéristique).
SF_CHECK = {'kind': 'ability_check', 'ability': 'dex', 'skill': 'acrobatics', 'dc': 15}
SF_BONUS = 15


def setup_rules_systems(d):
    """Univers Station Kepler (Starfinder 2e) avec son scénario et son pirate, partie au MJ humain lancée, carte et pions
    posés. La partie 5e du MJ simulé est celle des passages précédents, toujours en cours ; lancée ici s'ils sont
    désactivés."""
    if 'mj' not in d.games:
        setup_human(d)
    gm, slug, base = 'meneur-sf', SF_SLUG, f'/api/v1/universes/{SF_SLUG}'
    status, _ = d.team[gm].api('GET', 'codex', base)
    if status == 404:
        d.call(gm, 'POST', 'codex', '/api/v1/universes', {'id': 'universe/' + slug, 'owner_sub': d.team[gm].sub,
                                                          'edition_id': STARFINDER, **SF_UNIVERSE}, what='univers Starfinder')
        d.team[gm].forget()  # le nouveau jeton porte l'univers créé
    for entity in (SF_SCENARIO, SF_PIRATE):
        status, _ = d.team[gm].api('POST', 'codex', f'{base}/entities', {'universe_id': 'universe/' + slug, **entity})
        expect(status, (201, 409), f"fiche {entity['id']} de Station Kepler")  # 409 : déjà là (exécution précédente)
    # Semés avant YVE-505 et YVE-506 : le prêt-à-jouer en texte seul reçoit son profil à règles, le pirate son bloc de
    # statistiques (avant la partie, qui lit la version de l'univers prise à sa création).
    for entity, key, what in ((SF_SCENARIO, 'pregens', 'prêt-à-jouer à règles de Kepler'),
                              (SF_PIRATE, 'stat_block', 'bloc de statistiques du pirate')):
        current = d.call(gm, 'GET', 'codex', f"{base}/entities/{entity['id']}?view=bilingual", what=what)
        if (current.get('data') or {}).get(key) != entity['data'][key]:
            d.call(gm, 'PATCH', 'codex', f"{base}/entities/{entity['id']}", {
                'expected_revision': current['revision'], 'data': entity['data']}, what=what)
    d.games['sf'] = d.open_game(gm, 'human', [SF_PLAYER], slug, edition=STARFINDER, scenario=SF_GAME,
                                pregens=('mecanicienne',))
    d.start_game('sf', 'human')
    d.gm_write('sf', 'PATCH', '/map', {'map': {'width': 20, 'height': 10}})
    g = d.games['sf']
    d.present('sf')  # le pion d'un personnage cherche son joueur parmi les présents
    character = g['characters'][SF_PLAYER]
    created = d.gm_write('sf', 'POST', '/tokens', {'source_ref': character, 'name': {'fr': 'Nadia'}, 'x': 2, 'y': 4,
                                                   'visibility': 'public'})
    g['tokens'] = {SF_PLAYER: token_id(created, character, d, 'sf')}
    created = d.gm_write('sf', 'POST', '/tokens', {'source_ref': 'codex:' + SF_PIRATE['id'], 'name': {'fr': 'Pirate'},
                                                   'x': 12, 'y': 4, 'visibility': 'public'})
    g['tokens'][SF_PIRATE['id']] = token_id(created, 'codex:' + SF_PIRATE['id'], d, 'sf')


def dnd_game(d):
    """Partie 5e du MJ simulé, en cours pendant le passage (CDC § 5 : l'autre campagne continue)."""
    if 'mj' not in d.games:
        raise Failed('partie 5e du MJ simulé absente : la campagne Starfinder doit se jouer en même temps')
    g = d.games['mj']
    d.team[g['gm']].forget()  # le jeton porte la campagne de la partie
    state = d.call(g['gm'], 'GET', 'hub', f"/api/v1/sessions/{g['session']}/context", what='séance 5e')['session']['state']
    if state != 'running':
        raise Failed(f'partie 5e du MJ simulé {state}, au lieu de continuer pendant la campagne Starfinder')
    d.present('mj')
    return g


def universe_editions(d, role):
    """Systèmes de chaque univers que `role` voit au hub (choix de l'univers d'une nouvelle partie), toutes les pages."""
    items = []
    while True:
        page = d.call(role, 'GET', 'hub', f'/api/v1/ui/universes?limit=200&offset={len(items)}', what='univers du hub')
        items += page.get('items') or []
        if not page.get('items') or len(items) >= page.get('total', 0):
            return {u['ref']: u.get('editions') for u in items}


def check_systems_choice(d):
    """SR-6, SR-7 : chaque univers donne ses systèmes, la campagne prend l'un d'eux à sa création et le garde ; un système
    absent de l'univers est refusé. Licence ORC et langue du module affichables (§ 7)."""
    gm, g = 'meneur-sf', d.games['sf']
    listed = universe_editions(d, gm)
    if listed.get(f'codex:universe/{SF_SLUG}') != [STARFINDER]:
        raise Failed(f"systèmes de Station Kepler au hub : {listed.get(f'codex:universe/{SF_SLUG}')}")
    dnd = universe_editions(d, 'mj').get(f"codex:universe/{d.slugs['mj']}")
    if dnd != [preprod.EDITION]:
        raise Failed(f'systèmes de la Côte des Brumes au hub : {dnd}')
    status, value = d.team[gm].api('POST', 'hub', '/api/v1/games', {
        'universe_ref': f'codex:universe/{SF_SLUG}', 'edition_id': preprod.EDITION, 'gm_type': 'human',
        'expected_players': 1, 'lang': 'fr', 'scenario': SF_GAME})
    if status in (200, 201):
        raise Failed('une campagne en 5e a été créée dans Station Kepler, qui ne se joue qu’avec Starfinder 2e')
    code = error_code(value) or ((value or {}).get('error') or {}).get('code')
    if (status, code) != (422, 'invalid_reference'):  # le refus du hub, pas un service injoignable
        raise Failed(f'campagne en 5e dans Station Kepler : HTTP {status}{reason(value)}, au lieu du refus invalid_reference')
    # La campagne n'a aucun champ pour changer de système : une modification qui en porte un est refusée, et le système
    # relu reste celui de la création.
    path = '/api/v1/campaigns/' + g['campaign'].split('/', 1)[1]
    campaign = d.call(gm, 'GET', 'hub', path, what='campagne Starfinder')
    patched, _ = d.team[gm].api('PATCH', 'hub', path, {'names': campaign['names'], 'gm_type': campaign['gm_type'],
                                                      'expected_version': campaign['version'], 'edition_id': preprod.EDITION})
    after = d.call(gm, 'GET', 'hub', path, what='campagne Starfinder relue')['edition_id']
    if patched in (200, 201) or after != STARFINDER:
        raise Failed(f'système de la campagne changé en cours de campagne (HTTP {patched}, maintenant {after})')
    module = d.call(gm, 'GET', 'rules', f'/api/v1/editions/{STARFINDER}/module?lang=fr', what='module Starfinder')
    languages = (module.get('data') or {}).get('languages')  # enveloppe de rpg-rules : licence à côté des données
    if 'ORC' not in json.dumps(module.get('license')) or not module.get('attribution') or languages != ['en']:
        raise Failed(f"module Starfinder sans licence ORC, attribution ou langue signalée : licence "
                     f"{json.dumps(module.get('license'), ensure_ascii=False)[:200]}, langues {languages}")
    return (f'Station Kepler se joue en Starfinder 2e, la Côte des Brumes en 5e ; campagne créée en Starfinder 2e, la 5e '
            f'refusée dans cet univers ({code}), système gardé ; licence ORC, module en anglais signalé')


def check_systems_sheet(d):
    """YVE-505 (SR-1, SR-3) : Nadia est une fiche Starfinder à règles calculée par le module, plus une fiche en texte
    seul : bons noms, Perception, sauvegardes, PV, CA, et le bloc `combat` que lit la table (initiative = Perception,
    vitesse), sous licence ORC."""
    ident = d.games['sf']['characters'][SF_PLAYER].split('/')[-1]
    sheet = d.call(SF_PLAYER, 'GET', 'characters', f'/api/v1/characters/{ident}', what='fiche de Nadia')
    data, derived, combat = sheet.get('data') or {}, sheet.get('derived') or {}, sheet.get('combat') or {}
    if sheet.get('sheet_mode') != 'rules' or not str(sheet.get('adapter_version')).startswith('module-') \
            or 'module_choices' not in data:
        raise Failed(f"fiche de Nadia : {sheet.get('sheet_mode')}, adaptateur {sheet.get('adapter_version')}, au lieu "
                     'd’une fiche à règles calculée par le module Starfinder')
    names = derived.get('names') or {}
    chosen = {value for value in data['module_choices'].values() if isinstance(value, str)}  # options et listes à part
    wrong = {ref: names.get(ref) for ref, name in SF_NAMES.items() if ref not in chosen or names.get(ref) != name}
    if wrong or derived.get('level') != 1:
        raise Failed(f"fiche de Nadia : noms {wrong}, niveau {derived.get('level')}")
    saves = derived.get('saves') or {}
    values = [derived.get(key) for key in ('perception', 'hp_max', 'armor_class', 'speed_ft')] + [saves.get(s) for s in
                                                                                                ('fortitude', 'reflex', 'will')]
    if any(type(value) is not int for value in values):
        raise Failed(f'fiche de Nadia : Perception, PV, CA, vitesse et sauvegardes {values}, une valeur non calculée')
    sources = combat.get('sources') or {}
    if (combat.get('schema_version') != '1' or combat.get('edition_id') != STARFINDER
            or combat.get('initiative_bonus') != derived['perception'] or combat.get('walk_speed_ft') != derived['speed_ft']
            or sources.get('license') != 'ORC' or 'Paizo' not in str(sources.get('attribution'))):
        raise Failed(f"bloc combat de Nadia : initiative {combat.get('initiative_bonus')}, vitesse "
                     f"{combat.get('walk_speed_ft')}, licence {sources.get('license')}, au lieu de la Perception "
                     f"{derived['perception']}, de la vitesse {derived['speed_ft']} et de la licence ORC")
    perception, hp, ac, speed, fortitude, reflex, will = values
    return (f"Nadia, {names['class/operative']} {names['ancestry/human']} ({names['background/bounty-hunter']}) niveau 1 "
            f"calculée par le module : Perception {perception:+d}, Vigueur {fortitude:+d}, Réflexes {reflex:+d}, Volonté "
            f"{will:+d}, PV {hp}, CA {ac} ; combat : initiative {perception:+d}, vitesse {speed} pi, licence ORC")


def module_of(d, game, role):
    view = d.table(game, role, 'GET', '/rules/module?lang=fr', what='module de la campagne')
    if not view.get('available'):
        raise Failed(f'module de la campagne {game} indisponible à la table')
    return view


def check_systems_interface(d):
    """SR-12, SR-13 : pendant que la partie 5e tourne, la table de la campagne Starfinder montre trois actions et une
    réaction, quatre degrés, aucun avantage, Vigueur, Réflexes, Volonté ; celle de la 5e, rien de Starfinder."""
    dnd = dnd_game(d)
    sf, five = module_of(d, 'sf', SF_PLAYER), module_of(d, 'mj', dnd['players'][0])
    pips = lambda view: [(p['id'], p['count']) for p in view.get('per_turn') or []]  # noqa: E731
    ids = lambda view, key: [i['id'] for i in view.get(key) or []]  # noqa: E731
    wanted = {'pastilles': (pips(sf), [('action', 3), ('reaction', 1)]),
              'modes': (ids(sf, 'modes'), ['normal']),
              'degrés': (ids(sf, 'degrees'), ['critical_failure', 'failure', 'success', 'critical_success']),
              'sauvegardes': (ids(sf, 'saves'), ['fortitude', 'reflex', 'will'])}
    wrong = {name: seen for name, (seen, expected) in wanted.items() if seen != expected}
    if wrong:
        raise Failed(f'table de la campagne Starfinder : {wrong}')
    if (pips(five) != [('action', 1), ('bonus', 1), ('reaction', 1)] or 'advantage' not in ids(five, 'modes')
            or ids(five, 'saves') or 'critical_success' in ids(five, 'degrees')):
        raise Failed(f"table de la partie 5e : pastilles {pips(five)}, modes {ids(five, 'modes')}, degrés "
                     f"{ids(five, 'degrees')}, sauvegardes {ids(five, 'saves')}")
    labels = [p['label'] for p in sf['per_turn']] + [s['label'] for s in sf['saves']]
    return (f"en même temps : Starfinder, trois actions et une réaction, quatre degrés, aucun avantage, {', '.join(labels[2:])} ; "
            '5e, action, action bonus et réaction, avantage proposé')


def acrobatics(token, **roller):
    return SF_CHECK | {'rollers': [{'creature': token, 'modifier': SF_BONUS, **roller}]}


def degree_of(d, game, token, low, high):
    """Jet d'Acrobaties du personnage (+15 contre DD 15) joué par le MJ avec le dé du joueur : l'effet du moteur."""
    action = acrobatics(token)
    answer = with_dice(d, game, d.games[game]['gm'], '/resolve', {'action': action, 'lang': 'fr'}, 'jet d’Acrobaties',
                       {'ability_check': (low, high)})
    effects = (answer.get('rules') or {}).get('effects') or []
    if answer.get('outcome') != 'effects' or not effects:
        return answer.get('outcome'), None
    return effects[0].get('degree') or ('success' if effects[0].get('success') else 'failure'), effects[0]


def with_advantage(d, game, token):
    """Le même jet demandé avec avantage (`roll_mode` du lanceur, contrat de rpg-rules), sans dés : la réponse."""
    version = d.table(game, d.games[game]['gm'], 'GET', '/state')['version']
    return d.table(game, d.games[game]['gm'], 'POST', '/resolve', {
        'operation_id': str(uuid4()), 'expected_version': version, 'action': acrobatics(token, roll_mode='advantage'),
        'lang': 'fr', 'dice': 'manual', 'rolls': []}, what='jet d’Acrobaties avec avantage')


def check_systems_roll(d):
    """SR-14 : en Starfinder, un total de DD + 10 est un succès critique et un 1 naturel baisse d'un degré ; l'avantage
    n'existe pas. Le même jet en 5e est une réussite, sans degré."""
    dnd, sf = dnd_game(d), d.games['sf']
    token = sf['tokens'][SF_PLAYER]
    high, effect = degree_of(d, 'sf', token, 10, 19)
    low, _ = degree_of(d, 'sf', token, 1, 1)
    if (high, low) != ('critical_success', 'failure'):
        raise Failed(f'Starfinder, +15 contre DD 15 : {high} au dé de 10 à 19 (attendu critical_success), {low} sur un 1 '
                     'naturel (attendu failure)')
    # Témoin : la même demande est bien formée, la 5e la prend avec avantage ; Starfinder la renvoie au MJ.
    five_token = dnd['tokens'][dnd['players'][0]]
    asked = pending(with_advantage(d, 'mj', five_token))
    if [r.get('mode') for r in asked] != ['advantage']:
        raise Failed(f'5e : le jet avec avantage n’est pas demandé avec avantage ({[r.get("mode") for r in asked]})')
    refused = with_advantage(d, 'sf', token).get('outcome')
    if refused != 'gm_referral':
        raise Failed(f'Starfinder : un jet avec avantage a donné {refused}, au lieu d’être renvoyé au MJ')
    five, five_effect = degree_of(d, 'mj', five_token, 10, 19)
    five_low, five_low_effect = degree_of(d, 'mj', five_token, 1, 1)
    degrees = [e.get('degree') for e in (five_effect, five_low_effect) if e and e.get('degree')]
    if (five, five_low) != ('success', 'success') or degrees:
        raise Failed(f'5e, même jet : {five} au dé de 10 à 19, {five_low} sur un 1 naturel, degrés {degrees} '
                     '(attendu : réussite, sans degré)')
    return (f"Starfinder : {effect['total']} contre DD 15, succès critique ; 1 naturel, échec ; avantage renvoyé au MJ. "
            '5e : avantage demandé, réussite dans les deux cas, sans degré')


def condition_ids(d, game, role):
    catalog = d.table(game, role, 'GET', '/conditions/catalog?lang=fr', what='états de la campagne')
    return {c.get('id') for c in catalog.get('conditions') or []}


def check_systems_conditions(d):
    """SR-12 : les états viennent du module de la campagne : « off-guard » en Starfinder, sans « empoisonné » ; la 5e
    garde les siens. Posé sur le pirate par le moteur de règles (`apply_condition` du noyau `d20_degrees`, YVE-506), vu
    du joueur."""
    dnd, g = dnd_game(d), d.games['sf']
    sf, five = condition_ids(d, 'sf', SF_PLAYER), condition_ids(d, 'mj', dnd['players'][0])
    if SF_CONDITION not in sf or DND_CONDITION in sf or DND_CONDITION not in five or SF_CONDITION in five:
        raise Failed(f'états : Starfinder {len(sf)} (off-guard {SF_CONDITION in sf}, empoisonné {DND_CONDITION in sf}), '
                     f'5e {len(five)} (empoisonné {DND_CONDITION in five}, off-guard {SF_CONDITION in five})')
    pirate = g['tokens'][SF_PIRATE['id']]
    if not off_guard(d, SF_PLAYER):
        posed = d.gm_write('sf', 'POST', '/conditions', {'target': pirate, 'condition': SF_CONDITION})
        if posed.get('outcome') != 'effects':
            raise Failed(f"« off-guard » sur le pirate : {posed.get('outcome')}, au lieu d’être posé par le moteur de règles")
    if not off_guard(d, SF_PLAYER):
        raise Failed('« off-guard » posé par le moteur, absent du pion du pirate chez le joueur')
    return (f'{len(sf)} états Starfinder, sans « empoisonné » ; off-guard posé sur le pirate par le moteur de règles et vu '
            f'du joueur ; {len(five)} états 5e, sans off-guard')


def off_guard(d, role):
    """« off-guard » sur le pion du pirate, vu de `role`."""
    pirate = d.games['sf']['tokens'][SF_PIRATE['id']]
    token = next((t for t in state_tokens(d, 'sf', role) if t['id'] == pirate), {})
    return SF_CONDITION in json.dumps((token.get('rules') or {}).get('conditions') or [])


# Attaque de Nadia (modificateur fixe, comme SF_BONUS) contre le pirate : un 20 naturel est un succès critique, un 1
# naturel un échec critique, quelle que soit la CA du bloc de statistiques.
SF_ATTACK = 7
SF_TURN = ['action', 'action', 'action', 'reaction']


def sf_attack(d, face):
    """Attaque de Nadia jouée par le MJ avec le dé du joueur : l'effet `outcome.d20_test` du moteur."""
    g = d.games['sf']
    nadia, pirate = g['tokens'][SF_PLAYER], g['tokens'][SF_PIRATE['id']]
    action = {'kind': 'attack_roll', 'user': nadia, 'target': pirate, 'rollers': [{'creature': nadia, 'modifier': SF_ATTACK}]}
    answer = with_dice(d, 'sf', g['gm'], '/resolve', {'action': action, 'lang': 'fr'}, 'attaque de Nadia',
                       {'attack_roll': (face, face)})
    effect = next((e for e in (answer.get('rules') or {}).get('effects') or [] if e.get('brick') == 'outcome.d20_test'), None)
    if effect is None:
        raise Failed(f"attaque de Nadia : {answer.get('outcome')}, pas de jet d20 joué contre le pirate")
    return effect


def check_systems_combat(d):
    """SR-1, SR-3, SR-13, SR-14 (YVE-506) : une rencontre Starfinder de bout en bout. Initiative de Nadia (fiche) et du
    pirate (bloc de statistiques d'Alien Core) ; au tour de Nadia, trois actions puis une réaction, la quatrième action
    sans effet ; attaque à quatre degrés contre la CA du bloc, baissée par « off-guard » que le moteur a posé."""
    g = d.games['sf']
    nadia, pirate = g['tokens'][SF_PLAYER], g['tokens'][SF_PIRATE['id']]
    d.gm_write('sf', 'POST', '/combat/start', {'token_ids': [nadia, pirate]})
    try:
        combat = d.table('sf', g['gm'], 'GET', '/state').get('combat') or {}
        order = combat.get('order') or []
        if len(order) != 2 or not all(isinstance(o.get('initiative'), int) for o in order):
            raise Failed(f"initiative Starfinder : {[(o.get('token_id'), o.get('initiative')) for o in order]}, au lieu de "
                         'Nadia (fiche) et du pirate (bloc de statistiques)')
        if len((d.table('sf', SF_PLAYER, 'GET', '/state').get('combat') or {}).get('order') or []) != 2:
            raise Failed('ordre des tours Starfinder non affiché au joueur')
        if combat.get('active_token_id') != nadia:
            d.gm_write('sf', 'POST', '/combat/next', {})
        for resource in ['action'] + SF_TURN:  # une action de trop : sans effet
            version = d.table('sf', g['gm'], 'GET', '/state')['version']
            d.table('sf', SF_PLAYER, 'POST', '/combat/spend', {
                'operation_id': str(uuid4()), 'expected_version': version, 'token_id': nadia.removeprefix('token/'),
                'resource': resource}, what=f'pastille {resource} de Nadia')
        spent = ((d.table('sf', g['gm'], 'GET', '/state').get('combat') or {}).get('spent') or {}).get(nadia)
        if spent != SF_TURN:
            raise Failed(f'tour de Nadia : pastilles {spent}, au lieu de trois actions puis une réaction')
        if not off_guard(d, g['gm']):
            posed = d.gm_write('sf', 'POST', '/conditions', {'target': pirate, 'condition': SF_CONDITION})
            if posed.get('outcome') != 'effects':
                raise Failed(f"« off-guard » sur le pirate : {posed.get('outcome')}, au lieu d’être posé par le moteur")
        high, low = sf_attack(d, 20), sf_attack(d, 1)
        target = high.get('target') or {}
        lowered = [m for m in target.get('modifiers') or [] if m.get('source') == SF_CONDITION and m.get('applied')]
        if (high.get('degree'), low.get('degree')) != ('critical_success', 'critical_failure') or not lowered:
            raise Failed(f"attaque de Nadia : {high.get('degree')} sur un 20, {low.get('degree')} sur un 1, CA "
                         f"{target.get('base')} → {target.get('value')} (off-guard appliqué : {bool(lowered)})")
    finally:  # combat clos même en échec : l'étape mj-ia suit
        d.gm_write('sf', 'POST', '/combat/end', {})
    rolled = {o['token_id']: o['initiative'] for o in order}
    return (f"initiative de Nadia {rolled.get(nadia)} (fiche), du pirate {rolled.get(pirate)} (bloc) ; trois actions puis "
            f"une réaction, la quatrième action sans effet ; attaque +{SF_ATTACK} contre CA {target.get('base')} baissée à {target.get('value')} par "
            'off-guard posé par le moteur : succès critique sur un 20, échec critique sur un 1')



SF_SEARCH = 'Nadia fouille la console de la navette pour retrouver le journal de bord.'
SF_DEGREES = ('critical_failure', 'failure', 'success', 'critical_success')


def link_agents(d, game):
    """Pont de la table vers gm-agents, que le MJ humain relie lui-même pour consulter l'arbitre (rpg-table, agents.md)."""
    gm = d.games[game]['gm']
    # 404 tant que la table n'a jamais été reliée (rpg-table, agents.py `binding`).
    if (d.table(game, gm, 'GET', '/agent-session', accepted=(200, 404), what='liaison aux agents') or {}).get('status') != 'ready':
        d.table(game, gm, 'POST', '/agent-session', {'operation_id': str(uuid4()), 'lang': 'fr'}, what='liaison aux agents')
    d.wait('liaison aux agents', lambda: (d.table(game, gm, 'GET', '/agent-session') or {}).get('status') == 'ready',
           timeout=60, every=1)


def check_systems_ai_arbiter(d):
    """SR-1, SR-3 : l'arbitre du MJ IA suit le module de la campagne. Le MJ de la partie Starfinder lui demande de résoudre
    une fouille de Nadia : jet en mode normal (aucun avantage), règle citée `rules:module/resolution` sous licence ORC,
    issue donnée par l'un des quatre degrés de réussite du module."""
    g, game = d.games['sf'], 'sf'
    link_agents(d, game)
    d.present(game)
    asked = d.table(game, g['gm'], 'POST', '/consult/arbiter', {
        'operation_id': str(uuid4()), 'text': SF_SEARCH, 'character_ref': g['characters'][SF_PLAYER], 'lang': 'fr'},
        accepted=(202,), what='consultation de l’arbitre')
    uuid = asked['action_id'].removeprefix('action/')
    value = d.wait('arbitre du MJ IA', lambda: (lambda v: v if v.get('status') in FINAL else None)(
        d.table(game, g['gm'], 'GET', f'/actions/{uuid}')), timeout=180, every=1)
    result = value.get('result') or {}
    if value['status'] != 'completed' or result.get('refused'):
        raise Failed(f"arbitre en Starfinder : {value['status']}{reason(value)}, refus {result.get('refused')}")
    events = result.get('events') or []
    modes = [(e.get('data') or {}).get('mode') for e in events if e.get('event') == 'roll']
    cited = [e.get('data') or {} for e in events if e.get('event') == 'rule.cited']
    module = next((c for c in cited if c.get('ref') == 'rules:module/resolution'), None)
    if not modes or set(modes) != {'normal'}:
        raise Failed(f'arbitre en Starfinder : jets {modes}, au lieu de jets en mode normal seul')
    if not module or module.get('edition_id') != STARFINDER or 'ORC' not in json.dumps(module.get('license')):
        raise Failed(f"arbitre en Starfinder : règle du module non citée ({[c.get('ref') for c in cited]})")
    if result.get('degree') not in SF_DEGREES:
        raise Failed(f"arbitre en Starfinder : degré {result.get('degree')!r}, au lieu d'un des quatre degrés du module")
    return (f"fouille de Nadia résolue par l'arbitre : {len(modes)} jet(s) en mode normal, module Starfinder cité (ORC), "
            f"degré {result['degree']}")


def check_systems_hidden_roll(d):
    """SR-1 : l'issue d'un jet caché à difficulté vient du moteur de la campagne. Le MJ de la partie Starfinder lance en
    secret 1d20+15 contre DD 15 avec son vrai dé : un 10 est un succès critique, un 1 un échec ; le joueur ne reçoit ni DD,
    ni issue, ni degré avant la révélation."""
    g, game = d.games['sf'], 'sf'
    gm, player = g['gm'], g['players'][0]
    secret, outcomes = set(), []
    for face in (10, 1):
        rolled = d.table(game, gm, 'POST', '/hidden-rolls', {
            'operation_id': str(uuid4()), 'kind': 'secret', 'expression': '1d20+15', 'difficulty': 15, 'entered': [face],
            'label': 'Acrobaties du pirate', 'lang': 'fr'}, what=f'jet caché Starfinder, dé {face}')
        secret.add(rolled['hidden_roll_id'])
        outcomes.append(rolled.get('outcome'))
        if (rolled.get('result') or {}).get('outcome_source') != 'rules':
            raise Failed(f"jet caché Starfinder : issue prise {(rolled.get('result') or {}).get('outcome_source')!r}, "
                         'au lieu du moteur de règles')
    if outcomes != ['critical_success', 'failure']:
        raise Failed(f'jet caché Starfinder, +15 contre DD 15 : {outcomes} au dé de 10 puis de 1, '
                     'au lieu de [critical_success, failure]')
    seen = d.table(game, player, 'GET', '/hidden-rolls?recent=true')
    items = seen.get('items') if isinstance(seen, dict) else seen
    shown = {item.get('hidden_roll_id'): item for item in items or [] if isinstance(item, dict)}
    # Le joueur reçoit le jet comme un simple indicateur : sans lui, rien ne prouve que le contrôle a regardé le bon jet.
    if not secret <= set(shown):
        raise Failed(f"jet caché Starfinder : l'indicateur de {len(secret - set(shown))} jet(s) du MJ manque dans la liste "
                     f"du joueur, la fuite ne peut pas être contrôlée ({sorted(shown)})")
    for ident in secret:
        item = shown[ident]
        if any(item.get(k) is not None for k in ('difficulty', 'dc', 'outcome', 'degree', 'result')):
            raise Failed(f"jet caché Starfinder : le joueur voit la difficulté ou l'issue avant la révélation "
                         f"({sorted(k for k in item if item.get(k) is not None)})")
    return f'Starfinder : jet caché +15 contre DD 15, dé de 10 {outcomes[0]}, dé de 1 {outcomes[1]}, rien chez le joueur avant la révélation'


# ------------------------------------------------------------------------------------------------ partage d'univers (lot 5)
# CDC « Partage d'univers, monde partagé et co-création » : « L'Archipel des Vents », univers de test de la recette
# (preprod.RECETTE_UNIVERSES) créé par `createur` s'il manque, avec un scénario qu'il garde (« La Couronne volée ») et un
# scénario qu'il partage à part (« La Foire aux vents »). `ami` le reçoit par un lien du hub et le fait jouer (MJ humain),
# `createur` y est joueur ; les deux campagnes vivent dans un monde partagé ; `co-createur` et `contributeur` créent avec
# lui. Comptes de joueurs : aucun ne mène déjà une partie (ART-10). Le MJ IA (rumeur, requêtes au modèle) est vérifié sur
# la vraie pile locale par recette/test_partage_univers.py.
SHARE_SLUG = 'archipel-des-vents'
SHARE_U = 'universe/' + SHARE_SLUG
SHARE_BASE = f'/api/v1/universes/{SHARE_SLUG}'
SHARE_KEPT, SHARE_SHARED = 'scenario/la-couronne-volee', 'scenario/la-foire-aux-vents'
SHARE_KEPT_IDS = (SHARE_KEPT, 'act/le-vol', 'scene/la-salle-du-tresor', 'clue/le-sceau-brise',
                  'encounter/les-gardes-du-chancelier')
SHARE_KEPT_TEXTS = ('Couronne volée', 'Salle du trésor', 'chancelier Morvan', 'sceau brisé', 'Gardes du chancelier')
SHARE_CRYPT, SHARE_CRYPT_SECRET = 'location/la-crypte-des-marees', 'Sous la crypte dort le dernier vent captif'
SHARE_SUMMARY = "Le chancelier Morvan a fait tomber le roi pour s'emparer du trône"
SHARE_RUMOR = 'On raconte au port que le roi Aldric a perdu son trône'
SHARE_WORLD = 'archipel'


def _fr(text):
    return {'fr': text, 'en': text}


def _share_entity(kind, slug, name, data=None, **fields):
    return {'id': f'{kind}/{slug}', 'universe_id': SHARE_U, 'type': kind, 'name': _fr(name), 'data': data or {}, **fields}


SHARE_ENTITIES = (
    _share_entity('location', 'port-vent', 'Port-Vent', visibility='players', body=_fr('Le port aux mille girouettes.'),
                  field_visibility={'name': 'players', 'body': 'players'}),
    _share_entity('npc', 'roi-aldric', 'Le roi Aldric', visibility='players', field_visibility={'name': 'players'}),
    _share_entity('location', 'la-crypte-des-marees', 'La Crypte des marées', body=_fr(SHARE_CRYPT_SECRET + '.')),
    _share_entity('scenario', 'la-couronne-volee', 'La Couronne volée',
                  {'summary': _fr('Le chancelier Morvan vole la couronne pour renverser le roi.')}),
    _share_entity('act', 'le-vol', 'Le vol', {'scenario_id': SHARE_KEPT, 'position': 0}),
    _share_entity('scene', 'la-salle-du-tresor', 'La Salle du trésor',
                  {'act_id': 'act/le-vol', 'position': 0, 'location_id': 'location/port-vent'}),
    _share_entity('clue', 'le-sceau-brise', 'Le sceau brisé', {'scene_id': 'scene/la-salle-du-tresor', 'position': 0,
                                                              'text': _fr('Un sceau brisé aux armes du chancelier Morvan.')}),
    _share_entity('encounter', 'les-gardes-du-chancelier', 'Les Gardes du chancelier', {
        'scene_id': 'scene/la-salle-du-tresor', 'position': 1,
        'creatures': [{'rules_ref': {'ref': 'rules:monster/bandit', 'edition_id': preprod.EDITION}, 'count': 2}]}),
    _share_entity('scenario', 'la-foire-aux-vents', 'La Foire aux vents',
                  {'summary': _fr("Une foire où l'on vend du vent en bouteille.")}),
    _share_entity('act', 'la-foire', 'La foire', {'scenario_id': SHARE_SHARED, 'position': 0}),
    _share_entity('scene', 'la-grand-place', 'La Grand-Place',
                  {'act_id': 'act/la-foire', 'position': 0, 'location_id': 'location/port-vent'},
                  body=_fr('Les marchands crient sur la Grand-Place.')),
    _share_entity('lore', 'la-legende-des-vents', 'La légende des vents', visibility='players'),
)
SHARE_RELATIONS = (('legende-tresor', 'lore/la-legende-des-vents', 'scene/la-salle-du-tresor', 'related_to'),
                   ('roi-port', 'npc/roi-aldric', 'location/port-vent', 'located_in'))


def share_leaks(value, secrets=SHARE_KEPT_IDS + SHARE_KEPT_TEXTS):
    """Ce que `value` (réponse décodée) contient des `secrets`, clés comprises, sans tenir compte de la casse."""
    text = json.dumps(value, ensure_ascii=False).lower()
    return [secret for secret in secrets if secret.lower() in text]


def share_ids(page):
    return {item.get('id') for item in (page or {}).get('items') or []}


def share_browser(d, role, method, path, body=None, accepted=(200, 201), what=None):
    """Page « Co-création » du hub ouverte par la session du navigateur du compte (cookie et CSRF)."""
    status, value = d.team[role].browser(method, path, body)
    if status not in accepted:
        raise Failed(f'{what or method + " " + path} : HTTP {status}{reason(value)}')
    return value


def share_link(d, scenario=None):
    """Lien de partage du créateur, consommé par l'ami (PU-1) ; un lien vers un contenu privé est refusé."""
    link = share_browser(d, 'createur', 'POST', f'{SHARE_BASE}/share-links', {'scenario_id': scenario}, what='lien de partage')
    accepted = share_browser(d, 'ami', 'POST', '/api/v1/share-links/accept', {'token': link['token']}, what='lien reçu')
    if accepted.get('universe_id') != SHARE_U:
        raise Failed(f'lien de partage reçu pour {accepted.get("universe_id")}')


def setup_sharing(d):
    """L'Archipel (créé s'il manque, fiches 409 si déjà là) repart d'un partage privé, sans co-créateur ; l'ami le reçoit
    par deux liens (univers, « La Foire aux vents ») ; deux parties au MJ humain : celle de l'ami dans l'univers reçu
    (le créateur y est joueur), celle du créateur (« La Couronne volée », co-createur joueur), reliées au même monde."""
    gm = 'createur'
    status, _ = d.team[gm].api('GET', 'codex', SHARE_BASE)
    if status == 404:
        d.call(gm, 'POST', 'codex', '/api/v1/universes', {
            'id': SHARE_U, 'owner_sub': d.team[gm].sub, 'edition_id': preprod.EDITION,
            'name': {'fr': "L'Archipel des Vents", 'en': 'The Wind Archipelago'},
            'description': _fr('Des îles balayées par des vents qu’on dit vivants.')}, what='univers de l’Archipel')
        d.team[gm].forget()
    for entity in SHARE_ENTITIES:
        status, _ = d.team[gm].api('POST', 'codex', f'{SHARE_BASE}/entities', entity)
        expect(status, (201, 409), f"fiche {entity['id']} de l'Archipel")
    for slug, source, target, kind in SHARE_RELATIONS:
        status, _ = d.team[gm].api('POST', 'codex', f'{SHARE_BASE}/relations', {
            'id': 'relation/' + slug, 'universe_id': SHARE_U, 'source_id': source, 'target_id': target, 'kind': kind})
        expect(status, (201, 409), f'relation {slug} de l’Archipel')
    hub = SHARE_BASE  # réglages du partage et invités : mêmes chemins au hub, session du navigateur
    for level in ({'level': 'private', 'scenario_id': SHARE_SHARED}, {'level': 'private'}):
        share_browser(d, gm, 'PUT', f'{hub}/sharing', level, what='partage remis à privé')
    for member in share_browser(d, gm, 'GET', f'{hub}/co-creators', what='co-créateurs').get('items') or []:
        share_browser(d, gm, 'DELETE', f"{hub}/co-creators/{member['user_id'].removeprefix('user/')}", what='retrait d’un invité')
    status, value = d.team[gm].browser('POST', f'{hub}/share-links', {})
    d.games['partage'] = {'private_link': (status, error_code(value))}  # privé : un lien ne donnerait rien (PU-1)
    for level in ({'level': 'people'}, {'level': 'people', 'scenario_id': SHARE_SHARED}):
        share_browser(d, gm, 'PUT', f'{hub}/sharing', level, what='partage avec des personnes choisies')
        share_link(d, level.get('scenario_id'))
    d.team['ami'].forget()
    d.games['partage-ami'] = d.open_game('ami', 'human', ['createur'], SHARE_SLUG,
                                         scenario={'id': 'codex:' + SHARE_SHARED, 'name': 'La Foire aux vents'})
    d.start_game('partage-ami', 'human')
    d.games['partage-createur'] = d.open_game(gm, 'human', ['co-createur'], SHARE_SLUG,
                                              scenario={'id': 'codex:' + SHARE_KEPT, 'name': 'La Couronne volée'})
    d.start_game('partage-createur', 'human')
    for role in ('ami', 'createur', 'co-createur'):
        d.team[role].forget()  # les jetons portent les nouvelles campagnes
    d.call(gm, 'PUT', 'codex', f'{SHARE_BASE}/worlds/{SHARE_WORLD}', {'name': "L'Archipel commun"}, what='monde partagé')
    for game in ('partage-createur', 'partage-ami'):
        d.call(gm, 'POST', 'codex', f'{SHARE_BASE}/worlds/{SHARE_WORLD}/campaigns',
               {'campaign_ref': d.games[game]['campaign']}, what='campagne reliée au monde')


def check_share_no_scenario(d):
    """PU-1 à PU-4, PU-6, PU-13, PU-16 (§ 13, n° 1, 2 et 5) : l'univers reçu sans le scénario gardé, crédité au créateur ;
    le créateur joueur chez l'ami n'a que la vue joueur ; le retrait ne change pas la campagne en cours."""
    if d.games['partage']['private_link'] != (409, 'sharing_private'):
        raise Failed(f"lien vers un univers privé : {d.games['partage']['private_link']}, au lieu du refus sharing_private")
    ami, g = 'ami', d.games['partage-ami']
    campaign = f"campaign_ref={g['campaign']}"
    universe = d.call(ami, 'GET', 'codex', SHARE_BASE, what='univers reçu')
    if universe.get('creator_sub') != d.team['createur'].sub:
        raise Failed(f"univers reçu crédité à {universe.get('creator_sub')}, pas à son créateur")
    credits = share_browser(d, ami, 'GET', f'{SHARE_BASE}/credits', what='crédits')
    if credits.get('creator') != d.team['createur'].name:
        raise Failed(f"crédits de l'univers reçu : {credits}")
    # Dans sa campagne, l'ami voit le secret de l'univers (PU-4), jamais le scénario gardé (PU-3) : fiche, liste, relations.
    crypt = d.call(ami, 'GET', 'codex', f'{SHARE_BASE}/entities/{SHARE_CRYPT}?{campaign}&lang=fr', what='secret de l’univers')
    listed = d.call(ami, 'GET', 'codex', f'{SHARE_BASE}/entities?{campaign}&limit=200', what='fiches de la campagne')
    relations = d.call(ami, 'GET', 'codex', f'{SHARE_BASE}/relations?{campaign}&limit=200', what='relations')
    if SHARE_CRYPT_SECRET not in json.dumps(crypt, ensure_ascii=False) or SHARE_SHARED not in share_ids(listed):
        raise Failed('le MJ de la campagne ne voit pas le secret de l’univers ou le scénario partagé à part')
    hidden = [rid for rid in SHARE_KEPT_IDS if d.team[ami].api('GET', 'codex', f'{SHARE_BASE}/entities/{rid}?{campaign}')[0] != 404]
    found = share_leaks(listed) + share_leaks(relations)
    if hidden or found or share_ids(relations) != {'relation/roi-port'}:
        raise Failed(f'scénario gardé visible de l’ami : fiches {hidden}, traces {found}, relations {sorted(share_ids(relations))}')
    # Le créateur, joueur dans la campagne de l'ami : vue joueur seulement (PU-6). Témoin : le lieu que l'ami révèle.
    d.call(ami, 'POST', 'codex', f'{SHARE_BASE}/revelations', {'resource_id': 'location/port-vent',
                                                              'campaign_ref': g['campaign'], 'scope': 'all_fields'},
           what='Port-Vent révélé aux joueurs')
    seen = d.call('createur', 'GET', 'codex', f'{SHARE_BASE}/entities?{campaign}&limit=200', what='vue joueur du créateur')
    refused = [rid for rid in (SHARE_CRYPT, SHARE_SHARED) + SHARE_KEPT_IDS
               if d.team['createur'].api('GET', 'codex', f'{SHARE_BASE}/entities/{rid}?{campaign}')[0] != 404]
    if share_ids(seen) != {'location/port-vent'} or refused:
        raise Failed(f'créateur joueur chez l’ami : voit {sorted(share_ids(seen))}, fiches non refusées {refused}')
    # Retrait (PU-16) : la campagne en cours garde sa version ; plus de catalogue ni de nouvelle partie.
    share_browser(d, 'createur', 'PUT', f'{SHARE_BASE}/sharing', {'level': 'private'}, what='retrait du partage')
    d.team[ami].forget()
    after = d.call(ami, 'GET', 'codex', f'{SHARE_BASE}/entities/{SHARE_CRYPT}?{campaign}&lang=fr', what='campagne après retrait')
    status, value = d.team[ami].api('POST', 'hub', '/api/v1/games', {
        'universe_ref': 'codex:' + SHARE_U, 'edition_id': preprod.EDITION, 'gm_type': 'human', 'expected_players': 1,
        'lang': 'fr', 'scenario': {'id': 'codex:' + SHARE_SHARED, 'name': 'La Foire aux vents'}})
    code = error_code(value) or ((value or {}).get('error') or {}).get('code')
    if after.get('revision') != crypt.get('revision') or after.get('body') != crypt.get('body') or (status, code) != (
            422, 'invalid_reference'):  # le refus du hub, pas un service injoignable ni une autre partie déjà menée
        raise Failed(f'après le retrait : révision {crypt.get("revision")} → {after.get("revision")}, nouvelle partie '
                     f'HTTP {status} {code}, au lieu du refus invalid_reference')
    return (f"Archipel reçu par lien, crédité à {credits['creator']} ; dans sa campagne, l'ami voit la crypte et « La Foire "
            f"aux vents », aucune des {len(SHARE_KEPT_IDS)} fiches de « La Couronne volée » ; le créateur joueur n'y voit que "
            f"Port-Vent révélé ; partage retiré : campagne inchangée, nouvelle partie refusée ({code})")


def world_event(d, role, game, proposal, what):
    campaign = d.games[game]['campaign']
    created = d.call(role, 'POST', 'codex', f'{SHARE_BASE}/world/events?campaign_ref={campaign}',
                     {'proposals': [proposal]}, what=f'{what} proposé')['created'][0]
    return d.call(role, 'POST', 'codex', f"{SHARE_BASE}/world/events/{created['id'].removeprefix('event/')}/validate"
                  f'?campaign_ref={campaign}', {'decision': 'official'}, what=f'{what} validé')


def check_share_world(d):
    """PU-8 à PU-12 (§ 13, n° 3) : un événement validé dans A est une nouvelle pour B ; le même PNJ touché par B avant de
    l'avoir vue est un conflit que le créateur tranche ; rien ne dit à B d'où vient la nouvelle."""
    b = d.games['partage-ami']
    official = world_event(d, 'createur', 'partage-createur', {
        'title': 'Le roi Aldric renversé', 'summary': SHARE_SUMMARY, 'rumor': SHARE_RUMOR, 'resource_ids': ['npc/roi-aldric']},
        'événement de la campagne du créateur')
    clash = world_event(d, 'ami', 'partage-ami', {
        'title': 'Le roi Aldric assassiné', 'summary': 'Tué à la foire par un marchand de vent.',
        'rumor': 'Le roi serait mort à la foire.', 'resource_ids': ['npc/roi-aldric']}, 'événement de la campagne de l’ami')
    if official.get('status') != 'official' or clash.get('status') != 'conflict':
        raise Failed(f"événements : {official.get('status')} dans A, {clash.get('status')} dans B (attendu : official, conflict)")
    conflicts = d.call('createur', 'GET', 'codex', f'{SHARE_BASE}/world-events', what='conflits du monde')
    mine = next((e for e in conflicts.get('items') or [] if e['id'] == clash['id']), {})
    if mine.get('conflict_with') != [official['id']] or mine.get('origin_campaign_ref') != b['campaign']:
        raise Failed(f'conflit vu du créateur : {mine}')
    d.call('createur', 'POST', 'codex', f"{SHARE_BASE}/world-events/{clash['id'].removeprefix('event/')}/resolve",
           {'decision': 'rejected'}, what='conflit tranché')
    news = d.call('ami', 'GET', 'codex', f"{SHARE_BASE}/world/news?campaign_ref={b['campaign']}", what='nouvelles du monde')
    items = [(e.get('title'), e.get('rumor'), e.get('origin')) for e in news.get('items') or []]
    if items != [('Le roi Aldric renversé', SHARE_RUMOR, 'other')] or 'origin_campaign_ref' in json.dumps(news):
        raise Failed(f'nouvelles de la campagne de l’ami : {items}')
    status, _ = d.team['createur'].api('GET', 'codex', f"{SHARE_BASE}/world?campaign_ref={b['campaign']}")
    if status != 404:
        raise Failed(f'le créateur, joueur dans la campagne de l’ami, lit son monde (HTTP {status})')
    d.call('ami', 'POST', 'codex', f"{SHARE_BASE}/world/news/seen?campaign_ref={b['campaign']}",
           {'upto_seq': news['upto_seq']}, what='nouvelles vues')
    left = d.call('ami', 'GET', 'codex', f"{SHARE_BASE}/world/news?campaign_ref={b['campaign']}", what='nouvelles restantes')
    if left.get('items'):
        raise Failed('nouvelles encore à voir après les avoir marquées vues')
    return ('roi renversé dans la campagne du créateur, officiel ; le même roi tué chez l’ami : conflit, tranché par le '
            'créateur ; l’ami reçoit la nouvelle et sa rumeur, sans savoir d’où elle vient ; le créateur joueur n’y voit rien')


def check_share_cocreation(d):
    """PU-17 à PU-21 (§ 13, n° 4) : le contributeur propose, la co-créatrice valide ; historique, retour en arrière,
    crédits ; enregistrer sur une version dépassée est refusé."""
    for role, kind in (('co-createur', 'co_creator'), ('contributeur', 'contributor')):
        invited = share_browser(d, 'createur', 'POST', f'{SHARE_BASE}/invitations', {'role': kind}, what=f'invitation {kind}')
        share_browser(d, role, 'POST', '/api/v1/universe-invitations/accept', {'token': invited['token']},
                      what=f'invitation acceptée par {role}')
        d.team[role].forget()
    slug = 'souffleurs-' + uuid4().hex[:6]  # une faction par exécution : l'univers de test garde celles des précédentes
    faction = _share_entity('faction', slug, 'Les Souffleurs', body=_fr('Guilde qui met le vent en bouteille.'))
    status, proposed = d.team['contributeur'].api('POST', 'codex', f'{SHARE_BASE}/entities', faction)
    direct = d.team['co-createur'].api('GET', 'codex', f'{SHARE_BASE}/entities/faction/{slug}')[0]
    if status != 202 or not (proposed or {}).get('pending_change') or direct != 404:
        raise Failed(f'écriture du contributeur : HTTP {status}, faction visible avant validation : {direct != 404}')
    pending = d.call('co-createur', 'GET', 'codex', f'{SHARE_BASE}/pending-changes', what='propositions')
    mine = next((p for p in pending.get('items') or [] if p.get('resource_id') == f'faction/{slug}'), None)
    if not mine or mine.get('proposed_by_name') != d.team['contributeur'].name:
        raise Failed(f'proposition du contributeur absente ou sans son nom : {mine}')
    pid = mine['id'].split('/', 1)[-1]
    if d.team['contributeur'].api('POST', 'codex', f'{SHARE_BASE}/pending-changes/{pid}/decision',
                                  {'decision': 'accept'})[0] not in (403, 404):
        raise Failed('le contributeur a validé sa propre proposition')
    d.call('co-createur', 'POST', 'codex', f'{SHARE_BASE}/pending-changes/{pid}/decision', {'decision': 'accept'},
           what='proposition validée')
    history = d.call('createur', 'GET', 'codex', f'{SHARE_BASE}/history?resource_id=faction/{slug}', what='historique')
    entry = (history.get('items') or [{}])[0]
    who = ((entry.get('author') or {}).get('name'), (entry.get('proposed_by') or {}).get('name'))
    if who != (d.team['co-createur'].name, d.team['contributeur'].name):
        raise Failed(f'historique de la faction : auteur et proposant {who}')
    king = d.call('co-createur', 'GET', 'codex', f'{SHARE_BASE}/entities/npc/roi-aldric', what='roi Aldric')
    d.call('co-createur', 'PATCH', 'codex', f'{SHARE_BASE}/entities/npc/roi-aldric',
           {'expected_revision': king['revision'], 'body': _fr('Un roi déchu.')}, what='roi modifié')
    stale, _ = d.team['createur'].api('PATCH', 'codex', f'{SHARE_BASE}/entities/npc/roi-aldric',
                                      {'expected_revision': king['revision'], 'body': _fr('Version sur l’ancienne.')})
    last = (d.call('createur', 'GET', 'codex', f'{SHARE_BASE}/history?resource_id=npc/roi-aldric', what='historique du roi')
            .get('items') or [{}])[0]
    now = d.call('createur', 'GET', 'codex', f'{SHARE_BASE}/entities/npc/roi-aldric', what='roi relu')
    d.call('createur', 'POST', 'codex', f"{SHARE_BASE}/history/{last.get('seq')}/restore",
           {'expected_revision': now['revision']}, what='retour en arrière')
    back = d.call('createur', 'GET', 'codex', f'{SHARE_BASE}/entities/npc/roi-aldric', what='roi rétabli')
    credits = share_browser(d, 'createur', 'GET', f'{SHARE_BASE}/credits', what='crédits')
    names = (credits.get('creator'), credits.get('co_creators'), credits.get('contributors'))
    expected = (d.team['createur'].name, [d.team['co-createur'].name], [d.team['contributeur'].name])
    if stale != 409 or back.get('body') != king.get('body') or names != expected:
        raise Failed(f'version dépassée HTTP {stale}, retour en arrière {back.get("body") == king.get("body")}, crédits {names}')
    return ('faction du contributeur en attente puis validée par la co-créatrice ; historique : auteur et proposant ; '
            'version dépassée refusée (409), retour en arrière ; crédits : créateur, co-créatrice, contributeur')


# ------------------------------------------------------------------------------------------------ cartes 3D (lot 5)
# CDC « Décors et cartes de combat en 3D » : univers de test `demo-<12 hex>` créé par `createur` à chaque exécution (motif
# admis par `preprod verify`), avec deux scènes à rencontre sans carte : la crypte (un créateur avec Claude et Blender) et
# la chapelle (sans Blender). Les paquets sont ceux du kit d'export, construits sous Blender (recette/fixtures/) ; la
# passerelle du créateur, l'adresse d'envoi et le rejet d'un paquet incomplet sont vérifiés sur la vraie pile locale par
# recette/test_cartes_3d.py. `createur` mène la partie, `ami` joue.
MAP3D_FIXTURES = ROOT / 'recette/fixtures'
MAP3D_W, MAP3D_H, MAP3D_DOOR_AT = 14, 10, (10, 4)
MAP3D_HIDDEN = ('scene.blend', 'controle.png', 'gm:piege', 'gm:tresor', 'gm.piege', 'gm.tresor')


def map3d_package(name):
    """Zip d'un paquet du kit, et son `carte.json` décodé."""
    import io
    import zipfile
    raw = (MAP3D_FIXTURES / f'carte3d-{name}.zip').read_bytes()
    return base64.b64encode(raw).decode(), json.loads(zipfile.ZipFile(io.BytesIO(raw)).read('carte.json'))


def map3d_send(d, package, **options):
    """L'IA du créateur envoie un paquet (`POST /maps/3d`) ; le rapport de la carte rendue."""
    g = d.games['cartes3d']
    return d.call('createur', 'POST', 'codex', f"/api/v1/universes/{g['slug']}/maps/3d",
                  {'package_base64': package, **options}, what='envoi du paquet de la carte 3D')


def map3d_controls(card):
    return [(c['code'], c['element']) for c in card['scene3d']['report']['controls']]


def setup_maps3d(d):
    """Univers de test de l'exécution, ses deux scènes à rencontre et leurs lieux, sans aucune carte."""
    slug = 'demo-' + uuid4().hex[:12]
    universe = 'universe/' + slug
    d.call('createur', 'POST', 'codex', '/api/v1/universes', {
        'id': universe, 'owner_sub': d.team['createur'].sub, 'edition_id': preprod.EDITION,
        'name': _fr('La crypte oubliée'), 'description': _fr('Univers de test des cartes 3D.')}, what='univers des cartes 3D')
    d.team['createur'].forget()  # le nouveau jeton porte l'univers créé
    bandits = [{'rules_ref': {'ref': 'rules:monster/bandit', 'edition_id': preprod.EDITION}, 'count': 2}]
    fiches = [('scenario', 'la-crypte-oubliee', 'La crypte oubliée', {'summary': _fr('Une crypte sous le phare.')}),
              ('act', 'la-descente', 'La descente', {'scenario_id': 'scenario/la-crypte-oubliee', 'position': 0})]
    for position, (place, name) in enumerate((('crypte', 'Crypte du phare'), ('chapelle', 'Chapelle du quai'))):
        fiches += [('location', place, name, {}),
                   ('scene', f'la-{place}', name, {'act_id': 'act/la-descente', 'position': position,
                                                    'location_id': f'location/{place}', 'npc_ids': []}),
                   ('encounter', f'{place}-gardee', 'Gardes', {'scene_id': f'scene/la-{place}', 'position': 0,
                                                                'creatures': bandits})]
    for kind, ident, name, data in fiches:
        d.call('createur', 'POST', 'codex', f'/api/v1/universes/{slug}/entities', {
            'id': f'{kind}/{ident}', 'universe_id': universe, 'type': kind, 'name': _fr(name), 'data': data,
            'visibility': 'gm'}, what=f'fiche {kind}/{ident}')
    d.games['cartes3d'] = {'slug': slug, 'universe': universe}


def map3d_tasks(d, state):
    g = d.games['cartes3d']
    items = d.call('createur', 'GET', 'codex', f"/api/v1/universes/{g['slug']}/tasks?kind=map_3d", what='cartes à construire')
    return [item['target_id'] for item in items.get('items') or [] if item['state'] == state]


def check_maps3d_fallback(d):
    """DC-15, DC-16 (§ 14, n° 4) : sans carte, les deux lieux sont des cartes à construire ; la préparation écrit, avant la
    scène, une carte 2D de secours pour chacun ; elle reste une carte à construire en 3D."""
    g = d.games['cartes3d']
    base = f"/api/v1/universes/{g['slug']}"
    before = map3d_tasks(d, 'todo')
    if not {'location/crypte', 'location/chapelle'} <= set(before):
        raise Failed(f'lieux sans carte absents des cartes à construire : {before}')
    owners = [f"{g['universe']}:scene/la-crypte", f"{g['universe']}:scene/la-chapelle"]

    def ready():
        d.prepare(owners)
        found = {m['id']: m for m in d.call('createur', 'GET', 'codex', f'{base}/maps').get('items') or []}
        return found if {'map/crypte', 'map/chapelle'} <= set(found) else None
    d.wait('cartes 2D de secours des deux scènes', ready, timeout=240, every=3)
    for slug in ('crypte', 'chapelle'):
        card = d.call('createur', 'GET', 'codex', f'{base}/maps/{slug}', what=f'carte de secours {slug}')
        if card.get('way') != '2d' or not (card.get('origin') or {}).get('fallback'):
            raise Failed(f'carte {slug} : voie {card.get("way")}, secours {(card.get("origin") or {}).get("fallback")}')
    after = map3d_tasks(d, 'todo')
    if not {'map/crypte', 'map/chapelle'} <= set(after) or 'location/crypte' in after:
        raise Failed(f'cartes de secours absentes des cartes à construire : {after}')
    g['revision'] = d.call('createur', 'GET', 'codex', f'{base}/maps/crypte')['revision']
    return ('les lieux de la crypte et de la chapelle sont des cartes à construire ; la préparation écrit une carte 2D de '
            'secours pour chacun avant la scène, toujours à construire en 3D')


def check_maps3d_crypt(d):
    """DC-1, DC-7, DC-14 (§ 14, n° 1) : le paquet de la crypte remplace la carte de secours, murs, porte secrète et lumières
    viennent de la scène, aucun contrôle en défaut ; la chapelle, sans Blender, reste en 2D."""
    g = d.games['cartes3d']
    base = f"/api/v1/universes/{g['slug']}"
    if 'revision' not in g:
        raise Failed('dépend de l’étape « carte 2D de secours » (carte de la crypte absente)')
    package, manifest = map3d_package('crypte')
    card = map3d_send(d, package, expected_revision=g['revision'])
    secret = [w for w in card.get('walls') or [] if w.get('secret')]
    kinds = [w['kind'] for w in card.get('walls') or []]
    if card.get('way') != '3d' or card.get('version') != 2:
        raise Failed(f'carte reçue : voie {card.get("way")}, version {card.get("version")}')
    if map3d_controls(card):
        raise Failed(f'contrôles à la réception : {map3d_controls(card)}')
    if len(secret) != 1 or secret[0].get('discovered') or kinds.count('door') != 2 or len(card.get('lights') or []) != 2 \
            or len(card['walls']) != len(manifest['walls']):
        raise Failed(f'murs de la scène : {len(card.get("walls") or [])} dont portes {kinds.count("door")}, secrètes {len(secret)}')
    g['secret_wall'] = secret[0]['id']
    d.call('createur', 'PATCH', 'codex', f'{base}/maps/crypte', {'expected_revision': card['revision'], 'visibility': 'players'},
           what='crypte publiée aux joueurs')
    chapel = d.call('createur', 'GET', 'codex', f'{base}/maps/chapelle', what='carte de la chapelle')
    if chapel.get('way') != '2d' or 'map/crypte' not in map3d_tasks(d, 'ready') or 'map/chapelle' not in map3d_tasks(d, 'todo'):
        raise Failed('la chapelle, sans Blender, n’est pas restée une carte 2D à construire')
    g['crypt'] = True
    return (f'crypte en 3D (version 2) sans contrôle en défaut : {len(card["walls"])} murs dont 2 portes (1 secrète) et '
            '2 lumières tirés de la scène ; la chapelle reste en 2D, à construire')


def check_maps3d_table(d):
    """DC-4, DC-18 à DC-20 (§ 14, n° 3) : à la table, l'ambiance suit l'horloge ; la porte secrète n'existe pour le joueur
    qu'une fois découverte ; ni la scène, ni le rendu de contrôle, ni un calque du MJ ne lui arrivent."""
    g = d.games['cartes3d']
    if not g.get('crypt') or not g.get('glade'):
        raise Failed('dépend des étapes « crypte en 3D » et « clairière » (cartes 3D absentes avant la partie)')
    game = d.open_game('createur', 'human', ['ami'], g['slug'],
                       scenario={'id': 'codex:scenario/la-crypte-oubliee', 'name': 'La crypte oubliée'})
    d.games['cartes3d'] = g | game
    d.start_game('cartes3d', 'human')
    for role in ('createur', 'ami'):
        d.team[role].forget()
    d.present('cartes3d')
    hero = d.games['cartes3d']['characters']['ami']
    d.gm_write('cartes3d', 'PATCH', '/map', {'map': {'width': MAP3D_W, 'height': MAP3D_H}})
    d.gm_write('cartes3d', 'POST', '/tokens', {'source_ref': hero, 'name': {'fr': 'ami'}, 'x': MAP3D_DOOR_AT[0],
                                                'y': MAP3D_DOOR_AT[1], 'visibility': 'public'})
    d.gm_write('cartes3d', 'PUT', '/walls', {'source': 'codex:map/crypte'})

    def view(role='ami'):
        return d.table('cartes3d', role, 'GET', '/state')

    def layers(role='ami'):
        return {layer['element']: layer for layer in (view(role).get('scene3d') or {}).get('layers') or []}

    def at(hour):  # l'horloge ne fait qu'avancer
        now = view('createur')['clock']['seconds']
        d.gm_write('cartes3d', 'POST', '/clock', {'seconds': (hour * 3600 - now) % 86400})
        return (view().get('scene3d') or {}).get('ambiance')
    seen = [(hour, at(hour)) for hour in (0, 12, 18)]
    if seen != [(0, 'nuit'), (12, 'jour'), (18, 'crepuscule')]:
        raise Failed(f'ambiance selon l’horloge (heure, ambiance) : {seen}')
    at(0)
    mine, gm = layers(), layers('createur')
    if 'door:entree' not in mine or 'door:secrete' in mine or [name for name in mine if name.startswith('gm:')]:
        raise Failed(f'calques reçus par le joueur : {sorted(mine)}')
    if not {'door:secrete', 'gm:piege', 'gm:tresor'} <= set(gm):
        raise Failed(f'calques réservés absents de la vue du MJ : {sorted(gm)}')
    before = json.dumps([view(), d.events('cartes3d', 'ami')], ensure_ascii=False)
    found = [word for word in ('secrete', *MAP3D_HIDDEN) if word in before]
    if found:
        raise Failed(f'secret reçu par le joueur avant la découverte : {found}')
    glade = d.call('ami', 'GET', 'codex', f"/api/v1/universes/{g['slug']}/maps/clairiere?campaign_ref={d.games['cartes3d']['campaign']}",
                   what='clairière vue du joueur')
    if 'region' in json.dumps(glade.get('scene3d') or {}):
        raise Failed('le joueur reçoit le lien de la clairière avec la région')
    d.gm_write('cartes3d', 'POST', '/doors', {'wall_id': g['secret_wall'], 'discovered': True})
    if (layers().get('door:secrete') or {}).get('state') != 'closed':
        raise Failed(f'porte secrète découverte, calque absent de la vue du joueur : {sorted(layers())}')
    after = json.dumps([view(), d.events('cartes3d', 'ami')], ensure_ascii=False)
    found = [word for word in MAP3D_HIDDEN if word in after]
    if found:
        raise Failed(f'secret reçu par le joueur : {found}')
    return ('la nuit affiche l’ambiance nuit, le jour et le crépuscule suivent l’horloge ; le joueur ne reçoit ni la porte '
            'secrète avant sa découverte (calque envoyé à la découverte), ni la scène 3D, ni le rendu de contrôle, ni le '
            'piège ou le trésor du MJ, que le MJ voit ; le lien de la clairière avec la région lui reste caché')


def check_maps3d_region(d):
    """DC-11 (§ 14, n° 2) : la clairière découpée dans la vallée est cohérente avec la carte de région ; une emprise deux fois
    trop large est signalée sans bloquer."""
    g = d.games['cartes3d']
    base = f"/api/v1/universes/{g['slug']}"
    package, valley = map3d_package('vallee')
    region = map3d_send(d, package, visibility='players')
    if region.get('level') != 'region' or [c for c in map3d_controls(region) if c[0] in ('aucun_mur', 'ambiance_manquante')]:
        raise Failed(f'carte de région : niveau {region.get("level")}, contrôles {map3d_controls(region)}')
    package, glade = map3d_package('clairiere')
    card = map3d_send(d, package, visibility='players')
    link = (card['scene3d'].get('region') or {})
    bbox = link.get('bbox') or []
    cell = glade['grid']['cell_m']
    size = [(bbox[2] - bbox[0]) * valley['grid']['cells'][0] * valley['grid']['cell_m'],
            (bbox[3] - bbox[1]) * valley['grid']['cells'][1] * valley['grid']['cell_m']] if len(bbox) == 4 else None
    wanted = [glade['grid']['cells'][0] * cell, glade['grid']['cells'][1] * cell]
    if link.get('map_id') != 'map/vallee' or not size or any(abs(a - b) > cell for a, b in zip(size, wanted)) \
            or [c for c in map3d_controls(card) if c[0].startswith(('region', 'decoupe'))]:
        raise Failed(f'clairière : lien {link}, emprise {size} m pour {wanted} m, contrôles {map3d_controls(card)}')
    wide = json.loads(json.dumps(glade))
    wide['region']['bbox'] = [bbox[0], bbox[1], bbox[0] + 2 * (bbox[2] - bbox[0]), bbox[1] + 2 * (bbox[3] - bbox[1])]
    import io
    import zipfile
    source = zipfile.ZipFile(io.BytesIO(base64.b64decode(package)))
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as archive:
        for item in source.namelist():
            archive.writestr(item, json.dumps(wide).encode() if item == 'carte.json' else source.read(item))
    current = d.call('createur', 'GET', 'codex', f'{base}/maps/clairiere')['revision']
    bad = map3d_send(d, base64.b64encode(out.getvalue()).decode(), expected_revision=current)
    if 'decoupe_incoherente' not in [code for code, _ in map3d_controls(bad)]:
        raise Failed(f'emprise deux fois trop large non signalée : {map3d_controls(bad)}')
    g['glade'] = True
    return (f'vallée (carte de région) et clairière découpée : emprise {size[0]:g} × {size[1]:g} m pour une grille de '
            f'{wanted[0]:g} × {wanted[1]:g} m, aucun contrôle en défaut ; emprise doublée signalée (decoupe_incoherente) '
            'sans bloquer')


SETUPS['systemes'] = setup_rules_systems
SETUPS['partage'] = setup_sharing
SETUPS['observateur'] = setup_observers
SETUPS['musique'] = setup_music
SETUPS['cartes3d'] = setup_maps3d

# ------------------------------------------------------------------------------------------------ direction artistique (lot 7)
# CDC « Direction artistique par univers » : univers de test `demo-<12 hex>` créé par `createur` à chaque exécution, avec
# un PNJ. Aucune image n'est générée ici (aucun coût) : les rendus, les jobs d'images, les portraits des joueurs et les
# interfaces des deux parties sont vérifiés sur la vraie pile locale par recette/test_direction_artistique.py.
ART_SHEET = {'images': {'style': {'fr': 'Science-fiction cyan, chrome poli', 'en': 'Cyan science fiction, polished chrome'},
                        'palette': ['#0e7490', '#67e8f9'], 'avoid': {'fr': 'Pierre et vitraux', 'en': 'Stone and stained glass'}},
             'interface': {'accent': '#22d3ee', 'title_font': 'Tektur'},
             'gm_notes': {'fr': 'SOUTE-DU-RESEAU-5530 : l’IA de la station ment', 'en': 'SOUTE-DU-RESEAU-5530: the station AI lies'}}


def setup_art_direction(d):
    slug = 'demo-' + uuid4().hex[:12]
    d.call('createur', 'POST', 'codex', '/api/v1/universes', {
        'id': 'universe/' + slug, 'owner_sub': d.team['createur'].sub, 'edition_id': preprod.EDITION,
        'name': _fr('Cyanide Station'), 'description': _fr('Univers de test de la direction artistique.')}, what='univers de style')
    d.team['createur'].forget()  # le nouveau jeton porte l'univers créé
    d.call('createur', 'POST', 'codex', f'/api/v1/universes/{slug}/entities', {
        'id': 'npc/gardien', 'universe_id': 'universe/' + slug, 'type': 'npc', 'name': _fr('Gardien'),
        'body': _fr('Un gardien méfiant.'), 'data': {}, 'visibility': 'gm'}, what='PNJ de l’univers de style')
    d.games['art'] = {'slug': slug}


def check_art_sheet(d):
    """DAU-1, DAU-17 à DAU-19, DAU-12 (§ 14) : la fiche se règle, l'accent trop proche d'une couleur de sens est corrigé ;
    une précision de style s'écrit sur un PNJ ; un compte sans rôle dans l'univers n'en lit ni la fiche ni la précision."""
    base = f"/api/v1/universes/{d.games['art']['slug']}"
    written = d.call('createur', 'PUT', 'codex', f'{base}/art-direction', ART_SHEET, what='fiche de style')
    accent = (written.get('adjusted') or {}).get('accent') or {}
    theme = d.call('createur', 'GET', 'codex', f'{base}/art-direction/theme', what='thème de l’interface')['theme'] or {}
    if written.get('revision') != 1 or not accent.get('applied') or accent['applied'] == accent.get('requested'):
        raise Failed(f'accent : demandé {accent.get("requested")}, gardé {accent.get("applied")}, révision {written.get("revision")}')
    if theme.get('accent') != accent['applied'] or theme.get('title_font') != 'Tektur':
        raise Failed(f'thème : accent {theme.get("accent")}, police {theme.get("title_font")}')
    precision = d.call('createur', 'PUT', 'codex', f'{base}/style-precisions/npc/gardien', {
        'mode': 'complete', 'text': _fr('Armure rouillée, visage couvert de cendres')}, what='précision de style du PNJ')
    status, stranger = d.team['ami'].api('GET', 'codex', f'{base}/art-direction')
    status_precision, _ = d.team['ami'].api('GET', 'codex', f'{base}/style-precisions/npc/gardien')
    if status != 404 or status_precision != 404 or 'SOUTE-DU-RESEAU' in json.dumps(stranger):
        raise Failed(f'compte sans rôle : fiche {status}, précision {status_precision}')
    d.games['art']['revision'] = written['revision']
    return (f'fiche réglée (révision 1) : accent cyan demandé {accent["requested"]}, gardé {accent["applied"]} (trop proche de '
            f'la couleur de sens), police Tektur ; précision de style du gardien ({precision.get("mode")}) ; un compte sans rôle '
            'reçoit 404 pour la fiche et la précision')


def check_art_change(d):
    """DAU-13 à DAU-15 (§ 14) : après un changement de fiche, l'écran des images suit la nouvelle révision ; rien ne part
    sans choix : ni « Tout regénérer » sans image, ni un identifiant hors liste."""
    g = d.games['art']
    if 'revision' not in g:
        raise Failed('dépend de l’étape « fiche de style » (fiche absente)')
    base = f"/api/v1/universes/{g['slug']}"
    renewed = ART_SHEET | {'images': ART_SHEET['images'] | {'style': _fr('Aquarelle pâle, lavis et lumière d’aube')},
                           'expected_revision': g['revision']}
    if d.call('createur', 'PUT', 'codex', f'{base}/art-direction', renewed, what='fiche changée')['revision'] != 2:
        raise Failed('la révision de la fiche n’est pas passée à 2')
    listing = d.call('createur', 'GET', 'codex', f'{base}/art-direction/images', what='images de l’univers')
    every = d.call('createur', 'POST', 'codex', f'{base}/art-direction/regenerate', {'all_previous': True}, what='Tout regénérer')
    status, _ = d.team['createur'].api('POST', 'codex', f'{base}/art-direction/regenerate', {'ids': ['portrait:character/x']})
    if listing.get('revision') != 2 or every.get('launched') or status != 422:
        raise Failed(f'images : révision {listing.get("revision")}, relancées {every.get("launched")}, identifiant inconnu {status}')
    return ('fiche en révision 2 : l’écran des images la suit ; « Tout regénérer » ne relance rien quand aucune image n’est au '
            'style précédent ; un identifiant hors liste (portrait de joueur) est refusé (422)')


SETUPS['art'] = setup_art_direction

# Étape de la liste de contrôle -> (mise en place, partie dont l'écran est capturé, vérification).
CHECKS = {
    'musique-generee-ecoute': ('musique', 'musique', check_music_listen),
    'musique-generee-partie': ('mj', 'mj', check_music_during_game),
    'musique-generee-pupitre': ('mj', 'mj', check_music_console),
    'arrivee-nouvel-hote': ('parcours', 'parcours', check_new_host),
    'arrivee-deux-clics': ('ia', 'demo', check_two_clicks),
    'arrivee-faux-fournisseur': ('ia', 'demo', check_fake_provider),
    'arrivee-scene-preparee': ('ia', 'ia', check_scene),
    'arrivee-ambiance': ('ia', 'ia', check_ambiance),
    'arrivee-narration': ('ia', 'ia', check_narration),
    'arrivee-reprendre': ('ia', 'ia', check_quick_access),
    'garde-fous-limites': ('ia', 'ia', check_limits),
    'garde-fous-avertissement': ('ia', 'ia', check_launch_warning),
    'garde-fous-corriger': ('ia', 'ia', check_correction),
    'garde-fous-annuler': ('ia', 'ia', check_undo),
    'taverne-pnj-voix': ('mj', 'mj', check_npc_voice),
    'taverne-pnj-portrait-anime': ('mj', 'mj', check_npc_animated),
    'taverne-indice': ('mj', 'mj', check_clue),
    'taverne-pupitre': ('mj', 'mj', check_tavern_ambiance),
    'taverne-une-partie': ('mj', 'mj', check_one_active_game),
    'tables-rencontre': ('mj', 'mj', check_random_encounter),
    'tables-rumeur': ('mj', 'mj', check_random_rumor),
    'tables-ligne': ('mj', 'mj', check_random_line),
    'sentier-brouillard': ('mj', 'mj', check_fog),
    'porte-jet-cache': ('mj', 'mj', check_hidden_roll),
    'combat-initiative': ('mj', 'mj', check_initiative),
    'combat-attaque': ('mj', 'mj', check_attack),
    'jets-attaque-avantage': ('mj', 'mj', check_one_click_advantage),
    'jets-critique': ('mj', 'mj', check_one_click_critical),
    'jets-demande-du-mj': ('mj', 'mj', check_one_click_request),
    'jets-demande-du-mj-ia': ('ia', 'ia', check_one_click_ai_request),
    'jets-faute-de-frappe': ('mj', 'mj', check_one_click_typo),
    'jets-secrets': ('mj', 'mj', check_one_click_secret),
    'combat-zone': ('mj', 'mj', check_zone),
    'combat-mesure': ('mj', 'mj', check_measure),
    'combat-portee': ('mj', 'mj', check_range),
    'combat-boue': ('mj', 'mj', check_mud),
    'combat-etat': ('mj', 'mj', check_condition),
    'effets-de-combat-carte': ('mj', 'mj', check_combat_effects),
    'combat-ambiance': ('mj', 'mj', check_combat_ambiance),
    'butin-objet': ('mj', 'mj', check_loot),
    'inventaire-de-groupe-partage': ('mj', 'mj', check_party_loot),
    'vision-porte': ('mj', 'mj', check_vision_door),
    'vision-mesure': ('mj', 'mj', check_vision_measure),
    'vision-lanterne': ('mj', 'mj', check_vision_lantern),
    'hauteur-vol': ('mj', 'mj', check_height_flight),
    'hauteur-zone': ('mj', 'mj', check_height_zone),
    'hauteur-chute': ('mj', 'mj', check_height_fall),
    'hauteur-toit': ('mj', 'mj', check_height_roof),
    'xp-montee': ('mj', 'mj', check_xp_level_up),
    'fin-recapitulatif': ('ia', 'ia', check_recap),
    'fin-memoire': ('ia', 'ia', check_memory),
    'carnet-pnj': ('ia', 'ia', check_notebook_npc),
    'carnet-note': ('mj', 'mj', check_notebook_dictation),
    'carnet-document': ('mj', 'mj', check_notebook_document),
    'carnet-prive': ('mj', 'mj', check_notebook_private),
    'carnet-mj-ia': ('ia', 'ia', check_notebook_ai),
    'exports-pdf-fiche': ('mj', 'mj', check_pdf_sheet),
    'exports-pdf-carnet': ('mj', 'mj', check_pdf_notebook),
    'exports-pdf-droits': ('mj', 'mj', check_pdf_rights),
    'exports-pdf-journal': ('ia', 'ia', check_pdf_journal),
    'exports-pdf-souvenir': ('ia', 'ia', check_pdf_souvenir),
    'carte-monde-depart': ('mj', 'mj', check_world_start),
    'carte-monde-region': ('mj', 'mj', check_world_region),
    'carte-monde-voyage': ('mj', 'mj', check_world_travel),
    'carte-monde-rencontre': ('mj', 'mj', check_world_encounter),
    'carte-monde-ruine': ('mj', 'mj', check_world_ruin),
    'carte-monde-epingle': ('mj', 'mj', check_world_pin),
    'carte-monde-secrets': ('mj', 'mj', check_world_secrets),
    'ecran-salle-ralliement': ('mj', 'mj', check_tv_rally),
    'ecran-salle-pilotage': ('mj', 'mj', check_tv_pilot),
    'ecran-salle-deux-ecrans': ('mj', 'mj', check_tv_two_screens),
    'ecran-salle-coupure': ('mj', 'mj', check_tv_network_cut),
    'ecran-salle-secrets': ('mj', 'mj', check_tv_secrets),
    'observateur-invitation': ('observateur', 'obs', check_observer_invite),
    'observateur-vue-tele': ('observateur', 'obs', check_observer_view),
    'observateur-secrets': ('observateur', 'obs', check_observer_secrets),
    'observateur-actions': ('observateur', 'obs', check_observer_actions),
    'observateur-resume': ('observateur', 'obs', check_observer_summary),
    'observateur-chat': ('observateur', 'obs', check_observer_chat),
    'observateur-retrait': ('observateur', 'obs', check_observer_removal),
    'chat-vocal-salle': ('mj', 'mj', check_voice_room),
    'chat-vocal-reglages': ('mj', 'mj', check_voice_mute),
    'chat-vocal-repli': ('mj', 'mj', check_voice_fallback),
    'chat-vocal-ecoute': ('mj', 'mj', check_voice_listen),
    'chat-vocal-mj-ia': ('ia', 'ia', check_voice_ai),
    'saisie-vocale-nom-propre': ('ia', 'ia', check_dictation_name),
    'saisie-vocale-mj-ia': ('ia', 'ia', check_dictation_ai),
    'saisie-vocale-secours': ('mj', 'mj', check_dictation_fallback),
    'saisie-vocale-ecoute': ('ia', 'ia', check_dictation_listen),
    'saisie-vocale-seance': ('mj', 'mj', check_session_recording),
    'saisie-vocale-seance-nuit': ('mj', 'mj', check_session_recording_night),
    'dessin-pointeur': ('mj', 'mj', check_drawing_live),
    'dessin-plan-mj-ia': ('ia', 'ia', check_drawing_plan),
    'dessin-brouillard': ('mj', 'mj', check_drawing_fog),
    'dessin-prive-mj': ('mj', 'mj', check_drawing_private),
    'dessin-effacer-couper': ('mj', 'mj', check_drawing_control),
    'dessin-au-doigt': ('mj', 'mj', check_drawing_touch),
    'acces-rapide-reprendre': ('mj', 'mj', check_quick_resume),
    'acces-rapide-partie': ('mj', 'mj', check_quick_switch),
    'acces-rapide-vue': ('mj', 'mj', check_quick_view),
    'acces-rapide-a-venir': ('mj', 'mj', check_quick_upcoming),
    'acces-rapide-porte': ('mj', 'mj', check_quick_door),
    'acces-rapide-secrets': ('mj', 'mj', check_quick_secrets),
    'acces-rapide-telephone': ('mj', 'mj', check_quick_phone),
    'systemes-de-regles-choix': ('systemes', 'sf', check_systems_choice),
    'systemes-de-regles-fiche': ('systemes', 'sf', check_systems_sheet),
    'systemes-de-regles-interface': ('systemes', 'sf', check_systems_interface),
    'systemes-de-regles-jet': ('systemes', 'sf', check_systems_roll),
    'systemes-de-regles-etats': ('systemes', 'sf', check_systems_conditions),
    'systemes-de-regles-combat': ('systemes', 'sf', check_systems_combat),
    'systemes-de-regles-mj-ia': ('systemes', 'sf', check_systems_ai_arbiter),
    'systemes-de-regles-jet-cache': ('systemes', 'sf', check_systems_hidden_roll),
    'partage-univers-sans-scenario': ('partage', 'partage-ami', check_share_no_scenario),
    'partage-univers-monde-partage': ('partage', 'partage-ami', check_share_world),
    'partage-univers-co-creation': ('partage', 'partage-createur', check_share_cocreation),
    'cartes-3d-secours': ('cartes3d', 'cartes3d', check_maps3d_fallback),
    'cartes-3d-crypte': ('cartes3d', 'cartes3d', check_maps3d_crypt),
    'cartes-3d-clairiere': ('cartes3d', 'cartes3d', check_maps3d_region),
    'cartes-3d-table': ('cartes3d', 'cartes3d', check_maps3d_table),
    'direction-artistique-fiche': ('art', 'art', check_art_sheet),
    'direction-artistique-changement': ('art', 'art', check_art_change),
}


# ------------------------------------------------------------------------------------------------ résultat et rapport
def checklist():
    return json.loads(preprod.CHECKLIST.read_text(encoding='utf-8'))['steps']


def result(*, label, mode, seed, broken, started, seconds, demo, commits, model=None, cap=None, costs=None):
    steps = demo.results
    counts = {s: sum(r['status'] == s for r in steps) for s in ('réussie', 'échouée', 'manuel')}
    test = next((t for t in (costs or {}).get('tests', []) if t['run'] == label), {})
    provider = f'Claude API ({claude.MODELS[model]}, plafond {cap:g} $)' if model else 'faux fournisseur réactif'
    return {'label': label, 'date': started.isoformat(), 'mode': mode, 'provider': provider, 'model': model, 'cap': cap,
            'cost': test.get('cost', 0.0), 'calls': test.get('calls', 0), 'seed': seed, 'broken': broken,
            'seconds': round(seconds, 1), 'commits': commits,
            'counts': counts, 'fingerprint': demo.fingerprint(), 'steps': steps, 'deroule': demo.log}


def render(r):
    failed = [s for s in r['steps'] if s['status'] == 'échouée']
    c = r['counts']
    head = (f"**Démo de recette : {'ÉCHEC' if failed else 'RÉUSSIE'}** — {c['réussie']} étapes réussies, "
            f"{c['échouée']} échouées, {c['manuel']} à vérifier à la main")
    lines = [f"# Démo de recette — {r['date'][:16].replace('T', ' ')} UTC", '', head, '']
    if failed:
        lines += ['## Étapes échouées', '']
        for s in failed:
            capture = f" — capture : `captures/{s['id']}.png`" if s.get('capture') else ' — capture : non disponible' + (
                f" ({s['capture_error']})" if s.get('capture_error') else '')
            lines.append(f"- **{s['id']}** ({s['service']}) : {s['observed']}{capture}")
            lines.append(f"  - attendu : {s['expected']}")
        lines.append('')
    lines += [f"Exécution `{r['label']}` ({r['mode']}), {r['provider']}, coût {r['cost']:.{4 if r.get('model') else 2}f} $, durée "
              f"{r['seconds'] / 60:.1f} min, graine {r['seed']}, empreinte du déroulé `{r['fingerprint']}`"
              + (f", étape cassée volontairement : `{r['broken']}`" if r['broken'] else '') + '.', '',
              '| Étape | Résultat | Constaté | Durée (s) |', '|---|---|---|---|']
    for s in r['steps']:
        lines.append(f"| {s['id']} | {s['status']} | {s['observed'].replace('|', '/')} | {s.get('seconds', '')} |")
    if r['commits']:
        lines += ['', 'Commits : ' + ', '.join(f'{k}@{v}' for k, v in sorted(r['commits'].items()))]
    return redact('\n'.join(lines) + '\n')


def redact(text):
    """Aucun secret MJ de la démo ni lien d'invitation dans le rapport (sécurité du CDC, DOC-19)."""
    for secret in SECRETS:
        text = text.replace(secret, '[secret MJ retiré]')
    text = re.sub(r'https?://\S*/(?:join|observe)/\S+', '[lien d’invitation retiré]', text)
    return re.sub(r'\b[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}\b', '[code d’invitation retiré]', text)


def write(path, data, mode=0o600):
    """Écriture qui ne suit jamais un lien symbolique (la recette peut tourner en root sur la préprod)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, 'wb') as out:
        out.write(data if isinstance(data, bytes) else data.encode('utf-8'))


def save(out, r, captures):
    folder = out / r['label']
    (folder / 'captures').mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink() or (folder / 'captures').is_symlink():  # jamais d'écriture à travers un lien (root en préprod)
        raise OSError(f'{folder} : lien symbolique refusé')
    for step, png in captures.items():
        write(folder / 'captures' / f'{step}.png', png)
    write(folder / 'resultat.json', redact(json.dumps(r, ensure_ascii=False, indent=1)))
    write(folder / 'rapport.md', render(r))
    return folder


def read_capture(out, label, step):
    """Octets de `<out>/<label>/captures/<step>.png`, noms contrôlés, sans jamais suivre un lien symbolique."""
    if not re.fullmatch(r'recette-demo-\d{8}T\d{6}Z', label) or step not in {s['id'] for s in checklist()}:
        raise ValueError('nom refusé')
    fd = os.open(out, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in (label, 'captures'):
            fd, parent = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd), fd
            os.close(parent)
        with os.fdopen(os.open(f'{step}.png', os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd), 'rb') as handle:
            return handle.read()
    finally:
        os.close(fd)


def manual_sheet(demo):
    """PRS-16 : liste à cocher de Julien (étapes des passages activés), avec une colonne de commentaire par étape."""
    enabled = {p['id']: p for p in demo['passages'] if p['enabled']}
    lines = ['# Démo de recette jouée à la main', '',
             'Préprod, comptes de test `preprod-hote` (MJ IA) ou `preprod-mj` (MJ humain) et `preprod-joueur1` à `3`. '
             'Cocher chaque étape vue, et commenter le ressenti.', '',
             '| Fait | Passage | Étape | Attendu | Commentaire |', '|---|---|---|---|---|']
    for step in checklist():
        if step['passage'] in enabled:
            lines.append(f"| [ ] | {enabled[step['passage']]['title']['fr']} | {step['id']} | {step['expected']['fr']} | |")
    return '\n'.join(lines) + '\n'


# ------------------------------------------------------------------------------------------------ captures
def docker_capture(project, domain, network, accounts, folder, runner=subprocess.run):
    """Capture de l'écran du joueur dans un conteneur Playwright épinglé, relié au seul réseau Traefik de la préprod.
    Rend la fonction `capture(étape, rôle, séance)` -> True si la capture est rangée, sinon la raison (dernière ligne
    d'erreur de docker ou du navigateur, sans le mot de passe). Jamais d'échec de la démo."""
    def capture(step, role, session):
        name, password = accounts[role]
        job = json.dumps({'hub': f'https://hub.{domain}', 'table': f'https://table.{domain}', 'session': session,
                          'username': name, 'password': password, 'map_to': 'traefik', 'domain': domain})
        argv = ['docker', 'run', '--rm', '-i', '--name', f'{project}-capture-{uuid4().hex[:8]}', '--network', network,
                '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--read-only', '--tmpfs', '/tmp',
                '--user', 'pwuser', '-e', 'HOME=/tmp', '--memory', '1g', '--pids-limit', '512', '--pull', 'never',
                '-v', f'{CAPTURE}:/capture.py:ro', CAPTURE_IMAGE, 'python3', '/capture.py']
        try:
            done = runner(argv, input=job.encode(), capture_output=True, timeout=180)
        except subprocess.TimeoutExpired:
            return 'délai de 180 s dépassé'
        except OSError as error:
            return f'docker : {error}'
        if done.returncode or not done.stdout.startswith(b'\x89PNG'):
            lines = [line for line in (done.stderr or b'').decode(errors='replace').splitlines() if line.strip()]
            why = lines[-1].strip() if lines else f'code {done.returncode}, sortie sans PNG'
            return (why.replace(password, '[mot de passe retiré]') if password else why)[:300]  # retiré avant la coupe
        folder[step] = done.stdout
        return True
    return capture


def local_capture(stack, folder):
    """Pile locale : Playwright du Python de la recette s'il est installé, sinon pas de capture."""
    try:
        sys.path.insert(0, str(CAPTURE.parent))
        shot = import_module('capture').screenshot
    except ImportError:
        return None

    def capture(step, role, session):
        try:
            folder[step] = shot({'hub': stack.urls['hub'], 'table': stack.urls['table'], 'session': session,
                                 'username': LOCAL_USERS[role], 'password': LOCAL_PASSWORD})
            return True
        except Exception as error:  # noqa: BLE001 - une capture manquée ne change pas le verdict de l'étape
            return f'{type(error).__name__} : {str(error).splitlines()[0][:300] if str(error) else ""}'
    return capture


# ------------------------------------------------------------------------------------------------ exécutions
def play(team, demo, seed, *, slugs, prepare, broken=None, capture=None, sleep=time.sleep, clock=time.monotonic,
         tele=None, navigateur=None, music_pc=None):
    d = Demo(team, demo, seed, slugs=slugs, prepare=prepare, broken=broken, capture=capture, sleep=sleep, clock=clock,
             tele=tele, navigateur=navigateur, music_pc=music_pc)
    enabled = {p['id']: p['enabled'] for p in demo['passages']}
    try:
        d.run_steps(checklist(), enabled)
    finally:
        d.close_games()
    return d


def run_preprod(root, project, domain, seed, broken, captures, runner, paid=None):
    """`paid` : (modèle Claude, plafond, clé, nom d'exécution) pour jouer avec Claude API, sinon le faux fournisseur."""
    accounts = preprod.load_secrets(root)['accounts']
    platform = preprod.Platform(domain, preprod.Http())
    # Une session par compte : `Http` garde un pot de cookies par compte, une seconde connexion rendrait caduc le CSRF
    # de la première (preprod-mj joue `mj` et `joueur4`).
    members = {name: preprod.Member(platform, name, accounts[name]['password'])
               for name in dict.fromkeys(PREPROD_USERS.values())}
    team = {role: members[name] for role, name in PREPROD_USERS.items()}
    demo = preprod.demo_package(team['mj'])
    container = f'{project}-rpg-gm-agents-1'

    def prepare(owners):  # un passage de l'agent de préparation ; code 1 = éléments en échec, rapport gardé (sh)
        try:
            return json.loads(runner(['docker', 'exec', container, 'sh', '-c', 'rpg-gm-agents prepare "$@" || [ $? -eq 1 ]',
                                      'prepare', '--limit', '50',
                                      *[arg for owner in owners for arg in ('--scene', owner)]]) or 'null')
        except (RuntimeError, ValueError) as error:  # rendue, pas tue : l'échec de la mise en place la cite
            return str(error)
    network = os.environ.get('RPG_AGENT_PROXY_NETWORK') or 'proxy-rpg-preprod'
    capture = docker_capture(project, domain, network, {r: (n, accounts[n]['password']) for r, n in PREPROD_USERS.items()},
                             captures)
    slugs = {'ia': preprod.GAMES[preprod.HOTE][0], 'mj': preprod.GAMES[preprod.MJ][0]}
    try:  # image de la capture construite d'avance : sa construction ne compte pas dans le délai d'une capture
        runner(['docker', 'build', '-q', '-t', CAPTURE_IMAGE, '-f', str(CAPTURE_DOCKERFILE), str(CAPTURE_DOCKERFILE.parent)])
    except RuntimeError as error:  # la démo joue quand même ; chaque capture manquée en donne la raison
        why = f'image de capture non construite : {str(error)[-200:]}'

        def capture(step, role, session):
            return why
    gm = claude.claude_gm_agents(project, root, claude.gm_env(*paid[:2], paid[3]), paid[2], runner) if paid else \
        claude.claude_gm_agents(project, root, {}, None, runner, override=OVERRIDE)
    costs = None
    with gm:
        d = play(team, demo, seed, slugs=slugs, prepare=prepare, broken=broken, capture=capture,
                 tele=lambda: Tele(platform.origin('table')),
                 navigateur=lambda role: Navigateur(platform.origin('hub'), platform.origin('table'), PREPROD_USERS[role],
                                                    accounts[PREPROD_USERS[role]]['password']))
        if paid:
            costs = json.loads(runner(['docker', 'exec', container, 'rpg-gm-agents', 'costs', '--run', paid[3], '--json']))
    return d, claude.commits(root), costs


def run_local(seed, broken, captures, out, paid=None):
    sys.path.insert(0, str(SCRIPTS.parent / 'recette'))
    from support.stack import ROOT as REPOS, Stack, missing_reason, python
    reason = missing_reason()
    if reason:
        raise Refused(reason)
    # Projection joueur du codex : sans elle, gm-agents ne lit aucune fiche et n'écrit aucune entrée automatique du
    # carnet (passage carnet), comme la surcharge de la préprod.
    env = {'GM_AGENTS_MEMORY_SWEEP_S': '10', 'GM_AGENTS_CODEX_PLAYER_VIEW': 'projection'}
    if paid:
        for name in [n for n in os.environ if n.startswith('ANTHROPIC_')]:  # ex. en-têtes de la session de l'agent
            del os.environ[name]
        env = env | claude.gm_env(*paid[:2], paid[3]) | {'ANTHROPIC_API_KEY': paid[2]}
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='pile-', dir=out))
    # Banque de sons de la pile (catalogue de l'opérateur) : celle de la démo d'origine, dont les ambiances sont celles
    # que la préparation du scénario choisit.
    sounds = json.loads(preprod.DEMO.read_text(encoding='utf-8'))['sounds']
    # PC de calcul simulé (vrai serveur GPU, modèles simulés) derrière les vrais fournisseurs de musique et de
    # transcription de rpg-media (passages musique générée, chat vocal et saisie vocale).
    # Pas de secours payant sur la pile locale : rien ne doit partir à OpenRouter.
    stack = Stack(tmp, sounds, env={'gm-agents': env, 'media': {'MEDIA_TRANSCRIPTION_EXTERNAL': 'off'}}, music_pc=True)
    costs = None
    try:
        stack.start()
        team = {role: claude.LocalMember(stack, user) for role, user in LOCAL_USERS.items()}
        demo = preprod.demo_package(team['mj'])
        slugs = {'ia': 'cote-des-brumes-ia', 'mj': 'cote-des-brumes'}
        d = play(team, demo, seed, slugs=slugs, prepare=stack.prepare, broken=broken,
                 capture=local_capture(stack, captures), tele=lambda: Tele(stack.urls['table']),
                 navigateur=lambda role: Navigateur(stack.urls['hub'], stack.urls['table'], LOCAL_USERS[role], LOCAL_PASSWORD),
                 music_pc=stack.music_generations)
        if paid:
            costs = json.loads(subprocess.run(
                [str(python('gm-agents')), '-m', 'rpg_gm_agents.cli', 'costs', '--run', paid[3], '--json'],
                capture_output=True, text=True, cwd=str(tmp / 'gm-agents'), check=True,
                env={k: v for k, v in os.environ.items() if not k.startswith(('PYTHONPATH', 'VIRTUAL_ENV'))}
                | stack.gm_env | env).stdout)
    except BaseException:
        print(f'pile conservée pour diagnostic : {tmp} (journaux *.log)', file=sys.stderr)
        raise
    finally:
        stack.stop()
    return d, claude.commits(REPOS), costs


def main(argv=None, root=ROOT, environ=None, runner=None, now=None, stdin=sys.stdin):
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('mode', choices=['preprod', 'local', 'manuel', 'capture'])
    parser.add_argument('capture', nargs='*', help='capture : <exécution> <étape>')
    parser.add_argument('-p', dest='project', default=environ.get('RPG_PROJECT', ''))
    parser.add_argument('--graine', type=int, default=DEFAULT_SEED, help='graine des dés des joueurs simulés')
    parser.add_argument('--casser', help="étape à faire échouer volontairement (test du rapport)")
    parser.add_argument('--claude', nargs=2, metavar=('MODÈLE', 'PLAFOND'),
                        help='Claude API sur demande : haiku ou sonnet, plafond en $ ; clé sur l’entrée standard')
    parser.add_argument('--out', help='dossier des résultats (défaut : RECETTE_DEMO_DIR, sinon .local/recettes-demo)')
    # `capture -p <projet> <exécution> <étape>` (platform.sh) : positionnels après une option, refusés par
    # parse_args avant Python 3.12 (Python du NAS)
    args = parser.parse_intermixed_args(argv)
    ids = [s['id'] for s in checklist()]
    if args.casser and args.casser not in ids:
        print(f"erreur : étape inconnue : {args.casser} ; étapes : {', '.join(ids)}", file=sys.stderr)
        return 2
    started = now or datetime.now(timezone.utc).replace(microsecond=0)
    out = Path(args.out or environ.get('RECETTE_DEMO_DIR') or root / '.local/recettes-demo')
    try:
        domain = preprod.target(root, args.project, environ) if args.mode in ('preprod', 'manuel') else None
    except preprod.Refused as refused:
        print(f'erreur : {refused}', file=sys.stderr)
        return 2
    if args.mode == 'capture':  # PNG d'une étape échouée, sur la sortie standard (pièce jointe du passage)
        try:
            sys.stdout.buffer.write(read_capture(out, *args.capture))
        except (TypeError, ValueError, OSError):
            print('erreur : capture introuvable (recette-demo-capture <exécution> <étape>)', file=sys.stderr)
            return 1
        return 0
    if args.mode == 'manuel':
        accounts = preprod.load_secrets(root)['accounts']
        platform = preprod.Platform(domain, preprod.Http())
        print(manual_sheet(preprod.demo_package(preprod.Member(platform, preprod.MJ, accounts[preprod.MJ]['password']))))
        return 0
    label = f'recette-demo-{started:%Y%m%dT%H%M%SZ}'
    paid, history = None, Path(environ.get('RECETTE_CLAUDE_DIR') or root / '.local/recettes-claude')
    if args.claude:  # plafonds du CDC Claude API et dépense du jour, communs avec la recette Claude
        try:
            model_id, cap = claude.check_launch(args.claude[0], args.claude[1], claude.spent(history, started)[0])
            paid = (model_id, cap, claude.read_key(stdin), label)
        except (claude.Refused, ValueError) as refused:
            print(f'erreur : {refused}', file=sys.stderr)
            return 2
    print(f'démo de recette {label} : graine {args.graine}' + (f', étape cassée {args.casser}' if args.casser else '')
          + (f', Claude API {paid[0]} plafond {paid[1]:g} $' if paid else ''), file=sys.stderr)
    if paid:  # avant toute dépense : une démo interrompue compte pour son plafond dans le total du jour
        claude.remember(history, {'date': started.isoformat(), 'mode': args.mode, 'model': args.claude[0],
                                  'cap': paid[1], 'label': label, 'cost': paid[1], 'provisional': True})
    captures, clock = {}, time.monotonic()
    try:
        if args.mode == 'preprod':
            d, found, costs = run_preprod(root, args.project, domain, args.graine, args.casser, captures,
                                          runner or claude.run, paid)
        else:
            d, found, costs = run_local(args.graine, args.casser, captures, out, paid)
    except Refused as refused:
        if paid:  # refus avant la partie : rien n'a été dépensé
            claude.forget(history, label)
        print(f'erreur : {refused}', file=sys.stderr)
        return 2
    except Exception as error:  # noqa: BLE001 - réseau, docker, réponse inattendue : code 1, jamais de trace
        print(f'erreur : démo interrompue ({type(error).__name__}) : {error}', file=sys.stderr)
        return 1
    r = result(label=label, mode=args.mode, seed=args.graine, broken=args.casser, started=started,
               seconds=time.monotonic() - clock, demo=d, commits=found, model=args.claude and args.claude[0],
               cap=paid and paid[1], costs=costs)
    if paid:  # la ligne provisoire (coût = plafond) cède la place au coût mesuré
        claude.forget(history, label)
        claude.remember(history, {k: r[k] for k in ('date', 'mode', 'model', 'cap', 'label', 'cost')})
    folder = save(out, r, captures)
    print(render(r))
    print(f'résultats : {folder}/rapport.md, resultat.json et captures/', file=sys.stderr)
    return 1 if r['counts']['échouée'] else 0


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Recette des fournisseurs d'IA en production (CDC « Fournisseurs d'IA en production », lot 7, §13 et §14).

    printf %s "$CLE" | scripts/platform.sh -p rpgplat-preprod recette-fournisseurs 0.04   # préprod (commande restreinte)
    printf %s "$CLE" | scripts/recette-fournisseurs.py local 0.04                          # pile de recette locale
    scripts/recette-fournisseurs.py local 0.04 --simule        # pile locale sans clé : seul l'appel au modèle est simulé

Une seule clé de TEST Claude API (le crédit de test de la préprod), jamais la clé d'un vrai membre, arrive sur l'entrée
standard : jamais en argument, dans un fichier ou un journal. Les comptes de test l'enregistrent comme « leur » clé le
temps de la recette, puis elle est supprimée (même en cas d'échec). Le plafond donné est le plafond par séance de
l'hôte, en dollars (1 $ au plus) : assez bas pour être atteint en quelques tours de Claude Haiku.

Déroulé, chaque contrôle noté réussi ou échoué dans `<dossier>/recette-fournisseurs-<date>.json` et `.md` :

1. « Mes fournisseurs d'IA » (§14-1) : une clé invalide est refusée par « Tester » puis supprimée ; la clé de test est
   enregistrée par l'hôte et le joueur 1, testée valide, réaffichée par ses 4 derniers caractères seulement.
2. Partie (§14-2) : l'hôte crée une partie MJ IA « clé Claude API » (Haiku) avec sa clé, puis la relève du joueur 1 ;
   chacun accepte sa demande ; tant que ce n'est pas fait, la partie ne démarre pas.
3. Salon (§14-5) : chaque joueur voit le fournisseur, le modèle, le membre et le destinataire des échanges ; aucun montant.
4. Partie jouée : au plafond de séance de l'hôte, la relève vers la clé du joueur 1 est annoncée et le tour se termine
   (§14-4) ; l'alerte à 80 % et « plafond atteint » arrivent à l'hôte seul (§14-3) ; le joueur 1 retire son accord : au
   tour suivant l'hôte reprend la main, sans erreur montrée aux joueurs (§14-4).
5. Aucune clé dans les réponses reçues ni dans les journaux des services (§13).
6. Refus de démarrer en production avec le faux fournisseur, la clé Claude API de préprod ou un fournisseur du serveur
   (§13), par `scripts/platform.sh` et par rpg-gm-agents lui-même.
7. Coût mesuré : dépense de chaque payeur relevée sur sa page « Mes fournisseurs d'IA » (coût estimé du hub).

- `preprod` : comptes `preprod-hote`, `preprod-joueur1` et `2` ; journaux lus par `docker logs`. Bibliothèque standard.
- `local` : pile de VRAIS services de `recette/support/stack.py`, avec une clé maître jetable (Python de la recette).
  `--simule` (pile locale seulement) : aucune clé lue ; « Tester » et l'appel au modèle avec la clé déchiffrée du membre
  sont simulés (faux fournisseur réactif), tout le reste (réservations, plafonds, relève, MJ humain) est celui de production.
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from importlib import import_module
from pathlib import Path
from uuid import uuid4

SCRIPTS = Path(__file__).resolve().parent
ROOT = Path(os.environ.get('RPG_PLATFORM_ROOT') or SCRIPTS.parent).resolve()
sys.path.insert(0, str(SCRIPTS))
import preprod  # noqa: E402
import recette_nettoyage  # noqa: E402

claude = import_module('recette-claude')

MODE, MODEL = 'claude_api', 'claude-haiku-5-5'
MAX_CAP = 1.0  # plafond de séance de l'hôte, en $, au plus
MONTH_USD = 5.0  # plafond du mois des comptes de test pendant la recette
INVALID_KEY = 'sk-ant-api03-recette-cle-invalide-0000'  # refusée par Anthropic : « Tester » doit dire « refusée »
FAKE_TEST_KEY = 'sk-ant-api03-recette-factice-1234'  # repère du refus de démarrer, jamais la vraie clé
SIMULATED_KEY = 'sk-ant-api03-recette-simulee-cle-de-test-5678'  # --simule : clé « valide » du faux « Tester »
SERVICES = ('hub', 'rules', 'characters', 'codex', 'media', 'table', 'gm-agents')
AMOUNT = re.compile(r'usd|cost|spent|percent|price|amount|montant|cout|coût', re.I)
MAX_TURNS = 40  # tours joués au plus avant la relève
# Plafonds de jetons de gm-agents avec lesquels Claude joue (docs/recette-claude-api.md) : les relectures du cache comptent,
# un test de compétence avec jet caché dépasse 60 000 jetons et finit `budget_exceeded` (`rate_limited` pour le joueur).
TOKEN_CAPS = {'MAX_TOKENS_PER_TURN': 150000, 'MAX_TOKENS_PER_SESSION': 5000000}
TURN_TIMEOUT = 180.0


class Refused(Exception):
    """Lancement refusé avant toute action (code 2)."""


def check_token_caps(read):
    """Préprod : gm-agents doit jouer avec au moins TOKEN_CAPS, sinon des tours échouent pour les joueurs (YVE-313)."""
    values = {name: read(name) or '' for name in TOKEN_CAPS}
    low = [f'{name}={values[name] or "?"}' for name, least in TOKEN_CAPS.items()
           if not re.fullmatch(r'[0-9]{1,12}', values[name]) or int(values[name]) < least]
    if low:
        raise Refused(f"plafonds de jetons de gm-agents trop bas : {', '.join(low)} ; dans le .env de la préprod : "
                      + ', '.join(f'{name}={least}' for name, least in TOKEN_CAPS.items()) + ', puis redémarrer rpg-gm-agents')


def check_cap(cap):
    if not 0 < cap <= MAX_CAP:
        raise Refused(f'plafond de séance {cap:g} $ refusé : entre 0 et {MAX_CAP:g} $')
    return cap


# ------------------------------------------------------------------------------------------------ contrôles
class Report:
    def __init__(self):
        self.checks = []

    def check(self, ident, ok, detail=''):
        self.checks.append({'id': ident, 'ok': bool(ok), 'detail': detail})
        print(f"{'RÉUSSI' if ok else 'ÉCHEC '} {ident} {detail}", file=sys.stderr)
        return bool(ok)

    def ok(self):
        return all(c['ok'] for c in self.checks)


def amount_keys(value, path=''):
    """Clés qui portent un montant (dépense, coût, pourcentage du plafond) dans une réponse JSON."""
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            here = f'{path}.{key}' if path else str(key)
            if AMOUNT.search(str(key)):
                found.append(here)
            found += amount_keys(item, here)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found += amount_keys(item, f'{path}[{index}]')
    return found


def fragments(key):
    """La clé et des morceaux assez longs pour la reconnaître (jamais ses 4 derniers caractères seuls)."""
    body = key[:-4]
    return [key] + [body[i:i + 16] for i in range(0, max(len(body) - 15, 1), 8)]


def leaks(texts, key):
    """Noms des textes (réponses, journaux) où paraît la clé ou un morceau reconnaissable : jamais le texte lui-même."""
    parts = fragments(key)
    return sorted({name for name, text in texts if any(part in text for part in parts)})


# ------------------------------------------------------------------------------------------------ membres
class Recorded:
    """Toutes les réponses reçues, pour y chercher la clé (§13)."""

    def __init__(self):
        self.texts = []

    def add(self, what, value):
        self.texts.append((what, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)))


class RecordingHttp(preprod.Http):
    def __init__(self, recorded):
        super().__init__()
        self.recorded = recorded

    def __call__(self, user, method, url, headers, body):
        status, value, retry = super().__call__(user, method, url, headers, body)
        self.recorded.add(f'{method} {url.split("?")[0]}', value)
        return status, value, retry


class PreprodMember(preprod.Member):
    def browser(self, method, path, body=None):
        """Navigateur du membre sur le hub : cookie de session, CSRF et même origine (routes « Mes fournisseurs d'IA »)."""
        status, value, _ = self.platform.call(self.name, method, 'hub', path,
                                              {'Origin': self.platform.origin('hub'), 'X-CSRF-Token': self.csrf}, body)
        return status, value


class LocalMember(claude.LocalMember):
    def __init__(self, stack, user, recorded):
        super().__init__(stack, user)
        self.recorded = recorded
        import httpx
        cookie = stack.command('hub', op='cookie', user=user)
        self.client = httpx.Client(base_url=stack.urls['hub'], trust_env=False, timeout=60,
                                   cookies={cookie['name']: cookie['cookie']}, headers={'Origin': stack.urls['hub']})
        self.client.headers['X-CSRF-Token'] = self.client.get('/api/v1/auth/me').json()['csrf_token']

    def api(self, method, service, path, body=None, headers=None):
        status, value = super().api(method, service, path, body, headers)
        self.recorded.add(f'{method} {service}{path.split("?")[0]}', value)
        return status, value

    def browser(self, method, path, body=None):
        r = self.client.request(method, path, json=body)
        self.recorded.add(f'{method} hub{path}', r.text)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None


# ------------------------------------------------------------------------------------------------ déroulé
def expect(status, accepted, what):
    if status not in accepted:
        raise RuntimeError(f'{what} : HTTP {status}')


def keys(report, team, key):
    """§14-1 : enregistrer, tester, réafficher (4 derniers caractères), supprimer ; clé refusée distinguée."""
    hote, j1, j2 = team['hote'], team['joueur1'], team['joueur2']
    status, page = j2.browser('GET', '/api/v1/me/ai-providers')
    expect(status, (200,), 'page « Mes fournisseurs d’IA »')
    if not report.check('cle-maitre', page.get('keys_enabled') is True,
                        f"keys_enabled={page.get('keys_enabled')} (sans clé maître, aucune clé ne s'enregistre)"):
        raise RuntimeError('enregistrement des clés désactivé : clé maître absente')
    expect(j2.browser('PUT', f'/api/v1/me/ai-providers/{MODE}', {'api_key': INVALID_KEY})[0], (200,), 'clé invalide')
    tested = (j2.browser('POST', f'/api/v1/me/ai-providers/{MODE}/test')[1] or {})
    report.check('tester-cle-refusee', tested.get('result') == 'refused' or tested.get('test_result') == 'refused',
                 f'« Tester » une clé invalide : {tested}')
    expect(j2.browser('DELETE', f'/api/v1/me/ai-providers/{MODE}')[0], (200, 204), 'suppression de la clé')
    items = (j2.browser('GET', '/api/v1/me/ai-providers')[1] or {}).get('items') or []
    report.check('supprimer-cle', not any(i.get('kind') == MODE for i in items), 'clé supprimée : plus dans la liste')
    for member in (hote, j1):
        expect(member.browser('PUT', f'/api/v1/me/ai-providers/{MODE}', {'api_key': key})[0], (200,),
               f'clé de test de {member.name}')
        tested = member.browser('POST', f'/api/v1/me/ai-providers/{MODE}/test')[1] or {}
        result = tested.get('result') or tested.get('test_result')
        report.check(f'tester-cle-valide-{member.name}', result == 'valid', f'« Tester » : {result}')
        items = (member.browser('GET', '/api/v1/me/ai-providers')[1] or {}).get('items') or []
        mine = next((i for i in items if i.get('kind') == MODE), {})
        report.check(f'cle-jamais-reaffichee-{member.name}', mine.get('last4') == key[-4:] and not leaks(
            [('page', json.dumps(items))], key), f"réaffichée : …{mine.get('last4')}")


def accept(member, report):
    status, page = member.browser('GET', '/api/v1/me/ai-requests')
    expect(status, (200,), f'demandes de {member.name}')
    pending = [i for i in page.get('items') or [] if i.get('status') == 'requested' and not i.get('closed')]
    for item in pending:
        status, _ = member.browser('POST', '/api/v1/me/ai-requests/' + item['id'].removeprefix('provider-consent/'),
                                   {'decision': 'accept', 'scope': 'game'})
        expect(status, (200,), f'accord de {member.name}')
    return report.check(f'demande-acceptee-{member.name}', bool(pending), f'{len(pending)} demande(s) acceptée(s)')


def game(report, team, universe, scenario, cap, cleanup):
    """§14-2 : partie MJ IA, clé Claude API de l'hôte puis relève du joueur 1, accords, démarrage."""
    hote, players = team['hote'], [team['joueur1'], team['joueur2']]
    for member in (hote, players[0]):  # au plus deux fois le plafond pour la recette (historique du crédit de test)
        expect(member.browser('PUT', '/api/v1/me/ai-limits', {'session_usd': cap, 'month_usd': MONTH_USD})[0], (200,),
               f'plafonds de {member.name}')
    status, lobby = hote.api('POST', 'hub', '/api/v1/games', {
        'universe_ref': 'codex:' + universe, 'edition_id': preprod.EDITION, 'gm_type': 'ai', 'expected_players': 2,
        'lang': 'fr', 'scenario': {'id': 'codex:' + scenario, 'name': 'Le Phare des Brumes'},
        'ai': {'mode': MODE, 'model': MODEL}})
    expect(status, (200, 201), 'création de la partie')
    session, token = lobby['session_id'].split('/', 1)[1], lobby['join_url'].rsplit('/', 1)[1]
    cleanup.partie(hote, session, lobby['campaign_id'])
    hote.forget()
    characters = []
    for member, pregen in zip(players, claude.PREGENS):
        expect(member.api('POST', 'hub', '/api/v1/join', {'token': token})[0], (200, 201), f'{member.name} rejoint')
        member.forget()
        status, seat = member.api('PUT', 'hub', f'/api/v1/games/{session}/seat', {'pregen': pregen})
        expect(status, (200,), f'siège de {member.name}')
        characters.append(seat['character_ref'])
        cleanup.personnage(member, characters[-1], lobby['campaign_id'])
    status, _ = hote.browser('PUT', f'/api/v1/games/{session}/ai', {
        'mode': MODE, 'model': MODEL, 'provider_id': hote.sub,
        'fallback': [{'user_id': players[0].sub, 'mode': MODE, 'model': MODEL}]})
    expect(status, (200,), 'fournisseur et relève choisis par l’hôte')
    status, _ = hote.api('POST', 'hub', f'/api/v1/games/{session}/start')
    report.check('pas-de-demarrage-sans-accord', status == 409, f'démarrage avant les accords : HTTP {status}')
    accept(hote, report)
    accept(players[0], report)
    ai = (hote.browser('GET', f'/api/v1/games/{session}')[1] or {}).get('ai') or {}
    report.check('salon-hote-pret', ai.get('ready') is True and not amount_keys(ai),
                 f"salon de l'hôte : prêt={ai.get('ready')}, montants={amount_keys(ai)}")
    for member in players:  # §14-5 : chaque joueur voit le fournisseur et le destinataire, jamais un montant
        seat = member.browser('GET', f'/api/v1/games/{session}/seat')[1] or {}
        view = seat.get('ai_provider') or {}
        report.check(f'salon-fournisseur-visible-{member.name}',
                     view.get('mode') == MODE and view.get('model') == MODEL and view.get('member') == hote.name
                     and view.get('recipient') == 'anthropic' and not amount_keys(seat),
                     f"{view.get('model_name')}, clé de {view.get('member')}, échanges vers {view.get('recipient')}, "
                     f"montants={amount_keys(seat)}")
    status, started = hote.api('POST', 'hub', f'/api/v1/games/{session}/start')
    expect(status, (200,), 'démarrage de la partie')
    report.check('mj-ia-connecte', (started.get('table') or {}).get('ai_gm') == 'connected',
                 f"table : {started.get('table')}")
    return session, characters


def events(member, session, after):
    """Événements de la table vus par un joueur depuis `after` : (type, données) ; rend aussi le dernier numéro."""
    found = []
    while True:
        status, page = member.api('GET', 'table', f'/api/v1/sessions/{session}/events?after_seq={after}&limit=200&lang=fr')
        expect(status, (200,), 'événements de la table')
        items = page.get('items') or []
        for item in items:
            after = max(after, item.get('seq', 0))
            payload = item.get('payload') or {}
            found.append((item.get('type'), payload.get('data') if isinstance(payload.get('data'), dict) else payload))
        if len(items) < 200:
            return found, after


class Play:
    def __init__(self, team, session, characters, *, sleep=time.sleep, clock=time.monotonic):
        self.team, self.session, self.characters, self.sleep, self.clock = team, session, characters, sleep, clock
        self.players = [team['joueur1'], team['joueur2']]
        self.seats = [(team['hote'], {}), *((m, {'character_ref': c}) for m, c in zip(self.players, characters))]
        self.seen, self.turns, self.index = 0, [], 0

    def present(self):
        for member, body in self.seats:
            member.api('PUT', 'hub', f'/api/v1/sessions/{self.session}/presence', body)
        return self.clock()

    def turn(self):
        player, text = claude.ACTIONS[self.index % len(claude.ACTIONS)]
        self.index += 1
        seen_at = begin = self.present()
        status, action = self.players[player].api('POST', 'table', f'/api/v1/sessions/{self.session}/actions', {
            'operation_id': str(uuid4()), 'character_ref': self.characters[player], 'text': text, 'lang': 'fr'})
        state, value = ('timeout', {}) if status == 202 else (f'refused HTTP {status}', {})
        while state == 'timeout' and self.clock() - begin < TURN_TIMEOUT:
            value = self.players[player].api('GET', 'table', f"/api/v1/sessions/{self.session}/actions/"
                                                             f"{action['action_id'].removeprefix('action/')}")[1] or {}
            if value.get('status') in claude.FINAL:
                state = value['status']
                break
            self.sleep(0.5)
            if self.clock() - seen_at >= claude.PRESENCE_S:
                seen_at = self.present()
        found, self.seen = events(self.players[1], self.session, self.seen)  # le joueur 2 ne paie rien : vue joueur
        turn = {'player': player, 'text': text, 'status': state, 'error': value.get('error_code'),
                'seconds': round(self.clock() - begin, 1),
                'narration': [d.get('text') or '' for t, d in found if t == 'agent.narration'],
                'relief': [d for t, d in found if t == 'ai.provider_relief'],
                'events': sorted({t for t, _ in found})}
        self.turns.append(turn)
        print(f"tour {len(self.turns)} : {state} {turn['error'] or ''} relève={turn['relief']}", file=sys.stderr)
        return turn


def usage(member):
    status, page = member.browser('GET', '/api/v1/me/ai-usage')
    expect(status, (200,), f'coûts de {member.name}')
    return page


def session_alerts(member, session):
    """Seuils des alertes du membre pour CETTE séance : les comptes de test gardent celles des recettes précédentes."""
    return sorted(a.get('threshold') for a in usage(member).get('alerts') or []
                  if a.get('scope') == 'session' and a.get('period') == 'session/' + session)


def play(report, team, session, characters, **kw):
    """§14-3 et §14-4 : plafond de l'hôte, relève vers le joueur 1, alerte au seul payeur, accord retiré, MJ humain."""
    hote, j1, j2 = team['hote'], team['joueur1'], team['joueur2']
    game = Play(team, session, characters, **kw)
    relief = None
    while relief is None and len(game.turns) < MAX_TURNS:
        turn = game.turn()
        relief = next((r for r in turn['relief'] if r.get('outcome') == 'key'), None)
    report.check('releve-cle-annoncee', relief is not None and relief.get('member') == j1.name and not amount_keys(relief),
                 f'après {len(game.turns)} tour(s) : {relief}')
    if relief is not None:
        last = game.turns[-1]
        report.check('tour-termine-a-la-releve', last['status'] == 'completed' and any(last['narration']),
                     f"tour de la relève : {last['status']} {last['error'] or ''}")
    alerts = session_alerts(hote, session)
    report.check('alerte-80-pour-le-payeur', 80 in alerts and 100 in alerts, f"alertes de l'hôte pour la séance : {alerts}")
    for member in (j1, j2):
        theirs = session_alerts(member, session)
        report.check(f'pas-d-alerte-{member.name}', not theirs, f'alertes pour la séance : {theirs}')
    if relief is not None:
        turn = game.turn()
        report.check('tour-avec-la-cle-du-joueur1', turn['status'] == 'completed', f"{turn['status']} {turn['error'] or ''}")
    status, page = j1.browser('GET', '/api/v1/me/ai-requests')
    accepted = [i for i in (page or {}).get('items') or [] if i.get('status') == 'accepted']
    for item in accepted:
        expect(j1.browser('POST', '/api/v1/me/ai-requests/' + item['id'].removeprefix('provider-consent/'),
                          {'decision': 'withdraw'})[0], (200,), 'retrait de l’accord')
    report.check('accord-retire', bool(accepted), f'{len(accepted)} accord(s) retiré(s) par {j1.name}')
    turn = game.turn()
    human = next((r for r in turn['relief'] if r.get('outcome') == 'human'), None)
    # Le tour en cours se termine sur le message guidé « le MJ IA a passé la main », jamais sur une erreur technique.
    report.check('mj-humain-apres-retrait', human is not None and 'console.taken_over' in turn['events']
                 and (turn['status'] == 'completed' or turn['error'] == 'ai_gm_handed_over'),
                 f"tour : {turn['status']} {turn['error'] or ''}, relève : {turn['relief']}, événements : {turn['events']}")
    # Erreur montrée à un joueur : `agent.error` (« le MJ IA est indisponible ») ou un tour qui n'aboutit pas ; seul le
    # tour du passage de main peut finir sur le message guidé `ai_gm_handed_over`.
    shown = [n for n, t in enumerate(game.turns, 1) if 'agent.error' in t['events'] or (
        t['status'] != 'completed' and not (n == len(game.turns) and t['error'] == 'ai_gm_handed_over'))]
    report.check('aucune-erreur-pour-les-joueurs', not shown, f'tours en erreur vus par un joueur : {shown}')
    return game.turns


def costs(team, session):
    """Coût mesuré (estimation du hub d'après l'usage renvoyé par Anthropic) de chaque payeur, pour la séance de cette
    recette seulement (les comptes de test gardent les parties des recettes précédentes)."""
    found = {}
    for role in ('hote', 'joueur1'):
        page = usage(team[role])
        sessions = [s for g in page.get('games') or [] for s in g.get('sessions') or []
                    if s.get('session_id') == 'session/' + session]
        found[team[role].name] = {
            'spent_usd': round(sum(float(s.get('spent_usd') or 0) for s in sessions), 6),
            'calls': sum(int(s.get('calls') or 0) for s in sessions),
            'input_tokens': sum(int(s.get('input_tokens') or 0) for s in sessions),
            'output_tokens': sum(int(s.get('output_tokens') or 0) for s in sessions)}
    return found


def cleanup(report, team, sleep=time.sleep):
    """La clé de test ne reste jamais enregistrée chez un compte de test : supprimée, puis relue (contrôle)."""
    for member in team.values():
        gone = False
        for attempt in range(5):
            try:
                status, _ = member.browser('DELETE', f'/api/v1/me/ai-providers/{MODE}')
                if status in (200, 204, 404):
                    status, page = member.browser('GET', '/api/v1/me/ai-providers')
                    gone = status == 200 and not any(i.get('kind') == MODE for i in (page or {}).get('items') or [])
                    if gone:
                        break
            except Exception:  # noqa: BLE001 - réseau : on réessaie, puis le contrôle échoue
                pass
            sleep(3 * (attempt + 1))  # route du hub republiée par Traefik, limite de débit
        report.check(f'cle-supprimee-en-fin-{member.name}', gone, 'clé de test retirée du compte' if gone
                     else 'ATTENTION : la clé de test est peut-être encore enregistrée sur ce compte')


def close(hote, session):
    try:
        status, context = hote.api('GET', 'hub', f'/api/v1/sessions/{session}/context')
        if status == 200:
            hote.api('PATCH', 'hub', f'/api/v1/sessions/{session}', {
                'expected_version': context['session']['version'], 'state': 'closed'})
    except Exception:  # noqa: BLE001
        print('attention : séance non close', file=sys.stderr)


# ------------------------------------------------------------------------------------------------ refus en production
PRODUCTION_CASES = {
    'faux-fournisseur': ({'LLM_PROVIDER': 'fake', 'GM_AGENTS_FREE_ONLY': 'false'}, 'LLM_PROVIDER=fake'),
    'cle-claude-api-de-preprod': ({'ANTHROPIC_API_KEY': FAKE_TEST_KEY, 'LLM_PROVIDER': 'none',
                                   'GM_AGENTS_FREE_ONLY': 'false'}, 'ANTHROPIC_API_KEY présente'),
    'fournisseur-du-serveur': ({'LLM_PROVIDER': 'anthropic', 'GM_AGENTS_FREE_ONLY': 'false'}, 'LLM_PROVIDER=anthropic'),
}
GM_CASES = {
    'faux-fournisseur': ({'LLM_PROVIDER': 'fake'}, 'fake_in_production'),
    'cle-claude-api-de-preprod': ({'LLM_PROVIDER': 'none', 'ANTHROPIC_API_KEY': FAKE_TEST_KEY},
                                  'claude_test_key_in_production'),
    'fournisseur-du-serveur': ({'LLM_PROVIDER': 'anthropic'}, 'server_provider_in_production'),
}
GM_CHECK = ('from rpg_gm_agents.config import Settings\nfrom rpg_gm_agents.errors import ConfigError\n'
            'try:\n    Settings.from_env()\nexcept ConfigError as e:\n    print(getattr(e, "reason", e)); raise SystemExit(3)\n')
CLEAN = ('LLM_PROVIDER', 'GM_AGENTS_ENV', 'GM_AGENTS_FREE_ONLY', 'GM_AGENTS_DEPLOYMENT', 'COMPOSE_ENV_FILES', 'RPG_PROJECT')


def production_refusals(report, gm_runner, runner=subprocess.run):
    """§13 : `platform.sh up` d'une production refuse de partir (code 2, avant docker) ; rpg-gm-agents aussi."""
    base = {k: v for k, v in os.environ.items() if k not in CLEAN and not k.startswith('ANTHROPIC_')}
    for name, (values, marker) in PRODUCTION_CASES.items():
        work = Path(tempfile.mkdtemp(prefix='recette-production-'))
        try:
            (work / '.env').write_text('PLATFORM_DOMAIN=jdr.example.org\n' + ''.join(f'{k}={v}\n' for k, v in values.items()))
            done = runner(['bash', str(SCRIPTS / 'platform.sh'), '-p', 'rpgplat-recette-prod', 'up'], capture_output=True,
                          text=True, env=base | {'RPG_PLATFORM_ROOT': str(work)}, timeout=60)
            report.check(f'production-refusee-{name}', done.returncode == 2 and marker in done.stderr,
                         f'platform.sh up : code {done.returncode}, {done.stderr.strip()[:160]}')
        finally:
            shutil.rmtree(work, ignore_errors=True)
    for name, (values, reason) in GM_CASES.items():
        code, out = gm_runner({'GM_AGENTS_ENV': 'production', 'GM_AGENTS_DEPLOYMENT': '', 'GM_AGENTS_FREE_ONLY': 'false',
                               **values})
        report.check(f'gm-agents-refuse-{name}', code != 0 and reason in out, f'code {code}, {out.strip()[:120]}')


# ------------------------------------------------------------------------------------------------ préprod
def run_preprod(report, root, project, domain, key, cap):
    def setting(name):
        done = subprocess.run(['docker', 'exec', f'{project}-rpg-gm-agents-1', 'printenv', name], capture_output=True,
                              text=True)
        return done.stdout.strip() if done.returncode == 0 else None
    check_token_caps(setting)  # avant toute connexion et la clé de test : rien n'est enregistré ni dépensé
    recorded = Recorded()
    accounts = preprod.load_secrets(root)['accounts']
    platform = preprod.Platform(domain, RecordingHttp(recorded))
    team = {role: PreprodMember(platform, name, accounts[name]['password']) for role, name in claude.PREPROD_USERS.items()}
    since = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    turns, session, rangement = [], None, recette_nettoyage.Nettoyage()
    try:
        keys(report, team, key)
        demo = preprod.demo_package(team['hote'])
        universe = preprod.seed_universe(team['hote'], preprod.GAMES[preprod.HOTE][0], demo)
        session, characters = game(report, team, universe, demo['scenario'], cap, rangement)
        turns = play(report, team, session, characters)
        spent = costs(team, session)
    finally:
        if session:
            close(team['hote'], session)
        rangement.terminer()
        cleanup(report, team)
    logs = []
    for name in SERVICES:
        done = subprocess.run(['docker', 'logs', '--since', since, f'{project}-rpg-{name}-1'], capture_output=True,
                              text=True)
        # Un journal illisible (conteneur absent, démon indisponible) n'est jamais compté comme lu.
        logs.append((f'journal rpg-{name}', done.stdout + done.stderr if done.returncode == 0 else ''))

    def gm(values):
        done = subprocess.run(['docker', 'exec', *[a for k, v in values.items() for a in ('-e', f'{k}={v}')],
                               f'{project}-rpg-gm-agents-1', 'python', '-c', GM_CHECK], capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr
    return turns, spent, recorded.texts, logs, gm


# ------------------------------------------------------------------------------------------------ pile locale
def run_local(report, key, cap, out, simulated=False):
    sys.path.insert(0, str(SCRIPTS.parent / 'recette'))
    from support.stack import Stack, missing_reason, python
    reason = missing_reason()
    if reason:
        raise Refused(reason)
    for name in [n for n in os.environ if n.startswith('ANTHROPIC_')]:  # ex. en-têtes de la session de l'agent
        del os.environ[name]
    os.environ.pop('RECETTE_FOURNISSEUR_SIMULE', None)  # simulé seulement sur demande (--simule)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='pile-', dir=out))
    master = tmp / 'cle-maitre' / 'master.key'  # clé maître jetable, la même pour le hub et gm-agents
    master.parent.mkdir(mode=0o700)
    fd = os.open(master, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as handle:
        handle.write(base64.urlsafe_b64encode(os.urandom(32)))
    gm_env = {'LLM_PROVIDER': 'none', 'GM_AGENTS_FREE_ONLY': 'false', 'GM_AGENTS_PROVIDER_KEY_FILE': str(master),
              **{name: str(value) for name, value in TOKEN_CAPS.items()}}
    sounds = json.loads(preprod.DEMO.read_text(encoding='utf-8'))['sounds']
    simulate = {'RECETTE_FOURNISSEUR_SIMULE': '1'} if simulated else {}
    stack = Stack(tmp, sounds, env={'hub': {'HUB_PROVIDER_KEY_FILE': str(master)} | simulate,
                                    'gm-agents': gm_env | simulate}).start()
    recorded, session, team, rangement = Recorded(), None, {}, recette_nettoyage.Nettoyage()
    try:
        team = {role: LocalMember(stack, user, recorded) for role, user in claude.LOCAL_USERS.items()}
        keys(report, team, key)
        demo = preprod.demo_package(team['hote'])
        universe = preprod.seed_universe(team['hote'], demo['universe']['id'].split('/', 1)[1], demo)
        session, characters = game(report, team, universe, demo['scenario'], cap, rangement)
        turns = play(report, team, session, characters)
        spent = costs(team, session)
    except BaseException:
        print(f'pile conservée pour diagnostic : {tmp} (journaux *.log)', file=sys.stderr)
        raise
    finally:
        if session:
            close(team['hote'], session)
        rangement.terminer()
        if team:
            cleanup(report, team)
        stack.stop()
    logs = [(f'journal rpg-{name}', path.read_text(errors='replace')) for name, path in stack.logs.items()]
    plain = {k: v for k, v in os.environ.items() if not k.startswith(('PYTHONPATH', 'VIRTUAL_ENV'))}

    def gm(values):
        done = subprocess.run([str(python('gm-agents')), '-c', GM_CHECK], capture_output=True, text=True,
                              env={k: v for k, v in plain.items() if k not in CLEAN} | values, cwd=str(tmp))
        return done.returncode, done.stdout + done.stderr
    return turns, spent, recorded.texts, logs, gm, tmp


# ------------------------------------------------------------------------------------------------ résultat
def render(r):
    passed = sum(c['ok'] for c in r['checks'])
    lines = [f"# Recette fournisseurs d'IA — {r['date'][:16].replace('T', ' ')} UTC", '',
             f"Mode `{r['mode']}`, modèle {MODEL}, plafond de séance de l'hôte {r['cap']:g} $, durée "
             f"{r['seconds'] / 60:.1f} min. **{passed}/{len(r['checks'])} contrôles réussis.**", '',
             '| Contrôle | Résultat | Détail |', '|---|---|---|']
    lines += [f"| {c['id']} | {'réussi' if c['ok'] else '**ÉCHEC**'} | {c['detail'].replace('|', '/')} |"
              for c in r['checks']]
    lines += ['', '## Coût mesuré (estimation du hub, par payeur)', '',
              '| Payeur | Appels | Jetons entrée | Jetons sortie | Coût ($) |', '|---|---|---|---|---|']
    lines += [f"| {name} | {c['calls']} | {c['input_tokens']} | {c['output_tokens']} | {c['spent_usd']:.4f} |"
              for name, c in r['costs'].items()]
    lines += ['', f"Total : {sum(c['spent_usd'] for c in r['costs'].values()):.4f} $", '', '## Tours (vue joueur)', '']
    for number, t in enumerate(r['turns'], 1):
        relief = ' ; relève : ' + json.dumps(t['relief'], ensure_ascii=False) if t['relief'] else ''
        lines.append(f"{number}. joueur {t['player'] + 1} : {t['status']}{' ' + t['error'] if t['error'] else ''}, "
                     f"{t['seconds']} s{relief}")
    if r['commits']:
        lines += ['', 'Commits : ' + ', '.join(f'{k}@{v}' for k, v in sorted(r['commits'].items()))]
    return '\n'.join(lines) + '\n'


def finish(report, turns, spent, texts, logs, gm, key):
    report.check('aucune-cle-dans-les-reponses', not leaks(texts, key), f'{len(texts)} réponses lues : {leaks(texts, key)}')
    unread = [name for name, text in logs if not text]
    report.check('aucune-cle-dans-les-journaux', not leaks(logs, key) and not unread,
                 f'{len(logs) - len(unread)} journaux lus, fuite : {leaks(logs, key)}, illisibles : {unread}')
    production_refusals(report, gm)
    return turns, spent


def main(argv=None, stdin=sys.stdin, root=ROOT, environ=None):
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('mode', choices=['preprod', 'local'])
    parser.add_argument('-p', dest='project', default=environ.get('RPG_PROJECT', ''))
    parser.add_argument('cap', type=float, help="plafond par séance de l'hôte, en dollars")
    parser.add_argument('--simule', action='store_true', help='pile locale sans clé : appel au modèle simulé')
    parser.add_argument('--out', help='dossier des résultats (défaut : RECETTE_CLAUDE_DIR, sinon .local/recettes-claude)')
    args = parser.parse_intermixed_args(argv)
    started = datetime.now(timezone.utc).replace(microsecond=0)
    out = Path(args.out or environ.get('RECETTE_CLAUDE_DIR') or root / '.local/recettes-claude')
    try:
        domain = preprod.target(root, args.project, environ) if args.mode == 'preprod' else None
        cap = check_cap(args.cap)
        if args.simule and args.mode != 'local':
            raise Refused('--simule : pile locale seulement')
        today, _ = claude.spent(out, started)
        if not args.simule and today + 2 * cap > claude.DAILY_CAP:  # crédit de test : même plafond du jour (CA-7)
            raise Refused(f'plafond du jour : {today:.2f} $ déjà dépensés aujourd’hui (UTC) + {2 * cap:g} $ dépasseraient '
                          f'{claude.DAILY_CAP:g} $')
        key = SIMULATED_KEY if args.simule else claude.read_key(stdin)
    except (Refused, preprod.Refused, claude.Refused) as refused:
        print(f'erreur : {refused}', file=sys.stderr)
        return 2
    label = f'recette-fournisseurs-{started:%Y%m%dT%H%M%SZ}'
    entry = {'date': started.isoformat(), 'mode': args.mode, 'model': 'haiku', 'cap': 2 * cap, 'label': label}
    if not args.simule:  # avant toute dépense : une recette interrompue compte pour son plafond dans le total du jour
        claude.remember(out, entry | {'cost': 2 * cap, 'provisional': True})
    report, clock = Report(), time.monotonic()
    try:
        if args.mode == 'preprod':
            turns, spent, texts, logs, gm = run_preprod(report, root, args.project, domain, key, cap)
            found = claude.commits(root)
        else:
            turns, spent, texts, logs, gm, tmp = run_local(report, key, cap, out, args.simule)
            from support.stack import ROOT as REPOS
            found = claude.commits(REPOS)
        finish(report, turns, spent, texts, logs, gm, key)
    except Refused as refused:  # refus avant la partie (pile locale absente) : rien n'a été dépensé
        claude.forget(out, label)
        print(f'erreur : {refused}', file=sys.stderr)
        return 2
    except Exception as error:  # noqa: BLE001 - réseau, docker, réponse inattendue : code 1, jamais de trace
        print(f'erreur : recette interrompue ({type(error).__name__}) : {error}', file=sys.stderr)
        return 1
    if not args.simule:  # le coût mesuré remplace la ligne provisoire
        claude.forget(out, label)
        claude.remember(out, entry | {'cost': round(sum(c['spent_usd'] for c in spent.values()), 6)})
    r = {'date': started.isoformat(), 'mode': args.mode + (' simulé' if args.simule else ''), 'label': label, 'cap': cap, 'model': MODEL,
         'seconds': round(time.monotonic() - clock, 1), 'checks': report.checks, 'costs': spent, 'turns': turns,
         'commits': found, 'ok': report.ok()}
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    claude._write(out / f'{label}.json', json.dumps(r, ensure_ascii=False, indent=1))
    claude._write(out / f'{label}.md', render(r))
    if args.mode == 'local' and r['ok']:
        shutil.rmtree(tmp, ignore_errors=True)
    print(render(r))
    print(f"résultats : {out / (label + '.json')} et .md", file=sys.stderr)
    return 0 if r['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())

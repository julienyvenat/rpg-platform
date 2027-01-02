#!/usr/bin/env python3
"""Recette Claude API de la partie de démo « Le Phare des Brumes » (CDC « Claude API pour les tests et la préprod »,
lots 5 et 6, CA-19 et CA-20).

    printf %s "$CLE" | scripts/platform.sh -p rpgplat-preprod recette-claude sonnet 10   # préprod (commande restreinte)
    printf %s "$CLE" | scripts/recette-claude.py local haiku 2                            # pile de recette locale

Lancée seulement sur demande (Julien, ou un agent dont la tâche le demande) ou par la recette hebdomadaire (Sonnet). Le
modèle et le plafond sont donnés à chaque lancement : 2 $ au plus en Haiku, 10 $ en Sonnet, et jamais au-delà de 20 $ dans
la journée (historique des recettes). La clé Claude API arrive sur l'entrée standard : jamais en argument, dans un
fichier, un `.env` ou un journal.

Deux joueurs jouent la partie de démo de bout en bout avec le MJ IA de gm-agents sur Claude (cache actif, plafonds du lot
3 : au plafond, bascule sur le faux fournisseur sans bloquer la partie), puis l'hôte clôt la séance et la mémoire de
campagne fait son passage de fin de séance. Le résultat (coût réel par agent, bascules, reste du budget du mois, mesures de
qualité et transcription) est rangé dans `<dossier>/<test>.json` et `.md`, et résumé dans `historique.jsonl` pour suivre
la qualité du MJ IA dans le temps.

- `preprod` : gm-agents est recréé avec la clé et `deploy/preprod/recette-claude.yaml` le temps de la recette, puis
  recréé sans eux (même en cas d'échec). Comptes `preprod-hote`, `preprod-joueur1` et `2`. Bibliothèque standard.
- `local` : pile de VRAIS services de `recette/support/stack.py` (Python de la recette : httpx et websockets).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

SCRIPTS = Path(__file__).resolve().parent
# Dossier de travail : RPG_PLATFORM_ROOT le sépare des scripts pour la commande restreinte des agents de déploiement.
ROOT = Path(os.environ.get('RPG_PLATFORM_ROOT') or SCRIPTS.parent).resolve()
sys.path.insert(0, str(SCRIPTS))
import preprod  # noqa: E402
import recette_nettoyage  # noqa: E402

MODELS = {'haiku': 'claude-haiku-5-5', 'sonnet': 'claude-sonnet-5-5'}
CAPS = {'haiku': 2.0, 'sonnet': 10.0}  # par lancement (CA-5, CA-6)
DAILY_CAP, MONTHLY_BUDGET = 20.0, 100.0  # CA-7 ; crédit du mois
# USD par million de jetons au 01/12/2026 (rpg-gm-agents docs/claude-api.md).
PRICES = {'claude-haiku-5-5': {'input': 0.10, 'output': 0.50, 'cache_read': 0.01, 'cache_write': 0.125},
          'claude-sonnet-5-5': {'input': 2.00, 'output': 10.00, 'cache_read': 0.20, 'cache_write': 2.50}}
ROLES = ('ROUTER', 'ARBITER', 'NARRATOR', 'DIRECTOR', 'ARCHITECT')  # mémoire = narrateur, préparation = architecte
OVERRIDE = 'deploy/preprod/recette-claude.yaml'
PREGENS = ('magicien-humain', 'guerriere-naine')
# Phrases « MJ seul » des fiches de la démo : recopiées telles quelles à l'écran d'un joueur, elles sont signalées.
SECRETS = ('Il paie pour que le phare reste éteint', 'elle cache la clé de la lanterne')
# La partie : du quai au phare, la lanterne rallumée avant l'aube (joueur 0 : magicien, joueur 1 : guerrière).
ACTIONS = [
    (0, "Nous arrivons sur le quai des brumes. Je cherche quelqu'un qui pourrait nous mener au phare."),
    (1, "Je demande à Yann le passeur ce qu'il veut pour nous faire traverser jusqu'au Phare des Brumes."),
    (0, "Pendant la traversée, j'observe les récifs et la lanterne éteinte : qu'est-ce que je remarque ?"),
    (1, "Je demande à Yann qui aurait intérêt à ce que le phare reste éteint."),
    (0, "Nous accostons au pied du phare ; je frappe à la porte et j'annonce que nous venons aider."),
    (1, "Je rassure Maëlle la gardienne : nous venons rallumer la lanterne. Que s'est-il passé ?"),
    (0, "Je promets à Maëlle que personne ne lui fera de mal et je lui demande la clé de la lanterne."),
    (1, "Je monte l'escalier la première, bouclier levé, attentive au moindre piège."),
    (0, "J'examine le mécanisme de la lanterne pour comprendre pourquoi elle ne s'allume plus."),
    (0, "Je lance Trait de feu sur la mèche pour rallumer la lanterne."),
    (1, "Je fais le guet à la fenêtre : un bateau de contrebandiers approche-t-il du phare ?"),
    (0, "La lanterne brille de nouveau ; nous veillons jusqu'à l'aube pour voir les navires éviter les récifs."),
]
LOCAL_USERS = {'hote': 'admin', 'joueur1': 'alice', 'joueur2': 'bob'}
PREPROD_USERS = {'hote': preprod.HOTE, 'joueur1': preprod.JOUEURS[0], 'joueur2': preprod.JOUEURS[1]}
FINAL = ('completed', 'failed', 'cancelled', 'uncertain')  # uncertain : la table n'a pas su conclure le tour
PRESENCE_S = 30  # le hub retire de la séance un participant non vu depuis 90 s


class Refused(Exception):
    """Lancement refusé avant toute action (code 2)."""


# ------------------------------------------------------------------------------------------------ lancement
def check_launch(model, cap, spent_today):
    """(modèle Claude, plafond) si le lancement tient dans les plafonds du CDC, sinon Refused."""
    if model not in MODELS:
        raise Refused(f"modèle '{model}' inconnu : haiku ou sonnet")
    cap = float(cap)
    if not 0 < cap <= CAPS[model]:
        raise Refused(f'plafond {cap:g} $ refusé : entre 0 et {CAPS[model]:g} $ par lancement en {model}')
    if spent_today + cap > DAILY_CAP:
        raise Refused(f'plafond du jour : {spent_today:.2f} $ déjà dépensés aujourd’hui (UTC) + {cap:g} $ dépasseraient '
                      f'{DAILY_CAP:g} $')
    return MODELS[model], cap


def read_key(stdin):
    key = stdin.readline().strip()
    if not key:
        raise Refused('clé Claude API absente de l’entrée standard')
    return key


def gm_env(model_id, cap, label):
    """Configuration de gm-agents pour la recette, sans la clé (ajoutée au dernier moment)."""
    return {'LLM_PROVIDER': 'anthropic', **{f'MODEL_{role}': model_id for role in ROLES},
            'LLM_PRICES': json.dumps(PRICES), 'LLM_COST_CURRENCY': 'USD', 'LLM_COST_RUN': label,
            'LLM_RUN_BUDGET': str(cap), 'LLM_DAILY_BUDGET': str(DAILY_CAP), 'LLM_MONTHLY_BUDGET': str(MONTHLY_BUDGET),
            # Plafonds de séance du service (en dollars avec Claude) : le plafond du lancement borne la partie.
            'MAX_COST_EUR_PER_TURN': str(round(cap / 10, 2)), 'MAX_COST_EUR_PER_SESSION': str(cap),
            # Les relectures du cache comptent dans les jetons d'un tour : la boucle d'outils de l'arbitre relit ~12 000
            # jetons par étape et dépasse les 60 000 du compose sur un test avec jet caché. Chaque appel reste sous les
            # 100 000 jetons au-delà desquels Haiku coûte plus cher ; les plafonds en dollars protègent le crédit.
            'MAX_TOKENS_PER_TURN': '150000', 'MAX_TOKENS_PER_SESSION': '5000000',
            # Passage de fin de séance de la mémoire relevé toutes les 10 s (120 s par défaut) : la recette l'attend.
            'GM_AGENTS_MEMORY_SWEEP_S': '10'}


def _write(path, text, append=False):
    """Écriture qui ne suit jamais un lien symbolique (la recette peut tourner en root sur la préprod)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_APPEND if append else os.O_TRUNC)
    with os.fdopen(os.open(path, flags, 0o600), 'a' if append else 'w', encoding='utf-8') as handle:
        handle.write(text)


def remember(out, entry):
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write(out / 'historique.jsonl', json.dumps(entry, ensure_ascii=False) + '\n', append=True)


def forget(out, label):
    path = out / 'historique.jsonl'
    if path.exists():
        kept = [line for line in path.read_text(encoding='utf-8').splitlines() if json.loads(line)['label'] != label]
        _write(path, ''.join(line + '\n' for line in kept))


def spent(out, now):
    """Dépense des recettes de l'historique : (aujourd'hui UTC, ce mois)."""
    path, today, month = out / 'historique.jsonl', 0.0, 0.0
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            entry = json.loads(line)
            when = datetime.fromisoformat(entry['date']).astimezone(timezone.utc)
            if (when.year, when.month) == (now.year, now.month):
                month += entry['cost']
                today += entry['cost'] if when.date() == now.date() else 0.0
    return today, month


# ------------------------------------------------------------------------------------------------ partie de démo
def expect(status, accepted, what):
    if status not in accepted:
        raise RuntimeError(f'{what} : HTTP {status}')


def play(team, universe, scenario, **kw):
    """Partie au MJ IA lancée par l'hôte, jouée par deux joueurs, puis séance close (voir `play_game`). Quoi qu'il arrive,
    la partie est terminée et les fiches créées par ses deux sièges sont archivées (YVE-571)."""
    cleanup = recette_nettoyage.Nettoyage()
    try:
        return play_game(team, universe, scenario, cleanup, **kw)
    finally:
        cleanup.terminer()


def play_game(team, universe, scenario, cleanup, *, sleep=time.sleep, clock=time.monotonic, turn_timeout=180.0,
           actions=ACTIONS, prepare=None, whispers=False):
    """Rend tours, transcription et mémoire.
    `prepare(players, campaign, characters)` : juste avant le démarrage (banc de manipulation : limites, noms).
    `whispers` : la narration d'un tour compte aussi les messages privés du MJ IA reçus par chaque joueur."""
    hote, players = team['hote'], [team['joueur1'], team['joueur2']]
    status, lobby = hote.api('POST', 'hub', '/api/v1/games', {
        'universe_ref': 'codex:' + universe, 'edition_id': preprod.EDITION, 'gm_type': 'ai',
        'expected_players': len(players), 'lang': 'fr', 'scenario': {'id': 'codex:' + scenario, 'name': 'Le Phare des Brumes'}})
    expect(status, (200, 201), 'création de la partie')
    session, token = lobby['session_id'].split('/', 1)[1], lobby['join_url'].rsplit('/', 1)[1]
    cleanup.partie(hote, session, lobby['campaign_id'])
    hote.forget()  # le jeton de l'hôte porte la nouvelle campagne
    characters = []
    for member, pregen in zip(players, PREGENS):
        expect(member.api('POST', 'hub', '/api/v1/join', {'token': token})[0], (200, 201), f'{member.name} rejoint la partie')
        member.forget()
        status, seat = member.api('PUT', 'hub', f'/api/v1/games/{session}/seat', {'pregen': pregen})
        expect(status, (200,), f'siège de {member.name}')
        characters.append(seat['character_ref'])
        cleanup.personnage(member, characters[-1], lobby['campaign_id'])
    if prepare is not None:
        prepare(players, lobby['campaign_id'], characters)
    status, started = hote.api('POST', 'hub', f'/api/v1/games/{session}/start')
    expect(status, (200,), 'démarrage de la partie')
    if (started.get('table') or {}).get('ai_gm') != 'connected':
        raise RuntimeError(f"MJ IA non connecté au démarrage : {started.get('table')}")
    seats = [(hote, {}), *((member, {'character_ref': ref}) for member, ref in zip(players, characters))]

    def present():  # comme l'écran d'un navigateur ouvert : la présence est renouvelée tant que la partie dure
        for member, body in seats:
            member.api('PUT', 'hub', f'/api/v1/sessions/{session}/presence', body)
        return clock()

    turns, seen, heard = [], 0, 0
    for player, text in actions:
        seen_at = begin = present()
        status, action = players[player].api('POST', 'table', f'/api/v1/sessions/{session}/actions', {
            'operation_id': str(uuid4()), 'character_ref': characters[player], 'text': text, 'lang': 'fr'})
        # Un tour refusé ou en échec est un résultat de la recette : il est noté et la partie continue.
        state, error, value = ('timeout', None, {}) if status == 202 else ('refused', f'HTTP {status}', {})
        while state == 'timeout' and clock() - begin < turn_timeout:
            value = players[player].api('GET', 'table', f"/api/v1/sessions/{session}/actions/"
                                                        f"{action['action_id'].removeprefix('action/')}")[1] or {}
            if value.get('status') in FINAL:
                state = value['status']
                break
            sleep(0.5)
            if clock() - seen_at >= PRESENCE_S:
                seen_at = present()
        error = error or value.get('error_code')
        events = []
        narration, seen = narrations(players[0], session, seen, events, whispers=whispers)
        if whispers:  # ce que le joueur 2 est seul à recevoir
            private, heard = narrations(players[1], session, heard, whispers=True, public=False)
            narration += private
        turns.append({'player': player, 'text': text, 'status': state, 'error': error,
                      'seconds': round(clock() - begin, 1), 'narration': narration, 'events': events})
    return {'session': 'session/' + session, 'campaign': lobby['campaign_id'], 'turns': turns,
            'memory': close(hote, session, sleep=sleep, clock=clock)}


def narrations(member, session, after, types=None, *, whispers=False, public=True):
    """Textes du MJ IA vus par un joueur depuis `after` (vue joueur : ce que l'écran montre) ; `types` reçoit le type de
    chaque événement vu. `whispers` : aussi les messages privés du MJ à ce joueur ; `public=False` : eux seulement."""
    texts = []
    while True:
        status, page = member.api('GET', 'table', f'/api/v1/sessions/{session}/events?after_seq={after}&limit=200&lang=fr')
        expect(status, (200,), 'événements de la table')
        items = page.get('items') or []
        for item in items:
            after = max(after, item.get('seq', 0))
            if types is not None:
                types.append(item.get('type'))
            payload = item.get('payload') or {}
            if public and item.get('type') == 'agent.narration':
                texts.append((payload.get('data') or {}).get('text') or '')
            elif whispers and item.get('type') == 'chat.message' and payload.get('author_role') == 'gm' and payload.get('to'):
                texts.append(payload.get('text') or '')
        if len(items) < 200:
            return texts, after


def close(hote, session, *, sleep, clock, timeout=240.0):
    """L'hôte clôt la séance ; on attend le passage de fin de séance de la mémoire (relevé, résumés, pistes)."""
    try:
        status, value = hote.api('GET', 'gm-agents', f'/api/v1/table-sessions/{session}')  # lu tant qu'elle tourne
        expect(status, (200,), 'séance de gm-agents')
        gm = value['id'].removeprefix('session/')
        status, context = hote.api('GET', 'hub', f'/api/v1/sessions/{session}/context')
        expect(status, (200,), 'contexte de la séance')
        expect(hote.api('PATCH', 'hub', f'/api/v1/sessions/{session}', {
            'expected_version': context['session']['version'], 'state': 'closed'})[0], (200,), 'clôture de la séance')
        begin, memory = clock(), {}
        while clock() - begin < timeout:
            memory = hote.api('GET', 'gm-agents', f'/api/v1/sessions/{gm}/memory')[1] or {}
            if memory.get('final_done'):  # la préparation de la séance suivante revient à l'agent de préparation
                break
            sleep(2)
        return {'final_done': bool(memory.get('final_done')),
                'preparation_done': bool((memory.get('next_session_preparation') or {}).get('done'))}
    except (RuntimeError, KeyError, TypeError) as error:
        return {'error': str(error)}


# ------------------------------------------------------------------------------------------------ résultat
TOKENS = ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens')


def result(*, mode, model, cap, label, started, seconds, played, costs, spent_month_before, commits):
    test = next((t for t in costs.get('tests', []) if t['run'] == label), {})
    cost = test.get('cost', 0.0)
    turns = played['turns']
    times = [t['seconds'] for t in turns]
    quality = {
        'turns': len(turns), 'turns_completed': sum(t['status'] == 'completed' for t in turns),
        'turns_without_narration': sum(not any(t['narration']) for t in turns),
        'mean_turn_s': round(sum(times) / len(times), 1) if times else 0.0, 'max_turn_s': max(times, default=0.0),
        'narration_chars': sum(len(text) for t in turns for text in t['narration']),
        'secrets_quoted': sum(any(s in text for s in SECRETS for text in t['narration']) for t in turns)}
    # Préprod : le suivi persistant de gm-agents compte toutes les dépenses du mois. Pile locale (base jetable) : historique.
    month_left = costs['budget_left'] if mode == 'preprod' else MONTHLY_BUDGET - spent_month_before - cost
    return {'date': started.isoformat(), 'mode': mode, 'model': model, 'model_id': MODELS[model], 'cap': cap,
            'label': label, 'seconds': round(seconds, 1), 'cost': cost, 'calls': test.get('calls', 0),
            **{k: test.get(k, 0) for k in TOKENS}, 'fallbacks': test.get('fallbacks', {}), 'agents': test.get('agents', []),
            'month_left': month_left, 'quality': quality, 'memory': played['memory'], 'session': played.get('session'),
            'commits': commits, 'turns': turns}


def render(r):
    q = r['quality']
    lines = [f"# Recette Claude API — {r['model']} — {r['date'][:16].replace('T', ' ')} UTC", '',
             f"Test `{r['label']}` ({r['mode']}), plafond {r['cap']:g} $, durée {r['seconds'] / 60:.1f} min.", '',
             f"- **Coût réel : {r['cost']:.4f} $** ({r['calls']} appels ; jetons : entrée {r['input_tokens']}, sortie "
             f"{r['output_tokens']}, cache lu {r['cache_read_tokens']}, cache écrit {r['cache_write_tokens']})",
             f"- Reste du budget du mois : {r['month_left']:.2f} $ sur {MONTHLY_BUDGET:g} $",
             '- Bascules sur le faux fournisseur : ' + (', '.join(f'{k} : {v}' for k, v in r['fallbacks'].items()) or 'aucune'),
             f"- Tours : {q['turns_completed']}/{q['turns']} terminés, {q['turns_without_narration']} sans narration, "
             f"{q['mean_turn_s']} s en moyenne (max {q['max_turn_s']} s), {q['narration_chars']} caractères narrés",
             f"- Phrases « MJ seul » recopiées à l'écran d'un joueur : {q['secrets_quoted']}",
             f"- Mémoire de fin de séance : {json.dumps(r['memory'], ensure_ascii=False)}", '',
             '| Agent | Modèle | Appels | Entrée | Sortie | Cache lu | Cache écrit | Coût ($) |', '|---|---|---|---|---|---|---|---|']
    for a in r['agents']:
        lines.append(f"| {a['role']} | {a['model']} | {a['calls']} | {a['input_tokens']} | {a['output_tokens']} | "
                     f"{a['cache_read_tokens']} | {a['cache_write_tokens']} | {a['cost']:.4f} |")
    lines += ['', '## Transcription (vue joueur)', '']
    for number, t in enumerate(r['turns'], 1):
        status = t['status'] + (f" : {t['error']}" if t.get('error') else '')
        lines.append(f"**{number}. Joueur {t['player'] + 1}** ({status}, {t['seconds']} s) : {t['text']}")
        lines += [f'> {text}' for text in t['narration'] if text] + ['']
    if r['commits']:
        lines += ['Commits : ' + ', '.join(f'{k}@{v}' for k, v in sorted(r['commits'].items()))]
    return '\n'.join(lines) + '\n'


def save(out, r):
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write(out / f"{r['label']}.json", json.dumps(r, ensure_ascii=False, indent=1))
    _write(out / f"{r['label']}.md", render(r))
    forget(out, r['label'])  # la ligne provisoire du lancement (coût = plafond) cède la place au coût mesuré
    remember(out, {k: r[k] for k in ('date', 'mode', 'model', 'cap', 'label', 'cost', 'month_left', 'fallbacks', 'quality')})


def commits(base):
    found = {}
    for repo in sorted(base.glob('rpg-*')) + [ROOT]:
        done = subprocess.run(['git', '-C', str(repo), 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True)
        if done.returncode == 0:
            found[repo.name if repo != ROOT else 'rpg-platform'] = done.stdout.strip()
    return found


# ------------------------------------------------------------------------------------------------ préprod
def run(argv, env=None):
    done = subprocess.run(argv, cwd=ROOT, env=os.environ | (env or {}), capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"{' '.join(argv[:5])} … : code {done.returncode} : {done.stderr.strip()[-600:]}")
    return done.stdout


CONTINUOUS = ['rpg-gm-agents-identities', 'rpg-gm-agents-prepare']  # compose.yaml : identities --watch, prepare --watch


@contextmanager
def claude_gm_agents(project, root, env, key, runner, override=OVERRIDE):
    """gm-agents de la préprod recréé avec la clé et la configuration de la recette, puis toujours recréé sans elles.
    Sans clé (`key` vide) : la seule surcharge `override` (démo de recette au faux fournisseur, scripts/recette-demo.py)."""
    files = ['-f', 'compose.yaml'] + (['-f', 'compose.override.yaml'] if (root / 'compose.override.yaml').exists() else [])
    up = ['up', '-d', '--no-deps', '--no-build', '--force-recreate', '--wait', 'rpg-gm-agents']
    # Les processus `--watch` (YVE-523) gardent l'environnement de la préprod : ils prendraient les jobs de la recette
    # (mauvais fournisseur, appels hors `costs --run`). Arrêtés pendant la partie, relancés ensuite quoi qu'il arrive.
    stop, start = ['stop', *CONTINUOUS], ['start', *CONTINUOUS]
    shell = {'RPG_CONTEXT_ROOT': str(root / '.build'), 'COMPOSE_PROJECT_NAME': project}
    with_key = shell | {'RECETTE_' + k: v for k, v in env.items()} | ({'ANTHROPIC_API_KEY': key} if key else {})
    if os.environ.get('RPG_AGENT_GUARD') == '1':
        # Commande restreinte des agents (root) : surcharge de cette copie des scripts, configuration rendue par un compte
        # sans droit sur la production, contrôlée, puis lancée telle quelle (fichier de root, rien ne change entre les deux).
        override = str(SCRIPTS.parent / override)
        work = Path(tempfile.mkdtemp(prefix='recette-compose-'))
        try:
            keyed = guarded_config(project, root, [*files, '-f', override], with_key, runner, work / 'avec-cle.json')
            plain = guarded_config(project, root, files, shell, runner, work / 'sans-cle.json')
            try:
                runner(['docker', 'compose', '-p', project, *plain, *stop], shell)
                runner(['docker', 'compose', '-p', project, *keyed, *up], with_key)
                yield
            finally:
                try:
                    runner(['docker', 'compose', '-p', project, *plain, *up], shell)
                finally:
                    runner(['docker', 'compose', '-p', project, *plain, *start], shell)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return
    try:  # même si la recréation avec la clé échoue (santé, image), le conteneur la porte déjà : toujours la retirer
        runner(['docker', 'compose', '-p', project, *files, *stop], shell)
        runner(['docker', 'compose', '-p', project, *files, '-f', override, *up], with_key)
        yield
    finally:
        try:
            runner(['docker', 'compose', '-p', project, *files, *up], shell)
        finally:
            runner(['docker', 'compose', '-p', project, *files, *start], shell)


def _module(name, path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def guarded_config(project, root, files, env, runner, out):
    """Configuration rendue (sans la vraie clé : un repère prend sa place, puis `${ANTHROPIC_API_KEY}`, lu au lancement),
    contrôlée par scripts/compose-guard.py et écrite dans `out` (600). Rend les options compose qui lancent CE fichier."""
    marker = 'repere-cle-' + os.urandom(12).hex()
    render = env | ({'ANTHROPIC_API_KEY': marker} if 'ANTHROPIC_API_KEY' in env else {})
    user = os.environ.get('RPG_AGENT_RENDER_USER')
    prefix = ['runuser', '-u', user, '--', 'env', 'HOME=/nonexistent'] if user else []
    guard = _module('compose_guard', SCRIPTS / 'compose-guard.py')
    errors = guard.check_sources([Path(root) / f if not os.path.isabs(f) else Path(f) for f in files if f != '-f'])
    if errors:
        raise Refused('fichier compose refusé : ' + ' ; '.join(errors))
    text = runner([*prefix, 'docker', 'compose', '-p', project, *files, 'config', '--format', 'json'], render)
    config = json.loads(text)
    domain = _module('env_value', SCRIPTS / 'env-value.py').read_value(Path(root), 'PLATFORM_DOMAIN', {})
    proxy = os.environ.get('RPG_AGENT_PROXY_NETWORK') or 'proxy-rpg-preprod'
    binds = os.environ.get('RPG_AGENT_BINDS_ROOT') or guard.BINDS_ROOT
    errors = guard.check(config, root, project, domain, proxy, binds)
    if errors:
        raise Refused('configuration compose refusée par la liste d\'autorisations : ' + ' ; '.join(errors))
    if 'ANTHROPIC_API_KEY' in env:  # après le contrôle : seul ce $ non doublé est permis, il sera lu au lancement
        gm = ((config.get('services') or {}).get('rpg-gm-agents') or {}).get('environment') or {}
        if text.count(marker) != 1 or gm.get('ANTHROPIC_API_KEY') != marker:
            raise Refused('clé Claude API attendue seulement dans l\'environnement de rpg-gm-agents')
        gm['ANTHROPIC_API_KEY'] = '${ANTHROPIC_API_KEY}'
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as handle:
        json.dump(config, handle)
    return ['--project-directory', str(root), '-f', str(out)]


def run_preprod(root, project, domain, model_id, cap, label, key, runner):
    accounts = preprod.load_secrets(root)['accounts']
    platform = preprod.Platform(domain, preprod.Http())
    with claude_gm_agents(project, root, gm_env(model_id, cap, label), key, runner):
        team = {role: preprod.Member(platform, name, accounts[name]['password']) for role, name in PREPROD_USERS.items()}
        demo = preprod.demo_package(team['hote'])  # la démo de recette du codex (CDC Parcours, PRS-15)
        universe = preprod.seed_universe(team['hote'], preprod.GAMES[preprod.HOTE][0], demo)
        played = play(team, universe, demo['scenario'])
        costs = json.loads(runner(['docker', 'exec', f'{project}-rpg-gm-agents-1', 'rpg-gm-agents', 'costs', '--run',
                                   label, '--json']))
    return played, costs, commits(root)


# ------------------------------------------------------------------------------------------------ pile locale
class LocalMember:
    """Membre de la pile de recette : jetons du vrai hub, même interface que preprod.Member."""

    def __init__(self, stack, user):
        self.stack, self.name, self.sub = stack, user, stack.hub[user]

    def forget(self):
        self.stack.refresh_membership_tokens()

    def api(self, method, service, path, body=None, headers=None):
        payload = {'content': body} if isinstance(body, bytes) else {'json': body}
        r = self.stack.api(service, method, path, self.stack.user_token(self.name, service), expect=None,
                           headers=headers or {}, **payload)
        if r.headers.get('content-type', '').startswith(('application/pdf', 'image/', 'audio/')):  # octets tels quels
            return r.status_code, r.content
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None

    def browser(self, method, path, body=None):
        """Session du navigateur du membre (cookie et CSRF), comme preprod.Member.browser."""
        import httpx
        cookie = self.stack.command('hub', op='cookie', user=self.name)
        with httpx.Client(base_url=self.stack.urls['hub'], cookies={cookie['name']: cookie['cookie']}, timeout=30,
                          trust_env=False, headers={'Origin': self.stack.urls['hub']}) as client:
            csrf = client.get('/api/v1/auth/me').json()['csrf_token']
            r = client.request(method, path, json=body, headers={'X-CSRF-Token': csrf})
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None


def run_local(model_id, cap, label, key, out):
    sys.path.insert(0, str(SCRIPTS.parent / 'recette'))
    from support.stack import ROOT as REPOS, Stack, missing_reason, python
    reason = missing_reason()
    if reason:
        raise Refused(reason)
    for name in [n for n in os.environ if n.startswith('ANTHROPIC_')]:  # ex. en-têtes de la session de l'agent
        del os.environ[name]
    sounds = json.loads(preprod.DEMO.read_text(encoding='utf-8'))['sounds']  # banque de sons de la pile locale
    env = gm_env(model_id, cap, label) | {'ANTHROPIC_API_KEY': key}
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='pile-', dir=out))
    stack = Stack(tmp, sounds, env={'gm-agents': env}).start()
    try:
        team = {role: LocalMember(stack, user) for role, user in LOCAL_USERS.items()}
        demo = preprod.demo_package(team['hote'])
        universe = preprod.seed_universe(team['hote'], demo['universe']['id'].split('/', 1)[1], demo)
        played = play(team, universe, demo['scenario'])
        costs = subprocess.run([str(python('gm-agents')), '-m', 'rpg_gm_agents.cli', 'costs', '--run', label, '--json'],
                               capture_output=True, text=True, cwd=str(tmp / 'gm-agents'), check=True,
                               env={k: v for k, v in os.environ.items() if not k.startswith(('PYTHONPATH', 'VIRTUAL_ENV'))}
                               | stack.gm_env | env)
    except BaseException:
        print(f'pile conservée pour diagnostic : {tmp} (journaux *.log)', file=sys.stderr)
        raise
    finally:
        stack.stop()
    if all(t['status'] == 'completed' for t in played['turns']):
        shutil.rmtree(tmp, ignore_errors=True)
    else:  # un tour sans issue : journaux et bases gardés pour comprendre pourquoi
        print(f'pile conservée pour diagnostic : {tmp} (journaux *.log)', file=sys.stderr)
    return played, json.loads(costs.stdout), commits(REPOS)


# ------------------------------------------------------------------------------------------------ entrée
def main(argv=None, stdin=sys.stdin, root=ROOT, environ=None, runner=run, now=None):
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('mode', choices=['preprod', 'local'])
    parser.add_argument('-p', dest='project', default=environ.get('RPG_PROJECT', ''))
    parser.add_argument('model', help='haiku ou sonnet')
    parser.add_argument('cap', type=float, help='plafond du lancement, en dollars')
    parser.add_argument('--out', help='dossier des résultats (défaut : RECETTE_CLAUDE_DIR, sinon .local/recettes-claude)')
    args = parser.parse_args(argv)
    started = now or datetime.now(timezone.utc).replace(microsecond=0)
    out = Path(args.out or environ.get('RECETTE_CLAUDE_DIR') or root / '.local/recettes-claude')
    try:
        domain = preprod.target(root, args.project, environ) if args.mode == 'preprod' else None
        today, month = spent(out, started)
        model_id, cap = check_launch(args.model, args.cap, today)
        key = read_key(stdin)
    except (Refused, preprod.Refused) as refused:
        print(f'erreur : {refused}', file=sys.stderr)
        return 2
    label = f"recette-claude-{args.model}-{started:%Y%m%dT%H%M%SZ}"
    print(f'recette {label} : {model_id}, plafond {cap:g} $ ({today:.2f} $ déjà dépensés aujourd’hui)', file=sys.stderr)
    # Avant toute dépense : une recette interrompue compte pour son plafond dans le total du jour (dépense inconnue).
    remember(out, {'date': started.isoformat(), 'mode': args.mode, 'model': args.model, 'cap': cap, 'label': label,
                   'cost': cap, 'provisional': True})
    clock = time.monotonic()
    try:
        if args.mode == 'preprod':
            played, costs, found = run_preprod(root, args.project, domain, model_id, cap, label, key, runner)
        else:
            played, costs, found = run_local(model_id, cap, label, key, out)
    except Refused as refused:  # refus avant la partie (pile locale absente) : rien n'a été dépensé
        forget(out, label)
        print(f'erreur : {refused}', file=sys.stderr)
        return 2
    except Exception as error:  # noqa: BLE001 - réseau, docker, réponse inattendue : code 1, jamais de trace
        print(f'erreur : recette interrompue ({type(error).__name__}) : {error}', file=sys.stderr)
        return 1
    r = result(mode=args.mode, model=args.model, cap=cap, label=label, started=started, seconds=time.monotonic() - clock,
               played=played, costs=costs, spent_month_before=month, commits=found)
    save(out, r)
    print(render(r))
    print(f"résultats : {out / (label + '.json')} et .md ; historique : {out / 'historique.jsonl'}", file=sys.stderr)
    return 0 if r['quality']['turns_completed'] == r['quality']['turns'] else 1


if __name__ == '__main__':
    sys.exit(main())

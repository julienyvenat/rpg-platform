"""Calcul du voyant (SA-2) à partir des mesures relevées : vert, orange, rouge ou inconnu.

Seuils (proposés dans le CDC, validés par Julien le 02/12/2026) :
- rouge : service sans réponse depuis 2 minutes (SA-16), ou dépendance propre en panne (base, stockage) ;
- orange : réponse en échec depuis moins de 2 minutes, temps de réponse médian au-delà de 1 s, dépendance dégradée,
  fournisseur d'IA en échec sur au moins la moitié de ses appels des 10 dernières minutes, file des images ou voix de
  20 jobs ou plus, carte graphique configurée mais injoignable, latence médiane des joueurs au-delà de 1 s, dépassement
  durable des objectifs d'accès rapide (SA-10b) : sur la dernière heure, au moins 3 mesures et une médiane au-delà de 3 s
  pour ouvrir une table ou de 1 s pour changer de vue ;
- inconnu : aucune mesure du service, ou collecte arrêtée (dernière passe plus vieille que 3 intervalles).
Jamais de faux vert : sans mesure fraîche, le voyant est inconnu.
"""
from datetime import datetime, timedelta

TOMBE_APRES_S = 120
LENT_MS = 1000
FENETRE_IA_S = 600
TAUX_ERREURS_IA = 0.5
APPELS_IA_MIN = 3
FILE_PLEINE = 20
# Jobs de media comptés dans la file « pleine » : la musique générée (rpg-media docs/music.md), lot de nuit en dernière
# priorité, n'y entre pas.
TYPES_FILE = ('image', 'speech', 'sound')
# Accès rapide aux tables (ART-6, SA-10b) : objectifs et nombre de mesures d'un dépassement durable.
OBJECTIFS_MS = {'table_open': (3000, 'ouverture des tables au-delà de 3 s'),
               'view_switch': (1000, 'changement de vue au-delà de 1 s')}
MESURES_MIN = 3

NIVEAUX = ('green', 'orange', 'red', 'unknown')
GRAVITE = {'green': 0, 'unknown': 1, 'orange': 2, 'red': 3}

FONCTIONS = {
    'rpg-hub': (('La connexion et les campagnes sont lentes en ce moment.',
                 'La connexion et les campagnes sont indisponibles pour le moment.'),
                ('Sign-in and campaigns are slow right now.', 'Sign-in and campaigns are unavailable for now.')),
    'rpg-table': (('La table de jeu est lente en ce moment.', 'La table de jeu est indisponible pour le moment.'),
                  ('The game table is slow right now.', 'The game table is unavailable for now.')),
    'rpg-gm-agents': (('Le MJ IA est lent en ce moment.', 'Le MJ IA est indisponible pour le moment.'),
                      ('The AI game master is slow right now.', 'The AI game master is unavailable for now.')),
    'rpg-media': (('Les images et les voix sont lentes en ce moment.',
                   'Les images et les voix sont indisponibles pour le moment.'),
                  ('Images and voices are slow right now.', 'Images and voices are unavailable for now.')),
    'rpg-characters': (('Les fiches de personnage sont lentes en ce moment.',
                        'Les fiches de personnage sont indisponibles pour le moment.'),
                       ('Character sheets are slow right now.', 'Character sheets are unavailable for now.')),
    'rpg-codex': (('Les univers et les scénarios sont lents en ce moment.',
                   'Les univers et les scénarios sont indisponibles pour le moment.'),
                  ('Worlds and scenarios are slow right now.', 'Worlds and scenarios are unavailable for now.')),
    'rpg-relais': (('Les échanges entre services sont lents en ce moment.',
                    'Les échanges entre services sont lents en ce moment.'),
                   ('Calls between services are slow right now.', 'Calls between services are slow right now.')),
    'rpg-rules': (('Les règles du jeu sont lentes en ce moment.', 'Les règles du jeu sont indisponibles pour le moment.'),
                  ('Game rules are slow right now.', 'Game rules are unavailable for now.')),
}
PHRASES = {
    'green': {'fr': 'Tout fonctionne normalement.', 'en': 'Everything is working normally.'},
    'unknown': {'fr': 'État de la plateforme inconnu pour le moment.', 'en': 'Platform status is unknown right now.'},
    'orange': {'fr': 'Plusieurs fonctions sont lentes en ce moment.', 'en': 'Several features are slow right now.'},
    'red': {'fr': 'Plusieurs fonctions sont indisponibles pour le moment.', 'en': 'Several features are unavailable for now.'},
}


def horodatage(texte):
    return datetime.fromisoformat(texte.replace('Z', '+00:00'))


def iso(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%S.') + f'{moment.microsecond // 1000:03d}Z'


def _mediane(valeurs):
    valeurs = sorted(valeurs)
    return valeurs[len(valeurs) // 2] if valeurs else None


def _variation(echantillons, maintenant, extraire):
    """Somme des compteurs cumulés d'un service sur la fenêtre : dernier relevé moins le plus ancien de la fenêtre du même
    démarrage (un redémarrage remet les compteurs à zéro : on garde alors les valeurs du nouveau processus)."""
    recents = [e for e in echantillons if e['ok'] and horodatage(e['ts']) >= maintenant - timedelta(seconds=FENETRE_IA_S)]
    if not recents:
        return {}
    dernier = recents[-1]
    base = next((e for e in recents if e.get('started_at') == dernier.get('started_at')), dernier)
    fin, debut = extraire(dernier), (extraire(base) if base is not dernier else {})
    return {cle: {k: v - debut.get(cle, {}).get(k, 0) for k, v in valeurs.items()} for cle, valeurs in fin.items()}


def _ia(metriques):
    totaux = {}
    for ligne in (metriques or {}).get('ai_providers') or []:
        compte = totaux.setdefault(ligne.get('provider') or '?', {'calls': 0, 'errors': 0})
        compte['calls'] += int(ligne.get('calls') or 0)
        compte['errors'] += int(ligne.get('errors') or 0)
    return totaux


def niveau_service(echantillons, maintenant):
    """(niveau, raison) d'un service d'après ses relevés, du plus ancien au plus récent."""
    if not echantillons:
        return 'unknown', 'aucune mesure'
    dernier = echantillons[-1]
    reussis = [e for e in echantillons if e['ok']]
    if not dernier['ok']:
        depuis = horodatage(reussis[-1]['ts']) if reussis else horodatage(echantillons[0]['ts'])
        if (maintenant - depuis).total_seconds() >= TOMBE_APRES_S:
            return 'red', 'sans réponse depuis 2 minutes'
        return 'orange', 'réponse en échec'
    par_internet = (dernier.get('metrics') or {}).get('par_internet') or []
    if par_internet:  # relais interne (YVE-540) : un service joint les autres par Internet
        return 'orange', 'passe par Internet : ' + ', '.join(map(str, par_internet))
    deps = (dernier.get('dependencies') or {}).values()
    if any(d.get('status') == 'down' for d in deps):
        return 'red', 'dépendance en panne'
    if any(d.get('status') == 'degraded' for d in deps) or dernier.get('status') == 'degraded':
        return 'orange', 'dépendance dégradée'
    latence = _mediane([e['latency_ms'] for e in reussis[-3:]])
    if latence is not None and latence > LENT_MS:
        return 'orange', 'temps de réponse lent'
    metriques = dernier.get('metrics') or {}
    for fournisseur, compte in _variation(echantillons, maintenant, lambda e: _ia(e.get('metrics'))).items():
        if compte['calls'] >= APPELS_IA_MIN and compte['errors'] >= TAUX_ERREURS_IA * compte['calls']:
            return 'orange', f'fournisseur d\'IA {fournisseur} en échec'
    files = (metriques.get('jobs') or {}).get('queued') or {}
    if sum(int(files.get(k) or 0) for k in TYPES_FILE) >= FILE_PLEINE:
        return 'orange', 'file des images et voix pleine'
    gpu = metriques.get('gpu') or {}
    if gpu.get('configured') and gpu.get('reachable') is False:
        return 'orange', 'carte graphique injoignable'
    latence_joueurs = (metriques.get('connections') or {}).get('latency_ms_p50')
    if latence_joueurs is not None and latence_joueurs > LENT_MS:
        return 'orange', 'latence des joueurs élevée'
    temps = metriques.get('timings') or {}
    for sorte, (objectif, raison) in OBJECTIFS_MS.items():
        ligne = temps.get(sorte) or {}
        if (ligne.get('count') or 0) >= MESURES_MIN and (ligne.get('p50_ms') or 0) > objectif:
            return 'orange', raison
    return 'green', 'normal'


def calculer(par_service, maintenant, derniere_passe, intervalle_s):
    """Voyant global : le pire des services ; phrase du service en cause, ou phrase générale s'ils sont plusieurs."""
    collecte_arretee = derniere_passe is None or (maintenant - derniere_passe).total_seconds() > 3 * intervalle_s
    services = {}
    for nom, echantillons in par_service.items():
        niveau, raison = ('unknown', 'collecte arrêtée') if collecte_arretee else niveau_service(echantillons, maintenant)
        services[nom] = {'level': niveau, 'reason': raison}
    if collecte_arretee or not services:
        niveau = 'unknown'
    else:
        niveau = max((s['level'] for s in services.values()), key=GRAVITE.get)
    en_cause = [nom for nom, s in services.items() if s['level'] == niveau]
    if niveau in ('orange', 'red') and len(en_cause) == 1 and en_cause[0] in FONCTIONS:
        fr, en = FONCTIONS[en_cause[0]]
        rang = 0 if niveau == 'orange' else 1
        message = {'fr': fr[rang], 'en': en[rang]}
    else:
        message = dict(PHRASES[niveau])
    return {'level': niveau, 'message': message, 'services': services, 'computed_at': iso(maintenant),
            'last_collection_at': iso(derniere_passe) if derniere_passe else None}

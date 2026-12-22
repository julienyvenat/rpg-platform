"""Alertes Pushover (CDC Page santé, lot 4, SA-13 à SA-17) : urgent ou normal, une seule alerte par problème, puis une
notification de retour à la normale.

Seuils (validés par Julien le 02/12/2026) :
- urgent (priorité Pushover 1 : passe les heures calmes) : production tombée (le hub, porte d'entrée, en panne) ; service
  en panne pendant une partie en cours, avec le nom de la partie ;
- normal : service en panne hors partie, sauvegarde échouée, carte graphique saturée (file de 20 jobs ou plus, ou mémoire
  pleine à 95 %), fournisseur d'IA en échec sur la moitié de ses appels des 10 dernières minutes, disque presque plein ;
- un problème n'est signalé qu'après 2 minutes sans interruption (SA-16), et clos après 1 minute sans lui.
Un service est en panne quand il ne répond pas, ou quand une de ses dépendances (base, stockage) est en panne ; une
dépendance en panne chez plusieurs services (Postgres) est un seul problème. Une alerte normale devenue urgente (une partie
commence pendant la panne) est renvoyée une fois, en urgent.
"""
import http.client
import json
import math
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

from rpg_sante.etat import APPELS_IA_MIN, FILE_PLEINE, TAUX_ERREURS_IA, TYPES_FILE, _ia, _variation, horodatage, iso

SEUIL_S = 120
RETOUR_APRES_S = 60
DISQUE_LIBRE_MIN = 0.10
MEMOIRE_GPU_PLEINE = 0.95
PUSHOVER_URL = 'https://api.pushover.net/1/messages.json'
PRIORITES = {'urgent': 1, 'normal': 0}


@dataclass(frozen=True)
class Probleme:
    niveau: str
    titre: str
    detail: str


def journal(evenement, message, **champs):
    print(json.dumps({'timestamp': iso(datetime.now(timezone.utc)), 'level': 'WARNING', 'service': 'rpg-sante', 'event': evenement,
                      'message': message, **champs}, ensure_ascii=False), flush=True)


def parties_en_cours(par_service):
    """Parties en cours d'après le dernier relevé réussi du hub (`sessions`, avec leur nom) ; à défaut, les parties de la
    table où un joueur est connecté (identifiant seulement)."""
    for echantillon in reversed(par_service.get('rpg-hub') or []):
        metriques = echantillon.get('metrics') or {}
        if echantillon['ok'] and isinstance(metriques.get('sessions'), list):
            return [s.get('name') or s.get('session_id') for s in metriques['sessions'] if s.get('name') or s.get('session_id')]
    for echantillon in reversed(par_service.get('rpg-table') or []):
        if echantillon['ok']:
            sessions = ((echantillon.get('metrics') or {}).get('connections') or {}).get('sessions') or []
            return [s['session_id'] for s in sessions if s.get('session_id') and (s.get('connections') or 0) > 0]
    return []


def _disque_plein(libre, total):
    return isinstance(libre, (int, float)) and isinstance(total, (int, float)) and total > 0 and libre / total < DISQUE_LIBRE_MIN


def problemes(par_service, maintenant, sauvegarde=None, disque=None):
    """Problèmes présents maintenant, par clé stable (`panne:rpg-table`, `sauvegarde`…). `par_service` : relevés récents
    de chaque service, du plus ancien au plus récent ; `disque` : (libre, total) du volume du collecteur."""
    trouves, dependances = {}, {}
    parties = parties_en_cours(par_service)
    detail = ('Partie en cours : ' + ', '.join(f'« {nom} »' for nom in parties[:5]) + '.') if parties \
        else 'Aucune partie en cours.'

    def panne(cle, titre, services):
        if 'rpg-hub' in services:
            trouves[cle] = Probleme('urgent', f'Production tombée ({titre})', detail)
        else:
            trouves[cle] = Probleme('urgent' if parties else 'normal', titre, detail)

    for service, echantillons in par_service.items():
        if not echantillons:
            continue
        dernier = echantillons[-1]
        if not dernier['ok']:
            panne(f'panne:{service}', f'{service} ne répond plus', [service])
            continue
        en_panne = [nom for nom, d in (dernier.get('dependencies') or {}).items() if d.get('status') == 'down']
        for nom in en_panne:
            dependances.setdefault(nom, []).append(service)
        if en_panne:
            continue
        metriques = dernier.get('metrics') or {}
        for fournisseur, compte in _variation(echantillons, maintenant, lambda e: _ia(e.get('metrics'))).items():
            if compte['calls'] >= APPELS_IA_MIN and compte['errors'] >= TAUX_ERREURS_IA * compte['calls']:
                trouves[f'ia:{service}:{fournisseur}'] = Probleme(
                    'normal', f"Fournisseur d'IA {fournisseur} : beaucoup d'erreurs",
                    f"{compte['errors']} erreurs sur {compte['calls']} appels en 10 minutes ({service}).")
        queued = (metriques.get('jobs') or {}).get('queued') or {}
        file = sum(int(queued.get(k) or 0) for k in TYPES_FILE)
        gpu = metriques.get('gpu') or {}
        utilisee, totale = gpu.get('memory_used_bytes'), gpu.get('memory_total_bytes')
        memoire_pleine = bool(totale) and isinstance(utilisee, (int, float)) and utilisee / totale >= MEMOIRE_GPU_PLEINE
        if file >= FILE_PLEINE or memoire_pleine:
            trouves[f'gpu:{service}'] = Probleme('normal', 'Carte graphique saturée',
                                                 f'{file} images ou voix en attente'
                                                 + (', mémoire pleine.' if memoire_pleine else '.'))
        stockage = metriques.get('storage') or {}
        if _disque_plein(stockage.get('free_bytes'), stockage.get('total_bytes')):
            trouves[f'disque:{service}'] = Probleme('normal', f'Disque presque plein : {service}',
                                                    f"Moins de {DISQUE_LIBRE_MIN:.0%} d'espace libre.")
    for nom, services in sorted(dependances.items()):
        panne(f'dependance:{nom}', f'{nom} en panne : {", ".join(sorted(services))}', services)
    if sauvegarde and not sauvegarde['ok']:
        trouves['sauvegarde'] = Probleme('normal', 'Sauvegarde échouée', f"Dernière sauvegarde : {sauvegarde['at']}.")
    if disque and _disque_plein(*disque):
        trouves['disque:rpg-sante'] = Probleme('normal', 'Disque presque plein : rpg-sante',
                                               f"Moins de {DISQUE_LIBRE_MIN:.0%} d'espace libre pour l'historique de santé.")
    return trouves


def envoyeur_pushover(jeton_application, cle_utilisateur, delai=10):
    """Fonction d'envoi vers l'API Pushover, ou None si la clé n'est pas configurée (alertes notées, rien d'envoyé)."""
    if not jeton_application or not cle_utilisateur:
        return None
    ouvreur = urllib.request.build_opener()

    def envoyer(titre, message, priorite):
        donnees = urllib.parse.urlencode({'token': jeton_application, 'user': cle_utilisateur, 'title': titre[:250],
                                          'message': message[:1024], 'priority': priorite}).encode()
        try:
            with ouvreur.open(urllib.request.Request(PUSHOVER_URL, data=donnees), timeout=delai) as reponse:
                return reponse.status == 200 and json.loads(reponse.read(65536)).get('status') == 1
        except (OSError, ValueError, http.client.HTTPException):
            return False
    return envoyer


class Alertes:
    """Ouvre une alerte par problème présent depuis 2 minutes, la clôt quand il a disparu depuis 1 minute ; l'état est
    gardé en base (table `alerts`) : un redémarrage du collecteur ne renvoie rien. Un envoi raté est retenté à la passe
    suivante."""

    def __init__(self, stockage, envoyer, disque=None):
        self.stockage, self.envoyer = stockage, envoyer
        self.disque = disque or stockage.disque
        self._vus, self._absents = {}, {}

    def verifier(self, par_service, maintenant):
        self.evaluer(problemes(par_service, maintenant, self.stockage.derniere_sauvegarde(), self.disque()), maintenant)

    def evaluer(self, trouves, maintenant):
        self._vus = {cle: debut for cle, debut in self._vus.items() if cle in trouves}
        ouvertes = {alerte['key']: alerte for alerte in self.stockage.alertes(ouvertes=True)}
        for cle, probleme in trouves.items():
            debut = self._vus.setdefault(cle, maintenant)
            self._absents.pop(cle, None)
            ouverte = ouvertes.get(cle)
            if ouverte and ouverte['level'] == 'normal' and probleme.niveau == 'urgent':
                self.stockage.aggraver_alerte(ouverte['id'], probleme.titre, probleme.detail)
                journal('alert_escalated', 'Health alert escalated to urgent', alert=cle)
            if cle not in ouvertes and (maintenant - debut).total_seconds() >= SEUIL_S:
                self.stockage.ouvrir_alerte(cle, probleme.niveau, probleme.titre, probleme.detail, iso(maintenant))
                journal('alert_opened', 'Health alert opened', alert=cle, alert_level=probleme.niveau)
        for cle, alerte in ouvertes.items():
            if cle in trouves:
                continue
            absent = self._absents.setdefault(cle, maintenant)
            if (maintenant - absent).total_seconds() >= RETOUR_APRES_S:
                self.stockage.clore_alerte(alerte['id'], iso(maintenant))
                del self._absents[cle]
                journal('alert_resolved', 'Health alert resolved', alert=cle)
        self.notifier(maintenant)

    def notifier(self, maintenant):
        if self.envoyer is None:
            return
        for alerte in self.stockage.alertes_a_notifier():
            if alerte['resolved_at'] is None:
                titre = ('URGENT — ' if alerte['level'] == 'urgent' else '') + alerte['title']
                if self.envoyer(titre, alerte['detail'] or alerte['title'], PRIORITES[alerte['level']]):
                    self.stockage.noter_envoi(alerte['id'], 'sent_at', iso(maintenant))
                    continue
            else:
                duree = (horodatage(alerte['resolved_at']) - horodatage(alerte['opened_at'])).total_seconds()
                message = f"{alerte['title']} : résolu après {max(1, math.ceil(duree / 60))} min."
                if self.envoyer('Retour à la normale', message, 0):
                    self.stockage.noter_envoi(alerte['id'], 'resolved_sent_at', iso(maintenant))
                    continue
            journal('alert_send_failed', 'Pushover notification failed, retried next pass', alert=alerte['key'])
            return  # Pushover injoignable : une seule tentative par passe, la mesure suivante n'attend pas

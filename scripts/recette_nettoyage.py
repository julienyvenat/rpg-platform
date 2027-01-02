"""Rangement de fin d'exécution des scripts de recette (YVE-571, YVE-548 point 8).

Chaque exécution qui crée une partie la termine, et archive les personnages que ses sièges ont créés (un prêt-à-jouer
crée une fiche par place prise), y compris quand elle échoue. Seuls les objets enregistrés ici, donc créés par
l'exécution, sont touchés : jamais une partie ou une fiche d'une autre exécution ou faite à la main. Par l'API
publique seulement (séance close par le hub, fiche archivée par rpg-characters, réversible) : aucune suppression.
Un refus est signalé sur la sortie d'erreur, sans changer le verdict de la recette.
"""
import sys
from uuid import uuid4

CAUGHT = (RuntimeError, KeyError, TypeError, ValueError, OSError, AttributeError)


class Nettoyage:
    def __init__(self, err=None):
        self.err = err
        self.sessions, self.characters = [], []  # (compte, séance) et (compte, référence de fiche), dans l'ordre de création

    def partie(self, member, session):
        """Une partie créée par `member` (son MJ ou son hôte) ; `session` avec ou sans préfixe `session/`."""
        if session:
            self.sessions.append((member, str(session).removeprefix('session/')))

    def personnage(self, member, ref):
        """Fiche créée par le siège pris par `member`, qui en est le propriétaire."""
        if ref:
            self.characters.append((member, str(ref)))

    def warn(self, text):
        print(text, file=self.err or sys.stderr)

    def terminer(self):
        """Parties d'abord (une fiche engagée dans une séance en cours ne s'archive pas), puis personnages."""
        while self.sessions:
            member, session = self.sessions.pop(0)
            try:
                self.close(member, session)
            except CAUGHT as error:
                self.warn(f'partie {session} non close en fin de recette : {error}')
        while self.characters:
            member, ref = self.characters.pop(0)
            try:
                self.archive(member, ref)
            except CAUGHT as error:
                self.warn(f'personnage {ref} non archivé en fin de recette : {error}')

    @staticmethod
    def close(member, session):
        path = f'/api/v1/sessions/{session}'
        member.forget()  # le jeton porte la campagne de la partie
        status, value = member.api('GET', 'hub', f'{path}/context')
        if status != 200:
            raise RuntimeError(f'contexte de la séance : HTTP {status}')
        current = value['session']
        if current['state'] == 'closed':
            return
        if current['state'] != 'running':  # le hub ne ferme qu'une séance démarrée : planned → open → running → closed
            raise RuntimeError(f"séance {current['state']}, jamais démarrée : rien à clore par l'API publique")
        status, _ = member.api('PATCH', 'hub', path, {'expected_version': current['version'], 'state': 'closed'})
        if status != 200:
            raise RuntimeError(f'clôture de la séance : HTTP {status}')

    @staticmethod
    def archive(member, ref):
        path = '/api/v1/characters/' + ref.rsplit('/', 1)[1]
        status, sheet = member.api('GET', 'characters', path)
        if status == 404:  # déjà archivée ou absente
            return
        if status != 200:
            raise RuntimeError(f'lecture de la fiche : HTTP {status}')
        status, _ = member.api('DELETE', 'characters', path, {'expected_version': sheet['version'],
                                                              'operation_id': str(uuid4())})
        if status not in (200, 204):
            raise RuntimeError(f"archivage : HTTP {status}")

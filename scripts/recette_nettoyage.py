"""Rangement de fin d'exécution des scripts de recette (YVE-571, YVE-548 point 8).

Chaque exécution qui crée une partie la termine, et archive les personnages que ses sièges ont créés (un prêt-à-jouer
crée une fiche par place prise), y compris quand elle échoue. Seuls les objets enregistrés ici, donc créés par
l'exécution, sont touchés : jamais une partie ou une fiche d'une autre exécution ou faite à la main. Par l'API
publique seulement (séance close par le hub, fiche archivée par rpg-characters, réversible) : aucune suppression.
Le hub garde la fiche affectée au joueur de la campagne et rpg-characters refuse alors de l'archiver
(`character_assigned`) ; hors de la campagne, la fiche n'est plus accessible à son propriétaire. Le joueur quitte donc la
campagne de la partie (le hub libère l'affectation), son MJ l'y réinvite, il accepte sans prendre de siège, puis archive,
le tout par les routes publiques du hub ; une fiche devenue inaccessible (joueur retiré de la campagne pendant la recette)
suit le même retour. Un refus est signalé sur la sortie d'erreur, sans changer le verdict de la recette.
"""
import sys
from uuid import uuid4

CAUGHT = (RuntimeError, KeyError, TypeError, ValueError, OSError, AttributeError)


def cause(value):
    """Code d'erreur de l'enveloppe commune, pour dire pourquoi un rangement est refusé."""
    error = value.get('error') if isinstance(value, dict) else None
    details = [x.get('code') for x in (error or {}).get('details') or [] if isinstance(x, dict) and x.get('code')]
    return f" ({', '.join(details) or error.get('code')})" if isinstance(error, dict) and (details or error.get('code')) else ''


class Nettoyage:
    def __init__(self, err=None):
        self.err = err
        self.sessions, self.characters = [], []  # (compte, séance) et (compte, fiche, campagne), dans l'ordre de création
        self.archived = set()  # fiches archivées par cette exécution
        self.masters = {}  # campagne -> compte du MJ qui l'a créée

    def partie(self, member, session, campaign=None):
        """Une partie créée par `member` (son MJ ou son hôte) ; `session` et `campaign` avec ou sans préfixe."""
        if session:
            self.sessions.append((member, str(session).removeprefix('session/')))
        if campaign:
            self.masters[str(campaign).removeprefix('campaign/')] = member

    def personnage(self, member, ref, campaign=None):
        """Fiche créée par le siège pris par `member`, qui en est le propriétaire, dans la campagne `campaign`."""
        if ref:
            self.characters.append((member, str(ref), str(campaign).removeprefix('campaign/') if campaign else None))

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
            member, ref, campaign = self.characters.pop(0)
            try:
                self.archive(member, ref, self.masters.get(campaign), campaign)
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
        status, value = member.api('PATCH', 'hub', path, {'expected_version': current['version'], 'state': 'closed'})
        if status != 200:
            raise RuntimeError(f'clôture de la séance : HTTP {status}{cause(value)}')

    def archive(self, member, ref, master=None, campaign=None):
        path = '/api/v1/characters/' + ref.rsplit('/', 1)[1]
        status, sheet = member.api('GET', 'characters', path)
        if status == 404 and ref in self.archived:  # archivée plus tôt par cette exécution
            return
        if status == 404 and master and campaign:  # propriétaire hors de la campagne : la fiche lui est fermée
            self.rejoin(member, master, campaign)
            status, sheet = member.api('GET', 'characters', path)
        if status != 200:
            raise RuntimeError(f'lecture de la fiche : HTTP {status}')
        status, value = self.delete(member, path, sheet['version'])
        if status == 409 and master and campaign and 'character_assigned' in cause(value):
            self.leave(member, campaign)
            self.rejoin(member, master, campaign, left=True)
            status, value = self.delete(member, path, sheet['version'])
        if status not in (200, 204):
            raise RuntimeError(f'archivage : HTTP {status}{cause(value)}')
        self.archived.add(ref)

    @staticmethod
    def delete(member, path, version):
        return member.api('DELETE', 'characters', path, {'expected_version': version, 'operation_id': str(uuid4())})

    @staticmethod
    def leave(member, campaign):
        """Le joueur quitte la campagne : le hub libère l'affectation de sa fiche."""
        member.forget()  # les jetons portent la campagne et ses membres
        status, value = member.api('DELETE', 'hub', f"/api/v1/campaigns/{campaign}/members/"
                                                    f"{str(member.sub).removeprefix('user/')}")
        if status != 200:
            raise RuntimeError(f'départ de la campagne : HTTP {status}{cause(value)}')

    @staticmethod
    def rejoin(member, master, campaign, left=False):
        """Son MJ réinvite le joueur, il accepte : membre sans fiche. `left` : il vient de quitter la campagne, un refus
        dit l'état laissé."""
        who = str(member.sub).removeprefix('user/')
        left_behind = f'joueur {who} retiré de la campagne {campaign}, non réinvité : ' if left else ''
        master.forget()
        status, invitation = master.api('POST', 'hub', f'/api/v1/campaigns/{campaign}/invitations')
        if status != 201:
            raise RuntimeError(f'{left_behind}réinvitation du joueur : HTTP {status}{cause(invitation)}')
        status, value = member.api('POST', 'hub', '/api/v1/campaign-invitations/accept', {'token': invitation['token']})
        if status != 200:
            raise RuntimeError(f'{left_behind}retour dans la campagne : HTTP {status}{cause(value)}')
        member.forget()

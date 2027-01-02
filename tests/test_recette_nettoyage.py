"""Rangement de fin d'exécution des recettes (YVE-571) : parties terminées, fiches archivées, rien d'autre touché.

Faux hub et faux rpg-characters qui répondent comme les vrais : une fiche affectée au joueur de la campagne n'est pas
archivable (409 `character_assigned`), et hors de la campagne son propriétaire n'y accède plus (404).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import recette_nettoyage as rn  # noqa: E402


class World:
    def __init__(self):
        self.calls, self.assigned, self.member, self.archived = [], {'c1': 'sheet-a'}, {'alice'}, []
        self.state = {'s1': 'running'}

    def route(self, who, method, service, path, body):
        self.calls.append((who, method, path))
        if path == '/api/v1/sessions/s1/context':
            return 200, {'session': {'state': self.state['s1'], 'version': 3}}
        if (method, path) == ('PATCH', '/api/v1/sessions/s1'):
            assert body == {'expected_version': 3, 'state': 'closed'}
            self.state['s1'] = 'closed'
            return 200, {}
        if service == 'characters':
            if 'alice' not in self.member:  # hors de la campagne : la fiche n'est plus accessible
                return 404, {'error': {'code': 'not_found'}}
            if method == 'GET':
                return 200, {'version': 7}
            if self.assigned.get('c1') == 'sheet-a':
                return 409, {'error': {'code': 'conflict', 'details': [{'code': 'character_assigned'}]}}
            self.archived.append(path.rsplit('/', 1)[1])
            return 200, {'archived': True}
        if (method, path) == ('DELETE', '/api/v1/campaigns/c1/members/alice'):
            self.member.discard('alice')
            self.assigned.pop('c1')  # le hub remet `character_ref` à zéro en retirant le membre
            return 200, {'status': 'ok'}
        if (method, path) == ('POST', '/api/v1/campaigns/c1/invitations'):
            assert who == 'mj'  # seul le MJ de la campagne invite
            return 201, {'token': 'T'}
        if (method, path, body) == ('POST', '/api/v1/campaign-invitations/accept', {'token': 'T'}):
            self.member.add('alice')
            return 200, {'campaign_ref': 'campaign/c1'}
        raise AssertionError((who, method, path))


class Member:
    def __init__(self, world, name):
        self.world, self.name, self.sub = world, name, 'user/' + name

    def forget(self):
        pass

    def api(self, method, service, path, body=None, headers=None):
        return self.world.route(self.name, method, service, path, body)


def test_la_partie_est_close_puis_la_fiche_affectee_est_archivee_apres_le_depart_et_le_retour_du_joueur():
    world = World()
    nettoyage = rn.Nettoyage()
    nettoyage.partie(Member(world, 'mj'), 'session/s1', 'campaign/c1')
    nettoyage.personnage(Member(world, 'alice'), 'characters:character/sheet-a', 'campaign/c1')
    nettoyage.terminer()
    assert world.state['s1'] == 'closed' and world.archived == ['sheet-a'] and world.member == {'alice'}
    verbs = [(m, p) for _, m, p in world.calls if m in ('PATCH', 'DELETE', 'POST')]
    assert verbs[0] == ('PATCH', '/api/v1/sessions/s1')  # fiche engagée tant que la séance tourne
    assert verbs[1][0] == 'DELETE' and verbs[-1] == ('DELETE', '/api/v1/characters/sheet-a')


def test_une_fiche_non_enregistree_n_est_jamais_touchee(capsys):
    world = World()
    rn.Nettoyage().terminer()  # rien d'enregistré : aucun appel, y compris pour une fiche ou une partie à la main
    assert world.calls == [] and capsys.readouterr().err == ''


def test_une_partie_jamais_demarree_est_signalee_sans_exception(capsys):
    world = World()
    world.state['s1'] = 'open'
    nettoyage = rn.Nettoyage()
    nettoyage.partie(Member(world, 'mj'), 's1')
    nettoyage.terminer()
    assert 'jamais démarrée' in capsys.readouterr().err and not any(m == 'PATCH' for _, m, _ in world.calls)


def test_un_refus_du_hub_a_la_reinvitation_est_signale_avec_sa_cause(capsys):
    world = World()
    route = world.route
    world.route = lambda who, method, service, path, body: (
        (403, {'error': {'code': 'forbidden', 'details': [{'code': 'not_gm'}]}}) if path.endswith('/invitations')
        else route(who, method, service, path, body))
    nettoyage = rn.Nettoyage()
    nettoyage.partie(Member(world, 'mj'), 's1', 'c1')
    nettoyage.personnage(Member(world, 'alice'), 'characters:character/sheet-a', 'c1')
    nettoyage.terminer()
    assert 'réinvitation du joueur : HTTP 403 (not_gm)' in capsys.readouterr().err and world.archived == []


def test_une_fiche_dont_le_proprietaire_a_ete_retire_de_la_campagne_est_archivee_apres_sa_reinvitation():
    """Deuxième partie de `check_one_active_game` : le joueur est retiré de la campagne avant la fin de la recette."""
    world = World()
    world.member.discard('alice')
    world.assigned.pop('c1')
    nettoyage = rn.Nettoyage()
    nettoyage.partie(Member(world, 'mj'), 's1', 'c1')
    nettoyage.personnage(Member(world, 'alice'), 'characters:character/sheet-a', 'c1')
    nettoyage.terminer()
    assert world.archived == ['sheet-a'] and world.member == {'alice'}


def test_un_404_sans_campagne_connue_est_signale(capsys):
    world = World()
    world.member.discard('alice')
    nettoyage = rn.Nettoyage()
    nettoyage.personnage(Member(world, 'alice'), 'characters:character/sheet-a')
    nettoyage.terminer()
    assert 'lecture de la fiche : HTTP 404' in capsys.readouterr().err and world.archived == []


def test_une_fiche_archivee_par_l_execution_n_est_pas_signalee_a_la_seconde_lecture(capsys):
    world = World()
    world.assigned.pop('c1')
    nettoyage = rn.Nettoyage()
    alice = Member(world, 'alice')
    nettoyage.partie(Member(world, 'mj'), 's1', 'c1')
    nettoyage.personnage(alice, 'characters:character/sheet-a', 'c1')
    nettoyage.personnage(alice, 'characters:character/sheet-a', 'c1')  # enregistrée deux fois
    world.member.discard('alice')  # après la première archive, la seconde lecture répond 404
    route = world.route
    world.route = lambda who, method, service, path, body: (
        (404, {'error': {'code': 'not_found'}}) if service == 'characters' and world.archived else route(who, method, service, path, body))
    world.member.add('alice')
    nettoyage.terminer()
    assert world.archived == ['sheet-a'] and capsys.readouterr().err == ''


def test_un_depart_sans_retour_dit_l_etat_laisse(capsys):
    world = World()
    route = world.route
    world.route = lambda who, method, service, path, body: (
        (403, {'error': {'code': 'forbidden'}}) if path.endswith('/invitations') else route(who, method, service, path, body))
    nettoyage = rn.Nettoyage()
    nettoyage.partie(Member(world, 'mj'), 's1', 'c1')
    nettoyage.personnage(Member(world, 'alice'), 'characters:character/sheet-a', 'c1')
    nettoyage.terminer()
    assert 'joueur alice retiré de la campagne c1, non réinvité : réinvitation du joueur : HTTP 403' in capsys.readouterr().err

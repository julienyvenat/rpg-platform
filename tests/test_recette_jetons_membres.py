"""Jetons d'appartenance du harnais de recette (YVE-519) : réémis seulement si nécessaire, pour ménager le quota du hub."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('recette_jetons', ROOT / 'recette/support/jetons.py')
jetons = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jetons)


class Banc:
    """Hub simulé : compte les émissions, garde les campagnes accordées à chaque client."""

    def __init__(self):
        self.now = 1000.0
        self.calls = []
        self.campaigns = {'characters': {}, 'codex': {}, 'media': {}}
        self.cache = jetons.JetonsMembres(lambda service: dict(self.campaigns[service]), clock=lambda: self.now)

    def emit(self, service, audience, ttl=300):
        def run():
            self.calls.append((service, audience))
            return {'access_token': f'{service}-{audience}-{len(self.calls)}', 'expires_in': ttl}
        return self.cache.get((service, audience), service, run)


def test_deux_appels_sans_changement_une_seule_emission():
    banc = Banc()
    first = banc.emit('characters', 'rpg-hub')
    second = banc.emit('characters', 'rpg-hub')
    assert banc.calls == [('characters', 'rpg-hub')]
    assert first == (first[0], True) and second == (first[0], False)


def test_campagne_ajoutee_reemet_pour_ce_membre_seulement():
    banc = Banc()
    for service in ('characters', 'codex'):
        banc.emit(service, 'rpg-hub')
    banc.emit('characters', 'rpg-codex')
    banc.calls.clear()
    banc.campaigns['characters']['campaign/a'] = 'gm'
    for service in ('characters', 'codex'):
        banc.emit(service, 'rpg-hub')
    banc.emit('characters', 'rpg-codex')
    assert banc.calls == [('characters', 'rpg-hub'), ('characters', 'rpg-codex')]


def test_jeton_proche_de_l_expiration_est_reemis():
    banc = Banc()
    banc.emit('media', 'rpg-hub', ttl=300)
    banc.now += 239
    banc.emit('media', 'rpg-hub', ttl=300)
    assert len(banc.calls) == 1
    banc.now += 2  # il reste 59 s
    banc.emit('media', 'rpg-hub', ttl=300)
    assert len(banc.calls) == 2

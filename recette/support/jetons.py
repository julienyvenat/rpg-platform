"""Jetons d'appartenance du hub de recette, réémis seulement si nécessaire (YVE-519).

Chaque émission compte dans le quota de service du hub (128 / 15 min par service). Un jeton est donc gardé tant qu'il
n'expire pas dans moins de `MARGE` secondes et que les campagnes accordées à son client n'ont pas changé : les recettes
qui créent ou partagent une campagne réclament un nouveau jeton, qui porte alors la campagne.
"""
import time

MARGE = 60


class JetonsMembres:
    def __init__(self, campaigns, clock=time.time):
        """`campaigns(service)` : campagnes actuellement accordées au client de service (lues sans rien émettre)."""
        self.campaigns, self.clock, self.gardes = campaigns, clock, {}

    def get(self, key, service, emit):
        """(jeton, neuf) : `emit()` renvoie la réponse du hub (`access_token`, `expires_in`) ; appelée seulement si besoin."""
        campaigns = self.campaigns(service)
        gardé = self.gardes.get(key)
        if gardé and gardé[1] - self.clock() >= MARGE and gardé[2] == campaigns:
            return gardé[0], False
        answer = emit()
        self.gardes[key] = (answer["access_token"], self.clock() + answer["expires_in"], campaigns)
        return answer["access_token"], True

"""VRAI collecteur rpg-sante de la recette (rpg-platform `sante/`, bibliothèque standard seulement). Arguments : port,
adresse du faux Pushover.

Mêmes réglages qu'en production (variables `SANTE_*`, `RPG_SANTE_TOKEN`, `PUSHOVER_*`, sante/README.md) ; deux écarts
pour la recette : l'API n'écoute que sur 127.0.0.1, et les alertes partent vers le faux Pushover local au lieu de
api.pushover.net (même requête, même réponse attendue).
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sante"))

from rpg_sante import alertes as module_alertes  # noqa: E402
from rpg_sante.__main__ import stockage  # noqa: E402
from rpg_sante.alertes import Alertes, envoyeur_pushover  # noqa: E402
from rpg_sante.api import creer_serveur  # noqa: E402
from rpg_sante.collecte import Collecteur, lire_cibles  # noqa: E402

port, module_alertes.PUSHOVER_URL = int(sys.argv[1]), sys.argv[2]
env = os.environ
base = stockage()
collecteur = Collecteur(base, lire_cibles(env["SANTE_TARGETS"]), env["RPG_SANTE_TOKEN"],
                        int(env["SANTE_MEASURE_INTERVAL_S"]), int(env["SANTE_LOG_INTERVAL_S"]),
                        alertes=Alertes(base, envoyeur_pushover(env["PUSHOVER_APP_TOKEN"], env["PUSHOVER_USER_KEY"])))
serveur = creer_serveur(collecteur, env["SANTE_API_TOKEN"], hote="127.0.0.1", port=port)
collecteur.demarrer()
serveur.serve_forever()

"""python -m rpg_sante serve            collecteur (réglages par variables d'environnement, voir README)
   python -m rpg_sante backup ok|failed [octets]   enregistre le résultat d'une sauvegarde (appelé par scripts/backup.sh)
   python -m rpg_sante alerte-test       envoie une notification Pushover de test (clé de production vérifiée)
   python -m rpg_sante relais            relais interne vers Traefik (RELAIS_CIBLE, RELAIS_NOMS ; rpg_sante/relais.py)"""
import os
import sys
from pathlib import Path

from rpg_sante.alertes import Alertes, envoyeur_pushover
from rpg_sante.api import creer_serveur, version_deployee
from rpg_sante.ci import EtatCI
from rpg_sante.collecte import Collecteur, lire_cibles, maintenant_utc
from rpg_sante.etat import iso
from rpg_sante import relais
from rpg_sante.stockage import Stockage


def stockage():
    dossier = Path(os.environ.get('SANTE_DATA_DIR', '/var/lib/rpg-sante'))
    return Stockage(str(dossier / 'sante.sqlite'))


def main(argv):
    commande = argv[0] if argv else 'serve'
    if commande == 'backup':
        if len(argv) not in (2, 3) or argv[1] not in ('ok', 'failed') or (len(argv) == 3 and not argv[2].isdigit()):
            sys.exit('usage : python -m rpg_sante backup ok|failed [octets]')
        stockage().noter_sauvegarde(iso(maintenant_utc()), argv[1] == 'ok', int(argv[2]) if len(argv) == 3 else None)
        return
    if commande == 'alerte-test':
        envoyer = envoyeur_pushover(os.environ.get('PUSHOVER_APP_TOKEN', ''), os.environ.get('PUSHOVER_USER_KEY', ''))
        if envoyer is None:
            sys.exit('alerte-test : PUSHOVER_APP_TOKEN ou PUSHOVER_USER_KEY absent')
        if not envoyer('Test des alertes JDR 4.0', 'Les alertes de la page santé arrivent bien.', 0):
            sys.exit('alerte-test : Pushover injoignable ou clé refusée')
        print('alerte-test : notification envoyée')
        return
    if commande == 'relais':
        relais.lancer(relais.lire_cible(os.environ.get('RELAIS_CIBLE', 'traefik:443')),
                      relais.lire_noms(os.environ.get('RELAIS_NOMS', '')))
        return
    if commande != 'serve':
        sys.exit(__doc__)
    env = os.environ
    base = stockage()
    alertes = Alertes(base, envoyeur_pushover(env.get('PUSHOVER_APP_TOKEN', ''), env.get('PUSHOVER_USER_KEY', '')))
    collecteur = Collecteur(base, lire_cibles(env.get('SANTE_TARGETS', ''), env.get('SANTE_DOMAIN', '')),
                            env.get('RPG_SANTE_TOKEN', ''), int(env.get('SANTE_MEASURE_INTERVAL_S', '30')),
                            int(env.get('SANTE_LOG_INTERVAL_S', '10')), alertes=alertes,
                            intervalle_retention=int(env.get('SANTE_RETENTION_INTERVAL_S', '3600')),
                            ci=EtatCI() if env.get('SANTE_CI_INTERVAL_S', '1800') != '0' else None,
                            intervalle_ci=int(env.get('SANTE_CI_INTERVAL_S', '1800')))
    serveur = creer_serveur(collecteur, env.get('SANTE_API_TOKEN', ''), port=int(env.get('SANTE_PORT', '8000')),
                            version=version_deployee())
    collecteur.demarrer()
    try:
        serveur.serve_forever()
    finally:
        collecteur.arreter()


if __name__ == '__main__':
    main(sys.argv[1:])

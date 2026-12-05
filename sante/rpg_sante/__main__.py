"""python -m rpg_sante serve            collecteur (réglages par variables d'environnement, voir README)
   python -m rpg_sante backup ok|failed [octets]   enregistre le résultat d'une sauvegarde (appelé par scripts/backup.sh)"""
import os
import sys
from pathlib import Path

from rpg_sante.api import creer_serveur, version_deployee
from rpg_sante.collecte import Collecteur, lire_cibles, maintenant_utc
from rpg_sante.etat import iso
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
    if commande != 'serve':
        sys.exit(__doc__)
    env = os.environ
    collecteur = Collecteur(stockage(), lire_cibles(env.get('SANTE_TARGETS', ''), env.get('SANTE_DOMAIN', '')),
                            env.get('RPG_SANTE_TOKEN', ''), int(env.get('SANTE_MEASURE_INTERVAL_S', '30')),
                            int(env.get('SANTE_LOG_INTERVAL_S', '10')))
    serveur = creer_serveur(collecteur, env.get('SANTE_API_TOKEN', ''), port=int(env.get('SANTE_PORT', '8000')),
                            version=version_deployee())
    collecteur.demarrer()
    try:
        serveur.serve_forever()
    finally:
        collecteur.arreter()


if __name__ == '__main__':
    main(sys.argv[1:])

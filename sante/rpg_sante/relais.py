"""Relais interne vers Traefik (YVE-540) : les services s'appellent sans passer par Internet.

Le conteneur `rpg-relais` porte sur le réseau `proxy` les alias `<service>.<domaine>` : le DNS de Docker y résout les
adresses publiques des services vers lui, et il recopie chaque connexion TCP (HTTPS du port 443) vers le Traefik du NAS,
sans la déchiffrer. Les services gardent leurs adresses publiques et vérifient toujours le certificat servi par Traefik.
S'il s'arrête, ses alias disparaissent du DNS et les appels repassent par Internet (plus lents, mais rien ne casse).

Son /healthz (réseau `sante`) vérifie que chaque nom se résout vers une adresse privée : sinon le voyant passe à l'orange
avec le nom qui passe par Internet.
"""
import asyncio
import ipaddress
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DELAI_CONNEXION_S = 10
TAILLE_BLOC = 64 * 1024


def lire_cible(texte):
    """`traefik:443` -> ('traefik', 443)."""
    hote, _, port = (texte or '').strip().rpartition(':')
    if not hote or not port.isdigit():
        raise ValueError(f'RELAIS_CIBLE invalide : {texte!r} (attendu hôte:port)')
    return hote, int(port)


def lire_noms(texte):
    return [n.strip() for n in (texte or '').split(',') if n.strip()]


def resoudre(nom):
    return sorted({info[4][0] for info in socket.getaddrinfo(nom, 443, type=socket.SOCK_STREAM)})


def verifier_noms(noms, resoudre=resoudre):
    """Corps de /healthz : `degraded` dès qu'un nom n'est pas résolu vers une adresse privée (donc passe par Internet)."""
    dependances, par_internet = {}, []
    for nom in noms:
        try:
            adresses = resoudre(nom)
        except OSError as erreur:
            dependances[nom] = {'status': 'degraded', 'detail': f'non résolu ({erreur.__class__.__name__})'}
            par_internet.append(nom)
            continue
        publiques = [a for a in adresses if not ipaddress.ip_address(a.split('%')[0]).is_private]
        if publiques or not adresses:
            dependances[nom] = {'status': 'degraded', 'detail': 'passe par Internet (' + ', '.join(publiques) + ')'}
            par_internet.append(nom)
        else:
            dependances[nom] = {'status': 'ok'}
    return {'status': 'degraded' if par_internet else 'ok', 'dependencies': dependances,
            'metrics': {'par_internet': par_internet}}


async def _recopier(lecteur, ecrivain):
    try:
        while bloc := await lecteur.read(TAILLE_BLOC):
            ecrivain.write(bloc)
            await ecrivain.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        try:
            ecrivain.close()
        except (ConnectionError, OSError):
            pass


async def relayer(cible, lecteur, ecrivain):
    """Une connexion entrante : ouvre la même vers la cible et recopie les deux sens jusqu'à la fermeture."""
    try:
        amont_l, amont_e = await asyncio.wait_for(asyncio.open_connection(*cible), DELAI_CONNEXION_S)
    except (OSError, asyncio.TimeoutError):
        ecrivain.close()
        return
    await asyncio.gather(_recopier(lecteur, amont_e), _recopier(amont_l, ecrivain))


async def ouvrir_relais(cible, hote='0.0.0.0', port=443):
    """Serveur asyncio en écoute ; une erreur d'écoute (port pris ou refusé) arrête le processus : Docker le relance."""
    return await asyncio.start_server(lambda l, e: relayer(cible, l, e), hote, port)


def serveur_sante(noms, port=8000, hote='0.0.0.0', resoudre=resoudre):
    class Sante(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split('?')[0] != '/healthz':
                self.send_error(404)
                return
            corps = json.dumps(verifier_noms(noms, resoudre)).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(corps)))
            self.end_headers()
            self.wfile.write(corps)

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer((hote, port), Sante)


def lancer(cible, noms, port_relais=443, port_sante=8000):
    sante = serveur_sante(noms, port_sante)
    threading.Thread(target=sante.serve_forever, daemon=True).start()

    async def principal():
        serveur = await ouvrir_relais(cible, port=port_relais)
        async with serveur:
            await serveur.serve_forever()

    asyncio.run(principal())

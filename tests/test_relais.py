"""Relais interne entre services (YVE-540) : les appels entre services restent sur le NAS, même sans Internet."""
import asyncio
import datetime
import json
import re
import socket
import ssl
import sys
import threading
import urllib.request
from pathlib import Path

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'sante'))

from rpg_sante import relais  # noqa: E402
from rpg_sante.etat import niveau_service  # noqa: E402

SERVICES = ('rules', 'media', 'characters', 'codex', 'gm-agents', 'hub', 'table')
DOMAINE = 'jdr.invalid'  # RFC 6761 : jamais résolu par le DNS public, comme une adresse publique injoignable


def _certificats(tmp_path):
    """CA jetable et certificat de « Traefik » pour hub.jdr.invalid."""
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    cle_ca, cle = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    nom_ca = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'CA de test')])
    ca = (x509.CertificateBuilder().subject_name(nom_ca).issuer_name(nom_ca).public_key(cle_ca.public_key())
          .serial_number(1).not_valid_before(maintenant - datetime.timedelta(minutes=1))
          .not_valid_after(maintenant + datetime.timedelta(hours=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(cle_ca.public_key()), critical=False)
          .sign(cle_ca, hashes.SHA256()))
    hote = f'hub.{DOMAINE}'
    cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hote)]))
            .issuer_name(nom_ca).public_key(cle.public_key()).serial_number(2)
            .not_valid_before(maintenant - datetime.timedelta(minutes=1))
            .not_valid_after(maintenant + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(hote)]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(cle_ca.public_key()), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(cle_ca, hashes.SHA256()))
    pem = lambda c: c.public_bytes(serialization.Encoding.PEM)  # noqa: E731
    (tmp_path / 'ca.pem').write_bytes(pem(ca))
    (tmp_path / 'traefik.pem').write_bytes(pem(cert) + cle.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return tmp_path / 'ca.pem', tmp_path / 'traefik.pem'


@pytest.fixture
def boucle():
    loop = asyncio.new_event_loop()
    fil = threading.Thread(target=loop.run_forever, daemon=True)
    fil.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    fil.join(5)


def _faux_traefik(boucle, certificat):
    """Serveur TLS qui sert le certificat public, comme Traefik : répond 200 et le nom demandé (SNI)."""
    contexte = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    contexte.load_cert_chain(certificat)
    noms = []
    contexte.sni_callback = lambda objet, nom, ctx: noms.append(nom)

    async def repondre(lecteur, ecrivain):
        await lecteur.readuntil(b'\r\n\r\n')
        corps = json.dumps({'servi_par': 'traefik', 'sni': noms[-1]}).encode()
        ecrivain.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: '
                       + str(len(corps)).encode() + b'\r\n\r\n' + corps)
        await ecrivain.drain()
        ecrivain.close()

    serveur = asyncio.run_coroutine_threadsafe(asyncio.start_server(repondre, '127.0.0.1', 0, ssl=contexte),
                                               boucle).result(5)
    return serveur.sockets[0].getsockname()[1]


def test_les_appels_passent_par_le_relais_sans_internet_et_verifient_le_certificat(tmp_path, boucle, monkeypatch):
    ca, certificat = _certificats(tmp_path)
    port_traefik = _faux_traefik(boucle, certificat)
    serveur = asyncio.run_coroutine_threadsafe(
        relais.ouvrir_relais(('127.0.0.1', port_traefik), hote='127.0.0.1', port=0), boucle).result(5)
    port_relais = serveur.sockets[0].getsockname()[1]

    # Adresse publique injoignable : hors du réseau Docker, le nom ne se résout pas.
    with pytest.raises(OSError):
        socket.getaddrinfo(f'hub.{DOMAINE}', 443)
    # Sur le réseau `proxy`, le DNS de Docker résout l'alias du relais vers lui ; rien d'autre n'est joignable.
    vrai = socket.getaddrinfo

    def dns_docker(hote, *args, **kwargs):
        if hote == f'hub.{DOMAINE}':
            return vrai('127.0.0.1', *args, **kwargs)
        raise socket.gaierror(socket.EAI_NONAME, 'injoignable')
    monkeypatch.setattr(socket, 'getaddrinfo', dns_docker)

    def ouvrir(url, contexte):  # sans mandataire ambiant, comme les clients des services
        return urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                           urllib.request.HTTPSHandler(context=contexte)).open(url, timeout=5)

    contexte = ssl.create_default_context(cafile=str(ca))  # vérification du certificat et du nom, comme les services
    with ouvrir(f'https://hub.{DOMAINE}:{port_relais}/.well-known/jwks.json', contexte) as reponse:
        assert reponse.status == 200
        assert json.load(reponse) == {'servi_par': 'traefik', 'sni': f'hub.{DOMAINE}'}

    # Le relais ne déchiffre rien : un client qui n'a pas confiance dans la CA de Traefik est refusé.
    with pytest.raises(urllib.error.URLError, match='CERTIFICATE_VERIFY_FAILED'):
        ouvrir(f'https://hub.{DOMAINE}:{port_relais}/', ssl.create_default_context())
    boucle.call_soon_threadsafe(serveur.close)


def test_traefik_injoignable_ferme_la_connexion_sans_arreter_le_relais(boucle):
    libre = socket.socket()
    libre.bind(('127.0.0.1', 0))
    port_mort = libre.getsockname()[1]
    libre.close()
    serveur = asyncio.run_coroutine_threadsafe(
        relais.ouvrir_relais(('127.0.0.1', port_mort), hote='127.0.0.1', port=0), boucle).result(5)
    port = serveur.sockets[0].getsockname()[1]
    for _ in range(2):
        with socket.create_connection(('127.0.0.1', port), timeout=5) as client:
            assert client.recv(10) == b''
    boucle.call_soon_threadsafe(serveur.close)


@pytest.mark.parametrize('adresses,statut', [
    (['172.20.0.5'], 'ok'),
    (['172.20.0.5', '172.20.0.2'], 'ok'),   # relais et contournement du 31/12 sur Traefik : tous deux internes
    (['93.184.215.14'], 'degraded'),          # adresse publique du NAS : l'appel sort sur Internet
    (['172.20.0.5', '93.184.215.14'], 'degraded'),
])
def test_healthz_signale_un_nom_qui_passe_par_internet(adresses, statut):
    corps = relais.verifier_noms(['hub.jdr.yvenat.eu', 'rules.jdr.yvenat.eu'],
                                 lambda nom: adresses if nom.startswith('hub.') else ['172.20.0.5'])
    assert corps['status'] == statut
    assert corps['dependencies']['rules.jdr.yvenat.eu'] == {'status': 'ok'}
    assert corps['metrics']['par_internet'] == ([] if statut == 'ok' else ['hub.jdr.yvenat.eu'])


def test_healthz_signale_un_nom_non_resolu():
    def echec(nom):
        raise socket.gaierror('non résolu')
    corps = relais.verifier_noms(['hub.jdr.yvenat.eu'], echec)
    assert corps['status'] == 'degraded' and corps['metrics']['par_internet'] == ['hub.jdr.yvenat.eu']


def test_serveur_de_sante_du_relais():
    serveur = relais.serveur_sante(['hub.jdr.yvenat.eu'], port=0, hote='127.0.0.1',
                                   resoudre=lambda nom: ['93.184.215.14'])
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        port = serveur.server_address[1]
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz', timeout=5) as reponse:
            corps = json.load(reponse)
        assert corps['status'] == 'degraded'
        assert 'passe par Internet (93.184.215.14)' in corps['dependencies']['hub.jdr.yvenat.eu']['detail']
    finally:
        serveur.shutdown()


def test_la_page_sante_passe_a_l_orange_avec_le_nom_en_cause():
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    mesure = {'ts': maintenant.isoformat(), 'ok': True, 'status': 'degraded', 'latency_ms': 5,
              **relais.verifier_noms(['hub.jdr.yvenat.eu'], lambda nom: ['93.184.215.14'])}
    assert niveau_service([mesure], maintenant) == ('orange', 'passe par Internet : hub.jdr.yvenat.eu')
    sain = {**mesure, 'status': 'ok', **relais.verifier_noms(['hub.jdr.yvenat.eu'], lambda nom: ['172.20.0.5'])}
    assert niveau_service([sain], maintenant) == ('green', 'normal')


def test_lire_cible():
    assert relais.lire_cible('traefik:443') == ('traefik', 443)
    for mauvais in ('', 'traefik', ':443', 'traefik:https'):
        with pytest.raises(ValueError):
            relais.lire_cible(mauvais)


# ---------------------------------------------------------------- compose
class _Chargeur(yaml.SafeLoader):
    pass


# Étiquettes de fusion de compose (`!override`, `!reset`) : la valeur suffit ici.
_Chargeur.add_multi_constructor('!', lambda chargeur, etiquette, noeud: chargeur.construct_mapping(noeud)
                                if isinstance(noeud, yaml.MappingNode) else chargeur.construct_object(noeud))


def _compose(nom):
    return yaml.load((ROOT / nom).read_text(), Loader=_Chargeur)


def test_le_relais_porte_sur_le_reseau_proxy_chaque_nom_appele_entre_services():
    compose = _compose('compose.yaml')
    relai = compose['services']['rpg-relais']
    alias = relai['networks']['proxy']['aliases']
    attendus = {f'{s}.${{PLATFORM_DOMAIN}}' for s in SERVICES}
    assert set(alias) == attendus
    assert set(relai['environment']['RELAIS_NOMS'].split(',')) == attendus
    assert relai['command'] == ['python', '-m', 'rpg_sante', 'relais']
    assert relai['image'] == compose['services']['rpg-sante']['image']
    # Chaque nom public appelé par un service (origines, MCP, JWKS) est couvert par un alias du relais.
    appeles = set(re.findall(r'https://([a-z-]+\.\$\{PLATFORM_DOMAIN\})', (ROOT / 'compose.yaml').read_text()))
    assert appeles and appeles <= attendus
    # Un seul porteur des alias : un second rendrait le chemin imprévisible.
    for nom, service in compose['services'].items():
        if nom != 'rpg-relais':
            reseaux = service.get('networks') or []
            assert isinstance(reseaux, list) or not any((r or {}).get('aliases') for r in reseaux.values()), nom
    assert 'rpg-relais=http://rpg-relais:8000' in compose['services']['rpg-sante']['environment']['SANTE_TARGETS']


def test_en_local_le_relais_remplace_les_alias_du_traefik_de_test():
    local = _compose('compose.local.yaml')
    assert local['services']['traefik-test']['networks'] == ['proxy']
    assert local['services']['rpg-relais']['environment']['RELAIS_CIBLE'] == 'traefik-test:443'
    for s in SERVICES:
        assert local['services'][f'rpg-{s}']['depends_on'] == {'rpg-relais': {'condition': 'service_healthy'}}


def test_healthz_signale_une_cible_injoignable():
    """RELAIS_CIBLE faux ou Traefik arrêté : les noms sont bien internes mais tous les appels échouent -> rouge."""
    def refus(cible):
        raise ConnectionRefusedError('refusé')
    corps = relais.verifier_noms(['hub.jdr.yvenat.eu'], lambda nom: ['172.20.0.5'], cible=('traefik', 443),
                                 joindre=refus)
    assert corps['dependencies']['traefik:443']['status'] == 'down'
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    mesure = {'ts': maintenant.isoformat(), 'ok': True, 'latency_ms': 5, **corps}
    assert niveau_service([mesure], maintenant) == ('red', 'dépendance en panne')
    sain = relais.verifier_noms(['hub.jdr.yvenat.eu'], lambda nom: ['172.20.0.5'], cible=('traefik', 443),
                                joindre=lambda cible: None)
    assert sain['status'] == 'ok' and sain['dependencies']['traefik:443'] == {'status': 'ok'}
    # Traefik injoignable ET un nom par Internet : le rouge l'emporte.
    les_deux = relais.verifier_noms(['hub.jdr.yvenat.eu'], lambda nom: ['93.184.215.14'], cible=('traefik', 443),
                                    joindre=refus)
    assert niveau_service([{**mesure, **les_deux}], maintenant) == ('red', 'dépendance en panne')


def test_la_demi_fermeture_est_transmise(boucle):
    """Un client qui ferme son sens d'envoi reçoit encore la réponse (shutdown(SHUT_WR))."""
    async def echo(lecteur, ecrivain):
        recu = await lecteur.read()
        ecrivain.write(b'recu:' + recu)
        await ecrivain.drain()
        ecrivain.close()
    amont = asyncio.run_coroutine_threadsafe(asyncio.start_server(echo, '127.0.0.1', 0), boucle).result(5)
    serveur = asyncio.run_coroutine_threadsafe(
        relais.ouvrir_relais(('127.0.0.1', amont.sockets[0].getsockname()[1]), hote='127.0.0.1', port=0),
        boucle).result(5)
    with socket.create_connection(('127.0.0.1', serveur.sockets[0].getsockname()[1]), timeout=5) as client:
        client.sendall(b'abc')
        client.shutdown(socket.SHUT_WR)
        assert client.recv(100) == b'recu:abc'
    boucle.call_soon_threadsafe(serveur.close)
    boucle.call_soon_threadsafe(amont.close)

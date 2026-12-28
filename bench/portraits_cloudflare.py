"""Banc des portraits d'identité par FLUX.2 klein 4B sur Cloudflare Workers AI, offre gratuite (YVE-495).

Mêmes PNJ, prompts, graines et variantes que les portraits SD 1.5 et FLUX.2 klein de la GTX 1080
(`bench/gpu/gpubench/portrait_config.py`) : 16 images. Les variantes partent du portrait de la première graine, réduit
sous 512 px (limite de Cloudflare pour une image d'entrée) et joint en `input_image_0`.

Gratuit seulement : chaque image réserve d'abord ses neurons sur un plafond pris bien sous les 10 000 neurons offerts
chaque jour. Le banc s'arrête avant de le dépasser, ne relance jamais un appel et s'arrête à la première erreur. Le
plafond est cumulé entre deux lancements dans le même dossier (`resultats.json`), quel que soit le jour : un nouveau
dossier repart de zéro. Identifiants lus dans
`CLOUDFLARE_ACCOUNT_ID` et `CLOUDFLARE_API_TOKEN`, jamais écrits.

    python3 bench/portraits_cloudflare.py --sortie /tmp/banc-portraits-cloudflare
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'gpu'))
from gpubench import portrait_config as pc  # noqa: E402

API = 'https://api.cloudflare.com/client/v4/accounts/{compte}/ai/run/' + pc.CLOUDFLARE['model']
# Tarif public (developers.cloudflare.com/workers-ai/platform/pricing, lu le 28/12/2026) : 104,20 neurons par
# mégapixel de sortie (1 Mpx minimum), 21,48 par mégapixel d'image d'entrée. 10 000 neurons gratuits par jour.
NEURONS_PAR_MPX_SORTIE = 104.20
NEURONS_PAR_MPX_ENTREE = 21.48
GRATUIT_PAR_JOUR = 10_000
PLAFOND_NEURONS = 3_000


class BudgetEpuise(Exception):
    pass


def neurons(largeur: int, hauteur: int, entree: tuple[int, int] | None) -> float:
    """Majorant des neurons d'un appel (arrondi au neuron supérieur)."""
    sortie = max(1.0, largeur * hauteur / 1e6) * NEURONS_PAR_MPX_SORTIE
    ajout = entree[0] * entree[1] / 1e6 * NEURONS_PAR_MPX_ENTREE if entree else 0.0
    return float(math.ceil(sortie + ajout))


class Budget:
    def __init__(self, plafond: float):
        if plafond > GRATUIT_PAR_JOUR:
            raise ValueError(f'plafond {plafond} au-delà des {GRATUIT_PAR_JOUR} neurons gratuits par jour')
        self.plafond = plafond
        self.reserve = 0.0

    def reserver(self, cout: float) -> None:
        if self.reserve + cout > self.plafond:
            raise BudgetEpuise(f'{self.reserve:.0f} neurons réservés, {cout:.0f} de plus dépasse {self.plafond:.0f}')
        self.reserve += cout


def reduire(png: bytes) -> tuple[bytes, tuple[int, int]]:
    """Portrait de référence ramené sous 512 px de côté, proportions gardées."""
    from PIL import Image

    with Image.open(io.BytesIO(png)) as image:
        image = image.convert('RGB')
        image.thumbnail((pc.CLOUDFLARE['reference_max_side'],) * 2)
        tampon = io.BytesIO()
        image.save(tampon, format='PNG')
        return tampon.getvalue(), image.size


def formulaire(champs: dict[str, str], reference: bytes | None) -> tuple[bytes, str]:
    """Corps multipart/form-data, seul format accepté par le modèle."""
    limite = uuid.uuid4().hex
    morceaux = []
    for nom, valeur in champs.items():
        morceaux.append(f'--{limite}\r\nContent-Disposition: form-data; name="{nom}"\r\n\r\n{valeur}\r\n'.encode())
    if reference is not None:
        morceaux.append(f'--{limite}\r\nContent-Disposition: form-data; name="input_image_0"; '
                        f'filename="reference.png"\r\nContent-Type: image/png\r\n\r\n'.encode() + reference + b'\r\n')
    morceaux.append(f'--{limite}--\r\n'.encode())
    return b''.join(morceaux), f'multipart/form-data; boundary={limite}'


def image_de(reponse: dict) -> bytes:
    image = (reponse.get('result') or {}).get('image')
    if not reponse.get('success', True) or not image:
        raise RuntimeError(f'aucune image : {json.dumps(reponse.get("errors"))[:300]}')
    return base64.b64decode(image)


def client_cloudflare(compte: str, jeton: str):
    def appeler(corps: bytes, type_contenu: str) -> dict:
        requete = urllib.request.Request(API.format(compte=compte), data=corps, method='POST',
                                         headers={'Authorization': f'Bearer {jeton}', 'Content-Type': type_contenu})
        try:
            with urllib.request.urlopen(requete, timeout=180) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            # Quota du jour épuisé : Cloudflare refuse (erreur 4006) ; reprise après 00:00 UTC.
            raise RuntimeError(f'HTTP {e.code} : {e.read().decode(errors="replace")[:500]}') from None
    return appeler


def lancer(client, budget: Budget, sortie: Path) -> list[dict]:
    """Un appel par image de `portrait_config.plan()`, jamais relancé ; le premier échec arrête le banc."""
    lignes: list[dict] = []
    faites: dict[str, bytes] = {}
    sortie.mkdir(parents=True, exist_ok=True)
    largeur, hauteur = pc.CLOUDFLARE['width'], pc.CLOUDFLARE['height']
    for item in pc.plan():
        ligne = {'image': item['name'], 'graine': item['seed'], 'reference': item['reference']}
        if item['reference'] and item['reference'] not in faites:
            lignes.append({**ligne, 'statut': 'sans_reference'})
            continue
        reference, taille = reduire(faites[item['reference']]) if item['reference'] else (None, None)
        cout = neurons(largeur, hauteur, taille)
        try:
            budget.reserver(cout)
        except BudgetEpuise as e:
            lignes.append({**ligne, 'statut': 'budget_epuise', 'detail': str(e)})
            break
        champs = {'prompt': pc.text_for(item, 'flux2'), 'seed': str(item['seed']), 'width': str(largeur),
                  'height': str(hauteur)}
        debut = time.monotonic()
        try:
            png = image_de(client(*formulaire(champs, reference)))
        except Exception as e:  # noqa: BLE001 - une erreur de requête se répéterait sur chaque image
            lignes.append({**ligne, 'statut': 'echec', 'neurons': cout, 'detail': f'{type(e).__name__} : {e}'})
            break
        (sortie / f'{item["name"]}.png').write_bytes(png)
        faites[item['name']] = png
        lignes.append({**ligne, 'statut': 'ok', 'neurons': cout, 'secondes': round(time.monotonic() - debut, 1)})
    return lignes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--sortie', type=Path, required=True)
    parser.add_argument('--plafond-neurons', type=float, default=PLAFOND_NEURONS)
    args = parser.parse_args()
    compte, jeton = os.environ.get('CLOUDFLARE_ACCOUNT_ID'), os.environ.get('CLOUDFLARE_API_TOKEN')
    if not compte or not jeton:
        print('CLOUDFLARE_ACCOUNT_ID ou CLOUDFLARE_API_TOKEN manquant', file=sys.stderr)
        return 2
    fichier = args.sortie / 'resultats.json'
    precedent = json.loads(fichier.read_text()) if fichier.exists() else {'reserve_neurons': 0.0, 'images': []}
    budget = Budget(args.plafond_neurons)
    budget.reserve = precedent['reserve_neurons']
    lignes: list[dict] = []
    try:
        lignes = lancer(client_cloudflare(compte, jeton), budget, args.sortie)
    finally:
        args.sortie.mkdir(parents=True, exist_ok=True)
        resultat = {'modele': pc.CLOUDFLARE['model'], 'plafond_neurons': args.plafond_neurons,
                    'reserve_neurons': budget.reserve, 'images': precedent['images'] + lignes}
        fichier.write_text(json.dumps(resultat, ensure_ascii=False, indent=2))
    ok = sum(ligne['statut'] == 'ok' for ligne in lignes)
    print(f'{ok}/{len(pc.plan())} images, {budget.reserve:.0f} neurons réservés sur {args.plafond_neurons:.0f}')
    return 0 if ok == len(pc.plan()) else 1


if __name__ == '__main__':
    sys.exit(main())

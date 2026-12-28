"""Banc des portraits d'identité par Nano Banana (Gemini image), YVE-495.

Étude : `docs/etude-portraits-nano-banana-2026-12-28.md`. Mêmes PNJ que le banc SD 1.5 du 26/12 (nain ronchon,
voleuse) : par PNJ, 4 portraits proposés puis 2 variantes faites depuis le portrait n° 1 joint en image de référence.
Modèles : Nano Banana 3 et Nano Banana Pro, 1K, format 3:4.

Appels payants : le prix maximum de chaque image est réservé sur le plafond avant l'appel ; le banc s'arrête avant de
le dépasser et ne relance jamais un appel envoyé. Le plafond est cumulé entre deux lancements dans le même dossier de
sortie (`resultats.json` garde le montant déjà réservé). La clé est lue dans `GEMINI_API_KEY` et n'est jamais écrite.

    GEMINI_API_KEY=… python3 bench/portraits_gemini.py --sortie /tmp/banc-portraits --plafond-eur 3
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = 'https://generativelanguage.googleapis.com/v1beta/models'
# Prix public d'une image 1K en dollars (aistudio.google.com/docs/pricing, lu le 28/12/2026).
PRIX_IMAGE_USD = {'gemini-nano-banana-3': 0.0336, 'gemini-3-pro-image': 0.134}
# Entrée : texte négligeable, environ 0,2 centime par image de référence ; majorés. Les jetons de réflexion (Pro) sont
# facturés en sortie : majorant de 2 centimes par appel.
ENTREE_TEXTE_USD = 0.001
ENTREE_IMAGE_USD = 0.003
REFLEXION_USD = 0.02
MODELES = list(PRIX_IMAGE_USD)

PNJ = [
    {'id': 'nain', 'prompt': 'grumpy old dwarf blacksmith, braided grey beard, soot on his face, leather apron'},
    {'id': 'voleuse', 'prompt': 'young human thief, short dark hair, mocking smile, hooded leather jacket'},
]
PROPOSITIONS = 4
VARIANTES = [
    {'id': 'capuche-rouge', 'changement': 'now wearing a red hood'},
    {'id': 'blesse', 'changement': 'now wounded: a bloody bandage across the forehead and a bruised cheek'},
]
CADRAGE = ('Head and shoulders portrait, full face visible and centered with space above the head, looking at the '
           'viewer. Realistic fantasy character portrait, painterly, detailed face, dramatic lighting, plain dark '
           'background. No text, no frame.')


class BudgetEpuise(Exception):
    pass


class SansImage(Exception):
    pass


class Arret(Exception):
    pass


class Budget:
    def __init__(self, plafond_eur: float, usd_vers_eur: float):
        self.plafond_eur = plafond_eur
        self.usd_vers_eur = usd_vers_eur
        self.reserve_eur = 0.0

    def reserver(self, cout_usd: float) -> None:
        cout_eur = cout_usd * self.usd_vers_eur
        if self.reserve_eur + cout_eur > self.plafond_eur + 1e-9:
            raise BudgetEpuise(f'{self.reserve_eur:.4f} € réservés, {cout_eur:.4f} € de plus dépasse {self.plafond_eur} €')
        self.reserve_eur += cout_eur


def cout_majorant(modele: str, reference: bool) -> float:
    return PRIX_IMAGE_USD[modele] + ENTREE_TEXTE_USD + REFLEXION_USD + (ENTREE_IMAGE_USD if reference else 0.0)


def corps_requete(texte: str, reference: bytes | None) -> dict:
    if reference is None:
        parts = [{'text': f'{texte}. {CADRAGE}'}]
    else:
        parts = [{'inlineData': {'mimeType': 'image/png', 'data': base64.b64encode(reference).decode()}},
                 {'text': ('Same character as in the reference image: keep the same face, features, age, hair and '
                           f'art style. Change only this: {texte}. {CADRAGE}')}]
    return {'contents': [{'role': 'user', 'parts': parts}],
            'generationConfig': {'responseModalities': ['IMAGE'],
                                 'imageConfig': {'aspectRatio': '3:4', 'imageSize': '1K'}}}


def image_de(reponse: dict) -> bytes:
    for candidat in reponse.get('candidates', []):
        for part in candidat.get('content', {}).get('parts', []):
            if 'inlineData' in part:
                return base64.b64decode(part['inlineData']['data'])
    raisons = [c.get('finishReason') for c in reponse.get('candidates', [])]
    raise SansImage(f'aucune image (finishReason={raisons}, promptFeedback={reponse.get("promptFeedback")})')


def client_gemini(cle: str):
    def appeler(modele: str, corps: dict) -> dict:
        requete = urllib.request.Request(f'{API}/{modele}:generateContent', data=json.dumps(corps).encode(),
                                         headers={'x-goog-api-key': cle, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(requete, timeout=180) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f'HTTP {e.code} : {e.read().decode(errors="replace")[:500]}') from None
    return appeler


def lancer(client, budget: Budget, sortie: Path, modeles=MODELES) -> list[dict]:
    """Un appel par image, jamais relancé ; une ligne de résultat par image demandée. Le premier échec arrête le banc :
    une erreur de requête se répéterait sur chaque image."""
    lignes = []
    sortie.mkdir(parents=True, exist_ok=True)

    def une_image(modele, nom, texte, reference):
        ligne = {'modele': modele, 'image': nom, 'reference': reference is not None}
        try:
            budget.reserver(cout_majorant(modele, reference is not None))
        except BudgetEpuise as e:
            lignes.append({**ligne, 'statut': 'budget_epuise', 'detail': str(e)})
            return None
        debut = time.monotonic()
        try:
            reponse = client(modele, corps_requete(texte, reference))
            png = image_de(reponse)
        except Exception as e:  # toute erreur arrête le banc ; l'appel peut avoir été payé, il reste réservé
            lignes.append({**ligne, 'statut': 'echec', 'detail': f'{type(e).__name__} : {e}'})
            raise Arret from e
        (sortie / modele).mkdir(parents=True, exist_ok=True)
        (sortie / modele / f'{nom}.png').write_bytes(png)
        lignes.append({**ligne, 'statut': 'ok', 'secondes': round(time.monotonic() - debut, 1),
                       'usage': reponse.get('usageMetadata', {})})
        return png

    try:
        _boucle(une_image, modeles)
    except Arret:
        pass
    return lignes


def _boucle(une_image, modeles) -> None:
    for modele in modeles:
        for pnj in PNJ:
            premier = None
            for i in range(1, PROPOSITIONS + 1):
                png = une_image(modele, f'{pnj["id"]}-{i}', pnj['prompt'], None)
                premier = premier or (png if i == 1 else None)
            if premier is None:
                continue
            for variante in VARIANTES:
                une_image(modele, f'{pnj["id"]}-1-{variante["id"]}', variante['changement'], premier)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--sortie', type=Path, required=True)
    parser.add_argument('--plafond-eur', type=float, default=3.0)
    parser.add_argument('--usd-vers-eur', type=float, default=1.0, help='majorant prudent du change')
    args = parser.parse_args()
    cle = os.environ.get('GEMINI_API_KEY')
    if not cle:
        print('GEMINI_API_KEY manquante', file=sys.stderr)
        return 2
    fichier = args.sortie / 'resultats.json'
    precedent = json.loads(fichier.read_text()) if fichier.exists() else {'reserve_eur': 0.0, 'images': []}
    budget = Budget(args.plafond_eur, args.usd_vers_eur)
    budget.reserve_eur = precedent['reserve_eur']
    lignes: list[dict] = []
    try:
        lignes = lancer(client_gemini(cle), budget, args.sortie)
    finally:
        resultat = {'plafond_eur': args.plafond_eur, 'reserve_eur': round(budget.reserve_eur, 4),
                    'images': precedent['images'] + lignes}
        fichier.write_text(json.dumps(resultat, ensure_ascii=False, indent=2))
    ok = sum(ligne['statut'] == 'ok' for ligne in lignes)
    print(f'{ok}/{len(lignes)} images, {budget.reserve_eur:.2f} € réservés sur {args.plafond_eur} €')
    return 0 if ok == len(lignes) else 1


if __name__ == '__main__':
    sys.exit(main())

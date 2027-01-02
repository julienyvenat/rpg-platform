# Paquet d'une carte 3D — contrat v1

CDC « Décors et cartes de combat en 3D » (v1.0), lot 0. Le **kit d'export** (rpg-gm-agents,
`rpg_gm_agents/kit_carte3d.py`, servi au créateur par la passerelle MCP, voir `docs/creator-profile.md` du dépôt)
produit ce paquet dans le Blender du créateur ; **rpg-codex** le reçoit et le vérifie (lot 1), **rpg-table** l'affiche
(lot 2). La plateforme ne fait aucun calcul 3D et n'exécute jamais la scène (DC-2) : elle stocke et sert des fichiers.

Tout changement de ce format passe d'abord par ce document, puis par le kit (`FORMAT_VERSION`, `KIT_VERSION`), puis
par la réception du codex : une PR par dépôt, dans cet ordre.

## Fichiers

Un dossier, ou une archive `.zip` de ce dossier, avec `carte.json` à la racine :

| Chemin | Contenu | Qui le reçoit |
|---|---|---|
| `carte.json` | manifeste, ci-dessous | codex |
| `ambiances/<ambiance>.webp` | image complète vue du dessus, une par ambiance (DC-4) | codex, MJ, table ; un joueur seulement par la table, non-exploré noirci |
| `calques/<ambiance>/<type>.<id>[.<état>].png` | calque RGBA découpé sur l'emprise d'un élément, un par état et par ambiance (DC-5) | codex, MJ, table ; un joueur seulement par la table, selon `visibility`, l'état et sa vue (DC-18, DC-19) |
| `scene.blend` | scène 3D, textures emballées (DC-3) | MJ et créateur seulement (DC-20) |
| `controle.png` | rendu de contrôle : tout, éléments MJ compris, avec grille, murs, portes et lumières tracés | MJ et créateur seulement |

Le codex ne sert aucun de ces fichiers à un joueur (YVE-563) : l'image de base montre la pièce derrière une porte secrète et
tout ce qui n'est pas encore exploré ; seule la table, qui tient le brouillard, sait ce qu'il peut en voir. La règle vaut
aussi pour l'image d'une carte 2D de combat (niveau `place`) : `not_found` pour un joueur, ni en `projection=players`
(YVE-564) ; seules les cartes du monde et de région lui sont servies, voilées par leurs zones.

Aucun autre fichier : l'archive du kit ne contient que les fichiers listés dans `carte.json`. Le receveur refuse un
chemin absolu, un chemin avec `..`, un fichier non listé ou un sha256 faux.

Ambiances : `jour`, `crepuscule`, `nuit`, et `souterrain` en option. La première listée est l'image par défaut.

## `carte.json`

```json
{
  "format": "rpg-carte-3d", "version": 1,
  "kit": {"version": "1.0.0", "blender": "5.3.1"},
  "map": {"id": "map/crypte", "name": {"fr": "Crypte", "en": "Crypt"}},
  "grid": {"cells": [12, 10], "cell_px": 100, "distance_per_cell": 5, "unit": "ft", "cell_m": 1.5},
  "image": {"width": 1200, "height": 1000},
  "ambiances": [{"name": "jour", "file": "ambiances/jour.webp", "sha256": "…"}],
  "layers": [
    {"element": "door:d1", "kind": "door", "id": "d1", "state": "open", "visibility": "all", "secret": false,
     "initial": false, "bbox": [0.375, 0.81, 0.5, 0.85],
     "files": {"jour": {"file": "calques/jour/door.d1.open.png", "sha256": "…"}}}
  ],
  "walls": [{"id": "d1", "kind": "door", "c": [0.375, 0.833333, 0.5, 0.833333], "door": "closed", "height": 3.0}],
  "lights": [{"id": "torche", "x": 0.25, "y": 0.67, "bright": 20, "dim": 40, "color": "#ffcc66", "on": true}],
  "elevation_zones": [{"id": "estrade", "c": [0.1, 0.4, 0.3, 0.4, 0.3, 0.2], "height": 0.6}],
  "difficult_terrain": [],
  "wall_height": 3,
  "scene": {"file": "scene.blend", "sha256": "…", "visibility": "gm"},
  "control_render": {"file": "controle.png", "sha256": "…", "visibility": "gm"},
  "rights": {"declared": true},
  "controls": [{"code": "porte_non_alignee", "element": "door:d1", "detail": {"at": [3.5, 9.0]}}]
}
```

- **Coordonnées** : fractions de la largeur et de la hauteur de l'image (0 à 1, origine en haut à gauche), comme les
  cartes de rpg-codex. La scène Blender a son origine en bas à gauche (nord vers +Y) : le kit convertit.
- **`grid`** : `cells` en cases (1 à 200 chacune), `cell_px` pixels par case, `distance_per_cell` et `unit` (`ft` ou
  `m`) lus dans le module de règles de l'univers par l'IA du créateur (DC-10), `cell_m` la taille d'une case en
  mètres (1 pied = 0,3 m, comme le moteur de règles). L'image fait `cells × cell_px` pixels : le kit baisse `cell_px`
  pour rester sous 8 192 px par côté et 40 Mpx, les limites d'une image de carte dans rpg-codex.
- **`walls`, `lights`, `elevation_zones`, `difficult_terrain`, `wall_height`** : exactement le modèle de rpg-codex
  (`docs/walls.md` du dépôt) ; c'est la 4e source de murs, à côté de l'import, de la détection et du dessin (DC-7).
  Hauteurs en mètres tirées de la scène (haut de chaque objet), rayons des lumières en pieds, au plus 5 000 murs,
  500 lumières et 500 zones de chaque type. Une porte secrète porte `secret: true, discovered: false`.
- **`layers`** : un calque par état d'élément mobile et par ambiance, jamais une image par combinaison (DC-5).
  - `kind` : `door` (états `closed` et `open`), `prop` (élément mobile : coffre, rocher, mur destructible ; états
    libres, même alphabet que les ids), `gm` (piège, trésor, ennemi ; `state` nul). Le point ne pouvant entrer ni dans un id
    ni dans un état, deux calques n'ont jamais le même fichier.
  - `visibility` : `all` ou `gm`. Un calque `gm` n'est jamais envoyé à un joueur (DC-19).
  - `secret` : calque de la version découverte d'une porte secrète, envoyé à un joueur seulement après la découverte
    (DC-18).
  - `initial` : état affiché au départ. `bbox` : emprise du calque `[x0, y0, x1, y1]` en fractions ; le PNG couvre
    exactement cette emprise.
- **Image de base** : décor fixe seulement. Ni porte, ni élément mobile, ni élément MJ ; une porte secrète y figure
  sous son aspect de mur ordinaire (DC-18). La table pose les calques selon l'état, et calcule les lumières de jeu
  (torches, sorts) en direct par-dessus (DC-6).
- **`controls`** : contrôles faits par le kit avant l'envoi (DC-13, DC-14), sans bloquer. Codes : `mur_ouvert`,
  `porte_non_alignee`, `etat_manquant`, `etat_inconnu`, `etat_invalide`, `porte_secrete_sans_mur`, `hors_carte`,
  `zone_non_convexe`, `valeur_invalide`, `id_invalide`,
  `id_double`, `nom_inconnu`, `lumiere_invalide`, `zone_invalide`, `aucun_mur`, `trop_d_elements`,
  `droits_non_declares`, `textures_non_emballees`, `decoupe_hors_region`. `detail.at` donne une position en cases depuis le coin en haut à gauche de l'image. Un
  élément que rpg-codex refuserait (segment sans longueur, hauteur nulle, couleur mal écrite, zone concave…) est retiré
  de `carte.json` et signalé : ce qui est écrit respecte toujours le modèle de rpg-codex. Le codex refait ses propres vérifications à la réception (lot 1) :
  il ne se fie pas à cette liste.
- **`rights.declared`** : le créateur déclare que les modèles et textures sont à lui ou libres de droits (DC-22).

## Région et cartes découpées (lot 4, DC-11)

Deux champs facultatifs, ajoutés sans changer `version` (un paquet qui ne les porte pas reste une carte de combat) :

```json
{"map": {"id": "map/vallee", "name": {"fr": "Vallée", "en": "Valley"}, "level": "region"}}
{"map": {"id": "map/clairiere", "name": {"fr": "Clairière", "en": "Glade"}},
 "region": {"map_id": "map/vallee", "bbox": [0.4, 0.3, 0.475, 0.35]}}
```

- **`map.level`** : `place` (carte de combat, valeur par défaut) ou `region` (carte de région de la Carte du monde).
  Une scène de région (relief, rivières, forêts, routes, villes) est rendue comme une carte de combat, avec une grille
  grossière (par exemple des cases de 100 m, `unit: "m"`) qui donne son étendue en mètres ; elle n'a en général ni mur ni
  calque, et une seule ambiance (`jour`) suffit. Les contrôles propres au combat (`aucun_mur`, ambiances manquantes) ne
  la concernent pas.
- **`region`** (carte de combat en extérieur découpée dans une scène de région) : `map_id` est la carte de région,
  `bbox` l'emprise `[x0, y0, x1, y1]` de la carte découpée sur l'image de la carte de région, en fractions (0 à 1,
  `x0 < x1`, `y0 < y1`, origine en haut à gauche). Le kit la calcule depuis la place de la zone dans la scène de région
  et la grille réellement exportée : la largeur de l'emprise fois l'étendue de la région en mètres vaut
  `cells × cell_m` de la carte découpée (de même en hauteur). Absent pour une carte de région et pour un intérieur, qui
  a sa propre scène.
- Le codex garde le lien et contrôle sans bloquer que la carte de région existe, a une scène 3D, n'est pas un lieu
  (`place`), et que l'emprise correspond à la taille de la carte découpée.

## Éclairage et caméra

Fixés par le kit, identiques pour tous les créateurs (DC-6) : rendu Cycles, caméra orthographique du dessus calée sur
la grille, soleil venu du nord-ouest et ciel propres à chaque ambiance, lumières de la scène coupées au rendu.

# Recette de la hauteur et de l'altitude

CDC « Hauteur et altitude » v1.0 (validé le 07/12/2026), lot 4 (YVE-384). La recette joue une partie du « Phare des
Brumes » au MJ humain sur la vraie pile de [la recette de la préparation](recette-preparation.md) : mêmes services,
mêmes données. Elle couvre les critères 1 à 3 du §14 et les exigences de test du §13. Le critère 4 est le passage
`hauteur` de la démo de recette ([demo-de-recette.md](demo-de-recette.md)), plus la revue indépendante.

Code : `recette/test_hauteur_altitude.py`, un test par étape, dans l'ordre du parcours. Données :
`recette/phare-des-brumes.json`, plus trois bandits et une harpie du SRD, et la carte « Les toits du Noroît » décrite en
tête du fichier (20 × 10 cases : un toit de 3 m, une palissade de 1 m et un mur de pierre de 6 m).

## Réglages propres à cette recette

| Élément | Dans la recette |
|---|---|
| Comptes | `admin` héberge et mène (MJ humain), `alice` (magicienne humaine) et `dave` (guerrière naine) jouent. |
| Écrans | alice, dave et l'hôte par WebSocket, et la vue télé de l'hôte (`view: tv`). |
| PNJ | Le garde (derrière la palissade), la sentinelle (derrière le mur), la harpie (vitesse de vol, sans vol stationnaire) : pions publics. Le guetteur caché : pion du MJ (`gm`). |
| Lumière | Ambiance « jour » : seule la hauteur des murs décide de ce que voit alice. |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_0_carte_sans_zone…` (§7) | Sans zone d'altitude ni jeton en l'air, aucun état (joueurs, télé, MJ) ne porte d'altitude : fonctionnement identique à avant ce CDC. |
| `test_1_toit_palissade…` (critère 3, HA-5, HA-7) | Le créateur dessine dans le Studio le toit (zone d'altitude de 3 m), la palissade (1 m) et le mur de pierre (6 m). Un joueur ne reçoit du codex ni mur, ni zone, ni hauteur ; la table copie la carte, et ni zone ni sol n'arrive chez un joueur ou la télé. |
| `test_2_alice_monte…` (critères 1 et 2, HA-6, HA-12) | Au sol, la palissade cache le garde. alice monte d'une case sur le toit : la table demande l'escalade au moteur, son jeton prend seul les 3 m du toit (pastille sur la télé). De là, elle voit le garde par-dessus la palissade, jamais la sentinelle derrière le mur de 6 m. |
| `test_3_la_harpie_vole…` (critères 1 et 2, HA-1, HA-4, HA-9, HA-11) | Au sol, la sphère de 6 m posée sous la harpie la touche. Le MJ la fait voler à 9 m : chaque écran lit son altitude ; la même sphère ne la touche plus (dave, au sol dans le rayon, toujours), et la touche à 3 m. La règle de dave jusqu'à elle prend les deux altitudes : 6 cases (9 m), contre 2 au sol. |
| `test_4_la_harpie_a_terre…` (critère 2, HA-10) | Mise à terre en plein vol : le moteur la fait tomber (`falls`), la table résout la chute (`outcome.fall` de 9 m, dégâts du moteur qui retirent exactement ces PV), la harpie revient au sol. |
| `test_5_l_altitude…` (§7, §13 par rôle) | Le MJ monte le guetteur caché à 6 m. La règle d'alice vers sa case ne prend pas cette altitude et donne la distance d'une case vide ; celle du MJ, la vraie. Tout ce qu'ont reçu alice, dave et la télé (WebSocket), leur état et leur historique (REST) : jamais le pion du guetteur. |
| `test_6_les_fleches…` (critère 1, HA-3) | alice ne vole pas : 30 m demandés, refus `altitude_out_of_reach` ; sous le sol, refus 422 (le MJ seul). Elle reste sur le toit. |

## Lancer la recette

`scripts/recette-preparation.sh` joue toutes les recettes du dossier `recette/`. Pour celle-ci seule :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_hauteur_altitude.py   # ~1 min 30
```

Les tests forment un seul parcours : ne jamais en lancer un seul avec `-k`.

## Résultat (17/12/2026, `main` de chaque dépôt + le correctif ci-dessous)

`7 passed in 88.37s`.

## Écart trouvé et corrigé

- **Une sphère touchait une créature en l'air hors de son rayon** (HA-9) : la table envoyait au moteur les créatures
  sans leur altitude (`rpg_table/zones.py`), toutes au sol. Corrigé dans rpg-table (YVE-384) ; sans ce correctif,
  `test_3` échoue (la harpie à 9 m est touchée).

## Limites connues (hors de ce lot)

- L'origine d'un gabarit reste au sol : on ne vise pas un point en l'air.
- Le navigateur ne connaît pas les zones d'altitude : sur une estrade, le jeton a son ombre comme s'il volait (lot 3).

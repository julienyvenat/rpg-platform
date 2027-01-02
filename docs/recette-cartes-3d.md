# Recette des décors et cartes de combat en 3D : crypte, clairière et carte 2D de secours

CDC « Décors et cartes de combat en 3D » v1.0, lot 5 (YVE-532). La recette joue les lots 0 à 4 sur la vraie pile de
[la recette de la préparation](recette-preparation.md) (hub, rules, characters, codex, media, table, gm-agents) : une partie de
« Le Phare des Brumes » au MJ humain où l'hôte `admin` est le créateur et le MJ, `alice` et `dave` jouent, avec la télé
appairée. Elle couvre les critères 1 à 4 du §14 et les exigences de test du §13 ; le critère 5 est le passage `cartes-3d` de la
démo de recette ([demo-de-recette.md](demo-de-recette.md)) et la revue indépendante.

Code : `recette/test_cartes_3d.py`, un test par étape, dans l'ordre du parcours (un seul parcours : ne jamais en lancer un seul
avec `-k`). Paquets : `recette/fixtures/`.

## Ce qui est réel, ce qui est simulé

| Élément | Dans la recette |
|---|---|
| Blender et le kit d'export | **Réels** : `carte3d-crypte.zip` est construit par `recette/fixtures/carte3d_crypte.py` (murs, porte secrète, lumières, sarcophage, piège et trésor posés par script avec les noms du guide, aucun mur dessiné) puis exporté par `export_carte3d.py` de rpg-gm-agents sous Blender 5.3 (module `bpy`, rendu Cycles). La vallée et la clairière sont les paquets du lot 4 (`carte3d-vallee.zip`, `carte3d-clairiere.zip`), sortis du même kit. |
| IA du créateur (Claude) | Simulée par le test : il envoie le zip comme la passerelle, par l'**adresse d'envoi à usage unique** (`request_map_3d_upload`, `PUT` sans jeton, `get_map_3d_upload`). La lecture du guide par la passerelle est couverte par les tests du lot 0. |
| Préparation du scénario | Réelle (`rpg-gm-agents prepare`), modèle factice ; les octets de l'image de la rencontre sont ceux de `fake-images` de rpg-media. |
| Navigateur | Vrai Chromium (téléphone d'alice, PC du MJ) sur la vraie table, si les pages du hub et de la table sont construites ; sinon le test s'arrête (`skip`). `RECETTE_CAPTURES=<dossier>` garde les captures. |

Reconstruire la crypte : `PYTHONPATH=<rpg-gm-agents>/rpg_gm_agents <python avec bpy> recette/fixtures/carte3d_crypte.py <dossier>`
(une minute), puis recopier `<dossier>.zip` dans `recette/fixtures/carte3d-crypte.zip`.

Reconstruire la vallée et la clairière : le script est `tests/kit_carte3d_region.py` de rpg-gm-agents. Il construit la vallée
(relief, rivière, route, forêts, bourg, tour), l'exporte en carte de région, y découpe la clairière, la détaille (éboulis, rocher
déplaçable) et l'exporte à son tour :

```sh
<python avec bpy> <rpg-gm-agents>/tests/kit_carte3d_region.py <dossier>
```

Le dossier reçoit `vallee.zip` et `clairiere.zip` (avec leurs dossiers dépliés et `analyse.json`, inutiles ici) : les recopier
dans `recette/fixtures/carte3d-vallee.zip` et `recette/fixtures/carte3d-clairiere.zip`. La clairière dépend de la vallée (sa
découpe part de la scène conservée dans le paquet de la région) : toujours refaire les deux ensemble. Même environnement que la
crypte (module `bpy`, rendu Cycles ; pas de GPU nécessaire).

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_1_deux_scenes_sans_carte…` (§14-4, DC-15, DC-16) | Deux lieux de scènes à rencontre sans carte sont des cartes à construire ; la préparation écrit pour chacun, avant la scène, une carte 2D de secours (`origin.fallback`) qui reste à construire en 3D. La chapelle n'aura jamais de Blender. |
| `test_2_la_crypte_du_kit…` (§14-1, DC-1, DC-7, DC-14) | L'adresse d'envoi ne sert qu'une fois ; la crypte remplace la carte de secours (version 2, voie 3D) ; 13 murs, 2 portes dont une secrète non découverte, 2 lumières tirés de la scène, **aucun contrôle en défaut** ; la chapelle reste en 2D. |
| `test_3_la_clairiere…` (§14-2, DC-11) | La vallée est une carte de région sans contrôle de combat ; la clairière découpée a son lien, son emprise en mètres est celle de sa grille à une case près (recalculé dans le test) ; une emprise doublée est signalée au bilan (`decoupe_incoherente`) sans bloquer, le paquet corrigé efface le manque. |
| `test_4_la_table_joue_la_crypte…` (§13, DC-4 à DC-6) | L'ambiance suit l'horloge (nuit, jour, crépuscule, nuit) pour alice, dave, la télé et le MJ ; l'image de la nuit est celle du paquet ; le MJ reçoit les calques réservés ; un élément mobile ne change que son calque. |
| `test_5_la_porte_secrete…` (§14-3, DC-18) | Aucun joueur ni la télé ne reçoit la porte secrète avant sa découverte (état, WebSocket, calque demandé directement : 404), ni dans la page du navigateur ; à la découverte son calque arrive, la porte s'ouvre par son calque, l'image de base ne bouge pas. |
| `test_6_une_carte_recue_en_cours_de_partie…` (§13, DC-17) | Une carte neuve et une nouvelle version de la crypte envoyées pendant la partie restent invisibles du joueur de la campagne ; le créateur les voit ; la table ne change pas. Le lien de la clairière avec la région n'est jamais dans la vue du joueur. |
| `test_7_aucune_scene…` (§14-3, DC-19, DC-20) | Le joueur ne lit ni `scene.blend`, ni `controle.png`, ni un calque du MJ ou d'une porte secrète au codex (404) ; tous les messages WebSocket, états et événements reçus par alice, dave et la télé sont balayés, et le balayage trouve bien ces éléments chez le MJ. |

## Lancer la recette

Pages du hub et de la table construites (`npm run build` dans `rpg-hub/frontend` et `rpg-table/frontend`), Chromium disponible :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_cartes_3d.py   # ~2 min
```

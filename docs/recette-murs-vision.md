# Recette des murs, portes, vision et éclairage

CDC « Murs, portes, vision et éclairage » v1.0 (validé le 02/12/2026), lot 9 (YVE-199). La recette joue une partie du
« Phare des Brumes » au MJ IA sur la vraie pile de [la recette de la préparation](recette-preparation.md) : mêmes
services, mêmes données, même fournisseur factice réactif. Elle couvre les critères 1 à 6 du §14 et les exigences de
test du §13. Le critère 7 est le passage `vision` de la démo de recette ([demo-de-recette.md](demo-de-recette.md)),
plus la revue indépendante.

Code : `recette/test_murs_vision.py`, un test par étape, dans l'ordre du parcours. Données : `recette/phare-des-brumes.json`,
plus cinq bandits du SRD (sentinelle, espion, rôdeur, trésorier, chef) et le donjon décrit en tête du fichier
(30 × 20 cases : salle de garde, cour derrière une fenêtre, couloir sombre, porte verrouillée, porte secrète).

## Réglages propres à cette recette

| Élément | Dans la recette |
|---|---|
| Comptes | `admin` héberge et mène, `alice` (magicienne humaine, sans vision dans le noir) et `dave` (guerrière naine, vision dans le noir) jouent. |
| Écrans | alice, dave et l'hôte par WebSocket, et la **vraie télé**, rattachée par l'hôte au code qu'elle affiche (P-5 ; cookie TV, sans compte). |
| PNJ | Pions publics : seule la vision calculée par la table décide qui les voit. Le codex ne les a pas révélés : un PNJ vu arrive en « Créature inconnue ». |
| Réponses écrites d'avance | Le narrateur nomme le chef, que personne ne voit ; la relecture (`safety`) le refuse (`npc_unseen`). |
| Navigateur | Playwright du Python de la recette et pages du hub construites (`rpg-hub/frontend`, `npm run build`). Sinon le parcours navigateur est ignoré. Variables Playwright du NAS : voir les tests navigateur des services. |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_0_partie_au_mj_ia` | Partie lancée au MJ IA, pions posés. Carte sans murs : tout est visible, pas de champ `vision` (comme avant ce CDC). |
| `test_1_le_donjon_importe…` (critère 1) | Import d'une scène Foundry VTT : 12 murs, 1 fenêtre, 3 portes (dont une secrète et une verrouillée), 3 lumières ; mur de terrain, mur à sens unique et lumière d'obscurité rapportés comme ignorés. Le même plan en Universal VTT : 13 murs, 3 portes, 3 lumières. Le créateur corrige les difficultés dans le Studio ; la table copie la carte. |
| `test_2_chacun_ne_voit…` (critères 2, 3, 4) | alice voit la sentinelle par la fenêtre ; dave, hors de l'axe, rien ; la télé voit le groupe, le MJ tout. Portes connues : la porte fermée seulement. Aucune donnée du MJ, aucun nom du codex. La fenêtre bloque le passage : refus `move_blocked`, sans nouvelle version. |
| `test_2_l_ambiance…` (critère 4) | Sans ambiance choisie, l'ambiance suit l'horloge (nuit, puis jour à midi) ; le MJ la force (souterrain) : la case vue tout à l'heure reste grisée. |
| `test_3_le_couloir_sombre…` (critères 2, 4, 5, 6) | Torche d'alice ; la porte fermée ne laisse aucun chemin, un clic l'ouvre. Le rôdeur, dans la pénombre de la torche, est une silhouette pour alice (sans nom, portrait ni règles), net pour dave et la télé. Torche éteinte : alice ne le voit plus. |
| `test_4_le_mj_ia…` (MV-29) | `get_party_vision` (MCP) : ce que perçoit chaque personnage. Le contexte du narrateur ne nomme pas le chef. Une narration qui le nomme est refusée par la relecture : réécrite à temps, ou corrigée au tour suivant si le refus arrive en retard (GF-19). |
| `test_5_la_porte_secrete…` (critère 5) | Avant sa découverte, un clic sur la porte secrète répond comme sur une porte inexistante (404, REST et MCP). La Perception passive d'alice la découvre en passant (`secret_door_noticed` au journal) ; elle devient une porte normale. Le trésorier de la salle secrète, en silhouette. |
| `test_6_la_porte_verrouillee…` (critère 5) | Un clic ne l'ouvre pas (`door_locked`) ; le crochetage est un jet du moteur au DD caché, sans donnée du MJ dans la réponse. Ouverte, le chef est vu. |
| `test_7_les_zones_explorees…` | La cour, vue au début, reste grisée sans la sentinelle (MV-7). Le MJ révèle la cour : jamais l'espion (MV-10). |
| `test_7_les_murs_bloquent_le_mj…` | Les murs bloquent aussi les pions du MJ, sauf en passe-muraille (MV-24, MV-25). |
| `test_8_aucun_secret…` (critère 3, §13 par rôle) | Tout ce qu'ont reçu les écrans d'alice, de dave et de la télé depuis la copie des murs (WebSocket), leur état et leur historique (REST, page après page), l'état MCP du joueur, la carte du codex (REST et MCP) : ni clé du MJ (`secret`, `dc`, `discovered`, `senses`…), ni liste de murs, ni l'espion. La porte secrète, le chef et le trésorier n'apparaissent pas avant leur découverte. `/walls` et `/vision/party` refusés aux joueurs et à la télé. |
| `test_9_parcours_navigateur…` (§13) | Dans Chromium : téléphone d'alice (« Voir la carte »), télé appairée par son code, PC du MJ. Calque de vision présent ; le chef en « Créature inconnue » sur la carte ; l'espion nulle part dans la page ni dans ses messages ; le MJ voit tout. Images par seconde du calque relevées. |
| `test_10_carte_de_reference…` (§7, §13) | 500 murs, 20 jetons, 30 lumières, de nuit. Durée d'un déplacement de bout en bout (commande, écrans servis), et coût serveur de la vision des écrans joueurs (Python de la table sur une copie de sa base, médiane de 15 déplacements) : moins de 100 ms au-dessus de la même carte sans murs. |

## Lancer la recette

`scripts/recette-preparation.sh` joue toutes les recettes du dossier `recette/`. Pour celle-ci seule :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_murs_vision.py   # ~5 min
```

Les tests forment un seul parcours : ne jamais en lancer un seul avec `-k`.

## Résultat (13/12/2026, `main` de chaque dépôt + les correctifs ci-dessous)

`13 passed in 175.55s`, machine chargée (charge 6 à 7 pour 4 cœurs, sans GPU).

| Mesure | Sans murs | 500 murs, 30 lumières |
|---|---|---|
| Vision des écrans joueurs (médiane, minimum) | 1,4 ms | 15,5 ms (13,0 ms) |
| Commande de déplacement (médiane) | 0,983 s | 1,039 s |
| Jusqu'aux écrans d'alice et de la télé (médiane) | 1,115 s | 1,227 s |

- Contrôle des fuites : 45 messages WebSocket relus par écran (alice, dave, télé). Aucune fuite, sauf la narration
  refusée en retard du test 4 (voir l'écart relevé ci-dessous).
- Crochetage (DD 12) : réussi du premier coup (total 13) ; à d'autres passages, au deuxième ou au troisième essai.
- Relecture du narrateur : refus en retard (301 ms ; jusqu'à 373 ms à d'autres passages), corrigé au tour suivant.
- Navigateur : 4 pions sur le téléphone d'alice, 5 sur la télé, 7 chez le MJ. Calque de vision à 1 ou 2 images par
  seconde (0 à 3 selon les passages) : sans GPU, il passe en nuages fixes, repli prévu au §7. Les 30 et 60 images par
  seconde se vérifient sur les vrais écrans.
- Sur cette machine, chaque route de la table prend une à plusieurs secondes : le hub et la charge dominent la durée de
  bout en bout, et les murs n'y ajoutent rien de mesurable. Hors pile, le test de rpg-table
  (`tests/test_vision.py`) mesure 40 ms sans murs et 70 ms avec, écriture comprise.

## Écarts trouvés et corrigés

- **rpg-gm-agents** : sur une carte avec murs, la liste des pions donnée au narrateur et à l'arbitre nommait toutes les
  créatures publiques, y compris celles qu'aucun personnage ne perçoit (MV-29). Elles sont comptées, jamais nommées,
  sans interdire à l'arbitre de déclarer un combat. Si la vision d'une carte avec murs est illisible, aucune créature
  n'est nommée.
- **rpg-table** : `secret_door_noticed`, `vision_failed`, `vision_drawing_failed` et `route_failed` passaient par un
  logger de bibliothèque : l'événement de la porte remarquée était perdu, les erreurs devenaient un « library_event »
  anonyme. Ils passent par `log_event`.
- **rpg-table** : à la première connexion, la table envoie l'état courant puis rejoue l'historique depuis le début, et
  chaque état rejoué remplaçait l'état affiché. Sous charge, la télé restait plus de 30 s en narration sur un état ancien
  (la relecture interroge le hub pour chaque message). Un état plus ancien que celui affiché est ignoré.

## Écart relevé, non corrigé ici

- **Relecture en retard (rpg-gm-agents, CDC Garde-fous GF-19)** : à chaque passage, le refus de la narration qui nomme
  le chef est arrivé en retard (301 à 373 ms, pour un plafond d'environ 300 ms sur une machine chargée). Le tour était
  déjà parti : alice, dave et la télé ont reçu cette narration avant sa correction au tour suivant. Le test 8 ne tolère
  que ce texte-là, et seulement s'il est refusé en retard. Depuis le correctif de rpg-gm-agents, le narrateur ne reçoit
  plus le nom d'une créature que personne ne voit : pour nommer le chef, un vrai modèle devrait le tirer d'ailleurs
  (mémoire, scénario). La relecture reste le dernier filet, avec le délai que lui laisse le CDC Garde-fous.

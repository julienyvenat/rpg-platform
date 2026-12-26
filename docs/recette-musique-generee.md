# Recette de la musique générée : préparation, écoute, choix, boucle au pupitre

CDC « Musique générée en local » v1.1 (validé le 20/12/2026), lot 4 (YVE-445). La recette joue la musique générée sur la
vraie pile de [la recette de la préparation](recette-preparation.md) : hub, codex, media, table et l'agent de
préparation de rpg-gm-agents, mêmes données, même fournisseur factice réactif. Elle couvre les critères 1 à 3 du §14 et
les tests du §13 hors chansons (lot 5). Le critère 4 est le passage `musique-generee` de la démo de recette
([demo-de-recette.md](demo-de-recette.md)) et la revue indépendante.

Code : `recette/test_musique_generee.py`, un test par étape, dans l'ordre du parcours ; `recette/support/pc_calcul.py`
(PC de calcul simulé). Les lots 1 à 3 ont leurs propres tests dans rpg-media (`docs/music.md`), rpg-codex
(`docs/music.md`), rpg-table (`docs/ambiance.md`) et rpg-gm-agents (`docs/preparation.md`) ; ici, tout passe par les
vrais services.

## PC de calcul simulé

Pas de GTX 1080 sur le NAS ni dans la CI : `support/pc_calcul.py` fait tourner le **vrai** serveur GPU de rpg-media
(`gpu_worker.app.create_app` : routes, validation, verrou de la carte). Seuls les modèles sont simulés : à la place
d'ACE-Step 1.5, un morceau synthétique de 3 min (introduction plus douce, accords, fondu et silence à la fin, timbre tiré
de la graine). La boucle est coupée, fondue et vérifiée par le **vrai** code du serveur (`gpu_worker.music.run` et
`gpu_worker.loop` de rpg-media), avec la même seconde graine. Il tourne avec le Python de rpg-table (numpy, uvicorn) et
note chaque appel à `/music` (heure, graine, prompt). Le même PC sert la recette de la saisie vocale
([recette-saisie-vocale.md](recette-saisie-vocale.md) : Whisper et images simulés).

rpg-media l'appelle par son vrai fournisseur `local-music` (`MEDIA_LOCAL_GPU_URL`), en dernière priorité, et lit les
parties en cours dans le `/healthz` du hub (`MEDIA_GAME_ACTIVITY_URL`, `RPG_SANTE_TOKEN`), comme en production.
`Stack(..., music_pc=True)` le branche ; la démo de recette locale aussi.

## Réglages propres à cette recette

| Élément | Dans la recette |
|---|---|
| Comptes | `admin` crée l'univers et mène une partie au MJ humain, `alice` joue. |
| Scènes ajoutées | « Le bosquet » (lieu « Bosquet des elfes ») et « La grotte » (« Grotte aux échos ») : aucune banque libre n'a d'ambiance qui colle. « Le quai » est couvert par la banque (« Port dans la brume »). |
| Bibliothèque libre | Catalogue de l'opérateur de la recette de la préparation, plus « Brume mystérieuse » (tags `mystery`, `mystere`) : le morceau le plus proche, cherché par le ton de la scène. |
| Fin de partie | Séance close au hub (`PATCH /sessions/{id}`, `state: closed`). Une table seulement en pause reste une partie en cours pour rpg-media (MG-3, dernière présence de moins de 60 min). |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_0_univers_et_partie_en_cours` | Univers semé avec les deux scènes, partie au MJ humain lancée, présence des écrans renouvelée. |
| `test_1_rien_ne_colle…` (critère 1, MG-1, MG-2, MG-6, MG-7) | L'agent de préparation (`rpg-gm-agents prepare`) cherche l'ambiance du bosquet dans la banque : rien. Il demande au codex **un** morceau sur mesure (3 versions, scène d'origine, style tiré du ton de la scène et de l'univers « La Côte des Brumes ») et, en attendant, la scène est prête avec « Brume mystérieuse » (licence et source gardées). Le quai, couvert par la banque, ne demande rien. |
| `test_2_aucune_generation…` (MG-3, §13) | Partie en cours : 75 s sans aucun appel au PC de calcul, la demande reste en attente. Partie close : les 3 versions arrivent « à écouter » (ACE-Step 1.5 turbo, `local-music`, licence MIT, 120 à 160 s), toutes demandées après la fin de la partie ; le modèle a reçu la description, le style de l'univers et « instrumental ». |
| `test_3_le_createur_ecoute…` (critère 2, MG-4, MG-5, MG-10) | Le créateur écoute chaque version (WAV 32 kHz stéréo de 2 à 3 min) et garde la deuxième : les deux autres sont rejetées et seule la gardée reste dans la bibliothèque de l'univers. La préparation place le morceau gardé dans la scène, à la place de la bibliothèque libre (`origin: generated`). Il redemande « une autre version » : 2 nouvelles versions « à écouter », d'une autre graine. |
| `test_4_le_morceau_garde…` (critère 3, MG-8, §13) | Nouvelle partie : le pupitre propose le gardé et les deux nouvelles versions « à écouter », jamais une rejetée (422 si le MJ la demande). Le MJ joue le gardé, alice le reçoit ; la jointure de la boucle, mesurée par la recette sur le fichier relayé, a le même niveau de part et d'autre (≤ 6 dB) et pas de saut d'échantillon plus grand qu'un pas ordinaire du morceau. Un autre morceau que celui en cours : 404 pour alice. |
| `test_5_pc_eteint…` (§7, §13) | PC de calcul éteint : la grotte demande un morceau, la demande échoue (`provider_unavailable`) ; la scène reste prête avec la bibliothèque libre, avant comme après l'échec, sans aucune version. |

## Lancer la recette

`scripts/recette-preparation.sh` joue toutes les recettes du dossier `recette/`. Pour celle-ci seule :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_musique_generee.py   # ~6 min
```

Les tests forment un seul parcours : ne jamais en lancer un seul avec `-k`.

## Résultat (22/12/2026, `main` de chaque dépôt plus le correctif du codex ci-dessous)

`6 passed in 257.16s`. Première version 22 s après la fin de la partie, aucune pendant (75 s). Jointure du morceau gardé
mesurée sur le fichier relayé à alice : 0,01 dB d'écart, −19 dBFS au plus faible, saut de 0,08 fois le plus grand pas
voisin. PC éteint : demande en échec `provider_unavailable`, scène prête avec la bibliothèque libre. Démo de recette
locale complète, avec le passage `musique-generee` : 79 étapes réussies sur 79 en 8,3 min.

## Écarts et limites constatés

- **Jeton du codex sans `media:generate`** (rpg-codex, corrigé par la PR du lot 4) : rpg-media refuse toute soumission
  de job sans `media:generate` (403), même avec `media:prepare`. Le codex ne demandait que `media:read media:prepare` :
  chaque demande de morceau finissait en `service_unavailable` et la préparation restait sur la bibliothèque libre. Le
  hub accorde déjà `media:generate` au codex (cartes générées) : rien à changer au déploiement.
- **Une table en pause reste une partie en cours** pour rpg-media tant que sa dernière présence a moins de 60 min
  (`MEDIA_MUSIC_GAME_IDLE_MINUTES`) : la musique attend la clôture de la séance au hub, ou une heure sans personne.
  C'est le choix du lot 1 (MG-3 : jamais pendant une partie), noté ici parce qu'il surprend en recette.
- **Modèle simulé** : la qualité musicale et le temps de génération réels (37 s de calcul pour 150 s, banc du 22/12) ne
  sont pas mesurés ici ; seule l'écoute du créateur sur le vrai PC les juge (MG-5).

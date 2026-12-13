# Recette des effets visuels de combat : combat complet, ennemi caché, jet caché, appareil lent

CDC « Effets visuels de combat » v1.0 (validé le 02/12/2026), lot 6 (YVE-216). La recette joue une partie du « Phare des
Brumes » au MJ IA sur la vraie pile de [la recette de la préparation](recette-preparation.md) : mêmes services, mêmes
données, même fournisseur factice réactif. Elle couvre les critères 1 à 4 du §14 et les tests du §13 (images par seconde
sur télé et téléphone, tests par rôle sur ennemi caché et jet caché). Le critère 5 est la revue indépendante ; la démo
de recette a son passage `effets-de-combat` ([demo-de-recette.md](demo-de-recette.md)).

Code : `recette/test_effets_visuels.py`, un test par étape, dans l'ordre du parcours. Les lots 0 à 5 ont leurs propres
tests dans rpg-rules, rpg-codex et rpg-table (`docs/visual-effects.md` de rpg-table) ; ici, tout passe par les vrais
services, et chaque écran écoute le vrai WebSocket.

## Réglages propres à cette recette

| Élément | Dans la recette |
|---|---|
| Comptes | `admin` héberge et mène, `alice` (magicien) et `dave` (guerrière) jouent. |
| Écrans | Quatre écouteurs WebSocket : alice, dave, l'hôte (vue MJ) et la télé (vue `tv` de l'hôte, ce que voit le groupe). |
| Combat | Carte 16 × 10 en mode combat. Deux naufrageurs visibles (bandits du SRD) et un **guetteur caché** dans les rochers (pion réservé au MJ). |
| Style de l'univers | Partie « effets » de la direction artistique : « Brume, fumée et cendres des récifs », rendu `auto` → `smoky`. |
| Studio (EV-9) | L'arme « Arbalète légère », décrite par son libellé, est associée à un projectile. |
| Réponses écrites d'avance | `support/gm_agents.py` (`op: script`) : l'arbitre du MJ IA appelle `resolve_rules` (mains brûlantes, coup de bouclier) ou `hidden_roll` (jets cachés), comme le ferait un vrai modèle. |
| Navigateur | Playwright du Python de la recette et pages du hub construites (`rpg-hub/frontend`, `npm run build`). Sinon le test navigateur est ignoré. Variables Playwright du NAS : voir les tests navigateur des services. |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_0_partie_au_mj_ia…` | Univers, style « fumeux », association de l'arbalète, partie au MJ IA lancée, pions posés, mode combat, initiative. Réglages des effets de la séance par défaut (`enabled`, pas `reduced`). |
| `test_1_le_sort_resolu_par_le_mj_ia…` (critère 1, EV-5) | alice lance « mains brûlantes ». L'arbitre du MJ IA résout le sort par les règles de la table ; il ne commande aucun effet. Sur les quatre écrans : `fx.played` arrive **après** `rules.resolved` (EV-6), avec l'explosion de zone puis l'impact, thème feu, rendu `smoky`. |
| `test_1_chaque_famille…` (critère 1, §7) | L'hôte résout six actions, dés saisis : coup critique, coup manqué, carreau d'arbalète, coup fatal, potion, naufrageur à terre. Chaque écran reçoit l'effet après la résolution, en 2 s au plus pour toute la séquence. À la fin, chaque écran a vu huit des dix familles d'EV-3 : projectile, impact, explosion de zone, soin, état, coup critique, échec, mort. Rayon et aura restent aux tests de rpg-table : les personnages prêts n'ont ni sort en ligne ni émanation. |
| `test_2_l_ennemi_cache…` (critère 2, par rôle) | Le guetteur caché tire sur alice (coup critique). Le MJ reçoit le carreau, qui part du guetteur, et le coup critique. Joueurs et télé ne reçoivent que le coup critique : ni le carreau ni le tireur. Les dégâts décidés par l'hôte : l'impact sur alice, partout. Le guetteur blessé : seul le MJ voit l'effet. |
| `test_2_un_jet_cache…` (critère 2, EV-12, par rôle) | Le MJ IA lance un jet secret et demande à alice un jet de Perception contre une difficulté cachée ; alice lance. Le MJ voit passer les jets (`hidden_roll.updated`, `roll.result`), aucune règle n'est résolue, et aucun écran ne reçoit d'effet. Puis l'hôte résout en secret un coup critique sur dave : le plan part au MJ seul (`visibility: gm`). |
| `test_2_aucun_ecran…` | De toute la recette, aucun événement reçu par alice, dave ou la télé ne contient l'identifiant du guetteur. |
| `test_3_codex_arrete…` (critère 3, §7) | Codex arrêté : la résolution répond, l'effet générique part quand même (sans thème ni style), `fx.codex_unavailable` est journalisé. Le codex est relancé. |
| `test_3_codex_fige…` (critère 3, §7) | Codex figé (processus suspendu, un codex lent) : la table attend son association 2 s au plus, puis l'effet générique part. La durée de la résolution est notée (voir Limites). |
| `test_3_effets_coupes…` (critère 3, EV-7) | L'hôte coupe les effets de la séance : le tour du MJ IA va jusqu'au bout et la règle est résolue, mais aucun écran ne reçoit d'effet. Les effets sont rétablis. |
| `test_4_la_licence…` (critère 4) | `LICENSE-JB2A.txt` est servi avec les clips (`/static/fx/jb2a/`, CC BY-NC-SA 4.0). Le document de licence de rpg-table existe. |
| `test_5_appareils…` (§13, critère 3) | Trois vrais navigateurs, l'un après l'autre : la **télé** appairée par son code (1920 × 1080), le **téléphone** d'alice (390 × 844 tactile) et le **PC lent** de dave (2 cœurs). Huit secondes de combat chargé (dix résolutions sans dés). Pour chacun : niveau d'effets, calque d'effets sur la carte, clips JB2A demandés, images par seconde de la page (moyenne, et sur les 3 dernières secondes du combat). Exigé : télé `full` avec clips JB2A et crédit JB2A sous la carte ; téléphone et PC lent `lite`, particules seules, sans clip ; aucune erreur de page depuis le chargement ; au moins 75 % de la cible à la fin du combat. |

## Lancer la recette

`scripts/recette-preparation.sh` joue toutes les recettes du dossier `recette/`. Pour celle-ci seule :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_effets_visuels.py   # ~3,5 min
```

Les tests forment un seul parcours : ne jamais en lancer un seul avec `-k`.

## Résultat (13/12/2026, `main` de chaque dépôt)

`11 passed in 215.18s`, NAS à une charge de 2 à 3 pour 4 cœurs, sans GPU (rendu logiciel SwiftShader).

| Écran | Niveau | Cible | Page, moyenne (i/s) | Page, fin du combat (i/s) | Clips JB2A |
|---|---|---|---|---|---|
| Télé 1920 × 1080 | `full` | 60 | 55 | 60 | 7 |
| Téléphone 390 × 844 | `lite` | 30 | 59 | 60 | 0 |
| PC lent (2 cœurs) | `lite` | 60 | 57 | 59 | 0 |

« Page » compte les images de la page entière (`requestAnimationFrame`) : c'est la fluidité de l'écran pendant le combat.
Les images du moteur d'effets ne sont pas exposées par la page. Leur mesure, et l'allègement automatique qu'elle
déclenche, sont vérifiés par le test navigateur du lot 2 de rpg-table (`docs/visual-effects.md` : téléphone 28 à 30 i/s
pour une cible de 30, télé sans GPU stabilisée à environ 50 i/s en `fixed`). Sur le téléphone, la page tourne à 60 i/s
pendant que le moteur se limite à 30 : le seuil de 75 % y est donc atteint d'avance. La mesure sur **la vraie télé**,
qui a un GPU, se fait à la main : étape `effets-de-combat-carte` de la démo jouée à la main.

Résolutions de l'hôte (appel REST complet, règles et fiches comprises) : 0,7 à 1,5 s ; l'effet suit, sans jamais
retarder la réponse. Codex arrêté : effet générique reçu 1,1 s après le début de la résolution. Codex figé : effet
générique 2,15 s après la réponse de la résolution.

## Écarts et limites constatés

- **CA des personnages absente du contexte de règles** (rpg-characters). L'adaptateur « progression » des fiches ne
  calcule pas la classe d'armure (`armor_class_requires_choose_one_formula`). Une recette de monstre ou des dégâts avec
  jet d'attaque visant un personnage sont donc renvoyés au MJ (`gm_referral`, `insufficient_context`), sans effet. La
  recette contourne comme un MJ humain le ferait : un jet d'attaque (`attack_roll`) où l'hôte donne la CA, puis les
  dégâts qu'il décide. À traiter hors de ce CDC : tant que la CA manque, un monstre qui attaque un joueur ne montre ni
  son carreau, ni le coup manqué, ni le coup critique avant la décision du MJ.
- **Jets cachés d'une partie au MJ IA** : seul le MJ IA les lance (outil `hidden_roll`, IA-5) ; l'hôte ne peut que les
  révéler (409 `human_gm_required` sinon). La recette les fait donc lancer par l'arbitre.
- **Résolution et codex lent** (rpg-table, hors de ce CDC) : codex figé, la résolution a pris 16,1 s. La table relit au
  codex le profil de chaque PNJ de la carte (`sources.py`), un appel après l'autre, avec 5 s de délai chacun. L'effet,
  lui, n'attend que 2 s. Codex arrêté net, le refus est immédiat et la résolution reste sous 2 s.
- La démo de recette automatique (bibliothèque standard, sans WebSocket) ne voit pas `fx.played` : elle prouve un plan
  par le rejeu du MJ ; l'effet à l'écran se vérifie à la main et ici. Sa fiole de gaz n'est qu'un gabarit de zone, sans
  résolution : elle n'a pas d'effet ; ce sont l'attaque et l'état « empoisonné » qui s'animent.

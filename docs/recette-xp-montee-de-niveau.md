# Recette de l'XP et de la montée de niveau : XP de combat, absents, niveau 4, annulation, jalons

CDC « XP et montée de niveau » v1.0 (validé le 02/12/2026), lot 4 (YVE-182). La recette joue deux campagnes du « Phare
des Brumes » sur la vraie pile (`recette/support/stack.py`), sans service simulé : seul le Claude MJ est un client MCP de
test qui appelle les outils d'un vrai Claude, comme [la recette du Claude MJ](recette-claude-mj.md). Elle couvre les
critères 1 à 3 du §14 et les tests du §13. Le critère 4 est la revue indépendante ; la démo de recette a son passage `xp`
([demo-de-recette.md](demo-de-recette.md)).

Code : `recette/test_xp_montee_de_niveau.py`, un test par étape, dans l'ordre. Les lots 0 à 3 ont leurs propres tests
dans rpg-rules, rpg-hub, rpg-characters et rpg-gm-agents (`docs/character-experience.md` de rpg-characters) ; ici, tout
passe par les vrais services.

## Réglages propres à cette recette

| Élément | Dans la recette |
|---|---|
| Comptes | `admin` héberge et est le MJ humain ; le Claude de `carol` (co-MJ) mène la table ; `alice` (Elarion, magicien) et `dave` (Brunhild, guerrière) jouent ; `bob` (guerrier) a une place mais ne revient pas après la première séance. |
| Séances | La première séance (prise des places au salon) compte tout le monde présent ; la recette la ferme et en ouvre une autre où bob est absent. |
| Créatures vaincues | Combat : deux créatures de FP 9, dont la part mène au niveau 4 sans atteindre le 5 (seuils lus au moteur de règles). Séance où bob est exclu : deux créatures de FP 1. |
| Catalogue des fiches | 1.3.1 (`CHARACTERS_MECHANICS_VERSION`, comme `compose.yaml`) : une fiche 1.2.0 qui a joué ne peut pas monter de niveau. |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_0_univers…` | Univers du Phare des Brumes, naufrageur (bandit du SRD), Claude de carol activé. |
| `test_1_campagne_en_xp…` (critère 1) | Campagne en XP, PV lancés. Le Claude MJ termine un combat : l'XP est celle du moteur (`encounter-xp`), partagée par trois, **bob absent compris** ; « Tu peux monter de niveau » ; la fin de combat renvoyée ne paie pas deux fois ; un joueur ne voit pas la liste brute des présents. |
| `test_2_l_hote_exclut_les_absents…` | Pas de changement de réglage pendant une séance (409) ni par un joueur ; absents exclus, l'XP d'une rencontre (calculée par le moteur) de la séance suivante ne va qu'aux deux présents, 0 pour bob ; rejeu idempotent ; un joueur ne peut ni attribuer ni annuler ; l'annulation retire l'XP et reste au journal. |
| `test_3_dave_monte_aux_niveaux_2_et_3…` | L'assistant, pas à pas, sous-classe Champion au niveau 3 ; alice n'ouvre pas l'assistant de dave. |
| `test_3_au_niveau_4_un_choix_interdit…` (critère 3) | Dé de vie lancé une fois ; +3 en Force refusé par le moteur (`feat.increases.strength`, `out_of_range`) ; interruption puis reprise au don, même dé, retour en arrière sans relance ; fiche inchangée avant validation. |
| `test_3_dave_valide…` | Amélioration de caractéristique (+2 en Force), niveau 4. |
| `test_4_l_hote_annule…` (XP-12) | Un joueur ne peut pas annuler ; l'hôte annule, le niveau 4 redevient en attente, l'ancienne validation répond `level_up_cancelled`, dave refait la montée (+1 Force, +1 Constitution) avec le même dé ; `level_up_cancel` au journal de la fiche. |
| `test_5_campagne_en_jalons…` (critère 2) | Le Claude MJ propose un jalon, que seul l'hôte valide : tout le groupe, bob compris, peut monter ; un jalon rejeté ne donne rien ; l'XP de rencontre est refusée (`progression_mode`) ; alice monte au niveau 2. |

## Lancer

```
../rpg-table/.venv/bin/python -m pytest -q -s recette/test_xp_montee_de_niveau.py
```

La dernière ligne imprimée résume les chiffres : XP du combat, part, seuil du niveau 4, refus du moteur, dé de vie,
Force avant et après, statuts des jalons. Durée mesurée sur la pile locale : environ 2 minutes.

## Écarts trouvés par la recette

- Les fiches étaient créées avec le catalogue 1.2.0 (défaut de rpg-characters) : une fiche qui a joué ne pouvait plus
  monter de niveau (`legacy_state_progression`). `compose.yaml` et la pile de recette passent au catalogue 1.3.1 ; les
  fiches 1.2.0 déjà jouées restent dans ce cas ([7. Migration](deploiement/07-migration-production.md#transfert-de-données-vers-la-production)).
- Dans une campagne au MJ humain, le Claude co-MJ recevait `not_found` jusqu'à 5 minutes après le lancement de la partie
  (jeton machine de gm-agents en cache, émis avant que le hub ne lui accorde la campagne). Corrigé dans rpg-gm-agents.

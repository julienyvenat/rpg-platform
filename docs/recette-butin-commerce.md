# Recette du butin et du commerce : combat, partage avec conflit, identification, marchandage

CDC « Butin, inventaire de groupe et commerce » v1.0 (validé le 02/12/2026), lot 5 (YVE-210). La recette joue une partie
du « Phare des Brumes » au MJ IA sur la vraie pile de [la recette de la préparation](recette-preparation.md) : mêmes
services, mêmes données, même fournisseur factice réactif. Elle couvre les critères 1 à 4 du §14 et les tests du §13
(dé en cas de conflit, objets inconnus par rôle, encombrement, marchandage à difficulté cachée, journal). Le critère 5
est la revue indépendante ; la démo de recette a son passage `inventaire-de-groupe` ([demo-de-recette.md](demo-de-recette.md)).

Code : `recette/test_butin_commerce.py`, un test par étape, dans l'ordre du parcours. Les lots 0 à 4 ont leurs propres
tests dans rpg-rules, rpg-characters, rpg-codex, rpg-table et rpg-gm-agents (`docs/party-inventory.md` de
rpg-characters, `docs/loot.md` et `docs/market.md` de rpg-table) ; ici, tout passe par les vrais services, et chaque
écran écoute le vrai WebSocket.

## Réglages propres à cette recette

| Élément | Dans la recette |
|---|---|
| Comptes | `admin` héberge et mène, `alice` (Elarion, magicien) et `dave` (Brunhild, guerrière) jouent. |
| Écrans | Quatre écouteurs WebSocket : alice, dave, l'hôte (vue MJ) et la télé (vue `tv` de l'hôte, ce que voit le groupe). |
| Butin préparé (BU-8) | L'agent de préparation propose le butin du lieu de `scene/le-phare` ; la créatrice le corrige au Studio : 45 po, une épée longue du SRD, une potion et un anneau **inconnus** (propriétés marquées `…-SECRET…`), une caisse de lingots de 300 lb. |
| Marchand | « Forge du phare » : bouclier, dague et hachette du SRD (prix du moteur de règles), deux marchandises **cachées** (dont une marquée `RESERVE-SECRETE`), difficulté de marchandage 2. L'hôte le note dans la version de la campagne (voir Écarts). |
| Réponses écrites d'avance | `support/gm_agents.py` (`op: script`) : le narrateur du MJ IA appelle `give_prepared_loot` à la fouille, comme le ferait un vrai modèle. |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_0_le_butin_propose…` (BU-8) | L'agent de préparation (`rpg-gm-agents prepare`) propose un butin pour le lieu de la scène ; la créatrice le corrige (`PATCH …/prepared/{id}`), il est marqué corrigé. |
| `test_0_partie_au_mj_ia…` | Partie au MJ IA lancée depuis le hub, deux prétirés, quatre écrans branchés. |
| `test_1_combat_puis…` (critère 1) | Carte, pions, initiative ; dave abat le naufrageur, le combat se termine. À la fouille, le narrateur du MJ IA donne le butin préparé : il devient **trouvé** dans rpg-characters (`source_ref` = l'élément du codex) et visible des joueurs. |
| `test_1_le_butin_se_partage…` (critère 1, BU-4 à BU-6, §13) | L'hôte ouvre le partage : il s'affiche sur les quatre écrans. alice et dave réclament l'anneau ; alice la potion, dave l'épée ; personne la caisse. Trois gestes chacun (réclamations, « J'ai fini ») : le partage se fait seul. Un d20 par réclamant, le plus haut l'emporte, un seul gagnant ; les dés sont au journal de la partie, publics, avec le nom des personnages. Chaque objet existe une seule fois, chez son gagnant ; la caisse au sac commun ; les 45 po dans la caisse. Un renvoi du partage (coupure) ne rejoue rien. Moins d'une minute (§7). |
| `test_2_sac_commun_et_caisse…` (critère 2, BU-1) | Les deux joueurs voient le même sac commun et la même caisse. |
| `test_2_le_poids…` (critère 2, BU-10, BU-11, §13) | alice prend la caisse de lingots : avertissement (`warning`, `after_status: over_capacity`), rien ne bouge. Confirmé : 300,5 lb pour 225 de capacité (Force 15, moteur de règles), Vitesse plafonnée à 5 pieds. La caisse retourne au sac. |
| `test_3_les_proprietes…` (critère 3, BU-12, par rôle) | Ni la vue d'inventaire des joueurs, ni aucun événement reçu par alice, dave ou la télé ne contient les propriétés de l'anneau ou de la potion ; l'objet inconnu n'a ni `properties` ni `ref`. Le MJ les voit. |
| `test_3_identifie_par_arcanes…` (critère 3, BU-13) | Le gagnant de l'anneau l'identifie par un test d'Arcanes : la réponse demande le dé sans montrer le DD ; dé envoyé, l'anneau est identifié. Ses propriétés sont alors visibles des deux joueurs, avec qui l'a identifié et comment. |
| `test_4_le_marchand…` (critère 4, BU-15, BU-16, par rôle) | Le marchand de la scène est proposé à l'hôte (`candidates`, 403 pour un joueur), l'étal s'ouvre. Le MJ voit la difficulté et les deux marchandises cachées ; joueurs et télé reçoivent l'étal sans difficulté ni stock caché. Noms et prix du moteur de règles, en français : Bouclier 10 po, Dague 2 po, Hachette 5 po. |
| `test_4_un_marchandage…` (critère 4, BU-17, §13) | Persuasion, une tentative par personnage et par objet, jusqu'à une réussite : un échec ne change pas le prix ; la réussite baisse le prix de 10 %. Aucune réponse ne contient la difficulté. Une deuxième tentative sur le même objet : 409 `market_already_haggled`. |
| `test_4_achat…` (critère 4, BU-16, §7) | Achat sur la bourse du personnage, au prix marchandé ; renvoyé à l'identique (coupure) : payé et reçu une seule fois. L'autre joueur paie avec la caisse commune, au prix de l'étal. |
| `test_4_vente…` (critère 4, BU-18, BU-19) | L'épée longue est rachetée 7 po 5 pa (moitié de 15 po) ; la bourse de dave les reçoit, l'épée quitte l'inventaire. La potion inconnue n'a pas de prix de rachat (409 à la vente) jusqu'à ce que le marchand en propose un ; il refuse la caisse de lingots et sort sa lame runique, que les joueurs voient alors, sans l'autre marchandise cachée. |
| `test_4_un_etal_sans_stock…` (BU-15) | Une échoppe de village sans stock préparé : stock et prix générés par le moteur de règles (graine). |
| `test_5_le_journal…` (BU-2, §13) | Le journal lu par alice retrace partage, prise, achat, vente et identification, avec le rôle de l'auteur, la date, le personnage et l'objet. |
| `test_5_rien_de_cache…` (§7, par rôle) | Sur toute la partie, aucun événement reçu par alice, dave ou la télé ne contient la potion inconnue, la marchandise cachée (nom ou description) ou `haggle_dc`. |

## Lancer la recette

`scripts/recette-preparation.sh` joue toutes les recettes du dossier `recette/`. Pour celle-ci seule :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_butin_commerce.py   # ~2 à 4 min
```

Les tests forment un seul parcours : ne jamais en lancer un seul avec `-k`.

## Résultat (13/12/2026, `main` de chaque dépôt, plus le correctif de rpg-table ci-dessous)

`15 passed in 190.54s`. Partage du butin en 10,2 s, trois gestes par joueur. Marchandage : dave réussit sur le
bouclier (10 po → 9 po). Journal : `loot_found`, `loot_shared`, `move`, `identify`, `buy`, `sell`, tous exigés par le
test.

## Écarts et limites constatés

- **Nom anglais d'un objet acheté** (rpg-table, corrigé par la PR « l'achat demande à rpg-characters la langue de
  l'étal ») : l'étal affichait « Bouclier », l'inventaire recevait « Shield » dans une partie en français. La table
  n'envoyait pas la langue à `POST …/inventory/trades` ; elle passe désormais celle de l'étal.
- **Pas de marchand préparé au Studio** (rpg-codex, rpg-gm-agents) : un élément `merchant` ne s'écrit que par l'agent
  de préparation, qui n'en propose jamais, ou en partie (`add_improvised_element`, version de la campagne). La recette
  passe par cette seconde voie, que la table lit comme un marchand préparé. BU-15 (« préparés dans le scénario ») reste
  à outiller côté créatrice.
- **Le MJ IA ne joue pas encore le marchand** (rpg-gm-agents) : rpg-table expose `open_market_stall`, `answer_market`…
  au MCP, mais aucun rôle du MJ IA ni la passerelle Claude ne les reçoit. Sur une partie au MJ IA, c'est l'hôte qui
  ouvre l'étal et répond (BU-19).
- Les dés de réclamation et le marchandage sont tirés par la table : la recette ne fixe pas leur valeur. Elle vérifie
  le gagnant d'après les dés tirés, et marchande jusqu'à une réussite (difficulté 2, Charisme 8 des prétirés).
- La télé (vue `tv`) ne fait que regarder : ses commandes sont refusées par rpg-table (tests de `test_loot.py` et
  `test_market.py`), non rejouées ici.

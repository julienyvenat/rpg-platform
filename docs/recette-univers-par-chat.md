# Recette « Créer un univers par chat » : « Les Îles de Sel »

CDC « Créer un univers par chat » v1.0 (validé le 27/11/2026), lot 9 : un univers complet créé avec Claude, enrichi,
puis joué. La recette a deux parties :

1. **Automatique** (`recette/test_univers_par_chat.py`). Elle tourne sur la vraie pile. Les Claude sont simulés par des
   clients MCP de test qui appellent les mêmes outils qu'un vrai Claude (CDC §13). Elle couvre les critères 1 à 6 du §14
   et le 7 en partie : l'univers en texte seul est créé, mais la partie qui doit signaler l'absence de règles ne peut
   pas démarrer (écart ouvert, voir plus bas).
2. **Manuelle** (guide ci-dessous). Un vrai Claude, avec le compte d'un membre, crée et enrichit un univers en
   discutant, sans ouvrir de formulaire (critère 1, et « puis avec un vrai Claude » du §13).

Le critère 8 est la revue indépendante.

## 1. Recette automatique

### Lancer

```bash
RECETTE_ROOT=<dossier des dépôts rpg-*> <python avec pytest, httpx et websockets> -m pytest -q -s -rs -rx \
  -p no:cacheprovider recette/test_univers_par_chat.py
```

Comptez environ 3 minutes. La pile et ses venvs sont ceux de `docs/recette-preparation.md`.

### Ce qui est réel, ce qui est simulé

Sept services réels tournent chacun dans son processus (`recette/support/`) : hub, rules, characters, codex, media,
table et gm-agents.

- Les Claude présentent de **vrais jetons personnels**, créés depuis le profil du hub et vérifiés à chaque appel.
- L'IA intégrée au Studio passe par la vraie route du codex (`POST /universes/{slug}/assistant`) et par la vraie boucle
  de gm-agents. Seul le fournisseur du membre est remplacé par un script (commande `studio_script` de
  `support/gm_agents.py`). La commande `studio_keys` vérifie que la clé reçue est bien celle du membre.
- Le MJ IA, les portraits, les voix, les images et la préparation utilisent les fournisseurs factices de gm-agents et
  de media (`fake-image`, `fake-speech`, banque de sons réelle).

| Rôle | Membre |
|---|---|
| Créateur de l'univers, hôte de la partie | `bob` (son Claude) |
| Co-créatrice invitée | `carol` (son Claude, puis l'IA du Studio avec sa clé) |
| Membre non invitée, puis joueuse | `alice` |

### Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_1` (critère 1) | Bob connecte son Claude. Claude lit le guide de la passerelle (système de règles avant l'histoire) et liste les éditions. Il écrit l'univers étape par étape : cadre, histoire, géographie (3 lieux), peuple, faction, PNJ, scénario (acte et 2 scènes). À chaque étape, l'avancement du guide la marque faite et le bilan est relu. Les manques suivent la création : « Port-Sel n'a aucun PNJ » apparaît, puis disparaît. Toutes les étapes sont faites. La provenance du PNJ est « ai », par bob, dans sa conversation. |
| `test_2` (critère 2) | Le tableau de bord du Studio (REST) et celui du chat (MCP) ont la même empreinte, le même résumé, la même durée, la même complexité, le même niveau et les mêmes manques. |
| `test_3` (critère 3) | La liste de tâches contient portraits, voix, images de lieux et scènes. « Lancer » les met en file. Les agents `identities` et `prepare` les traitent toutes jusqu'à `ready`. |
| `test_4` (critère 4) | Bob corrige Maîtresse Ondine à la main. Claude la réécrit : sa version attend en avant / après, la fiche ne change pas. Bob confirme, la nouvelle version s'applique. |
| `test_5` (critère 5) | Bob invite carol depuis son profil, carol accepte. Son Claude ajoute la guilde des voleurs de la capitale, son PNJ et leurs liens. L'IA du Studio, avec la clé de carol, ajoute un objet ; l'écriture est notée dans la conversation du Studio. Le Claude d'alice, non invitée, ne peut rien écrire. La route du Studio lui est refusée, et même en appelant gm-agents directement avec son jeton, son IA n'écrit rien (le codex refuse). |
| `test_6` (critère 6) | Le manque « aucune carte » est signalé. Claude importe une carte PNG (carte du monde, deux lieux placés) et une scène Foundry VTT, dont la note « Tour du Guet » place le lieu du même nom. Il déplace Port-Sel. Les manques de carte disparaissent. |
| `test_7` (critère 7) | Claude voit l'édition « texte seul » et crée « Les Étoiles mortes » en texte seul, système déclaré « Starfinder ». |
| `test_7_bis` (critère 7) | **xfail, écart ouvert** : voir ci-dessous. |
| `test_8` (« puis joué ») | Bob lance « Le sel volé » au hub avec le MJ IA, alice s'assoit. Les deux scènes écrites par Claude sont au programme. La scène préparée se lance aussitôt. Alice parle à Maîtresse Ondine et le MJ IA lui répond. |

### Écarts trouvés par la recette

- **Corrigés dans les PR du lot :**
  - le profil créateur n'exposait pas le bilan, la liste de tâches, l'avant / après ni l'annulation (rpg-gm-agents) ;
  - le tableau de bord ne signalait jamais l'absence de carte (rpg-codex, `universe.no_map` et `location.no_map`) ;
  - aucun agent ne traitait les tâches `location_image` (rpg-gm-agents, agent `identities`) ;
  - le client `codex` du hub de recette n'avait pas `media:generate`.
- **Ouvert, texte seul** (`test_7_bis`, xfail strict). rpg-rules n'a pas de mécanique de personnage pour l'édition
  `text-only` (404). Le hub ne peut donc créer aucun prêt-à-jouer, aucun joueur ne s'assoit, et la partie ne démarre pas
  (`no_ready_player`). Le signalement de la table (renvoi au MJ `rules_absent`) est couvert par les tests de rpg-table
  avec le vrai hub, mais pas de bout en bout. Le test passera en « XPASS » (donc en échec) dès que ce sera réglé : il
  faudra alors retirer le marqueur.
- **Hors recette locale.** La génération de carte (`creator_generate_map`) passe par le modèle d'image d'OpenRouter de
  rpg-media. Sans réseau, la recette s'en tient aux imports PNG et Foundry, ce que le critère 6 admet (« générée ou
  importée »).

## 2. Recette manuelle avec un vrai Claude

Il faut le compte Claude d'un membre (claude.ai ou Claude Desktop) et la plateforme déployée avec les PR du lot 7.

1. **Connecter Claude (une seule fois).** Sur son profil du hub, le membre active « Claude » et ajoute le connecteur
   `https://gm-agents.<domaine>/claude/mcp` dans Claude (Paramètres → Connecteurs), comme pour Claude MJ.
2. **Créer.** Dans une nouvelle conversation : « Je veux créer un univers ». Vérifier que :
   - Claude lit le guide (`creator_get_guide`) ;
   - il demande le système de règles dès le début ;
   - il pose les questions étape par étape ;
   - il écrit chaque élément sans faire remplir de formulaire ;
   - il donne le bilan (« environ N h de partie, complexité … ») et les manques après chaque étape.
3. **Contrôler dans le Studio.** Dans `https://codex.<domaine>/studio`, l'onglet « Tableau de bord » doit afficher le
   même résumé et les mêmes manques que Claude.
4. **Enrichir.** « Ajoute une guilde de voleurs dans la capitale. » Puis corriger un PNJ à la main dans le Studio et
   demander à Claude de le réécrire : la modification doit attendre dans « À confirmer ».
5. **Carte.** Donner à Claude une image PNG (ou un export de scène Foundry VTT) et lui demander d'y placer les lieux.
6. **IA du Studio (facultatif).** Dans l'onglet « Assistant IA », coller une clé OpenRouter du membre et demander un
   ajout. L'écriture doit apparaître dans le plan de l'univers, et « Annuler les écritures de cette conversation » doit
   la défaire.
7. **Jouer.** Lancer une partie au hub sur cet univers, avec le MJ IA, et jouer une scène.

Noter dans la tâche : la durée de la conversation, le nombre d'éléments créés, les écarts entre le bilan du chat et
celui du Studio (il ne doit y en avoir aucun), et les refus de validation que Claude a corrigés seul.

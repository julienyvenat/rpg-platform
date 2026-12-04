# Démo de recette

CDC « Parcours jusqu'à la première séance et démo de recette » (v1.0), lot 0. La démo « Le Phare des Brumes » est la
recette de référence de chaque nouvelle version en préprod (PRS-11) : environ 30 minutes, quatre personnages prêts, MJ
IA, une fonctionnalité livrée par passage.

| Quoi | Où |
|---|---|
| Univers, scénario, passages (fonctionnalité, CDC d'origine, activé ou non), personnages prêts | rpg-codex, `rpg_codex/demo/phare-des-brumes.json`, servi par `GET /api/v1/demo` ; voir `docs/demo.md` du codex |
| Création d'un personnage prêt depuis son profil | rpg-characters, `POST /api/v1/characters/pregen` |
| Liste de contrôle | ici, `recette/demo/liste-de-controle.json` |
| Mise en place en préprod | `preprod seed` (univers des deux parties de démo, mis à jour à chaque `seed`), `preprod verify` (couverture de la liste) |

## Liste de contrôle

Une étape par comportement attendu, lisible par un humain et vérifiable par l'agent de recette (PRS-13) :

```json
{"id": "porte-jet-cache", "passage": "porte", "service": "table",
 "expected": {"fr": "Ouvrir la porte déclenche un jet du joueur contre une difficulté cachée…", "en": "…"}}
```

- `passage` : identifiant d'un passage du paquet de démo du codex ; l'étape ne compte que si ce passage est activé.
- `service` : où se voit le résultat (`hub`, `codex`, `characters`, `table`, `gm-agents`, `rules`, `media`).
- `expected` : ce qui doit se passer, en français et en anglais. On vérifie le résultat, pas le texte exact de l'IA.

Le CDC d'origine d'une étape est celui de son passage (`passages[].cdc` du paquet de démo) : il n'est pas recopié ici.
`preprod verify` échoue si un passage activé de la démo n'a aucune étape, si une étape vise un passage inconnu, ou si le
codex déployé ne sert pas la démo.

## Mise en place avant de jouer

Le paquet de démo ne contient que des fiches. Trois étapes demandent une mise en place faite une fois par partie de
démo, à la main par le MJ ou l'hôte (puis par l'agent de recette au lot 1) :

- `arrivee-ambiance` : préparer le scénario (préparation en amont : scènes préparées, musique de la banque de sons) ;
- `taverne-pnj-voix` : confirmer dans le Studio le portrait et la voix de Corentin proposés par l'architecte ;
- `sentier-brouillard`, `combat-zone` : poser la carte du sentier (brouillard activé) et la battlemap de l'embuscade.

Le paquet est lisible par tout utilisateur connecté (`GET /api/v1/demo`), secrets MJ compris : un joueur qui
l'appelle connaît le DD de la porte. C'est assumé pour une démo fictive ; l'écran de jeu, lui, ne montre jamais le DD.

## Jouer la démo à la main (en attendant le lot 1)

Après `preprod seed`, se connecter au hub de la préprod avec `preprod-hote` (partie au MJ IA) ou `preprod-mj` (MJ humain)
et un à trois comptes `preprod-joueur*`, choisir un personnage prêt, jouer les scènes dans l'ordre et cocher les étapes
de la liste des passages activés. Un débutant seul la joue aussi en deux clics, sans clé : « Essayer une démo » sur
l'accueil du hub, puis un personnage prêt (étapes `arrivee-deux-clics` et `arrivee-faux-fournisseur`, partie hébergée par
le compte système `@demo` du hub, mise en place ci-dessus non faite). Joueurs simulés, exécution automatique par l'agent de recette et résultats dans le
rapport de mise en production : lot 1.

## Ajouter un passage (PRS-14)

Une tâche n'est terminée que lorsque la démo est à jour : passage dans le paquet du codex (ou `enabled` passé à `true`),
puis ses étapes ici, dans la même livraison. Sinon, le CDC l'indique « sans objet » avec une raison. Détails et durées :
`docs/demo.md` du codex.

La recette Claude (`scripts/recette-claude.py`) sème encore l'ancien fichier `recette/phare-des-brumes.json` ; toutes
ses fiches existent dans la démo du codex, qu'elle ne réécrit donc jamais. Elle passera sur la démo au lot 1 (PRS-15).

# Recette des fournisseurs d'IA en production

CDC « Fournisseurs d'IA en production », lot 7 (§13 et §14). `scripts/recette-fournisseurs.py` vérifie de bout en bout,
sur la préprod, ce que les lots 0 à 6 ont livré : les clés des membres, le choix du fournisseur par l'hôte, les accords,
les plafonds, la relève, le passage au MJ humain, la transparence pour les joueurs et le refus de démarrer en production.

**Jamais la clé d'un vrai membre** : la seule clé utilisée est la clé Claude API de **test** (crédit de test de la
préprod, secret `claude_api_preprod` de l'Agent de recette). Les comptes de test l'enregistrent comme « leur » clé le
temps de la recette, puis elle est supprimée, même en cas d'échec.

## Lancer

| Où | Commande | Clé |
|---|---|---|
| Préprod (Agent de recette, commande restreinte) | `… \| ssh … recette-fournisseurs 0.04`, en arrière-plan, puis `ssh … recette-fournisseurs-suivi <exécution>` ([`deploiement/agents/acces.md`](deploiement/agents/acces.md)) | entrée standard |
| Préprod (Julien, sur le NAS) | `… \| scripts/platform.sh -p rpgplat-preprod recette-fournisseurs 0.04` | entrée standard |
| Pile locale, vrai Claude | `printf '%s\n' "$CLE" \| <python de la recette> scripts/recette-fournisseurs.py local 0.04 --out <dossier>` | entrée standard |
| Pile locale, sans clé | `<python de la recette> scripts/recette-fournisseurs.py local 0.01 --simule --out <dossier>` | aucune |

L'argument est le **plafond par séance** de l'hôte, en dollars (1 $ au plus) : assez bas pour être atteint en quelques
tours. Le joueur 1 reçoit le même plafond ; la recette dépense donc au plus deux fois ce montant. Elle compte dans
l'historique de la recette Claude API (`historique.jsonl`, 20 $ par jour au plus, mêmes règles que
[`recette-claude-api.md`](recette-claude-api.md)).

- Claude Haiku 5.5 : environ 0,002 $ par tour, la réservation d'un appel monte à 0,005 $ → plafond **0,04 $**.
- `--simule` : l'appel au modèle est fait par le faux fournisseur réactif, bien moins cher, mais une réservation va
  jusqu'à 0,002 $ → plafond **0,01 $**. Pour que l'alerte à 80 % arrive avant le refus du plafond, ce dernier doit valoir
  au moins 5 réservations.

La pile locale est celle de [`recette-preparation.md`](recette-preparation.md) (`recette/support/stack.py`), avec une
clé maître jetable commune au hub et à gm-agents et `LLM_PROVIDER=none` comme en production. Avec `--simule`, « Tester »
et l'appel au modèle avec la clé déchiffrée du membre sont simulés ; tout le reste (réservations sous les plafonds,
rapprochement, relève, MJ humain, annonces) est le code de production.

## Prérequis en préprod

- La clé maître des clés des membres existe (`provider-key/{hub,media,gm-agents}/master.key`,
  [`deploiement/04-secrets.md`](deploiement/04-secrets.md)) et `deploy/preprod/agent/install.sh` a été relancé pour la
  copier sous `/var/lib/rpg-preprod/binds/provider-key/`. Sans elle, le contrôle `cle-maitre` échoue aussitôt.
- Les comptes de test existent (`preprod seed`) ; la recette utilise `preprod-hote`, `preprod-joueur1` et `2`.
- gm-agents joue avec au moins `MAX_TOKENS_PER_TURN=150000` et `MAX_TOKENS_PER_SESSION=5000000` (défauts de
  `compose.yaml` et `.env.example`). Un `.env` créé avant ces valeurs garde les anciennes (60 000 et 1 500 000) : la
  recette refuse alors de démarrer (code 2, avant la clé de test) et nomme les valeurs à écrire. À 60 000 jetons, un test
  de compétence avec jet caché finit `budget_exceeded`, que le joueur voit comme une erreur `rate_limited` (YVE-313).
  Même relèvement dans `.env.production` pour les parties jouées avec la clé Claude d'un membre ; les plafonds de jetons
  sont fixés à la création d'une séance (une séance déjà ouverte garde les anciens).

## Contrôles

Chaque contrôle est noté « réussi » ou « ÉCHEC » dans `<dossier>/recette-fournisseurs-<date>.md` et `.json` (préprod :
`$PREPROD/.local/recettes-claude/`). Code 0 : tous réussis ; 1 : au moins un échec ; 2 : refus avant toute action.

| Critère (§14) | Contrôles |
|---|---|
| 1. Clé enregistrée, testée, supprimée, jamais réaffichée | `cle-maitre`, `tester-cle-refusee` (clé invalide), `supprimer-cle`, `tester-cle-valide-*`, `cle-jamais-reaffichee-*` (4 derniers caractères seulement), `cle-supprimee-en-fin-*` (clé de test retirée et relue absente à la fin, même après un échec) |
| 2. Partie créée, MJ IA avec le fournisseur du membre qui a accepté | `pas-de-demarrage-sans-accord` (409), `demande-acceptee-*`, `salon-hote-pret`, `mj-ia-connecte` |
| 3. Plafonds respectés, alerte à 80 % au seul payeur | `alerte-80-pour-le-payeur` (80 et 100 chez l'hôte), `pas-d-alerte-*` (joueurs) ; alertes et coût lus pour la séance de la recette seulement (les comptes de test gardent les précédentes) |
| 4. Plafond atteint ou accord retiré : relève, puis MJ humain, sans blocage | `releve-cle-annoncee` (« le MJ IA continue avec la clé de … », sans montant), `tour-termine-a-la-releve`, `tour-avec-la-cle-du-joueur1`, `accord-retire`, `mj-humain-apres-retrait` (l'hôte reprend la main, message guidé), `aucune-erreur-pour-les-joueurs` (aucun `agent.error`, aucun tour qui n'aboutit pas hors passage de main) |
| 5. Les joueurs voient le fournisseur et le destinataire | `salon-fournisseur-visible-*` (modèle, membre, `anthropic`, aucun montant) |
| §13 Aucune clé dans les réponses ni les journaux | `aucune-cle-dans-les-reponses` (toutes les réponses reçues), `aucune-cle-dans-les-journaux` (journaux des 7 services : fichiers de la pile, `docker logs` en préprod) |
| §13 Refus de démarrer en production | `production-refusee-*` (`platform.sh up` d'une production : faux fournisseur, clé Claude API de préprod, fournisseur du serveur → code 2 avant docker) et `gm-agents-refuse-*` (le service lui-même) |

« Crédit épuisé » ne se provoque pas avec une clé de test réelle : il est couvert par les tests de rpg-hub
(`tests/test_ai_providers.py`). Le parcours navigateur du §13 (enregistrer une clé, créer une partie, accepter la
demande, voir le fournisseur dans le salon) est couvert par `rpg-hub/tests/test_ai_providers_browser.py` et
`rpg-table/tests/test_provider_relief_browser.py` (fournisseur dans le salon, relève annoncée).

Le **coût mesuré** est celui que chaque payeur voit sur sa page « Mes fournisseurs d'IA » : coût estimé par le hub
d'après l'usage renvoyé par Anthropic (tarifs publics), appels et jetons par séance.

## Démo de recette (PRS-14)

Sans objet : la partie de démo tourne avec le faux fournisseur, sans clé de membre, donc sans choix de fournisseur ni
relève. Cette recette en est le pendant, lancée par l'Agent de recette quand un passage le demande (« Recette Claude
API : fournisseurs, plafond 0.04 $ », avec un point décimal comme l'exige la commande restreinte).

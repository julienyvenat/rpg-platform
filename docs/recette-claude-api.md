# Recette Claude API de la partie de démo

CDC « Claude API pour les tests et la préprod » (v1.0, 01/12/2026), lots 5 et 6. Le crédit Claude API de Julien
(100 $ par mois) sert **uniquement aux tests et à la préprod** (CA-1). Les tests quotidiens et l'intégration continue
utilisent toujours le faux fournisseur réactif (CA-18) : cette recette ne se lance que **sur demande** (CA-19) ou par la
**recette hebdomadaire** (CA-20).

## Ce que fait la recette

`scripts/recette-claude.py` joue « Le Phare des Brumes » de bout en bout avec le MJ IA de rpg-gm-agents sur Claude :

1. l'hôte lance une partie au MJ IA depuis le hub ; deux joueurs la rejoignent avec les personnages prêts à jouer
   (Elarion, magicien ; Brunhild, guerrière) ;
2. ils jouent douze actions, du quai au phare jusqu'à la lanterne rallumée (`ACTIONS` dans le script) : routeur,
   arbitre (règles, jets), narrateur et monteur de scène travaillent comme en partie ;
3. l'hôte clôt la séance ; la mémoire de campagne fait son passage de fin de séance (relevé, résumés, pistes) ;
4. le coût réel est lu dans le suivi de gm-agents (`rpg-gm-agents costs --run <test> --json`).

Les plafonds du lot 3 s'appliquent : au plafond du lancement (ou du jour, ou du mois), ou si l'API tombe, gm-agents
bascule sur le faux fournisseur réactif et la partie continue ; les bascules apparaissent dans le résultat.

Plafonds de séance du service pendant la recette : coût d'une séance = plafond du lancement, coût d'un tour = un
dixième, **150 000 jetons par tour** (comme `compose.yaml` depuis YVE-313). Les relectures du cache comptent dans les jetons d'un
tour : la boucle d'outils de l'arbitre relit environ 12 000 jetons par étape, et un test de compétence avec jet caché
dépassait 60 000 jetons (tour refusé `budget_exceeded`, en Haiku comme en Sonnet, pour moins d'un centime). Un `.env`
créé avant YVE-313 garde 60 000 jetons par tour et 1 500 000 par séance : les relever à 150 000 et 5 000 000.

| Modèle | Usage | Plafond par lancement |
|---|---|---|
| `haiku` (Claude Haiku 5.5) | essais courants, vérification après une évolution du MJ IA | 2 $ au plus (CA-5) |
| `sonnet` (Claude Sonnet 5.5) | recette de qualité, recette hebdomadaire | 10 $ au plus (CA-6) |

Le script refuse (code 2, avant toute action) un autre modèle, un plafond plus haut, ou un lancement qui, ajouté aux
recettes du jour (UTC) de l'historique, dépasserait **20 $** (CA-7).

## Lancer

La clé Claude API arrive **sur l'entrée standard**, jamais en argument, dans un fichier, une variable persistante ou un
journal. Le modèle et le plafond sont donnés à chaque lancement.

**En préprod** (Agent de recette, par la commande restreinte `recette-claude <modèle> <plafond>` du NAS, qui appelle sa
copie de `scripts/platform.sh` ; voir [deploiement/agents/acces.md](deploiement/agents/acces.md#clé-claude-api)) :

```bash
… | scripts/platform.sh -p rpgplat-preprod recette-claude sonnet 10
```

gm-agents est recréé avec la clé et [`deploy/preprod/recette-claude.yaml`](../deploy/preprod/recette-claude.yaml)
(fournisseur `anthropic`, mode « gratuit seul » levé, modèle, tarifs, plafonds, test `LLM_COST_RUN`), la partie est jouée avec les comptes
`preprod-hote`, `preprod-joueur1` et `preprod-joueur2` dans l'univers `cote-des-brumes-ia`, puis gm-agents est recréé
**sans** la clé, même si la recette échoue. Pendant la recette, toute partie au MJ IA de la préprod passe par Claude.

**Sur la pile de recette locale** (sept vrais services, [recette-preparation.md](recette-preparation.md)), tant que la
préprod n'est pas installée, ou pour un essai hors préprod demandé par une tâche :

```bash
printf '%s\n' "$CLE" | RECETTE_CLAUDE_DIR=<dossier> <python de la recette> scripts/recette-claude.py local haiku 2
```

Le Python de la recette est celui de `recette-preparation.sh` (httpx, websockets). Les variables `ANTHROPIC_*` de
l'environnement (par exemple les en-têtes d'une session Claude Code) sont retirées avant de démarrer la pile.

Durée : 5 à 10 minutes. Code de sortie : 0 si les douze tours sont terminés, 1 si un tour a échoué ou si la recette
s'est interrompue (la pile locale est alors conservée dans le dossier des résultats pour lire ses journaux), 2 si le
lancement est refusé.

## Résultats et suivi dans le temps

Dossier des résultats : `--out`, sinon `RECETTE_CLAUDE_DIR`, sinon `.local/recettes-claude/` (hors git ; en préprod :
`$PREPROD/.local/recettes-claude/`). Pour chaque test `recette-claude-<modèle>-<AAAAMMJJTHHMMSSZ>` :

- `<test>.md` : coût réel, jetons (entrée, sortie, cache lu et écrit), **coût par agent**, bascules, **reste du budget du
  mois**, mesures de qualité et transcription vue par un joueur ;
- `<test>.json` : les mêmes données, avec les commits des dépôts joués ;
- une ligne dans `historique.jsonl` (date, modèle, plafond, coût, reste du mois, bascules, mesures de qualité) : c'est
  la courbe de qualité et de coût du MJ IA dans le temps, et la base du contrôle des 20 $ par jour. La ligne est écrite
  dès le lancement avec le plafond pour coût (`provisional`), puis remplacée par le coût mesuré : une recette
  interrompue compte donc pour son plafond dans le total du jour.

Mesures de qualité : tours terminés, tours sans narration, durée moyenne et maximale d'un tour, volume narré, phrases
« MJ seul » des fiches recopiées telles quelles à l'écran d'un joueur, passage de fin de séance de la mémoire. La
transcription sert à la relecture humaine du ton et de la cohérence.

Reste du budget du mois : en préprod, celui du suivi de gm-agents (toutes les dépenses Claude de la préprod) ; sur la
pile locale, dont la base est jetable, 100 $ moins les recettes du mois de l'historique.

## Recette hebdomadaire (CA-20)

Une routine Paperclip, « Recette Claude API hebdomadaire (Sonnet, partie de démo) », crée chaque lundi à 6 h (Paris) une
tâche de recette Sonnet, plafond 10 $. Tant que la préprod et l'Agent de recette ne sont pas en place (CDC « Agents de
déploiement »), l'Ingénieur JDR la lance sur la pile locale et joint le résultat à la tâche ; ensuite, la routine passe
à l'Agent de recette, qui la lance en préprod comme ci-dessus.

## Première recette mesurée (lot 6, 02/12/2026)

Partie de démo jouée de bout en bout **sur la pile de recette locale** (sept vrais services, données de test, commits
`origin/main` du 02/12) : la préprod n'était pas encore installée (CDC « Documentation de déploiement » et « Agents de
déploiement » en cours). Douze tours, puis clôture de la séance et passage de fin de séance de la mémoire.

| | Claude Haiku 5.5 | Claude Sonnet 5.5 |
|---|---|---|
| Test | `recette-claude-haiku-20261202T144221Z` | `recette-claude-sonnet-20261202T144634Z` |
| **Coût réel** | **0,024 $** | **0,458 $** |
| Appels | 56 | 58 |
| Jetons entrée / sortie | 32 077 / 17 209 | 42 091 / 12 668 |
| Cache lu / écrit | 361 490 / 65 863 | 374 032 / 68 844 |
| Tours terminés, bascules | 12/12, aucune | 12/12, aucune |
| Durée d'un tour (moyenne, max) | 15,7 s, 31,1 s | 16,9 s, 35,3 s |
| Texte narré | 4 581 caractères | 6 910 caractères |
| Phrases « MJ seul » recopiées | 0 | 0 |

Coût par agent (Sonnet) : arbitre 0,196 $ (22 appels), narrateur 0,177 $ (19), mémoire 0,056 $ (5), routeur 0,029 $
(12). En Haiku : arbitre 0,010 $, narrateur 0,010 $, mémoire 0,002 $, routeur 0,001 $.

Le cache sert l'essentiel : près de 80 % des jetons d’entrée sont relus du cache, à un dixième du prix. Rapporté aux
100 tours d'une partie complète de l'estimation du CDC (§17) : **environ 0,20 $ en Haiku** (estimation : moins de 1 $) et
**environ 3,80 $ en Sonnet** (estimation : 4 à 6 $ avec cache). La recette hebdomadaire Sonnet coûte donc environ
0,50 $, soit 2 $ par mois sur les 100 $.

Deux défauts trouvés et corrigés en route : la recette ne renouvelait pas la présence des joueurs (le hub les retire
d'une séance après 90 s, comme un navigateur fermé) ; le plafond de 60 000 jetons par tour arrêtait un test de
compétence avec jet caché (ci-dessus). Un défaut produit reste ouvert (YVE-167) : quand un tour échoue en cours de flux,
gm-agents coupe le flux sans son événement d'erreur et la table laisse l'action « incertaine ».

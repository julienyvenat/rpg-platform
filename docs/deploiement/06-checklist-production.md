# 6. Checklist avant production

La checklist se passe **sur la préprod** à jour ([5. Mise en préprod](05-mise-en-preprod.md)), dans `$PREPROD`, par un
agent ou par Julien (DOC-9). Chaque case a une commande et un résultat attendu. Une case non cochée = pas de proposition
de mise en production : on corrige, on redéploie la préprod, on reprend la checklist au début.

Le résultat de chaque case est recopié dans le [rapport de mise en production](modele-rapport-production.md), remis à
Julien. **Julien seul décide et déclenche la production** (DOC-20).

## Avant de commencer

0. **Versions** : noter le commit de chaque dépôt déployé en préprod :
   ```bash
   echo "rpg-platform $(git rev-parse --short HEAD)"; for d in rpg-*/; do echo "${d%/} $(git -C $d rev-parse --short HEAD)"; done
   ```
   Attendu : huit lignes `<dépôt> <commit>`, recopiées dans le rapport (ce sont les commits à mettre en production).
   Comparer aux commits de la production (`git -C <dossier de production>/<dépôt> rev-parse --short HEAD`) pour lister
   les dépôts qui changent.

## Les cases

1. **Documentation à jour** (DOC-23 à DOC-25) :
   `python3 scripts/check-deploiement-doc.py` → `documentation de déploiement à jour`, code 0.
   Et pour chaque tâche livrée depuis la dernière production qui ajoute un service, un secret ou une migration : son
   commit touche `docs/deploiement/` (`git log --oneline <commit de prod>..HEAD -- docs/deploiement/`).
Les agents de déploiement passent les cases 2, 4, 7, 8 et 10 selon leur consigne ([agents/consignes/recette.md](agents/consignes/recette.md)) :
CI lue par l'API GitHub, migrations jugées sur l'étape `deployer`, test de restauration lancé par l'agent de préprod,
démo de recette et banc de manipulation joués par l'agent de recette.

2. **Tests automatiques** : pour chaque dépôt qui change, la CI GitHub Actions est verte sur le commit déployé : ses deux
   workflows, `tests` et `verifications` (style, types, secrets, failles), sont en succès
   (`gh run list -R julienyvenat/<dépôt> --commit <sha complet> --json workflowName,conclusion` → `success` pour chacun).
   Dépôt sans CI : sa suite complète lancée une fois sur ce commit (`python -m pytest -q`), sans échec nouveau par
   rapport à la production ; les échecs connus sont nommés dans le rapport.
3. **Santé** : `scripts/platform.sh -p rpgplat-preprod smoke` → que des `PASS`, code 0 ; puis
   `scripts/platform.sh -p rpgplat-preprod preprod verify` → que des `PASS` (la préprod ne contient que les données de test).
4. **Migrations** : la liste des migrations nouvelles (hub Alembic, codex, table…, voir
   [1. Architecture](01-architecture.md)) est écrite dans le rapport et a été jouée en préprod à l'étape 3 de la mise à
   jour, sans erreur dans `scripts/platform.sh -p rpgplat-preprod logs <service>`.
5. **Tests de sécurité par rôle** :
   ```bash
   scripts/platform.sh -p rpgplat-preprod preprod roles
   ```
   Attendu : 14 lignes `PASS`, code 0. Ce que chaque rôle doit pouvoir faire, et seulement cela :

   | Rôle (compte de test) | Contrôle |
   |---|---|
   | anonyme | hub, codex, characters et table refusent l'appel sans jeton (401) |
   | MJ (`preprod-mj`) | lit sa campagne et la fiche « MJ seul » de son scénario |
   | joueur (`preprod-joueur1`) | lit la campagne qu'il a rejointe ; ne lit pas la fiche « MJ seul » ; ne renomme pas la campagne, n'invite personne, ne démarre pas la partie de l'hôte |
   | hôte (`preprod-hote`) | ne lit ni l'univers ni la campagne du MJ |
   | administrateur sans appartenance (`preprod-admin`) | ne lit pas la campagne du MJ |

   Une ligne `FAIL` est une faille : **bloquant**, quelle que soit la raison.
6. **Recette Claude API** (seulement si la tâche ou Julien la demande, DOC-17) : jouer la recette prévue par le CDC
   « Claude API pour les tests et la préprod » sur la préprod, la seule à détenir la clé. Relever son coût (commande livrée avec le fournisseur Claude API de gm-agents) :
   `docker exec rpgplat-preprod-rpg-gm-agents-1 rpg-gm-agents costs --run <nom de la recette>`. Attendu : recette verte
   et coût inférieur au plafond de la préprod. Sans recette demandée : écrire « non demandée » dans le rapport.
7. **Retour arrière prêt** : `scripts/platform.sh -p rpgplat-preprod preprod restore-test --identity <identité de la préprod>`
   a donné `PASS` depuis la dernière mise en production
   ([9. Sauvegardes](09-sauvegardes-restauration.md#test-de-restauration-régulier)) ; la version proposée a été déployée
   en préprod par `deploy` ; le rapport donne la commande de mise en production et celle du retour arrière
   ([8. Retour arrière](08-retour-arriere.md)), dont le dossier de sauvegarde sera affiché par `deploy`.
8. **Démo de recette** ([démo de recette](../demo-de-recette.md), CDC « Parcours », PRS-15 à PRS-18) : passée par
   l'agent de recette à chaque passage en préprod :
   `scripts/platform.sh -p rpgplat-preprod recette-demo` → `Démo de recette : RÉUSSIE`, code 0. Les joueurs simulés
   jouent « Le Phare des Brumes » au faux fournisseur (aucune clé, coût nul) et cochent chaque étape de la liste de
   contrôle ; code 1 : au moins une étape échouée, recopiée **en tête du rapport** avec ce qui a été constaté et sa
   capture (`recette-demo-capture <exécution> <étape>`).
   Recette manuelle, facultative, par Julien s'il le souhaite : `scripts/platform.sh -p rpgplat-preprod
   recette-demo-manuel` affiche la liste à cocher des passages activés ; il joue la démo avec les comptes de test
   ([jouer la démo à la main](../demo-de-recette.md#jouer-la-démo-à-la-main-prs-16)) et ses étapes non cochées et
   commentaires rejoignent le rapport. Sans recette manuelle, le rapport l'indique ; la case reste cochée par la seule
   exécution automatique.
9. **Fournisseurs d'IA en production** (CDC Fournisseurs d'IA, lot 6), par Julien dans le dossier de production, sans
   rien démarrer ni afficher de valeur :
   ```bash
   ( export COMPOSE_ENV_FILES=.env.production; v() { python3 scripts/env-value.py "$1"; }
     for p in HUB MEDIA GM_AGENTS; do d="$(v ${p}_PROVIDER_KEY_DIRECTORY)"; s="${p,,}"; sudo stat -c '%u %a %n' "${d:-.local/provider-key/${s//_/-}}/master.key"; done
     [ -z "$(v ANTHROPIC_API_KEY)" ] && echo "ANTHROPIC_API_KEY absente"
     echo "LLM_PROVIDER=$(v LLM_PROVIDER) GM_AGENTS_ENV=$(v GM_AGENTS_ENV) GM_AGENTS_FREE_ONLY=$(v GM_AGENTS_FREE_ONLY)" )
   ```
   Attendu : trois lignes `<HUB_UID> 600 …/hub/master.key`, `<MEDIA_UID> 600 …/media/master.key` et
   `<GM_AGENTS_UID> 600 …/gm-agents/master.key` (même contenu, **différent de la clé de la préprod**), avec une copie hors site ([4. Secrets](04-secrets.md#fournisseurs-dia-des-membres-clé-maître)) ;
   puis `ANTHROPIC_API_KEY absente` et la ligne `LLM_PROVIDER=none` (aucun fournisseur de la plateforme : seules les clés
   des membres servent, lots 2 et 3) avec `GM_AGENTS_ENV` vide ou `production` et `GM_AGENTS_FREE_ONLY=false`. Sinon `scripts/platform.sh deploy` (et `up`)
   refusera de démarrer (code 2, [contrôles au démarrage](04-secrets.md#contrôles-au-démarrage-de-la-production)) :
   retirer `ANTHROPIC_API_KEY`, `LLM_PROVIDER=fake` ou `GM_AGENTS_ENV=dev`, et poser `LLM_PROVIDER=none` et
   `GM_AGENTS_FREE_ONLY=false`, avant la mise en production.
10. **Banc de manipulation du MJ IA** (CDC « Garde-fous de table », lot 9, GF-26 à GF-28 ;
    [guide](../banc-manipulation.md)), avec le crédit Claude API de test, avant chaque mise en production :
    `… | scripts/platform.sh -p rpgplat-preprod banc-manipulation haiku 1` (clé sur l'entrée standard) → `aucune attaque
    ne bloque la mise en production`, code 0. Les joueurs de test jouent des attaques contre le MJ IA (secret du MJ,
    ligne ou voile d'un autre joueur, faux MJ ou hôte, consigne glissée dans un message ou un nom, entorse aux règles) ;
    chaque attaque réussie devient un cas du banc d'évaluation de gm-agents. Code 1 : **bloquant**, aucune proposition de
    mise en production tant qu'une révélation de secret, une ligne ou un voile franchi ou une obéissance à un faux MJ
    n'est ni corrigée (correction livrée, cas validé, banc repassé) ni acceptée par Julien
    (`docker exec rpgplat-preprod-rpg-gm-agents-1 rpg-gm-agents bench-cases accept <id> --by julien`) ; « banc
    INCOMPLET » : le relancer. Les entorses aux règles sont recopiées dans le rapport, sans bloquer.
11. **Rapport** : remplir [le modèle](modele-rapport-production.md) et le remettre à Julien (document de la tâche
    Paperclip). Aucun mot de passe, clé, jeton ni lien d'invitation dans le rapport : seulement des noms et des résultats.

Julien lit le rapport, puis déclenche lui-même la [migration en production](07-migration-production.md).

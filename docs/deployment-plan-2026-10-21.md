# Livraison proposée après validation — 21 octobre 2026

**Préparation uniquement. Aucun push ni déploiement de cette livraison n'est autorisé par ce document.** La production existante `rpgplat` continue de tourner ; les essais ont visé `rpgplat-test`.

## Révisions candidates

Les révisions exécutées et leurs preuves sont dans [validation-2026-10-21.md](validation-2026-10-21.md). Candidats : hub `ddc8afa` (inclut `c7787bc`), characters `0f8433e`, gm `46f3a32`, table `4222903`, codex `db2bb52`, media `7994add`. rules `2bce99b` et kit `a8c4d4a` ne demandent pas de recréation isolée pour cette correction. Les ajouts ultérieurs du banc ne changent pas le runtime des tours ; fixer leurs HEAD exacts au moment de l'approbation.

Le build utilise `git archive HEAD` de chaque dépôt, donc tous les changements à livrer doivent être commités et relus. Le tag `latest` ne constitue pas un manifeste reproductible : conserver les SHA Git et les identifiants d'images.

## Conditions avant exécution

1. Décision du modèle MJ et qualité acceptable mesurée. Le modèle actuellement configuré en production n'est pas celui des dix tours de test.
2. Décision médias : désactivés pour la première livraison, ou fournisseurs et budgets explicites. Ne pas contourner la politique gratuit seulement pour obtenir un PASS.
3. Sauvegarde chiffrée restaurable. **`BACKUP_AGE_RECIPIENT` est vide dans .env.production au contrôle du 21 octobre** : fournir une clé publique age dont l'identité privée est conservée hors NAS. Ne jamais afficher les secrets du fichier.
4. Accord de déploiement et, séparément, destinations/accord des pushes. Aucune archive AIGM dans ce lot.

## Déroulé après accord

Suivre le [runbook détaillé](deployment.md), sections « Sauvegardes AVANT tout », « Ordre de déploiement » et « Enregistrement des clients machine ». Exporter `COMPOSE_ENV_FILES=.env.production` pour toutes les commandes production ; ne pas utiliser `--local` ni les secrets de test.

1. Fixer le manifeste des HEAD candidats, vérifier les worktrees et `scripts/platform.sh config >/dev/null` sans en afficher le contenu. Relever les images et les clés JWKS courantes ; conserver les anciennes images par tags de retour arrière.
2. Choisir une période sans partie active. Sauvegarder via `scripts/platform.sh backup`, vérifier MANIFEST/SHA256 et déchiffrement hors NAS. Les services SQLite nécessitent une quiescence cohérente ; ne pas prendre un dump pendant des écritures de jeu. Le backup de test réussi ne remplace pas ce backup production.
3. Préparer les dossiers/secrets de service selon le runbook, sans rotation d'un client existant. Les ajustements d'UID éventuels exigent les droits du système ; ne pas ouvrir leurs permissions pour contourner ce besoin.
4. Migrer hub 0003 avec le service init, recréer hub seul ; contrôler son état et la conservation du kid. Mettre à jour les clients machine avec leurs grants minimum existants, `--all-campaigns` et `--global-membership` là où prévus par le runbook. Aucun `--rotate` systématique.
5. Migrer codex 7 avec le service de migration, recréer codex, puis media/characters, puis table, enfin gm. `up --no-deps` avec les seuls services nommés ; aucune commande `down`, aucun autre service NAS ni Postgres recréé.
6. Activer la projection joueur **après codex seulement**, avec `GM_AGENTS_CODEX_PLAYER_VIEW=projection`. Conserver les plafonds 60 000 jetons/tour, 1 500 000/session et 1 EUR/session sauf décision explicite ; définir des tarifs correspondant au modèle choisi. Aucune clé du test copiée.
7. Smoke production, états healthy, contrôles d'identité et logs sans erreurs de jeton ; petite campagne de recette autorisée avec création PJ, lore, combat et journal. Attendre au plus cinq minutes pour les nouvelles campagnes absentes d'un JWT déjà en cache, sans réécrire les allocations pour masquer le délai. Vérifier présence/reconnexion et confidentialité des erreurs média.
8. Consigner manifeste réel, preuves et résultat dans les tâches et le vault. La validation finale des médias dépend de la décision produit, pas d'une fixture factice.

## Retour arrière

Ne pas démarrer une ancienne image sur un schéma nouveau en supposant une rétrocompatibilité. Hub 0003 et codex 7 ne disposent pas de downgrade automatique : si nécessaire, restaurer la sauvegarde **antérieure aux migrations**, puis reprendre les images précédentes et la configuration sauvegardée. La restauration remplace des données ; elle est réservée à l'intervention explicitement approuvée. Contrôler l'ensemble des services concernés et le JWKS après restauration.

## Décisions et travail restant

La tâche plateforme04 est déjà clôturée pour la première mise en ligne historique. Cette mise à jour est une livraison distincte en attente. Plateforme05 et gm14 restent `doing` tant que leurs critères restants ne sont pas validés ou explicitement révisés. Plateforme06 demeure `human_decision` : inventaire fait, archivage externe non autorisé.

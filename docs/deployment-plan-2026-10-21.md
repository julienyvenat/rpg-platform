# Livraison proposée après validation — 21 octobre 2026

> Décision ultérieure de Julien : livraison bêta autorisée sans sauvegarde préalable, avec les limites gratuites connues. Voir [le compte rendu bêta](beta-2026-10-21.md). Les conditions ci-dessous décrivent le plan initial ; elles ne constituent plus un blocage de cette bêta.

**Plan initial de préparation**, antérieur à la décision bêta ci-dessus. Il ne constitue pas à lui seul une autorisation de déploiement ; celle de Julien est consignée dans le compte rendu bêta. Les preuves de recette initiales visent `rpgplat-test`, la bêta est livrée sur `rpgplat`.

## Révisions candidates

Les preuves actuelles sont dans [validation-free-text-2026-10-21.md](validation-free-text-2026-10-21.md) ; l’ancien rapport payant reste historique. Candidats : hub `ddc8afa` (inclut `c7787bc`), characters `0f8433e`, gm `711e9d6` (gratuit strict, retry/pacing, réutilisation du JSON valide et comptage des réponses inutilisables), table `441eef3` (JWT couvrant les tours et durée bornée configurable), codex `db2bb52`, media `7994add`. rules `2bce99b` et kit `a8c4d4a` ne demandent pas de recréation isolée pour cette correction. Le runtime gratuit et son retry borné sont inclus dans ce candidat ; fixer tous les HEAD et images exacts lors de la livraison.

Le build utilise `git archive HEAD` de chaque dépôt, donc tous les changements à livrer doivent être commités et relus. Le tag `latest` ne constitue pas un manifeste reproductible : conserver les SHA Git et les identifiants d'images.

## Conditions avant exécution

1. Livraison décidée : MJ automatique texte seul, modèle gratuit configuré côté serveur. Le choix utilisateur est différé dans gm20. Le banc qualitatif est complémentaire et ne bloque plus cette livraison.
2. Recette technique complète avec le modèle gratuit retenu, garde serveur `GM_AGENTS_FREE_ONLY=true`, `GM_AGENTS_MEDIA=off`, prix nuls et absence de repli payant. Un essai gratuit non concluant reste FAIL ; aucune substitution par les anciens résultats payants.
3. Sauvegarde chiffrée restaurable. **`BACKUP_AGE_RECIPIENT` est vide dans .env.production au contrôle du 21 octobre** : fournir une clé publique age dont l'identité privée est conservée hors NAS. Ne jamais afficher les secrets du fichier.
4. Accord de déploiement et, séparément, destinations/accord des pushes. Aucune archive AIGM dans ce lot.

## Déroulé après accord

Suivre le [runbook détaillé](deployment.md), sections « Sauvegardes AVANT tout », « Ordre de déploiement » et « Enregistrement des clients machine ». Exporter `COMPOSE_ENV_FILES=.env.production` pour toutes les commandes production ; ne pas utiliser `--local` ni les secrets de test.

1. Fixer le manifeste des HEAD candidats, vérifier les worktrees et `scripts/platform.sh config >/dev/null` sans en afficher le contenu. Relever les images et les clés JWKS courantes ; conserver les anciennes images par tags de retour arrière.
2. Choisir une période sans partie active. Sauvegarder via `scripts/platform.sh backup`, vérifier MANIFEST/SHA256 et déchiffrement hors NAS. Les services SQLite nécessitent une quiescence cohérente ; ne pas prendre un dump pendant des écritures de jeu. Le backup de test réussi ne remplace pas ce backup production. Sauvegarder aussi séparément et chiffrés les fichiers de configuration et secrets montés hors volumes ; les archives de données seules ne reconstruisent pas un NAS perdu.
3. Préparer les dossiers/secrets de service selon le runbook, sans rotation d'un client existant. Les ajustements d'UID éventuels exigent les droits du système ; ne pas ouvrir leurs permissions pour contourner ce besoin.
4. Migrer hub 0003 avec le service init, recréer hub seul ; contrôler son état et la conservation du kid. Mettre à jour les clients machine avec leurs grants minimum existants, `--all-campaigns` et `--global-membership` là où prévus par le runbook. Aucun `--rotate` systématique.
5. Migrer codex 7 avec le service de migration, recréer codex, puis media/characters, puis table, enfin gm. `up --no-deps` avec les seuls services nommés ; aucune commande `down`, aucun autre service NAS ni Postgres recréé.
6. Activer la projection joueur **après codex seulement**, avec `GM_AGENTS_CODEX_PLAYER_VIEW=projection`. Définir `GM_AGENTS_FREE_ONLY=true`, `GM_AGENTS_MEDIA=off`, les cinq rôles sur le modèle gratuit validé et ses prix entrée/sortie à zéro. Les défauts sont60kjetons/tour,1500k/session et120s. Un profil gratuit120k/240s a obtenu9/10tours et75PASS/2FAIL dans une recette distincte : ne l’activer qu’après sa validation, avec `TABLE_AGENT_TURN_TIMEOUT_S` aligné. Conserver le plafond1EUR/session et la garde gratuite qui refuse tout prix/coût non nul. Aucune clé du test copiée.
7. Smoke production, états healthy, contrôles d'identité et logs sans erreurs de jeton ; petite campagne de recette autorisée avec création PJ, lore, combat et journal. Attendre au plus cinq minutes pour les nouvelles campagnes absentes d'un JWT déjà en cache, sans réécrire les allocations pour masquer le délai. Vérifier présence/reconnexion et confidentialité des erreurs média.
8. Consigner manifeste réel, preuves et résultat dans les tâches et le vault. Vérifier également le coût nul et l’absence de génération média sur ce périmètre texte seul.

## Retour arrière

Ne pas démarrer une ancienne image sur un schéma nouveau en supposant une rétrocompatibilité. Hub 0003 et codex 7 ne disposent pas de downgrade automatique : si nécessaire, restaurer la sauvegarde **antérieure aux migrations**, puis reprendre les images précédentes et la configuration sauvegardée. La restauration remplace des données ; elle est réservée à l'intervention explicitement approuvée. Contrôler l'ensemble des services concernés et le JWKS après restauration.

## Décisions et travail restant

La tâche plateforme04 est déjà clôturée pour la première mise en ligne historique. Cette mise à jour est une livraison distincte en attente. Les critères de plateforme05 et gm14 sont révisés conformément au périmètre texte seul gratuit ; leur clôture exige les preuves techniques finales, distinctes du déploiement production. Plateforme06 demeure `human_decision` : inventaire fait, archivage externe non autorisé.

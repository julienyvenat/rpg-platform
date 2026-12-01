# 8. Retour arrière

**Déclenché par Julien** quand la vérification de santé échoue après une mise en production (DOC-22). Objectif : revenir à
la version **et** aux données d'avant en moins de 15 minutes.

> **État au 01/12/2026** : procédure manuelle. Le lot 2 du CDC la regroupe en **une commande** et la répète à blanc en
> préprod (lot 6). Aucune migration ne se défait : seule la restauration de la sauvegarde faite juste avant ramène le schéma.

Prérequis : le dossier de sauvegarde et les commits notés à l'étape 2 de [7. Migration](07-migration-production.md),
l'identité privée age sur le poste de Julien.

1. **Revenir au code d'avant** dans chaque dépôt mis à jour :
   `git -C <dépôt> checkout <commit noté avant la mise en production>`. Attendu : `git -C <dépôt> rev-parse HEAD` = commit noté.
2. **Restaurer les données** (destructif : arrête les services applicatifs du projet, remplace bases et volumes) :
   ```bash
   cd <dossier de production>
   export COMPOSE_ENV_FILES=.env.production
   scripts/platform.sh restore backups/rpgplat-<horodatage> --identity <chemin de l'identité age>
   ```
   Attendu : vérification des sommes de contrôle, puis restauration de chaque base et volume, services laissés arrêtés.
   `restore` n'est jamais bloqué par le contrôle de documentation.
3. **Redémarrer l'ancienne version** : `scripts/platform.sh up`. Attendu : tous les services `Healthy`. Le contrôle de
   documentation porte sur `rpg-platform` (compose, `.env.example`, scripts) : revenir en arrière sur les dépôts de service
   ne le déclenche pas.
4. **Vérifier** : `scripts/platform.sh smoke` → que des `PASS`. Attendu : la production répond comme avant la mise à jour.
5. Noter dans le rapport l'heure de début et de fin, la cause, et ouvrir une tâche de correction.

Bascule de `compose.override.yaml` (table, media) : retour arrière propre, voir [`../deployment.md`](../deployment.md),
section 7, étape B.

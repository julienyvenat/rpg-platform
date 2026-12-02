# 5. Mise en préprod

> **État au 01/12/2026** : la préprod n'existe pas encore. Cette procédure est la cible ; elle sera éprouvée et complétée
> par le lot 1 du CDC (domaine, bases et médias séparés, données et comptes de test). Toute différence constatée en la
> suivant est corrigée ici dans la même tâche.

Variables de la procédure : `PREPROD=<dossier de la préprod sur le NAS>` (distinct du dossier de production),
projet `rpgplat-preprod`, domaine `preprod.jdr.yvenat.eu`.

## Première installation (de zéro)

1. Vérifier les [prérequis](03-prerequis.md), dont le DNS `*.preprod.jdr.yvenat.eu` et le réseau `proxy-rpg`.
   Attendu : `getent hosts hub.preprod.jdr.yvenat.eu` renvoie l'adresse du NAS.
2. Cloner `rpg-platform` et les sept services dans `$PREPROD` ([3. Prérequis](03-prerequis.md#code)), aux commits à
   tester. Attendu : `git status --short` vide partout.
3. Générer la configuration :
   ```bash
   cd $PREPROD
   scripts/platform.sh -p rpgplat-preprod env-init preprod.jdr.yvenat.eu
   ```
   Attendu : `.env créé (mode 600, secrets aléatoires, aucun affiché). Domaine : preprod.jdr.yvenat.eu`.
4. Compléter `.env` **sans afficher son contenu** (éditeur sur le NAS) : `TRAEFIK_CERTRESOLVER`, `BACKUP_AGE_RECIPIENTS_FILE`
   (clés publiques de Julien et de la paire age propre à la préprod, voir [agents/acces.md](agents/acces.md#compte-de-préprod-sur-le-nas)),
   clés d'IA **de test** (jamais la clé Claude API : l'agent de recette la fournit à chaque recette) et `MODEL_*`,
   `LLM_PRICES`, plafonds bas `MAX_COST_EUR_PER_*`
   ([4. Secrets](04-secrets.md)), et **`RPG_IMAGE_TAG=preprod`** : les images s'appellent `rpgplat-<service>:<RPG_IMAGE_TAG>`
   quel que soit le projet ; sans tag distinct, construire la préprod remplacerait les images de la production.
   Ne jamais y copier une valeur de `.env.production`.
5. Contrôler la documentation : `python3 scripts/check-deploiement-doc.py`. Attendu : `documentation de déploiement à jour`.
6. Démarrer :
   ```bash
   scripts/platform.sh -p rpgplat-preprod up
   ```
   Attendu : construction des images (`contexte rpg-… @ <commit>`), puis tous les services `Healthy`, code 0.
   Code 3 = documentation en retard : la corriger dans la tâche concernée, ne pas contourner.
7. Créer l'administrateur : `docker exec -it rpgplat-preprod-rpg-hub-1 rpg-hub bootstrap-admin` (saisie interactive).
8. Enregistrer les cinq clients machine **dans le hub de préprod** et placer leurs secrets : [`../deployment.md`](../deployment.md),
   sections 4 et 5, en remplaçant `HUB=rpgplat-rpg-hub-1` par `HUB=rpgplat-preprod-rpg-hub-1` et en travaillant dans `$PREPROD`.
   Puis `scripts/platform.sh -p rpgplat-preprod up --no-deps rpg-media rpg-characters rpg-codex rpg-table rpg-gm-agents`.
9. Contrôler : `scripts/platform.sh -p rpgplat-preprod smoke`. Attendu : que des `PASS`, code 0.
10. Données et comptes de test (partie de démo « Le Phare des Brumes », un MJ, un hôte, des joueurs) : **à écrire au lot 1**.

## Mise à jour de la préprod (chaque nouvelle version)

1. `cd $PREPROD` puis, pour chaque dépôt, `git -C <dépôt> fetch && git -C <dépôt> checkout <commit à tester>`.
   Attendu : `git status --short` vide partout.
2. Sauvegarde : `scripts/platform.sh -p rpgplat-preprod backup`. Attendu : `backups/rpgplat-preprod-<horodatage>/` avec
   `SHA256SUMS` et `MANIFEST`.
3. Suivre l'ordre de [7. Migration en production](07-migration-production.md) en ajoutant `-p rpgplat-preprod` à chaque
   commande `scripts/platform.sh` et en remplaçant `rpgplat-` par `rpgplat-preprod-` dans les noms de conteneurs.
4. `scripts/platform.sh -p rpgplat-preprod smoke`. Attendu : que des `PASS`.
5. Passer la [checklist](06-checklist-production.md).

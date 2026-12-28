# 9. Sauvegardes et restauration

Sauvegardes **toujours chiffrées** avec `age` (clé publique sur le NAS, identité privée sur le poste de Julien uniquement).
Détails techniques (contenu, contrôles de la restauration, limites) : [`../deployment.md`](../deployment.md),
« Sauvegarde et restauration ».

## Mise en place (une fois par environnement)

1. Sur le poste de Julien : `age-keygen -o ~/rpg-backup-identity.txt`. Attendu : la clé publique `age1…` s'affiche. Garder
   une copie de l'identité hors site (gestionnaire de mots de passe) : sans elle, les sauvegardes sont irrécupérables.
2. Sur le NAS, dans `.env` de l'environnement : `BACKUP_AGE_RECIPIENT` = la clé **publique** (ou
   `BACKUP_AGE_RECIPIENTS_FILE` = chemin d'un fichier de clés publiques). Jamais l'identité privée.

## Sauvegarder

```bash
scripts/platform.sh backup                  # production ; préprod : scripts/platform.sh -p rpgplat-preprod backup
ls -l backups/
```

Attendu : un dossier `backups/<projet>-<horodatage>/` (700) avec `db/<base>.dump.age` par base (`hub`, `table`, `codex`,
`media`, `characters`, `gm_agents`), `volumes/<volume>.tar.age` par volume de données (dont les médias, `media_data`),
`SHA256SUMS` et `MANIFEST`, fichiers en 600. `MANIFEST` note le projet, l'horodatage et la **version déployée** : une ligne
`version_<dépôt>=<commit>` par dépôt (celle que lit le [retour arrière](08-retour-arriere.md)). Une sauvegarde échouée est
supprimée et la commande sort en erreur. La pile reste démarrée : chaque service qui a un volume monté est figé
(`docker pause`) le temps de l'archive de ce volume, quelques secondes (plus pour les médias), puis relancé, même en cas
d'échec. Ses requêtes attendent pendant ce temps.

Hors archives, à sauvegarder à part, chiffrés et hors NAS : `.env` / `.env.production`, `compose.override.yaml`, les dossiers
`.local/hub-identity/` et `secrets-prod/`.

Planification quotidienne (timer systemd utilisateur, rétention 14 jours) : exemple dans [`../deployment.md`](../deployment.md),
« Planification ». La sauvegarde juste avant chaque mise en production est automatique : `scripts/platform.sh deploy` la fait
avant de toucher à quoi que ce soit ([7. Migration](07-migration-production.md), étape 3).

## Restaurer

```bash
scripts/platform.sh restore backups/<projet>-<horodatage> --identity <chemin de l'identité age>   # DESTRUCTIF
scripts/platform.sh up
scripts/platform.sh smoke
```

Attendu : sommes de contrôle vérifiées, tout est déchiffré dans un dossier temporaire 700 avant d'arrêter quoi que ce soit,
puis chaque base supprimée, recréée vide par `deploy/postgres/init/10-roles.sh` et remplie depuis la sauvegarde (les tables
ajoutées depuis par une migration disparaissent avec elle), puis volumes remplacés ; après `up`, tous les services `Healthy` ; `smoke` que des `PASS`.

## Test de restauration régulier

Un test **en préprod** (DOC-12), au moins **une fois par semaine** et **avant chaque rapport de mise en production** (case
« Retour arrière prêt » de la [checklist](06-checklist-production.md)). Il suppose une préprod installée et remplie
(`preprod seed`) et utilise l'identité age **de la préprod**, jamais celle de la production.

1. Dans `$PREPROD` :
   ```bash
   scripts/platform.sh -p rpgplat-preprod preprod restore-test --identity <identité age de la préprod>
   ```
   Le script enchaîne : sauvegarde complète, contrôle qu'elle contient les six bases et les médias, renommage de la
   campagne « Le Phare des Brumes » du compte `preprod-mj`, restauration de la sauvegarde (`restore --yes`), `up`, puis
   contrôle que la campagne a retrouvé son nom d'avant et `smoke`.
2. Attendu, en quelques minutes :
   ```
   PASS  sauvegarde rpgplat-preprod-<horodatage>
   PASS  la sauvegarde contient les bases et les médias
   PASS  campagne du MJ renommée après la sauvegarde
   PASS  restauration de la sauvegarde
   PASS  campagne du MJ revenue à son nom d'avant (« Le Phare des Brumes »)
   PASS  santé après restauration (smoke)
   test de restauration du <JJ/MM/AAAA> : PASS (à noter dans le rapport)
   ```
   code 0. Une ligne `FAIL` : la sauvegarde ne se restaure pas ; le signaler à Julien, aucune mise en production tant que ce
   n'est pas réglé.
3. Noter la date du test dans le rapport de [checklist](06-checklist-production.md).

Une répétition automatisée existe aussi pour l'essai local : `e2e/backup_rehearsal.py`.

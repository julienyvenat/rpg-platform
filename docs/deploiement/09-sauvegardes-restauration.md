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
`media`, `characters`, `gm_agents`), `volumes/<volume>.tar.age` par volume de données, `SHA256SUMS` et `MANIFEST`, fichiers en
600. Une sauvegarde échouée est supprimée et la commande sort en erreur.

Hors archives, à sauvegarder à part, chiffrés et hors NAS : `.env` / `.env.production`, `compose.override.yaml`, les dossiers
`.local/hub-identity/` et `secrets-prod/`.

Planification quotidienne (timer systemd utilisateur, rétention 14 jours) : exemple dans [`../deployment.md`](../deployment.md),
« Planification ». Une sauvegarde automatique juste avant chaque mise en production : [7. Migration](07-migration-production.md), étape 2.

## Restaurer

```bash
scripts/platform.sh restore backups/<projet>-<horodatage> --identity <chemin de l'identité age>   # DESTRUCTIF
scripts/platform.sh up
scripts/platform.sh smoke
```

Attendu : sommes de contrôle vérifiées, tout est déchiffré dans un dossier temporaire 700 avant d'arrêter quoi que ce soit,
puis bases et volumes remplacés ; après `up`, tous les services `Healthy` ; `smoke` que des `PASS`.

## Test de restauration régulier

> **À compléter au lot 2** (script et fréquence). Proposition validée : un test régulier **en préprod**.

1. En préprod : `scripts/platform.sh -p rpgplat-preprod backup`.
2. Modifier une donnée de test repérable (ex. renommer une campagne de démo).
3. `scripts/platform.sh -p rpgplat-preprod restore backups/rpgplat-preprod-<horodatage> --identity <identité>` puis `up`.
4. Attendu : la donnée est revenue à son état d'avant, `smoke` que des `PASS`. Noter la date du test dans le rapport de
   [checklist](06-checklist-production.md).

Une répétition automatisée existe déjà pour l'essai local : `e2e/backup_rehearsal.py`.

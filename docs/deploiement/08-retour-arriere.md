# 8. Retour arrière

**Déclenché par Julien** quand la vérification de santé échoue après une mise en production (DOC-22). Une seule commande
ramène la version **et** les données d'avant, en moins de 15 minutes (DOC-11).

Aucune migration ne se défait : c'est la restauration de la sauvegarde faite juste avant la mise en production qui ramène
le schéma. Tout ce qui a été écrit en production depuis cette sauvegarde (parties jouées, comptes créés) est perdu.

Prérequis :

- le dossier de sauvegarde affiché par `deploy` (`point de retour arrière : backups/rpgplat-<horodatage>`, noté dans le
  rapport) ;
- l'identité **privée** age, copiée le temps du retour arrière hors du dépôt, en mode 600 (par exemple dans
  `$XDG_RUNTIME_DIR`), puis effacée.

## Étapes

1. Dans le dossier de production :
   ```bash
   cd <dossier de production>
   export COMPOSE_ENV_FILES=.env.production
   scripts/platform.sh rollback backups/rpgplat-<horodatage> --identity <chemin de l'identité age>
   ```
   La commande demande de retaper `rpgplat`, puis enchaîne seule :
   1. **Contrôles, sans rien toucher** : la sauvegarde est bien celle du projet `rpgplat`, son `MANIFEST` donne le commit de
      chaque dépôt (`version_<dépôt>=<sha>`), ces commits sont présents, aucun dépôt n'a de modification non commitée.
      Sinon : code 1 et rien n'est fait.
   2. **Données** (`restore`) : sommes de contrôle, déchiffrement et validation de toutes les archives **avant** d'arrêter
      quoi que ce soit, puis arrêt des services applicatifs (Postgres reste démarré) et remplacement des six bases (chacune
      supprimée puis recréée, les tables des migrations postérieures à la sauvegarde comprises) et des volumes. Si la restauration échoue (code 1), la commande s'arrête avant de toucher au code ; si l'échec survient après
      l'arrêt des services, ils restent arrêtés et des bases peuvent être à moitié remplacées : corriger la cause (message
      affiché) et relancer la même commande `rollback`.
   3. **Code** : chaque service puis `rpg-platform` reviennent au commit noté. Attendu : une ligne `<dépôt> → <sha court>`
      par dépôt.
   4. **Redémarrage** par les scripts de la version restaurée (`up`) : images reconstruites depuis ces commits (le cache
      Docker les a gardées), tous les services `Healthy`.
   5. **Vérification de santé** (`smoke`). Attendu : que des `PASS`, puis
      `retour arrière terminé en <N> min <N> s : données et code de rpgplat-<horodatage>`, code 0. Un `FAIL` : code 1, la
      production est déjà revenue aux données et au code d'avant ; lire les lignes `FAIL` et les journaux
      ([10. Exploitation](10-exploitation.md#journaux)).
2. Effacer la copie de l'identité age : `rm <chemin de l'identité age>`.
3. Noter dans le rapport l'heure de début, la durée affichée, la cause, et ouvrir une tâche de correction.

`rollback` n'est jamais bloqué par le contrôle de documentation (la version restaurée a été déployée avec sa propre
documentation à jour). Les variables ajoutées à `.env.production` pour la nouvelle version restent en place : sans effet
sur l'ancienne version, elles ne gênent pas.

Limites :

- une sauvegarde faite avant l'ajout de la version dans `MANIFEST` (avant le lot 2) est refusée
  (`version déployée absente`) : dans ce cas, `git -C <dépôt> checkout <commit d'avant>` dans chaque dépôt, puis
  `scripts/platform.sh restore <sauvegarde> --identity <identité>`, `up` et `smoke` ;
- un changement de **version majeure de Postgres** (`POSTGRES_IMAGE`) ne se défait pas par cette commande : le volume
  `postgres_data` n'est pas sauvegardé ;
- bascule de `compose.override.yaml` (table, media) : retour arrière propre, voir [`../deployment.md`](../deployment.md),
  section 7, étape B.

## Répétition en préprod

Le retour arrière se répète en préprod, depuis `$PREPROD` et avec l'identité age de la préprod (acceptation du lot 2). La
répétition complète de la chaîne (sauvegarde, mise en production et retour arrière à blanc) est décrite dans
[Répétition complète à blanc](repetition.md) :

1. Noter la version en place : `git rev-parse --short HEAD; for s in rpg-*/; do git -C $s rev-parse --short HEAD; done`.
2. `scripts/platform.sh -p rpgplat-preprod deploy --yes <dépôt>=<commit plus récent>…`. Attendu :
   `mise en production terminée`, puis noter le `point de retour arrière`.
3. `scripts/platform.sh -p rpgplat-preprod rollback backups/rpgplat-preprod-<horodatage> --identity <identité de la préprod> --yes`.
   Attendu : `retour arrière terminé en <N> min <N> s` avec une durée inférieure à 15 minutes.
4. Refaire l'étape 1. Attendu : les mêmes commits qu'à l'étape 1. Puis
   `scripts/platform.sh -p rpgplat-preprod preprod verify`. Attendu : que des `PASS`.

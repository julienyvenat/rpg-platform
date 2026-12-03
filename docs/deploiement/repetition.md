# Répétition complète à blanc

La répétition joue **toute la chaîne** d'une mise à jour, avec les vraies commandes : sauvegarde et restauration, mise en
préprod, checklist, mise en production, retour arrière (lot 6 du CDC, critères 3 à 5 du §14). Elle se fait **à blanc** :
les commandes de la [migration en production](07-migration-production.md) et du [retour arrière](08-retour-arriere.md) sont
lancées telles quelles, confirmation comprise, mais sur la préprod (`-p rpgplat-preprod`), **jamais** sur `rpgplat`. La
préprod dans sa version en place joue le rôle de la production ; la nouvelle version est `main` de chaque dépôt.

Quand : avant la première mise en production par `deploy`, puis après toute modification de `deploy`, `rollback`,
`backup.sh` ou `restore.sh`. Qui : Julien (la clé age de la préprod est lisible par `root` seulement). Durée : 30 à 45
minutes, dont trois constructions d'images (la deuxième et la troisième reprennent le cache Docker). La préprod est coupée
pendant les sauvegardes et les restaurations ; la production n'est jamais touchée.

Toutes les commandes se lancent dans `$PREPROD`, dans le même terminal du début à la fin (les étapes réutilisent `ID`, `T`
et `B`). Un résultat différent de l'attendu : s'arrêter, le noter et le signaler. Aucune commande n'affiche de secret ;
les sorties se collent telles quelles dans la tâche, puis dans le [rapport](modele-rapport-production.md).

## Préparation

0. **Agents de déploiement en pause** : s'ils existent dans Paperclip, mettre en pause l'agent de préprod et l'agent de
   recette jusqu'à l'étape 15. Un `deployer` ou un `remettre` lancé pendant la répétition fausserait les versions, les
   données et la sauvegarde de l'étape 8.
1. **Préprod en bonne santé, fichiers à Julien** : la commande restreinte des agents travaille en `root`, et un fichier de
   `root` dans `$PREPROD` (`.build`, `.git`, fichiers extraits) ferait échouer `git` et `deploy` lancés par Julien.
   ```bash
   cd $PREPROD
   scripts/platform.sh -p rpgplat-preprod smoke
   sudo find . -xdev \( -path './backups/*' -o -path './.local/hub-identity/*' \) -prune -o ! -user "$(id -un)" -print | head
   ```
   Attendu : que des `PASS`, code 0, puis rien d'affiché par `find`. Sinon,
   `sudo chown -R "$(id -u):$(id -g)" <chemins affichés>` et relancer le `find`.
2. **Identité age de la préprod**, copiée le temps de la répétition dans un fichier 600. Les destinataires des
   sauvegardes sont, comme pour `backup.sh`, `BACKUP_AGE_RECIPIENT` et les lignes du fichier `BACKUP_AGE_RECIPIENTS_FILE`
   (l'une ou l'autre peut être vide) :
   ```bash
   ID="$(mktemp)"; sudo cat /etc/rpg-preprod/age-identity.txt > "$ID"
   RF="$(python3 scripts/env-value.py BACKUP_AGE_RECIPIENTS_FILE)"
   { python3 scripts/env-value.py BACKUP_AGE_RECIPIENT; [ -z "$RF" ] || cat "$RF"; } \
     | sed 's/#.*//;s/[[:space:]]//g;/^$/d' | grep -qxF "$(age-keygen -y "$ID")" && echo identite-ok
   ```
   Attendu : `identite-ok`. Sinon, les sauvegardes de la préprod ne sont pas chiffrées pour cette clé : ajouter sa clé
   publique à `BACKUP_AGE_RECIPIENTS_FILE` ([agents/acces.md](agents/acces.md#installer)).
3. **Version en place**, et celle de la production pour le rapport (lecture seule) :
   ```bash
   versions() { echo "rpg-platform $(git rev-parse HEAD)"; for s in rpg-*/; do echo "${s%/} $(git -C $s rev-parse HEAD)"; done; }
   versions | tee ~/repetition-avant.txt
   (cd <dossier de production> && versions)
   ```
   Attendu : une ligne `<dépôt> <commit>` par dépôt extrait. Huit pour la préprod ; neuf pour la production au 03/12/2026,
   qui a aussi `rpg-kit` extrait (la bibliothèque d'identité, vendorée en roue dans chaque service : sa ligne est
   informative, `deploy` ne la cible pas).
4. **Récupérer `main`** de chaque dépôt, par la clé SSH de Julien (les origines de `$PREPROD` sont en HTTPS, avec le jeton
   de lecture de `root` : un `git fetch` sans argument échoue faute d'identifiants) :
   ```bash
   while read r sha; do d=.; [ $r = rpg-platform ] || d=$r
     git -C $d fetch -q git@github.com:julienyvenat/$r.git +refs/heads/main:refs/remotes/origin/main || echo "ÉCHEC $r"
   done < ~/repetition-avant.txt
   ```
   Attendu : rien d'affiché.
5. **Cibles** : les dépôts dont `main` diffère de la version en place.
   ```bash
   T=""; while read r sha; do d=.; [ $r = rpg-platform ] || d=$r; m=$(git -C $d rev-parse origin/main)
     [ "$m" = "$sha" ] || T="$T $r=${m:0:12}"; done < ~/repetition-avant.txt; echo "cibles :$T"
   ```
   Attendu : `cibles :` suivi d'au moins un `<dépôt>=<commit>`. Aucune cible : la préprod est déjà sur `main`, il n'y a
   rien à répéter.

## A. Sauvegarde et restauration

6. ```bash
   scripts/platform.sh -p rpgplat-preprod preprod restore-test --identity "$ID"
   ```
   Attendu : six lignes `PASS`, puis `test de restauration du <JJ/MM/AAAA> : PASS`, code 0
   ([9. Sauvegardes](09-sauvegardes-restauration.md#test-de-restauration-régulier)). Une préprod antérieure à `e8ef43a`
   n'attend pas toujours que Traefik republie les routes après un redémarrage : `connexion de … refusée (HTTP 404)`
   (corrigé par rpg-platform#36) est alors transitoire, relancer la commande ; `FAIL santé après restauration` avec des
   404 (corrigé par #35) aussi, relancer `scripts/platform.sh -p rpgplat-preprod smoke` et le noter dans le rapport.

## B. Mise en préprod, qui est ici la mise en production à blanc

Étapes 2 à 5 de [7. Migration en production](07-migration-production.md), sur la préprod.

7. ```bash
   scripts/platform.sh -p rpgplat-preprod config >/dev/null && echo config-ok
   ```
   Attendu : `config-ok`.
8. ```bash
   time scripts/platform.sh -p rpgplat-preprod deploy $T 2>&1 | tee ~/repetition-deploy.log; echo "code ${PIPESTATUS[0]}"
   ```
   Retaper `rpgplat-preprod` à la question. Attendu : `point de retour arrière : …/backups/rpgplat-preprod-<horodatage>`,
   une ligne `<dépôt> → <commit>` par cible, les services `Healthy`, que des `PASS`, puis `mise en production terminée`,
   et `code 0`. Noter la durée (`real`) et le dossier :
   ```bash
   B=$(sed -n 's/^point de retour arrière : //p' ~/repetition-deploy.log); echo "$B"
   ```
9. Journaux des services : aucune erreur de jeton de service.
   ```bash
   for s in hub rules media characters codex table gm-agents; do
     echo "$s $(docker logs rpgplat-preprod-rpg-$s-1 --since 30m 2>&1 | grep -i service_token | grep -ci error)"; done
   ```
   Attendu : `0` sur chaque ligne.
10. `scripts/platform.sh -p rpgplat-preprod preprod verify`. Attendu : que des `PASS`.

## C. Checklist sur la nouvelle version

Cases 1, 3 et 5 de la [checklist](06-checklist-production.md) ; les cases 2 (CI) et 4 (migrations) se remplissent depuis
GitHub, la case 7 est l'étape 6.

11. ```bash
    python3 scripts/check-deploiement-doc.py
    scripts/platform.sh -p rpgplat-preprod smoke
    scripts/platform.sh -p rpgplat-preprod preprod roles
    ```
    Attendu : `documentation de déploiement à jour`, puis que des `PASS` (14 pour `roles`).
12. **Une documentation en retard bloque la mise en production** (DOC-25) :
    ```bash
    scripts/platform.sh -p rpgplat-preprod preprod doc-en-retard
    ```
    La commande demande à `deploy` une version de `rpg-platform` faite pour l'essai : la version en place plus un secret
    `REPETITION_DOC_EN_RETARD_API_KEY` absent de [4. Secrets](04-secrets.md). Ce commit jetable n'est ni extrait, ni
    rattaché à une branche, ni poussé. Attendu :
    ```
    secret absent de docs/deploiement/04-secrets.md : REPETITION_DOC_EN_RETARD_API_KEY
    1 écart(s) : mettre docs/deploiement/ à jour dans la même tâche (DOC-23).
    erreur : documentation de déploiement en retard sur le code : mise en production refusée (docs/deploiement/README.md)
    PASS  documentation en retard : mise en production refusée (code 3)
    PASS  rien n'a été sauvegardé ni mis à jour
    ```
    code 0.

## D. Retour arrière

13. ```bash
    scripts/platform.sh -p rpgplat-preprod rollback "$B" --identity "$ID"
    ```
    Retaper `rpgplat-preprod`. Attendu : une ligne `<dépôt> → <commit>` par dépôt, les services `Healthy`, que des `PASS`,
    puis `retour arrière terminé en <N> min <N> s`, en moins de 15 minutes (DOC-11), code 0. Si la version d'avant est
    antérieure à `2132914` (rpg-platform#35 ; `git merge-base --is-ancestor 2132914 <commit rpg-platform de l'étape 3>`
    échoue), son `smoke` n'attend pas que Traefik republie les routes : des `FAIL` `/healthz` en 404 juste après le
    redémarrage, et le code 1, sont alors transitoires. Relancer `scripts/platform.sh -p rpgplat-preprod smoke` : que
    des `PASS` attendus.
14. ```bash
    versions | diff ~/repetition-avant.txt - && echo versions-identiques
    scripts/platform.sh -p rpgplat-preprod preprod verify
    ```
    Attendu : `versions-identiques`, puis que des `PASS`.

## E. Remettre la préprod sur la nouvelle version

15. ```bash
    scripts/platform.sh -p rpgplat-preprod deploy --yes $T
    scripts/platform.sh -p rpgplat-preprod preprod verify
    rm -f "$ID" ~/repetition-avant.txt ~/repetition-deploy.log
    ```
    Attendu : `mise en production terminée`, puis que des `PASS`. L'identité copiée est effacée. Réactiver les agents mis
    en pause à l'étape 0.

## Rapport

Le rapport de la répétition suit le [modèle](modele-rapport-production.md) : versions (étape 3 et cibles de l'étape 5),
résultats de la checklist, durée de la mise en production (étape 8) et du retour arrière (étape 13). Chaque écart entre ce
qui est écrit ici, ou dans les parties 5 à 9, et ce qui s'est passé est corrigé dans la documentation par la même tâche.

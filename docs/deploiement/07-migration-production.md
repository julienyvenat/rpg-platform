# 7. Migration en production

**Julien seul exécute cette partie** (DOC-20), après lecture du rapport de la [checklist](06-checklist-production.md).
Aucun agent ne lance ces commandes sur le projet `rpgplat`.

Une seule commande fait la sauvegarde, la mise à jour et la vérification : `scripts/platform.sh deploy`. Elle prend la liste
des dépôts à mettre à jour avec leur commit, celle de la partie « 7. Mise en production » du rapport.

Dans le dossier de production, avec la configuration de production :

```bash
cd <dossier de production>
export COMPOSE_ENV_FILES=.env.production
```

## Étapes

1. **Récupérer les commits** du rapport dans chaque dépôt concerné (lecture seule, ne change pas la version en place) :
   `git -C <dépôt> fetch` (`git fetch` pour `rpg-platform`). Attendu : aucune erreur.
2. **Contrôle de la configuration**, sans rien afficher :
   `scripts/platform.sh config >/dev/null && echo config-ok`. Attendu : `config-ok`. Ne jamais afficher la sortie de
   `config` : elle contient les secrets.
3. **Mise en production** :
   ```bash
   scripts/platform.sh deploy rpg-platform=<sha> rpg-hub=<sha> rpg-table=<sha>   # seulement les dépôts qui changent
   ```
   La commande demande de retaper `rpgplat` pour confirmer, puis enchaîne seule :
   1. **Refus sans rien toucher** si un dépôt a des modifications non commitées (code 1), si un commit est inconnu
      (code 1 : refaire l'étape 1) ou si la documentation **de la version visée** est en retard sur son code (code 3,
      DOC-25).
   2. **Sauvegarde juste avant** (DOC-21), avec la version en place. Les services applicatifs sont arrêtés pendant la
      sauvegarde pour que les copies de leurs volumes soient cohérentes (Postgres reste démarré) : **la coupure commence
      ici**. Si la sauvegarde échoue, ils sont relancés et rien n'est mis à jour (code 1). Résultat :
      `backups/rpgplat-<horodatage>/` avec
      `db/<base>.dump.age` pour les six bases, `volumes/<volume>.tar.age` (dont `media_data`), `SHA256SUMS` et `MANIFEST`,
      qui note le commit de chaque dépôt (`version_<dépôt>=<sha>`). Attendu : la ligne
      `point de retour arrière : <dossier>`. **Noter ce dossier** dans le rapport.
   3. **Code** : `rpg-platform` passe au commit visé et la suite utilise ses scripts, puis chaque service passe au sien.
      Attendu : une ligne `<dépôt> → <sha court>` par dépôt mis à jour.
   4. **Services, dans l'ordre** (DOC-10), images construites depuis les commits :
      `rpg-hub-init` (migrations Alembic du hub), `rpg-hub` (émetteur du JWKS), `rpg-codex-migrate` (migrations du
      codex), `rpg-codex`, puis `rpg-rules`, `rpg-media`, `rpg-characters`, puis `rpg-table` (migrations au démarrage),
      puis `rpg-gm-agents`, enfin le reste (Postgres, tout nouveau service). Docker ne recrée que les conteneurs dont
      l'image ou la configuration a changé ; il n'y a jamais de `down`. Attendu : chaque service `Healthy`.
   5. **Vérification de santé** (`smoke`). Attendu : que des `PASS`, puis
      `mise en production terminée ; en cas de problème : scripts/platform.sh rollback <dossier> --identity <identité age>`,
      code 0.
4. **Si la commande échoue après la sauvegarde** (code 4 : santé en échec ; autre code : une étape a échoué), elle s'arrête
   et affiche la commande de retour arrière. Julien décide : corriger tout de suite, ou revenir en arrière avec
   [8. Retour arrière](08-retour-arriere.md).
5. Vérifier les journaux des services mis à jour : `docker logs rpgplat-rpg-<service>-1 --since 10m`. Attendu : aucun
   `service_token` en erreur. Puis les alertes de la page santé : `docker exec rpgplat-rpg-sante-1 python -m rpg_sante alerte-test`.
   Attendu : `alerte-test : notification envoyée` et la notification « Test des alertes JDR 4.0 » sur le téléphone de
   Julien (code 1 : clé Pushover absente ou refusée, voir [4. Secrets](04-secrets.md)). Noter dans le rapport l'heure de
   fin et le résultat.

Durée et coupure : de l'arrêt des services (étape 3.2) à la fin de l'étape 3.4, soit la sauvegarde (quelques minutes selon
la taille des médias) plus la construction des images qui changent. Choisir un moment sans partie en cours.

Nouvelle variable ou nouveau secret dans la version : les ajouter à `.env.production` (ou au dossier de secrets) **avant**
l'étape 3, d'après la partie « Changements » du rapport et [4. Secrets](04-secrets.md).

Droits d'un client machine changés dans la version (partie « Changements » du rapport) : **avant** l'étape 3, mettre à jour
le client sans changer son secret, avec les droits de [5. Mise en préprod](05-mise-en-preprod.md) (étape 8) :
`docker exec rpgplat-rpg-hub-1 rpg-hub register-service-client <service> --global-membership --all-campaigns --grants '<droits>'`
(sans `--secret-file`). Attendu : `Service client updated: <service> (secret unchanged)`. Carte du monde, lot 4 : `table`
reçoit `codex:reveal` ; sans lui, le MJ ne peut pas noter un lieu entendu ou visité (503 à la table), le reste fonctionne.
Direction artistique par univers, lot 1 : `media` reçoit `codex:read` (droits `{"rpg-hub":["hub:membership"],"rpg-codex":["codex:read"]}`) ; sans lui, les images suivent la
charte commune au lieu de la fiche de leur univers, rien d'autre ne change.
Une campagne préparée avant cette version n'a pas encore la délégation `reveal` du codex : le hub la pose à la prochaine
préparation d'une partie (« Prépare-toi »). D'ici là, y compris pour une partie déjà en cours, ce même geste répond 503.

**Première utilisation** : tant que la production tourne sur un `rpg-platform` d'avant `deploy`, faire une fois, sans
recréer aucun service : `scripts/platform.sh backup`, puis `git checkout <commit de rpg-platform du rapport>` dans le
dossier de production, puis `scripts/platform.sh deploy` pour les autres dépôts. Pour un retour arrière, utiliser le dossier affiché par ce `deploy` : la sauvegarde manuelle, faite avec l'ancien
`backup.sh`, ne note pas les versions et relève de la procédure manuelle ([8. Retour arrière](08-retour-arriere.md)).
`deploy` refuse aussi une version visée de
`rpg-platform` qui ne le connaît pas (code 1, avant la sauvegarde).

La même commande sert en préprod, depuis `$PREPROD` : `scripts/platform.sh -p rpgplat-preprod deploy --yes <dépôt>=<sha>…`
([5. Mise en préprod](05-mise-en-preprod.md#mise-à-jour-de-la-préprod-chaque-nouvelle-version)).

## Transfert de données vers la production

- **Comptes, univers, médias** de la bêta : ils sont déjà en production (base du hub, base et volume du codex, volume
  `rpgplat_media_data`) ; une mise à jour ne les déplace pas, elle les migre sur place (migrations ci-dessus). Les données
  de préprod ne vont **jamais** en production.
- Nouvelle machine ou reconstruction : cloner les dépôts aux commits du `MANIFEST` de la dernière sauvegarde de production,
  remettre `.env.production`, `compose.override.yaml` et les dossiers de secrets (sauvegardés à part, ils ne sont pas dans
  les archives), lancer `scripts/platform.sh up` pour créer Postgres et les volumes, puis restaurer la sauvegarde
  ([9. Sauvegardes](09-sauvegardes-restauration.md#restaurer)).
- Migration SQLite → Postgres de media, characters, gm-agents : non décidée, hors de cette version.
- **Fiches de personnage** (XP et montée de niveau, YVE-182) : `compose.yaml` crée les nouvelles fiches avec le catalogue
  de règles 1.3.1 (`CHARACTERS_MECHANICS_VERSION`), sans rien à ajouter à `.env.production`. Les fiches déjà créées
  gardent le catalogue 1.2.0, sans migration automatique : celles qui ont déjà joué (PV, ressources) ne peuvent pas monter de
  niveau avec l'assistant (`legacy_state_progression`). Une nouvelle fiche, ou une fiche qui n'a pas encore joué,
  n'est pas concernée.

### Clés OpenRouter de media vers le hub

Une seule fois, à la mise en production des fournisseurs d'IA (rpg-hub migration `0010`, rpg-media sans saisie de clé).
Si media n'avait pas de clé Fernet (`MEDIA_CREDENTIAL_KEY_FILE` jamais posé, option personnelle désactivée), il n'y a rien à
migrer : seulement l'étape 1. Si `compose.override.yaml` pose `MEDIA_CREDENTIAL_KEY_FILE` vers l'ancienne clé, **retirer
cette ligne** : sinon media garde l'ancienne clé et ne peut pas lire les clés du hub.
Les membres qui avaient enregistré une clé OpenRouter dans media la retrouvent dans « Mes fournisseurs d'IA », cochée
pour leurs images et voix, sans la ressaisir ; un membre qui avait déjà saisi une clé dans le hub la garde telle quelle
(comptée « kept », pas cochée pour les médias à sa place : il la coche lui-même s'il le souhaite). Aucune clé n'est affichée par ces commandes.

1. Créer la clé maître ([4. Secrets](04-secrets.md#fournisseurs-dia-des-membres-clé-maître)) et garder l'**ancienne** clé
   Fernet de media à part, dans le dossier monté de media et **propriété** de `MEDIA_UID` (`read_private_file` refuse un
   fichier d'un autre propriétaire) : `sudo install -o <MEDIA_UID> -g <MEDIA_GID> -m 600 <ancienne clé>
   .local/provider-key/media/old.key` (sudo : le dossier, 700, appartient à `MEDIA_UID`).
2. Déployer hub et media (`deploy`, ci-dessus). Media lit désormais la clé maître ; ses anciennes clés restent en base.
3. Exporter, rechiffrées avec la clé maître :
   `docker exec rpgplat-rpg-media-1 rpg-media export-provider-keys /var/media/provider-keys.json --old-key-file /run/provider-key/old.key`.
   Attendu : `Exported: <n>, conflicts …: <m>` (un membre qui avait deux clés différentes est à prévenir : il ressaisit la sienne).
4. Importer dans le hub :
   `docker cp rpgplat-rpg-media-1:/var/media/provider-keys.json - | docker exec -i rpgplat-rpg-hub-1 sh -c 'umask 077; tar -xO > /tmp/provider-keys.json && rpg-hub import-provider-keys /tmp/provider-keys.json; rm -f /tmp/provider-keys.json'`.
   Attendu : `Imported: <n>, kept …, unknown user: 0`.
5. Vérifier qu'un membre concerné voit `••••` et les 4 derniers caractères de sa clé dans « Mes fournisseurs d'IA », puis
   effacer : `docker exec rpgplat-rpg-media-1 rpg-media purge-local-keys`, `docker exec rpgplat-rpg-media-1 rm /var/media/provider-keys.json`
   et l'ancienne clé `old.key`.

## Détail technique

Ordre et raisons (JWKS, clients machine, bascule de `compose.override.yaml`) : [`../deployment.md`](../deployment.md),
section 3. Le script : `cmd_deploy` dans `scripts/platform.sh`. Tests : `tests/test_mise_en_production.py`.

# 5. Mise en préprod

La préprod est une copie de la production **sur le même NAS**, avec le même `compose.yaml` et le même Traefik, mais son
propre dossier, son propre projet compose, ses propres bases et médias, son adresse à part et ses comptes de test
(DOC-14 à DOC-17). Elle ne contient **aucun vrai compte ni univers** : seulement les comptes `preprod-*` et la partie de
démo « Le Phare des Brumes ». Cette partie est la [démo de recette](../demo-de-recette.md), avec sa liste de contrôle
`recette/demo/liste-de-controle.json`, jouée à chaque passage (case 8 de la [checklist](06-checklist-production.md)).

| | Valeur |
|---|---|
| Dossier | `PREPROD=<dossier de la préprod sur le NAS>`, distinct du dossier de production (ex. `~/rpg-platform-preprod`) |
| Projet compose | `rpgplat-preprod` : conteneurs `rpgplat-preprod-*`, volumes `rpgplat-preprod_*`, routes Traefik `rpgplat-preprod-*` |
| Domaine | `preprod.jdr.yvenat.eu` : `https://hub.preprod.jdr.yvenat.eu`, `https://table.preprod.jdr.yvenat.eu`… |
| Images | `rpgplat-<service>:preprod` (`RPG_IMAGE_TAG=preprod`) : celles de la production ne sont jamais remplacées |
| Comptes de test | `preprod-admin`, `preprod-mj`, `preprod-hote`, `preprod-joueur1` à `3` ; mots de passe dans `$PREPROD/.local/preprod-comptes.json` (600) |

**Garde-fous** (`scripts/platform.sh`, code 2 avant toute action) : avec `-p rpgplat-preprod`, `.env` doit contenir
`RPG_IMAGE_TAG=preprod` et un `PLATFORM_DOMAIN` qui commence par `preprod.`. Sinon la préprod remplacerait les images de
la production (les noms d'image ne dépendent pas du projet) ou capterait son trafic (Traefik route par domaine).
`scripts/platform.sh … preprod` refuse tout projet qui n'est pas `rpgplat-preprod*`. Inversement, un `.env` de préprod
(tag `preprod` ou domaine `preprod.*`) est refusé sans `-p rpgplat-preprod` (code 2) : un `-p` oublié dans `$PREPROD`
viserait les conteneurs et volumes `rpgplat_*` de la production.

Toutes les commandes se lancent **dans `$PREPROD`**, avec `-p rpgplat-preprod`. Un résultat différent de l'attendu :
s'arrêter et le signaler, ne pas contourner.

## Première installation (de zéro)

1. **DNS** (une fois, par Julien chez le registrar) : un enregistrement `*.preprod.jdr.yvenat.eu` vers l'adresse publique
   du NAS ; le joker de la production ne couvre pas ce second niveau ([3. Prérequis](03-prerequis.md#domaines-et-dns)).
   Attendu : `getent hosts hub.preprod.jdr.yvenat.eu` et `getent hosts table.preprod.jdr.yvenat.eu` renvoient l'adresse
   du NAS.
2. **Traefik** : la préprod utilise le resolver ACME de la production, mais pas son réseau : un conteneur de la préprod
   joindrait sinon les services de la production en direct. Créer une fois le réseau `proxy-rpg-preprod` et y relier le
   seul Traefik ([agents/acces.md](agents/acces.md#réseau-traefik-de-la-préprod)) ; Traefik demande les certificats de
   `*.preprod.jdr.yvenat.eu` au premier appel. Attendu :
   `docker network inspect proxy-rpg-preprod --format '{{range .Containers}}{{.Name}} {{end}}'` → `traefik` (et, une fois
   démarrée, les conteneurs `rpgplat-preprod-*`).
3. **Code** : cloner `rpg-platform` et les sept services dans `$PREPROD`, aux commits à tester :
   ```bash
   git clone git@github.com:julienyvenat/rpg-platform.git $PREPROD && cd $PREPROD
   for s in rpg-hub rpg-rules rpg-media rpg-characters rpg-codex rpg-gm-agents rpg-table; do
     git clone git@github.com:julienyvenat/$s.git $s
   done
   git status --short; for s in rpg-*/; do git -C $s status --short; done
   ```
   Attendu : aucune ligne affichée par les `status`.
4. **Configuration** :
   ```bash
   scripts/platform.sh -p rpgplat-preprod env-init preprod.jdr.yvenat.eu
   ```
   Attendu : `.env créé (mode 600, secrets aléatoires, aucun affiché). Domaine : preprod.jdr.yvenat.eu; RPG_IMAGE_TAG=preprod`.
   Les mots de passe des bases sont propres à la préprod.
5. **Compléter `.env`** avec un éditeur, **sans afficher son contenu** et sans jamais y copier une valeur de la
   production ([4. Secrets](04-secrets.md)) :
   - Traefik : **les mêmes entrées et le même resolver que la production**, lus sur son hub (aucun secret) :
     ```bash
     docker inspect rpgplat-rpg-hub-1 --format '{{index .Config.Labels "traefik.http.routers.rpgplat-rpg-hub.entrypoints"}} {{index .Config.Labels "traefik.http.routers.rpgplat-rpg-hub.tls.certresolver"}} {{index .Config.Labels "traefik.http.routers.rpgplat-rpg-hub-http.entrypoints"}}'
     ```
     Attendu (NAS actuel) : `web-secure default web`, à reporter dans `TRAEFIK_HTTPS_ENTRYPOINT`, `TRAEFIK_CERTRESOLVER` et
     `TRAEFIK_HTTP_ENTRYPOINT`. Le défaut `websecure` n'existe pas sur ce Traefik : il ignorerait les routeurs (404).
     `up` refuse une préprod dont ces valeurs diffèrent de la production (code 2, valeurs attendues affichées) ;
   - `TRAEFIK_NETWORK=proxy-rpg-preprod` et `HUB_TRUSTED_PROXIES` = son sous-réseau
     (`docker network inspect proxy-rpg-preprod --format '{{(index .IPAM.Config 0).Subnet}}'`) ; l'installation des accès
     des agents écrit ces deux valeurs ;
   - `BACKUP_AGE_RECIPIENTS_FILE` : les clés **publiques** de Julien et de la paire age propre à la préprod
     ([agents/acces.md](agents/acces.md#compte-de-préprod-sur-le-nas)) ;
   - IA : `LLM_PROVIDER=openrouter`, une clé **de test** dans `OPENROUTER_API_KEY` et des plafonds bas
     (`MAX_COST_EUR_PER_TURN=0.05`, `MAX_COST_EUR_PER_SESSION=0.50`). Le compose active le mode gratuit strict
     (`GM_AGENTS_FREE_ONLY=true`, `rpg-gm-agents/docs/free-text-delivery.md`) : gm-agents ne démarre que si les cinq rôles
     visent un modèle gratuit à prix nul, sinon il redémarre en boucle (`MODEL_ROUTER is not set`, `free_only_model`…) :
     ```
     MODEL_ROUTER=openrouter/free
     MODEL_ARBITER=openrouter/free
     MODEL_NARRATOR=openrouter/free
     MODEL_DIRECTOR=openrouter/free
     MODEL_ARCHITECT=openrouter/free
     LLM_PRICES={"openrouter/free":{"input":0,"output":0}}
     ```
   - **jamais la clé Claude API** (`ANTHROPIC_API_KEY`, préprod seulement, DOC-17) : elle n'est écrite dans aucun `.env` ;
     l'agent de recette la fournit à chaque recette sur l'entrée standard ([agents/acces.md](agents/acces.md#clé-claude-api)) ;
   - laisser `RPG_IMAGE_TAG=preprod` et `PLATFORM_DOMAIN=preprod.jdr.yvenat.eu`.
   Attendu : `stat -c %a .env` → `600`.
6. **Documentation à jour** : `python3 scripts/check-deploiement-doc.py`. Attendu : `documentation de déploiement à jour`.
7. **Démarrer** :
   ```bash
   scripts/platform.sh -p rpgplat-preprod up
   ```
   Attendu : `contexte rpg-… @ <commit>` pour chaque dépôt, la construction des images `rpgplat-*:preprod`, puis tous
   les conteneurs `Healthy`, code 0. À cette étape, les lignes `attention : … appartient à l'UID …` et
   `note : … hub.secret absent` pour table, codex et characters sont normales : les étapes 8 et 9 les corrigent. Code 2 : un garde-fou de préprod (lire le message). Code 3 : documentation en
   retard, la corriger dans la tâche concernée.
8. **Clients du hub** (navigateur et machines), avec `HUB=rpgplat-preprod-rpg-hub-1`. Les clients navigateur :
   ```bash
   HUB=rpgplat-preprod-rpg-hub-1; D=preprod.jdr.yvenat.eu
   for c in characters codex rules table; do docker exec $HUB rpg-hub register-ui-client $c https://$c.$D/auth/callback; done
   docker exec $HUB rpg-hub register-ui-client table-presence https://table.$D/auth/presence/callback
   ```
   Attendu : cinq lignes `UI client registered: <client>`. Puis les cinq clients machine, **créés** avec leur secret
   (mêmes droits que la production ; référence : `rpg-hub/docs/identity.md`, recette `recette/support/hub.py`) :
   ```bash
   reg() { docker exec $HUB rpg-hub register-service-client "$1" --secret-file /tmp/$1.secret --global-membership --all-campaigns --grants "$2"; }
   reg table '{"rpg-hub":["hub:read","hub:membership","hub:append"],"rpg-codex":["codex:read","codex:write","codex:reveal"],"rpg-media":["media:read","media:generate"],"rpg-characters":["characters:read","characters:state"],"rpg-rules":["rules:read"],"rpg-gm-agents":["gm-agents:run"]}'
   reg gm-agents '{"rpg-hub":["hub:read","hub:membership","hub:append"],"rpg-rules":["rules:read","rules:write"],"rpg-characters":["characters:read","characters:state"],"rpg-codex":["codex:read","codex:write","codex:prepare"],"rpg-media":["media:read","media:generate","media:prepare"],"rpg-table":["table:read","table:state","table:write"]}'
   reg media '{"rpg-hub":["hub:membership"],"rpg-codex":["codex:read"]}'
   reg codex '{"rpg-hub":["hub:membership"],"rpg-media":["media:read","media:generate","media:prepare"]}'
   reg characters '{"rpg-hub":["hub:membership","hub:read"],"rpg-codex":["codex:read"],"rpg-media":["media:read","media:generate"]}'
   ```
   Attendu : cinq lignes `Service client registered: <service> (secret written to /tmp/<service>.secret, mode 600)`.
9. **Placer les secrets** sans les afficher (ils sont dans le tmpfs du hub, que `docker cp` ne lit pas). Une fois les
   accès des agents installés, ces dossiers sont sous `/var/lib/rpg-preprod/binds/hub-identity/` (variables
   `*_HUB_SECRET_DIRECTORY` et `MEDIA_HUB_TOKEN_DIRECTORY` du `.env`, [agents/acces.md](agents/acces.md#installer)) :
   remplacer `.local/hub-identity` par ce chemin, avec `sudo` :
   ```bash
   for s in table codex characters; do
     (umask 077; docker exec $HUB cat /tmp/$s.secret > .local/hub-identity/$s/hub.secret)
   done
   (umask 077; docker exec $HUB cat /tmp/media.secret > .local/hub-identity/media/hub.secret)
   docker exec $HUB cat /tmp/gm-agents.secret | python3 -c "import pathlib, re, sys; s = sys.stdin.read().strip(); p = pathlib.Path('.env'); p.write_text(re.sub(r'(?m)^GM_AGENTS_HUB_SECRET=.*$', lambda m: 'GM_AGENTS_HUB_SECRET=' + s, p.read_text()))"
   docker exec $HUB sh -c 'rm /tmp/*.secret'
   sudo chown -R 10001:10001 .local/hub-identity/table .local/hub-identity/codex .local/hub-identity/characters   # = <SERVICE>_UID
   sudo sh -c "stat -c '%u %a %n' .local/hub-identity/* .local/hub-identity/*/hub.secret .env"   # joker développé par root
   ```
   Attendu : `10001 700` pour les dossiers table, codex et characters et `10001 600` pour leur `hub.secret` (les services
   vérifient propriétaire et mode du dossier monté et du fichier) ; votre UID avec `700` pour le dossier media et `600`
   pour son `hub.secret` (`MEDIA_UID`) et pour `.env`.
   **Clé maître des fournisseurs d'IA** de la préprod, distincte de celle de la production
   ([4. Secrets](04-secrets.md#fournisseurs-dia-des-membres-clé-maître)) : la placer dans les dossiers **montés**, ceux de
   `HUB_PROVIDER_KEY_DIRECTORY` et `MEDIA_PROVIDER_KEY_DIRECTORY` du `.env` (défaut `.local/provider-key/hub` et `media`,
   créés vides par `prepare` ; accès des agents installés : `/var/lib/rpg-preprod/binds/provider-key/`, avec `sudo`,
   car l'installation ne recopie plus `.local` ensuite). Les quatre commandes de « Création » de la page des secrets,
   avec ces dossiers, `HUB_UID` et `MEDIA_UID` du `.env`, sans jamais afficher la clé ; puis :
   ```bash
   for v in HUB MEDIA; do d="$(python3 scripts/env-value.py ${v}_PROVIDER_KEY_DIRECTORY)"; d="${d:-.local/provider-key/${v,,}}"
     sudo stat -c '%u %a %n' "$d" "$d/master.key"; done
   ```
   Attendu : `HUB_UID` (dossier hub) et `MEDIA_UID` (dossier media), `700` pour les dossiers et `600` pour les deux
   `master.key`. Sans elle, la préprod démarre mais « Mes fournisseurs d'IA » refuse d'enregistrer une clé.
10. **Recréer les services** qui lisent ces secrets :
    ```bash
    scripts/platform.sh -p rpgplat-preprod up --no-deps rpg-hub rpg-media rpg-characters rpg-codex rpg-table rpg-gm-agents
    ```
    Attendu : les six conteneurs `Healthy`, code 0.
11. **Santé** : `scripts/platform.sh -p rpgplat-preprod smoke`. Attendu : que des `PASS`, code 0.
12. **Données et comptes de test** (DOC-15, DOC-16) :
    ```bash
    scripts/platform.sh -p rpgplat-preprod preprod seed
    ```
    Attendu, en une à deux minutes :
    ```
    compte preprod-admin : créé
    … (un compte par ligne, jusqu'à preprod-joueur3)
    univers universe/cote-des-brumes : « La Côte des Brumes », 10 fiches (propriétaire preprod-mj)
    partie « Le Phare des Brumes » (MJ humain) : campaign/…, hôte preprod-mj, 3 joueurs
    univers universe/cote-des-brumes-ia : « La Côte des Brumes », 10 fiches (propriétaire preprod-hote)
    partie « Le Phare des Brumes » (MJ IA) : campaign/…, hôte preprod-hote, 3 joueurs
    données de test en place ; mots de passe et liens d'invitation : .local/preprod-comptes.json (mode 600, jamais affichés)
    ```
    Les comptes sont créés par `rpg-hub bootstrap-admin` / `create-user` dans le conteneur du hub (le script répond à leurs
    invites dans un terminal) ; les univers, parties et invitations par l'API, comme le ferait un navigateur. Relancer la
    commande ne recrée rien. Le contenu est la [démo de recette](../demo-de-recette.md), lu dans le codex déployé
    (`GET /api/v1/demo`) : une fiche modifiée depuis le dernier `seed` est remise à jour, sans nouvelle révision si rien
    n'a changé. Lieux et noms des PNJ visibles des joueurs après révélation ; secrets du scénario « MJ seul ».
13. **Contrôle de la préprod** :
    ```bash
    scripts/platform.sh -p rpgplat-preprod preprod verify
    ```
    Attendu : que des `PASS`, code 0, dont `comptes du hub = preprod-admin, preprod-mj, … (aucun vrai compte)`,
    `univers du codex = universe/cote-des-brumes, universe/cote-des-brumes-ia (aucun vrai univers)` et les deux lignes
    `liste de contrôle : …` (chaque passage activé de la démo a ses étapes, chaque étape vise un passage de la démo).
    Ce que laisse la démo en deux clics du hub (compte système `@demo`, univers `universe/demo-<12 caractères hexa>`)
    n'est pas compté comme vraie donnée.
    `verify` interroge aussi le voyant de santé du hub (`GET /api/v1/health/status`, sans rien lire dans un `.env`) et
    attend jusqu'à deux minutes une première collecte. Attendu : `PASS  voyant de santé : niveau green` (ou `orange`,
    `red` : un service en panne se lit sur la page santé, ce n'est pas l'objet du contrôle). Sur
    `FAIL  voyant de santé « inconnu » : causes à regarder …`, le hub n'a pas d'état frais du collecteur :
    1. `SANTE_API_TOKEN` absent ou vide du `.env` de la pile : `scripts/platform.sh env-init` (ou ajout à la main,
       [04-secrets.md](04-secrets.md)), puis `scripts/platform.sh up` pour que le hub le relise ;
    2. conteneur `rpg-sante` arrêté : `scripts/platform.sh ps`, puis `up` ;
    3. collecte arrêtée : `scripts/platform.sh logs --since 10m rpg-sante`.
    Puis relancer `preprod verify`.
14. **Accès humain** : ouvrir `https://hub.preprod.jdr.yvenat.eu`, se connecter avec un compte de test. Les mots de passe
    se lisent sur le NAS, dans un terminal privé, avec
    `python3 -c "import json; print(json.load(open('.local/preprod-comptes.json'))['accounts']['preprod-mj']['password'])"` ;
    ne jamais les coller dans une issue, un chat ou un journal.

La préprod est prête : passer la [checklist](06-checklist-production.md).

## Mise à jour de la préprod (chaque nouvelle version)

1. `cd $PREPROD` puis, pour chaque dépôt modifié, récupérer `main` avec la clé SSH de Julien : les origines de `$PREPROD`
   sont en HTTPS avec le jeton de lecture de `root` ([agents/acces.md](agents/acces.md#compte-de-préprod-sur-le-nas)), un
   `git fetch` sans argument échoue donc faute d'identifiants :
   `git -C <dépôt> fetch git@github.com:julienyvenat/<dépôt>.git +refs/heads/main:refs/remotes/origin/main`
   (`git fetch …` sans `-C` pour `rpg-platform` ; pour tester une autre branche, la nommer à la place de `main`).
   Attendu : aucune erreur. Si un agent a déjà travaillé dans `$PREPROD` (en `root`), vérifier d'abord que tout y est à
   Julien : `sudo find . -xdev \( -path './backups/*' -o -path './.local/hub-identity/*' \) -prune -o ! -user "$(id -un)" -print | head`
   n'affiche rien (sinon `sudo chown -R "$(id -u):$(id -g)"` sur les chemins affichés).
2. Mise à jour, avec la commande de la production ([7. Migration en production](07-migration-production.md), étape 3) :
   ```bash
   scripts/platform.sh -p rpgplat-preprod deploy --yes <dépôt>=<commit à tester>…
   ```
   Attendu : `point de retour arrière : backups/rpgplat-preprod-<horodatage>` (sauvegarde faite avant toute mise à jour),
   une ligne `<dépôt> → <sha court>` par dépôt, puis `mise en production terminée`, code 0.
3. `scripts/platform.sh -p rpgplat-preprod preprod verify`. Attendu : que des `PASS`.
4. Passer la [checklist](06-checklist-production.md).

**Droits d'un client machine changés par la version** (partie « Changements » du rapport ; ex. la table reçoit
`codex:reveal` avec la carte du monde, lot 4) : avant l'étape 2, mettre à jour le client avec ses droits de l'étape 8,
**sans** `--secret-file` (le secret est gardé, rien à recopier) :
`docker exec rpgplat-preprod-rpg-hub-1 rpg-hub register-service-client table --global-membership --all-campaigns --grants '<droits de table de l'étape 8>'`.
Attendu : `Service client updated: table (secret unchanged)`.

## Remise à zéro

Pour repartir de données de test neuves (après une recette qui a tout mélangé, ou pour rejouer l'installation) :

1. `scripts/platform.sh -p rpgplat-preprod down -v`. Attendu : conteneurs et volumes `rpgplat-preprod_*` supprimés ; la
   production (`rpgplat-*`) n'est pas touchée (`docker ps --filter name=rpgplat-rpg-hub-1` la montre toujours).
2. Effacer les secrets des clients du hub effacé, devenus caducs, et rendre les dossiers à l'opérateur pour que l'étape 9
   puisse les réécrire :
   ```bash
   sudo rm -f .local/hub-identity/table/hub.secret .local/hub-identity/codex/hub.secret .local/hub-identity/characters/hub.secret
   sudo chown -R "$(id -u):$(id -g)" .local/hub-identity/table .local/hub-identity/codex .local/hub-identity/characters
   rm -f .local/hub-identity/media/hub.secret .local/preprod-comptes.json
   ls .local/hub-identity/*/
   ```
   Attendu : aucun `hub.secret` listé.
3. Reprendre l'installation à l'étape 7.

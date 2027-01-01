# Accès des agents et révocation

Principe : le **strict nécessaire** (AGD-7 à AGD-11). Chaque accès a un seul titulaire, un emplacement et une commande de
révocation. Aucune valeur de secret dans cette page ni dans Paperclip en clair : seulement des noms.

> **État au 03/12/2026** : lot 1 livré dans le dépôt : commande restreinte `deploy/preprod/agent/rpg-preprod-agent`,
> liste d'autorisations `scripts/compose-guard.py`, installation `deploy/preprod/agent/install.sh` (Julien, en root, voir
> [Installer](#installer)). Les accès n'existent sur le NAS qu'une fois l'installation lancée.

## Ce que chaque agent peut joindre

| Accès | Agent de préprod | Agent de recette | Agent de rapport |
|---|---|---|---|
| NAS, compte `rpg-preprod`, commandes de déploiement | oui (clé SSH préprod) | non | non |
| NAS, compte `rpg-preprod`, commandes de contrôle | oui | oui (clé SSH recette) | non |
| Clé Claude API de préprod | non | oui | non |
| Dépôts Git `julienyvenat/rpg-*` en lecture | oui | oui | oui |
| Écriture Git (branche `docs/deploiement-ecart/…` de `rpg-platform`) | non | oui | non |
| Production (dossier, `.env.production`, projet `rpgplat`, base, conteneurs, sauvegardes) | **non** | **non** | **non** |

## Où tournent les agents

Les agents tournent dans le conteneur d'exécution de Paperclip (utilisateur `node`, sans socket Docker). Ce conteneur ne
monte ni le dossier de production, ni le dossier de la préprod, ni aucun `.env` : il n'y a **aucun secret de production**
dans leur environnement (AGD-8). Le NAS n'est joignable que par SSH, avec les clés ci-dessous.

À ne jamais faire, même « pour dépanner » : monter un dossier du NAS ou `/var/run/docker.sock` dans le conteneur
Paperclip, ou y copier un `.env`. L'accès à Docker vaut un accès administrateur au NAS, donc à la production.

## Compte de préprod sur le NAS

- Utilisateur système `rpg-preprod` (dossier `/var/lib/rpg-preprod`, propriété de `root`), sans mot de passe (`*`,
  connexion par clé seulement ; pas `passwd -l`, car sshd refuse aussi les clés d'un compte verrouillé), **hors** des groupes `docker`, `sudo`, `adm`, `administrators` et `lxd` : il ne peut
  pas lancer Docker lui-même. Il n'a **aucun terminal** : chacune de ses clés force la commande restreinte, il ne peut
  donc ni lister un dossier, ni lire un fichier du NAS, ni lancer autre chose.
- `$PREPROD` ([5. Mise en préprod](../05-mise-en-preprod.md)) reste au compte de Julien ; `rpg-preprod` n'y accède
  qu'à travers la commande restreinte, et lit son `.env` (640, groupe `rpg-preprod`) pour rendre la configuration
  compose (la commande restreinte refuse, avec la correction à faire, s'il ne l'est plus : un `sed -i` ou un éditeur qui
  réécrit le fichier lui redonne le groupe de Julien). Les secrets de la production (`.env*`, `.local/`, `backups/` du dossier de production) doivent rester
  **illisibles** par `rpg-preprod` : l'installation le vérifie.
- Une seule règle `sudo` (`/etc/sudoers.d/rpg-preprod-agent`), sans mot de passe, vers la **commande restreinte**
  `/usr/local/sbin/rpg-preprod-agent preprod|recette`, propriété de `root`, en 755. Cette commande :
  - travaille toujours dans `$PREPROD` (lu dans `/etc/rpg-preprod/agent.conf`) avec `-p rpgplat-preprod` ; elle refuse
    si le `.env` de `$PREPROD` n'est pas celui d'une préprod (`RPG_IMAGE_TAG=preprod`, domaine `preprod.*`) ;
  - n'accepte que les sous-commandes du rôle de la clé (tableau ci-dessous), avec des arguments vérifiés un à un : aucun
    `-p`, aucun chemin, aucune option ne passe (code 64, `refus : …`) ;
  - ne déploie qu'un commit **contenu dans `origin/main`** du dépôt concerné, après `git fetch` depuis
    `https://github.com/julienyvenat/<dépôt>` (autre origine refusée) ;
  - lance sa **propre copie** de `platform.sh` et des scripts appelés, installée par Julien dans
    `/usr/local/lib/rpg-preprod/` (propriété de `root`) à un commit relu de `main`, jamais celle de `$PREPROD`, que le
    code déployé peut changer : `RPG_PLATFORM_ROOT=$PREPROD` sépare le dossier de travail des scripts, et
    `RPG_AGENT_GUARD=1` empêche `deploy` de relancer les scripts de la version déployée ;
  - lance Git en root avec un environnement durci (aucun crochet `core.hooksPath=/dev/null`, `core.fsmonitor=false`,
    configuration globale ignorée, HTTPS seulement), et tout Python de l'hôte en mode isolé (`python3 -I`) : un fichier
    `json.py` ou `tarfile.py` versionné dans `$PREPROD` n'est jamais importé ;
  - refuse d'agir, et alerte après une action, si un chemin que root lit ou écrit (`.env`, `.local/…`, `.build`,
    `backups`, `deploy/…`, `compose*.yaml`, les dossiers des sept dépôts de services) est un lien symbolique, ou si un
    dépôt manque ; `platform.sh` refait ce contrôle après **chaque** `git checkout` et avant chaque appel à compose
    (code 5), et refuse aussi **tout lien symbolique versionné** dans les huit dépôts, tout fichier versionné sous
    `.local`, `.build` ou `backups`, et tout lien présent sous `.local` ou `backups` : root n'écrit jamais à travers un
    lien (les écritures de la recette et des comptes de test sont de plus ouvertes en `O_NOFOLLOW`) ;
  - pour **chaque** appel à compose (y compris la recréation de gm-agents par la recette Claude API) : refuse un fichier
    source qui ferait lire un autre fichier (`include`, `extends`, `env_file`, `label_file`, contrôle textuel) ; fait
    rendre la configuration (`docker compose config`) par le compte `rpg-preprod`, qui ne lit aucun secret de la production
    (un `include` ou un `env_file` qui y pointerait échoue) ; applique au rendu la **liste d'autorisations**
    `scripts/compose-guard.py` ; puis lance compose sur **ce rendu**, figé dans un fichier de root : aucun fichier de
    `$PREPROD` ne peut changer entre le contrôle et le démarrage. Pour la recette, la clé Claude API n'entre pas dans le
    rendu : elle n'est lue qu'au lancement. Tout `$` du rendu doit être doublé (sinon il serait réinterpolé au
    lancement). Tout ce qui n'est pas explicitement permis est refusé (code 5), avant tout démarrage. La liste refuse
    notamment :
    - tout montage de l'hôte qui n'est pas l'un de `postgres-init` et `hub-identity/<service>` sous
      `/var/lib/rpg-preprod/binds/` (dossier de root **hors** de `$PREPROD`, rempli par l'installation), sans lien
      symbolique, **en lecture seule** et sans création par Docker. Aucun chemin de `$PREPROD` n'est monté : ni un
      conteneur ni un commit de `main` ne peut y poser un lien que Docker suivrait au redémarrage d'un conteneur (un
      socket reste joignable même monté en lecture seule) ;
    - `env_file`, `secrets`, `configs`, `include` ; un contexte de construction ou un Dockerfile hors de `$PREPROD`
      (liens suivis), dans un `.git` ou un dossier qui en contient un ; `additional_contexts`, `build.secrets`,
      `build.ssh`, `build.network`, un contexte distant ;
    - un réseau `external` autre que `proxy-rpg`, un réseau ou un volume dont le nom n'est pas celui du projet
      (`rpgplat-preprod_*`), un volume externe ou à options (`driver_opts`) ;
    - toute clé de service hors liste : `privileged`, `cap_add`, `devices`, `pid`, `ipc`, `network_mode`,
      `userns_mode`, `volumes_from`, `ports`, `container_name`, `sysctls`… ; `security_opt` autre que
      `no-new-privileges` ; tout réglage d'un réseau de service (`aliases`, adresse fixe), sauf les alias du relais
      `rpg-relais` sur le réseau Traefik, limités aux noms des sept services de la préprod
      ([relais interne](../03-prerequis.md#relais-interne-entre-services)) ;
    - une image construite autre que `rpgplat-<service>:preprod`, une image `rpgplat-*` de la production (registre
      compris) ou désignée par empreinte, et un Dockerfile qui en cite une ;
    - une étiquette Traefik (casse ignorée, comme Traefik) dont le nom n'est pas `rpgplat-preprod-*`, une règle qui ne commence pas par
      ``Host(`….preprod.jdr.yvenat.eu`)`` (ou qui l'élargit par `||`), un routage TCP ou UDP, un
      `traefik.docker.network` autre que `proxy-rpg`, une étiquette `com.docker.compose.*`.

    Sans ce contrôle, un commit de `main` lancé en root pourrait lire le dossier de production, rejoindre le réseau de
    sa base, réutiliser ses volumes, remplacer ses images ou capter son trafic ;
  - vide les caches BuildKit (`RUN --mount=type=cache`, partagés avec la production par le même démon Docker) avant et
    après chaque construction de la préprod : la production ne réutilise jamais ce qu'un Dockerfile de `main` y a écrit ;
  - `recette-demo` construit hors compose l'image de capture `rpg-recette-capture` depuis
    `recette/demo/capture.Dockerfile` de la copie installée (jamais de la préprod) : image Playwright épinglée par
    empreinte, plus le paquet `playwright` de PyPI ;
  - n'exécute qu'une action à la fois (verrou ; `etat` n'est jamais bloqué) ;
  - `deployer` refuse, avant toute action, un commit dont la CI GitHub Actions n'est pas finie et verte : un job en
    échec, en cours, aucun job `pytest` réussi (commit d'avant la CI), limite d'appels atteinte (heure de relance
    donnée) ou API GitHub illisible (CI-10). Il lit les check-runs du
    commit par l'API publique de GitHub, sans jeton (dépôts publics) ;
  - prend ses scripts dans sa **copie installée** (`/usr/local/lib/rpg-preprod`, commit dans `VERSION`), pas dans la
    préprod : un changement de `scripts/`, `deploy/`, `recette/` ou `sante/` n'agit qu'après une réinstallation.
    `deployer rpg-platform=<commit>` et `recette-demo`, `recette-claude`, `recette-demo-manuel` sont refusés
    (« copie installée … en retard ») tant que la copie est plus ancienne que ce rpg-platform pour ces dossiers ;
    `etat` le dit sur sa dernière ligne (« à jour » ou « EN RETARD »). Julien relance alors l'installation ci-dessous ;
  - écrit chaque appel dans le journal du NAS (voir [Journal](#journal)).
- Docker sans root (rootless) n'est pas retenu : la préprod doit rejoindre le réseau `proxy-rpg` du Traefik du NAS, qui
  appartient au Docker de root.
- Deux clés SSH dans `/var/lib/rpg-preprod/.ssh/authorized_keys` (propriété de `root`, non modifiable par le compte),
  chacune limitée par `restrict,command="sudo -n /usr/local/sbin/rpg-preprod-agent <rôle>"` (ni terminal, ni tunnel,
  ni redirection) ; `sshd` autorise le compte par `/etc/ssh/sshd_config.d/rpg-preprod.conf` (`AllowUsers rpg-preprod`
  et `Match User` sans terminal ni redirection) :

| Clé | Rôle passé à la commande | Sous-commandes autorisées |
|---|---|---|
| clé préprod | `preprod` | `etat`, `sauvegarder`, `deployer <dépôt>=<commit>…`, `donnees-de-test`, `sante`, `test-restauration`, `remettre <sauvegarde>`, `journaux <début> <fin>` |
| clé recette | `recette` | `etat`, `sante`, `securite-roles`, `recette-claude <modèle> <plafond>`, `recette-demo [--graine <n>] [--casser <étape>] [--claude <modèle> <plafond>]`, `recette-demo-suivi <exécution>`, `recette-demo-capture <exécution> <étape>`, `recette-demo-manuel`, `recette-fournisseurs <plafond>`, `recette-fournisseurs-suivi <exécution>`, `banc-manipulation <modèle> <plafond>`, `banc-manipulation-suivi <exécution>`, `journaux <début> <fin>` |

`remettre <sauvegarde>` prend un nom `rpgplat-preprod-AAAAMMJJTHHMMSS` de `$PREPROD/backups/` (aucun chemin) et
restaure cette sauvegarde **de la préprod**, chiffrée aussi pour la paire age propre à la préprod : son identité privée
est lisible par `root` seulement (`/etc/rpg-preprod/age-identity.txt`) et n'a rien à voir avec celle de Julien, qui reste
sur son poste. La clé publique de cette paire figure donc dans `BACKUP_AGE_RECIPIENTS_FILE` du `.env` de `$PREPROD`.
Avant `remettre`, chaque version du `MANIFEST` de la sauvegarde doit être un commit de `origin/main`.
Après chaque action, la commande rend au propriétaire de `$PREPROD` ce que `root` y a créé (`.build`, `.git`, comptes de
test…), sans suivre de lien ni toucher un fichier à plusieurs liens physiques ; `backups/`, `.local/hub-identity/` et
`.local/provider-key/` gardent leurs propriétaires. Git, `up` et `deploy` lancés par Julien restent donc possibles.
`test-restauration` lance `preprod restore-test` avec cette même identité (case 7 de la checklist) : sauvegarde,
renommage de la campagne du MJ, restauration, nom d'avant revenu, santé.
`recette-claude <haiku|sonnet> <plafond>` refuse un plafond nul ou supérieur à 2 $ (Haiku) ou 10 $ (Sonnet) ; la clé
arrive sur l'entrée standard, que la commande transmet telle quelle à la recette sans l'écrire nulle part.
`recette-fournisseurs <plafond>` (recette des fournisseurs d'IA) refuse un plafond nul ou supérieur à 1 $ et toute autre
option ; même clé, même entrée standard ([`../../recette-fournisseurs-ia.md`](../../recette-fournisseurs-ia.md)).
Elle dure plus que l'outil de l'agent (environ une minute par tour) : la commande la lance **en arrière-plan**, répond
`exécution : recette-fournisseurs-AAAAMMJJTHHMMSSZ` et rend la main. La recette garde le verrou de la préprod jusqu'à sa
fin, même si la connexion SSH est coupée : aucune autre commande à verrou ne joue pendant ce temps (« préprod occupée »).
`recette-fournisseurs-suivi <exécution>` (lecture seule, sans verrou) affiche sa sortie, gardée dans
`/var/log/rpg-preprod/recette-fournisseurs/<exécution>.log`, et rend son code : celui de la recette quand la dernière
ligne est `fin : code N`, **75** tant qu'elle tourne, **70** si elle s'est arrêtée sans fin (NAS redémarré, processus tué).
`banc-manipulation <haiku|sonnet> <plafond>` (banc de manipulation du MJ IA, case 10 de la checklist) a les plafonds
de `recette-claude` et la même clé sur l'entrée standard ([`../../banc-manipulation.md`](../../banc-manipulation.md)).
Comme la recette des fournisseurs, il tourne **en arrière-plan** (réponse `exécution : banc-manipulation-AAAAMMJJTHHMMSSZ`),
garde le verrou jusqu'à sa fin, et `banc-manipulation-suivi <exécution>` affiche sa sortie
(`/var/log/rpg-preprod/banc-manipulation/`) avec les mêmes codes (75 en cours, 70 interrompu, sinon celui du banc).
`recette-demo` n'accepte que `--graine <nombre>`, `--casser <étape>` (identifiant de la liste de contrôle) et
`--claude <haiku|sonnet> <plafond>` (mêmes plafonds que `recette-claude`, clé sur l'entrée standard) : aucun chemin,
aucun projet. Il recrée gm-agents au faux fournisseur (`deploy/preprod/recette-demo.yaml`) le temps de la démo,
puis sans cette surcharge, et range les résultats dans `$PREPROD/.local/recettes-demo/`. Elle peut dépasser 10 minutes,
plus que le run de l'agent de recette (YVE-308) : comme la recette des fournisseurs, elle tourne **en arrière-plan**
(réponse `exécution : demo-AAAAMMJJTHHMMSSZ`, clé lue sur l'entrée standard seulement avec `--claude`), garde le verrou
jusqu'à sa fin, et `recette-demo-suivi <exécution>` affiche sa sortie (`/var/log/rpg-preprod/recette-demo/`) avec les
mêmes codes (75 en cours, 70 interrompue, sinon celui de la démo). `recette-demo-capture` rend sur
la sortie standard le PNG d'une étape échouée, désigné par le nom `recette-demo-AAAAMMJJTHHMMSSZ` que le rapport de la
démo donne à son exécution (pas le nom `demo-…` du suivi) et son étape (aucun chemin, aucun lien suivi). `recette-demo-manuel` affiche la liste à cocher de Julien.
`journaux <début> <fin>` (UTC, `AAAA-MM-JJTHH:MMZ`, fenêtre de 2 h au plus dans les 7 derniers jours) lit, sans verrou
ni modification, les journaux des seuls conteneurs `rpgplat-preprod-*` et n'en garde que les avertissements, erreurs,
réponses 5xx et traces d'exception (150 lignes par service au plus) ; avant affichage, la commande masque toute valeur
du `.env` de la préprod (8 caractères ou plus), les jetons JWT, `Bearer`, clés d'API connues et les champs
`password`, `secret`, `token`, `key`… C'est ce que les agents joignent à un passage en échec (boucle de correction,
`enchainement.md`).

La commande accède au dépôt GitHub avec un jeton fin en lecture seule (le même type que `jdr-deploiement/github-lecture`)
rangé dans `/etc/rpg-preprod/git-credentials` (root, 600) : les origines de `$PREPROD` sont en HTTPS.

## Installer

Par Julien, en root, sur le NAS, après relecture et fusion du lot 1, depuis un clone de `rpg-platform` à jour (jamais
depuis le dossier de la préprod), puis **à nouveau après chaque fusion qui touche `scripts/`, `deploy/`, `recette/` ou
`sante/`** : sans quoi la commande refuse de déployer ce rpg-platform ou d'y jouer la démo (voir plus haut) :

```bash
git fetch && sudo bash deploy/preprod/agent/install.sh --preprod <dossier de la préprod> \
  --production <dossier de production> --commit <commit de main>
```

L'installation copie `deploy/postgres/init` du commit installé et les dossiers `.local/hub-identity/*` de la préprod
(propriétaires conservés) dans `/var/lib/rpg-preprod/binds/`, et règle `POSTGRES_INIT_DIRECTORY`,
`MEDIA_HUB_TOKEN_DIRECTORY` et `*_HUB_SECRET_DIRECTORY` du `.env` de la préprod vers eux ; les conteneurs les montent à leur
prochaine recréation (le prochain `deployer`). De même pour la clé maître des fournisseurs d'IA : `.local/provider-key/{hub,media,gm-agents}`
s'il existe, sinon un dossier vide (700, `HUB_UID` / `MEDIA_UID` / `GM_AGENTS_UID`), monté par `HUB_PROVIDER_KEY_DIRECTORY`,
`MEDIA_PROVIDER_KEY_DIRECTORY` et `GM_AGENTS_PROVIDER_KEY_DIRECTORY` ; sans `master.key`, l'enregistrement des clés d'IA reste désactivé en préprod. Pour
l'activer, Julien y place la clé (`sudo install -o <UID> -m 600 …/master.key`, [4. Secrets](../04-secrets.md)). Attendu : neuf étapes `== …`, l'essai local (`docker ps` refusé, `etat` accepté, deux lignes du journal), puis la liste
des actions restantes : relancer `sshd` (`sudo systemctl reload ssh`), copier les deux clés privées de
`/root/rpg-preprod-cles/` dans Paperclip Secrets puis les effacer (`shred -u`), ajouter la clé publique age de la préprod
à `BACKUP_AGE_RECIPIENTS_FILE`, et la clé d'hôte du NAS à donner aux agents (`known_hosts`). Le script demande le jeton
GitHub de lecture sans l'afficher. Le relancer est sans risque (il garde le jeton, l'identité age et les clés publiques
des agents, même après l'effacement des clés privées) ; c'est aussi ainsi qu'on met à jour la copie des scripts
après une modification de la commande, de `platform.sh` ou de la liste d'autorisations (nouveau commit relu).

Le NAS est joignable depuis le conteneur Paperclip en SSH (port 22) à `192.168.0.4` et `172.17.0.1`.

### Réseau Traefik de la préprod

La préprod ne partage pas le réseau `proxy-rpg` des services de la production : un conteneur de la préprod les
joindrait en direct, sans Traefik (ni limitation de débit, ni `HUB_TRUSTED_PROXIES`). Avant l'installation, Julien crée
un réseau propre à la préprod et y relie le seul Traefik :

```bash
docker network create proxy-rpg-preprod
# /home/julieny/docker/docker-compose.yml : ajouter proxy-rpg-preprod aux réseaux du service traefik
# et le déclarer (external: true, name: proxy-rpg-preprod), comme proxy-rpg ; puis :
cd /home/julieny/docker && docker compose up -d traefik
docker network inspect proxy-rpg-preprod --format '{{range .Containers}}{{.Name}} {{end}}'
```

Attendu : `traefik`. L'installation refuse `proxy-rpg`, un réseau absent ou relié à autre chose que `traefik` et la
préprod, puis règle `TRAEFIK_NETWORK` et `HUB_TRUSTED_PROXIES` (sous-réseau de ce réseau) dans le `.env` de la préprod ;
la commande restreinte refuse aussi `proxy-rpg` et, à chaque appel, un réseau relié à autre chose que `traefik` et la
préprod. Les conteneurs de la préprod changent de réseau au prochain
`deployer`.

### Limites connues

- **Connexions au hub** : le hub accepte 30 connexions par adresse IP en 15 minutes (10 par compte). Un passage en
  consomme environ 27 depuis le NAS (`donnees-de-test`, `sante` deux fois, `test-restauration`, `securite-roles`).
  Pendant un passage, Julien ne lance ni `preprod verify` ni `preprod roles` ; une connexion refusée pour cette raison
  échoue tout de suite en donnant le délai à attendre.
- **Images de la production** : un Dockerfile peut encore composer le nom d'une image de la production par des `ARG` et
  la lire pendant la construction. Ces images ne contiennent que du code, sans secret (les secrets sont dans `.env`).
- **Construction simultanée** : une construction de la production lancée par Julien **pendant** une construction de
  la préprod pourrait encore réutiliser son cache BuildKit avant qu'il soit vidé. Ne pas construire la production
  pendant un passage en préprod.
- **API de Traefik** : la préprod joint Traefik sur son réseau. Avec `api.insecure = true` (cas du NAS au 03/12/2026,
  `/home/julieny/docker/traefik.toml`, avec `debug = true`), son API en lecture seule et ses pages `pprof` répondent sur
  le port 8080 de tous ses réseaux : la configuration de routage est lisible (pas de secret, aucune écriture).
  Recommandé (Julien) : `insecure = false`, `debug = false`, et le tableau de bord par un routeur protégé.
- **Builder BuildKit** : la purge vise le builder par défaut de root ; un builder dédié à la préprod
  (`docker buildx create --name rpg-preprod`) supprimerait tout partage de cache, à envisager.
- **Contrôle textuel des sources** : une clé `include` écrite autrement en YAML (échappement, clé complexe) échappe au
  contrôle textuel ; le rendu par `rpg-preprod` la limite aux fichiers lisibles par tous (point suivant).
- **Fichiers lisibles par tous** : le rendu par `rpg-preprod` lit tout fichier du NAS lisible par tous. Un secret doit
  donc toujours être en 600 (ou sans lecture pour « autres ») ; l'installation ne vérifie que le dossier de production.

## Secrets Paperclip

Créés par Julien dans Paperclip Secrets, liés chacun à **un seul** agent (lien `env.` = variable d'environnement de
l'agent ; lien `access.` = lisible à la demande par l'API, jamais dans l'environnement).

| Secret Paperclip | Contenu | Agent | Lien |
|---|---|---|---|
| `jdr-deploiement/ssh-preprod` | clé SSH privée « préprod » | Agent de préprod | `env.JDR_PREPROD_SSH_KEY` |
| `jdr-deploiement/ssh-recette` | clé SSH privée « recette » | Agent de recette | `env.JDR_RECETTE_SSH_KEY` |
| `jdr-deploiement/claude-api-preprod` | clé Claude API de préprod | Agent de recette | `access.claude_api_preprod` |
| `jdr-deploiement/github-lecture` | jeton GitHub fin, lecture seule (*Contents*, *Actions*, *Metadata*) des dépôts `rpg-*` | Agent de préprod, Agent de rapport ; Agent de recette | `env.JDR_GITHUB_TOKEN` ; pour la recette `env.JDR_GITHUB_READ_TOKEN` |
| `jdr-deploiement/github-recette` | jeton GitHub fin, lecture + écriture `rpg-platform` | Agent de recette | `env.JDR_GITHUB_TOKEN` |

Un jeton GitHub fin a les mêmes droits sur tous ses dépôts : celui de la recette, en écriture sur `rpg-platform`, ne peut
pas lire les autres. La recette lit donc la CI des sept autres dépôts (case 2) avec le jeton de lecture, sous un autre nom.

L'adresse du NAS et le nom du compte ne sont pas secrets : ils figurent dans les consignes.

### Clé Claude API

- Liée en `access.` et **jamais** en `env.` : sous le nom `ANTHROPIC_API_KEY`, Claude Code l'utiliserait pour la session
  de l'agent lui-même.
- L'agent de recette la lit et la passe **sur l'entrée standard** de la commande SSH **dans une seule commande**, sans
  jamais l'afficher (sinon elle entrerait dans la transcription de l'exécution) :
  ```bash
  curl -sf -X POST -H "Authorization: Bearer $PAPERCLIP_API_KEY" \
    "$PAPERCLIP_API_BASE/api/agents/me/secrets/claude_api_preprod/value" | jq -r .value \
    | ssh -i "$CLE" rpg-preprod@<NAS> recette-claude <modèle> <plafond>
  ```
  La démo de recette jouée par Claude API se lance de la même façon, en remplaçant la fin par
  `recette-demo --claude <modèle> <plafond>`, la recette des fournisseurs d'IA par `recette-fournisseurs <plafond>`, et le
  banc de manipulation par `banc-manipulation <modèle> <plafond>`.
  `recette-claude` transmet son entrée standard à `scripts/platform.sh -p rpgplat-preprod recette-claude <modèle>
  <plafond>` (sa copie de `/usr/local/lib/rpg-preprod/`), qui recrée gm-agents avec la clé le temps de la recette puis
  sans elle ([`../../recette-claude-api.md`](../../recette-claude-api.md)).
  Elle n'est écrite ni sur le disque du NAS, ni dans le `.env` de la préprod, ni dans un commentaire. L'agent de préprod,
  qui gère ce `.env`, ne peut donc jamais la lire (AGD-9).
- Plafonds (CDC « Claude API pour les tests et la préprod ») : **2 $** par lancement en Haiku, **10 $** en Sonnet,
  **20 $** par jour. La commande restreinte refuse un plafond supérieur et un lancement qui dépasserait le total du jour ;
  l'agent de recette vérifie aussi le total du jour dans le journal avant de lancer. Le nom de la variable lue par
  `rpg-gm-agents` et le garde-fou de la production sont fixés par ce CDC et documentés dans
  [4. Secrets](../04-secrets.md#gm-agents-mj-ia).

## Droits Git

- `jdr-deploiement/github-lecture` : **jeton GitHub fin** (fine-grained) créé par Julien, expiration 90 jours, limité
  aux dépôts `julienyvenat/rpg-*`, permissions `Contents: read`, `Actions: read`, `Pull requests: read`,
  `Metadata: read`. Un jeton fin ne dépasse jamais ses permissions, même créé par un administrateur.
- `jdr-deploiement/github-recette` : jeton fin **du compte de Julien**, limité au seul dépôt `rpg-platform`, permissions
  `Contents: write`, `Pull requests: write`, `Metadata: read` (la recette lit la CI des autres dépôts avec le jeton de
  lecture, `JDR_GITHUB_READ_TOKEN`). **Décision de Julien du 04/12/2026**, après le test d'accès A8 (YVE-275) : pas de
  compte GitHub machine. Conséquence assumée : les poussées et PR de l'agent apparaissent sous le compte `julienyvenat` ;
  ses commits se distinguent par leur auteur Git, « Agent de recette JDR ». Le jeton ne dépasse pas ses permissions :
  aucun autre dépôt, aucun réglage du compte.
- **Protection de `main`** : les dépôts sont publics depuis le 14/12/2026 et la branche `main` de chacun est protégée
  par Julien ([intégration continue](../integration-continue.md)) : vérifications `pytest` (workflow `tests`) et
  `rapides` (workflow `verifications`) obligatoires, sans contournement possible, même pour un administrateur. Le jeton
  de recette ne peut donc ni pousser sur `main` un commit non vérifié ni fusionner une PR rouge. L'interdiction **formelle** demeure : l'agent de recette ne
  modifie jamais `main` sans PR, ne fusionne jamais, ne pousse que des branches `docs/deploiement-ecart/…` qui ne
  touchent que `docs/deploiement/` ; Julien relit et fusionne lui-même. Les jetons de l'agent de préprod et de l'agent
  de rapport sont en lecture seule. Contrôle : un commit d'auteur « Agent de recette JDR » ailleurs que sur
  `docs/deploiement-ecart/**` se voit dans l'historique du dépôt (`git log --format='%an %s' origin/main`) ; il entraîne
  la révocation de son jeton.
- L'identité GitHub gérée par Paperclip (celle des agents de développement) **n'est pas** donnée aux trois agents : leurs
  consignes n'utilisent que `JDR_GITHUB_TOKEN`. Le lot 2 vérifie qu'elle est bien désactivée pour eux.
- Limite connue : GitHub ne restreint pas une branche à un dossier. Le
  confinement de l'agent de recette tient à sa consigne et à la relecture de sa PR, qui ne doit modifier que
  `docs/deploiement/`.

## Journal

Deux traces, consultables par Julien (AGD-11) :

1. **Le passage dans Paperclip** : chaque agent y commente chaque étape (commande, résultat attendu, résultat obtenu,
   horodatage UTC). Les exécutions Paperclip gardent en plus la transcription complète de chaque session.
2. **Le journal du NAS** `/var/log/rpg-preprod/agents.log`, écrit par la commande restreinte (écriture par `root`,
   lecture par le groupe `rpg-preprod`) : une ligne `code=début` au lancement d'une action acceptée, puis une ligne de
   fin, par exemple
   `2026-12-03T10:15:02Z role=preprod user=rpg-preprod client=172.18.0.5 code=0 commande='deployer rpg-hub=1a2b3c4'`, et
   `note='…'` pour un refus (code 64, une seule ligne). Un début sans fin est une action tuée ou encore en cours. L'entrée standard (la clé Claude API) n'y figure jamais.

## Révoquer

| Accès | Révocation | Effet |
|---|---|---|
| Clé SSH d'un agent | Supprimer sa ligne de `/var/lib/rpg-preprod/.ssh/authorized_keys` (en root) | Immédiat |
| Compte de préprod entier | `sudo bash deploy/preprod/agent/install.sh --revoquer` (compte verrouillé, règle `sudo` et `authorized_keys` supprimés) | Immédiat, pour les deux clés |
| Secret Paperclip | Retirer son lien sur l'agent (Paperclip, agent, Secrets), puis supprimer le secret | Dès la prochaine exécution |
| Clé Claude API | La révoquer dans la console Anthropic, puis supprimer `jdr-deploiement/claude-api-preprod` | Immédiat |
| Jeton GitHub | Le révoquer dans GitHub (Settings, Developer settings, Fine-grained tokens), puis supprimer le secret Paperclip | Immédiat |
| Agent | Le mettre en pause dans Paperclip ; le supprimer après avoir révoqué ses accès | Immédiat |

**Tout couper en urgence**, dans cet ordre : mettre les trois agents en pause, verrouiller `rpg-preprod`, révoquer la clé
Claude API et les deux jetons GitHub. Puis lire le journal du NAS et les passages en cours. Aucun de ces accès ne donne la
production ; le seul chemin indirect, du code de `main` lancé en `root` par la commande restreinte, est fermé par la
liste d'autorisations appliquée à `docker compose config` ci-dessus, vérifiée par le test A17
(`tests/test_compose_guard.py`).

Renouvellement : les jetons GitHub expirent tous les 90 jours ; on en crée un nouveau, on met à jour le secret Paperclip
(nouvelle version), on révoque l'ancien. Les clés SSH et la clé Claude API se renouvellent de la même façon.

# Accès des agents et révocation

Principe : le **strict nécessaire** (AGD-7 à AGD-11). Chaque accès a un seul titulaire, un emplacement et une commande de
révocation. Aucune valeur de secret dans cette page ni dans Paperclip en clair : seulement des noms.

> **État au 01/12/2026** : cible du lot 1 (compte, commande restreinte, clés, jetons, journal du NAS). Les noms de
> commandes ci-dessous sont le contrat que le lot 1 met en place ; s'il les change, il corrige cette page.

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

- Utilisateur `rpg-preprod`, sans mot de passe (connexion par clé seulement), **hors** des groupes `docker`,
  `administrators` et `sudo` : il ne peut pas lancer Docker lui-même.
- Le dossier de la préprod `$PREPROD` ([5. Mise en préprod](../05-mise-en-preprod.md)) lui appartient. Le dossier de
  production appartient au compte de Julien, en mode 700 : `rpg-preprod` ne peut ni le lister ni lire `.env.production`.
- Une seule règle `sudo`, sans mot de passe, vers la **commande restreinte** `/usr/local/sbin/rpg-preprod-agent`,
  propriété de `root`, en 755, non modifiable par `rpg-preprod`. Cette commande :
  - travaille toujours dans `$PREPROD` avec `-p rpgplat-preprod` ; elle refuse tout autre projet, et refuse si le `.env`
    de `$PREPROD` contient `RPG_IMAGE_TAG` différent de `preprod` ;
  - n'accepte que les sous-commandes de la clé utilisée (tableau ci-dessous) ;
  - ne déploie qu'un commit **contenu dans `origin/main`** du dépôt concerné (sinon refus) ;
  - lance sa **propre copie** de `platform.sh` et des scripts appelés, installée par Julien dans
    `/usr/local/lib/rpg-preprod/` (propriété de `root`), jamais celle de `$PREPROD`, que le code déployé peut changer ;
  - avant tout `up` ou `run`, lit `docker compose -p rpgplat-preprod config` et applique une **liste d'autorisations** :
    tout chemin de l'hôte qui y figure (montage `bind`, `build.context`, `additional_contexts`, `env_file`, `secrets` et
    `configs` en `file:`) est résolu avec `realpath -e` (liens symboliques suivis, chemin introuvable refusé) et doit se
    trouver sous `realpath $PREPROD` : un lien versionné qui pointe hors de la préprod est ainsi refusé ; seul le réseau Traefik `proxy-rpg` est accepté en `external` ;
    le projet et les volumes sont ceux de la préprod ; `docker.sock`, `privileged`, `cap_add`, `devices` et
    `pid`/`network_mode`/`ipc`/`userns_mode` en `host` sont refusés. Tout autre cas est refusé. Sans ce contrôle, un
    commit de `main` lancé en `root` pourrait lire le dossier de production (montage, `env_file`, contexte de
    construction) ;
  - écrit chaque appel dans le journal du NAS (voir [Journal](#journal)).
- Si le NAS le permet, un Docker **sans root** (rootless) propre à `rpg-preprod` remplace la règle `sudo` et isole mieux
  la préprod : le lot 1 choisit et documente ici la solution retenue.
- Deux clés SSH dans `~rpg-preprod/.ssh/authorized_keys`, chacune limitée par
  `command="/usr/local/sbin/rpg-preprod-agent <rôle>",no-pty,no-port-forwarding,no-agent-forwarding,no-X11-forwarding` :

| Clé | Rôle passé à la commande | Sous-commandes autorisées |
|---|---|---|
| clé préprod | `preprod` | `etat`, `sauvegarder`, `deployer <dépôt>=<commit>…`, `donnees-de-test`, `sante`, `remettre <sauvegarde>` |
| clé recette | `recette` | `etat`, `sante`, `securite-roles`, `recette-claude <modèle> <plafond>` |

`remettre` restaure une sauvegarde **de la préprod** chiffrée pour la paire age propre à la préprod : son identité privée
est lisible par `root` seulement (`/etc/rpg-preprod/`) et n'a rien à voir avec celle de Julien, qui reste sur son poste.
Dans le `.env` de `$PREPROD`, `BACKUP_AGE_RECIPIENT` est donc la clé publique de cette paire.

## Secrets Paperclip

Créés par Julien dans Paperclip Secrets, liés chacun à **un seul** agent (lien `env.` = variable d'environnement de
l'agent ; lien `access.` = lisible à la demande par l'API, jamais dans l'environnement).

| Secret Paperclip | Contenu | Agent | Lien |
|---|---|---|---|
| `jdr-deploiement/ssh-preprod` | clé SSH privée « préprod » | Agent de préprod | `env.JDR_PREPROD_SSH_KEY` |
| `jdr-deploiement/ssh-recette` | clé SSH privée « recette » | Agent de recette | `env.JDR_RECETTE_SSH_KEY` |
| `jdr-deploiement/claude-api-preprod` | clé Claude API de préprod | Agent de recette | `access.claude_api_preprod` |
| `jdr-deploiement/github-lecture` | jeton GitHub fin, lecture seule | Agent de préprod, Agent de rapport | `env.JDR_GITHUB_TOKEN` |
| `jdr-deploiement/github-recette` | jeton GitHub fin, lecture + écriture `rpg-platform` | Agent de recette | `env.JDR_GITHUB_TOKEN` |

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
- `jdr-deploiement/github-recette` : jeton fin d'un **compte GitHub machine distinct** (par exemple
  `jdr-recette-bot`), collaborateur en lecture sur les huit dépôts et en écriture sur `rpg-platform` seulement ; mêmes
  permissions que ci-dessus plus `Contents: write` et `Pull requests: write` sur `rpg-platform`. Pas un jeton du compte de
  Julien : il agirait en son nom, avec ses exceptions.
- **Règles de dépôt** (rulesets GitHub) :
  - sur `main` des huit dépôts : modification seulement par PR, poussée directe et suppression interdites ; seuls Julien
    et l'identité GitHub des agents de développement peuvent fusionner (liste d'exceptions de « Restrict updates ») ;
  - sur `rpg-platform`, toutes les branches **sauf** `docs/deploiement-ecart/**` : création, mise à jour et suppression
    réservées aux mêmes exceptions. Le compte de recette ne peut donc ni fusionner, ni toucher aux branches des agents de
    développement.
  Si le plan GitHub ne permet pas ces règles sur un dépôt privé, le lot 1 le signale à Julien avant de continuer.
- L'identité GitHub gérée par Paperclip (celle des agents de développement) **n'est pas** donnée aux trois agents : leurs
  consignes n'utilisent que `JDR_GITHUB_TOKEN`. Le lot 2 vérifie qu'elle est bien désactivée pour eux.
- Limite connue : GitHub ne restreint pas une branche à un dossier. Le confinement de l'agent de recette à
  `docs/deploiement/` tient à sa consigne et à la relecture de sa PR, qui ne doit modifier que ce dossier.

## Journal

Deux traces, consultables par Julien (AGD-11) :

1. **Le passage dans Paperclip** : chaque agent y commente chaque étape (commande, résultat attendu, résultat obtenu,
   horodatage UTC). Les exécutions Paperclip gardent en plus la transcription complète de chaque session.
2. **Le journal du NAS** `/var/log/rpg-preprod/agents.log`, écrit par la commande restreinte (lecture par
   `rpg-preprod`, écriture par `root`) : horodatage UTC, rôle de la clé, sous-commande, arguments, code de sortie. Jamais
   de valeur de secret.

## Révoquer

| Accès | Révocation | Effet |
|---|---|---|
| Clé SSH d'un agent | Supprimer sa ligne de `~rpg-preprod/.ssh/authorized_keys` | Immédiat |
| Compte de préprod entier | `sudo usermod -L -s /sbin/nologin rpg-preprod`, puis supprimer la règle `sudo` | Immédiat, pour les deux clés |
| Secret Paperclip | Retirer son lien sur l'agent (Paperclip, agent, Secrets), puis supprimer le secret | Dès la prochaine exécution |
| Clé Claude API | La révoquer dans la console Anthropic, puis supprimer `jdr-deploiement/claude-api-preprod` | Immédiat |
| Jeton GitHub | Le révoquer dans GitHub (Settings, Developer settings, Fine-grained tokens), puis supprimer le secret Paperclip ; pour la recette, retirer aussi le compte machine des collaborateurs | Immédiat |
| Agent | Le mettre en pause dans Paperclip ; le supprimer après avoir révoqué ses accès | Immédiat |

**Tout couper en urgence**, dans cet ordre : mettre les trois agents en pause, verrouiller `rpg-preprod`, révoquer la clé
Claude API et les deux jetons GitHub. Puis lire le journal du NAS et les passages en cours. Aucun de ces accès ne donne la
production ; le seul chemin indirect, du code de `main` lancé en `root` par la commande restreinte, est fermé par la
liste d'autorisations appliquée à `docker compose config` ci-dessus, vérifiée par le test A17.

Renouvellement : les jetons GitHub expirent tous les 90 jours ; on en crée un nouveau, on met à jour le secret Paperclip
(nouvelle version), on révoque l'ancien. Les clés SSH et la clé Claude API se renouvellent de la même façon.

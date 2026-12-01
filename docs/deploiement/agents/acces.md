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
  - écrit chaque appel dans le journal du NAS (voir [Journal](#journal)).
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
- L'agent de recette la lit au moment de lancer `recette-claude` et la passe **sur l'entrée standard** de la commande SSH :
  elle n'est écrite ni sur le disque du NAS, ni dans le `.env` de la préprod, ni dans un commentaire. L'agent de préprod,
  qui gère ce `.env`, ne peut donc jamais la lire (AGD-9).
- Plafonds (CDC « Claude API pour les tests et la préprod ») : **2 $** par lancement en Haiku, **10 $** en Sonnet,
  **20 $** par jour. La commande restreinte refuse un plafond supérieur et un lancement qui dépasserait le total du jour ;
  l'agent de recette vérifie aussi le total du jour dans le journal avant de lancer. Le nom de la variable lue par
  `rpg-gm-agents` et le garde-fou de la production sont fixés par ce CDC et documentés dans
  [4. Secrets](../04-secrets.md#gm-agents-mj-ia).

## Droits Git

- **Jetons GitHub fins** (fine-grained), créés par Julien, expiration 90 jours, limités aux dépôts `julienyvenat/rpg-*` :
  - `jdr-deploiement/github-lecture` : `Contents: read`, `Actions: read`, `Pull requests: read`, `Metadata: read` ;
  - `jdr-deploiement/github-recette` : les mêmes, plus `Contents: write` et `Pull requests: write` sur `rpg-platform`
    seulement.
- **Règle de protection de `main`** sur les huit dépôts (ruleset GitHub) : modification seulement par PR, poussée directe
  et suppression interdites, **aucune exception**. C'est elle qui refuse techniquement l'écriture sur `main`, quel que soit
  le jeton.
- L'identité GitHub gérée par Paperclip (celle des agents de développement) **n'est pas** donnée aux trois agents : leurs
  consignes n'utilisent que `JDR_GITHUB_TOKEN`. Le lot 2 vérifie qu'elle est bien désactivée pour eux.
- Limite connue : GitHub ne restreint pas un jeton à un dossier. Le confinement de l'agent de recette à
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
| Jeton GitHub | Le révoquer dans GitHub (Settings, Developer settings, Fine-grained tokens), puis supprimer le secret Paperclip | Immédiat |
| Agent | Le mettre en pause dans Paperclip ; le supprimer après avoir révoqué ses accès | Immédiat |

**Tout couper en urgence**, dans cet ordre : mettre les trois agents en pause, verrouiller `rpg-preprod`, révoquer la clé
Claude API et les deux jetons GitHub. Puis lire le journal du NAS et les passages en cours. La production n'est pas
concernée : aucun de ces accès ne l'atteint.

Renouvellement : les jetons GitHub expirent tous les 90 jours ; on en crée un nouveau, on met à jour le secret Paperclip
(nouvelle version), on révoque l'ancien. Les clés SSH et la clé Claude API se renouvellent de la même façon.

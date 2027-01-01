# 3. Prérequis

## Machines

| Machine | Rôle | Ce qui doit y être |
|---|---|---|
| NAS (Linux, 4 cœurs, partagé) | Héberge Traefik, Postgres et les sept services, en préprod comme en production | Docker Engine + Compose v2, `git`, `python3` (≥ 3.10, scripts de contrôle), `curl`, `age` (sauvegardes), compte opérateur dans le groupe `docker` |
| PC à GTX 1080 | Génération d'images et de voix pour `rpg-media` (fournisseur local, quand il est branché) | Hors compose : rien n'est déployé dessus par ce dépôt |
| Poste de Julien | Garde l'identité privée `age` des sauvegardes (jamais sur le NAS) ; déclenche la production | `age`, accès SSH au NAS |

Contrôles (sur le NAS) :

1. `docker compose version` → `Docker Compose version v2.x`.
2. `id -nG | tr ' ' '\n' | grep -x docker` → `docker` (sinon les scripts basculent sur `sg docker`).
3. `python3 --version` → `Python 3.10` ou plus récent.
4. `age --version` → une version `v1.x` (ou `~/go/bin/age`, ou `AGE_BIN=<chemin>` ; voir [9. Sauvegardes](09-sauvegardes-restauration.md)).

## Code

Le dossier de déploiement est un clone de `rpg-platform` qui contient un clone de chaque service :
`rpg-hub/`, `rpg-rules/`, `rpg-media/`, `rpg-characters/`, `rpg-codex/`, `rpg-gm-agents/`, `rpg-table/` (dépôts
`julienyvenat/<nom>`). Les images sont construites depuis `git archive HEAD` de chaque dépôt : seul le code **commité** part.

```bash
git clone git@github.com:julienyvenat/rpg-platform.git <dossier> && cd <dossier>
for s in rpg-hub rpg-rules rpg-media rpg-characters rpg-codex rpg-gm-agents rpg-table; do
  git clone git@github.com:julienyvenat/$s.git $s
done
git status --short; for s in rpg-*/; do git -C $s status --short; done     # attendu : aucune ligne
```

La préprod et la production ont **chacune leur dossier** : les dossiers de secrets (`.local/hub-identity/…`), `.env` et
`backups/` sont relatifs au dossier.

## Domaines et DNS

| Environnement | `PLATFORM_DOMAIN` | Noms à résoudre vers l'adresse publique du NAS |
|---|---|---|
| Production | `jdr.yvenat.eu` | `hub`, `rules`, `media`, `characters`, `codex`, `gm-agents`, `table` `.jdr.yvenat.eu` (ou `*.jdr.yvenat.eu`) ; `turn.jdr.yvenat.eu` pour le relais audio (sans Traefik) |
| Préprod | `preprod.jdr.yvenat.eu` | les mêmes sous `.preprod.jdr.yvenat.eu` ; un joker `*.jdr.yvenat.eu` **ne couvre pas** ce second niveau : créer `*.preprod.jdr.yvenat.eu` |
| Local | `jdr.test` | aucun : `--local` résout les noms par les alias du relais `rpg-relais`, vers le Traefik de test |

**Hairpin** : les services appellent le JWKS du hub par son nom public en HTTPS. Depuis un conteneur, vérifier :
`docker exec rpgplat-rpg-rules-1 python -c "import urllib.request;print(urllib.request.urlopen('https://hub.jdr.yvenat.eu/.well-known/jwks.json').status)"`
→ `200`. Sinon les services démarrent mais refusent tous les jetons.

## Relais interne entre services

Sans relais, les noms publics se résolvent vers l'adresse publique du NAS : chaque appel entre services sort sur Internet
et revient (hairpin), 2 à 4 s par page sur une ligne lente, jusqu'à faire échouer la démo (YVE-540, 31/12/2026). Le
service `rpg-relais` de `compose.yaml` porte ces sept noms en alias sur le réseau `proxy` et recopie le TCP du port 443
vers Traefik, sans déchiffrer : les adresses publiques et la vérification des certificats ne changent pas, et rien n'est
modifié dans `/home/julieny/docker`. Il est créé par `deployer` / `up` comme les autres services.

- **Cible** : `RELAIS_CIBLE` (`.env`, défaut `traefik:443`) = le conteneur Traefik sur le réseau `proxy` et le port de
  son entrée `websecure` **dans le conteneur**. Si Traefik écoute ailleurs que sur 443 dans son conteneur, mettre ce port.
- **Santé** : `rpg-relais` figure sur la page santé ; orange « passe par Internet : … » si un nom se résout vers une
  adresse publique ; rouge si `RELAIS_CIBLE` est injoignable (tous les appels entre services échouent : corriger
  `RELAIS_CIBLE` ou arrêter le relais) ou s'il ne répond plus (les appels repassent alors par Internet).
- **Port 443 sans droit root** : le relais tourne sans capacité ; Docker ouvre les ports bas aux conteneurs (noyau 4.11
  ou plus). Vérifier une fois : `docker exec rpgplat-preprod-rpg-relais-1 cat /proc/sys/net/ipv4/ip_unprivileged_port_start`
  → `0`. Sinon le relais redémarre en boucle (voyant rouge, appels par Internet) : le signaler dans la tâche.
- **Contrôle à la main** (ici en préprod ; en production : projet `rpgplat`, domaine `jdr.yvenat.eu`) :

  ```bash
  docker exec rpgplat-preprod-rpg-rules-1 python -c "import socket,time,urllib.request;h='hub.preprod.jdr.yvenat.eu';print(socket.gethostbyname(h));t=time.time();urllib.request.urlopen('https://'+h+'/.well-known/jwks.json');print(round(time.time()-t,2),'s')"
  ```

  Attendu : une adresse privée (`172.…`), puis moins de 0,5 s.

### À faire par Julien après le premier passage avec le relais (préprod)

Le contournement du 31/12/2026 a posé les sept noms en alias sur le conteneur `traefik` du réseau `proxy-rpg-preprod`. Une
fois `rpgplat-preprod-rpg-relais-1` démarré et le contrôle ci-dessus réussi, retirer ces alias (coupure de la préprod
de quelques secondes, la production n'est pas touchée) :

```bash
docker network disconnect proxy-rpg-preprod traefik
docker network connect proxy-rpg-preprod traefik
docker inspect traefik --format '{{json (index .NetworkSettings.Networks "proxy-rpg-preprod").Aliases}}'
```

Attendu : plus aucun nom `*.preprod.jdr.yvenat.eu` dans la liste (`null` ou le seul identifiant court du conteneur). Puis
relancer le contrôle à la main : adresse privée et moins de 0,5 s, cette fois par le relais seul.

**Production** : rien à faire sur Traefik. Après la mise en production, relancer le contrôle à la main avec
`rpgplat-rpg-rules-1` et `hub.jdr.yvenat.eu`.

### Retour en arrière

- **Arrêter le relais** (les appels repassent par Internet, plus lents, rien d'autre ne change) :
  `docker stop rpgplat-preprod-rpg-relais-1` (production : `rpgplat-rpg-relais-1`). Le relancer :
  `docker start …` avec le même nom. Le prochain `deployer` / `up` le recrée.
- **Remettre le contournement du 31/12 en préprod** (si le relais ne peut pas tourner) :

  ```bash
  docker network disconnect proxy-rpg-preprod traefik
  docker network connect $(for s in rules media characters codex gm-agents hub table; do printf -- '--alias %s.preprod.jdr.yvenat.eu ' "$s"; done) proxy-rpg-preprod traefik
  ```

  Ces alias disparaissent si Traefik est recréé.
- **Revenir au commit précédent** : [8. Retour arrière](08-retour-arriere.md), comme pour toute mise à jour.

## Relais audio du chat vocal

Le chat vocal (CDC Chat vocal, lot 0) passe en direct entre navigateurs. Pour les joueurs dont le réseau bloque les
connexions directes (entreprise, 4G), le service `rpg-turn` (coturn) relaie le son, chiffré de bout en bout par les
navigateurs. Il ne passe pas par Traefik : ses ports sont publiés directement sur le NAS. Sans lui, le chat vocal marche
quand les réseaux des joueurs le permettent, et la partie continue toujours à l'écrit.

**Production seulement.** La préprod n'a pas de relais : la commande des agents refuse tout port publié
(`scripts/compose-guard.py`) et le profil `turn` y reste éteint ; préprod et production ne peuvent pas partager ces ports.

À faire une fois par Julien pour l'activer en production :

1. Box internet : rediriger vers le NAS `TURN_PORT` (défaut 3478) en **UDP et TCP** et la plage
   `TURN_MIN_PORT`–`TURN_MAX_PORT` (défaut 49160–49399, 240 ports : chaque navigateur réserve une adresse de relais
   par autre participant et par URL, UDP et TCP, soit 8 × 7 × 2 = 112 pour une partie pleine) en **UDP**.
   Pare-feu du NAS : mêmes ouvertures.
2. DNS : `turn.jdr.yvenat.eu` vers l'adresse publique (ou réutiliser un nom existant qui y pointe).
3. `.env.production` : `COMPOSE_PROFILES=turn`, `TURN_URLS=turn:turn.jdr.yvenat.eu:3478?transport=udp,turn:turn.jdr.yvenat.eu:3478?transport=tcp`,
   `TURN_EXTERNAL_IP=<adresse IPv4 publique fixe de la box>`, `TURN_SECRET` présent (32 caractères au moins,
   [4. Secrets](04-secrets.md#table--relais-audio-du-chat-vocal)).
4. `scripts/platform.sh up` ; contrôle : `docker inspect -f '{{.State.Status}} {{.RestartCount}}' rpgplat-rpg-turn-1`
   → `running 0` (un secret absent ou trop court arrête le conteneur avec un message dans `docker logs`). Depuis un
   téléphone en 4G (Wi-Fi coupé), rejoindre le chat vocal d'une partie de test : la voix passe.

Sécurité : coturn refuse de relayer vers les adresses privées et locales et vers la box elle-même (`--denied-peer-ip`),
ne relaie que de l'UDP (`--no-tcp-relay`), n'a ni compte fixe ni console (`--no-cli`), n'accepte que des identifiants
signés par la table et expirant au bout de 8 h, ne garde aucun son ni aucun journal (adresses des joueurs comprises), et
retire le secret de son environnement avant de démarrer (il reste visible par `docker inspect`, comme les mots de passe
Postgres : ne jamais afficher l'environnement d'un conteneur).

## Traefik et certificats

- Traefik existe déjà sur le NAS ; ce dépôt ne le crée ni ne le modifie.
- Réseau dédié `proxy-rpg` (variable `TRAEFIK_NETWORK`), créé une fois et rattaché à Traefik :
  `docker network create proxy-rpg`, puis `networks: [net-multimedia, proxy-rpg]` dans le compose de Traefik
  (détail : [`../deployment.md`](../deployment.md), « Réseau Traefik »). Contrôle :
  `docker network inspect proxy-rpg --format '{{range .Containers}}{{.Name}} {{end}}'` → contient le conteneur Traefik.
- Entrées Traefik : `TRAEFIK_HTTPS_ENTRYPOINT` (défaut `websecure`), `TRAEFIK_HTTP_ENTRYPOINT` (défaut `web`).
- Certificats : resolver ACME de Traefik nommé dans `TRAEFIK_CERTRESOLVER` (vide = certificat fourni autrement).
  Contrôle : `curl -sI https://hub.<PLATFORM_DOMAIN>/healthz | head -1` → `HTTP/2 200`, sans erreur de certificat.
- Local : `compose.local.yaml` ajoute un Traefik de test sur `127.0.0.1:${LOCAL_HTTPS_PORT}` (défaut 18443) et une CA jetable.

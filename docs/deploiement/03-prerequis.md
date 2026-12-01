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
| Production | `jdr.yvenat.eu` | `hub`, `rules`, `media`, `characters`, `codex`, `gm-agents`, `table` `.jdr.yvenat.eu` (ou `*.jdr.yvenat.eu`) |
| Préprod | `preprod.jdr.yvenat.eu` | les mêmes sous `.preprod.jdr.yvenat.eu` ; un joker `*.jdr.yvenat.eu` **ne couvre pas** ce second niveau : créer `*.preprod.jdr.yvenat.eu` |
| Local | `jdr.test` | aucun : `--local` résout les noms par des alias réseau |

**Hairpin** : les services appellent le JWKS du hub par son nom public en HTTPS. Depuis un conteneur, vérifier :
`docker exec rpgplat-rpg-rules-1 python -c "import urllib.request;print(urllib.request.urlopen('https://hub.jdr.yvenat.eu/.well-known/jwks.json').status)"`
→ `200`. Sinon les services démarrent mais refusent tous les jetons.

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

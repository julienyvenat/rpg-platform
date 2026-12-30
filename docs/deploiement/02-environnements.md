# 2. Environnements

Trois environnements, **même compose** (`compose.yaml`) : seuls le dossier, le projet compose, le tag d'image, le domaine,
les données et les clés changent. Chemin de toute mise à jour : **local → préprod → checklist → production**.

| | Local | Préprod | Production |
|---|---|---|---|
| But | Essai complet jetable d'un développeur ou d'un agent | Répétition de la production, recette, checklist | Joueurs réels |
| Machine | NAS ou poste de dev | NAS (même infrastructure que la production) | NAS |
| Dossier | clone de travail | dossier dédié à la préprod | dossier de production |
| Projet compose | `-p rpgplat-test…` ou `rpgplat-scratch…`, **avec** `--local` | `-p rpgplat-preprod`, sans `--local` | `rpgplat` (défaut) |
| `RPG_IMAGE_TAG` | `local` | `preprod` (obligatoire : les noms d'image ne dépendent pas du projet) | valeur de `.env.production` |
| `PLATFORM_DOMAIN` | `jdr.test` | `preprod.jdr.yvenat.eu` | `jdr.yvenat.eu` |
| Traefik | Traefik de test du projet, `127.0.0.1:18443`, CA jetable | Traefik du NAS, réseau `proxy-rpg-preprod` ([agents/acces.md](agents/acces.md#réseau-traefik-de-la-préprod)) | Traefik du NAS, réseau `proxy-rpg` |
| Bases et médias | volumes du projet de test, supprimés par `down -v` | volumes `rpgplat-preprod_*` : propres à la préprod | volumes `rpgplat_*` |
| Données | vides ou recette | données de test et partie de démo « Le Phare des Brumes » : la [démo de recette](../demo-de-recette.md), avec sa liste de contrôle `recette/demo/liste-de-controle.json` ; **aucun vrai compte ni univers** de joueur | données réelles |
| Comptes | administrateur de test | comptes de test `preprod-admin`, `preprod-mj`, `preprod-hote`, `preprod-joueur1` à `3` (`preprod seed`) | comptes réels |
| Fournisseur d'IA | valeurs factices (aucun appel) ou `LLM_PROVIDER=fake` en recette | clés de test, plafonds bas ; **clé Claude API seulement ici** | aucune clé de la plateforme (`LLM_PROVIDER=none`) : clés des membres, chiffrées au hub ; **jamais** de clé Claude API de test |
| Qui déploie | développeur / agent | agents, en suivant [5. Mise en préprod](05-mise-en-preprod.md) | **Julien seul** |
| Contrôle de la documentation | non | oui (`up`/`run` refusent si la doc est en retard) | oui |

Garde-fous de `scripts/platform.sh` (code 2, avant toute action) : `--local` est refusé sur le projet `rpgplat` ; un projet
`rpgplat-test*` ou `rpgplat-scratch*` est refusé sans `--local`. La préprod n'est **pas** un projet `rpgplat-test*` : elle
tourne sans `--local`, comme la production, avec son propre dossier et son propre `.env`. Pour un projet
`rpgplat-preprod*`, `.env` doit contenir `RPG_IMAGE_TAG=preprod` et un `PLATFORM_DOMAIN` qui commence par `preprod.`
(code 2 sinon) ; `env-init` les écrit.

## Local

```bash
scripts/platform.sh --local -p rpgplat-test env-init     # attendu : ".env créé (mode 600, …) Domaine : jdr.test"
scripts/platform.sh --local -p rpgplat-test up           # attendu : tous les conteneurs healthy
scripts/platform.sh --local -p rpgplat-test smoke        # attendu : que des PASS, code 0
scripts/platform.sh --local -p rpgplat-test down -v      # nettoyage, volumes inclus
```

Recettes sur la vraie pile sans Docker : [`../recette-preparation.md`](../recette-preparation.md),
[`../recette-claude-mj.md`](../recette-claude-mj.md).

## Préprod et production

Voir [5. Mise en préprod](05-mise-en-preprod.md) et [7. Migration en production](07-migration-production.md). Les secrets de
chaque environnement sont distincts ([4. Secrets](04-secrets.md#où-sont-les-secrets-selon-lenvironnement)).

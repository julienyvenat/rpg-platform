# 7. Migration en production

**Julien seul exécute cette partie** (DOC-20), après lecture du rapport de la [checklist](06-checklist-production.md).
Aucun agent ne lance ces commandes sur le projet `rpgplat`.

> **État au 01/12/2026** : procédure manuelle tirée du runbook en vigueur ([`../deployment.md`](../deployment.md), section 3).
> Le lot 2 du CDC la scripte (sauvegarde automatique, mise en production et retour arrière en une commande).

Dans le dossier de production, avec la configuration de production :

```bash
cd <dossier de production>
export COMPOSE_ENV_FILES=.env.production
```

## Étapes

1. **Contrôles (lecture seule)**. `git status --short` vide dans `rpg-platform` et chaque `rpg-*` ; chaque HEAD est le
   commit validé en préprod (`git -C <dépôt> rev-parse --short HEAD`, à comparer au rapport) ;
   `scripts/platform.sh config >/dev/null && echo config-ok` → `config-ok` (ne jamais afficher la sortie de `config`) ;
   `python3 scripts/check-deploiement-doc.py` → `documentation de déploiement à jour`.
2. **Sauvegarde juste avant** (DOC-21) : `scripts/platform.sh backup`. Attendu : `backups/rpgplat-<horodatage>/` avec
   `db/hub.dump.age`, `db/codex.dump.age`, `db/table.dump.age` non vides, `SHA256SUMS`, `MANIFEST`. Noter le nom du dossier et les
   commits actuels (`git -C <dépôt> rev-parse HEAD`) : c'est le point de retour arrière.
3. **Hub d'abord** (émetteur du JWKS, migrations Alembic) :
   ```bash
   scripts/platform.sh build rpg-hub-init rpg-hub
   scripts/platform.sh run --rm --no-deps rpg-hub-init     # attendu : migrations appliquées, "Hub signing key already present: no rotation"
   scripts/platform.sh up --no-deps rpg-hub                # attendu : rpg-hub Healthy
   curl -fsS https://hub.jdr.yvenat.eu/.well-known/jwks.json | head -c 80   # attendu : {"keys":[{…
   ```
4. **Codex** (migrations explicites) :
   ```bash
   scripts/platform.sh build rpg-codex-migrate rpg-codex
   scripts/platform.sh run --rm --no-deps rpg-codex-migrate   # attendu : version de schéma = celle de 1. Architecture
   scripts/platform.sh up --no-deps rpg-codex
   ```
5. **Les autres, un par un**, en vérifiant l'état entre chaque (table applique ses migrations au démarrage ; media,
   characters et gm-agents adaptent leur SQLite au démarrage) :
   ```bash
   scripts/platform.sh build rpg-media rpg-characters rpg-table rpg-gm-agents
   scripts/platform.sh up --no-deps rpg-rules              # seulement si rpg-rules a changé (build rpg-rules avant)
   scripts/platform.sh up --no-deps rpg-media rpg-characters
   scripts/platform.sh up --no-deps rpg-table
   scripts/platform.sh up --no-deps rpg-gm-agents
   ```
   Ne recréer que les services qui changent. Ne jamais lancer `down`.
6. **Vérification de santé** : `scripts/platform.sh smoke` → que des `PASS` ;
   `docker logs rpgplat-rpg-<service>-1 --since 10m` sans `service_token` en erreur. En cas d'échec :
   [8. Retour arrière](08-retour-arriere.md).

Chaque `up` / `run` refuse de partir (code 3) si la documentation est en retard : corriger la documentation dans la tâche
concernée, ne pas contourner.

## Transfert de données vers la production

- **Comptes, univers, médias** de la bêta : ils sont déjà en production (volumes `rpgplat_*`) ; une mise à jour ne les
  déplace pas. Les données de préprod ne vont **jamais** en production.
- Nouvelle machine ou reconstruction : restaurer la dernière sauvegarde de production
  ([9. Sauvegardes](09-sauvegardes-restauration.md)), avec `.env.production`, `compose.override.yaml` et les dossiers de
  secrets sauvegardés à part (ils ne sont pas dans les archives).
- Migration SQLite → Postgres de media, characters, gm-agents : non décidée, hors de cette version.

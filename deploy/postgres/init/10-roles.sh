#!/usr/bin/env bash
# Provisionne une base ET un rôle par service (idempotent : peut être rejoué pour resynchroniser les mots de passe).
#   - exécuté automatiquement par l'image postgres à la PREMIÈRE initialisation du volume ;
#   - rejouable : docker compose exec rpg-postgres bash /docker-entrypoint-initdb.d/10-roles.sh
# Chaque rôle : LOGIN seul (ni superuser, ni createdb/createrole/replication), propriétaire de SA base uniquement ;
# CONNECT retiré à PUBLIC sur chaque base : un service ne peut ni se connecter à la base d'un autre ni la lire.
# Les mots de passe viennent de l'environnement du conteneur (jamais écrits dans un fichier du dépôt).
set -euo pipefail

: "${POSTGRES_USER:?}"

# nom_de_rôle=nom_de_base  variable_du_mot_de_passe
SERVICES="hub:HUB_DB_PASSWORD table:TABLE_DB_PASSWORD codex:CODEX_DB_PASSWORD media:MEDIA_DB_PASSWORD characters:CHARACTERS_DB_PASSWORD gm_agents:GM_AGENTS_DB_PASSWORD"

admin() { psql -X -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" "$@"; }

# Les mots de passe sont insérés dans des URL de connexion : exiger des caractères sûrs (hex / alphanumérique).
for entry in $SERVICES; do
  var="${entry#*:}"
  value="${!var:-}"
  [ -n "$value" ] || { echo "10-roles: $var est vide" >&2; exit 1; }
  [[ "$value" =~ ^[A-Za-z0-9_-]{24,}$ ]] || { echo "10-roles: $var doit être URL-safe ([A-Za-z0-9_-], 24 caractères minimum)" >&2; exit 1; }
done

for entry in $SERVICES; do
  name="${entry%%:*}"
  var="${entry#*:}"
  admin --dbname postgres -v role="$name" -v db="$name" -v pw="${!var}" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN', :'role')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'role') \gexec
SELECT format('ALTER ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L', :'role', :'pw') \gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'db', :'role')
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db') \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'db') \gexec
SELECT format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO %I', :'db', :'role') \gexec
SQL
  admin --dbname "$name" <<'SQL'
REVOKE ALL ON SCHEMA public FROM PUBLIC;
SQL
done

# Base d'administration : pas de connexion pour les rôles de service.
admin --dbname postgres -c 'REVOKE CONNECT ON DATABASE postgres FROM PUBLIC'
admin --dbname template1 -c 'REVOKE CONNECT ON DATABASE template1 FROM PUBLIC' || true

# codex : l'extension pgvector doit être préparée avec les droits DBA avant `rpg-codex migrate` (docs codex/docker.md).
admin --dbname codex -c 'CREATE EXTENSION IF NOT EXISTS vector'
echo "10-roles: bases et rôles provisionnés"

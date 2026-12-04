"""restore.sh sur un vrai PostgreSQL 16 (YVE-280) : une base qui a des tables en plus que la sauvegarde (migration
appliquée après la sauvegarde) doit être restaurée telle que sauvegardée.

Échec d'origine (passage YVE-279) : `pg_restore --clean` ne supprime que les objets de la sauvegarde ; la clé étrangère
`providerconsent_user_id_fkey`, ajoutée après, empêchait de supprimer `user_pkey`.

Binaires PostgreSQL : RPG_TEST_PG_BIN, sinon /usr/lib/postgresql/16/bin (CI, avec postgresql-16-pgvector). `docker` est
une fonction qui relaie `exec` vers ce serveur local, `/docker-entrypoint-initdb.d` désignant deploy/postgres/init."""
import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
PG_BIN = Path(os.environ.get('RPG_TEST_PG_BIN', '/usr/lib/postgresql/16/bin'))
SERVICES = ('hub', 'table', 'codex', 'media', 'characters', 'gm_agents')
pytestmark = pytest.mark.skipif(not (PG_BIN / 'pg_ctl').is_file(), reason=f'PostgreSQL absent ({PG_BIN})')

FAKE_DOCKER = '''() { case "$1" in
  info) return 0 ;;
  ps) case "$*" in *service=rpg-postgres*) echo pg ;; esac ;;
  inspect) case "$*" in *Running*) echo true ;; *) echo image ;; esac ;;
  exec) shift; [ "$1" = -i ] && shift; shift; PATH="$PG_BIN:$PATH" "${@//\\/docker-entrypoint-initdb.d/$INIT_DIR}" ;;
  *) echo "docker inattendu : $*" >&2; return 1 ;;
esac; }'''


@pytest.fixture
def postgres(tmp_path):
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    data, pwfile = tmp_path / 'pgdata', tmp_path / 'pw'
    pwfile.write_text('admin-password\n')
    env = {k: v for k, v in os.environ.items() if k != 'BASH_ENV'}  # BASH_ENV du runner réécrit PATH
    env.update({'PATH': f'{PG_BIN}:{env["PATH"]}', 'PG_BIN': str(PG_BIN), 'INIT_DIR': str(ROOT / 'deploy/postgres/init'),
                'PGHOST': '127.0.0.1', 'PGPORT': str(port), 'POSTGRES_USER': 'rpg_admin',
                'POSTGRES_PASSWORD': 'admin-password', 'PGPASSWORD': 'admin-password'})
    env.update({f'{s.upper()}_DB_PASSWORD': f'{s}-password-0123456789abcdef' for s in SERVICES})
    subprocess.run([PG_BIN / 'initdb', '-D', data, '-U', 'rpg_admin', '--pwfile', pwfile, '--auth=scram-sha-256'],
                   check=True, capture_output=True, env=env)
    subprocess.run([PG_BIN / 'pg_ctl', '-D', data, '-w', '-l', tmp_path / 'pg.log', '-o',
                    f"-p {port} -k '' -c listen_addresses=127.0.0.1", 'start'], check=True, capture_output=True, env=env)
    try:
        subprocess.run(['bash', ROOT / 'deploy/postgres/init/10-roles.sh'], check=True, capture_output=True, env=env)
        yield env
    finally:
        subprocess.run([PG_BIN / 'pg_ctl', '-D', data, '-m', 'immediate', 'stop'], capture_output=True, env=env)


def sql(env, db, query, user='rpg_admin'):
    password = env['PGPASSWORD'] if user == 'rpg_admin' else env[f'{user.upper()}_DB_PASSWORD']
    return subprocess.run([PG_BIN / 'psql', '-X', '-qAt', '-v', 'ON_ERROR_STOP=1', '-U', user, '-d', db, '-c', query],
                          check=True, capture_output=True, text=True, env={**env, 'PGPASSWORD': password}).stdout.strip()


def backup(env, tmp_path, dbs):
    """Sauvegarde au format de backup.sh ; `age` factice : le « chiffré » est le dump lui-même."""
    dest = tmp_path / 'backup'
    (dest / 'db').mkdir(parents=True)
    (dest / 'volumes').mkdir()
    for db in dbs:
        with open(dest / 'db' / f'{db}.dump.age', 'wb') as out:
            subprocess.run([PG_BIN / 'pg_dump', '-U', 'rpg_admin', '-Fc', db], check=True, stdout=out, env=env)
    sums = subprocess.run(['sha256sum', *[f'db/{db}.dump.age' for db in dbs]], cwd=dest, check=True,
                          capture_output=True, text=True).stdout
    (dest / 'SHA256SUMS').write_text(sums)
    return dest


def restore(env, tmp_path, src, init_dir=None):
    age = tmp_path / 'age'
    age.write_text('#!/bin/sh\n# age -d -i <identité> -o <sortie> <entrée>\ncp "$6" "$5"\n')
    age.chmod(0o755)
    ident = tmp_path / 'identity.txt'
    ident.write_text('AGE-SECRET-KEY-1TEST\n')
    ident.chmod(0o600)
    work = tmp_path / 'work'
    work.mkdir()
    return subprocess.run([ROOT / 'scripts/restore.sh', src, '--yes', '--identity', ident], capture_output=True, text=True,
                          env={**env, 'AGE_BIN': str(age), 'RPG_SG': '1', 'RPG_RESTORE_TMPDIR': str(work),
                               'BASH_FUNC_docker%%': FAKE_DOCKER, 'INIT_DIR': str(init_dir or env['INIT_DIR'])})


def test_restore_drops_tables_added_after_the_backup(postgres, tmp_path):
    env = postgres
    sql(env, 'hub', 'CREATE TABLE "user" (id int PRIMARY KEY, name text); INSERT INTO "user" VALUES (1, \'mj\')', 'hub')
    sql(env, 'codex', 'CREATE TABLE chunk (id int PRIMARY KEY, embedding vector(3)); '
                      "INSERT INTO chunk VALUES (1, '[1,2,3]')", 'codex')
    src = backup(env, tmp_path, ['hub', 'codex'])
    # Migration appliquée après la sauvegarde (0010_ai_providers du hub) : tables liées à "user".
    sql(env, 'hub', 'CREATE TABLE providerconsent (id int PRIMARY KEY, user_id int REFERENCES "user"(id)); '
                    'CREATE TABLE providercredential (id int PRIMARY KEY, user_id int REFERENCES "user"(id)); '
                    'INSERT INTO providerconsent VALUES (1, 1); UPDATE "user" SET name = \'renommé\'', 'hub')

    result = restore(env, tmp_path, src)

    assert result.returncode == 0, result.stdout + result.stderr
    assert sql(env, 'hub', 'SELECT name FROM "user"', 'hub') == 'mj'
    assert sql(env, 'hub', "SELECT count(*) FROM pg_tables WHERE tablename LIKE 'provider%'") == '0'
    assert sql(env, 'codex', 'SELECT embedding FROM chunk', 'codex') == '[1,2,3]'
    # Base recréée comme à l'initialisation : propriétaire, droits, schéma utilisable par le service seul.
    assert sql(env, 'hub', "SELECT tableowner FROM pg_tables WHERE tablename = 'user'") == 'hub'
    sql(env, 'hub', 'CREATE TABLE après_restauration (id int)', 'hub')
    assert sql(env, 'postgres', "SELECT has_database_privilege('table', 'hub', 'CONNECT')") == 'f'
    assert sql(env, 'postgres', "SELECT has_database_privilege('hub', 'hub', 'CONNECT')") == 't'


def test_restore_refuses_before_any_change_without_the_provisioning_script(postgres, tmp_path):
    env = postgres
    sql(env, 'hub', 'CREATE TABLE "user" (id int PRIMARY KEY)', 'hub')
    src = backup(env, tmp_path, ['hub'])
    sql(env, 'hub', 'CREATE TABLE ajoutée (id int)', 'hub')

    (tmp_path / 'init-vide').mkdir()
    result = restore(env, tmp_path, src, init_dir=tmp_path / 'init-vide')

    assert result.returncode != 0 and '10-roles.sh' in result.stderr
    assert sql(env, 'hub', "SELECT count(*) FROM pg_tables WHERE tablename = 'ajoutée'") == '1'

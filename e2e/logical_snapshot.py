"""Read-only logical digests of the isolated rpgplat-test PostgreSQL databases.

No row values or credentials are printed or persisted. Only counts and SHA-256
fingerprints leave this process. Import snapshot_database(name) for a rehearsal.
"""
import hashlib
import json
import shlex
import subprocess

PROJECT = 'rpgplat-test'
DATABASES = ('hub', 'table', 'codex', 'media', 'characters', 'gm_agents')


def _sql(db, sql):
    if db not in DATABASES:
        raise ValueError('only isolated known test databases are permitted')
    command = ['docker', 'exec', PROJECT + '-rpg-postgres-1', 'sh', '-c',
               'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -X -q -h 127.0.0.1 -U rpg_admin -d "$1" -At -v ON_ERROR_STOP=1 -c "$2"',
               'sh', db, sql]
    return subprocess.check_output(['sg', 'docker', '-c', shlex.join(command)], stderr=subprocess.PIPE)


def _identifier(value):
    return '"' + value.replace('"', '""') + '"'


def _literal(value):
    return "'" + value.replace("'", "''") + "'"


def snapshot_database(db):
    catalog = json.loads(_sql(db, "SELECT COALESCE(json_agg(json_build_array(n.nspname,c.relname,c.relkind) ORDER BY n.nspname,c.relname),'[]'::json) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind IN ('r','S') AND n.nspname NOT IN ('information_schema') AND n.nspname NOT LIKE 'pg_%'"))
    statements = ['BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;']
    for schema, name, kind in catalog:
        relation = _identifier(schema) + '.' + _identifier(name)
        label = _literal(schema + '.' + name)
        if kind == 'r':
            statements.append("SELECT json_build_object('kind','table','name'," + label + ",'rows',COALESCE(json_agg(to_jsonb(t)::text ORDER BY to_jsonb(t)::text COLLATE \"C\"),'[]'::json)) FROM " + relation + ' t;')
        else:
            statements.append("SELECT json_build_object('kind','sequence','name'," + label + ",'rows',json_build_array(json_build_object('last_value',last_value,'is_called',is_called)::text)) FROM " + relation + ';')
    statements.append('COMMIT;')
    records = []
    for line in _sql(db, '\n'.join(statements)).splitlines():
        entry = json.loads(line)
        rows = entry.pop('rows')
        payload = json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode()
        records.append({**entry, 'count': len(rows), 'sha256': hashlib.sha256(payload).hexdigest()})
    canonical = json.dumps(records, sort_keys=True, separators=(',', ':')).encode()
    return {'sha256': hashlib.sha256(canonical).hexdigest(), 'relations': records}


if __name__ == '__main__':
    print(json.dumps({db: snapshot_database(db) for db in DATABASES}, indent=2))

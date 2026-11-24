#!/usr/bin/env python3
"""Read-only effective schema check. Execute inside the running application image.

No application factory or migration entrypoint is called. A failed one-shot remains
an error in the shell caller even when a previous schema happens to be valid.
"""
import importlib
import os
import re
from pathlib import Path
import sys

from sqlalchemy import create_engine, inspect, text, UniqueConstraint, ForeignKeyConstraint


def expected(service):
    if service == 'hub':
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        from rpg_hub import migrations
        from rpg_hub.core import accounts  # Register the complete account metadata only.
        config = Config()
        config.set_main_option('script_location', str(Path(migrations.__file__).parent))
        return migrations.hub_metadata(), [ScriptDirectory.from_config(config).get_current_head()]
    if service == 'codex':
        from sqlmodel import SQLModel
        from sqlalchemy import MetaData
        from rpg_codex.domain.database import SCHEMA_VERSION
        for module in ('models', 'access', 'search', 'archive'):
            importlib.import_module('rpg_codex.domain.' + module)
        metadata = MetaData()
        for name, table in SQLModel.metadata.tables.items():
            if name.startswith('codex_'):
                table.to_metadata(metadata)
        return metadata, list(range(1, SCHEMA_VERSION + 1))
    raise ValueError('Unsupported service')


def predicate_key(value):
    """Canonical simple equality, including PostgreSQL's reflected text casts.

    Complex predicates are compared exactly; never erase boolean grouping.
    Quoted literal contents (including ::text) remain unchanged.
    """
    value = str(value).strip()
    clean = re.sub(r"'(?:''|[^'])*'|::text\b", lambda match: '' if match.group() == '::text' else match.group(), value)
    match = re.fullmatch(r"\s*\(*\s*\"?([a-z_][a-z0-9_]*)\"?\s*\)*\s*=\s*\(*\s*('(?:''|[^'])*')\s*\)*\s*", clean)
    return ('equal', *match.groups()) if match else ('exact', value)


def verify(connection, metadata, versions, service):
    """SELECT/PRAGMA/SQLAlchemy inspection only, including structural constraints."""
    if connection.dialect.name == 'sqlite':
        connection.exec_driver_sql('PRAGMA query_only=ON')
    else:
        connection.execute(text('SET TRANSACTION READ ONLY'))
    inspector = inspect(connection)
    names = set(inspector.get_table_names())
    version_table = 'alembic_version' if service == 'hub' else 'codex_schema_version'
    if version_table not in names:
        raise ValueError('Missing version table')
    column = 'version_num' if service == 'hub' else 'version'
    actual = sorted(connection.execute(text('SELECT ' + column + ' FROM ' + version_table)).scalars())
    if actual != versions:
        raise ValueError('Schema version differs from application')
    for name, table in metadata.tables.items():
        if name not in names:
            raise ValueError('Missing application table')
        columns = {column['name']: column for column in inspector.get_columns(name)}
        for column in table.columns:
            reflected = columns.get(column.name)
            if reflected is None or reflected['type']._type_affinity != column.type.dialect_impl(connection.dialect)._type_affinity:
                raise ValueError('Missing or incompatible column')
            if not column.nullable and reflected['nullable'] and not column.primary_key:
                raise ValueError('Missing nullability constraint')
        if set(inspector.get_pk_constraint(name)['constrained_columns']) != {c.name for c in table.primary_key.columns}:
            raise ValueError('Primary key differs')
        indexes = inspector.get_indexes(name)
        unique = {frozenset(item['column_names']) for item in inspector.get_unique_constraints(name)}
        unique |= {frozenset(item['column_names']) for item in indexes if item.get('unique')
                   and all(item['column_names'])
                   and not any(key.endswith('_where') and value is not None for key, value in item.get('dialect_options', {}).items())}
        expected_unique = {frozenset(c.name for c in item.columns) for item in table.constraints if isinstance(item, UniqueConstraint)}
        expected_unique |= {frozenset(c.name for c in item.columns) for item in table.indexes
                            if item.unique and item.dialect_options[connection.dialect.name].get('where') is None}
        if not expected_unique <= unique:
            raise ValueError('Missing uniqueness constraint')
        for wanted in table.indexes:
            predicate = wanted.dialect_options[connection.dialect.name].get('where')
            if not wanted.unique or predicate is None:
                continue
            actual_index = next((item for item in indexes if item['name'] == wanted.name), None)
            actual_predicate = actual_index.get('dialect_options', {}).get(connection.dialect.name + '_where') if actual_index else None
            if (not actual_index or not actual_index.get('unique')
                    or tuple(actual_index['column_names']) != tuple(c.name for c in wanted.columns)
                    or actual_predicate is None or predicate_key(actual_predicate) != predicate_key(predicate)):
                raise ValueError('Missing or incompatible partial unique index')
        foreign = {(tuple(item['constrained_columns']), item['referred_table'], tuple(item['referred_columns'])) for item in inspector.get_foreign_keys(name)}
        for constraint in table.constraints:
            if isinstance(constraint, ForeignKeyConstraint):
                expected_fk = (tuple(c.name for c in constraint.columns), constraint.elements[0].column.table.name,
                               tuple(item.column.name for item in constraint.elements))
                if expected_fk not in foreign:
                    raise ValueError('Missing foreign key')
    return len(metadata.tables)


def main():
    service = sys.argv[1]
    engine = None
    try:
        metadata, versions = expected(service)
        engine = create_engine(os.environ[service.upper() + '_DATABASE_URL'])
        with engine.connect() as connection:
            count = verify(connection, metadata, versions, service)
        print(service + ': effective schema valid (' + str(count) + ' tables)')
        return 0
    except Exception:
        # Never print a DSN, credentials, SQL exception or private business contents.
        print(service + ': effective schema invalid or unavailable', file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == '__main__':
    raise SystemExit(main())

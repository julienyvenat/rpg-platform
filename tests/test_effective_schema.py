"""Effective-schema verification against disposable databases, without application startup."""
import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import Column, ForeignKey, Index, Integer, MetaData, String, Table, UniqueConstraint, create_engine, text
from sqlalchemy.exc import DBAPIError

SCRIPT = Path(__file__).parents[1] / 'scripts/check-schema.py'
SPEC = importlib.util.spec_from_file_location('effective_schema', SCRIPT)
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)


def metadata(service='hub', defect=None):
    result = MetaData()
    version = 'alembic_version' if service == 'hub' else 'codex_schema_version'
    column = 'version_num' if service == 'hub' else 'version'
    Table(version, result, Column(column, String if service == 'hub' else Integer, primary_key=True))
    Table('parent', result, Column('id', Integer, primary_key=True))
    if defect == 'table':
        return result
    columns = [Column('id', Integer, primary_key=defect != 'primary_key'),
               Column('parent_id', Integer, *([] if defect == 'foreign_key' else [ForeignKey('parent.id')]), nullable=False),
               Column('label', String, nullable=defect == 'nullable')]
    if defect != 'column':
        columns.append(Column('payload', Integer if defect == 'type' else String))
    constraints = [] if defect in ('unique', 'partial_unique') else [UniqueConstraint('label')]
    entry = Table('entry', result, *columns, *constraints)
    if defect == 'partial_unique':
        Index('partial_label', entry.c.label, unique=True, sqlite_where=text("label != 'ignored'"))
    return result


def database(tmp_path, service='hub', defect=None, versions=None):
    expected_versions = ['0003'] if service == 'hub' else list(range(1, 8))
    engine = create_engine('sqlite:///' + str(tmp_path / 'schema.sqlite'))
    actual = metadata(service, defect)
    actual.create_all(engine)
    name = 'alembic_version' if service == 'hub' else 'codex_schema_version'
    key = 'version_num' if service == 'hub' else 'version'
    rows = [{key: version} for version in (versions if versions is not None else expected_versions)]
    with engine.begin() as connection:
        if rows:
            connection.execute(actual.tables[name].insert(), rows)
    return engine, expected_versions


@pytest.mark.parametrize('service', ['hub', 'codex'])
def test_valid_effective_schema_passes_and_connection_rejects_writes(tmp_path, service):
    engine, versions = database(tmp_path, service)
    path = tmp_path / 'schema.sqlite'
    before = path.read_bytes()
    try:
        with engine.connect() as connection:
            assert CHECK.verify(connection, metadata(service), versions, service) == 3
            with pytest.raises(DBAPIError):
                connection.exec_driver_sql('CREATE TABLE forbidden_write (id INTEGER)')
        assert path.read_bytes() == before
    finally:
        engine.dispose()


@pytest.mark.parametrize('defect', ['table', 'column', 'type', 'nullable', 'primary_key', 'unique', 'foreign_key', 'partial_unique'])
def test_incomplete_or_weakened_schema_is_refused(tmp_path, defect):
    engine, versions = database(tmp_path, defect=defect)
    try:
        with engine.connect() as connection, pytest.raises(ValueError):
            CHECK.verify(connection, metadata(), versions, 'hub')
    finally:
        engine.dispose()


@pytest.mark.parametrize('service,versions', [('hub', ['0002']), ('hub', []),
    ('codex', list(range(1, 7))), ('codex', [1, 2, 3, 5, 6, 7])])
def test_stale_or_incomplete_version_chain_is_refused(tmp_path, service, versions):
    engine, expected = database(tmp_path, service, versions=versions)
    try:
        with engine.connect() as connection, pytest.raises(ValueError):
            CHECK.verify(connection, metadata(service), expected, service)
    finally:
        engine.dispose()

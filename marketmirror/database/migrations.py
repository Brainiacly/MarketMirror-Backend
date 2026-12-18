# /marketmirror/database/migrations.py
"""Idempotent, additive MySQL startup upgrades for the Week 1 and full schemas.

Never drops tables, deletes rows, changes accounts or rewrites model data. All
DDL runs using the already-configured database connection (no root password).
"""
from hashlib import sha256
from sqlalchemy import inspect, text
from sqlalchemy.dialects.mysql import DOUBLE, FLOAT
from marketmirror.database import schema

WIDEN = {'observations': ('value',), 'forecasts': ('home', 'rent', 'stock')}


def plan(connection):
    """Identify missing tables and the four known Week 1 FLOAT columns."""
    inspector = inspect(connection)
    existing = set(inspector.get_table_names())
    missing = [t.name for t in schema.metadata.sorted_tables if t.name not in existing]
    changes = []
    for table in schema.metadata.sorted_tables:
        if table.name not in existing:
            continue
        actual = {c['name']: c for c in inspector.get_columns(table.name)}
        absent = set(table.columns.keys()) - set(actual)
        if absent:
            raise RuntimeError(f'Unrecognized schema in {table.name}: missing columns {sorted(absent)}. Restore or review the database before starting.')
        for name in WIDEN.get(table.name, ()):
            col = actual[name]
            if isinstance(col['type'], DOUBLE) and not col['nullable']:
                continue
            if not isinstance(col['type'], (FLOAT, DOUBLE)):
                raise RuntimeError(f'Unrecognized type in {table.name}.{name}; no automatic conversion.')
            if col['nullable'] and connection.execute(text(f'SELECT COUNT(*) FROM `{table.name}` WHERE `{name}` IS NULL')).scalar_one():
                raise RuntimeError(f'{table.name}.{name} contains NULL values; cannot migrate without losing information.')
            changes.append((table.name, name))
    return missing, changes


def upgrade(engine, *, backup=None, progress=lambda message: print(message, flush=True)):
    """Serialize MySQL migrations and back up existing application data before DDL.

    The caller supplies the configured backup function for the application DB;
    the isolated disposable test DB does not require a backup. DDL auto-commits.
    """
    if engine.dialect.name != 'mysql':
        schema.metadata.create_all(engine)
        return
    lock = 'mm-schema-' + sha256(engine.url.database.encode()).hexdigest()[:40]
    with engine.connect() as connection:
        if connection.execute(text('SELECT GET_LOCK(:name, 30)'), {'name': lock}).scalar_one() != 1:
            raise RuntimeError('Database schema upgrade lock unavailable; stop other Market Mirror instances and retry.')
        try:
            missing, changes = plan(connection)
            if not missing and not changes:
                progress('Database schema is current; no changes required.')
                return
            existing = inspect(connection).get_table_names()
            if existing and backup is not None:
                path = backup()
                progress(f'Database backup saved before upgrade: {path}')
            if missing:
                progress('Creating missing database tables: ' + ', '.join(missing))
                schema.metadata.create_all(connection)
            for table, column in changes:
                progress(f'Upgrading {table}.{column} from legacy FLOAT to DOUBLE NOT NULL')
                connection.exec_driver_sql(f'ALTER TABLE `{table}` MODIFY COLUMN `{column}` DOUBLE NOT NULL')
            connection.commit()
            if any(plan(connection)):
                raise RuntimeError('Database schema upgrade incomplete; startup stopped.')
            progress('Database schema upgrade complete; existing rows and accounts retained.')
        finally:
            connection.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': lock})

# /marketmirror/database/upgrade.py
"""Bring the database to the current structure every time the server starts. No manual SQL is needed.

Handles a new empty database, the Week 1 database and an older full database:
  1. Creates any missing tables.
  2. Widens the four Week 1 FLOAT columns to DOUBLE NOT NULL (observations.value, forecasts.home/rent/stock).
  3. Applies the cleanup in scripts/fix_db.py when it finds anything to clean: retired sources, FHFA
     in-between months, unused tables and retired saved settings.
A verified backup is made first whenever an existing database is about to change. Nothing changes when the
database is already current, and administrator accounts, sessions and approved models are never touched.
An empty database is filled by the data worker right after startup (see operations/worker.py).
"""
from hashlib import sha256
from sqlalchemy import inspect, text
from sqlalchemy.types import Float
from marketmirror.database import schema

WIDEN = {'observations': ('value',), 'forecasts': ('home', 'rent', 'stock')}
# Third normal form: columns that repeated a fact stored elsewhere (or that can be worked out) are removed.
NORMALIZE = {'series_forecasts': ('generated_at', 'as_of'), 'forecast_evaluations': ('forecast', 'error')}


def _denormalized(connection):
    """(table, column) pairs that still hold a repeated or derived value."""
    inspector = inspect(connection)
    existing = set(inspector.get_table_names())
    return [(t, c) for t, cols in NORMALIZE.items() if t in existing
            for c in cols if c in {col['name'] for col in inspector.get_columns(t)}]


def _normalize(conn, progress):
    """Move each forecast run's generated_at/as_of into forecast_runs, then drop the repeated and derived columns."""
    found = _denormalized(conn)
    if ('series_forecasts', 'generated_at') in found:
        moved = conn.exec_driver_sql(
            'INSERT INTO forecast_runs (model_id, series, generated_at, as_of) '
            'SELECT model_id, series, MIN(generated_at), MIN(as_of) FROM series_forecasts sf '
            'WHERE NOT EXISTS (SELECT 1 FROM forecast_runs fr WHERE fr.model_id = sf.model_id AND fr.series = sf.series) '
            'GROUP BY model_id, series').rowcount
        progress(f'Moved {moved} forecast runs into forecast_runs.')
    for table, column in found:
        conn.exec_driver_sql(f'ALTER TABLE `{table}` DROP COLUMN `{column}`')
    if ('series_forecasts', 'generated_at') in found:
        names = {fk.get('name') for fk in inspect(conn).get_foreign_keys('series_forecasts')}
        if 'fk_series_forecasts_run' not in names:
            conn.exec_driver_sql('ALTER TABLE `series_forecasts` ADD CONSTRAINT `fk_series_forecasts_run` FOREIGN KEY (`model_id`, `series`) '
                                 'REFERENCES `forecast_runs` (`model_id`, `series`)')


def _cleanup(engine):
    """Items scripts/fix_db.py would change (those with a count above zero), excluding table creation."""
    from scripts import fix_db
    return [(label, n) for label, n in fix_db.plan(engine) if n and not label.startswith('Missing tables')]


def _narrow_columns(connection):
    inspector = inspect(connection)
    existing = set(inspector.get_table_names())
    found = []
    for table, columns in WIDEN.items():
        if table not in existing:
            continue
        actual = {c['name']: c for c in inspector.get_columns(table)}
        for name in columns:
            if name not in actual:
                continue
            col = actual[name]
            is_double = 'DOUBLE' in str(col['type']).upper()
            if is_double and not col['nullable']:
                continue
            if not isinstance(col['type'], Float):
                raise RuntimeError(f'{table}.{name} has an unexpected type ({col["type"]}); restore or review the database before starting.')
            found.append((table, name))
    return found


def plan(engine):
    """Everything upgrade() would change, as readable lines. An empty list means the database is current."""
    with engine.connect() as c:
        existing = set(inspect(c).get_table_names())
        missing = [t.name for t in schema.metadata.sorted_tables if t.name not in existing]
        for table in schema.metadata.sorted_tables:
            if table.name in existing:
                absent = set(table.columns.keys()) - {col['name'] for col in inspect(c).get_columns(table.name)}
                if absent:
                    raise RuntimeError(f'Table {table.name} is missing columns {sorted(absent)}. Restore a backup or review the database before starting.')
        narrow = _narrow_columns(c) if engine.dialect.name == 'mysql' else []
        extra = _denormalized(c) if engine.dialect.name == 'mysql' else []
    lines = [f'Create missing table {name}' for name in missing]
    lines += [f'Widen {table}.{column} from FLOAT to DOUBLE' for table, column in narrow]
    lines += [f'Normalize (3NF): remove {table}.{column}' for table, column in extra]
    if existing:
        lines += [f'{label}: {n}' for label, n in _cleanup(engine)]
    return lines


def upgrade(repo, backup=None, progress=lambda message: print(message, flush=True)):
    """Apply plan(). Returns the lines that were applied. Raises if the database is still not current afterwards."""
    engine = repo.engine
    if engine.dialect.name != 'mysql':
        repo.initialize()
        return []
    lock = 'mm-schema-' + sha256(str(engine.url.database).encode()).hexdigest()[:40]
    with engine.connect() as c:
        if c.execute(text('SELECT GET_LOCK(:name, 60)'), {'name': lock}).scalar() != 1:
            raise RuntimeError('Another Market Mirror process is upgrading the database. Stop it and start again.')
        try:
            changes = plan(engine)
            if not changes:
                progress('Database structure is current; nothing to change.')
                return []
            existing = inspect(engine).get_table_names()
            if existing and backup is not None:
                progress('Database backup saved before upgrade: ' + str(backup()))
            for line in changes:
                progress('Database upgrade: ' + line)
            repo.initialize()
            with engine.begin() as conn:
                for table, column in _narrow_columns(conn):
                    # A Week 1 row without a value carries no information; it is in the backup and is removed so the column can be NOT NULL.
                    empty = conn.exec_driver_sql(f'DELETE FROM `{table}` WHERE `{column}` IS NULL').rowcount
                    if empty:
                        progress(f'Removed {empty} rows of {table} with an empty {column} (kept in the backup).')
                    conn.exec_driver_sql(f'ALTER TABLE `{table}` MODIFY COLUMN `{column}` DOUBLE NOT NULL')
            with engine.begin() as conn:
                _normalize(conn, progress)
            if existing and _cleanup(engine):
                from scripts import fix_db
                with engine.connect() as conn:
                    has_data = bool(conn.execute(text('SELECT COUNT(*) FROM observations')).scalar())
                fix_db.apply(repo, progress, publish=has_data)
            left = plan(engine)
            if left:
                raise RuntimeError('Database upgrade incomplete: ' + '; '.join(left))
            repo.event('loaded', 'Database structure upgraded at startup: ' + '; '.join(changes)[:900])
            progress('Database upgrade complete; existing records, accounts and models kept.')
            return changes
        finally:
            c.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': lock})

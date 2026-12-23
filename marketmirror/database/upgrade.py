# /marketmirror/database/upgrade.py
"""Bring the database to the current structure at every start, after a backup; preview with: python -m marketmirror.database.upgrade --dry-run"""
import argparse
import json
import sys
from hashlib import sha256
from sqlalchemy import inspect, text, select, update
from sqlalchemy.schema import CreateColumn
from sqlalchemy.types import Float
from marketmirror.database import schema

RETIRED_SOURCES = ('gas', 'dollar', 'treasury10', 'rent_cpi')
UNUSED_TABLES = ('expense_rates', 'verification_codes')
OPTIONAL_TABLE = 'problem_reports'   # the oldest problem table: dropped only when empty
LEGACY_FORECASTS = 'forecasts'      # replaced by forecast_runs and series_forecasts
KEEP_PREFIXES = ('totp:', 'mfa:', 'account:')
KEEP_SETTINGS = ('policy', 'state', 'weekly_tests', 'email_alerts', 'historical_gap_limits', 'prepared_market_active', 'training_settings',
                 'test_settings', 'site_view', 'site_layout', 'fred_api', 'training_flow', 'training_inputs', 'calculation_settings')
QUARTER_MONTHS = ('01', '04', '07', '10')
WIDEN = {'observations': ('value',)}
# Columns added to existing tables since earlier versions. Any other missing column stops the upgrade.
ADDED = {'models': {c.name for c in schema.models.columns} - {'id', 'state', 'artifact'}, 'events': {'source'}, 'admin_sessions': {'signed_in_at'}}
NORMALIZE = {'series_forecasts': ('generated_at', 'as_of'), 'forecast_evaluations': ('forecast', 'error'), 'models': ('metadata_json',)}


def keyname(c):
    return '`key`' if c.dialect.name == 'mysql' else '"key"'


def count(c, sql, **params):
    return c.execute(text(sql), params).scalar() or 0


def columns(c, table):
    return {col['name']: col for col in inspect(c).get_columns(table)}


def retired_settings(c):
    keys = [row[0] for row in c.execute(text(f'SELECT {keyname(c)} FROM automation_settings'))]
    # Account keys (mfa:, account:, totp:) hold each administrator's authenticator and setup state: never removed.
    return [k for k in keys if k not in KEEP_SETTINGS and not k.startswith(KEEP_PREFIXES)]


def _narrow_columns(c):
    existing = set(inspect(c).get_table_names())
    found = []
    for table, names in WIDEN.items():
        if table not in existing:
            continue
        actual = columns(c, table)
        for name in names:
            col = actual.get(name)
            if col is None or ('DOUBLE' in str(col['type']).upper() and not col['nullable']):
                continue
            if not isinstance(col['type'], Float):
                raise RuntimeError(f'{table}.{name} has an unexpected type ({col["type"]}); restore or review the database before starting.')
            found.append((table, name))
    return found


def _denormalized(c):
    existing = set(inspect(c).get_table_names())
    return [(t, col) for t, cols in NORMALIZE.items() if t in existing for col in cols if col in columns(c, t)]


def _missing_columns(c, existing):
    found = []
    for table in schema.metadata.sorted_tables:
        if table.name not in existing:
            continue
        absent = set(table.columns.keys()) - set(columns(c, table.name))
        unknown = absent - ADDED.get(table.name, set())
        if unknown:
            raise RuntimeError(f'Table {table.name} is missing columns {sorted(unknown)}. Restore a backup or review the database before starting.')
        found += [(table.name, name) for name in sorted(absent)]
    return found


def _revision_link_missing(c, existing):
    if 'observation_revisions' not in existing:
        return False
    return not any(fk['referred_table'] == 'sources' for fk in inspect(c).get_foreign_keys('observation_revisions'))


def _report_texts(c, existing):
    """Problem alerts that still repeat a report's text."""
    if not {'visitor_reports', 'notifications'} <= existing:
        return 0
    return count(c, "SELECT COUNT(*) FROM notifications n JOIN visitor_reports v ON v.notification_id = n.id WHERE n.message NOT LIKE 'New problem report (%'")


def cleanup_plan(c, existing):
    """(description, number) for the clean-up items, only those with something to do."""
    found = []
    if 'observations' in existing:
        months = ', '.join(f"'{m}'" for m in QUARTER_MONTHS)
        found.append(('FHFA in-between months to remove', count(c, f"SELECT COUNT(*) FROM observations WHERE source='fhfa' AND SUBSTR(month,6,2) NOT IN ({months})")))
    names = ', '.join(f"'{s}'" for s in RETIRED_SOURCES)
    for table in ('observations', 'observation_revisions', 'held_revisions', 'sources'):
        if table in existing:
            column = keyname(c) if table == 'sources' else 'source'
            found.append((f'Retired-source rows in {table}', count(c, f'SELECT COUNT(*) FROM {table} WHERE {column} IN ({names})')))
    for table in UNUSED_TABLES:
        if table in existing:
            found.append((f'Unused table {table} to drop', 1))
    if OPTIONAL_TABLE in existing and not count(c, f'SELECT COUNT(*) FROM {OPTIONAL_TABLE}'):
        found.append((f'Unused table {OPTIONAL_TABLE} to drop', 1))
    if 'automation_settings' in existing:
        found.append(('Retired saved settings to remove', len(retired_settings(c))))
    if 'test_runs' in existing:
        found.append(('Fake failed test runs to remove', count(c, "SELECT COUNT(*) FROM test_runs WHERE summary = 'RuntimeError: bad regression'")))
    return [(label, n) for label, n in found if n]


def plan(engine):
    """Everything upgrade() would change, as readable lines. An empty list means the database is current."""
    with engine.connect() as c:
        existing = set(inspect(c).get_table_names())
        if not existing:
            return [f'Create table {t.name}' for t in schema.metadata.sorted_tables]
        lines = [f'Create missing table {t.name}' for t in schema.metadata.sorted_tables if t.name not in existing]
        lines += [f'Add column {t}.{col}' for t, col in _missing_columns(c, existing)]
        lines += [f'Widen {t}.{col} from FLOAT to DOUBLE' for t, col in _narrow_columns(c)]
        lines += [f'Normalize (3NF): move {t}.{col} into its own tables' if col == 'metadata_json' else f'Normalize (3NF): remove {t}.{col}' for t, col in _denormalized(c)]
        if 'automation_settings' in existing:
            n = count(c, f"SELECT COUNT(*) FROM automation_settings WHERE {keyname(c)} LIKE 'market!_%' ESCAPE '!'")
            if n:
                lines.append(f'Normalize (3NF): {n} published data versions kept as copies in settings, to publish again into market_versions')
        if LEGACY_FORECASTS in existing:
            rows = count(c, 'SELECT COUNT(*) FROM ' + LEGACY_FORECASTS)
            lines.append(f'Normalize (3NF): drop the old {LEGACY_FORECASTS} table ({rows} rows; replaced by series_forecasts)')
        if _revision_link_missing(c, existing):
            lines.append('Normalize (3NF): link observation_revisions to sources')
        n = _report_texts(c, existing)
        if n:
            lines.append(f'Normalize (3NF): {n} problem alerts that repeat the report text')
        lines += [f'{label}: {n}' for label, n in cleanup_plan(c, existing)]
    return lines


def _add_columns(engine, progress):
    with engine.begin() as c:
        existing = set(inspect(c).get_table_names())
        for table, name in _missing_columns(c, existing):
            ddl = CreateColumn(schema.metadata.tables[table].columns[name]).compile(dialect=engine.dialect)
            c.exec_driver_sql(f'ALTER TABLE `{table}` ADD COLUMN {ddl}')
            progress(f'Added column {table}.{name}.')
        if engine.dialect.name == 'mysql' and 'continued_from' in columns(c, 'models'):
            names = {fk.get('name') for fk in inspect(c).get_foreign_keys('models')}
            if 'fk_models_continued_from' not in names and not any(fk['constrained_columns'] == ['continued_from'] for fk in inspect(c).get_foreign_keys('models')):
                c.exec_driver_sql('ALTER TABLE `models` ADD CONSTRAINT `fk_models_continued_from` FOREIGN KEY (`continued_from`) REFERENCES `models` (`id`) ON DELETE SET NULL')


def _fill_event_sources(engine, progress):
    from marketmirror.database.repository import series_key
    with engine.begin() as c:
        rows = c.execute(text('SELECT id, message FROM events WHERE source IS NULL')).all()
        changed = 0
        for ident, message in rows:
            key = series_key(message or '')
            if key:
                c.execute(text('UPDATE events SET source = :s WHERE id = :i'), {'s': key, 'i': ident})
                changed += 1
    if changed:
        progress(f'Events: filled in the series for {changed} messages.')


def _move_model_details(engine, progress):
    from marketmirror.database import model_store
    with engine.begin() as c:
        rows = c.execute(text('SELECT id, metadata_json FROM models')).all()
        for ident, meta in rows:
            meta = meta if isinstance(meta, dict) else json.loads(meta or '{}')
            parent = meta.get('continued_from')
            if parent is not None and parent not in {r[0] for r in rows}:
                meta = dict(meta, continued_from=None, continued_from_missing=parent)
            c.execute(update(schema.models).where(schema.models.c.id == ident).values(continued_from=None))
            model_store.write(c, ident, meta)
        c.exec_driver_sql('ALTER TABLE `models` DROP COLUMN `metadata_json`')
    progress(f'Models: moved the details of {len(rows)} models into their own tables.')


def _normalize_forecast_runs(c, progress, found):
    if ('series_forecasts', 'generated_at') in found:
        moved = c.exec_driver_sql(
            'INSERT INTO forecast_runs (model_id, series, generated_at, as_of) '
            'SELECT model_id, series, MIN(generated_at), MIN(as_of) FROM series_forecasts sf '
            'WHERE NOT EXISTS (SELECT 1 FROM forecast_runs fr WHERE fr.model_id = sf.model_id AND fr.series = sf.series) '
            'GROUP BY model_id, series').rowcount
        progress(f'Moved {moved} forecast runs into forecast_runs.')
    for table, column in found:
        if table != 'models':
            c.exec_driver_sql(f'ALTER TABLE `{table}` DROP COLUMN `{column}`')
    if ('series_forecasts', 'generated_at') in found:
        names = {fk.get('name') for fk in inspect(c).get_foreign_keys('series_forecasts')}
        if 'fk_series_forecasts_run' not in names:
            c.exec_driver_sql('ALTER TABLE `series_forecasts` ADD CONSTRAINT `fk_series_forecasts_run` FOREIGN KEY (`model_id`, `series`) '
                              'REFERENCES `forecast_runs` (`model_id`, `series`)')


def _link_revisions(c, progress):
    gone = c.exec_driver_sql('DELETE FROM observation_revisions WHERE source NOT IN (SELECT `key` FROM sources)').rowcount
    c.exec_driver_sql('ALTER TABLE `observation_revisions` ADD CONSTRAINT `fk_observation_revisions_source` FOREIGN KEY (`source`) '
                      'REFERENCES `sources` (`key`) ON DELETE CASCADE')
    progress(f'Linked observation_revisions to sources ({gone} rows for removed sources dropped; they are in the backup).')


def _report_alerts(c, progress):
    from marketmirror.admin.pages.messages import alert_text
    rows = c.execute(text("SELECT n.id, v.category FROM notifications n JOIN visitor_reports v ON v.notification_id = n.id "
                          "WHERE n.message NOT LIKE 'New problem report (%'")).all()
    for ident, category in rows:
        c.execute(text('UPDATE notifications SET message = :m WHERE id = :i'), {'m': alert_text(category), 'i': ident})
    progress(f'Problem alerts: {len(rows)} now say only that a report arrived; the text stays with the report.')


def cleanup(repo, progress=print):
    """Remove retired and unused data (step 5). Returns True when anything changed."""
    engine = repo.engine
    with engine.connect() as c:
        existing = set(inspect(c).get_table_names())
        todo = cleanup_plan(c, existing)
    if not todo:
        return False
    names = ', '.join(f"'{s}'" for s in RETIRED_SOURCES)
    months = ', '.join(f"'{m}'" for m in QUARTER_MONTHS)
    with engine.begin() as c:
        key = keyname(c)
        if 'observations' in existing:
            n = c.execute(text(f"DELETE FROM observations WHERE source='fhfa' AND SUBSTR(month,6,2) NOT IN ({months})")).rowcount
            progress(f'FHFA: removed {n} in-between months.')
        for table in ('observation_revisions', 'held_revisions', 'observations'):
            if table in existing:
                n = c.execute(text(f'DELETE FROM {table} WHERE source IN ({names})')).rowcount
                progress(f'{table}: removed {n} retired-source rows.')
        if 'sources' in existing:
            n = c.execute(text(f'DELETE FROM sources WHERE {key} IN ({names})')).rowcount
            progress(f'sources: removed {n} retired sources.')
        if 'automation_settings' in existing:
            old = retired_settings(c)
            for name in old:
                c.execute(text(f'DELETE FROM automation_settings WHERE {key} = :k'), {'k': name})
            progress(f'Settings: removed {len(old)} retired entries' + (f" ({', '.join(old)})." if old else '.'))
        if 'test_runs' in existing:
            c.execute(text("DELETE FROM test_runs WHERE summary = 'RuntimeError: bad regression'"))
    for table in UNUSED_TABLES:
        if table in existing:
            with engine.begin() as c:
                c.execute(text(f'DROP TABLE {table}'))
            progress(f'Dropped unused table {table}.')
    if OPTIONAL_TABLE in existing:
        with engine.begin() as c:
            if not count(c, f'SELECT COUNT(*) FROM {OPTIONAL_TABLE}'):
                c.execute(text(f'DROP TABLE {OPTIONAL_TABLE}'))
                progress(f'Dropped unused table {OPTIONAL_TABLE}.')
    return True


def publish_again(repo, progress=print):
    """Publish the market data from the stored observations and keep only that version."""
    from marketmirror.data import prepared_market
    from marketmirror.database import market_store
    with repo.engine.connect() as c:
        if not count(c, 'SELECT COUNT(*) FROM observations'):
            progress('No market data yet; the data worker publishes it after downloading.')
            return None
    payload = prepared_market.prepare(repo, progress=progress)
    with repo.engine.begin() as c:
        n = market_store.remove_others(c, payload['version'])
    progress(f'Removed {n} older published data versions.')
    return payload


def apply(repo, progress=print):
    """Apply every step of plan() to a MySQL database (the caller holds the lock and has made the backup)."""
    engine = repo.engine
    repo.initialize()
    with engine.connect() as c:
        added = _missing_columns(c, set(inspect(c).get_table_names()))
    _add_columns(engine, progress)
    if ('events', 'source') in added:
        _fill_event_sources(engine, progress)
    republish = False
    with engine.begin() as c:
        for table, column in _narrow_columns(c):
            # A Week 1 row without a value carries no information; it is in the backup and is removed so the column can be NOT NULL.
            empty = c.exec_driver_sql(f'DELETE FROM `{table}` WHERE `{column}` IS NULL').rowcount
            if empty:
                progress(f'Removed {empty} rows of {table} with an empty {column} (kept in the backup).')
            c.exec_driver_sql(f'ALTER TABLE `{table}` MODIFY COLUMN `{column}` DOUBLE NOT NULL')
    with engine.begin() as c:
        found = _denormalized(c)
        _normalize_forecast_runs(c, progress, found)
    if ('models', 'metadata_json') in found:
        _move_model_details(engine, progress)
    with engine.begin() as c:
        existing = set(inspect(c).get_table_names())
        n = c.execute(text("DELETE FROM automation_settings WHERE `key` LIKE 'market!_%' ESCAPE '!'")).rowcount
        if n:
            # The pointer named one of those copies; publishing again sets it to the new version.
            c.execute(text("DELETE FROM automation_settings WHERE `key` = 'prepared_market_active'"))
            progress(f'Removed {n} published data versions kept as copies in settings.')
            republish = True
        if LEGACY_FORECASTS in existing:
            c.exec_driver_sql(f'DROP TABLE `{LEGACY_FORECASTS}`')
            progress(f'Dropped the old {LEGACY_FORECASTS} table (in the backup).')
        if _revision_link_missing(c, existing):
            _link_revisions(c, progress)
        if _report_texts(c, existing):
            _report_alerts(c, progress)
    republish = cleanup(repo, progress) or republish
    if republish:
        publish_again(repo, progress)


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
            apply(repo, progress)
            left = plan(engine)
            if left:
                raise RuntimeError('Database upgrade incomplete: ' + '; '.join(left))
            repo.event('loaded', 'Database structure upgraded: ' + '; '.join(changes)[:900])
            progress('Database upgrade complete; existing records, accounts and models kept.')
            return changes
        finally:
            c.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': lock})


def main(argv=None):
    parser = argparse.ArgumentParser(description='Bring the Market Mirror database to the current structure.')
    parser.add_argument('--dry-run', action='store_true', help='list what would change and change nothing')
    parser.add_argument('--skip-backup', action='store_true', help='only if you already made and checked a full mysqldump')
    args = parser.parse_args(argv)
    from filelock import FileLock, Timeout
    from marketmirror.core.config import ROOT, database_url
    from marketmirror.database.repository import Repository
    repo = Repository.connect(database_url())
    try:
        lines = plan(repo.engine)
        print('Planned changes:' if lines else 'The database is current; nothing to change.')
        for line in lines:
            print('  ' + line)
        if args.dry_run or not lines:
            return 0
        (ROOT / 'runtime').mkdir(parents=True, exist_ok=True)
        try:
            from marketmirror.operations.pipeline import exclusive
            with exclusive(ROOT):
                from marketmirror.operations import backup_tools
                upgrade(repo, backup=None if args.skip_backup else backup_tools.backup)
        except Timeout:
            print('A data or model job is running. Stop the application and worker, then run this again.')
            return 2
        print('Done.')
        return 0
    except Exception as exc:
        print(f'Not completed: {type(exc).__name__}: {exc}')
        print('Steps finished before the failure were kept, and the backup is in runtime/backups.')
        print('If the account lacks CREATE, ALTER or DROP, run this once as a MySQL administrator, then run it again:')
        print('  sudo mysql -N -e "SELECT CONCAT(\'GRANT CREATE, DROP, ALTER, REFERENCES, LOCK TABLES ON marketmirror.* TO \'\'\',user,\'\'\'@\'\'\',host,\'\'\';\') FROM mysql.user WHERE user=\'marketmirror_app\'" | sudo mysql')
        return 1
    finally:
        repo.engine.dispose()


if __name__ == '__main__':
    sys.exit(main())

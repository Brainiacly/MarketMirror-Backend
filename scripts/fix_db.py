# /scripts/fix_db.py
"""Bring an existing Market Mirror database in line with the reduced, in-scope application.

Run from the backend folder with the application and worker stopped:

    python scripts/fix_db.py --dry-run     # show what would change; changes nothing
    python scripts/fix_db.py               # back up, then apply

What it does (safe to run more than once):
  1. Makes a verified backup in runtime/backups (stops if the backup fails).
  2. Creates any missing tables (held revisions, maintenance notices, recovery codes, test runs).
  3. Keeps FHFA as published: one value per quarter. In-between months are estimates the app labels itself.
  4. Removes data sources that are not in Table 15 (gas, dollar index, 10-year treasury, rent CPI).
  5. Drops unused tables (expense_rates, verification_codes, and problem_reports when empty).
  6. Removes saved settings for features that were taken out, and normalizes the gap limit.
  7. Publishes the market data again from the stored observations, then removes older published versions.
  8. Reports any approved model in an older format, which must be replaced by training a new model.

It uses the database account in .env. That account needs DELETE, CREATE and DROP on the
database (granted by db/bootstrap.sql). Nothing is downloaded and no model is trained.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from filelock import FileLock, Timeout
from sqlalchemy import inspect, text

RETIRED_SOURCES = ('gas', 'dollar', 'treasury10', 'rent_cpi')
UNUSED_TABLES = ('expense_rates', 'verification_codes')
OPTIONAL_TABLE = 'problem_reports'   # dropped only when empty; problems are now admin alerts
KEEP_PREFIXES = ('market_', 'totp:', 'mfa:', 'account:')
KEEP_SETTINGS = ('policy', 'state', 'weekly_tests', 'email_alerts', 'historical_gap_limits', 'prepared_market_active', 'training_settings', 'test_settings', 'site_view', 'site_layout', 'fred_api', 'training_flow')
QUARTER_MONTHS = ('01', '04', '07', '10')


def keyname(engine):
    return '`key`' if engine.dialect.name == 'mysql' else '"key"'


def count(c, sql, **params):
    return c.execute(text(sql), params).scalar() or 0


def plan(engine):
    """Return the list of (description, number of rows or items) that apply() would change."""
    tables = set(inspect(engine).get_table_names())
    found = []
    with engine.connect() as c:
        if 'observations' in tables:
            months = ', '.join(f"'{m}'" for m in QUARTER_MONTHS)
            found.append(('FHFA in-between months to remove', count(c, f"SELECT COUNT(*) FROM observations WHERE source='fhfa' AND SUBSTR(month,6,2) NOT IN ({months})")))
        for table in ('observations', 'observation_revisions', 'held_revisions', 'sources'):
            if table in tables:
                column = keyname(engine) if table == 'sources' else 'source'
                names = ', '.join(f"'{s}'" for s in RETIRED_SOURCES)
                found.append((f'Retired-source rows in {table}', count(c, f"SELECT COUNT(*) FROM {table} WHERE {column} IN ({names})")))
        for table in UNUSED_TABLES:
            if table in tables:
                found.append((f'Unused table {table} to drop', 1))
        if OPTIONAL_TABLE in tables:
            rows = count(c, f'SELECT COUNT(*) FROM {OPTIONAL_TABLE}')
            found.append((f'Unused table {OPTIONAL_TABLE} to drop' if not rows else f'{OPTIONAL_TABLE} kept: it has {rows} rows (review, then drop it by hand)', 0 if rows else 1))
        if 'automation_settings' in tables:
            found.append(('Retired saved settings to remove', len(retired_settings(c))))
        if 'test_runs' in tables:
            found.append(('Fake failed test runs to remove', count(c, "SELECT COUNT(*) FROM test_runs WHERE summary = 'RuntimeError: bad regression'")))
        missing = [t for t in ('held_revisions', 'maintenance_notices', 'recovery_codes', 'test_runs') if t not in tables]
        found.append(('Missing tables to create: ' + (', '.join(missing) or 'none'), len(missing)))
    return found


def retired_settings(c):
    keys = [row[0] for row in c.execute(text(f'SELECT {keyname(c)} FROM automation_settings'))]
    # Account keys (mfa:, account:, totp:) hold each administrator's authenticator and setup state: never removed.
    return [k for k in keys if k not in KEEP_SETTINGS and not k.startswith(KEEP_PREFIXES)]


def apply(repo, progress=print, publish=True):
    from marketmirror.data import gap_policy
    from marketmirror.data import prepared_market
    engine = repo.engine
    key = keyname(engine)
    repo.initialize()
    progress('Tables checked; missing tables created.')
    tables = set(inspect(engine).get_table_names())
    names = ', '.join(f"'{s}'" for s in RETIRED_SOURCES)
    months = ', '.join(f"'{m}'" for m in QUARTER_MONTHS)
    with engine.begin() as c:
        removed = c.execute(text(f"DELETE FROM observations WHERE source='fhfa' AND SUBSTR(month,6,2) NOT IN ({months})")).rowcount
        progress(f'FHFA: removed {removed} in-between months.')
        for table in ('observation_revisions', 'held_revisions', 'observations'):
            if table in tables:
                n = c.execute(text(f'DELETE FROM {table} WHERE source IN ({names})')).rowcount
                progress(f'{table}: removed {n} retired-source rows.')
        n = c.execute(text(f'DELETE FROM sources WHERE {key} IN ({names})')).rowcount
        progress(f'sources: removed {n} retired sources.')
        old = retired_settings(c)
        for name in old:
            c.execute(text(f'DELETE FROM automation_settings WHERE {key} = :k'), {'k': name})
        progress(f'Settings: removed {len(old)} retired entries' + (f" ({', '.join(old)})." if old else '.'))
        if 'test_runs' in tables:
            # Fake runs written by an old launcher test that reached the real database ("RuntimeError: bad regression").
            n = c.execute(text("DELETE FROM test_runs WHERE summary = 'RuntimeError: bad regression'")).rowcount
            progress(f'Test runs: removed {n} fake failed runs left by an old test.')
    for table in UNUSED_TABLES:
        if table in tables:
            with engine.begin() as c:
                c.execute(text(f'DROP TABLE {table}'))
            progress(f'Dropped unused table {table}.')
    if OPTIONAL_TABLE in tables:
        with engine.begin() as c:
            rows = count(c, f'SELECT COUNT(*) FROM {OPTIONAL_TABLE}')
            if rows:
                progress(f'Kept {OPTIONAL_TABLE}: it has {rows} rows. Review them, then drop the table by hand.')
            else:
                c.execute(text(f'DROP TABLE {OPTIONAL_TABLE}'))
                progress(f'Dropped unused table {OPTIONAL_TABLE}.')
    # Gap limit: keep the administrator's number if it is valid, in the reduced format.
    from marketmirror.operations import automation
    saved = automation.load(repo, gap_policy.KEY)
    try:
        value = int(saved.get('consecutive', gap_policy.GapPolicy().consecutive))
        if not 0 <= value <= gap_policy.MAXIMUM:
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        value = gap_policy.GapPolicy().consecutive
    automation.save(repo, gap_policy.KEY, {'consecutive': value})
    progress(f'Gap limit set to {value} consecutive months.')
    if not publish:
        repo.event('loaded', 'Database aligned with the reduced application (no market data yet to publish)')
        return None
    # Publish again so the site uses only in-scope data, then remove older published versions.
    payload = prepared_market.prepare(repo, progress=progress)
    with engine.begin() as c:
        n = c.execute(text(f"DELETE FROM automation_settings WHERE {key} LIKE 'market!_%' ESCAPE '!' AND {key} <> :k"), {'k': 'market_' + payload['version']}).rowcount
    progress(f'Removed {n} older published data versions.')
    from marketmirror.forecasting.five_series import BASELINE_POLICY
    with engine.connect() as c:
        models = c.execute(text("SELECT id, metadata_json FROM models WHERE state='approved'")).all()
    for ident, meta in models:
        meta = meta if isinstance(meta, dict) else __import__('json').loads(meta or '{}')
        if meta.get('protocol') != 'five-v1' or meta.get('baseline_policy') != BASELINE_POLICY or not meta.get('admin_tested'):
            progress(f'Approved model {ident[:8]} uses an older format and is not used for forecasts. Train, test and approve a new model.')
    repo.event('loaded', 'Database aligned with the reduced application (scripts/fix_db.py)')
    return payload


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--dry-run', action='store_true', help='show what would change and change nothing')
    parser.add_argument('--skip-backup', action='store_true', help='only if you already made and checked a full mysqldump')
    args = parser.parse_args(argv)
    from marketmirror.core.config import ROOT, database_url
    from marketmirror.database.repository import Repository
    repo = Repository.connect(database_url())
    try:
        print('Planned changes:')
        for label, number in plan(repo.engine):
            print(f'  {label}: {number}')
        if args.dry_run:
            print('Dry run: nothing was changed.')
            return 0
        (ROOT / 'runtime').mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(str(ROOT / 'runtime' / 'model-pipeline.lock'), timeout=0):
                if not args.skip_backup:
                    from marketmirror.operations import backup_tools
                    print('Backup saved:', backup_tools.backup())
                apply(repo)
        except Timeout:
            print('A data or model job is running. Stop the application and worker, then run this again.')
            return 2
        print('Done. Next: sign in to the admin site, run a data update, then train, test and approve a new model.')
        return 0
    except Exception as exc:
        print(f'Not completed: {type(exc).__name__}: {exc}')
        print('Steps finished before the failure were kept, and the backup is in runtime/backups.')
        print('If the account lacks CREATE or DROP, run this once as a MySQL administrator, then run the script again:')
        print('  sudo mysql -N -e "SELECT CONCAT(\'GRANT CREATE, DROP, ALTER, LOCK TABLES ON marketmirror.* TO \'\'\',user,\'\'\'@\'\'\',host,\'\'\';\') FROM mysql.user WHERE user=\'marketmirror_app\'" | sudo mysql')
        return 1
    finally:
        repo.engine.dispose()


if __name__ == '__main__':
    raise SystemExit(main())

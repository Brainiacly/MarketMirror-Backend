# /marketmirror/database/upgrade.py
"""The database structure check at startup. An empty database gets the report's tables and fixed rows. A database still in the old
structure is never changed here: the server stops with the one command that moves it (scripts/rebuild_database.py), so the site never
runs on a half-moved database."""
from sqlalchemy import inspect
from marketmirror.database import design

OLD_MARKERS = ('automation_settings', 'models', 'sources', 'notifications', 'visitor_reports', 'surveys', 'series_forecasts')
# Columns of removed features (Model Tuning's processor share, Train to target): (table, check constraint or None, columns). Startup drops them when found.
RETIRED = (('job_settings', 'ck_cpu_share', ('tuning_cpu_share', 'tuning_cpu_share_busy')),
           ('training_settings', None, ('train_to_target', 'target_loss', 'target_error', 'min_improvement', 'stale_epochs', 'time_cap_minutes', 'max_restarts')))


def retired(c):
    """The retired columns still in this database, by table."""
    tables = set(inspect(c).get_table_names())
    found = []
    for table, check, columns in RETIRED:
        if table in tables:
            have = {col['name'] for col in inspect(c).get_columns(table)}
            left = [name for name in columns if name in have]
            if left:
                found.append((table, check, left))
    return found


class OldStructure(RuntimeError):
    pass


def plan(engine):
    """What startup would do, in words, without changing anything."""
    with engine.connect() as c:
        tables = set(inspect(c).get_table_names())
        found = {t: {col['name'] for col in inspect(c).get_columns(t)} for t in tables & set(design.metadata.tables)}
    old = sorted(tables & set(OLD_MARKERS))
    if old:
        return [f'The database is in the old structure ({", ".join(old)}). Stop the service and run: .venv/bin/python -m scripts.rebuild_database']
    lines = []
    with engine.connect() as c:
        lines += [f'Remove {", ".join(cols)} from {table} (a removed feature)' for table, _, cols in retired(c)]
    missing = [t.name for t in design.metadata.sorted_tables if t.name not in tables]
    if missing:
        lines.append(f'Create {len(missing)} table{"s" if len(missing) != 1 else ""}: {", ".join(missing)}' if len(missing) < len(design.metadata.tables) else 'Create every table and add the fixed rows')
    for name, cols in found.items():
        want = {col.name for col in design.metadata.tables[name].columns}
        if want - cols:
            lines.append(f'{name} is missing {", ".join(sorted(want - cols))}: restore a backup made by this version or rebuild the database')
    return lines


def upgrade(repo, backup=None):
    """Create what is missing in a new database and add the fixed rows. Stops the start on an old or damaged structure."""
    lines = plan(repo.engine)
    blocked = [l for l in lines if l.startswith('The database is in the old structure') or ' is missing ' in l]
    if blocked:
        raise OldStructure(blocked[0])
    with repo.engine.begin() as c:
        for table, check, columns in retired(c):
            if c.dialect.name == 'mysql':
                names = {k['name'] for k in inspect(c).get_check_constraints(table)}
                if check and check in names:
                    c.exec_driver_sql(f'ALTER TABLE `{table}` DROP CHECK `{check}`')
            for name in columns:
                c.exec_driver_sql(f'ALTER TABLE `{table}` DROP COLUMN `{name}`' if c.dialect.name == 'mysql' else f'ALTER TABLE "{table}" DROP COLUMN "{name}"')
    repo.initialize()
    return lines

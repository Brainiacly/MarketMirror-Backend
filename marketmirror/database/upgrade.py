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


# Columns added after the rebuild, with how to add them to a database that predates them: (table, column, MySQL definition, SQLite definition).
ADDED_COLUMNS = (('site_images', 'alt_text', "VARCHAR(250) NOT NULL DEFAULT ''", "VARCHAR(250) NOT NULL DEFAULT ''"),
                 ('site_images', 'archived', 'BOOLEAN NOT NULL DEFAULT 0', 'BOOLEAN NOT NULL DEFAULT 0'),
                 ('held_backfills', 'reason', "VARCHAR(250) NOT NULL DEFAULT ''", "VARCHAR(250) NOT NULL DEFAULT ''"),
                 ('training_settings', 'start_from', "VARCHAR(12) NOT NULL DEFAULT 'zero'", "VARCHAR(12) NOT NULL DEFAULT 'zero'"),
                 ('training_settings', 'train_for', "VARCHAR(8) NOT NULL DEFAULT 'month'", "VARCHAR(8) NOT NULL DEFAULT 'month'"),
                 ('site_settings', 'admin_sidebar', "VARCHAR(8) NOT NULL DEFAULT 'both'", "VARCHAR(8) NOT NULL DEFAULT 'both'"),
                 ('job_settings', 'next_training_seed', 'BIGINT NULL', 'BIGINT NULL'), ('job_settings', 'next_seed_from', 'VARCHAR(32) NULL', 'VARCHAR(32) NULL'))
# Starting weights and biases set by hand (Train, Advanced). TEXT columns cannot have a default in MySQL, so empty values are stored as NULL.
ADDED_COLUMNS += tuple(('training_settings', f'{kind}_{name}', mysql, sqlite) for kind in ('weight', 'bias') for name, mysql, sqlite in (
    ('mode', "VARCHAR(6) NOT NULL DEFAULT 'random'", "VARCHAR(6) NOT NULL DEFAULT 'random'"), ('scope', "VARCHAR(4) NOT NULL DEFAULT 'all'", "VARCHAR(4) NOT NULL DEFAULT 'all'"),
    ('value', 'DOUBLE NOT NULL DEFAULT 0', 'FLOAT NOT NULL DEFAULT 0'), ('nodes', 'TEXT NULL', 'TEXT NULL'), ('each', 'MEDIUMTEXT NULL', 'TEXT NULL')))
# Check rules that were widened: (table, name, new rule, text only the new rule has). Startup replaces the old rule on MySQL.
WIDENED_CHECKS = (('site_images', 'ck_image_type', "mime_type IN ('image/png','image/jpeg','image/webp','image/gif')", 'image/gif'),
                  ('version_decisions', 'ck_decision', "decision IN ('approved','rejected','retired','restored','deleted')", 'deleted'),
                  ('job_settings', 'ck_parallel_limit', 'parallel_limit BETWEEN 1 AND 32', '32'))


def added(c):
    """The added columns this database does not have yet: [(table, column, definition)]."""
    tables = set(inspect(c).get_table_names())
    out = []
    for table, column, mysql, sqlite in ADDED_COLUMNS:
        if table in tables and column not in {col['name'] for col in inspect(c).get_columns(table)}:
            out.append((table, column, mysql if c.dialect.name == 'mysql' else sqlite))
    return out


def widened(c):
    """The widened check rules this MySQL database still has in their old form."""
    if c.dialect.name != 'mysql':
        return []
    tables = set(inspect(c).get_table_names())
    out = []
    for table, name, rule, marker in WIDENED_CHECKS:
        if table not in tables:
            continue
        found = {k['name']: str(k.get('sqltext', '')) for k in inspect(c).get_check_constraints(table)}
        if name not in found or marker not in found[name]:
            out.append((table, name, rule, name in found))
    return out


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
        pending = added(c)
        lines += [f'Add {column} to {table}' for table, column, _ in pending]
        lines += [f'Widen the {name} rule on {table}' for table, name, _, _ in widened(c)]
    adding = {(table, column) for table, column, _ in pending}
    missing = [t.name for t in design.metadata.sorted_tables if t.name not in tables]
    if missing:
        lines.append(f'Create {len(missing)} table{"s" if len(missing) != 1 else ""}: {", ".join(missing)}' if len(missing) < len(design.metadata.tables) else 'Create every table and add the fixed rows')
    for name, cols in found.items():
        want = {col.name for col in design.metadata.tables[name].columns} - {column for table, column in adding if table == name}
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
        for table, column, definition in added(c):
            c.exec_driver_sql(f'ALTER TABLE `{table}` ADD COLUMN `{column}` {definition}' if c.dialect.name == 'mysql' else f'ALTER TABLE "{table}" ADD COLUMN "{column}" {definition}')
        for table, name, rule, exists in widened(c):
            if exists:
                c.exec_driver_sql(f'ALTER TABLE `{table}` DROP CHECK `{name}`')
            c.exec_driver_sql(f'ALTER TABLE `{table}` ADD CONSTRAINT `{name}` CHECK ({rule})')
    repo.initialize()
    return lines

# /marketmirror/database/upgrade.py
"""The database structure check at startup. An empty database gets the report's tables and fixed rows. A database still in the old
structure is never changed here: the server stops with the one command that moves it (scripts/rebuild_database.py), so the site never
runs on a half-moved database."""
from sqlalchemy import inspect
from marketmirror.database import design

OLD_MARKERS = ('automation_settings', 'models', 'sources', 'notifications', 'visitor_reports', 'surveys', 'series_forecasts')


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
    repo.initialize()
    return lines

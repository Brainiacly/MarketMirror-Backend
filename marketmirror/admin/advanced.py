# /marketmirror/admin/advanced.py
"""Settings > Advanced: put chosen settings back to their defaults, purge all models, or purge the application database."""
import shutil
from sqlalchemy import delete, select
from marketmirror.core.config import ROOT
from marketmirror.operations import automation

# (form name, label, settings keys, checked by default)
RESET_GROUPS = (
    ('training', 'Training settings, model inputs and what happens after training', ('training_settings', 'training_inputs', 'training_flow'), False),
    ('tests', 'Model test settings (pass rules)', ('test_settings',), False),
    ('gaps', 'Missing data points (how missing months are filled)', ('historical_gap_limits',), False),
    ('held', 'Revision hold limits (when a changed value is held for review)', ('revision_limits',), False),
    ('calc', 'Calculations', ('calculation_settings',), False),
    ('loans', 'Loan terms offered to visitors (back to every 5 years from 5 to 50)', ('loan_terms',), False),
    ('cleanup', 'Automatic model cleanup', ('model_cleanup',), False),
    ('schedule', 'Data maintenance and testing schedule', ('policy',), False),
    ('site', 'Public site view and beta layout', ('site_view', 'site_layout'), False),
    ('alerts', 'Email alerts', ('email_alerts',), False),
)
GROUPS = {name: (label, keys) for name, label, keys, _ in RESET_GROUPS}


def reset(repo, names):
    """Remove the saved values for the chosen groups, so each falls back to its default exactly as on a new install."""
    from marketmirror.database.schema import automation_settings
    chosen = [n for n in names if n in GROUPS]
    if not chosen:
        raise ValueError('Choose at least one group of settings to reset.')
    keys = [k for n in chosen for k in GROUPS[n][1]]
    with repo.engine.begin() as c:
        c.execute(delete(automation_settings).where(automation_settings.c.key.in_(keys)))
    return [GROUPS[n][0] for n in chosen]


def model_counts(repo):
    rows = repo.models()
    out = {}
    for m in rows:
        out[m['state']] = out.get(m['state'], 0) + 1
    return out


def clear_models(repo, progress=lambda _: None):
    """Delete every model, the approved one included, with its stored forecasts, test results and files."""
    from marketmirror.database.schema import models, series_forecasts, forecast_runs, forecast_evaluations, market_versions
    from marketmirror.database import model_store
    from marketmirror.data.prepared_market import prepare
    removed = 0
    with repo.engine.begin() as c:
        removed = len(c.execute(select(models.c.id)).all())
        for table in (forecast_evaluations, series_forecasts, forecast_runs):
            c.execute(delete(table))
        model_store.delete_all_details(c)
        c.execute(models.update().values(continued_from=None))
        c.execute(market_versions.update().values(model_id=None))
        from marketmirror.database.schema import market_forecast_series
        c.execute(market_forecast_series.update().values(model_id=None))
        c.execute(delete(models))
    root = (ROOT / 'runtime' / 'models')
    files = 0
    if root.is_dir():
        for folder in root.iterdir():
            if folder.is_dir() and folder.resolve().is_relative_to(root.resolve()):
                shutil.rmtree(folder, ignore_errors=True)
                files += 1
    progress(f'Removed {removed} models and {files} model folders')
    prepare(repo, progress=progress)
    return removed


# Kept by a database purge: what an administrator needs to sign in.
SIGN_IN_TABLES = ('admins', 'recovery_codes', 'admin_sessions')


def purge_plan(repo):
    """Rows in every table and what a database purge would do to each, without changing anything."""
    from sqlalchemy import func
    from marketmirror.database import schema
    with repo.engine.connect() as c:
        rows = [(t.name, c.execute(select(func.count()).select_from(t)).scalar_one(), t.name in SIGN_IN_TABLES) for t in schema.metadata.sorted_tables]
    files = ROOT / 'runtime' / 'models'
    folders = sum(1 for f in files.iterdir() if f.is_dir()) if files.is_dir() else 0
    return {'tables': rows, 'emptied': sum(n for _, n, keep in rows if not keep), 'model_folders': folders}


def purge_database(repo, username, progress=lambda _: None):
    """Empty every table except the sign-in tables, delete the model files, scan results and job output, then check sign-in still works.

    Backups are files, not part of the database, and are kept. Settings go back to their defaults.
    """
    from sqlalchemy import func
    from marketmirror.database import schema
    with repo.engine.connect() as c:
        before = c.execute(select(func.count()).select_from(schema.admins)).scalar_one()
    with repo.engine.begin() as c:
        for table in reversed(schema.metadata.sorted_tables):
            if table.name not in SIGN_IN_TABLES:
                c.execute(delete(table))
    removed = 0
    root = ROOT / 'runtime' / 'models'
    if root.is_dir():
        for folder in root.iterdir():
            if folder.is_dir() and folder.resolve().is_relative_to(root.resolve()):
                shutil.rmtree(folder, ignore_errors=True)
                removed += 1
    scan = ROOT / 'runtime' / 'sweep'
    if scan.is_dir():
        shutil.rmtree(scan, ignore_errors=True)
    for name in ('admin-jobs.log', 'pipeline.log', 'admin-run.txt'):
        (ROOT / 'runtime' / 'quality' / name).unlink(missing_ok=True)
    with repo.engine.connect() as c:
        after = c.execute(select(func.count()).select_from(schema.admins)).scalar_one()
        still = c.execute(select(schema.admins.c.username).where(schema.admins.c.username == username)).first()
        left = sum(c.execute(select(func.count()).select_from(t)).scalar_one() for t in schema.metadata.sorted_tables if t.name not in SIGN_IN_TABLES)
    if after != before or still is None or left:
        raise RuntimeError('The purge did not finish as expected. Restore the backup made just before it on Backup and restore.')
    progress(f'Database purged: every table emptied except sign-in; {removed} model folders removed; {after} administrator account(s) kept')
    return {'admins': after, 'model_folders': removed}

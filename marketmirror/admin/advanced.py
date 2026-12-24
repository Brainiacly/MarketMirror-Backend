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
    ('site', 'Public site view, beta layout, and the order of page sections (custom pictures are kept)', ('site_view', 'site_layout'), False),
    ('alerts', 'Email alerts', ('email_alerts',), False),
)
GROUPS = {name: (label, keys) for name, label, keys, _ in RESET_GROUPS}


def reset(repo, names):
    """Put the chosen groups back to their defaults, exactly as on a new install."""
    from marketmirror.database import settings_store
    chosen = [n for n in names if n in GROUPS]
    if not chosen:
        raise ValueError('Choose at least one group of settings to reset.')
    with repo.engine.begin() as c:
        for key in (k for n in chosen for k in GROUPS[n][1]):
            settings_store.reset(c, key)
    if 'site' in chosen:
        from marketmirror.web import page_items
        page_items.reset(repo)
    return [GROUPS[n][0] for n in chosen]


def model_counts(repo):
    rows = repo.models()
    out = {}
    for m in rows:
        out[m['state']] = out.get(m['state'], 0) + 1
    return out


def clear_models(repo, progress=lambda _: None):
    """Delete every model, the approved one included, with its forecasts, test results and files. The baselines are kept."""
    from marketmirror.database import model_store
    from marketmirror.data.prepared_market import prepare
    with repo.engine.begin() as c:
        removed = len(model_store.load(c, lock=True))
        model_store.remove_all(c)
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
SIGN_IN_TABLES = ('admins', 'authenticators', 'recovery_codes', 'admin_sessions')
# What a purge must leave empty: everything recorded while the site runs (the fixed lists and settings are put back by the seed).
PURGED = ('data_updates', 'observations', 'observation_revisions', 'start_prices', 'minimum_cash', 'training_datasets', 'lstm_versions',
          'model_features', 'evaluations', 'version_decisions', 'forecast_runs', 'forecasts', 'forecast_checks', 'events', 'alerts',
          'problem_reports', 'maintenance_notices', 'test_runs', 'test_results', 'backups', 'restores', 'survey_responses')


def purge_plan(repo):
    """Rows in every table and what a database purge would do to each, without changing anything."""
    from sqlalchemy import func
    from marketmirror.database import design as schema
    with repo.engine.connect() as c:
        rows = [(t.name, c.execute(select(func.count()).select_from(t)).scalar_one(), t.name in SIGN_IN_TABLES) for t in schema.metadata.sorted_tables]
    files = ROOT / 'runtime' / 'models'
    folders = sum(1 for f in files.iterdir() if f.is_dir()) if files.is_dir() else 0
    return {'tables': rows, 'emptied': sum(n for _, n, keep in rows if not keep), 'model_folders': folders}


def purge_database(repo, username, progress=lambda _: None):
    """Empty every table except the sign-in tables, delete the model files, scan results and job output, then check sign-in still works.

    Backups are files, not part of the database, and are kept. The fixed lists (places, series, lookups) and every setting go back to
    their new-install values.
    """
    from sqlalchemy import func
    from marketmirror.database import design as schema, seed
    with repo.engine.connect() as c:
        before = c.execute(select(func.count()).select_from(schema.admins)).scalar_one()
    with repo.engine.begin() as c:
        for table in reversed(schema.metadata.sorted_tables):
            if table.name not in SIGN_IN_TABLES:
                c.execute(delete(table))
        seed.seed(c)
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
        left = sum(c.execute(select(func.count()).select_from(t)).scalar_one() for t in schema.metadata.sorted_tables if t.name in PURGED)
    if after != before or still is None or left:
        raise RuntimeError('The purge did not finish as expected. Restore the backup made just before it on Backup and restore.')
    progress(f'Database purged: everything emptied except sign-in, the fixed lists and default settings; {removed} model folders removed; {after} administrator account(s) kept')
    return {'admins': after, 'model_folders': removed}

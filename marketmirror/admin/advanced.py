# /marketmirror/admin/advanced.py
"""Settings > Advanced: put settings back to their defaults, and clear all models."""
import shutil
from sqlalchemy import delete, select
from marketmirror.core.config import ROOT
from marketmirror.operations import automation

# (form name, label, settings keys, checked by default)
RESET_GROUPS = (
    ('training', 'Training settings, model inputs and what happens after training', ('training_settings', 'training_inputs', 'training_flow'), True),
    ('tests', 'Model test settings (pass rules)', ('test_settings',), True),
    ('gaps', 'Missing data points (how missing months are filled)', ('historical_gap_limits',), True),
    ('calc', 'Calculations', ('calculation_settings',), True),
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

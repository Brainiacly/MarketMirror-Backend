# /marketmirror/database/model_store.py
"""Saved models, stored in third normal form and read back as one record."""
from sqlalchemy import select, delete, insert, update
from marketmirror.database.schema import models, model_features, model_series_results, model_reports

# record key -> column name (the same unless the name is reserved in SQL)
COLUMNS = {'protocol': str, 'baseline_policy': str, 'diagnostic_version': int, 'output_head': str, 'precision': str,
           'first_month': str, 'last_month': str, 'train_through': str, 'validation_through': str, 'started_at': str, 'trained_at': str,
           'tested_at': str, 'training_data_path': str, 'best_epoch': int, 'epochs': int, 'total_epochs': int, 'continued_from': str,
           'seed': int, 'learning_rate': float, 'hidden': int, 'layers': int, 'lookback': int, 'admin_tested': bool, 'eligible': bool,
           'artifact_reproduced': bool, 'compatibility_passed': bool, 'reason': str, 'range_note': str, 'artifact_sha256': str,
           'training_data_sha256': str}
RENAMED = {'precision': 'model_precision'}
# Keys that are kept even when empty (None), because training always writes them.
KEEP_NONE = {'continued_from', 'seed'}
SERIES_COLUMNS = {'method': str, 'reason': str, 'lstm_error': float, 'baseline_error': float, 'error_limit': float, 'tolerance': float,
                  'error_allowance': float, 'lstm_validation': float, 'baseline_validation': float, 'residual_quantile': float,
                  'lstm_residual_quantile': float, 'baseline_residual_quantile': float, 'lstm_eligible': bool, 'baseline_eligible': bool,
                  'test_months': int, 'validation_months': int, 'training_targets': int, 'verified_months': int, 'horizon_months': int, 'test_origins': int}


def fits(value, kind):
    if value is None:
        return True
    if kind is bool:
        return isinstance(value, bool)
    if kind is int:
        return isinstance(value, int) and not isinstance(value, bool) and -2 ** 63 <= value < 2 ** 63
    if kind is float:
        return isinstance(value, float) or (isinstance(value, int) and not isinstance(value, bool) and False)
    return isinstance(value, kind)


def split(meta):
    """Return (columns, features, series_rows, reports) for one record's details."""
    meta = dict(meta or {})
    cols, reports = {}, {}
    for key, kind in COLUMNS.items():
        if key in meta and fits(meta[key], kind) and (meta[key] is not None or key in KEEP_NONE):
            cols[RENAMED.get(key, key)] = meta.pop(key)
    features = []
    names, mean, sd = meta.get('features'), meta.get('mean'), meta.get('sd')
    if isinstance(names, list) and names and all(isinstance(n, str) for n in names) and len(set(names)) == len(names):
        def column(values):
            return isinstance(values, list) and len(values) == len(names) and all(isinstance(v, float) for v in values)
        features = [{'position': i, 'feature': n, 'mean': None, 'sd': None} for i, n in enumerate(names)]
        meta.pop('features')
        for key in ('mean', 'sd'):
            values = meta.get(key)
            if column(values):
                for row, v in zip(features, values):
                    row[key] = v
                meta.pop(key)
    series = []
    methods = meta.get('methods')
    if isinstance(methods, dict) and all(isinstance(k, str) and isinstance(v, dict) and all(f in SERIES_COLUMNS and fits(x, SERIES_COLUMNS[f]) and x is not None for f, x in v.items())
                                         for k, v in methods.items()):
        series = [{'series': k, **v} for k, v in methods.items()]
        meta.pop('methods')
    reports = meta   # everything left: nested reports and anything that did not fit a column
    return cols, features, series, reports


def join(row, features, series, reports):
    meta = {}
    for key in COLUMNS:
        value = row.get(RENAMED.get(key, key))
        if value is not None or key in KEEP_NONE and row.get('_has_' + key):
            meta[key] = value
    for key in KEEP_NONE:
        if key not in meta and row.get('protocol') == 'five-v1':
            meta[key] = row.get(RENAMED.get(key, key))
    if features:
        ordered = sorted(features, key=lambda f: f['position'])
        meta['features'] = [f['feature'] for f in ordered]
        for key in ('mean', 'sd'):
            if all(f[key] is not None for f in ordered):
                meta[key] = [f[key] for f in ordered]
    if series:
        meta['methods'] = {s['series']: {k: s[k] for k in SERIES_COLUMNS if s.get(k) is not None} for s in series}
    for r in reports:
        meta[r['name']] = r['body']
    return meta


def write(c, ident, meta):
    cols, features, series, reports = split(meta)
    blank = {RENAMED.get(k, k): None for k in COLUMNS}
    c.execute(update(models).where(models.c.id == ident).values(**(blank | cols)))
    for table in (model_features, model_series_results, model_reports):
        c.execute(delete(table).where(table.c.model_id == ident))
    if features:
        c.execute(insert(model_features), [dict(f, model_id=ident) for f in features])
    if series:
        c.execute(insert(model_series_results), [dict(s, model_id=ident) for s in series])
    if reports:
        c.execute(insert(model_reports), [{'model_id': ident, 'name': k, 'body': v} for k, v in reports.items()])


def add(c, ident, state, artifact, meta):
    """Insert a new model with its details (inside the caller's transaction)."""
    c.execute(insert(models).values(id=ident, state=state, artifact=artifact))
    write(c, ident, meta)


def set_meta(c, ident, meta, state=None):
    """Replace a model's details; with state, only while the model is still in that state. Returns rows changed."""
    q = select(models.c.id).where(models.c.id == ident)
    if state is not None:
        q = q.where(models.c.state == state)
    if c.execute(q.with_for_update()).first() is None:
        return 0
    write(c, ident, meta)
    return 1


def load(c, lock=False, ident=None):
    """Every model (or one) as {'id', 'state', 'artifact', 'metadata_json'}, in id order."""
    q = select(models).order_by(models.c.id)
    if ident is not None:
        q = q.where(models.c.id == ident)
    if lock:
        q = q.with_for_update()
    rows = [dict(r) for r in c.execute(q).mappings()]
    if not rows:
        return []
    ids = [r['id'] for r in rows]
    grouped = {name: {} for name in ('f', 's', 'r')}
    for name, table in (('f', model_features), ('s', model_series_results), ('r', model_reports)):
        for r in c.execute(select(table).where(table.c.model_id.in_(ids))).mappings():
            grouped[name].setdefault(r['model_id'], []).append(dict(r))
    return [{'id': r['id'], 'state': r['state'], 'artifact': r['artifact'],
             'metadata_json': join(r, grouped['f'].get(r['id'], []), grouped['s'].get(r['id'], []), grouped['r'].get(r['id'], []))} for r in rows]


def delete_all_details(c, ident=None):
    for table in (model_features, model_series_results, model_reports):
        c.execute(delete(table) if ident is None else delete(table).where(table.c.model_id == ident))

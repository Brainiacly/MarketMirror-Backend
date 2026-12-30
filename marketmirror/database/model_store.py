# /marketmirror/database/model_store.py
"""Saved models in the report's tables, read back as one record {'id', 'state', 'artifact', 'metadata_json'}.

model_versions, lstm_versions and training_datasets hold the recipe and files, model_features the inputs and their scaling, evaluations,
test_periods, evaluation_errors and acceptance_checks the test results, and version_decisions the approvals. A model's state is its newest
decision (no decision: candidate). The rest of a model's working record (training charts, reasons, notes) is a document kept beside its
files, runtime/models/<id>/details.json, not in the database."""
import json
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import select, insert, update, delete, func
from marketmirror.database import design as d

STATE = {'approved': 'approved', 'restored': 'approved', 'retired': 'retired', 'rejected': 'rejected', 'deleted': 'deleted'}
GROUP_MEASURES = ('home', 'rent', 'stock')


def _root():
    from marketmirror.core.config import ROOT
    return ROOT / 'runtime' / 'models'


def _details_path(ident):
    return _root() / ident / 'details.json'


def _read_details(ident):
    path = _details_path(ident)
    try:
        return json.loads(path.read_text(encoding='utf8')) if path.is_file() else {}
    except (OSError, ValueError):
        return {}


def _write_details(ident, extra):
    path = _details_path(ident)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(extra, allow_nan=False, default=str), encoding='utf8')
    tmp.replace(path)


def _when(value):
    from marketmirror.database.settings_store import _when as parse
    try:
        return parse(value)
    except (TypeError, ValueError):
        return None


def next_month(month):
    y, mo = int(month[:4]), int(month[5:7])
    y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return f'{y:04d}-{mo:02d}'


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _int(value, default=0, limit=2**31):
    return value if isinstance(value, int) and not isinstance(value, bool) and -limit < value < limit else default


def _num(value, default=0.0):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _text(value, default=''):
    return value if isinstance(value, str) and value else default


def _series(c):
    return {code: sid for code, sid in c.execute(select(d.market_series.c.code, d.market_series.c.series_id))}


def _measure_of(series_code, measures):
    from marketmirror.forecasting.test_settings import group_of
    group = group_of(series_code)
    return group if group in GROUP_MEASURES else measures.get(series_code, series_code)


# ---------- writing ----------
def _version_rows(c, ident, artifact, meta):
    created = _when(meta.get('trained_at')) or _when(meta.get('started_at')) or _now()
    label = _text(meta.get('display_name'), f'LSTM {ident[:8]}')[:100]
    sha = _text(meta.get('training_data_sha256'), f'none-{ident}')
    dataset = c.execute(select(d.training_datasets.c.dataset_id).where(d.training_datasets.c.sha256 == sha)).scalar_one_or_none()
    if dataset is None:
        dataset = c.execute(insert(d.training_datasets).values(created_at=created, through_month=_text(meta.get('last_month'), _text(meta.get('validation_through'), '')),
                                                               sha256=sha, stored_path=_text(meta.get('training_data_path'), ''))).inserted_primary_key[0]
    lstm = dict(dataset_id=dataset, train_through=_text(meta.get('train_through')), validation_through=_text(meta.get('validation_through')),
                lookback=_int(meta.get('lookback')), hidden=_int(meta.get('hidden')), layers=_int(meta.get('layers')),
                learning_rate=_num(meta.get('learning_rate')), seed=_int(meta.get('seed'), 0, 2**63),
                epochs_run=_int(meta.get('total_epochs'), _int(meta.get('epochs'))), best_epoch=meta.get('best_epoch') if isinstance(meta.get('best_epoch'), int) else None,
                artifact_path=artifact, artifact_sha256=meta.get('artifact_sha256') if isinstance(meta.get('artifact_sha256'), str) else None)
    return created, label, lstm


def _write_features(c, ident, meta):
    c.execute(delete(d.model_features).where(d.model_features.c.version_id == ident))
    names, mean, sd = meta.get('features'), meta.get('mean'), meta.get('sd')
    if not (isinstance(names, list) and names and isinstance(mean, list) and isinstance(sd, list) and len(mean) == len(sd) == len(names)):
        return False
    ids = _series(c)
    if any(n not in ids for n in names):
        return False
    c.execute(insert(d.model_features), [dict(version_id=ident, position=i, series_id=ids[n], mean=float(m), sd=float(s))
                                         for i, (n, m, s) in enumerate(zip(names, mean, sd))])
    return True


def _write_evaluation(c, ident, meta):
    """Record a finished test once: its periods, each forecast's LSTM and baseline errors, and the checks."""
    methods, tested = meta.get('methods'), _when(meta.get('tested_at'))
    if not meta.get('admin_tested') or not isinstance(methods, dict) or not methods or tested is None:
        return
    already = c.execute(select(d.evaluations.c.evaluation_id).where(d.evaluations.c.candidate_version_id == ident,
                                                                    d.evaluations.c.finished_at == tested)).first()
    if already:
        return
    from marketmirror.database.create import baseline_version
    policy = c.execute(select(func.max(d.acceptance_policies.c.policy_id))).scalar_one_or_none()
    if policy is None:
        return
    ev = c.execute(insert(d.evaluations).values(candidate_version_id=ident, policy_id=policy, started_at=tested, finished_at=tested)).inserted_primary_key[0]
    train, valid, last = _text(meta.get('train_through')), _text(meta.get('validation_through')), _text(meta.get('last_month'))
    if train and valid and last:
        c.execute(insert(d.test_periods), [dict(evaluation_id=ev, period_no=1, role='validation', first_month=next_month(train), last_month=valid, is_downturn=False),
                                           dict(evaluation_id=ev, period_no=2, role='test', first_month=next_month(valid), last_month=last, is_downturn=False)])
    ids = _series(c)
    measures = {code: m for code, m in c.execute(select(d.market_series.c.code, d.market_series.c.measure))}
    horizons = {h for (h,) in c.execute(select(d.horizons.c.horizon_months))}
    errors = []
    if train and valid and last:
        for code, r in methods.items():
            if code not in ids or not isinstance(r, dict):
                continue
            horizon = r.get('horizon_months') if r.get('horizon_months') in horizons else 12
            base = baseline_version(c, _measure_of(code, measures), tested)
            origins = _int(r.get('test_origins'), _int(r.get('test_months')))
            for period, (lstm, baseline) in ((1, ('lstm_validation', 'baseline_validation')), (2, ('lstm_error', 'baseline_error'))):
                for version, field, q in ((ident, lstm, 'lstm_residual_quantile'), (base, baseline, 'baseline_residual_quantile')):
                    if isinstance(r.get(field), (int, float)):
                        errors.append(dict(evaluation_id=ev, series_id=ids[code], horizon_months=horizon, period_no=period, method_version_id=version,
                                           error=float(r[field]), origins=origins, residual_q90=_num(r.get(q), None) if r.get(q) is not None else None))
        # Table 28: the held-out errors at every tested horizon, then the downturn and each earlier test period (NFR-MOD-03).
        for code, r in methods.items():
            if code not in ids or not isinstance(r, dict):
                continue
            base = baseline_version(c, _measure_of(code, measures), tested)
            for row in r.get('horizons') or []:
                h = row.get('horizon_months')
                if h in horizons and h != (r.get('horizon_months') or 12):
                    for version, field in ((ident, 'lstm_error'), (base, 'baseline_error')):
                        if isinstance(row.get(field), (int, float)):
                            errors.append(dict(evaluation_id=ev, series_id=ids[code], horizon_months=h, period_no=2, method_version_id=version,
                                               error=float(row[field]), origins=_int(row.get('origins'), 0), residual_q90=None))
        extra = []
        down = meta.get('downturn_evaluation') or {}
        if down.get('first') and down.get('last'):
            extra.append((down['first'], down['last'], True, {k: (v.get('lstm'), v.get('statistical'), v.get('horizon_months'), v.get('months'))
                                                              for k, v in (down.get('series') or {}).items()}))
        for p in (meta.get('past_periods') or {}).get('periods') or []:
            if p.get('first') and p.get('last'):
                extra.append((p['first'], p['last'], False, {k: (v.get('lstm'), v.get('baseline'), v.get('horizon_months'), v.get('origins'))
                                                             for k, v in (p.get('series') or {}).items()}))
        for n, (first, last_month, downturn, rows) in enumerate(extra, 3):
            c.execute(insert(d.test_periods).values(evaluation_id=ev, period_no=n, role='test', first_month=first, last_month=last_month, is_downturn=downturn))
            for code, (lstm, baseline, h, count) in rows.items():
                if code not in ids:
                    continue
                h = h if h in horizons else 12
                base = baseline_version(c, _measure_of(code, measures), tested)
                for version, value in ((ident, lstm), (base, baseline)):
                    if isinstance(value, (int, float)):
                        errors.append(dict(evaluation_id=ev, series_id=ids[code], horizon_months=h, period_no=n, method_version_id=version,
                                           error=float(value), origins=_int(count, 0), residual_q90=None))
    if errors:
        c.execute(insert(d.evaluation_errors), errors)
    qualified = sum(1 for r in methods.values() if isinstance(r, dict) and r.get('method') == 'lstm')
    checks = [dict(evaluation_id=ev, check_code='error_limit', passed=qualified > 0, checked_at=tested,
                   detail=f'{qualified} of {len(methods)} forecasts qualified for the LSTM.')]
    for code, field in (('reproduced', 'artifact_reproduced'), ('compatible', 'compatibility_passed')):
        if isinstance(meta.get(field), bool):
            checks.append(dict(evaluation_id=ev, check_code=code, passed=meta[field], checked_at=tested, detail=None))
    c.execute(insert(d.acceptance_checks), checks)


TEXT_KEYS = ('train_through', 'validation_through', 'artifact_sha256', 'training_data_sha256', 'training_data_path')
INT_KEYS = ('lookback', 'hidden', 'layers', 'seed', 'total_epochs', 'best_epoch')
FLOAT_KEYS = ('learning_rate',)
MARK = '_stored_in_database'


def _fits(key, value):
    if key in TEXT_KEYS:
        return isinstance(value, str) and 0 < len(value) <= (64 if 'sha' in key else 255)
    if key in INT_KEYS:
        limit = 2**63 if key == 'seed' else 2**31
        return isinstance(value, int) and not isinstance(value, bool) and -limit < value < limit
    return isinstance(value, float) and value == value and abs(value) != float('inf')  # FLOAT_KEYS, the only keys left


def _split(meta, c=None):
    """Which details go to their columns (only values of the column's own type, so they read back exactly) and the rest, for the file.
    A training file already recorded under another path keeps this model's path in the file."""
    stored = [k for k in TEXT_KEYS + INT_KEYS + FLOAT_KEYS if k in meta and _fits(k, meta[k])]
    if c is not None and 'training_data_path' in stored:
        sha = meta.get('training_data_sha256') if 'training_data_sha256' in stored else None
        known = c.execute(select(d.training_datasets.c.stored_path).where(d.training_datasets.c.sha256 == sha)).scalar_one_or_none() if sha else None
        if not sha or (known is not None and known != meta['training_data_path']):
            stored.remove('training_data_path')
    extra = {k: v for k, v in meta.items() if k not in stored}
    return stored, extra


def write(c, ident, meta, artifact=None):
    meta = dict(meta or {})
    if artifact is None:
        artifact = c.execute(select(d.lstm_versions.c.artifact_path).where(d.lstm_versions.c.version_id == ident)).scalar_one()
    stored, extra = _split(meta, c)
    created, label, lstm = _version_rows(c, ident, artifact, {k: meta[k] for k in stored} | {k: meta.get(k) for k in ('display_name', 'trained_at', 'started_at', 'last_month')})
    c.execute(update(d.model_versions).where(d.model_versions.c.version_id == ident).values(label=label))
    c.execute(update(d.lstm_versions).where(d.lstm_versions.c.version_id == ident).values(**lstm))
    if _write_features(c, ident, meta):
        stored += ['features', 'mean', 'sd']
        for k in ('features', 'mean', 'sd'):
            extra.pop(k, None)
    _write_evaluation(c, ident, meta)
    extra[MARK] = stored
    _write_details(ident, extra)


def add(c, ident, state, artifact, meta):
    """Insert a new model with its details (inside the caller's transaction)."""
    meta = dict(meta or {})
    stored, _ = _split(meta, c)
    created, label, lstm = _version_rows(c, ident, artifact, {k: meta[k] for k in stored} | {k: meta.get(k) for k in ('display_name', 'trained_at', 'started_at', 'last_month')})
    c.execute(insert(d.model_versions).values(version_id=ident, label=label, kind='lstm', created_at=created))
    c.execute(insert(d.lstm_versions).values(version_id=ident, **lstm))
    write(c, ident, meta, artifact)
    if state in STATE.values() and state != 'candidate':
        from marketmirror.database.update import set_model_state
        set_model_state(c, ident, state)


def states(c, ids=None):
    """{version: state} from each model's newest decision."""
    q = select(d.version_decisions.c.version_id, d.version_decisions.c.decision).order_by(d.version_decisions.c.decision_id)
    if ids is not None:
        q = q.where(d.version_decisions.c.version_id.in_(ids))
    out = {}
    for version, decision in c.execute(q):
        out[version] = STATE[decision]
    return out


def set_meta(c, ident, meta, state=None):
    """Replace a model's details; with state, only while the model is still in that state. Returns rows changed."""
    found = c.execute(select(d.lstm_versions.c.version_id).where(d.lstm_versions.c.version_id == ident).with_for_update()).first()
    if found is None or (state is not None and states(c, [ident]).get(ident, 'candidate') != state):
        return 0
    write(c, ident, meta)
    return 1


def load(c, lock=False, ident=None, deleted=False):
    """Every model (or one) as {'id', 'state', 'artifact', 'metadata_json'}, in id order. Deleted models (files removed, forecasts and
    accuracy history kept) are left out unless deleted=True."""
    q = (select(d.lstm_versions, d.model_versions.c.label, d.model_versions.c.created_at, d.training_datasets.c.sha256.label('training_data_sha256'),
                d.training_datasets.c.stored_path.label('training_data_path'), d.training_datasets.c.through_month)
         .join(d.model_versions, d.model_versions.c.version_id == d.lstm_versions.c.version_id)
         .join(d.training_datasets, d.training_datasets.c.dataset_id == d.lstm_versions.c.dataset_id).order_by(d.lstm_versions.c.version_id))
    if ident is not None:
        q = q.where(d.lstm_versions.c.version_id == ident)
    if lock:
        q = q.with_for_update()
    rows = [dict(r) for r in c.execute(q).mappings()]
    if not rows:
        return []
    ids = [r['version_id'] for r in rows]
    state = states(c, ids)
    if not deleted:
        rows = [r for r in rows if state.get(r['version_id']) != 'deleted']
        if not rows:
            return []
        ids = [r['version_id'] for r in rows]
    codes = {sid: code for code, sid in _series(c).items()}
    features = {}
    for f in c.execute(select(d.model_features).where(d.model_features.c.version_id.in_(ids)).order_by(d.model_features.c.position)).mappings():
        features.setdefault(f['version_id'], []).append(f)
    out = []
    for r in rows:
        meta = _read_details(r['version_id'])
        stored = meta.pop(MARK, [])
        values = {'train_through': r['train_through'], 'validation_through': r['validation_through'], 'lookback': r['lookback'], 'hidden': r['hidden'],
                  'layers': r['layers'], 'learning_rate': r['learning_rate'], 'seed': r['seed'], 'total_epochs': r['epochs_run'],
                  'best_epoch': r['best_epoch'], 'artifact_sha256': r['artifact_sha256'], 'training_data_sha256': r['training_data_sha256'],
                  'training_data_path': r['training_data_path']}
        for key in stored:
            if key in values:
                meta[key] = values[key]
        if 'features' in stored and r['version_id'] in features:
            meta['features'] = [codes[f['series_id']] for f in features[r['version_id']]]
            meta['mean'] = [f['mean'] for f in features[r['version_id']]]
            meta['sd'] = [f['sd'] for f in features[r['version_id']]]
        out.append({'id': r['version_id'], 'state': state.get(r['version_id'], 'candidate'), 'artifact': r['artifact_path'], 'metadata_json': meta})
    return out


def remove(c, ident):
    """Delete one model and everything recorded for it (not its files)."""
    runs = [r for (r,) in c.execute(select(d.forecast_runs.c.run_id).where(d.forecast_runs.c.made_with == ident))]
    if runs:
        c.execute(delete(d.forecast_checks).where(d.forecast_checks.c.run_id.in_(runs)))
        c.execute(delete(d.forecasts).where(d.forecasts.c.run_id.in_(runs)))
        c.execute(delete(d.forecast_runs).where(d.forecast_runs.c.run_id.in_(runs)))
    evals = [e for (e,) in c.execute(select(d.evaluations.c.evaluation_id).where(d.evaluations.c.candidate_version_id == ident))]
    c.execute(delete(d.version_decisions).where(d.version_decisions.c.version_id == ident))
    if evals:
        c.execute(delete(d.version_decisions).where(d.version_decisions.c.evaluation_id.in_(evals)))
        for table in (d.acceptance_checks, d.evaluation_errors, d.test_periods):
            c.execute(delete(table).where(table.c.evaluation_id.in_(evals)))
        c.execute(delete(d.evaluations).where(d.evaluations.c.evaluation_id.in_(evals)))
    c.execute(delete(d.model_features).where(d.model_features.c.version_id == ident))
    dataset = c.execute(select(d.lstm_versions.c.dataset_id).where(d.lstm_versions.c.version_id == ident)).scalar_one_or_none()
    c.execute(delete(d.lstm_versions).where(d.lstm_versions.c.version_id == ident))
    c.execute(delete(d.model_versions).where(d.model_versions.c.version_id == ident))
    if dataset is not None and c.execute(select(d.lstm_versions.c.version_id).where(d.lstm_versions.c.dataset_id == dataset)).first() is None:
        c.execute(delete(d.training_datasets).where(d.training_datasets.c.dataset_id == dataset))
    path = _details_path(ident)
    path.unlink(missing_ok=True)
    try:
        path.parent.rmdir()
    except OSError:
        pass


def mark_deleted(c, ident):
    """Table 10 Version retention: removing a model deletes its files only. Its record, forecasts and accuracy history stay, marked deleted."""
    c.execute(insert(d.version_decisions).values(version_id=ident, decision='deleted', decided_at=datetime.now(timezone.utc).replace(tzinfo=None),
                                                 note='Files removed; forecasts and accuracy history kept'))
    path = _details_path(ident)
    path.unlink(missing_ok=True)
    try:
        path.parent.rmdir()
    except OSError:
        pass


def undelete(c, ident, artifact, meta):
    """Bring back a deleted model's files from an export: it returns to the state it had before it was deleted, with new details."""
    c.execute(delete(d.version_decisions).where(d.version_decisions.c.version_id == ident, d.version_decisions.c.decision == 'deleted'))
    write(c, ident, meta, artifact)


def remove_all(c):
    for (ident,) in c.execute(select(d.lstm_versions.c.version_id)).all():
        remove(c, ident)

# /marketmirror/operations/record_view.py
"""What the database, or a backup of it, holds, in plain words: every model on record with its settings and test errors, and a note on each table.

The same reading works on the live database and on a backup file, so a backup can be checked before it is restored. A model's weights and full
details are files on the server (runtime/models), not database rows: a backup shows a model's record, settings and scores, and whether its files
are still on the server now.
"""
import json
from collections import Counter
from pathlib import Path

# One plain sentence for each table, so the tables page and every backup say what each holds.
TABLE_NOTES = {
    'measures': 'The kinds of numbers tracked (home value, rent, stock return and the indicators).',
    'horizons': 'How far ahead forecasts are judged, in months.',
    'regions': 'The places the numbers are for.',
    'check_types': 'The names of the checks a model test can pass or fail.',
    'data_sources': 'Where each data series is downloaded from.',
    'market_series': 'Each data series: what it measures, where, and from which source.',
    'data_updates': 'Each data download: when, from where and whether it loaded.',
    'observations': 'The verified monthly numbers for every series.',
    'observation_revisions': 'Earlier values of numbers a source later changed.',
    'held_backfills': 'Changes to old months waiting for an administrator to review.',
    'estimation_methods': 'The ways a missing month can be filled in.',
    'estimation_rules': 'Which fill-in method each series uses.',
    'start_prices': 'Starting home prices for the calculator.',
    'minimum_cash': 'The least cash the calculator keeps on hand.',
    'acceptance_policies': 'The test rules a model is judged by.',
    'policy_horizons': 'The forecast lengths each test rule checks.',
    'policy_limits': 'The allowed error for each forecast in each test rule.',
    'training_datasets': 'Fingerprints of the data each model was trained on.',
    'model_versions': 'One row per model, LSTM or baseline: its name and when it was made.',
    'lstm_versions': 'Each LSTM model\'s size settings, seed and epochs, and where its files were.',
    'baseline_versions': 'The simple baseline forecasts the models are compared with.',
    'model_features': 'Which data series each model uses as inputs, with their scaling.',
    'evaluations': 'Each model test: which model and when.',
    'test_periods': 'The months each test checked.',
    'evaluation_errors': 'Each test\'s errors: the LSTM and the baseline, for each forecast.',
    'acceptance_checks': 'Each test\'s checks and whether they passed.',
    'version_decisions': 'Each model\'s history: approved, rejected, retired, restored or deleted.',
    'forecast_runs': 'Each set of forecasts made, by which model and for which month.',
    'forecasts': 'The forecast values and their ranges.',
    'forecast_checks': 'Forecasts compared with what really happened later.',
    'admins': 'Administrator accounts (sign-in secrets are never shown).',
    'authenticators': 'Authenticator app links for two-step sign-in (never shown).',
    'recovery_codes': 'One-time recovery codes (never shown).',
    'admin_sessions': 'Who is signed in now (never shown).',
    'system_settings': 'Site-wide settings.',
    'job_settings': 'Settings for training and testing jobs.',
    'forecast_settings': 'How forecasts are shown on the public site.',
    'site_settings': 'The public site\'s text and options.',
    'calculation_values': 'The numbers the calculator uses.',
    'national_values': 'National numbers the calculator uses.',
    'calculation_sources': 'Where the calculator\'s numbers come from.',
    'site_images': 'Pictures used on the public site.',
    'chart_colors': 'The chart colors.',
    'layout_items': 'How page sections are arranged.',
    'site_fonts': 'The fonts used.',
    'training_settings': 'The saved Train form settings.',
    'training_inputs': 'The data series chosen as inputs on the Train form.',
    'loan_terms': 'The loan lengths the calculator offers.',
    'dashboard_dismissals': 'Dashboard notes an administrator hid.',
    'events': 'The activity log: downloads, model changes, settings and sign-ins.',
    'report_categories': 'The kinds of problem a visitor can report.',
    'report_statuses': 'The stages a problem report moves through.',
    'problem_reports': 'Problems visitors reported.',
    'alerts': 'Alerts for the administrator.',
    'custom_series': 'Data series an administrator added.',
    'notification_rules': 'Which alerts are emailed.',
    'maintenance_notices': 'Notices shown during maintenance.',
    'test_runs': 'Each run of the system tests.',
    'test_results': 'Each system test\'s result.',
    'backups': 'Each database backup and its check.',
    'restores': 'Each time a backup was restored, by whom, and its check.',
    'survey_responses': 'Anonymous answers to the visitor survey.',
}
STATE = {'approved': 'approved', 'restored': 'approved', 'retired': 'retired', 'rejected': 'rejected', 'deleted': 'deleted'}
STATE_WORDS = {'approved': 'In use', 'candidate': 'New', 'retired': 'Used before', 'rejected': 'Rejected', 'deleted': 'Deleted: record only'}
FORECASTS = ('home', 'home_lower', 'home_upper', 'rent', 'stock')


def note(table):
    return TABLE_NOTES.get(table, 'Part of the application.')


def from_backup(path):
    """{table: [row dicts]} from a backup file (sign-in tables come back empty: their rows are never read out)."""
    from marketmirror.operations import backup_view
    out = {}
    for t in backup_view.read(path, keep=10 ** 9):
        cols = t['columns']
        out[t['name']] = [dict(zip(cols, r)) for r in t['rows'] if len(r) == len(cols)]
        out.setdefault('_counts', {})[t['name']] = t['count']
    return out


def from_database(repo, tables=('model_versions', 'lstm_versions', 'version_decisions', 'model_features', 'market_series', 'evaluations', 'evaluation_errors',
                                'acceptance_checks', 'observations', 'forecasts')):
    """{table: [row dicts]} for the tables models_on_record and summary read, from the live database."""
    from sqlalchemy import select
    from marketmirror.database import design as d
    out = {}
    with repo.engine.connect() as c:
        for name in tables:
            table = d.metadata.tables[name]
            if name in ('observations', 'forecasts'):
                from sqlalchemy import func
                out[name] = []
                out.setdefault('_counts', {})[name] = c.execute(select(func.count()).select_from(table)).scalar()
                if name == 'observations':
                    out['_latest_month'] = c.execute(select(func.max(table.c.month))).scalar()
                continue
            out[name] = [dict(r) for r in c.execute(select(table)).mappings()]
            out.setdefault('_counts', {})[name] = len(out[name])
    return out


def _number(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def models_on_record(rows, files_root=None):
    """Every LSTM model on record, newest first: state, when made, size settings, inputs, its latest test's errors and whether its files are on the server."""
    decisions = sorted(rows.get('version_decisions', []), key=lambda r: int(r.get('decision_id') or 0))
    state = {}
    for r in decisions:
        state[r['version_id']] = STATE.get(r['decision'], 'candidate')
    made = {r['version_id']: r for r in rows.get('model_versions', [])}
    codes = {str(r['series_id']): r['code'] for r in rows.get('market_series', [])}
    inputs = {}
    for f in sorted(rows.get('model_features', []), key=lambda r: int(r.get('position') or 0)):
        inputs.setdefault(f['version_id'], []).append(codes.get(str(f['series_id']), str(f['series_id'])))
    latest = {}
    for e in rows.get('evaluations', []):
        if e.get('finished_at') and str(e['finished_at']) >= str((latest.get(e['candidate_version_id']) or {}).get('finished_at') or ''):
            latest[e['candidate_version_id']] = e
    by_eval = {}
    for r in rows.get('evaluation_errors', []):
        if str(r.get('period_no')) == '2':
            by_eval.setdefault(str(r['evaluation_id']), []).append(r)
    checks = {}
    for r in rows.get('acceptance_checks', []):
        if r.get('check_code') == 'error_limit':
            checks[str(r['evaluation_id'])] = r.get('detail') or ''
    root = Path(files_root) if files_root else None
    out = []
    for v in rows.get('lstm_versions', []):
        ident = v['version_id']
        ev = latest.get(ident)
        errors = {}
        if ev:
            for r in by_eval.get(str(ev['evaluation_id']), []):
                code = codes.get(str(r['series_id']), str(r['series_id']))
                slot = errors.setdefault(code, {})
                slot['lstm' if r['method_version_id'] == ident else 'baseline'] = _number(r['error'])
        artifact = v.get('artifact_path') or ''
        on_server = bool(root and artifact and (root / artifact).exists())
        out.append({'id': ident, 'name': (made.get(ident) or {}).get('label') or 'Model ' + ident[:8], 'made': str((made.get(ident) or {}).get('created_at') or ''),
                    'state': state.get(ident, 'candidate'), 'hidden': v.get('hidden'), 'layers': v.get('layers'), 'lookback': v.get('lookback'),
                    'learning_rate': v.get('learning_rate'), 'seed': v.get('seed'), 'epochs': v.get('epochs_run'), 'inputs': inputs.get(ident, [])[5:],
                    'tested': str(ev['finished_at']) if ev else '', 'result': checks.get(str(ev['evaluation_id']), '') if ev else '', 'errors': errors,
                    'files_on_server': on_server})
    out.sort(key=lambda m: m['made'], reverse=True)
    return out


def summary(rows, models=None):
    """What the database or backup holds, in a few plain counts."""
    models = models if models is not None else models_on_record(rows)
    states = Counter(m['state'] for m in models)
    counts = rows.get('_counts', {})
    latest = rows.get('_latest_month') or max((str(r.get('month')) for r in rows.get('observations', [])), default=None)
    kept = len(models) - states.get('deleted', 0)
    return {'models': kept, 'in_use': states.get('approved', 0), 'new': states.get('candidate', 0), 'used_before': states.get('retired', 0),
            'rejected': states.get('rejected', 0), 'deleted': states.get('deleted', 0), 'tested': sum(1 for m in models if m['tested'] and m['state'] != 'deleted'),
            'untested': sum(1 for m in models if not m['tested'] and m['state'] != 'deleted'),
            'data_through': latest, 'observations': counts.get('observations', 0), 'forecasts': counts.get('forecasts', 0)}


def words(s):
    """The summary as one short line."""
    untested = s.get('untested', s['models'] - s['tested'])
    parts = [f'{s["models"]} model{"s" if s["models"] != 1 else ""} ({s["in_use"]} in use, {s["tested"]} tested, {untested} not tested)']
    if s['deleted']:
        parts.append(f'{s["deleted"]} deleted kept on record')
    if s['data_through']:
        parts.append(f'verified data to {s["data_through"]}')
    parts.append(f'{s["forecasts"]:,} forecasts')
    return '; '.join(parts)


def backup_summary(path):
    """A backup's summary, worked out once and kept beside the file (backups never change)."""
    side = Path(str(path) + '.holds.json')
    try:
        if side.exists() and side.stat().st_mtime >= Path(path).stat().st_mtime:
            saved = json.loads(side.read_text(encoding='utf-8'))
            if 'untested' in saved:
                return saved
    except (OSError, ValueError):
        pass
    s = summary(from_backup(path))
    try:
        side.write_text(json.dumps(s), encoding='utf-8')
    except OSError:
        pass
    return s

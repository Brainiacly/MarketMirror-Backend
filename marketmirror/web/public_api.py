# /marketmirror/web/public_api.py
"""FR-RES-08 status page: maintenance notices, data dates by source, model version, training date and accuracy."""
from marketmirror.data.public_data import SERIES
from marketmirror.data.prepared_market import published
from marketmirror.database import read
from marketmirror.operations.notices import upcoming



def public_rules(saved):
    """The test rules as the public model card shows them: the saved settings plus each forecast's 12-month limit (never looser than the report)."""
    from dataclasses import fields
    from marketmirror.forecasting.test_settings import QUALIFYING_HORIZON, TestSettings
    names = {f.name for f in fields(TestSettings)}
    settings = TestSettings(**{k: v for k, v in (saved or {}).items() if k in names})
    return dict(saved or {}, limit_home=settings.effective_limit('home'), limit_rent=settings.effective_limit('rent'), limit_stock=settings.effective_limit('stock'),
                horizon_home=QUALIFYING_HORIZON, horizon_rent=QUALIFYING_HORIZON, horizon_stock=QUALIFYING_HORIZON)


def method_label(record):
    """Plain names for how a series is forecast: the LSTM, the baseline, or no forecast."""
    method = record.get('method')
    return {'lstm': 'LSTM qualified', 'statistical': 'Baseline used', 'none': 'Not forecast'}.get(method, 'Not tested')

def overview(repo):
    prepared = published(repo)
    verified = prepared.get('verified', {})
    downloads = {s['key']: s['retrieved_at'] for s in repo.rows(read.source_rows())}
    approved = next((m for m in repo.models() if m['state'] == 'approved'), None)
    model = None
    if approved:
        meta = approved.get('metadata_json') or {}
        model = {'id': approved['id'], 'trained_at': meta.get('trained_at'),
                 'accuracy': [{'series': k, 'method': v.get('method'), 'error': v.get('lstm_error') if v.get('method') == 'lstm' else v.get('baseline_error'),
                               'limit': v.get('error_limit'), 'base_limit': v.get('report_limit'), 'setting_limit': v.get('setting_limit'), 'allowance': v.get('error_allowance'),
                               'months_ahead': v.get('horizon_months'),
                               'label': method_label(v)} for k, v in (meta.get('methods') or {}).items() if isinstance(v, dict)]}
        model['details'] = model_details(approved)
    sources = [{'key': key, 'name': name, 'provider': provider, 'url': url,
                'latest': max(verified.get(key, {}) or [None], key=lambda m: m or ''),
                'downloaded': str(downloads[key]) if key in downloads else None} for key, name, _, provider, url in SERIES]
    return {'maintenance': upcoming(repo), 'updated': prepared.get('created_at'), 'model': model, 'sources': sources, 'charts': charts(prepared)}


MODEL_NAMES = {'home': 'Home values (middle)', 'home_lower': 'Home values (lower)', 'home_upper': 'Home values (upper)',
               'rent': 'Rent', 'stock': 'Stock returns', 'rate30': '30-year mortgage rate', 'cpi': 'Consumer Price Index'}


def charts(prepared):
    """The four Status charts: real and estimated history with the approved forecast."""
    return [chart_series(prepared, 'home'), chart_series(prepared, 'rent'), chart_series(prepared, 'rate30', 240), chart_series(prepared, 'stock', 120)]


def chart_series(prepared, key, months=180):
    # Real months and filled (estimated) months together, so the chart has no silent gaps; estimated months carry a third value 'estimated' and are drawn as hollow points.
    verified, estimates, forecasts = prepared.get('verified', {}), prepared.get('estimates', {}), prepared.get('forecasts', {})
    real = verified.get(key, {})
    filled = {m: e.get('value') for m, e in estimates.get(key, {}).items() if isinstance(e, dict) and m not in real}
    last = max(real) if real else None
    history = sorted([(m, v, None) for m, v in real.items()] + [(m, v, 'estimated') for m, v in filled.items()
                                                                 if v is not None and (last is None or m <= last)])[-months:]
    future = sorted((m, e) for m, e in forecasts.get(key, {}).items() if not history or m > history[-1][0])[:120]
    return {'key': key, 'history': [[m, v, kind] if kind else [m, v] for m, v, kind in history],
            # Each forecast month: value, likely range, the standard baseline, and whether the month was tested (Table 10, Forecast limit).
            'forecast': [[m, e['value'], e.get('low'), e.get('high'), e.get('baseline'), bool(e.get('tested'))] for m, e in future],
            'method': future[0][1].get('method') if future else None}


def model_details(row):
    """How the model in use was built, trained and tested, for the public Status page."""
    meta = row.get('metadata_json') or {}
    ts = meta.get('training_summary') or {}
    st = ts.get('settings') or {}
    ranges = [r for r in ts.get('ranges') or [] if isinstance(r, dict)]
    alphas = [r.get('alpha') for r in ranges if r.get('alpha')]
    features = list(meta.get('features') or [])
    methods = {k: v for k, v in (meta.get('methods') or {}).items() if isinstance(v, dict)}
    down = meta.get('downturn_evaluation') or {}
    months = (meta.get('evaluation_policy') or {}).get('test_months') or []
    from marketmirror.forecasting.test_settings import DEFAULTS
    from dataclasses import asdict
    return {
        'version': row['id'][:8], 'trained_at': meta.get('trained_at'), 'tested_at': meta.get('tested_at'),
        'architecture': {
            'kind': 'LSTM (long short-term memory) neural network', 'inputs': [MODEL_NAMES.get(f, f) for f in features], 'input_count': len(features),
            'lookback_months': meta.get('lookback', st.get('lookback')), 'layers': meta.get('layers', st.get('layers')), 'hidden': meta.get('hidden', st.get('hidden')),
            'outputs': [MODEL_NAMES.get(f, f) for f in features], 'output_activation': st.get('output_head', meta.get('output_head')),
            'optimizer': st.get('optimizer', 'adam'), 'weights': ts.get('weights'), 'biases': ts.get('biases'), 'precision': meta.get('precision'),
            'initialization': ts.get('initialization')},
        'data': {'first_month': meta.get('first_month'), 'last_month': meta.get('last_month'), 'train_through': meta.get('train_through'),
                 'validation_through': meta.get('validation_through'),
                 'real_months': {MODEL_NAMES.get(k, k): (v or {}).get('verified_months') for k, v in (meta.get('data_coverage') or {}).items()},
                 'estimates_used_for_training': False},
        'training': {'epochs': ts.get('epochs_completed', meta.get('total_epochs')), 'minimum_epochs': ts.get('minimum_epochs'), 'maximum_epochs': ts.get('maximum_epochs'),
                     'chosen_epoch': ts.get('best_epoch', meta.get('best_epoch')), 'stop_reason': ts.get('stop_reason'), 'seconds': ts.get('duration_seconds'),
                     'alpha_start': st.get('learning_rate', meta.get('learning_rate')), 'alpha_end': alphas[-1] if alphas else None,
                     'alpha_low': min(alphas) if alphas else None, 'alpha_high': max(alphas) if alphas else None, 'smart_alpha': st.get('automatic'),
                     'weight_decay': st.get('weight_decay'), 'range_size': ts.get('stable_window'), 'best_validation_loss': ts.get('best_validation_loss'),
                     'ranges': [[r.get('first'), r.get('last'), r.get('average'), r.get('alpha')] for r in ranges][-400:]},
        'testing': {'months': len(months), 'first': months[0] if months else None, 'last': months[-1] if months else None,
                    'rules': public_rules(meta.get('test_settings') or asdict(DEFAULTS)),
                    'series': [{'name': MODEL_NAMES.get(k, k), 'key': k, 'method': v.get('method'), 'label': method_label(v), 'lstm': v.get('lstm_error'), 'baseline': v.get('baseline_error'),
                                'limit': v.get('error_limit'), 'allowance': v.get('error_allowance'), 'months_ahead': v.get('horizon_months'),
                                'tested_months': v.get('supported_months'),
                                'periods_passed': sum(1 for c in v.get('period_checks') or [] if c.get('lstm_passed' if v.get('method') == 'lstm' else 'baseline_passed')),
                                'periods_tested': len(v.get('period_checks') or []) if 'period_checks' in v else None,
                                'range_inside': (v.get('range_check') or {}).get('share'), 'range_checked': (v.get('range_check') or {}).get('checked'),
                                'unit': 'pts' if k == 'stock' else '%'} for k, v in methods.items()],
                    'downturn': {'first': down.get('first'), 'last': down.get('last'),
                                 'series': [{'name': MODEL_NAMES.get(k, k), 'lstm': v.get('lstm'), 'baseline': v.get('statistical'),
                                             'allowance': (methods.get(k) or {}).get('error_limit'), 'unit': 'pts' if k == 'stock' else '%'}
                                            for k, v in (down.get('series') or {}).items() if isinstance(v, dict)]},
                    'forecasts_reproduced': meta.get('artifact_reproduced'), 'current_data_check': meta.get('compatibility_passed'),
                    'passed': meta.get('eligible'), 'summary': meta.get('reason')},
    }


STARTED = None  # set when the API starts


def _months_behind(month):
    from datetime import datetime, timezone
    if not month:
        return None
    y, m = map(int, month.split('-'))
    now = datetime.now(timezone.utc)
    return (now.year - y) * 12 + now.month - m


def _commit():
    """Short code version of the running server (the git commit), shown on Status."""
    from marketmirror.core import config
    try:
        head = (config.ROOT / '.git' / 'HEAD').read_text().strip()
        if head.startswith('ref:'):
            ref = config.ROOT / '.git' / head.split(' ', 1)[1]
            head = ref.read_text().strip() if ref.is_file() else ''
        return head[:7] or None
    except OSError:
        return None


def status(repo):
    """Status page: server and database lights, data freshness by source, the model's accuracy, and the history and forecast of home values and rent, so a visitor can see the system is healthy and what it is based on."""
    import time
    from datetime import datetime, timezone
    from sqlalchemy import text
    started = time.perf_counter()
    try:
        with repo.engine.connect() as c:
            c.execute(text('SELECT 1'))
        database = {'online': True, 'latency_ms': round((time.perf_counter() - started) * 1000, 1)}
    except Exception:
        return {'server': {'online': True, 'version': _commit()}, 'database': {'online': False}, 'checked_at': datetime.now(timezone.utc).isoformat()}
    base = overview(repo)
    prepared = published(repo)
    verified, estimates, forecasts = prepared.get('verified', {}), prepared.get('estimates', {}), prepared.get('forecasts', {})
    for s in base['sources']:
        mine = verified.get(s['key'], {})
        # The latest month comes from the published data when the sources table has none recorded (older databases).
        if not s.get('latest') and mine:
            s['latest'] = max(mine)
        s['months'] = len(mine)
        s['estimated'] = len(estimates.get(s['key'], {}))
        s['behind'] = _months_behind(s['latest'])
        s['first'] = min(verified.get(s['key'], {}) or [None], key=lambda m: m or '9')

    now = datetime.now(timezone.utc)
    uptime = (now - STARTED).total_seconds() if STARTED else None
    return {'checked_at': now.isoformat(), 'server': {'online': True, 'version': _commit(), 'started_at': STARTED.isoformat() if STARTED else None, 'uptime_seconds': uptime},
            'database': database, 'updated': base['updated'], 'maintenance': base['maintenance'], 'model': base['model'], 'sources': base['sources'],
            'charts': base['charts']}


def checks(repo, root=None):
    """Data and checks page: where every series comes from, and every forecast behind the model in use's scores, recomputed from its frozen files."""
    from marketmirror.core import config
    from marketmirror.data import indicators
    from marketmirror.forecasting import evidence
    prepared = published(repo)
    verified = prepared.get('verified', {})
    sources = [{'key': key, 'name': name, 'area': area, 'provider': provider, 'url': url, 'kind': 'Market data',
                'first': min(verified.get(key) or [None], key=lambda m: m or '9'), 'latest': max(verified.get(key) or [None], key=lambda m: m or ''), 'months': len(verified.get(key) or {})}
               for key, name, area, provider, url in SERIES]
    approved = next((m for m in repo.models() if m['state'] == 'approved'), None)
    used = list((approved['metadata_json'].get('features') or [])[5:]) if approved else []
    for key in used:
        item = indicators.BY_KEY.get(key)
        if item is not None and not any(s['key'] == key for s in sources):
            sources.append({'key': key, 'name': item.name, 'area': item.area, 'provider': 'Robert Shiller, Yale University' if item.source == 'shiller' else 'Added by an administrator' if item.source == 'csv' else 'FRED, Federal Reserve Bank of St. Louis',
                            'url': item.page, 'kind': 'Model input', 'first': None, 'latest': None, 'months': None})
    out = {'sources': sources, 'model': None}
    if not approved or not approved['metadata_json'].get('admin_tested'):
        return out
    result = evidence.cached(root or config.ROOT, approved)
    meta = approved['metadata_json']
    for s in sources:
        d = result['data'].get(s['key'])
        if d and s['months'] is None:
            s.update(first=d.get('first'), latest=d.get('last'), months=d.get('months'))
    forecasts = []
    for key, f in result['forecasts'].items():
        forecasts.append({'key': key, 'name': f['name'], 'unit': f['unit'], 'forecasts': f['forecasts'], 'lstm': f['lstm'], 'baseline': f['baseline'],
                          'saved_lstm': f['stored_lstm'], 'saved_baseline': f['stored_baseline'], 'matches': f['lstm_matches'] and f['baseline_matches'] and f['method_matches'],
                          'limit': f['limit'], 'method': f['stored_method'], 'better_by': f.get('better_by'), 'periods_won': (f.get('periods') or {}).get('beaten'),
                          'periods_tested': (f.get('periods') or {}).get('tested'), 'downturn_passed': f.get('downturn_passed'),
                          'downturn_lstm': f.get('downturn_lstm'), 'downturn_baseline': f.get('downturn_baseline'),
                          'rows': [{k: r[k] for k in ('forecast_made_after', 'target_month', 'start_value', 'actual_value', 'lstm_value', 'baseline_value', 'lstm_miss', 'baseline_miss')}
                                   for r in result['rows'].get(key, [])]})
    down = meta.get('downturn_evaluation') or {}
    out['model'] = {'version': approved['id'][:8], 'tested_at': meta.get('tested_at'), 'all_match': result.get('all_match'), 'files_unchanged': not result.get('problems'),
                    'split': result.get('split'), 'downturn': {'first': down.get('first'), 'last': down.get('last')}, 'forecasts': forecasts,
                    'gaps': {k: len(v.get('gaps') or []) for k, v in result.get('data', {}).items()}}
    return out

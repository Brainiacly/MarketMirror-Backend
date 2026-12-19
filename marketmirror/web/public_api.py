# /marketmirror/web/public_api.py
"""FR-RES-08 status page: maintenance notices, data dates by source, model version, training date and accuracy."""
from marketmirror.data.public_data import SERIES
from marketmirror.data.prepared_market import published
from marketmirror.database import read
from marketmirror.operations.notices import upcoming


def overview(repo):
    prepared = published(repo)
    verified = prepared.get('verified', {})
    downloads = {s['key']: s['retrieved_at'] for s in repo.rows(read.source_rows())}
    approved = next((m for m in repo.rows(read.model_rows()) if m['state'] == 'approved'), None)
    model = None
    if approved:
        meta = approved.get('metadata_json') or {}
        model = {'id': approved['id'], 'trained_at': meta.get('trained_at'),
                 'accuracy': [{'series': k, 'method': v.get('method'), 'error': v.get('lstm_error') if v.get('method') == 'lstm' else v.get('baseline_error'),
                               'limit': v.get('error_limit')} for k, v in (meta.get('methods') or {}).items() if isinstance(v, dict)]}
    sources = [{'key': key, 'name': name, 'provider': provider, 'url': url,
                'latest': max(verified.get(key, {}) or [None], key=lambda m: m or ''),
                'downloaded': str(downloads[key]) if key in downloads else None} for key, name, _, provider, url in SERIES]
    return {'maintenance': upcoming(repo), 'updated': prepared.get('created_at'), 'model': model, 'sources': sources}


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
    """Status page: server and database lights, data freshness by source, the model's accuracy, and the history
    and forecast of home values and rent, so a visitor can see the system is healthy and what it is based on."""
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

    def series(key, months=180):
        history = sorted(verified.get(key, {}).items())[-months:]
        future = sorted((m, e) for m, e in forecasts.get(key, {}).items() if not history or m > history[-1][0])[:120]
        return {'key': key, 'history': [[m, v] for m, v in history],
                'forecast': [[m, e['value'], e.get('low'), e.get('high')] for m, e in future],
                'method': future[0][1].get('method') if future else None}
    now = datetime.now(timezone.utc)
    uptime = (now - STARTED).total_seconds() if STARTED else None
    return {'checked_at': now.isoformat(), 'server': {'online': True, 'version': _commit(), 'started_at': STARTED.isoformat() if STARTED else None, 'uptime_seconds': uptime},
            'database': database, 'updated': base['updated'], 'maintenance': base['maintenance'], 'model': base['model'], 'sources': base['sources'],
            'charts': [series('home'), series('rent'), series('rate30', 240), series('stock', 120)]}

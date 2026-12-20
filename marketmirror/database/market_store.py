# /marketmirror/database/market_store.py
"""Published data versions (what the public site and comparisons use), stored in third normal form."""
from sqlalchemy import select, insert, delete
from marketmirror.database.schema import (market_versions, market_coverage, estimate_methods, market_estimates,
                                          market_forecast_series, market_forecasts, observations)


def save(c, payload):
    v = payload['version']
    generated = next((e.get('generated_at') for s in payload['forecasts'].values() for e in s.values()), None)
    c.execute(insert(market_versions).values(id=v, created_at=payload['created_at'], data_sha256=payload['data_sha256'],
                                             forecasts_generated_at=generated, model_id=payload.get('model_id'), report=payload['report']))
    cover = [{'version_id': v, 'series': k, 'last_month': max(months)} for k, months in payload['verified'].items() if months]
    if cover:
        c.execute(insert(market_coverage), cover)
    methods = {(k, e['method']): e.get('source') or k for k, s in payload['estimates'].items() for e in s.values()}
    known = {(r.series, r.method): r.source for r in c.execute(select(estimate_methods))}
    for (k, m), src in methods.items():
        if (k, m) in known and known[(k, m)] != src:
            raise ValueError(f'Estimate method {m!r} for {k} is recorded with source {known[(k, m)]}, not {src}')
    new = [{'series': k, 'method': m, 'source': src} for (k, m), src in methods.items() if (k, m) not in known]
    if new:
        c.execute(insert(estimate_methods), new)
    est = [{'version_id': v, 'series': k, 'month': month, 'value': e['value'], 'method': e['method']} for k, s in payload['estimates'].items() for month, e in s.items()]
    if est:
        c.execute(insert(market_estimates), est)
    series, values = [], []
    for k, s in payload['forecasts'].items():
        if not s:
            continue
        first = next(iter(s.values()))
        series.append({'version_id': v, 'series': k, 'method': first['method'], 'model_id': first.get('model'), 'as_of': first['as_of']})
        values += [{'version_id': v, 'series': k, 'month': month, 'value': e['value'], 'low': e.get('low'), 'high': e.get('high')} for month, e in s.items()]
    if series:
        c.execute(insert(market_forecast_series), series)
        c.execute(insert(market_forecasts), values)


def load(c, version, series_keys, verified):
    """The version as one record, with `verified` (the current observed values) supplied by the caller."""
    row = c.execute(select(market_versions).where(market_versions.c.id == version)).mappings().first()
    if row is None:
        return {}
    sources = {(r.series, r.method): r.source for r in c.execute(select(estimate_methods))}
    est = {k: {} for k in series_keys}
    for r in c.execute(select(market_estimates).where(market_estimates.c.version_id == version).order_by(market_estimates.c.series, market_estimates.c.month)).mappings():
        est.setdefault(r['series'], {})[r['month']] = {'value': r['value'], 'source': sources[(r['series'], r['method'])], 'method': r['method']}
    heads = {r['series']: r for r in c.execute(select(market_forecast_series).where(market_forecast_series.c.version_id == version)).mappings()}
    fc = {k: {} for k in series_keys}
    for r in c.execute(select(market_forecasts).where(market_forecasts.c.version_id == version).order_by(market_forecasts.c.series, market_forecasts.c.month)).mappings():
        h = heads[r['series']]
        entry = {'value': r['value'], 'method': h['method'], 'model': h['model_id'], 'as_of': h['as_of'], 'generated_at': row['forecasts_generated_at']}
        if r['low'] is not None:
            entry['low'] = r['low']
        if r['high'] is not None:
            entry['high'] = r['high']
        fc.setdefault(r['series'], {})[r['month']] = entry
    cover = {r.series: r.last_month for r in c.execute(select(market_coverage).where(market_coverage.c.version_id == version))}
    return {'version': version, 'created_at': row['created_at'], 'data_sha256': row['data_sha256'], 'verified': verified,
            'estimates': est, 'forecasts': fc, 'model_id': row['model_id'], 'report': row['report'], 'coverage': cover}


def remove_others(c, keep):
    """Delete every published version except `keep` (their rows go with them)."""
    old = [r.id for r in c.execute(select(market_versions.c.id).where(market_versions.c.id != keep))]
    for table in (market_forecasts, market_forecast_series, market_estimates, market_coverage):
        if old:
            c.execute(delete(table).where(table.c.version_id.in_(old)))
    if old:
        c.execute(delete(market_versions).where(market_versions.c.id.in_(old)))
    return len(old)

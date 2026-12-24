# /marketmirror/database/create.py
"""Inserts over the report's tables."""
from datetime import datetime, timezone
from sqlalchemy import insert, select, delete
from marketmirror.database.design import survey_responses, events, forecast_runs, forecasts, market_series, model_versions, baseline_versions


def add_survey():
    return insert(survey_responses)


def add_event():
    return insert(events)


def baseline_version(c, measure, created_at=None):
    """The baseline method's version for one measure, created the first time it is needed."""
    from marketmirror.forecasting.five_series import BASELINE_POLICY
    ident = f'baseline-{measure}'
    if c.execute(select(model_versions.c.version_id).where(model_versions.c.version_id == ident)).first() is None:
        c.execute(insert(model_versions).values(version_id=ident, label=f'Baseline for {measure}', kind='baseline',
                                                created_at=created_at or datetime.now(timezone.utc).replace(tzinfo=None)))
        c.execute(insert(baseline_versions).values(version_id=ident, measure=measure, implementation_rev=BASELINE_POLICY[:40]))
    return ident


def add_series_forecasts(connection, rows):
    """Store forecast rows ({'model_id', 'series', 'month', 'method', 'value', 'low', 'high', 'generated_at', 'as_of'}): one forecast run per
    series and method, then its monthly values. A run already stored for the same model, series, method and data date is replaced."""
    if not rows:
        return
    from marketmirror.forecasting.test_settings import group_of
    from marketmirror.database.settings_store import _when
    codes = {code: (sid, measure) for code, sid, measure in connection.execute(select(market_series.c.code, market_series.c.series_id, market_series.c.measure))}
    runs = {}
    for r in rows:
        sid, measure = codes[r['series']]
        version = r['model_id'] if r['method'] == 'lstm' else baseline_version(connection, group_of(r['series']) if group_of(r['series']) in ('home', 'rent', 'stock') else measure)
        key = (sid, version, r['model_id'], r['as_of'])
        if key not in runs:
            old = [i for (i,) in connection.execute(select(forecast_runs.c.run_id).where(
                forecast_runs.c.series_id == sid, forecast_runs.c.version_id == version, forecast_runs.c.made_with == r['model_id'], forecast_runs.c.data_date == r['as_of']))]
            if old:
                from marketmirror.database.design import forecast_checks
                connection.execute(delete(forecast_checks).where(forecast_checks.c.run_id.in_(old)))
                connection.execute(delete(forecasts).where(forecasts.c.run_id.in_(old)))
                connection.execute(delete(forecast_runs).where(forecast_runs.c.run_id.in_(old)))
            runs[key] = connection.execute(insert(forecast_runs).values(series_id=sid, version_id=version, made_with=r['model_id'], data_date=r['as_of'],
                                                                        generated_at=_when(r['generated_at']))).inserted_primary_key[0]
    connection.execute(insert(forecasts), [dict(run_id=runs[(codes[r['series']][0], r['model_id'] if r['method'] == 'lstm' else
                                                              f"baseline-{group_of(r['series']) if group_of(r['series']) in ('home', 'rent', 'stock') else codes[r['series']][1]}",
                                                              r['model_id'], r['as_of'])],
                                                target_month=r['month'], value=r['value'], low=min(r['low'], r['value']), high=max(r['high'], r['value']))
                                           for r in rows])

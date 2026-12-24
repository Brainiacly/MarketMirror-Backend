# /marketmirror/database/read.py
"""Read queries over the report's tables, giving rows in the shape the program uses: a source row is the newest loaded download of one
series ({'key', 'url', 'retrieved_at', 'sha256'}), and an observation row is {'source', 'region', 'month', 'value'}."""
from sqlalchemy import select, bindparam, func, literal, case, and_
from marketmirror.database.design import (market_series, data_sources, data_updates, observations, events, survey_responses,
                                          forecast_runs, forecasts, forecast_checks, model_versions, metadata)

LOCAL = ('home', 'home_lower', 'home_upper', 'rent', 'fhfa')
CITY = 'San Diego, CA'


def region_of(code):
    return CITY if code in LOCAL else 'US'


def _region():
    return case((market_series.c.code.in_(LOCAL), literal(CITY)), else_=literal('US'))


def source_rows():
    """Each series' newest loaded download."""
    newest = (select(data_updates.c.source_id, func.max(data_updates.c.update_id).label('update_id'))
              .where(data_updates.c.result == 'loaded').group_by(data_updates.c.source_id).subquery())
    return (select(data_sources.c.source_id.label('key'), data_sources.c.url, data_updates.c.retrieved_at, data_updates.c.file_sha256.label('sha256'))
            .join(newest, newest.c.source_id == data_sources.c.source_id).join(data_updates, data_updates.c.update_id == newest.c.update_id)
            .order_by(data_sources.c.source_id))


def all_observations():
    return (select(market_series.c.code.label('source'), _region().label('region'), observations.c.month, observations.c.value)
            .join(market_series, market_series.c.series_id == observations.c.series_id).order_by(observations.c.month))


def series():
    """One series' months and values (parameters key and region; region is kept for callers and must match the series)."""
    return (select(observations.c.month, observations.c.value).join(market_series, market_series.c.series_id == observations.c.series_id)
            .where(market_series.c.code == bindparam('key'), _region() == bindparam('region')).order_by(observations.c.month))


def recent_events():
    return (select(events.c.event_id.label('id'), events.c.occurred_at.label('created_at'), events.c.category.label('status'),
                   events.c.description.label('message')).order_by(events.c.event_id.desc()).limit(30))


def survey_count():
    return select(func.count()).select_from(survey_responses)


def integrity_checks():
    """Fixed trusted table identifiers; no user-supplied SQL."""
    from sqlalchemy import text
    return text('CHECK TABLE ' + ', '.join('`' + t.name + '`' for t in metadata.sorted_tables))


def foreign_key_checks():
    from sqlalchemy import text
    return text('SELECT @@foreign_key_checks AS enabled')


def method_of():
    """'lstm' for a model's own forecast, 'statistical' for a baseline version's (the names the forecasting code and pages use)."""
    return case((model_versions.c.kind == 'lstm', literal('lstm')), else_=literal('statistical'))


def series_forecast_rows(*where):
    """Forecast rows as {'model_id', 'series', 'region', 'month', 'method', 'value', 'low', 'high', 'generated_at', 'as_of'}. A baseline
    forecast made alongside a model is stored under the baseline's version and found through the run's model column (made_with)."""
    return (select(forecast_runs.c.made_with.label('model_id'), market_series.c.code.label('series'), _region().label('region'),
                   forecasts.c.target_month.label('month'), method_of().label('method'), forecasts.c.value, forecasts.c.low, forecasts.c.high,
                   forecast_runs.c.generated_at, forecast_runs.c.data_date.label('as_of'))
            .join(forecasts, forecasts.c.run_id == forecast_runs.c.run_id).join(market_series, market_series.c.series_id == forecast_runs.c.series_id)
            .join(model_versions, model_versions.c.version_id == forecast_runs.c.version_id).where(*where))


def evaluation_rows(*where):
    """Each published actual compared with an approved forecast: the error is worked out here, not stored. Percent error for prices and rent,
    percentage points for stock returns."""
    error = case((market_series.c.code == 'stock', func.abs(forecasts.c.value - forecast_checks.c.actual) * 100),
                 else_=func.abs(forecasts.c.value / forecast_checks.c.actual - 1) * 100)
    return (select(forecast_runs.c.made_with.label('model_id'), market_series.c.code.label('series'), forecasts.c.target_month.label('month'),
                   method_of().label('method'), forecast_checks.c.actual, forecast_checks.c.observed_at, forecasts.c.value.label('forecast'),
                   error.label('error'))
            .join(forecasts, and_(forecasts.c.run_id == forecast_checks.c.run_id, forecasts.c.target_month == forecast_checks.c.target_month))
            .join(forecast_runs, forecast_runs.c.run_id == forecasts.c.run_id).join(market_series, market_series.c.series_id == forecast_runs.c.series_id)
            .join(model_versions, model_versions.c.version_id == forecast_runs.c.version_id).where(*where))


# Read-only views in the old row shapes, for pages that build their own queries.
observation_view = all_observations().order_by(None).subquery('observation_view')
source_view = source_rows().order_by(None).subquery('source_view')

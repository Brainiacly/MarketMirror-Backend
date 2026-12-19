# /marketmirror/database/create.py
from sqlalchemy import insert
from marketmirror.database.schema import sources, observations, surveys, events, models, forecasts

def add_source(): return insert(sources)
def add_observations(): return insert(observations)
def add_survey(): return insert(surveys)
def add_event(): return insert(events)
def add_model(): return insert(models)
def add_forecasts(): return insert(forecasts)




def add_series_forecasts(connection, rows):
    """Store forecast rows: each run's generated_at and as_of once in forecast_runs, the monthly values in series_forecasts."""
    from sqlalchemy import select as _select
    from marketmirror.database.schema import series_forecasts as sf, forecast_runs as fr
    if not rows:
        return
    runs = {}
    for r in rows:
        runs.setdefault((r['model_id'], r['series']), dict(model_id=r['model_id'], series=r['series'], generated_at=r['generated_at'], as_of=r['as_of']))
    have = {(m, s) for m, s in connection.execute(_select(fr.c.model_id, fr.c.series).where(fr.c.model_id.in_({k[0] for k in runs})))}
    new = [v for k, v in runs.items() if k not in have]
    if new:
        connection.execute(insert(fr), new)
    keep = {c.name for c in sf.columns}
    connection.execute(insert(sf), [{k: v for k, v in r.items() if k in keep} for r in rows])

# /marketmirror/database/delete.py
"""Deletes over the report's tables."""
from sqlalchemy import delete, bindparam, select
from marketmirror.database.design import events, forecast_runs


def purge_events():
    return delete(events).where(events.c.occurred_at < bindparam('cutoff'))


def delete_model_forecasts():
    """Every forecast run made for one model (their monthly values and checks go with them)."""
    return delete(forecast_runs).where(forecast_runs.c.made_with == bindparam('version'))

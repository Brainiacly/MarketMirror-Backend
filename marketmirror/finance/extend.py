# /marketmirror/finance/extend.py
"""Helpers for the months a comparison reads: known values per series and mortgage rates for terms between the published 15- and 30-year rates."""
import math
import pandas as pd

LEVELS = ('home', 'rent', 'cpi')
TERMS = (10, 15, 20, 25, 30)


def _ordinal(month):
    return pd.Period(month, 'M').ordinal


def _month(ordinal):
    return str(pd.Period(ordinal=ordinal, freq='M'))


def _known(data, gaps, forecasts, key):
    values = {m: e['value'] for m, e in gaps.get(key, {}).items()}
    values.update({m: row[key] for m, row in forecasts.items() if row.get(key) is not None})
    values.update(data.get(key, {}))
    return {m: v for m, v in values.items() if isinstance(v, (int, float)) and math.isfinite(v)}


def term_rate(rate15, rate30, term):
    """Estimated mortgage rate for a 10, 20 or 25-year loan: on the straight line through the published 15- and 30-year rates."""
    out = {}
    for m in sorted(set(rate15) & set(rate30)):
        spread = rate30[m] - rate15[m]
        # Up to 30 years: on the line through the 15- and 30-year rates.
        v = rate15[m] + spread * (term - 15) / 15 if term <= 30 else rate30[m] + spread * (term - 30) / 30
        out[m] = dict(value=max(.5, v), source='rate15,rate30', method=f'Estimated for a {term}-year loan from the 15- and 30-year rates')
    return out

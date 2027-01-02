# /marketmirror/forecasting/warning_signs.py
"""Warning signs: two plain readings of the published data that have come before housing turns.

A rate shock is the 30-year mortgage rate up by 1.5 points or more over the last 12 months. A payment squeeze is the monthly payment on the
middle home value at that month's 30-year rate, divided by the CPI as a stand-in for incomes, above 1.25 times its own ten-year median.
Neither sign moves a forecast. Each one only widens the likely range around it, so a person sees more room for surprise when the market is
strained, and the forecast itself stays exactly what was tested."""

import math

import pandas as pd

RATE_SHOCK_POINTS = 1.5
BURDEN_RATIO = 1.25
BURDEN_YEARS = 10
WIDEN_ONE = 1.5
WIDEN_BOTH = 2.0


def _back(month, n):
    return str(pd.Period(month, 'M') - n)


def rate_shock(rate30, month=None):
    """The 12-month change of the 30-year rate at the month (the newest month by default), in points, or None."""
    if not rate30:
        return None
    month = month or max(rate30)
    then = rate30.get(_back(month, 12))
    now = rate30.get(month)
    if now is None or then is None:
        return None
    return float(now - then)


def burden_series(home, rate30, cpi):
    """The payment burden by month wherever the home value, the 30-year rate and the CPI are all published."""
    out = {}
    for m, price in (home or {}).items():
        rate, index = (rate30 or {}).get(m), (cpi or {}).get(m)
        if rate is None or index is None or index <= 0 or price is None or price <= 0:
            continue
        i = rate / 1200
        payment = price * i / (1 - (1 + i) ** -360) if i > 0 else price / 360
        out[m] = payment / index
    return out


def burden_ratio(home, rate30, cpi, month=None):
    """The burden at the month against the median of the ten years before it, or None when there are not five years of history."""
    burden = burden_series(home, rate30, cpi)
    if not burden:
        return None
    month = month or max(burden)
    now = burden.get(month)
    if now is None:
        return None
    first = _back(month, BURDEN_YEARS * 12)
    past = sorted(v for m, v in burden.items() if first <= m < month)
    if len(past) < 60:
        return None
    mid = len(past) // 2
    median = past[mid] if len(past) % 2 else (past[mid - 1] + past[mid]) / 2
    return float(now / median) if median > 0 else None


def check(data):
    """Both signs from the verified data maps ({'home': {month: value}, 'rate30': ..., 'cpi': ...}), with how much they widen the range."""
    shock = rate_shock(data.get('rate30') or {})
    ratio = burden_ratio(data.get('home') or {}, data.get('rate30') or {}, data.get('cpi') or {})
    signs = []
    if shock is not None and shock >= RATE_SHOCK_POINTS:
        signs.append({'key': 'rate_shock', 'name': 'Rate shock', 'value': round(shock, 2),
                      'text': f'The 30-year mortgage rate is up {shock:.2f} points over 12 months (the sign starts at {RATE_SHOCK_POINTS:g}).'})
    if ratio is not None and ratio > BURDEN_RATIO:
        signs.append({'key': 'payment_burden', 'name': 'Payment squeeze', 'value': round(ratio, 3),
                      'text': f'The monthly payment on a middle-priced home is {ratio:.2f} times its ten-year median, measured against prices (the sign starts above {BURDEN_RATIO:g}).'})
    factor = WIDEN_BOTH if len(signs) >= 2 else WIDEN_ONE if signs else 1.0
    return {'rate_shock_points': None if shock is None else round(shock, 3), 'burden_ratio': None if ratio is None else round(ratio, 4),
            'signs': signs, 'widen': factor}


def widen(projections, found, keys=('home', 'home_lower', 'home_upper', 'rent')):
    """Stretch each forecast month's likely range around its value by the factor found. Values are never changed. Stock returns are left
    alone: the signs read the housing market."""
    factor = float(found.get('widen') or 1.0)
    if factor <= 1.0:
        return projections
    for key in keys:
        for entry in (projections.get(key) or {}).values():
            value, low, high = entry.get('value'), entry.get('low'), entry.get('high')
            if value is None or low is None or high is None or not all(map(math.isfinite, (value, low, high))):
                continue
            entry['low'] = max(0.0, value - (value - low) * factor)
            entry['high'] = value + (high - value) * factor
            entry['widened'] = factor
    return projections

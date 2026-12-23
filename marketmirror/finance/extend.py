# /marketmirror/finance/extend.py
"""Comparisons are not limited to the months the data covers."""
import math
import pandas as pd

FIRST = '1950-01'
LAST = '2100-12'
TREND_MONTHS = 120
LEVELS = ('home', 'rent', 'cpi')
TERMS = (5, 10, 15, 20, 25, 30, 35, 40, 45, 50)


def _ordinal(month):
    return pd.Period(month, 'M').ordinal


def _month(ordinal):
    return str(pd.Period(ordinal=ordinal, freq='M'))


def _known(data, gaps, forecasts, key):
    values = {m: e['value'] for m, e in gaps.get(key, {}).items()}
    values.update({m: row[key] for m, row in forecasts.items() if row.get(key) is not None})
    values.update(data.get(key, {}))
    return {m: v for m, v in values.items() if isinstance(v, (int, float)) and math.isfinite(v)}


def _growth(values, months):
    """Compound monthly growth between the first and last of these months."""
    a, b = values[months[0]], values[months[-1]]
    n = _ordinal(months[-1]) - _ordinal(months[0])
    return (b / a) ** (1 / n) - 1 if n > 0 and a > 0 and b > 0 else 0.0


def _average(values, months):
    return sum(values[m] for m in months) / len(months)


def backward(key, values, first=FIRST):
    """Estimated values before the first month of data."""
    months = sorted(values)
    start = months[0]
    if start <= first:
        return {}
    window = [m for m in months if _ordinal(m) < _ordinal(start) + TREND_MONTHS]
    out = {}
    if key in LEVELS:
        g = _growth(values, window) if len(window) > 1 else 0.0
        method = 'Estimated backward from the compound growth of the first ten years of data'
        for o in range(_ordinal(first), _ordinal(start)):
            out[_month(o)] = dict(value=values[start] / (1 + g) ** (_ordinal(start) - o), source=key, method=method, anchor=start)
    else:
        v = _average(values, window)
        method = 'Estimated backward from the average of the first ten years of data'
        for o in range(_ordinal(first), _ordinal(start)):
            out[_month(o)] = dict(value=v, source=key, method=method, anchor=start)
    return out


def rate_from_treasury(rates, treasury, first=FIRST):
    """Mortgage rates before Freddie Mac's data begin (1971), estimated from that month's long-term Treasury rate plus the typical gap
    between the two over the first ten years both exist. Empty when the Treasury series does not reach back before the rate data."""
    if not rates or not treasury:
        return {}
    start = min(rates)
    overlap = [m for m in sorted(rates) if m in treasury and _ordinal(m) < _ordinal(start) + TREND_MONTHS]
    if len(overlap) < 12:
        return {}
    spread = sum(rates[m] - treasury[m] for m in overlap) / len(overlap)
    out = {}
    for o in range(_ordinal(first), _ordinal(start)):
        m = _month(o)
        if m in treasury:
            out[m] = dict(value=max(.5, treasury[m] + spread), source='treasury_long', anchor=start,
                          method=f'Estimated from the long-term Treasury rate that month ({treasury[m]:.2f}%) plus the typical gap to mortgage rates '
                                 f'({spread:+.2f} points over the first ten years of Freddie Mac data)')
    return out


def forward(key, values, observed_end, forecast_info, last=LAST):
    """Forecast values after the last known month, continuing the approved forecast's trend."""
    months = sorted(values)
    end = months[-1]
    if end >= last:
        return {}
    projected = [m for m in months if m > observed_end] if observed_end else []
    if len(projected) >= 12:
        window = [observed_end] + projected if observed_end in values else projected
        model = forecast_info.get(end, {})
        method = f'Extended from the trend of the {"LSTM" if model.get("method") == "lstm" else "approved"} forecast'
    else:
        window = [m for m in months if _ordinal(m) > _ordinal(end) - TREND_MONTHS]
        model = {}
        method = 'Extended from the trend of the last ten years of data (no approved forecast)'
    base = dict(method=method, model=model.get('model'), as_of=observed_end or end)
    # Range: the last published range, widened with the square root of the distance.
    h0 = max(1, _ordinal(end) - _ordinal(observed_end)) if observed_end else 1
    half = None
    if model.get('low') is not None and model.get('high') is not None:
        half = (model['high'] - model['low']) / 2
        if key != 'stock':
            half = half / values[end] if values[end] else None
    out = {}
    if key in LEVELS:
        g = _growth(values, window) if len(window) > 1 else 0.0
        level = lambda o: values[end] * (1 + g) ** (o - _ordinal(end))
    elif key == 'rate':
        level = lambda o: values[end]
        base['method'] = 'Last mortgage rate carried forward'
    else:
        mean = _average(values, window)
        level = lambda o: mean
    for o in range(_ordinal(end) + 1, _ordinal(last) + 1):
        v = level(o)
        entry = dict(value=v, **base)
        if half is not None:
            width = half * math.sqrt((o - _ordinal(observed_end or end)) / h0)
            entry.update(low=max(-.999, v - width), high=v + width) if key == 'stock' else entry.update(low=max(0., v * (1 - width)), high=v * (1 + width))
        out[_month(o)] = entry
    return out


def extend(data, gaps, forecasts):
    """Fill every month from FIRST to LAST in place: estimates before the data, forecasts after it."""
    for key in data:
        values = _known(data, gaps, forecasts, key)
        if not values:
            continue
        gaps.setdefault(key, {}).update({m: e for m, e in backward(key, values).items() if m not in values})
        info = {m: row.get(key + '_info', {}) for m, row in forecasts.items() if key in row}
        observed_end = max(data[key]) if data.get(key) else None
        for m, entry in forward(key, values, observed_end, info).items():
            row = forecasts.setdefault(m, {})
            row[key] = entry['value']
            row[key + '_info'] = entry
    return data, gaps, forecasts


def term_rate(rate15, rate30, term):
    """Mortgage rate for a term between the 15- and 30-year rates, extended in a straight line for shorter terms."""
    out = {}
    for m in sorted(set(rate15) & set(rate30)):
        spread = rate30[m] - rate15[m]
        # Up to 30 years: on the line through the 15- and 30-year rates.
        v = rate15[m] + spread * (term - 15) / 15 if term <= 30 else rate30[m] + spread * (term - 30) / 30
        out[m] = dict(value=max(.5, v), source='rate15,rate30', method=f'Calculated for a {term}-year loan from the 15- and 30-year rates')
    return out

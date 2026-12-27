# /marketmirror/data/guardrails.py
"""Plausibility checks for every value a download brings in (FR-DATA-02): a value outside its series' range, or a sudden month-to-month
jump, is held for an administrator with the reason instead of being loaded. The data audit (scripts/data_audit.py) uses the same rules."""

# Plausible ranges by series, in the units the database stores (dollars, percent points, index levels, monthly return as a fraction).
RANGES = {'home': (30_000, 5_000_000), 'home_lower': (20_000, 4_000_000), 'home_upper': (40_000, 10_000_000), 'rent': (200, 20_000),
          'rate30': (1, 25), 'rate15': (1, 25), 'cpi': (5, 1_000), 'stock': (-.6, .6), 'fhfa': (10, 2_000),
          'yield10': (-1, 20), 'unemployment_sd': (0, 40), 'gas_west': (.2, 10), 'treasury_long': (0, 20), 'cape': (1, 100), 'dividend_yield': (0, 20)}
# Stock returns allow +/-60% because August 1932 really rose about 51%.
# A month-to-month change bigger than this share is held as a possible jump or unit mix-up (stock returns and rates are not checked this way).
# FHFA allows 12% because its 1970s San Diego index really moved up to 11% between readings.
JUMP = {'home': .08, 'home_lower': .08, 'home_upper': .08, 'rent': .10, 'cpi': .05, 'fhfa': .12}
# Prices really jumped over 5% a month during World War I and its aftermath, so CPI jumps are checked from 1921 on.
JUMPS_FROM = {'cpi': '1921-01'}
# Single months with real jumps: July 1946, when wartime price controls ended (CPI 18.7 to 19.8).
KNOWN_JUMPS = {('cpi', '1946-07')}

NAMES = {'home': 'home value', 'home_lower': 'lower-tier home value', 'home_upper': 'upper-tier home value', 'rent': 'rent', 'stock': 'stock return',
         'rate30': '30-year mortgage rate', 'rate15': '15-year mortgage rate', 'cpi': 'consumer price index', 'fhfa': 'FHFA index'}


def _show(key, value):
    if key == 'stock':
        return f'{value * 100:.1f}%'
    return f'{value:,.2f}' if abs(value) < 1000 else f'{value:,.0f}'


def _previous_month(month):
    y, m = int(month[:4]), int(month[5:7])
    return f'{y - (m == 1)}-{12 if m == 1 else m - 1:02d}'


def problem(key, month, value, before=None):
    """The plain reason a value should be held, or None when it passes. before: the series' value for the month before, if known."""
    low, high = RANGES.get(key, (float('-inf'), float('inf')))
    if not low <= value <= high:
        return f'{_show(key, value)} is outside the usual {NAMES.get(key, key)} range of {_show(key, low)} to {_show(key, high)} (wrong units?)'
    limit = JUMP.get(key)
    if (limit and before is not None and before > 0 and month >= JUMPS_FROM.get(key, '') and (key, month) not in KNOWN_JUMPS
            and abs(value / before - 1) > limit + 1e-9):
        return f'{_show(key, value)} is a {abs(value / before - 1):.0%} change from the month before ({_show(key, before)}); more than {limit:.0%} is held for a check'
    return None


def screen(key, rows, known):
    """Check each new row against its range and the month before it (from the new rows or the values already verified).
    rows: [{'region', 'month', 'value', ...}]; known: {(region, month): value}. Returns (rows to load, [(row, reason)] to hold)."""
    values = dict(known)
    values.update({(r['region'], r['month']): r['value'] for r in rows})
    keep, held = [], []
    for r in sorted(rows, key=lambda r: (r['region'], r['month'])):
        reason = problem(key, r['month'], float(r['value']), values.get((r['region'], _previous_month(r['month']))))
        if reason:
            held.append((r, reason))
            values.pop((r['region'], r['month']), None)  # a held value is not used to judge the month after it
        else:
            keep.append(r)
    return keep, held

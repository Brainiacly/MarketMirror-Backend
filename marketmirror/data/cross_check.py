# /marketmirror/data/cross_check.py
"""Data updates > Sources and rules > Cross-check: our main data next to another trusted source for the same place, year by year.
Zillow home values beside the FHFA house price index, and Zillow rents beside the BLS rent index. They measure different things, so small
differences are normal; a large one in a year is a reason to look at that year's data."""
from collections import defaultdict

PAIRS = (('home', 'fhfa', 'Home values', 'Zillow home value index (middle tier)', 'FHFA house price index',
          'Zillow follows the typical home value; FHFA follows repeat sales of the same homes with conforming loans.'),
         ('rent', 'rent_cpi_sd', 'Rents', 'Zillow observed rent index', 'BLS rent index (San Diego)',
          'Zillow follows asking rents for new leases; the BLS index follows what all tenants pay, so it moves more slowly and later.'))
CLOSE, SOME = 3.0, 6.0  # percentage points


def yearly_average(rows, key, region=None):
    """{year: average of the values published in that year}, only for full years (as many values as the fullest year: 12 monthly, 4 quarterly, 1 yearly)."""
    sums = defaultdict(lambda: [0., 0])
    for r in rows:
        if r['source'] == key and (region is None or r['region'] == region) and r['value'] and float(r['value']) > 0:
            s = sums[r['month'][:4]]
            s[0] += float(r['value'])
            s[1] += 1
    full = max((n for _, n in sums.values()), default=0)
    return {y: t / n for y, (t, n) in sums.items() if n == full}


def growth(averages):
    """{year: percent change of the yearly average from the year before}."""
    return {y: (averages[y] / averages[str(int(y) - 1)] - 1) * 100 for y in averages if str(int(y) - 1) in averages}


def compare(rows, years=10):
    """For each pair: the last `years` full years both sources have, with each change, the gap in points and a plain verdict."""
    out = []
    for main, other, label, main_name, other_name, why in PAIRS:
        a, b = growth(yearly_average(rows, main, 'San Diego, CA')), growth(yearly_average(rows, other))
        both = sorted(set(a) & set(b))[-years:]
        lines = []
        for y in both:
            gap = a[y] - b[y]
            lines.append({'year': y, 'main': round(a[y], 2), 'other': round(b[y], 2), 'gap': round(gap, 2),
                          'verdict': 'Close' if abs(gap) <= CLOSE else 'Some difference' if abs(gap) <= SOME else 'Differs'})
        close = sum(1 for l in lines if l['verdict'] == 'Close')
        out.append({'label': label, 'main': main_name, 'other': other_name, 'why': why, 'years': lines, 'close': close,
                    'missing': [k for k, g in ((main, a), (other, b)) if not g]})
    return out

# /marketmirror/data/estimates.py
"""Table 15 estimation methods for comparison calculations only (FR-MISS-01)."""
import math
import pandas as pd

SERIES = ('home', 'home_lower', 'home_upper', 'rent', 'stock', 'rate30', 'rate15', 'cpi', 'fhfa')
CITY = 'San Diego, CA'
LOCAL = {'home', 'home_lower', 'home_upper', 'rent', 'fhfa'}
HOMES = ('home', 'home_lower', 'home_upper')
RENT_INDEXES = ('rent_cpi_sd', 'rent_cpi_us')


def observed_maps(rows):
    out = {k: {} for k in SERIES}
    for r in rows:
        k = r['source']
        v = float(r['value'])
        if k in out and r['region'] == (CITY if k in LOCAL else 'US') and math.isfinite(v) and (v > -1 if k == 'stock' else v > 0):
            out[k][r['month']] = v
    # FHFA is quarterly; its in-between months are estimates used only for index-to-dollar scaling.
    from marketmirror.data.providers import quarterly_fill
    out['fhfa'] = out['fhfa'] | quarterly_fill(out['fhfa'])
    # The BLS rent indexes (stored as economic indicators) fill San Diego rent before Zillow's rent data begins.
    for r in rows:
        k = r['source']
        if k in RENT_INDEXES:
            v = float(r['value'])
            if math.isfinite(v) and v > 0:
                out.setdefault(k, {})[r['month']] = v
    return out


GAP_LABELS = {'linear': 'Linear interpolation', 'growth': 'Compound growth interpolation', 'carry': 'Last value carried forward'}


def linear(observed, source, limit, method='linear'):
    """Fill gaps of at most `limit` consecutive missing months between published values: a straight line, steady compound growth between the two months (better for prices, which grow by percent), or the last value repeated."""
    estimates = {}
    months = sorted(observed)
    for left, right in zip(months, months[1:]):
        a, b = pd.Period(left, 'M'), pd.Period(right, 'M')
        gap = b.ordinal - a.ordinal - 1
        if 0 < gap <= limit:
            lo, hi = observed[left], observed[right]
            for i in range(1, gap + 1):
                f = i / (gap + 1)
                if method == 'growth' and lo > 0 and hi > 0:
                    value = lo * (hi / lo) ** f
                elif method == 'carry':
                    value = lo
                else:
                    value = lo + (hi - lo) * f
                estimates[str(a + i)] = dict(value=value, source=source, method=GAP_LABELS.get(method, 'Linear interpolation'), left=left, right=right)
    return estimates


def index_to_dollars(home, fhfa):
    """Earlier home values: FHFA index scaled to the first month both series share."""
    overlap = sorted(set(home) & set(fhfa))
    if not overlap or not home:
        return {}
    anchor = overlap[0]
    scale = home[anchor] / fhfa[anchor]
    return {m: dict(value=v * scale, source='fhfa', method='FHFA index scaled to Zillow home value', anchor=anchor)
            for m, v in fhfa.items() if m < min(home) and v > 0}


def rent_backfill(home, rent):
    """Earlier rent: mean published rent-to-home-value ratio applied to home values."""
    shared = sorted(m for m in set(home) & set(rent) if home[m] > 0 and rent[m] > 0)
    if not shared or not rent:
        return {}
    ratio = sum(rent[m] / home[m] for m in shared) / len(shared)
    return {m: dict(value=v * ratio, source='rent', method='Mean rent-to-home-value ratio', first=shared[0], last=shared[-1])
            for m, v in home.items() if m < min(rent) and v > 0}


def rent_from_indexes(rent, sd_yearly, us_monthly, first=None):
    """San Diego rent before Zillow's rent data (Table 15, Rent before Zillow). The national BLS rent index gives the month-to-month shape;
    the yearly San Diego BLS rent index sets the level each year (the ratio between the two is taken at mid-year and drawn in a straight line
    between years); the whole line is scaled to Zillow's rent in its first month. Before the San Diego index begins (1984) the ratio of its
    first year is kept, so earlier months follow national rent. Every value is labeled estimated."""
    if not rent or not us_monthly:
        return {}
    start = min(rent)
    years = {}
    for m, v in us_monthly.items():
        years.setdefault(int(m[:4]), []).append(v)
    us_year = {y: sum(v) / len(v) for y, v in years.items() if len(v) == 12}
    sd = {int(m[:4]): v for m, v in sd_yearly.items() if int(m[:4]) in us_year}
    if not sd:
        return {}
    points = sorted((y * 12 + 5.5, v / us_year[y]) for y, v in sd.items())

    def ratio(m):
        t = int(m[:4]) * 12 + int(m[5:7]) - 1
        if t <= points[0][0]:
            return points[0][1]
        if t >= points[-1][0]:
            return points[-1][1]
        for (t0, r0), (t1, r1) in zip(points, points[1:]):
            if t0 <= t <= t1:
                return r0 + (r1 - r0) * (t - t0) / (t1 - t0)
    if start not in us_monthly:
        return {}
    scale = rent[start] / (us_monthly[start] * ratio(start))
    first_sd = min(sd)
    out = {}
    for m, v in us_monthly.items():
        if m >= start or (first and m < first):
            continue
        method = ('San Diego rent index (BLS), monthly shape from the U.S. rent index, scaled to Zillow rent' if int(m[:4]) >= first_sd
                  else f'U.S. rent index (BLS), scaled to the San Diego rent index of {first_sd} and to Zillow rent')
        out[m] = dict(value=v * ratio(m) * scale, source='rent', method=method, anchor=start)
    return out


def reconstruct(data, policy, progress=print):
    """Return labeled estimates per series and a short report."""
    estimates = {k: {} for k in SERIES}
    report = []
    for key in SERIES:
        if key == 'fhfa' or not data.get(key):
            continue
        method = getattr(policy, 'method', 'linear')
        found = linear(data[key], key, policy.consecutive, method)
        estimates[key].update(found)
        if found:
            report.append({'series': key, 'method': GAP_LABELS.get(method, 'Linear interpolation'), 'count': len(found)})
    for key in HOMES:
        if data.get(key) and data.get('fhfa'):
            found = index_to_dollars(data[key], data['fhfa'])
            estimates[key].update({m: e for m, e in found.items() if m not in estimates[key]})
            if found:
                report.append({'series': key, 'method': 'Index to dollars', 'count': len(found)})
    if data.get('home') and data.get('rent'):
        home = {m: e['value'] for m, e in estimates['home'].items()} | data['home']
        # Real rent history first (the BLS rent indexes); the rent-to-home-value ratio only where no index reaches.
        found = rent_from_indexes(data['rent'], data.get('rent_cpi_sd') or {}, data.get('rent_cpi_us') or {}, first=min(home))
        estimates['rent'].update({m: e for m, e in found.items() if m not in estimates['rent']})
        if found:
            report.append({'series': 'rent', 'method': 'Rent indexes', 'count': len(found)})
        rest = rent_backfill({m: v for m, v in home.items() if m not in estimates['rent']}, data['rent'])
        estimates['rent'].update({m: e for m, e in rest.items() if m not in estimates['rent']})
        if rest:
            report.append({'series': 'rent', 'method': 'Rent backfill', 'count': len(rest)})
    for item in report:
        progress(f"Estimated {item['series']}: {item['count']} months by {item['method'].lower()}")
    return estimates, report


# FR-FC-05: future inflation from the ten-year compound annual growth rate of published CPI.
def inflation_basis(observed):
    """Newest complete ten-year same-month interval from published CPI only."""
    if not observed:return None
    latest=pd.Period(max(observed),'M')
    for offset in range(12):
        end=latest-offset
        anchors=[str(end-12*i) for i in range(11)]
        if all(m in observed and observed[m]>0 for m in anchors):
            # Compound annual growth rate over the ten years (FR-FC-05).
            rate=(observed[anchors[0]]/observed[anchors[-1]])**(1/10)-1
            return rate,anchors[-1],anchors[0]
    return None


def inflation_rate(observed):
    basis=inflation_basis(observed)
    return basis[0] if basis else None


def inflation_value(observed, month, rate=None):
    if month in observed:return observed[month]
    if observed and month>max(observed) and rate is not None:
        last=max(observed)
        return observed[last]*(1+rate)**((pd.Period(month,'M').ordinal-pd.Period(last,'M').ordinal)/12)
    return None



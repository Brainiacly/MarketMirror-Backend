# /marketmirror/data/estimates.py
"""Table 15 estimation methods for comparison calculations only (FR-MISS-01).

- Linear interpolation fills short gaps up to the admin gap limit.
- Index to dollars scales the FHFA index to the Zillow home value where both exist.
- Rent backfill uses the mean published rent-to-home-value ratio.
Estimates are labeled, never stored as observations and never used for model
training, validation or testing.
"""
import math
import pandas as pd

SERIES = ('home', 'home_lower', 'home_upper', 'rent', 'stock', 'rate30', 'rate15', 'cpi', 'fhfa')
CITY = 'San Diego, CA'
LOCAL = {'home', 'home_lower', 'home_upper', 'rent', 'fhfa'}
HOMES = ('home', 'home_lower', 'home_upper')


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
    return out


GAP_LABELS = {'linear': 'Linear interpolation', 'growth': 'Compound growth interpolation', 'carry': 'Last value carried forward'}


def linear(observed, source, limit, method='linear'):
    """Fill gaps of at most `limit` consecutive missing months between published values: a straight line, steady
    compound growth between the two months (better for prices, which grow by percent), or the last value repeated."""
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
        found = rent_backfill(home, data['rent'])
        estimates['rent'].update({m: e for m, e in found.items() if m not in estimates['rent']})
        if found:
            report.append({'series': 'rent', 'method': 'Rent backfill', 'count': len(found)})
    for item in report:
        progress(f"Estimated {item['series']}: {item['count']} months by {item['method'].lower()}")
    return estimates, report


# FR-FC-05: future inflation from the ten-year compound annual growth rate of published CPI.
def inflation_basis(observed):
    """Newest complete ten-year same-month interval from published CPI only.

    Search back up to eleven months if an annual anchor is missing, rather
    than fabricating that anchor or abandoning otherwise available history.
    Return the actual dates so comparison reports can disclose the basis.
    """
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



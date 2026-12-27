# /marketmirror/finance/national_values.py
"""National values by year for the calculation settings that have a public source; the others are typed in Settings > Calculations."""
from datetime import datetime, timezone

import requests

KEY = 'national_values'
SOURCES_KEY = 'calculation_sources'
CENSUS_KEY = 'MM_CENSUS_API_KEY'
CENSUS = 'https://api.census.gov/data/{year}/acs/acs1'
RENTERS_SERIES = 'CUUR0000SEHD'
RENTERS_BASE_YEAR = 2025
FIRST_CENSUS_YEAR = 2005

# name: plain description of where the national value comes from.
SOURCES = {
    'tax': 'U.S. Census Bureau (American Community Survey): the median property tax owners paid divided by the median home value, for the whole country.',
    'renter_insurance': f'The default ({RENTERS_BASE_YEAR}) moved up or down with the government price index for renters insurance (BLS, from FRED).',
}
# Why the rest are typed by hand.
NO_SOURCE = 'No free national source publishes this by year, so it is typed here.'


def _now():
    return datetime.now(timezone.utc)


def census_tax(key, get=requests.get, first=FIRST_CENSUS_YEAR, last=None):
    """{year: property tax as a share of home value}. The 2020 survey was not released, so that year is skipped."""
    last = last or _now().year - 1
    out = {}
    for year in range(first, last + 1):
        if year == 2020:
            continue
        try:
            r = get(CENSUS.format(year=year), params={'get': 'B25103_001E,B25077_001E', 'for': 'us:1', 'key': key}, timeout=(5, 15))
            if r.status_code in (204, 400, 404):
                continue
            r.raise_for_status()
            header, row = r.json()[:2]
            tax, value = float(row[header.index('B25103_001E')]), float(row[header.index('B25077_001E')])
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
            continue
        if tax > 0 and value > 0 and 0 < tax / value < .05:
            out[str(year)] = round(tax / value, 5)
    return out


def renters_insurance(key, base, get=requests.get):
    """{year: yearly renters insurance in dollars}: the default for the base year, scaled by each year's average price index."""
    from marketmirror.data.providers import FRED_API, HEADERS, pace_fred
    pace_fred()
    r = get(FRED_API, params={'series_id': RENTERS_SERIES, 'api_key': key, 'file_type': 'json'}, headers=HEADERS, timeout=(5, 20))
    r.raise_for_status()
    years = {}
    for o in r.json()['observations']:
        try:
            years.setdefault(o['date'][:4], []).append(float(o['value']))
        except (ValueError, KeyError, TypeError):
            continue
    # Only years with all twelve months count, so a part year is not mixed in.
    averages = {y: sum(v) / len(v) for y, v in years.items() if len(v) == 12}
    if not averages:
        return {}
    anchor = averages.get(str(RENTERS_BASE_YEAR)) or averages[max(averages)]
    return {y: round(base * a / anchor, 2) for y, a in sorted(averages.items())}


def load(repo):
    from marketmirror.operations import automation
    return automation.load(repo, KEY) or {}


def sources(repo):
    """Each setting's choice: 'typed', 'latest' (newest national year, kept up to date) or a year such as '2019'."""
    from marketmirror.operations import automation
    saved = automation.load(repo, SOURCES_KEY) or {}
    return {name: str(saved.get(name, 'typed')) for name in SOURCES}


def save_sources(repo, data):
    from marketmirror.operations import automation
    table = load(repo)
    out = {}
    for name in SOURCES:
        choice = str(data.get(f'src_{name}', 'typed'))
        if choice not in ('typed', 'latest') and choice not in (table.get(name) or {}):
            raise ValueError('Choose a year that has a national value.')
        out[name] = choice
    automation.save(repo, SOURCES_KEY, out)
    return out


def chosen_value(table, choice):
    years = table or {}
    if choice == 'latest' and years:
        return years[max(years)]
    return years.get(choice)


def apply(repo, values=None):
    """Put the national value into each setting that uses one; returns the settings. Typed settings are left alone."""
    from marketmirror.finance import calc_settings
    values = dict(values or calc_settings.load(repo))
    table = load(repo)
    changed = False
    for name, choice in sources(repo).items():
        if choice == 'typed':
            continue
        v = chosen_value(table.get(name), choice)
        if v is not None and abs(values.get(name, 0) - v) > 1e-12:
            values[name] = v
            changed = True
    if changed:
        calc_settings.save(repo, values)
    return values


def refresh(repo, get=requests.get, progress=lambda _: None):
    """Download every national table that has a key, keep the old table when a download fails, then apply the choices."""
    from marketmirror.core import secrets
    from marketmirror.finance import calc_settings
    from marketmirror.operations import automation
    table = load(repo)
    notes = []
    census = secrets.get(CENSUS_KEY)
    if census:
        tax = census_tax(census, get)
        if tax:
            table['tax'] = tax
            notes.append(f'property tax for {len(tax)} years')
        else:
            notes.append('property tax: the Census Bureau did not answer')
    else:
        notes.append('property tax: no Census key yet (see API settings)')
    fred = secrets.fred_key()
    if fred:
        try:
            rent = renters_insurance(fred, calc_settings.REPORT['renter_insurance'], get)
            if rent:
                table['renter_insurance'] = rent
                notes.append(f'renters insurance for {len(rent)} years')
        except (requests.RequestException, ValueError, KeyError) as exc:
            from marketmirror.data.providers import reason
            notes.append(f'renters insurance: {reason(exc)}')
    else:
        notes.append('renters insurance: no FRED key')
    table['fetched_at'] = _now().isoformat(timespec='seconds')
    table['note'] = '; '.join(notes)
    automation.save(repo, KEY, table)
    apply(repo)
    progress('National values: ' + table['note'])
    return table

# /marketmirror/data/indicators.py
"""Economic indicators (Data updates > Economic indicators): optional extra inputs for training the forecasting model."""
from dataclasses import dataclass

FRED = 'https://fred.stlouisfed.org/graph/fredgraph.csv?id='
SHILLER = 'https://shillerdata.com/'


@dataclass(frozen=True)
class Indicator:
    key: str
    name: str
    fred_id: str
    area: str
    unit: str
    what: str
    why: str
    zero_ok: bool = False
    retired: bool = False
    source: str = 'fred'
    field: str = ''
    check_only: bool = False  # downloaded to cross-check our data (Sources and rules), never offered as a model input
    custom: bool = False      # added by an administrator on Sources and rules
    address: str = ''         # a custom CSV file's https address (FRED series use fred_id)
    date_column: str = ''
    value_column: str = ''

    @property
    def url(self):
        return SHILLER if self.source == 'shiller' else self.address if self.source == 'csv' else FRED + self.fred_id

    @property
    def page(self):
        return SHILLER if self.source == 'shiller' else self.address if self.source == 'csv' else 'https://fred.stlouisfed.org/series/' + self.fred_id


INDICATORS = (
    Indicator('yield10', '10-year Treasury yield', 'GS10', 'U.S.', 'percent',
              'The monthly average yield on 10-year U.S. Treasury notes (Federal Reserve, H.15).',
              'Kept to verify the 30-year mortgage rate, not offered as a model input: the two move together (correlation 0.96) and tested equally well '
              '(Dec 31, 2026), so the model uses the mortgage rate buyers actually pay and this one checks it.', check_only=True),
    Indicator('unemployment_us', 'Unemployment rate (U.S.)', 'UNRATE', 'U.S.', 'percent',
              'The share of the U.S. labor force without a job (Bureau of Labor Statistics).',
              'A broad measure of how the economy is doing; rising unemployment tends to come before weaker prices and rents.', retired=True),
    Indicator('unemployment_sd', 'Unemployment rate (San Diego)', 'SAND706UR', 'San Diego-Carlsbad metro', 'percent',
              'The share of the San Diego-area labor force without a job (Bureau of Labor Statistics, smoothed seasonally adjusted).',
              'Kept for reference, not offered as a model input: in tests (Dec 31, 2026) small models with it missed more than without it. '
              'Its 16% spike in April 2020 dominates the scale the network learns from.', check_only=True),
    Indicator('recession', 'Recession months', 'USREC', 'U.S.', '1 = recession, 0 = expansion',
              'Months inside official U.S. recessions as dated by the National Bureau of Economic Research (1 or 0).',
              'Flags downturns, including the 2020 pandemic recession, so the model can learn how prices behave in them.', zero_ok=True, retired=True),
    Indicator('permits_sd', 'Building permits (San Diego)', 'SAND706BPPRIVSA', 'San Diego-Chula Vista-Carlsbad metro', 'housing units, seasonally adjusted',
              'New private housing units authorized by building permits each month (U.S. Census Bureau).',
              'New supply: more permits now usually means more homes later, which can slow price and rent growth.', retired=True),
    Indicator('supply_new', 'Months of supply of new homes', 'MSACSR', 'U.S.', 'months',
              'How many months it would take to sell the new homes for sale at the current pace (U.S. Census Bureau).',
              'A high supply points to a cooling market; a low supply to a tight one.', retired=True),
    Indicator('gas_west', 'Gas price (West Coast, incl. California)', 'GASREGWCM', 'West Coast (PADD 5)', 'dollars per gallon',
              'The monthly average retail price of regular gasoline on the West Coast, including California (U.S. Energy Information Administration).',
              'Kept for reference, not offered as a model input: in tests it helped in some periods and hurt in others, and it is already part of inflation.', check_only=True),
    Indicator('treasury_long', 'Long-term Treasury rate (since 1871)', '', 'U.S.', 'percent',
              "The 10-year U.S. Treasury rate in Robert Shiller's stock market data, monthly back to 1871 (Federal Reserve figures from 1953).",
              'Kept for the long stock history, not offered as a model input: since 1953 it is the same number as the 10-year Treasury yield (correlation 1.000), '
              'so adding both gives the model one signal twice.', source='shiller', field='gs10', check_only=True),
    Indicator('cape', 'Stock valuation (CAPE)', '', 'U.S. (S&P 500)', 'ratio',
              "Shiller's cyclically adjusted price-to-earnings ratio: the S&P 500 price over the average of ten years of inflation-adjusted earnings.",
              'Kept for reference, not offered as a model input: it signals stock returns over five to ten years, not the next 12 months the model is tested on, '
              'and in tests it made every forecast miss more.', source='shiller', field='cape', check_only=True),
    Indicator('dividend_yield', 'Stock dividend yield', '', 'U.S. (S&P 500)', 'percent',
              "The S&P 500 dividend over its price, from Shiller's data.",
              'Kept for reference, not offered as a model input: it moves opposite to CAPE (correlation -0.84), 22% of the test months fall outside anything '
              'seen in training, and in tests it made the forecasts miss more.', source='shiller', field='dividend_yield', check_only=True),
    Indicator('rent_cpi_sd', 'Rent index (San Diego, BLS)', 'CUUSA424SEHA', 'San Diego-Carlsbad metro', 'index',
              "The Bureau of Labor Statistics' consumer price index for the rent of a primary residence in San Diego, once a year.",
              'Sets San Diego rent before Zillow rent data begins (2015), back to 1984, and cross-checks Zillow rents on Sources and rules. '
              'It is yearly, so it is not offered as a monthly model input.', check_only=True),
    Indicator('rent_cpi_us', 'Rent index (U.S., BLS)', 'CUUR0000SEHA', 'U.S.', 'index',
              "The Bureau of Labor Statistics' consumer price index for the rent of a primary residence in U.S. cities, every month since 1914.",
              'Gives the month-to-month shape of San Diego rent before 2015, and the rent level before the San Diego index begins in 1984. '
              'It is national, so the rents it fills are labeled estimated.', check_only=True),
)
RENT_INDEXES = ('rent_cpi_sd', 'rent_cpi_us')  # downloaded with every market data update (Table 15, Rent before Zillow)
BUILT_IN = INDICATORS
BY_KEY = {i.key: i for i in INDICATORS}
KEYS = tuple(BY_KEY)
ACTIVE_KEYS = tuple(i.key for i in INDICATORS if not i.retired and not i.check_only)


def install(repo):
    """Add the series administrators added (custom_series) to the list, so every page and job sees them. Safe to call often."""
    global INDICATORS, KEYS, ACTIVE_KEYS
    from sqlalchemy import select
    from marketmirror.database.design import custom_series
    try:
        rows = repo.rows(select(custom_series).order_by(custom_series.c.added_at))
    except Exception:
        return INDICATORS
    added = tuple(Indicator(r['series_key'], r['name'], '', r['area'], r['unit'], f"Added by an administrator ({r['frequency']} data).",
                            'Chosen by an administrator as a possible model input.', zero_ok=bool(r['zero_ok']), source='csv', custom=True,
                            address=r['address'], date_column=r['date_column'], value_column=r['value_column']) for r in rows)
    INDICATORS = BUILT_IN + added
    BY_KEY.clear()
    BY_KEY.update({i.key: i for i in INDICATORS})
    KEYS = tuple(BY_KEY)
    ACTIVE_KEYS = tuple(i.key for i in INDICATORS if not i.retired and not i.check_only)
    return INDICATORS
RETIRED_NOTE = ('U.S. unemployment, recession months, months of supply of new homes and San Diego building permits are no longer downloaded '
                'or offered for training. Their stored data stays so older models can still be read.')


def adapters():
    from marketmirror.data.providers import FredAdapter, ShillerFieldAdapter, CsvAdapter
    return [ShillerFieldAdapter(i.key, i.field) if i.source == 'shiller' else CsvAdapter(i.key, i.url, i.date_column, i.value_column, 'San Diego, CA' if 'San Diego' in i.area else 'US')
            if i.source == 'csv' else FredAdapter(i.key, i.url) for i in INDICATORS if not i.retired]


def check(rows, key):
    """Every value finite, one per month, and positive (recession months may be 0)."""
    import math
    if not rows:
        raise ValueError('The download had no values')
    seen = set()
    for r in rows:
        v = r['value']
        if r['source'] != key or r['month'] in seen or not math.isfinite(v) or (v < 0 if BY_KEY[key].zero_ok else v <= 0):
            raise ValueError('Invalid or duplicate value')
        seen.add(r['month'])


def download(repo, progress=print, stop_requested=None, only=None, backup_fn=None, force=False):
    """Download each indicator (or the ones in `only`), check it and store it. Indicators downloaded in the last 24 hours are skipped unless force is set."""
    install(repo)
    from marketmirror.data.maintenance import recently_downloaded, RECENT_HOURS
    from marketmirror.core.config import ROOT
    if backup_fn is None:
        from marketmirror.data.maintenance import backup as backup_fn
    results, backed_up = {}, False
    for adapter in adapters():
        if only and adapter.key not in only:
            continue
        if stop_requested and stop_requested():
            progress('Stopped; indicators downloaded so far are kept.')
            break
        name = BY_KEY[adapter.key].name
        if not force and recently_downloaded(repo, adapter.key):
            repo.event('skipped', f'{adapter.key}: {name} downloaded in the last {RECENT_HOURS} hours; not requested again')
            progress(f'{name}: skipped, downloaded in the last {RECENT_HOURS} hours')
            results[adapter.key] = -1
            continue
        try:
            raw = adapter.download()
            rows = adapter.parse(raw)
            check(rows, adapter.key)
            # Values outside the indicator's usual range (a unit mix-up or a bad row) are left out, so they never reach training.
            from marketmirror.data import guardrails
            low, high = guardrails.RANGES.get(adapter.key, (float('-inf'), float('inf')))
            odd = [r for r in rows if not low <= r['value'] <= high]
            if odd:
                rows = [r for r in rows if low <= r['value'] <= high]
                repo.event('review', f'{adapter.key}: {len(odd)} values outside {low:g} to {high:g} were left out, first {odd[0]["month"]} = {odd[0]["value"]:g}')
                progress(f'{adapter.key}: {len(odd)} values outside the usual range were left out')
                if not rows:
                    raise ValueError('Every value was outside the usual range')
            record = adapter.record(raw)
            sources, _ = repo.snapshot()
            if any(x['key'] == adapter.key and x['sha256'] == record['sha256'] for x in sources):
                repo.event('unchanged', f'{adapter.key}: {name} checked; no new data')
                repo.record_update(adapter.key, 'unchanged', 'Checked; no new data', record.get('retrieved_at'), record['sha256'])
                progress(f'{name}: no new data')
                results[adapter.key] = len(rows)
                continue
            archive = ROOT / 'runtime' / 'raw'
            archive.mkdir(parents=True, exist_ok=True)
            (archive / (record['sha256'] + '.bin')).write_bytes(raw)
            if not backed_up:
                backup_fn()
                backed_up = True
            repo.replace(record, rows)
            repo.event('loaded', f'{adapter.key}: {name} downloaded ({len(rows):,} months, {rows[0]["month"]} to {rows[-1]["month"]})')
            progress(f'{name}: {len(rows):,} months, {rows[0]["month"]} to {rows[-1]["month"]}')
            results[adapter.key] = len(rows)
        except Exception as exc:   # report and continue with the next indicator; stored data is kept
            detail = str(exc).replace('\r', ' ').replace('\n', ' ')[:300]
            repo.event('failed', f'{adapter.key}: {name} download failed: {type(exc).__name__}: {detail}; stored data kept')
            repo.record_update(adapter.key, 'failed', f'{type(exc).__name__}: {detail}; earlier data kept')
            progress(f'{name}: failed ({type(exc).__name__}: {detail}); stored data kept')
            results[adapter.key] = None
    return results


def available(repo):
    """{key: {'months', 'first', 'last', 'retrieved_at', 'url', 'sha256'}} for indicators that have been downloaded."""
    install(repo)
    from sqlalchemy import select, func
    from marketmirror.database.read import observation_view as observations, source_view as sources
    out = {}
    try:
        counts = repo.rows(select(observations.c.source, func.count().label('n'), func.min(observations.c.month).label('first'), func.max(observations.c.month).label('last'))
                           .where(observations.c.source.in_(KEYS)).group_by(observations.c.source))
        info = {r['key']: r for r in repo.rows(select(sources).where(sources.c.key.in_(KEYS)))}
    except Exception:
        return {}
    for r in counts:  # grouped counts are never 0
        s = info.get(r['source'], {})
        out[r['source']] = {'months': r['n'], 'first': r['first'], 'last': r['last'], 'retrieved_at': s.get('retrieved_at'), 'url': s.get('url'), 'sha256': s.get('sha256')}
    return out


# ---------- the inputs chosen for training (Train > Advanced settings > Model inputs) ----------
INPUTS_KEY = 'training_inputs'
MARKET_EXTRAS = {'rate30': '30-year mortgage rate', 'rate30_change12': 'Mortgage rate change over 12 months',
                 'payment_burden': 'Payment burden (home price at that month\'s rate, against the CPI)'}
# Worked out from published series rather than downloaded (five_series.DERIVED): offered once the series they are built from have data.
BUILT_FROM = {'rate30_change12': ('rate30',), 'payment_burden': ('home', 'rate30', 'cpi')}
# The CPI level is still used by every comparison, but not offered as a model input: it rises like a clock (correlation 0.97 with time) and every
# test month is above anything seen in training. Saved models that used it keep working.
NAMES_ALSO = {'rate15': '15-year mortgage rate', 'cpi': 'Consumer Price Index'}


def choices(repo):
    """Every extra input that can be chosen now: market extras that have data, and downloaded indicators."""
    install(repo)
    from sqlalchemy import select, func
    from marketmirror.database.read import observation_view as observations
    wanted = tuple(set(MARKET_EXTRAS) | {b for v in BUILT_FROM.values() for b in v})
    have = {r['source'] for r in repo.rows(select(observations.c.source, func.count().label('n')).where(observations.c.source.in_(wanted)).group_by(observations.c.source)) if r['n']}
    out = {k: name for k, name in MARKET_EXTRAS.items() if (k in have if k not in BUILT_FROM else all(b in have for b in BUILT_FROM[k]))}
    out.update({k: BY_KEY[k].name for k in available(repo) if k in ACTIVE_KEYS})
    return out


def copyable(key):
    """An input a copy of a saved model may keep, though it is not offered for new designs: a series kept for checking, or the CPI or 15-year rate."""
    return (key in BY_KEY and BY_KEY[key].check_only and key not in RENT_INDEXES) or key in NAMES_ALSO


def usable(repo):
    """Every input that can be trained with now: the offered ones, plus those a copied model may keep, when they have data."""
    install(repo)
    from sqlalchemy import select, func
    from marketmirror.database.read import observation_view as observations
    out = dict(choices(repo))
    extras = tuple(NAMES_ALSO)
    have = {r['source'] for r in repo.rows(select(observations.c.source, func.count().label('n')).where(observations.c.source.in_(extras)).group_by(observations.c.source)) if r['n']}
    out.update({k: NAMES_ALSO[k] for k in extras if k in have})
    out.update({k: BY_KEY[k].name for k in available(repo) if copyable(k)})
    return out


def chosen(repo):
    install(repo)
    from marketmirror.operations import automation
    saved = (automation.load(repo, INPUTS_KEY) or {}).get('extra') or []
    return tuple(k for k in saved if k in MARKET_EXTRAS or k in ACTIVE_KEYS)


def save_chosen(repo, keys):
    """Save the chosen extra inputs; only inputs that have data can be chosen."""
    install(repo)
    from marketmirror.operations import automation
    allowed = choices(repo)
    kept_only = [k for k in keys if k in BY_KEY and BY_KEY[k].check_only]
    if kept_only:
        raise ValueError('These are kept for reference and are not model inputs: ' + ', '.join(BY_KEY[k].name for k in kept_only) + '.')
    wrong = [k for k in keys if k not in allowed]
    if wrong:
        raise ValueError('These inputs have no downloaded data yet: ' + ', '.join(BY_KEY[k].name if k in BY_KEY else k for k in wrong)
                         + '. Tick them under Update data on Data updates first.')
    ordered = [k for k in list(MARKET_EXTRAS) + list(ACTIVE_KEYS) if k in keys]
    automation.save(repo, INPUTS_KEY, {'extra': ordered})
    return tuple(ordered)


def names(keys):
    return [MARKET_EXTRAS.get(k) or NAMES_ALSO.get(k) or (BY_KEY[k].name if k in BY_KEY else k) for k in keys]

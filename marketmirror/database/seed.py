# /marketmirror/database/seed.py
"""The fixed rows every Market Mirror database starts with: the reference lists, the data sources and series, the check types,
the report categories and statuses, and the default settings. Running it again changes nothing that is already there."""
from datetime import datetime, timezone
from sqlalchemy import select, insert
from marketmirror.database import design as d

CITY = ('San Diego', 'CA', 'metro')
NATION = ('United States', None, 'nation')

MEASURES = (
    ('home', 'Home value', 'USD', 'MAPE', 'Seasonal naive with trend'),
    ('rent', 'Rent', 'USD/month', 'MAPE', 'Seasonal naive with trend'),
    ('stock', 'Stock market total return', 'percentage points', 'Absolute error', 'Long-run average return'),
    ('cpi', 'Consumer Price Index', 'index', 'MAPE', 'Ten-year published average'),
    ('rate', 'Mortgage rate', 'percent', 'Absolute error', 'Last published rate held steady'),
    ('hpi', 'House Price Index', 'index', 'MAPE', 'Seasonal naive with trend'),
)
HORIZONS = (1, 12, 24, 36, 60, 120)
POLICY_HORIZONS = (12, 24, 36, 60, 120)
# Every download is its own data source (one file, one series), so each update and its file can be traced. The code is the same in
# market_series and data_sources. (code, measure, place, price level, name, publisher, page)
MARKET = (
    ('home', 'home', CITY, 'middle', 'Zillow Home Value Index (middle price level)', 'Zillow', 'https://www.zillow.com/research/data/'),
    ('home_lower', 'home', CITY, 'lower', 'Zillow Home Value Index (lower price level)', 'Zillow', 'https://www.zillow.com/research/data/'),
    ('home_upper', 'home', CITY, 'upper', 'Zillow Home Value Index (upper price level)', 'Zillow', 'https://www.zillow.com/research/data/'),
    ('rent', 'rent', CITY, None, 'Zillow Observed Rent Index', 'Zillow', 'https://www.zillow.com/research/data/'),
    ('rate30', 'rate', NATION, None, '30-year fixed mortgage rate (MORTGAGE30US)', 'Freddie Mac through FRED', 'https://fred.stlouisfed.org/series/MORTGAGE30US'),
    ('rate15', 'rate', NATION, None, '15-year fixed mortgage rate (MORTGAGE15US)', 'Freddie Mac through FRED', 'https://fred.stlouisfed.org/series/MORTGAGE15US'),
    ('cpi', 'cpi', NATION, None, 'Consumer Price Index (CPIAUCSL)', 'U.S. Bureau of Labor Statistics through FRED', 'https://www.bls.gov/cpi/'),
    ('stock', 'stock', NATION, None, 'Stock market total returns', 'Robert Shiller, Yale University', 'http://www.econ.yale.edu/~shiller/data.htm'),
    ('fhfa', 'hpi', CITY, None, 'House Price Index', 'Federal Housing Finance Agency', 'https://www.fhfa.gov/data/hpi'),
)


def indicator_rows():
    """The economic indicators, each its own measure, source and series."""
    from marketmirror.data.indicators import INDICATORS
    for i in INDICATORS:
        yield i, ('San Diego', 'CA', 'metro') if 'San Diego' in i.area else NATION


SERIES = {code: (measure, place, None if level is None else level) for code, measure, place, level, *_ in MARKET}


def codes():
    """Every series code the database knows: the market series and the economic indicators."""
    return set(SERIES) | {i.key for i, _ in indicator_rows()}
CHECK_TYPES = (
    ('error_limit', 'The forecast error is within the allowed error for its measure.', True),
    ('beats_baseline', 'The LSTM forecast beats the simpler baseline, or is within the allowed margin of it.', True),
    ('verified_months', 'Enough verified months were tested.', True),
    ('downturn', 'The error in the downturn test period is within the downturn allowance.', True),
    ('reproduced', 'The saved model file gives the same forecasts when loaded again.', True),
    ('compatible', 'The model reads the current input series in the same order and scale.', True),
)
REPORT_CATEGORIES = (('general', 'General'), ('calculation', 'A result looks wrong'), ('data', 'Data or dates'), ('accessibility', 'Accessibility'))
REPORT_STATUSES = (('new', 'New'), ('progress', 'In progress'), ('resolved', 'Resolved'))
CALCULATION_CATEGORIES = {
    'closing': 'closing', 'selling': 'selling', 'tax': 'ownership', 'maintenance': 'ownership', 'insurance': 'ownership',
    'renter_insurance': 'renting', 'conventional_pmi': 'mortgage', 'conventional_pmi_threshold': 'mortgage', 'conventional_min_down': 'mortgage',
    'fha_upfront': 'mortgage', 'fha_min_down': 'mortgage', 'fha_high_balance': 'mortgage', 'va_fee_low': 'va_loan', 'va_fee_mid': 'va_loan',
    'va_fee_high': 'va_loan', 'low_cash_margin': 'checks'}
POLICY = dict(must_beat_baseline=True, baseline_margin_pct=0.0, tolerance_pct=0.0, downturn_allowance_pct=0.0)
SYSTEM = dict(settings_id=1, refresh_day=20, weekly_test_day=6, weekly_test_time='00:00', gap_limit_months=2, email_enabled=False,
              time_zone='America/Los_Angeles', refresh_time='00:00', auto_download=True, train_after_new_data=True, gap_method='linear',
              revision_share=.5, revision_stock_points=.1, calculation_preset='report')
JOBS = dict(settings_id=1, parallel_limit=2, memory_ceiling_pct=85, auto_test=True,
            cleanup_enabled=False, cleanup_keep=10, cleanup_older_than_days=90, cleanup_every_days=7)
FORECAST = dict(settings_id=1, years_past_data=10)
SITE = dict(settings_id=1, public_view='modern', default_theme='day', beta_layout=False, title_align='center')
HEADER = ('brand', 'title', 'theme')
SIDEBAR = ('home', 'compare', 'results', 'runs', 'divider-1', 'help', 'status', 'divider-2', 'problem')
FONTS = (('title', 'site', 22, 700), ('header', 'site', 16, 600), ('sidebar', 'site', 15, 600))


DEFAULTS_FROM = datetime(2026, 1, 1)


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _missing(c, table, key, rows):
    have = {r[0] for r in c.execute(select(table.c[key]))}
    return [r for r in rows if r[key] not in have]


def _add(c, table, key, rows):
    rows = _missing(c, table, key, rows)
    if rows:
        c.execute(insert(table), rows)
    return len(rows)


def series_ids(c):
    """{series code: series_id}."""
    return {code: sid for code, sid in c.execute(select(d.market_series.c.code, d.market_series.c.series_id))}


def seed(c):
    """Add any missing fixed rows. Returns the number of rows added."""
    from marketmirror.finance.calc_settings import FIELDS
    added = _add(c, d.measures, 'measure', [dict(measure=m, label=l, unit=u, error_metric=e, baseline_method=b) for m, l, u, e, b in MEASURES])
    added += _add(c, d.horizons, 'horizon_months', [dict(horizon_months=h) for h in HORIZONS])
    regions = {(r.name, r.state, r.kind): r.region_id for r in c.execute(select(d.regions))}
    for place in (CITY, NATION):
        if place not in regions:
            regions[place] = c.execute(insert(d.regions).values(name=place[0], state=place[1], kind=place[2])).inserted_primary_key[0]
            added += 1
    frequency = {'rate30': 'weekly', 'rate15': 'weekly', 'fhfa': 'quarterly'}
    sources = [dict(source_id=code, name=name, publisher=pub, url=url, frequency=frequency.get(code, 'monthly')) for code, _, _, _, name, pub, url in MARKET]
    series = [dict(code=code, measure=measure, region_id=regions[place], source_id=code, price_level=level) for code, measure, place, level, *_ in MARKET]
    measures = []
    for i, place in indicator_rows():
        if place not in regions:
            regions[place] = c.execute(insert(d.regions).values(name=place[0], state=place[1], kind=place[2])).inserted_primary_key[0]
            added += 1
        measures.append(dict(measure=i.key, label=i.name[:80], unit=i.unit[:20], error_metric='Not forecast', baseline_method='Not forecast'))
        sources.append(dict(source_id=i.key, name=i.name[:100], publisher='Robert Shiller, Yale University' if i.source == 'shiller' else 'FRED',
                            url=i.page, frequency='monthly'))
        series.append(dict(code=i.key, measure=i.key, region_id=regions[place], source_id=i.key, price_level=None))
    added += _add(c, d.measures, 'measure', measures)
    added += _add(c, d.data_sources, 'source_id', sources)
    added += _add(c, d.market_series, 'code', series)
    added += _add(c, d.check_types, 'check_code', [dict(check_code=k, description=t, mandatory=m) for k, t, m in CHECK_TYPES])
    added += _add(c, d.report_categories, 'category', [dict(category=k, label=l) for k, l in REPORT_CATEGORIES])
    added += _add(c, d.report_statuses, 'status', [dict(status=k, label=l) for k, l in REPORT_STATUSES])
    added += _add(c, d.calculation_values, 'name', [
        dict(name=k, category=CALCULATION_CATEGORIES[k], label=f[0], unit=f[1], value=f[2], default_value=f[2], min_value=f[3], max_value=f[4])
        for k, f in FIELDS.items()])
    from dataclasses import asdict
    from marketmirror.forecasting.training_settings import TrainingSettings, EPOCHS
    from marketmirror.finance.loan_terms import DEFAULT as TERMS
    for table, row in ((d.system_settings, SYSTEM), (d.job_settings, JOBS), (d.site_settings, SITE), (d.forecast_settings, FORECAST),
                       (d.training_settings, dict(settings_id=1, epochs=EPOCHS, **asdict(TrainingSettings())))):
        added += _add(c, table, 'settings_id', [row])
    added += _add(c, d.loan_terms, 'term_years', [dict(term_years=t) for t in TERMS])
    added += _add(c, d.site_fonts, 'font_group', [dict(font_group=g, family=f, size=z, weight=w) for g, f, z, w in FONTS])
    if c.execute(select(d.layout_items.c.page).limit(1)).first() is None:
        c.execute(insert(d.layout_items), [dict(page=page, item=item, shown=True, position=i) for page, items in (('header', HEADER), ('sidebar', SIDEBAR))
                                           for i, item in enumerate(items)])
        added += len(HEADER) + len(SIDEBAR)
    if c.execute(select(d.acceptance_policies.c.policy_id).limit(1)).first() is None:
        pid = c.execute(insert(d.acceptance_policies).values(effective_from=DEFAULTS_FROM, note='Market Mirror defaults', **POLICY)).inserted_primary_key[0]
        from marketmirror.forecasting.test_settings import REPORT_LIMITS
        c.execute(insert(d.policy_horizons), [dict(policy_id=pid, horizon_months=h) for h in POLICY_HORIZONS])
        limits = [dict(policy_id=pid, measure=m, horizon_months=h, max_error=e) for m, by in REPORT_LIMITS.items() for h, e in by.items()]
        c.execute(insert(d.policy_limits), limits)
        added += 1 + len(POLICY_HORIZONS) + len(limits)
    return added

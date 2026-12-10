# /marketmirror/public_data.py
"""Public, read-only inventory of stored observations and model evidence."""
from html import escape
import pandas as pd
from .forecast_policy import publication_policy, allowed_projection, REQUIRED_SERIES
from .display_dates import display_dates

CITY = 'San Diego, CA'
SERIES = (
    ('home', 'Home values', CITY, 'Zillow ZHVI', 'Earlier months may be reconstructed by independently qualified reconstruction methods. Unsupported gaps restrict comparisons.'),
    ('home_lower', 'Lower-tier home values', CITY, 'Zillow ZHVI', 'Typical value of lower-priced homes, not a listing price.'),
    ('home_upper', 'Upper-tier home values', CITY, 'Zillow ZHVI', 'Typical value of higher-priced homes, not a listing price.'),
    ('rent', 'Rental prices', CITY, 'Zillow ZORI', 'Earlier months may be reconstructed by independently qualified reconstruction methods. Unsupported gaps restrict comparisons.'),
    ('rate30', '30-year mortgage rates', 'US', 'Freddie Mac / FRED', 'Published weekly rates are averaged by month. Short gaps may be reconstructed in advance using approved LSTM gap models under the current limits.'),
    ('rate15', '15-year mortgage rates', 'US', 'Freddie Mac / FRED', 'Published weekly rates are averaged by month. Short gaps may be reconstructed in advance using approved LSTM gap models under the current limits.'),
    ('cpi', 'Consumer Price Index (CPI)', 'US', 'BLS / FRED', 'Historical gaps may be reconstructed by a validated LSTM. Future CPI assumptions are prepared from the newest complete ten-year annual CPI interval. Estimated values are excluded from training.'),
    ('stock', 'Stock market returns', 'US', 'Robert Shiller', 'Monthly returns are derived from prices and dividends. Short historical gaps are only estimated within configured limits; estimates are not used for model fitting.'),
    ('rent_cpi','U.S. rent CPI','US','BLS / FRED CUSR0000SEHA','Monthly national rent index; historical reconstruction proxy, not local Zillow rent.'),
    ('gas', 'U.S. regular gasoline prices', 'US', 'EIA / FRED GASREGW', 'Optional historical market input; monthly price change, not an added housing expense.'),
    ('dollar', 'Broad U.S. dollar index', 'US', 'Federal Reserve / FRED DTWEXBGS', 'Optional monthly exchange-rate index change; not a trading recommendation.'),
    ('treasury10', '10-year Treasury yield', 'US', 'Federal Reserve / FRED GS10', 'Optional monthly yield change in percentage points; not a mortgage-rate quote.'),
    ('fhfa', 'FHFA house price index', CITY, 'FHFA / FRED', 'Quarterly observations are repeated for their three constituent months, not independently measured each month. The verified index is a potential supporting input for independently tested gap models.'),
)


def h(value):
    return escape(str(value))


def coverage_detail(observed,estimates,forecasts):
    def ranges(values):
        blocks=[]
        for m in sorted(values):
            if not blocks or pd.Period(m,'M').ordinal-pd.Period(blocks[-1][-1],'M').ordinal!=1:blocks.append([])
            blocks[-1].append(m)
        return '; '.join(display_dates(b[0] if len(b)==1 else b[0]+' to '+b[-1]) for b in blocks) or 'None'
    groups={'Verified':observed,'LSTM historical estimates':{m:e for m,e in estimates.items() if 'lstm' in e.get('method','').lower()},'Statistical historical estimates':{m:e for m,e in estimates.items() if 'lstm' not in e.get('method','').lower()},'Forecasts / future assumptions':forecasts}
    return '<dl>'+''.join(f'<dt>{h(k)}: {len(v)} months</dt><dd>{h(ranges(v))}</dd>' for k,v in groups.items())+'</dl>'


def shared_coverage(prepared):
    policy=publication_policy(prepared.get('verified',{}));sets=[]
    for k in REQUIRED_SERIES:
        actual=prepared.get('verified',{}).get(k,{})
        estimates=prepared.get('estimates',{}).get(k,{})
        forecasts={m:e for m,e in prepared.get('forecasts',{}).get(k,{}).items() if allowed_projection(policy,k,m)}
        sets.append(set(actual)|set(estimates)|set(forecasts))
    common=sorted(set.intersection(*sets));blocks=[]
    for m in common:
        if not blocks or pd.Period(m,'M').ordinal-pd.Period(blocks[-1][-1],'M').ordinal!=1:blocks.append([])
        blocks[-1].append(m)
    return '<p><strong>Common prepared coverage (all required sources):</strong> '+h('; '.join(display_dates(b[0]+' to '+b[-1])+f' ({len(b)} months)' for b in blocks) or 'No complete shared months')+'. Dates are not a guarantee of a full comparison; selected loan and tier may differ.</p>'

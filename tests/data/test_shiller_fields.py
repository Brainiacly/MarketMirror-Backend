# /tests/data/test_shiller_fields.py
"""Shiller's long-term Treasury rate, CAPE and dividend yield: read from the same workbook, offered as indicators, and used for early mortgage rates."""
from io import BytesIO

import pandas as pd
import pytest

from marketmirror.data import indicators, providers
from marketmirror.finance import comparison, extend


def workbook(cape_heading='Cyclically Adjusted Price Earnings Ratio P/E10 or CAPE'):
    rows = [[None] * 16 for _ in range(8)]
    rows[5][6], rows[6][6] = 'Rate', 'GS10'
    rows[5][12], rows[6][12] = cape_heading, ''
    rows[5][14] = 'Cyclically Adjusted Total Return Price Earnings Ratio TR P/E10 or TR CAPE'
    rows[7][0], rows[7][1], rows[7][2] = 'Date', 'P', 'D'
    data = [[1871.01, 4.44, .26, None, None, None, 5.32, None, None, None, None, None, 'NA', None, 9.9, None],
            [1871.02, 4.50, .26, None, None, None, 5.30, None, None, None, None, None, None, None, 9.9, None],
            [1881.10, 6.19, .27, None, None, None, 3.90, None, None, None, None, None, 18.47, None, 20.1, None],
            ['oops', None, None, None, None, None, None, None, None, None, None, None, None, None, None, None]]
    buffer = BytesIO()
    pd.DataFrame(rows + data).to_excel(buffer, sheet_name='Data', header=False, index=False)
    return buffer.getvalue()


def test_each_field_is_read_from_its_own_column():
    raw = workbook()
    gs10 = providers.ShillerFieldAdapter('treasury_long', 'gs10').parse(raw)
    assert [(r['month'], r['value']) for r in gs10] == [('1871-01', 5.32), ('1871-02', 5.30), ('1881-10', 3.90)] and gs10[0]['source'] == 'treasury_long'
    cape = providers.ShillerFieldAdapter('cape', 'cape').parse(raw)
    assert [(r['month'], r['value']) for r in cape] == [('1881-10', 18.47)]
    yields = providers.ShillerFieldAdapter('dividend_yield', 'dividend_yield').parse(raw)
    assert yields[0]['value'] == pytest.approx(.26 / 4.44 * 100) and len(yields) == 3
    for rows, key in ((gs10, 'treasury_long'), (cape, 'cape'), (yields, 'dividend_yield')):
        indicators.check(rows, key)
    with pytest.raises(ValueError, match='CAPE'):
        providers.ShillerFieldAdapter('cape', 'cape').parse(workbook('Earnings'))
    assert providers.shiller_month('x') is None and providers.shiller_month(1871.1) == '1871-10'


def test_the_fields_are_offered_as_indicators():
    keys = {a.key: a for a in indicators.adapters()}
    assert isinstance(keys['cape'], providers.ShillerFieldAdapter) and keys['treasury_long'].field == 'gs10'
    assert indicators.BY_KEY['cape'].page == 'https://shillerdata.com/' and indicators.BY_KEY['yield10'].url.endswith('GS10')
    from marketmirror.forecasting import five_series
    assert {'treasury_long', 'cape', 'dividend_yield'} <= set(five_series.OPTIONAL)


def test_early_mortgage_rates_follow_the_treasury_rate_of_the_time():
    rates = {str(m): 9.0 for m in pd.period_range('1971-04', '1981-03', freq='M')}
    treasury = {str(m): 6.0 for m in pd.period_range('1971-04', '1981-03', freq='M')}
    treasury.update({'1955-06': 2.8, '1965-06': 4.2})
    early = extend.rate_from_treasury(rates, treasury)
    assert early['1955-06']['value'] == pytest.approx(5.8) and early['1965-06']['value'] == pytest.approx(7.2)
    assert '+3.00 points' in early['1955-06']['method'] and early['1955-06']['source'] == 'treasury_long'
    assert extend.rate_from_treasury(rates, {}) == {} and extend.rate_from_treasury({}, treasury) == {}
    gaps = {'rate': {'1955-06': {'value': 9.0, 'method': 'Estimated backward from the average of the first ten years of data'},
                     '1965-06': {'value': 9.0, 'method': 'Something else'}}}
    comparison.early_rates({'rate': rates}, gaps, treasury)
    assert gaps['rate']['1955-06']['value'] == pytest.approx(5.8) and gaps['rate']['1965-06']['value'] == 9.0
    assert comparison.treasury_rates(object()) == {}

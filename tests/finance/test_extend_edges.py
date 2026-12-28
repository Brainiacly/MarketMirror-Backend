# /tests/finance/test_extend_edges.py
"""Trend extension edges: data already reaching 1950 or 2100, too little Treasury overlap, published ranges continued forward."""
import pytest
from marketmirror.finance import extend


def months(start, n, value=1.0, step=0.0):
    import pandas as pd
    return {str(p): value * (1 + step) ** i for i, p in enumerate(pd.period_range(start, periods=n, freq='M'))}


def test_nothing_to_add_when_the_data_already_reaches_the_ends():
    assert extend.backward('home', {'1950-01': 1.0}) == {}
    assert extend.forward('home', {'2100-12': 1.0}, '2100-12', {}) == {}
    assert extend.rate_from_treasury(months('1971-04', 6, 7.0), months('1960-01', 200, 4.0)) == {}, 'under a year of overlap'


def test_forward_continues_a_published_range_for_levels_and_stock_returns():
    values = months('2020-01', 24, 100.0, .002)
    observed_end = '2020-12'
    last = max(values)
    info = {last: {'method': 'lstm', 'model': 'm1', 'low': values[last] * .9, 'high': values[last] * 1.1}}
    out = extend.forward('home', values, observed_end, info, last='2023-12')
    first = min(out)
    assert out[first]['low'] < out[first]['value'] < out[first]['high'] and 'LSTM' in out[first]['method'] and out[first]['model'] == 'm1'
    assert out['2023-12']['high'] - out['2023-12']['low'] > out[first]['high'] - out[first]['low'], 'the range widens with distance'
    stock = months('2020-01', 24, .005)
    out = extend.forward('stock', stock, observed_end, {max(stock): {'method': 'statistical', 'low': -.01, 'high': .02}}, last='2022-06')
    assert out['2022-06']['low'] >= -.999 and out['2022-06']['high'] > .005 and 'approved forecast' in out['2022-06']['method']
    zero = dict(values, **{last: 0.0})
    out = extend.forward('home', zero, observed_end, {last: {'low': 1.0, 'high': 2.0}}, last='2022-06')
    assert 'low' not in out['2022-06'], 'no range from a value of zero'

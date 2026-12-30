# /tests/finance/test_extend_edges.py
"""Comparison months: rates for terms between the published 15- and 30-year rates, and no month guessed before the data or after the forecast."""
import pytest
from marketmirror.finance import extend


def test_rates_between_and_beyond_the_published_terms():
    out = extend.term_rate({'2020-01': 3.0}, {'2020-01': 4.0}, 20)
    assert out['2020-01']['value'] == pytest.approx(3.0 + 1.0 * 5 / 15) and 'from the 15- and 30-year rates' in out['2020-01']['method']
    assert extend.term_rate({'2020-01': 3.0}, {'2020-01': 4.0}, 40)['2020-01']['value'] == pytest.approx(4.0 + 1.0 * 10 / 30)
    assert extend.term_rate({'2020-01': 1.0}, {'2020-01': 4.0}, 5)['2020-01']['value'] == .5, 'never below half a percent'
    assert extend.term_rate({'2020-01': 3.0}, {'2020-02': 4.0}, 20) == {}, 'only months with both published rates'


def test_known_values_take_published_data_first():
    data = {'home': {'2020-01': 100.0}}
    gaps = {'home': {'2020-01': {'value': 1.0}, '2019-12': {'value': 99.0}}}
    forecasts = {'2020-02': {'home': 101.0}, '2020-03': {'home': float('nan')}}
    assert extend._known(data, gaps, forecasts, 'home') == {'2019-12': 99.0, '2020-01': 100.0, '2020-02': 101.0}


def test_no_trend_extension_or_backward_guess_is_left():
    assert not hasattr(extend, 'backward') and not hasattr(extend, 'forward') and not hasattr(extend, 'extend')

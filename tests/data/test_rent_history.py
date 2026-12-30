# /tests/data/test_rent_history.py
"""Rent before Zillow (Table 15): the BLS San Diego rent index sets each year's level, the U.S. index the month-to-month shape, scaled to Zillow."""
import pandas as pd
import pytest
from marketmirror.data import estimates as ge


def months(first, last):
    return [str(m) for m in pd.period_range(first, last, freq='M')]


def setup():
    us = {m: 100 * 1.004 ** i for i, m in enumerate(months('1975-01', '2016-12'))}
    sd = {f'{y}-01': sum(us[f'{y}-{k:02d}'] for k in range(1, 13)) / 12 * (1.2 + .001 * (y - 1984)) for y in range(1984, 2016)}
    rent = {m: 2000.0 for m in months('2015-01', '2016-12')}
    return us, sd, rent


def test_rent_joins_zillow_and_follows_the_san_diego_index():
    us, sd, rent = setup()
    out = ge.rent_from_indexes(rent, sd, us, first='1975-06')
    assert min(out) == '1975-06' and max(out) == '2014-12' and '2015-01' not in out
    assert out['2014-12']['value'] == pytest.approx(2000 / 1.004, rel=2e-3), 'no jump where Zillow begins'
    mid = {y: sum(out[f'{y}-{k:02d}']['value'] for k in range(1, 13)) / 12 for y in (1990, 2000)}
    ratio = (sd['2000-01'] / sd['1990-01'])
    assert mid[2000] / mid[1990] == pytest.approx(ratio, rel=2e-3), 'each year matches the San Diego index'
    assert out['1990-06']['method'].startswith('San Diego rent index (BLS)') and out['1980-01']['method'].startswith('U.S. rent index (BLS), scaled to the San Diego rent index of 1984')


def test_no_index_means_no_estimate_and_the_ratio_backfill_fills_only_the_rest():
    us, sd, rent = setup()
    assert ge.rent_from_indexes({}, sd, us) == {} and ge.rent_from_indexes(rent, sd, {}) == {}
    assert ge.rent_from_indexes(rent, {'2030-01': 1.0}, us) == {}, 'a San Diego year without a full U.S. year is ignored'
    assert ge.rent_from_indexes({'2020-01': 1.0}, sd, us) == {}, 'Zillow must start inside the U.S. index'
    home = {m: 400000.0 for m in months('1974-01', '2016-12')}
    data = {k: {} for k in ge.SERIES} | {'home': home, 'rent': rent, 'rent_cpi_sd': sd, 'rent_cpi_us': us}

    class Policy:
        consecutive, method = 2, 'linear'
    est, report = ge.reconstruct(data, Policy(), progress=lambda _: None)
    assert {r['method'] for r in report} == {'Rent indexes', 'Rent backfill'}
    assert est['rent']['1980-01']['method'].startswith('U.S. rent index') and est['rent']['1974-06']['method'] == 'Mean rent-to-home-value ratio'
    rows = [dict(source='rent_cpi_us', region='US', month='2000-01', value=150.0), dict(source='rent_cpi_sd', region='US', month='2000-01', value=-1.0)]
    maps = ge.observed_maps(rows)
    assert maps['rent_cpi_us'] == {'2000-01': 150.0} and 'rent_cpi_sd' not in maps or maps['rent_cpi_sd'] == {}

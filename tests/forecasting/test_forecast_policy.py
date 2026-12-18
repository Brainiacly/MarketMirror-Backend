# /tests/forecasting/test_forecast_policy.py
from marketmirror.forecasting.forecast_policy import series_limit, publication_policy, allowed_projection, REQUIRED_SERIES, month_label


def observed(count, start=2000*12):
    return {month_label(start+i): 100.0 for i in range(count)}


def test_three_years_and_rounding_and_cap():
    assert series_limit(observed(36))['limit_months'] == 45
    assert series_limit(observed(142))['limit_months'] == 120
    assert series_limit(observed(144))['limit_months'] == 120
    assert series_limit(observed(600))['limit_months'] == 120


def test_gaps_and_invalid_values_are_not_credited():
    data = observed(36)
    data.pop('2001-07')
    data['2001-08'] = float('nan')
    assert series_limit(data)['continuous_months'] == 18
    assert series_limit(data)['limit_months'] == 22


def test_shared_endpoint_and_missing_series():
    data = {k: observed(144) for k in REQUIRED_SERIES}
    data['rent'] = observed(36, 2009*12)
    policy = publication_policy(data)
    assert policy['shared_through'] == '2015-09'
    # Forecasts reach the shared ratio-limited endpoint, not an extra two-year cap.
    assert allowed_projection(policy, 'rent', '2013-12')
    assert allowed_projection(policy, 'rent', '2015-09')
    assert not allowed_projection(policy, 'home', '2015-10')
    assert not allowed_projection(policy, 'rent', '2011-12')
    assert not allowed_projection(policy, 'fhfa', '2015-09')
    del data['cpi']
    assert publication_policy(data)['shared_through'] is None


def test_fallback_series_does_not_limit_30_year_forecast():
    data={k:observed(144) for k in REQUIRED_SERIES}
    data.pop('rate15')
    policy=publication_policy(data)
    assert policy['shared_through']=='2021-12'
    assert allowed_projection(policy,'rate30','2013-12')
    assert not allowed_projection(policy,'rate15','2013-12')




def test_ten_years_past_the_data_when_history_allows():
    data = {k: observed(360, 1995*12) for k in REQUIRED_SERIES}
    policy = publication_policy(data)
    assert policy['shared_through'] == '2034-12'
    assert allowed_projection(policy, 'home', '2034-12') and not allowed_projection(policy, 'home', '2035-01')

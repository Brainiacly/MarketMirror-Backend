# /tests/admin/test_custom_series.py
"""Data updates > Sources and rules > Add a data series: check a file, pick its columns from what it holds, refuse text or bad values, add and remove."""
import pytest
from sqlalchemy import select
from test_admin_pages import repo, client, processes, sign_in
from marketmirror.data import providers, indicators
from marketmirror.database import design

ANNUAL = b"observation_date,CUUSA424SEHA\n2019-01-01,400.1\n2020-01-01,410.2\n2021-01-01,.\n2022-01-01,450.5\n2023-01-01,470.0\n"
MESSY = b"Month,Median rent,Note\nJan 2020,\"$2,100\",ok\nFeb 2020,\"$2,150\",fine\nMar 2020,soon,later\n"


@pytest.fixture
def files(monkeypatch):
    served = {}
    class Response:
        def __init__(self, raw): self.content = raw
    monkeypatch.setattr(providers, 'fetch_provider', lambda url: Response(served[url]))
    monkeypatch.setattr(providers, 'safe_address', lambda a: a if '://' in a else 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=' + a.upper())
    return served


def test_a_fred_series_is_checked_picked_and_added_as_a_model_input(repo, client, files):
    token = sign_in(client)
    files['https://fred.stlouisfed.org/graph/fredgraph.csv?id=CUUSA424SEHA'] = ANNUAL
    page = client.get('/admin/sources').text
    assert 'Add a data series' in page and 'No series added yet.' in page and 'About adding a series' in page
    checked = client.post('/admin/sources/check', data={'token': token, 'name': 'Rent index (San Diego)', 'address': 'cuusa424seha', 'area': 'San Diego', 'unit': 'index'})
    assert checked.status_code == 200 and 'What the file holds' in checked.text and '<option>observation_date</option>' in checked.text
    assert '>Dates</span>' in checked.text and '>Numbers</span>' in checked.text and '410.2' in checked.text
    added = client.post('/admin/sources/add', data={'token': token, 'name': 'Rent index (San Diego)', 'address': 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=CUUSA424SEHA',
                                                    'area': 'San Diego', 'unit': 'index', 'date_column': 'observation_date', 'value_column': 'CUUSA424SEHA'}, follow_redirects=False)
    assert added.status_code == 303
    [row] = repo.rows(select(design.custom_series))
    assert (row['series_key'], row['frequency'], row['area']) == ('x_rent_index_san_diego', 'annual', 'San Diego')
    indicators.install(repo)
    assert 'x_rent_index_san_diego' in indicators.ACTIVE_KEYS and indicators.BY_KEY['x_rent_index_san_diego'].custom
    adapter = next(a for a in indicators.adapters() if a.key == 'x_rent_index_san_diego')
    assert [r['month'] for r in adapter.parse(ANNUAL)] == ['2019-01', '2020-01', '2022-01', '2023-01'] and adapter.region == 'San Diego, CA'
    assert 'x_rent_index_san_diego' in {r['code'] for r in repo.rows(select(design.market_series))}, 'its series row exists, so its values can be stored'
    assert 'Rent index (San Diego)' in client.get('/admin/sources').text
    assert client.post('/admin/sources/remove', data={'token': token, 'key': 'x_rent_index_san_diego'}, follow_redirects=False).status_code == 303
    assert repo.rows(select(design.custom_series)) == [] and 'x_rent_index_san_diego' not in indicators.install(repo) and 'x_rent_index_san_diego' not in indicators.BY_KEY
    assert client.post('/admin/sources/remove', data={'token': token, 'key': 'nothing'}).status_code == 404


def test_text_in_the_value_column_and_files_without_dates_are_refused(repo, client, files):
    token = sign_in(client)
    files['https://example.org/rent.csv'] = MESSY
    checked = client.post('/admin/sources/check', data={'token': token, 'name': 'Median rent', 'address': 'https://example.org/rent.csv', 'area': 'U.S.', 'unit': 'dollars'})
    assert checked.status_code == 422 and 'Median rent (text)' in checked.text and 'Month (dates)' in checked.text, '"soon" makes the column text, so it cannot be picked'
    refused = client.post('/admin/sources/add', data={'token': token, 'name': 'Median rent', 'address': 'https://example.org/rent.csv', 'area': 'U.S.', 'unit': 'dollars',
                                                      'date_column': 'Month', 'value_column': 'Median rent'})
    assert refused.status_code == 422 and 'are not numbers, first' in refused.text and 'soon' in refused.text
    files['https://example.org/words.csv'] = b"a,b\nx,y\nz,w\n"
    words = client.post('/admin/sources/check', data={'token': token, 'name': 'Words', 'address': 'https://example.org/words.csv', 'unit': 'x'})
    assert words.status_code == 422 and 'one column of dates and one column of numbers' in words.text
    assert client.post('/admin/sources/check', data={'token': token, 'name': '', 'address': 'X', 'unit': 'x'}).status_code == 422
    files['https://example.org/neg.csv'] = b"date,v\n2020-01-01,-1\n2020-02-01,2\n"
    negative = client.post('/admin/sources/add', data={'token': token, 'name': 'Neg', 'address': 'https://example.org/neg.csv', 'unit': 'x', 'date_column': 'date', 'value_column': 'v'})
    assert negative.status_code == 422 and 'zero or below' in negative.text


def test_the_address_check_refuses_private_and_plain_addresses():
    from importlib import reload
    for bad in ('http://example.org/a.csv', 'https://127.0.0.1/a.csv', 'https://user:pw@example.org/a.csv', 'ftp://x/a', 'a b'):
        with pytest.raises(ValueError):
            providers.safe_address(bad)
    assert providers.safe_address('gs10') == 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=GS10'
    assert providers.frequency_of(['2020-01-01', '2020-02-01', '2020-03-01']) == 'monthly' and providers.frequency_of(['2020-01-01']) == 'irregular'
    assert providers.frequency_of(['2020-01-01', '2020-04-01', '2020-07-01']) == 'quarterly' and providers.frequency_of(['2020-01-01', '2020-01-08', '2020-01-15']) == 'weekly'


def test_the_cross_check_compares_our_data_with_another_source_year_by_year(repo, client):
    from marketmirror.data import cross_check
    rows = []
    for y in range(2015, 2027):
        months = range(1, 13) if y < 2026 else range(1, 6)
        for m in months:
            rows.append({'source': 'home', 'region': 'San Diego, CA', 'month': f'{y}-{m:02d}', 'value': 500000 * 1.06 ** (y - 2015)})
        for m in (1, 4, 7, 10):
            rows.append({'source': 'fhfa', 'region': 'San Diego, CA', 'month': f'{y}-{m:02d}', 'value': 300 * (1.05 if y != 2020 else 1.15) ** (y - 2015)})
    [home, rent] = cross_check.compare(rows)
    assert [l['year'] for l in home['years']] == [str(y) for y in range(2016, 2026)], 'only full years: 2026 has five months'
    assert home['years'][0] == {'year': '2016', 'main': 6.0, 'other': 5.0, 'gap': 1.0, 'verdict': 'Close'}
    assert {l['verdict'] for l in home['years']} >= {'Differs'} and rent['years'] == [] and rent['missing'] == ['rent', 'rent_cpi_sd']
    sign_in(client)
    page = client.get('/admin/sources').text
    assert 'Cross-check with other sources' in page and 'Not enough data yet' in page and 'About the cross-check' in page
    from marketmirror.data import indicators
    assert 'rent_cpi_sd' in indicators.KEYS and 'rent_cpi_sd' not in indicators.ACTIVE_KEYS, 'downloaded for the check, never a model input'

# /tests/admin/test_settings_paths.py
"""The less common paths of the Settings and Sources pages: wrong values are refused with a plain reason, and the right ones are saved and logged."""
import io
from sqlalchemy import select
from test_admin_pages import repo, processes, client, sign_in, PASSWORD  # noqa: F401  (fixtures)
from auth_fixture import fresh_code
from marketmirror.database import design


def events(repo, text):
    return [r['description'] for r in repo.rows(select(design.events)) if text in r['description']]


def test_forecast_length_national_numbers_and_loan_terms(repo, client, processes, monkeypatch):
    t = sign_in(client)
    assert client.post('/admin/settings/forecast-limit', data={'token': t, 'years': '0'}).status_code == 422
    assert client.post('/admin/settings/forecast-limit', data={'token': t, 'years': '12'}, follow_redirects=False).status_code == 303
    assert events(repo, 'Forecasts set to run 12 years') and any('publish' in ' '.join(map(str, p.args[0])) for p in processes)
    from marketmirror.finance import national_values
    monkeypatch.setattr(national_values, 'refresh', lambda r: {'note': 'property tax 2024'})
    assert client.post('/admin/settings/calculations/national', data={'token': t}, follow_redirects=False).status_code == 303
    assert events(repo, 'National numbers downloaded: property tax 2024')
    assert client.post('/admin/settings/loan-terms', data={'token': t, 'terms': 'ten'}).status_code == 422
    assert client.post('/admin/settings/loan-terms', data={'token': t, 'terms': '15, 30'}, follow_redirects=False).status_code == 303
    assert events(repo, 'Loan terms offered to visitors: 15, 30 years')
    assert client.post('/admin/settings/jobs', data={'token': t, 'max_parallel': 'two'}).status_code == 422


def test_sections_and_pictures_refuse_missing_or_gone_items(repo, client):
    t = sign_in(client)
    assert client.post('/admin/settings/items/reset', data={'token': t, 'page': 'nowhere'}).status_code == 422
    assert client.post('/admin/settings/items/reset', data={'token': t, 'page': 'home'}, follow_redirects=False).status_code == 303
    assert client.post('/admin/settings/images', data={'token': 'stale', 'name': 'x', 'alt': 'x'}, files={'file': ('a.png', io.BytesIO(b'x'), 'image/png')}).status_code == 403
    assert client.post('/admin/settings/images', data={'token': t, 'name': 'x', 'alt': 'x'}).status_code == 422
    assert client.post('/admin/settings/images/delete', data={'token': t, 'id': '999'}).status_code == 422
    assert client.post('/admin/settings/images/archive', data={'token': t, 'id': '999', 'on': '1'}).status_code == 422


def test_danger_zone_and_accounts_refuse_unclear_requests(repo, client, monkeypatch):
    t = sign_in(client)
    secure = {'token': t, 'password': PASSWORD}
    assert client.post('/admin/settings/advanced/reset', data=dict(secure, code=fresh_code())).status_code == 422, 'nothing ticked'
    from marketmirror.admin import advanced
    monkeypatch.setattr(advanced, 'reset', lambda r, names: (_ for _ in ()).throw(ValueError('Unknown settings group')))
    monkeypatch.setattr('marketmirror.operations.backup_tools.backup', lambda *a, **k: None)
    assert client.post('/admin/settings/advanced/reset', data=dict(secure, code=fresh_code(), reset_nonsense='1')).status_code == 422
    assert client.post('/admin/settings/accounts/add', data=dict(secure, code=fresh_code(), username='a b')).status_code == 422
    assert client.post('/admin/settings/accounts/remove', data=dict(secure, code=fresh_code(), username='nobody')).status_code == 422


def test_sources_page_needs_sign_in_and_the_cross_check_lists_years(repo, client, monkeypatch):
    assert client.get('/admin/sources', follow_redirects=False).headers['location'] == '/admin/login'
    sign_in(client)
    rows = [{'source': 'home', 'region': 'San Diego, CA', 'month': f'{y}-{m:02d}', 'value': 100 * 1.05 ** y} for y in range(2018, 2022) for m in range(1, 13)]
    rows += [{'source': 'fhfa', 'region': 'San Diego, CA', 'month': f'{y}-01', 'value': 100 * 1.2 ** y} for y in range(2018, 2022)]
    monkeypatch.setattr(type(repo), 'snapshot', lambda self: ([], rows))
    page = client.get('/admin/sources').text
    assert 'Home values: close in 0 of 3 years' in page and '+5.00%' in page and '+20.00%' in page and '>Differs<' in page
    monkeypatch.setattr(type(repo), 'snapshot', lambda self: (_ for _ in ()).throw(RuntimeError('database is restarting')))
    assert 'Not enough data yet' in client.get('/admin/sources').text

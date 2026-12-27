# /tests/web/test_bad_input_http.py
# Every field of the comparison form, sent with bad values through the real web address: each is refused with a plain 422 answer, never a crash.
import pytest
from fastapi.testclient import TestClient
from marketmirror.web.api import create_app
from page_fixture import page_repo

BASE = dict(city='San Diego, CA', year=2016, cash=80000, years=5)
EDGES = {'year': (1899, 2101), 'cash': (0, -1), 'years': (0, 51), 'start_month': (0, 13), 'duration_months': (0, 601), 'years_in_home': (0, 51),
         'term': (0, 55), 'closing': (-.01, .21), 'selling': (-.01, .21), 'tax': (-.01, .11), 'maintenance': (-.01, .11), 'insurance': (-1, 100001),
         'renter_insurance': (-1, 100001), 'price_override': (0, 100_000_001), 'rent_override': (0, 100001), 'rate_override': (-.1, 30.1),
         'monthly_budget': (0, 10_000_001), 'budget_growth': (-20.1, 50.1)}


@pytest.fixture
def client(page_repo, monkeypatch):
    # The per-visitor limit has its own tests; here it is lifted so 90 bad requests from one test visitor all reach the form rules.
    monkeypatch.setattr('marketmirror.web.rate_limit.RateLimiter.allow', lambda self, key: True)
    with TestClient(create_app(page_repo)) as c:
        yield c


def test_every_field_is_refused_below_and_above_its_range_and_as_letters(client):
    for field, values in EDGES.items():
        for bad in (*values, 'abc', '', None if field in ('year', 'cash', 'years') else 'x'):
            r = client.post('/api/compare', json=dict(BASE, **{field: bad}))
            assert r.status_code == 422, (field, bad, r.status_code)
            assert field in r.text


@pytest.mark.parametrize('missing', ['city', 'year', 'cash', 'years'])
def test_a_blank_required_field_is_refused(client, missing):
    body = {k: v for k, v in BASE.items() if k != missing}
    assert client.post('/api/compare', json=body).status_code == 422


@pytest.mark.parametrize('body', ['not json', '{"city":', '[]', '123'])
def test_broken_or_wrong_shaped_requests_are_refused(client, body):
    assert client.post('/api/compare', content=body, headers={'content-type': 'application/json'}).status_code == 422


def test_double_submit_gives_the_same_answer_twice(client):
    first, second = (client.post('/api/compare', json=BASE) for _ in range(2))
    assert first.status_code == second.status_code == 200 and first.json()['summary'] == second.json()['summary']
    assert first.json()['monthly'][-1] == second.json()['monthly'][-1]


def test_years_in_home_longer_than_the_comparison_uses_the_shorter_period(client):
    # A contradictory pair is not an error: the comparison stops when the buyer sells or at the requested end, whichever comes first.
    short = client.post('/api/compare', json=dict(BASE, years=5, years_in_home=3)).json()
    long = client.post('/api/compare', json=dict(BASE, years=3, years_in_home=10)).json()
    assert short['comparison_months'] == 36 and long['comparison_months'] == 36

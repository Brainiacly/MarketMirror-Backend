# /tests/web/test_compare_fuzz.py
# Hundreds of random comparisons at the edges of every allowed range: each answers 200 with finite numbers or a plain refusal (4xx), never a crash.
import math
import random
import pytest
from fastapi.testclient import TestClient
from marketmirror.web.api import create_app
from page_fixture import page_repo  # noqa: F401  (shared fixture)

EDGES = {'cash': (1, 1_000, 80_000, 5_000_000, 1e9), 'years': (1, 5, 30, 50), 'start_month': (1, 6, 12), 'term': (5, 10, 15, 20, 25, 30, 35, 40, 45, 50),
         'loan': ('conventional', 'fha', 'va'), 'closing': (0, .03, .2), 'selling': (0, .06, .2), 'tax': (0, .011, .1), 'maintenance': (0, .01, .1),
         'insurance': (0, 1500, 100_000), 'renter_insurance': (0, 200, 100_000), 'price_override': (1, 50_000, 900_000, 100_000_000),
         'rent_override': (1, 2_500, 100_000), 'rate_override': (0, 6.5, 30), 'monthly_budget': (1, 4_000, 10_000_000), 'budget_growth': (-20, 0, 3, 50)}


def numbers(value):
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, (int, float)):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from numbers(v)
    elif isinstance(value, list):
        for v in value:
            yield from numbers(v)


@pytest.fixture
def client(page_repo, monkeypatch):
    monkeypatch.setattr('marketmirror.web.rate_limit.RateLimiter.allow', lambda self, key: True)
    with TestClient(create_app(page_repo)) as c:
        yield c


def test_random_edge_comparisons_never_crash_and_never_give_bad_numbers(client):
    rng = random.Random(687)
    counts = {'ok': 0, 'refused': 0}
    for _ in range(80):
        body = {'city': 'San Diego, CA', 'year': rng.choice((1990, 2000, 2008, 2016, 2020, 2024, 2026)), 'cash': 80_000, 'years': 5}
        for field in rng.sample(sorted(EDGES), rng.randint(1, 8)):
            body[field] = rng.choice(EDGES[field])
        r = client.post('/api/compare', json=body)
        assert r.status_code < 500, (body, r.status_code, r.text[:300])
        if r.status_code == 200:
            counts['ok'] += 1
            bad = [v for v in numbers(r.json()) if not math.isfinite(v)]
            assert not bad, (body, bad[:5])
        else:
            counts['refused'] += 1
            assert 'detail' in r.json(), (body, r.text[:200])
    assert counts["ok"] > 30, counts

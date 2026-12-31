# /tests/web/test_public_fuzz.py
# Every public endpoint with every field set to junk (text, NaN, infinity, huge, markup, raw bytes): a readable 4xx, never a crash or a non-finite number.
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api_fixture import FixtureRepo, TestClient, create_app

BAD = ['', 'abc', '-1', '1e999', 'nan', 'inf', '-inf', '99999999999999999999999', '<script>alert(1)</script>', "' OR 1=1 --", '%00', 'x' * 9000, '0x1F', '1,5', '🏠', 'NaN', 'Infinity']
FIELDS = ['city', 'year', 'cash', 'years', 'loan', 'term', 'price_tier', 'start_month', 'tax', 'closing', 'selling', 'maintenance', 'insurance', 'renter_insurance',
          'price_override', 'rent_override', 'rate_override', 'monthly_budget', 'budget_growth']
BASE = {'city': 'San Diego, CA', 'year': 2020, 'cash': 80000, 'years': 2, 'loan': 'conventional', 'term': 30}

def test_public_api_never_crashes_on_junk(monkeypatch):
    from marketmirror.web import rate_limit
    monkeypatch.setattr(rate_limit.RateLimiter, 'allow', lambda self, key: True)
    repo = FixtureRepo()
    repo.event = lambda *a, **k: None
    problems = []
    with TestClient(create_app(repo)) as client:
        assert client.get('/api/basic/compare').status_code == 200
        for f in FIELDS:
            for bad in BAD + [None, [1], {'a': 1}, True, 1e308, -1e308]:
                body = dict(BASE, **{f: bad})
                for ep in ('/api/compare', '/api/cash-check', '/api/defaults'):
                    r = client.post(ep, json=body)
                    if r.status_code >= 500 or (r.status_code == 200 and isinstance(bad, str) and bad and f in ('year', 'cash', 'years', 'term')):
                        problems.append((ep, f, repr(bad)[:20], r.status_code, r.text[:120]))
                    if r.status_code == 200:
                        txt = r.text
                        if 'NaN' in txt or 'Infinity' in txt:
                            problems.append((ep, f, repr(bad)[:20], 'non-finite in reply'))
                if isinstance(bad, str):
                    r = client.post('/api/basic/compare', data=dict({k: str(v) for k, v in BASE.items()}, **{f: bad}))
                    if r.status_code >= 500 or '<script>alert' in r.text:
                        problems.append(('basic', f, bad[:20], r.status_code))
        for ep in ('/api/compare', '/api/problem', '/api/feedback', '/api/basic/compare', '/api/report.pdf'):
            for ctype in ('application/x-www-form-urlencoded', 'application/json', 'text/plain', 'multipart/form-data'):
                r = client.post(ep, content=b'\xff\xfe\x00garbage', headers={'content-type': ctype})
                if r.status_code >= 500:
                    problems.append((ep, 'binary', ctype, r.status_code))
    print('\n'.join(map(str, problems)))
    assert not problems

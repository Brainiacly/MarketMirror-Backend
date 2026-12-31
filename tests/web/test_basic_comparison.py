# /tests/web/test_basic_comparison.py
"""Basic comparison for browsers whose scripts cannot run: same checks and same answer as the interactive site, and every fallback recorded."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api_fixture import FixtureRepo, TestClient, create_app  # noqa: E402


def test_basic_comparison_matches_the_interactive_answer_and_records_fallbacks():
    repo = FixtureRepo()
    events = []
    repo.event = lambda status, message, source=None: events.append((status, message, source))
    with TestClient(create_app(repo)) as client:
        form = client.get('/api/basic/compare')
        assert form.status_code == 200 and 'name="cash"' in form.text and '15-year fixed, published rate' in form.text and '20-year fixed, estimated rate' in form.text and '35-year' not in form.text and "form-action 'self'" in form.headers['content-security-policy']
        result = client.post('/api/basic/compare', data={'city': 'San Diego, CA', 'year': '2020', 'cash': '$80,000', 'years': '2', 'loan': 'conventional', 'term': '30', 'price_tier': 'middle'})
        interactive = client.post('/api/compare', json=dict(city='San Diego, CA', year=2020, cash=80000, years=2)).json()
        assert result.status_code == 200 and 'Both paths by year' in result.text and interactive['summary'] in result.text.replace('&#x27;', "'")
        assert client.post('/api/basic/compare', data={'year': '2020', 'cash': 'abc', 'years': '2', 'term': '30'}).status_code == 422
        assert client.post('/api/basic/compare', data={'year': '2020', 'cash': '80000', 'years': '2', 'term': '12'}).status_code == 422
        seen = client.get('/api/basic/seen?reason=noscript&page=compare')
        assert seen.status_code == 200 and seen.headers['content-type'] == 'image/gif'
        client.get('/api/basic/seen?reason=anything&page=compare')
        client.get('/api/basic/seen?reason=noscript&page=../admin')
    assert events == [('fallback', 'A visitor ran the basic comparison', 'public'),
                      ('fallback', 'Scripts are turned off in the browser on the compare page; the visitor was offered the basic comparison', 'public')]

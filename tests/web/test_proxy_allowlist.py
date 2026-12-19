# /tests/web/test_proxy_allowlist.py
"""The live proxy only passes an exact list of public API addresses. A route missing from that list fails for every
visitor (Status charts, Classic and beta views and the cash check all did), so every public route must be listed."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_every_public_api_route_is_allowed_by_the_proxy():
    api = (ROOT / 'marketmirror' / 'web' / 'api.py').read_text(encoding='utf-8')
    routes = set(re.findall(r"@app\.(?:get|post)\('(/api/[^']+)'", api))
    conf = (ROOT / 'docs' / 'nginx-marketmirror-api.conf').read_text(encoding='utf-8')
    pattern = re.search(r'location ~ (\^/api/.*?\$) \{', conf).group(1)
    allowed = re.compile(pattern)
    missing = sorted(r for r in routes if not allowed.match(r))
    assert routes and not missing, f'Add these to the proxy allowlist: {missing}'


def test_overview_carries_the_status_charts():
    # Status draws its charts from /api/public/overview when /api/public/status cannot be reached.
    import sys
    sys.path.insert(0, str(ROOT / 'tests'))
    from api_fixture import FixtureRepo, TestClient, create_app
    with TestClient(create_app(FixtureRepo())) as client:
        data = client.get('/api/public/overview').json()
    assert [c['key'] for c in data['charts']] == ['home', 'rent', 'rate30', 'stock']
    assert all('history' in c and 'forecast' in c for c in data['charts'])
